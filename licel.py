# -*- coding: utf-8 -*-
"""
Lector de archivos Licel (LIDAR) para el recolector SAVERNET.

Sólo usa la biblioteca estándar (corre en Python 3.8 de Windows 7).

Qué hace
--------
Los archivos Licel son un juego de disparos (p. ej. 601 disparos = 1 minuto a 10 Hz),
con varios canales (analógicos y de conteo de fotones). Esta función promedia todos los
disparos de cada hora y calcula, para cada canal, el perfil corregido en rango:

    1. promedio por disparo      = suma de todos los archivos / total de disparos
    2. analógico a voltios       = cuentas * rango / (2**bits - 1)   (fotones: cuentas por disparo)
    3. fondo                     = promedio de los últimos `bias_bins` bins, que se resta
    4. descarte del bin cero     = se eliminan los primeros `zero_bin` bins
    5. corrección de rango       = señal * altura**2     (altura en km, igual que quicklook)
    6. reducción de niveles      = se promedian `bins_per_level` bins para no subir miles de puntos

Los pasos 3 a 5 reproducen el nivel 0 de quicklook (https://github.com/FGalvagno/quicklook).
La diferencia es el paso 1: quicklook no divide por los disparos, así que su valor es el
de aquí multiplicado por los disparos de cada archivo (601).
"""
import array
import calendar
import datetime
import logging
import math
import os
import re
import statistics
import sys
import time

NS = 1000000000
log = logging.getLogger("saver")


class LicelError(Exception):
    pass


# ----------------------------------------------------------------- lectura de un archivo

def parse_header(buf):
    """Interpreta la cabecera de texto de un archivo Licel."""
    sep = buf.find(b"\r\n\r\n")
    if sep < 0:
        raise LicelError("no se encontró el fin de la cabecera (¿es un archivo Licel?)")
    lines = buf[:sep].decode("latin-1").split("\r\n")
    if len(lines) < 4:
        raise LicelError("cabecera demasiado corta")

    meta = lines[1].split()
    k = next((i for i, t in enumerate(meta) if "/" in t), None)
    if k is None or len(meta) < k + 4:
        raise LicelError("no se encontró la fecha en la línea 2 de la cabecera")
    fmt = "%d/%m/%Y %H:%M:%S"
    start = datetime.datetime.strptime(meta[k] + " " + meta[k + 1], fmt)
    end = datetime.datetime.strptime(meta[k + 2] + " " + meta[k + 3], fmt)

    l3 = lines[2].split()
    rep = float(l3[1]) if len(l3) > 1 else float("nan")
    n_decl = int(l3[4]) if len(l3) > 4 else None

    channels = []
    for ln in lines[3:]:
        t = ln.split()
        if len(t) < 16:
            continue
        wave_txt = t[7]
        m = re.match(r"0*(\d+)\.?(\w?)", wave_txt)
        channels.append({
            "key": "%s_L%d" % (t[15], int(t[2])),
            "active": t[0] != "0",
            "analog": int(t[1]) == 0,
            "laser": int(t[2]),
            "bins": int(t[3]),
            "hv": float(t[5]),
            "res": float(t[6]),
            "lambda": m.group(1) if m else wave_txt,
            "pol": (m.group(2) if m else "") or "x",
            "bits": int(t[12]),
            "shots": int(t[13]),
            "range": float(t[14]),
        })
    if n_decl is not None and n_decl != len(channels):
        raise LicelError("la cabecera declara %d canales y se leyeron %d" % (n_decl, len(channels)))
    return {"start": start, "end": end, "rep": rep, "channels": channels, "data_offset": sep + 4}


def read_channels(buf, hdr):
    """Devuelve una lista de arrays de enteros (uno por canal, en el orden de la cabecera)."""
    data = memoryview(buf)[hdr["data_offset"]:]
    need = sum(4 * c["bins"] + 2 for c in hdr["channels"])
    if len(data) < need - 2:
        raise LicelError("archivo incompleto: faltan %d bytes" % (need - 2 - len(data)))
    out, p = [], 0
    for c in hdr["channels"]:
        a = array.array("i")
        if a.itemsize != 4:
            raise LicelError("este Python no tiene enteros de 4 bytes")
        a.frombytes(data[p:p + 4 * c["bins"]].tobytes())
        if sys.byteorder == "big":
            a.byteswap()
        out.append(a)
        p += 4 * c["bins"] + 2   # 2 bytes (CR LF) separan los bloques
    return out


def to_epoch(dt, utc_offset_hours):
    return calendar.timegm(dt.timetuple()) - int(round(utc_offset_hours * 3600))


# ----------------------------------------------------------------- cálculo

def corrected_profile(counts_sum, shots, ch, zero_bin, bias_bins, bins_per_level, max_height_m):
    """Perfil corregido en rango de un canal a partir de la suma de todos los disparos.
    Devuelve (niveles, fondo, ruido); niveles = [(altura_m, valor), ...]."""
    per_shot = [v / shots for v in counts_sum]
    if ch["analog"]:
        k = ch["range"] / float(2 ** ch["bits"] - 1)       # voltios por cuenta
        per_shot = [v * k for v in per_shot]
    tail = per_shot[-bias_bins:] if bias_bins < len(per_shot) else per_shot
    fondo = sum(tail) / len(tail)
    ruido = statistics.pstdev(tail) if len(tail) > 1 else 0.0

    res = ch["res"]
    trimmed = per_shot[zero_bin:]
    n_lev = int(max_height_m // (bins_per_level * res))
    niveles = []
    for j in range(n_lev):
        a, b = j * bins_per_level, (j + 1) * bins_per_level
        if b > len(trimmed):
            break
        acc = 0.0
        for i in range(a, b):
            h_km = (i + 1) * res / 1000.0                    # el primer bin retenido está a 1 resolución
            acc += (trimmed[i] - fondo) * h_km * h_km
        altura_m = (a + (bins_per_level + 1) / 2.0) * res     # promedio de las alturas del bloque
        niveles.append((altura_m, acc / bins_per_level))
    return niveles, fondo, ruido


def hour_lines(files, h, inst, tags, build_line, desfase=None):
    """Líneas de InfluxDB del promedio de una hora. files = [(inicio, fin, ruta), ...]"""
    zb = int(inst.get("zero_bin", 0))
    zbo = inst.get("zero_bins", {}) or {}
    bias_bins = int(inst.get("bias_bins", 500))
    bpl = int(inst.get("bins_per_level", 16))
    max_h = float(inst.get("max_height_m", 15000))
    want = inst.get("channels") or None
    meas = inst.get("measurement", "lidar")

    acc, rep, n_ok = {}, None, 0
    for _s, _e, path in files:
        try:
            with open(path, "rb") as f:
                buf = f.read()
            hdr = parse_header(buf)
            arrays = read_channels(buf, hdr)
        except (LicelError, OSError, ValueError) as ex:
            log.warning("%s: archivo omitido (%s)", path, ex)
            continue
        n_ok += 1
        if rep is None:
            rep = hdr["rep"]
        for ch, arr in zip(hdr["channels"], arrays):
            if not ch["active"] or ch["shots"] <= 0 or (want and ch["key"] not in want):
                continue
            a = acc.get(ch["key"])
            if a is None:
                acc[ch["key"]] = {"ch": ch, "sum": list(arr), "shots": ch["shots"], "n": 1}
            elif len(a["sum"]) == len(arr):
                a["sum"] = [x + y for x, y in zip(a["sum"], arr)]
                a["shots"] += ch["shots"]
                a["n"] += 1

    ts_ns = h * NS
    lineas = []
    for key in sorted(acc):
        a = acc[key]
        ch = a["ch"]
        niveles, fondo, ruido = corrected_profile(a["sum"], a["shots"], ch, int(zbo.get(key, zb)),
                                                  bias_bins, bpl, max_h)
        t = dict(tags)
        t.update({"canal": key, "modo": "analogico" if ch["analog"] else "fotones",
                  "lambda_nm": ch["lambda"], "pol": ch["pol"]})
        for altura_m, valor in niveles:
            if math.isnan(valor) or math.isinf(valor):
                continue
            tn = dict(t)
            tn["nivel"] = "%05d" % int(round(altura_m))
            lineas.append(build_line(meas + "_perfil", tn,
                                     [("altura_m", repr(round(altura_m, 2))), ("rcs", repr(valor))], ts_ns))
        campos = [("archivos", "%di" % a["n"]), ("disparos", "%di" % a["shots"]),
                  ("hv_pmt_v", repr(ch["hv"])), ("fondo", repr(fondo)), ("ruido", repr(ruido)),
                  ("resolucion_m", repr(ch["res"]))]
        if rep is not None and not math.isnan(rep):
            campos.append(("frecuencia_laser_hz", repr(rep)))
        lineas.append(build_line(meas + "_hora", t, campos, ts_ns))
    return lineas, n_ok


# ----------------------------------------------------------------- recolección

_FOLDER_RE = re.compile(r"^\d{8}$")
_HDR_CACHE = {}


def _header_of(path):
    """Cabecera de un archivo (con caché: los archivos Licel no cambian una vez escritos)."""
    c = _HDR_CACHE.get(path)
    if c is not None:
        return c
    try:
        with open(path, "rb") as f:
            hdr = parse_header(f.read(16384))
    except (LicelError, OSError, ValueError):
        return None          # archivo todavía incompleto o ajeno: no se guarda en caché
    _HDR_CACHE[path] = hdr
    return hdr


def collect_licel(inst, state, col, build_line):
    """Recolecta un LIDAR Licel. Devuelve (lineas_finales, stats). stats['parciales'] trae las
    líneas de la hora en curso, que se reemplazan en cada pasada (no se acumulan en la cola)."""
    name = inst["name"]
    base = inst["_patrones"][0]
    prefix = inst.get("file_prefix", "")
    off_h = float(inst.get("utc_offset_hours", 0))
    min_files = int(inst.get("min_files", 5))
    catchup = int(inst.get("catchup_hours", 24))
    folders_back = int(inst.get("folders_back", 3))
    grace = int(inst.get("grace_seconds", 180))
    file_re = re.compile(r"^%s[^.\s]*\.\d+$" % re.escape(prefix))

    tags = {"instrumento": name}
    tags.update(inst.get("tags", {}))
    stats = {"archivos": 0, "filas": 0, "sin_fecha_valida": 0, "viejas": 0, "sin_campos": 0,
             "ultimo_ts": 0, "encontrados": 0, "parciales": [], "extra": []}

    now = time.time()
    cur_h = int(now // 3600) * 3600
    lid = state.setdefault("_lidar", {})
    first_h = cur_h - catchup * 3600
    if lid.get(name) is not None:
        first_h = max(first_h, int(lid[name]) + 3600)
    dias = col.get("skip_older_than_days")
    if dias:
        first_h = max(first_h, (int((now - dias * 86400) // 3600) + 1) * 3600)

    try:
        carpetas = sorted(d for d in os.listdir(base)
                          if _FOLDER_RE.match(d) and os.path.isdir(os.path.join(base, d)))
    except OSError as ex:
        log.warning("%s: no se puede leer la carpeta %s (%s)", name, base, ex)
        return [], stats
    carpetas = [os.path.join(base, d) for d in carpetas[-folders_back:]]

    # Se recorren los archivos del más nuevo al más viejo (los nombres ordenan por fecha y hora)
    entradas, newest, fin = [], None, False
    for carpeta in reversed(carpetas):
        nombres = sorted((f for f in os.listdir(carpeta) if file_re.match(f)), reverse=True)
        stats["encontrados"] += len(nombres)
        for f in nombres:
            path = os.path.join(carpeta, f)
            hdr = _header_of(path)
            if hdr is None:
                continue
            s, e = to_epoch(hdr["start"], off_h), to_epoch(hdr["end"], off_h)
            if newest is None:
                newest = (e, path)
            if s < first_h - 7200:
                fin = True
                break
            entradas.append((s, e, path))
        if fin:
            break

    if newest is None:
        return [], stats
    stats["ultimo_ts"] = int(newest[0]) * NS
    try:
        desfase = int(round(os.path.getmtime(newest[1]) - newest[0]))
        stats["extra"].append(("desfase_reloj_s", "%di" % desfase))
        if abs(desfase) > 1800:
            log.warning("%s: la hora del archivo más nuevo difiere %d s de su fecha de modificación; "
                        "revisá utc_offset_hours (hoy %s)", name, desfase, off_h)
    except OSError:
        pass

    por_hora = {}
    for s, e, p in entradas:
        por_hora.setdefault(int(s // 3600) * 3600, []).append((s, e, p))

    lineas, ultimo_completo = [], None
    for h in range(first_h, cur_h + 1, 3600):
        completa = now >= h + 3600 + grace
        archivos = sorted(por_hora.get(h, []))
        if completa:
            ultimo_completo = h
        if len(archivos) < (1 if completa else min_files):
            continue
        ls, n_ok = hour_lines(archivos, h, inst, tags, build_line)
        stats["archivos"] += n_ok
        stats["filas"] += len(ls)
        if completa:
            lineas.extend(ls)
            log.info("%s: hora %s UTC completa (%d archivos, %d líneas)", name,
                     datetime.datetime.utcfromtimestamp(h).strftime("%Y-%m-%d %H:%M"), n_ok, len(ls))
        else:
            stats["parciales"].extend(ls)
    if ultimo_completo is not None:
        lid[name] = ultimo_completo
    return lineas, stats
