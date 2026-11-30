#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Recolector SAVERNET - Nodo PILAR
================================
Lee los archivos que generan los instrumentos (definidos en config.json),
los convierte a line protocol de InfluxDB y los envía a InfluxDB Cloud
(plan gratuito, API v2 de escritura).

- Usa sólo la biblioteca estándar: no necesita pip y corre en Python 3.8
  (la última versión compatible con Windows 7).
- Guarda la posición de lectura de cada archivo, así que cada medición se
  envía una sola vez aunque el archivo siga creciendo.
- Si no hay internet, los lotes quedan en una carpeta de cola (spool) y se
  reenvían en la siguiente pasada.

Uso:
  python collector.py --config config.json            # loop continuo
  python collector.py --config config.json --once     # una pasada (Programador de tareas)
  python collector.py --config config.json --dry-run  # muestra lo que enviaría; no envía ni guarda estado
"""
import argparse
import calendar
import csv
import datetime
import glob
import json
import logging
import math
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid

VERSION = "1.5.0"
NS = 1000000000
log = logging.getLogger("saver")

MISSING_DEFAULT = ["", "NaN", "nan", "-999", "-9999"]


class ConfigError(Exception):
    pass


class SendError(Exception):
    def __init__(self, code, detail):
        Exception.__init__(self, "HTTP %s: %s" % (code, detail))
        self.code = code
        self.detail = detail


# ----------------------------------------------------------------- configuración

def resolve_path(base_dir, p):
    p = os.path.expandvars(os.path.expanduser(p))
    if not os.path.isabs(p):
        p = os.path.join(base_dir, p)
    return os.path.normpath(p)


def validate_instrument(inst):
    nombre = inst.get("name", "<sin nombre>")
    if inst.get("type") == "ups":
        if not inst.get("name"):
            raise ConfigError("instrumento %s: falta el campo 'name'" % nombre)
        if inst.get("source", "auto") not in ("auto", "nut", "windows"):
            raise ConfigError("instrumento %s: source tiene que ser auto, nut o windows" % nombre)
        return
    if inst.get("type") == "licel":
        for k in ("name", "path"):
            if k not in inst:
                raise ConfigError("instrumento %s: falta el campo '%s'" % (nombre, k))
        return
    for k in ("name", "path", "parser", "timestamp", "fields"):
        if k not in inst:
            raise ConfigError("instrumento %s: falta el campo '%s'" % (nombre, k))
    p = inst["parser"]
    if p.get("type", "csv") != "csv":
        raise ConfigError("instrumento %s: parser.type solo admite 'csv'" % nombre)
    if not p.get("header") and not p.get("columns"):
        raise ConfigError("instrumento %s: definí parser.header=true o parser.columns" % nombre)
    t = inst["timestamp"]
    if "columns" not in t and "column" not in t:
        raise ConfigError("instrumento %s: timestamp necesita 'column' o 'columns'" % nombre)
    if "format" not in t:
        raise ConfigError("instrumento %s: timestamp necesita 'format' (strftime)" % nombre)


def _carpeta_de_datos(patron):
    """Carpeta (sin comodines) donde están los archivos de un equipo."""
    d = os.path.dirname(patron)
    while d and any(c in d for c in "*?["):
        nd = os.path.dirname(d)
        if nd == d:
            break
        d = nd
    return os.path.abspath(d or ".")


def _dentro_de(ruta, carpeta):
    """True si 'ruta' es 'carpeta' o está dentro de ella."""
    a, b = os.path.normcase(os.path.abspath(ruta)), os.path.normcase(os.path.abspath(carpeta))
    try:
        return os.path.commonpath([a, b]) == b
    except ValueError:                      # unidades distintas en Windows
        return False


class PcRequired(ConfigError):
    """La configuración tiene equipos de varias PC y no se sabe cuál es esta."""
    def __init__(self, pcs):
        ConfigError.__init__(self, "Esta configuración tiene equipos de varias PC (%s): indicá cuál con --pc NOMBRE"
                             % ", ".join(pcs))
        self.pcs = pcs


def pcs_en(cfg):
    """Nombres de PC que aparecen en los equipos (campo 'pc'), sin repetir y en orden."""
    out = []
    for i in cfg.get("instruments", []):
        p = i.get("pc")
        if p and p not in out:
            out.append(p)
    return out


def elegir_pc(cfg, pc, base_dir):
    """Decide a qué PC pertenece esta instalación: --pc, nombre de la PC de Windows, última elegida
    (ultima_pc.txt) o la única que haya. Si no se puede decidir levanta PcRequired."""
    pcs = pcs_en(cfg)
    if not pcs:                                  # configuración de una sola PC (sin campo 'pc' en los equipos)
        return pc or cfg.get("collector", {}).get("pc_name") or socket.gethostname()
    low = dict((p.lower(), p) for p in pcs)
    if pc:
        if pc.lower() not in low:
            raise ConfigError("no hay equipos para la PC «%s» (las PC definidas son: %s)" % (pc, ", ".join(pcs)))
        return low[pc.lower()]
    if socket.gethostname().lower() in low:
        return low[socket.gethostname().lower()]
    try:
        with open(os.path.join(base_dir, "ultima_pc.txt"), "r", encoding="utf-8") as f:
            ult = f.read().strip().lower()
        if ult in low:
            return low[ult]
    except OSError:
        pass
    if len(pcs) == 1:
        return pcs[0]
    raise PcRequired(pcs)


def load_config(path, pc=None):
    base_dir = os.path.dirname(os.path.abspath(path))
    with open(path, "r", encoding="utf-8-sig") as f:
        cfg = json.load(f)

    multi = bool(pcs_en(cfg))
    pc_sel = elegir_pc(cfg, pc, base_dir)
    cfg["_pc"], cfg["_multi"] = pc_sel, multi
    if multi:      # sólo los equipos de esta PC (y los que no tienen 'pc', que corren en todas)
        cfg["instruments"] = [i for i in cfg.get("instruments", [])
                              if not i.get("pc") or i["pc"].lower() == pc_sel.lower()]
    col = cfg.setdefault("collector", {})
    if multi:
        col["pc_name"] = pc_sel
        col.setdefault("state_file", "estado/state_%s.json" % pc_sel)
        col.setdefault("spool_dir", "cola_%s" % pc_sel)
        col.setdefault("log_file", "logs/collector_%s.log" % pc_sel)
    col.setdefault("interval_seconds", 60)
    col.setdefault("batch_size", 1000)
    col.setdefault("state_file", "estado/state.json")
    col.setdefault("spool_dir", "cola")
    col.setdefault("log_file", "logs/collector.log")
    col.setdefault("skip_older_than_days", 30)
    col.setdefault("pc_name", socket.gethostname())
    for k in ("state_file", "spool_dir", "log_file"):
        col[k] = resolve_path(base_dir, col[k])

    infl = cfg.setdefault("influx", {})
    for k in ("url", "bucket"):
        if not infl.get(k):
            raise ConfigError("falta influx.%s en config.json" % k)
    infl["url"] = infl["url"].rstrip("/")
    # El token se toma de una variable de entorno (recomendado) o del campo 'token'.
    token_env = infl.get("token_env", "INFLUX_TOKEN")
    infl["token"] = os.environ.get(token_env) or infl.get("token", "")
    # Opcional: archivo de texto con el token (lo escribe la aplicación de bandeja). Está en .gitignore.
    infl["_token_file"] = resolve_path(base_dir, infl.get("token_file", "token.txt"))
    if not infl["token"] and os.path.isfile(infl["_token_file"]):
        with open(infl["_token_file"], "r", encoding="utf-8-sig") as f:
            infl["token"] = f.read().strip()

    instrumentos = cfg.get("instruments", [])
    for inst in instrumentos:
        validate_instrument(inst)
        if inst.get("type") == "ups":          # no lee archivos
            inst["_patrones"] = []
            continue
        patrones = inst["path"] if isinstance(inst["path"], list) else [inst["path"]]
        inst["_patrones"] = [resolve_path(base_dir, p) for p in patrones]
        # Garantía: el programa escribe sólo en su estado, cola y log; nunca dentro de la carpeta de datos de un equipo.
        for pat in inst["_patrones"]:
            # en Licel la ruta es la propia carpeta de datos; en los demás, la carpeta del archivo o patrón
            datos = _carpeta_de_datos(pat.rstrip("/\\") + "/x") if inst.get("type") == "licel" else _carpeta_de_datos(pat)
            for k in ("spool_dir", "state_file", "log_file"):
                destino = col[k] if k == "spool_dir" else os.path.dirname(col[k])
                if _dentro_de(destino, datos):
                    raise ConfigError("«%s» (%s) está dentro de la carpeta de datos de %s (%s): elegí otra carpeta para no "
                                      "escribir junto a los archivos originales" % (k, col[k], inst["name"], datos))
    return cfg


def setup_logging(log_file):
    os.makedirs(os.path.dirname(log_file), exist_ok=True)
    fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s")
    log.setLevel(logging.INFO)
    sh = logging.StreamHandler(sys.stdout)
    sh.setFormatter(fmt)
    fh = logging.FileHandler(log_file, encoding="utf-8")
    fh.setFormatter(fmt)
    log.addHandler(sh)
    log.addHandler(fh)


# ----------------------------------------------------------------- estado

def load_state(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except (ValueError, OSError):
        log.error("estado corrupto en %s; se empieza de nuevo (los duplicados se sobrescriben)", path)
        return {}


def save_state(path, state):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, indent=1)
    os.replace(tmp, path)


# ----------------------------------------------------------------- lectura de archivos

def read_new_lines(path, offset, enc):
    """Devuelve las líneas completas nuevas desde 'offset' y el nuevo offset."""
    size = os.path.getsize(path)
    if offset > size:
        log.warning("%s se achicó; se vuelve a leer desde el inicio", path)
        offset = 0
    with open(path, "rb") as f:
        f.seek(offset)
        data = f.read()
    corte = data.rfind(b"\n")
    if corte < 0:  # todavía no hay una línea completa
        return [], offset, offset
    chunk = data[:corte + 1]
    texto = chunk.decode(enc, errors="replace")
    lineas = texto.split("\n")[:-1]
    return [l.rstrip("\r") for l in lineas], offset + len(chunk), offset


def read_header(path, enc, skip, delim):
    with open(path, "rb") as f:
        data = f.read(65536)
    lineas = data.decode(enc, errors="replace").split("\n")
    if len(lineas) <= skip:
        return None
    fila = next(csv.reader([lineas[skip].rstrip("\r")], delimiter=delim))
    return [c.strip() for c in fila]


# ----------------------------------------------------------------- conversión

def esc_measure(s):
    return s.replace(",", "\\,").replace(" ", "\\ ")


def esc_key(s):
    return s.replace(",", "\\,").replace("=", "\\=").replace(" ", "\\ ")


def build_line(meas, tags, fields, ts):
    tag_s = "".join(",%s=%s" % (esc_key(k), esc_key(str(v))) for k, v in sorted(tags.items()))
    field_s = ",".join("%s=%s" % (esc_key(k), v) for k, v in fields)
    return "%s%s %s %d" % (esc_measure(meas), tag_s, field_s, ts)


def to_field(raw, kind, decimal, missing):
    s = raw.strip()
    if s in missing:
        return None
    if kind == "string":
        return '"%s"' % s.replace("\\", "\\\\").replace('"', '\\"')
    if kind == "bool":
        return "true" if s.lower() in ("1", "true", "t", "si", "sí", "yes") else "false"
    if decimal == ",":
        s = s.replace(",", ".")
    v = float(s)
    if math.isnan(v) or math.isinf(v):
        return None
    if kind == "int":
        return "%di" % int(v)
    return repr(v)


def parse_ts(valores, tcfg):
    texto = " ".join(v.strip() for v in valores)
    pm = None
    if tcfg.get("ampm"):
        # "02:42:18 p.m." / "p. m." / "PM": se resuelve a mano para no depender del idioma de Windows
        m = re.search(r"\s*([ap])\.?\s*m\.?\s*$", texto, re.IGNORECASE)
        if not m:
            raise ValueError("falta a.m./p.m. en '%s'" % texto)
        pm = m.group(1).lower() == "p"
        texto = texto[:m.start()]
    dt = datetime.datetime.strptime(texto, tcfg["format"])
    if pm is not None:
        h = dt.hour % 12 + (12 if pm else 0)
        dt = dt.replace(hour=h)
    offset_h = tcfg.get("utc_offset_hours", 0)
    epoch = calendar.timegm(dt.timetuple()) - int(round(offset_h * 3600))
    return epoch * NS


# ----------------------------------------------------------------- recolección

def collect_instrument(inst, state, col):
    p = inst["parser"]
    enc = p.get("encoding", "utf-8-sig")
    delim = p.get("delimiter", ",")
    decimal = p.get("decimal", ".")
    skip = int(p.get("skip_lines", 0))
    skip_after = int(p.get("skip_after_header", 0))
    tiene_header = bool(p.get("header", False))
    missing = set(p.get("missing_values", MISSING_DEFAULT))
    tcfg = inst["timestamp"]
    tcolumnas = [tcfg["column"]] if "column" in tcfg else tcfg["columns"]
    meas = inst.get("measurement", inst["name"])
    tags = {"instrumento": inst["name"]}
    tags.update(inst.get("tags", {}))

    campos = []
    for fname, spec in inst["fields"].items():
        if isinstance(spec, str):
            spec = {"column": spec}
        campos.append((fname, spec["column"], spec.get("type", "float")))

    cutoff = 0
    dias = col.get("skip_older_than_days")
    if dias:
        cutoff = int((time.time() - dias * 86400) * NS)

    lineas_out = []
    stats = {"archivos": 0, "filas": 0, "sin_fecha_valida": 0, "viejas": 0, "sin_campos": 0,
             "ultimo_ts": 0, "encontrados": 0}

    archivos = []
    for patron in inst["_patrones"]:
        archivos.extend(glob.glob(patron))
    if not archivos:
        log.debug("%s: no hay archivos para %s", inst["name"], inst["_patrones"])

    lista = sorted(set(archivos))
    stats["encontrados"] = len(lista)
    n_nuevos = int(inst.get("newest_files", 0) or 0)
    if n_nuevos:
        # sólo los N archivos modificados más recientemente (p. ej. el CSV del día)
        lista = sorted(lista, key=os.path.getmtime, reverse=True)[:n_nuevos]

    for path in lista:
        key = os.path.abspath(path)
        offset = state.get(key, 0)
        nuevas, nuevo_offset, offset = read_new_lines(path, offset, enc)  # offset: desde dónde se leyó realmente
        if nuevo_offset == offset and not nuevas:
            continue
        stats["archivos"] += 1

        columnas = p.get("columns")
        if not columnas:
            columnas = read_header(path, enc, skip, delim)
            if columnas is None:
                log.error("%s: no pude leer el encabezado de %s", inst["name"], path)
                continue

        if offset == 0:
            # Desde el inicio del archivo: saltar líneas previas y el encabezado.
            comienzo = skip + (1 if tiene_header else 0) + skip_after
            nuevas = nuevas[comienzo:]

        for raw in nuevas:
            if not raw.strip():
                continue
            try:
                vals = next(csv.reader([raw], delimiter=delim))
            except (csv.Error, StopIteration):
                stats["sin_fecha_valida"] += 1
                continue
            fila = dict(zip(columnas, vals))
            try:
                ts = parse_ts([fila[c] for c in tcolumnas], tcfg)
            except (KeyError, ValueError, IndexError):
                stats["sin_fecha_valida"] += 1
                continue
            if ts > stats["ultimo_ts"]:
                stats["ultimo_ts"] = ts   # se registra aunque el dato sea demasiado viejo para escribirse
            if ts < cutoff:
                stats["viejas"] += 1
                continue
            fields = []
            for fname, colname, kind in campos:
                rv = fila.get(colname)
                if rv is None:
                    continue
                try:
                    v = to_field(rv, kind, decimal, missing)
                except ValueError:
                    v = None
                if v is not None:
                    fields.append((fname, v))
            if not fields:
                stats["sin_campos"] += 1
                continue
            lineas_out.append(build_line(meas, tags, fields, ts))
            stats["filas"] += 1

        state[key] = nuevo_offset

    return lineas_out, stats


# ----------------------------------------------------------------- envío y cola

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Un POST redirigido se convertiría en GET y parecería exitoso: se corta."""
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise SendError(code, "redirección a %s (revisá la URL de influx.url)" % newurl)


def write_lines(infl, lineas):
    qs = {"bucket": infl["bucket"], "precision": "ns"}
    if infl.get("org"):
        qs["org"] = infl["org"]
    url = infl["url"] + "/api/v2/write?" + urllib.parse.urlencode(qs)
    body = ("\n".join(lineas) + "\n").encode("utf-8")
    req = urllib.request.Request(
        url, data=body, method="POST",
        headers={"Authorization": "Token " + infl["token"],
                 "Content-Type": "text/plain; charset=utf-8"})
    opener = urllib.request.build_opener(_NoRedirect())
    try:
        with opener.open(req, timeout=30) as resp:
            status = resp.status
            texto = resp.read().decode("utf-8", "replace")[:300]
    except urllib.error.HTTPError as e:
        detalle = e.read().decode("utf-8", "replace")[:300]
        raise SendError(e.code, detalle)
    log.info("InfluxDB respondió HTTP %s al escribir %d líneas en bucket '%s'%s",
             status, len(lineas), infl["bucket"], (" - " + texto) if texto else "")
    if status != 204:
        raise SendError(status, "se esperaba 204 (escritura aceptada); respuesta: %s" % texto)


def test_write(infl):
    """Escribe un único punto de prueba y muestra la respuesta completa."""
    linea = build_line("test_conexion", {"origen": "collector"}, [("valor", "1.0")], time.time_ns())
    print("URL:", infl["url"], "| bucket:", infl["bucket"], "| org:", infl.get("org") or "(vacío)")
    try:
        write_lines(infl, [linea])
        print("RESULTADO: escritura aceptada. Buscá la medición 'test_conexion' en el bucket.")
        return 0
    except SendError as e:
        print("RESULTADO: FALLÓ ->", e)
        return 1
    except (urllib.error.URLError, OSError) as e:
        print("RESULTADO: sin conexión ->", e)
        return 1


def spool_write(spool_dir, lineas, batch_size):
    os.makedirs(spool_dir, exist_ok=True)
    for i in range(0, len(lineas), batch_size):
        lote = lineas[i:i + batch_size]
        nombre = "%013d_%s.lp" % (int(time.time() * 1000), uuid.uuid4().hex[:8])
        destino = os.path.join(spool_dir, nombre)
        tmp = destino + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(lote) + "\n")
        os.replace(tmp, destino)


def spool_replace(spool_dir, nombre, lineas):
    """Guarda líneas en un archivo de cola con nombre fijo, reemplazando el anterior (o lo borra si no hay).
    Se usa para el dato parcial de la hora en curso: así no se acumulan copias si no hay internet."""
    os.makedirs(spool_dir, exist_ok=True)
    destino = os.path.join(spool_dir, nombre)
    if not lineas:
        if os.path.exists(destino):
            os.remove(destino)
        return
    tmp = destino + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lineas) + "\n")
    os.replace(tmp, destino)


def purge_spool(spool_dir, max_days):
    """Borra de la cola los archivos con más de max_days días (lotes sin enviar, rechazados y temporales).
    Devuelve cuántos borró. max_days <= 0 desactiva la limpieza."""
    if not max_days or max_days <= 0 or not os.path.isdir(spool_dir):
        return 0
    limite = time.time() - max_days * 86400
    borrados = 0
    for patron in ("*.lp", "*.lp.rechazado", "*.lp.tmp"):
        for path in glob.glob(os.path.join(spool_dir, patron)):
            try:
                if os.path.getmtime(path) < limite:
                    os.remove(path)
                    borrados += 1
            except OSError as e:
                log.warning("no se pudo limpiar %s (%s)", path, e)
    if borrados:
        log.warning("cola: se descartaron %d lotes con más de %g días sin poder enviarse (esos datos no se recuperan)",
                    borrados, max_days)
    return borrados


def flush_spool(spool_dir, infl):
    """Envía los lotes en cola, del más viejo al más nuevo. Devuelve (enviados, estado)."""
    enviados = 0
    for path in sorted(glob.glob(os.path.join(spool_dir, "*.lp"))):
        with open(path, "r", encoding="utf-8") as f:
            lineas = [l for l in f.read().split("\n") if l]
        try:
            write_lines(infl, lineas)
        except SendError as e:
            if e.code in (401, 403):
                log.error("token rechazado (%s). Revisá la variable de entorno del token.", e.code)
                return enviados, "auth"
            if 400 <= e.code < 500 and e.code != 429:
                log.error("lote descartado (HTTP %s): %s", e.code, e.detail)
                os.replace(path, path + ".rechazado")
                continue
            log.warning("sin envío (HTTP %s); el lote queda en cola", e.code)
            return enviados, "reintentar"
        except (urllib.error.URLError, OSError) as e:
            log.warning("sin conexión con InfluxDB (%s); el lote queda en cola", e)
            return enviados, "red"
        os.remove(path)
        enviados += 1
    return enviados, "ok"


# ----------------------------------------------------------------- ciclo

def run_cycle(cfg, dry_run):
    col = cfg["collector"]
    infl = cfg["influx"]
    state = load_state(col["state_file"])
    total = 0
    estados = []
    resumen = {}

    for inst in cfg["instruments"]:
        if not inst.get("enabled", True):
            continue
        nombre = inst["name"]
        try:
            if inst.get("type") == "licel":
                import licel
                lineas, st = licel.collect_licel(inst, state, col, build_line)
            elif inst.get("type") == "ups":
                import ups_monitor
                lineas, st = ups_monitor.collect_ups(inst, state, col, build_line)
            else:
                lineas, st = collect_instrument(inst, state, col)
        except Exception:
            log.exception("%s: error al recolectar", nombre)
            continue
        parciales = st.get("parciales") or []
        ocultas = ("archivos", "filas", "ultimo_ts", "encontrados", "parciales", "extra")
        log.info("%s: %d líneas nuevas (archivos con datos nuevos: %d, descartadas: %s)",
                 nombre, len(lineas), st["archivos"],
                 {k: v for k, v in st.items() if k not in ocultas and v} or "ninguna")

        # Último dato conocido de este equipo (persiste entre corridas)
        ultimos = state.setdefault("_ultimo_ts", {})
        if st["ultimo_ts"] > ultimos.get(nombre, 0):
            ultimos[nombre] = st["ultimo_ts"]
        campos = [("lineas_nuevas", "%di" % len(lineas)),
                  ("archivos_encontrados", "%di" % st["encontrados"])]
        campos.extend(st.get("extra") or [])
        if ultimos.get(nombre):
            seg = ultimos[nombre] // NS
            campos.append(("ultimo_dato", "%di" % seg))
            campos.append(("ultimo_dato_utc", '"%s"' % datetime.datetime.utcfromtimestamp(seg).strftime("%Y-%m-%d %H:%M:%S")))
        resumen[nombre] = {"ultimo_ts": (ultimos.get(nombre) or 0) // NS or None,
                           "lineas_nuevas": len(lineas), "encontrados": st["encontrados"]}
        etags = {"instrumento": nombre, "pc": col["pc_name"]}
        etags.update(inst.get("tags", {}))
        estados.append(build_line("estado_equipo", etags, campos, time.time_ns()))

        if dry_run:
            for l in (lineas + parciales)[:3]:
                print("  " + l)
            if parciales:
                print("  (+ %d líneas de la hora en curso)" % len(parciales))
            continue
        if lineas:
            spool_write(col["spool_dir"], lineas, col["batch_size"])
        if inst.get("type") == "licel":
            spool_replace(col["spool_dir"], "parcial_%s.lp" % nombre, parciales)
        total += len(lineas) + len(parciales)

    # Latido del recolector: si deja de llegar, el problema es la PC o el recolector, no un equipo.
    estados.append(build_line("estado_colector", {"pc": col["pc_name"]},
                              [("latido", "1i"), ("version", '"%s"' % VERSION)], time.time_ns()))
    if dry_run:
        for l in estados:
            print("  " + l)
    else:
        spool_write(col["spool_dir"], estados, col["batch_size"])

    if dry_run:
        return None

    # Primero se guarda la cola y después el estado: si se corta en el medio,
    # lo peor que pasa es un reenvío de puntos idénticos (InfluxDB los sobrescribe).
    save_state(col["state_file"], state)
    purge_spool(col["spool_dir"], col.get("queue_max_days", 3))
    enviados, estado = flush_spool(col["spool_dir"], infl)
    pendientes = len(glob.glob(os.path.join(col["spool_dir"], "*.lp")))
    log.info("ciclo: %d líneas nuevas, %d lotes enviados, %d pendientes en cola (%s)",
             total, enviados, pendientes, estado)
    return {"lineas": total, "enviados": enviados, "pendientes": pendientes,
            "estado": estado, "instrumentos": resumen}


def main():
    ap = argparse.ArgumentParser(description="Recolector SAVERNET - Nodo PILAR")
    ap.add_argument("--config", default="config.json", help="ruta a config.json")
    ap.add_argument("--pc", default=None, help="PC de esta instalación (pasivos1, pasivos2, lidar…)")
    ap.add_argument("--once", action="store_true", help="una sola pasada y sale")
    ap.add_argument("--dry-run", action="store_true", help="muestra lo que enviaría, sin enviar")
    ap.add_argument("--test", action="store_true", help="escribe un punto de prueba y muestra la respuesta de InfluxDB")
    args = ap.parse_args()

    try:
        cfg = load_config(args.config, pc=args.pc)
    except (ConfigError, ValueError, OSError) as e:
        print("Error en la configuración: %s" % e, file=sys.stderr)
        return 2

    setup_logging(cfg["collector"]["log_file"])
    if args.test:
        if not cfg["influx"]["token"]:
            print("No hay token: definí la variable de entorno %s" % cfg["influx"].get("token_env", "INFLUX_TOKEN"))
            return 2
        return test_write(cfg["influx"])
    if not args.dry_run and not cfg["influx"]["token"]:
        log.error("no hay token de InfluxDB (definí la variable de entorno %s)",
                  cfg["influx"].get("token_env", "INFLUX_TOKEN"))
        return 2

    if args.dry_run:
        args.once = True  # en modo prueba siempre una sola pasada
    log.info("Recolector SAVERNET v%s iniciado (%s)", VERSION, "una pasada" if args.once else "continuo")
    intervalo = cfg["collector"]["interval_seconds"]
    try:
        while True:
            try:
                run_cycle(cfg, args.dry_run)
            except Exception:
                log.exception("error inesperado en el ciclo")
                if args.once:
                    return 1
            if args.once:
                break
            time.sleep(intervalo)
    except KeyboardInterrupt:
        log.info("detenido por el usuario")
    return 0


if __name__ == "__main__":
    sys.exit(main())
