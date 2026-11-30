# -*- coding: utf-8 -*-
"""
UPS (Eaton 9SX por USB) para el recolector SAVERNET.

Fuentes de datos (campo "source" del equipo):
  - "nut":     servidor NUT (Network UPS Tools, driver usbhid-ups) en host:puerto (por defecto 127.0.0.1:3493).
               Da todo: tensiones, frecuencias, carga, autonomía, temperatura, alarmas.
  - "windows": la batería que Windows ve por USB (WMI Win32_Battery). No hay que instalar nada, pero sólo da
               carga %, autonomía y si está en red o en batería.
  - "auto" (por defecto): NUT si responde; si no hay servidor NUT, Windows.

Qué manda a InfluxDB:
  - "ups" (o el "measurement" del equipo): un punto por ciclo con la última lectura y, del período desde el
    ciclo anterior, la tensión de entrada mínima y máxima, la carga máxima y los segundos en batería.
  - "ups_evento": un punto por cada cambio de estado (corte y vuelta de la energía con su duración, batería
    baja, sobrecarga, bypass, alarma, reemplazar batería, pérdida y vuelta de la comunicación, autotest).

Entre ciclos (cada 5 min) un hilo consulta la UPS cada "poll_seconds" (10 s por defecto), así un corte de luz
corto no se pierde. Con --once no hay hilo: sólo se compara con la lectura de la corrida anterior.

Sólo usa la biblioteca estándar (Python 3.8 / Windows 7).
"""
import json
import logging
import socket
import subprocess
import sys
import threading
import time

log = logging.getLogger("saver")
NS = 1000000000

# Variables de NUT que se envían por defecto: nombre del campo en InfluxDB -> variable de NUT
CAMPOS_NUT = {
    "bateria_carga_pct": "battery.charge",
    "bateria_autonomia_s": "battery.runtime",
    "bateria_v": "battery.voltage",
    "entrada_v": "input.voltage",
    "entrada_hz": "input.frequency",
    "salida_v": "output.voltage",
    "salida_hz": "output.frequency",
    "salida_a": "output.current",
    "carga_pct": "ups.load",
    "potencia_w": "ups.realpower",
    "potencia_va": "ups.power",
    "temperatura_c": "ups.temperature",
    "temperatura_ambiente_c": "ambient.temperature",
    "bypass_v": "input.bypass.voltage",
    "bypass_hz": "input.bypass.frequency",
    "factor_potencia": "output.powerfactor",
    "eficiencia_pct": "ups.efficiency",
    "cargador": "battery.charger.status",
    "alarma": "ups.alarm",
    "autotest": "ups.test.result",
}

# Valores que la UPS usa para "sin dato" (la 9SX informa battery.runtime = 65535 cuando no puede estimarla)
SIN_DATO = {"battery.runtime": ("65535",)}

# Banderas de ups.status que generan evento al aparecer y al desaparecer: bandera -> (tipo, descripción)
BANDERAS = {
    "LB": ("bateria_baja", "batería baja"),
    "RB": ("reemplazar_bateria", "la UPS pide reemplazar la batería"),
    "OVER": ("sobrecarga", "sobrecarga en la salida"),
    "BYPASS": ("bypass", "en bypass (la carga no está protegida)"),
    "ALARM": ("alarma", "alarma"),
    "FSD": ("apagado_forzado", "apagado forzado"),
    "OFF": ("salida_apagada", "salida apagada"),
    "TRIM": ("reduccion_tension", "reduciendo tensión de entrada alta"),
    "BOOST": ("elevacion_tension", "elevando tensión de entrada baja"),
    "CAL": ("calibracion", "calibración de batería"),
}

_CREATE_NO_WINDOW = 0x08000000


class SinComunicacion(Exception):
    pass


class SinServidorNut(SinComunicacion):
    """No hay nada escuchando en host:puerto (NUT no instalado o apagado)."""


# ----------------------------------------------------------------- fuentes

def leer_nut(host, port, ups, timeout=5.0):
    """Devuelve (nombre_ups, {variable: valor}) leyendo 'LIST VAR' del servidor NUT."""
    try:
        s = socket.create_connection((host, port), timeout=timeout)
    except (ConnectionRefusedError, socket.timeout) as e:
        raise SinServidorNut("no responde el servidor NUT en %s:%s (%s)" % (host, port, e))
    except OSError as e:
        raise SinServidorNut("no se pudo conectar a NUT en %s:%s (%s)" % (host, port, e))
    try:
        s.settimeout(timeout)
        f = s.makefile("rwb")

        def cmd(c):
            f.write((c + "\n").encode("ascii"))
            f.flush()

        def linea():
            l = f.readline()
            if not l:
                raise SinComunicacion("NUT cerró la conexión")
            return l.decode("utf-8", "replace").rstrip("\r\n")

        if not ups:                       # sin nombre: el primero que publique el servidor
            cmd("LIST UPS")
            l = linea()
            if l.startswith("ERR"):
                raise SinComunicacion("NUT: %s" % l)
            while True:
                l = linea()
                if l.startswith("UPS ") and not ups:
                    ups = l.split()[1]
                if l.startswith("END LIST UPS"):
                    break
            if not ups:
                raise SinComunicacion("el servidor NUT no tiene ninguna UPS configurada")

        cmd("LIST VAR %s" % ups)
        l = linea()
        if l.startswith("ERR"):
            # DATA-STALE / DRIVER-NOT-CONNECTED: NUT anda pero no ve la UPS (cable USB, driver)
            raise SinComunicacion("NUT respondió %s para la UPS '%s'" % (l[4:], ups))
        vals = {}
        while True:
            l = linea()
            if l.startswith("END LIST VAR"):
                break
            if l.startswith("VAR "):
                partes = l.split(" ", 3)        # VAR <ups> <variable> "<valor>"
                if len(partes) == 4:
                    vals[partes[2]] = partes[3].strip().strip('"').replace('\\"', '"')
        try:
            cmd("LOGOUT")
        except OSError:
            pass
        return ups, vals
    except socket.timeout:
        raise SinComunicacion("NUT no contestó a tiempo")
    except OSError as e:
        raise SinComunicacion("error hablando con NUT: %s" % e)
    finally:
        try:
            s.close()
        except OSError:
            pass


def _correr(args, timeout=20):
    kw = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "timeout": timeout}
    if sys.platform == "win32":
        kw["creationflags"] = _CREATE_NO_WINDOW     # sin ventana de consola en la aplicación de bandeja
    r = subprocess.run(args, **kw)
    return r.stdout.decode("cp850", "replace")


def leer_windows():
    """Batería que Windows ve por USB (WMI Win32_Battery). Devuelve variables con nombres de NUT."""
    if sys.platform != "win32":
        raise SinComunicacion("la fuente 'windows' sólo funciona en Windows")
    props = "BatteryStatus,EstimatedChargeRemaining,EstimatedRunTime,Name"
    d = {}
    try:
        txt = _correr(["wmic", "path", "Win32_Battery", "get", props, "/format:list"])
        for l in txt.splitlines():
            if "=" in l:
                k, v = l.split("=", 1)
                if v.strip() and k.strip() not in d:
                    d[k.strip()] = v.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    if not d:   # Windows sin wmic: PowerShell
        try:
            txt = _correr(["powershell", "-NoProfile", "-Command",
                           "Get-WmiObject Win32_Battery | Select-Object -First 1 %s | ConvertTo-Json" % props])
            j = json.loads(txt) if txt.strip() else {}
            d = dict((k, str(v)) for k, v in j.items() if v is not None)
        except (OSError, subprocess.SubprocessError, ValueError):
            pass
    if not d.get("BatteryStatus"):
        raise SinComunicacion("Windows no ve ninguna batería/UPS por USB")
    vals = {"device.model": d.get("Name", "")}
    st = int(d["BatteryStatus"])
    # 1 = descargando (en batería), 2 = conectada a la red; 3..9 son variantes de carga
    vals["ups.status"] = "OB DISCHRG" if st == 1 else ("OL CHRG" if st in (6, 7, 8, 9) else "OL")
    if st == 4:
        vals["ups.status"] += " LB"
    if d.get("EstimatedChargeRemaining"):
        vals["battery.charge"] = d["EstimatedChargeRemaining"]
    rt = d.get("EstimatedRunTime")
    if rt and int(rt) < 71582788:           # 71582788 = "desconocido / en red"
        vals["battery.runtime"] = str(int(rt) * 60)
    return "windows", vals


# ----------------------------------------------------------------- muestreo continuo

def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


class Muestreador(object):
    """Lee la UPS, detecta cambios de estado y acumula estadísticas entre ciclos del recolector."""

    def __init__(self, inst, previo):
        self.cfg = inst
        self.nombre = inst["name"]
        self.lock = threading.Lock()
        self.eventos = []
        self.ultima = None             # (ts_ns, vals, fuente)
        self.ultimo_ok = 0
        self.error = ""
        previo = previo or {}
        self.banderas = set(previo.get("banderas", []))
        self.en_bateria = previo.get("en_bateria")
        self.ob_desde = previo.get("ob_desde")
        self.comm = previo.get("comm")
        self.autotest = previo.get("autotest")
        self.fuente_auto = None
        self._reset_stats()
        self.hilo = None
        self.parar = threading.Event()

    def clave(self):
        c = self.cfg
        return (c.get("source", "auto"), c.get("host", "127.0.0.1"), int(c.get("port", 3493)), c.get("ups", ""))

    def _reset_stats(self):
        self.stats = {"vin_min": None, "vin_max": None, "carga_max": None, "seg_bateria": 0.0,
                      "muestras": 0, "t_prev": None}

    def exportar(self):
        return {"banderas": sorted(self.banderas), "en_bateria": self.en_bateria, "ob_desde": self.ob_desde,
                "comm": self.comm, "autotest": self.autotest}

    # -- lectura
    def _leer(self):
        c = self.cfg
        fuente = c.get("source", "auto")
        host, port, ups = c.get("host", "127.0.0.1"), int(c.get("port", 3493)), c.get("ups", "")
        if fuente == "nut":
            n, v = leer_nut(host, port, ups)
            return "nut", v
        if fuente == "windows":
            return "windows", leer_windows()[1]
        try:                               # auto
            n, v = leer_nut(host, port, ups)
            return "nut", v
        except SinServidorNut as e:
            if self.fuente_auto != "windows":
                log.info("%s: %s; se usa la batería de Windows", self.nombre, e)
            self.fuente_auto = "windows"
            return "windows", leer_windows()[1]

    def _evento(self, ts, tipo, activo, descripcion, extra=None):
        campos = [("activo", "true" if activo else "false"),
                  ("descripcion", '"%s"' % descripcion.replace("\\", "\\\\").replace('"', '\\"'))]
        campos.extend(extra or [])
        self.eventos.append((ts, tipo, campos))
        log.warning("%s: %s", self.nombre, descripcion)

    def muestrear(self):
        ahora = time.time()
        ts = int(ahora * NS)
        with self.lock:
            try:
                fuente, vals = self._leer()
            except SinComunicacion as e:
                self.error = str(e)
                if self.comm is not False:
                    self._evento(ts, "comunicacion", False, "sin comunicación con la UPS: %s" % e)
                self.comm = False
                self.stats["t_prev"] = None
                return False
            self.error = ""
            if self.comm is False:
                self._evento(ts, "comunicacion", True, "vuelve la comunicación con la UPS")
            self.comm = True
            self.ultima = (ts, vals, fuente)
            self.ultimo_ok = ts
            self._estado(ts, ahora, vals)
            return True

    def _estado(self, ts, ahora, vals):
        tokens = set(vals.get("ups.status", "").split())
        ob = "OB" in tokens
        # Estadísticas del período
        st = self.stats
        if st["t_prev"] is not None and self.en_bateria:
            st["seg_bateria"] += min(ahora - st["t_prev"], 3600)   # tiempo desde la muestra anterior, si estaba en batería
        st["t_prev"] = ahora
        st["muestras"] += 1
        vin, carga = _num(vals.get("input.voltage")), _num(vals.get("ups.load"))
        if vin is not None:
            st["vin_min"] = vin if st["vin_min"] is None else min(st["vin_min"], vin)
            st["vin_max"] = vin if st["vin_max"] is None else max(st["vin_max"], vin)
        if carga is not None:
            st["carga_max"] = carga if st["carga_max"] is None else max(st["carga_max"], carga)

        # Corte / vuelta de la energía
        if "OB" in tokens or "OL" in tokens:
            if ob and self.en_bateria is not True:
                self.ob_desde = ahora
                self._evento(ts, "corte_energia", True, "corte de energía: la UPS pasa a batería (carga %s %%)"
                             % vals.get("battery.charge", "?"))
            elif not ob and self.en_bateria is True:
                extra = []
                desc = "vuelve la energía de red"
                if self.ob_desde:
                    dur = int(round(ahora - self.ob_desde))
                    extra.append(("duracion_s", "%di" % dur))
                    desc += " después de %d min %d s en batería" % (dur // 60, dur % 60)
                self._evento(ts, "corte_energia", False, desc, extra)
                self.ob_desde = None
            self.en_bateria = ob

        # Demás banderas
        for flag, (tipo, txt) in BANDERAS.items():
            if flag in tokens and flag not in self.banderas:
                if flag == "ALARM" and vals.get("ups.alarm"):
                    txt += ": " + vals["ups.alarm"]
                self._evento(ts, tipo, True, "UPS: " + txt)
            elif flag not in tokens and flag in self.banderas:
                self._evento(ts, tipo, False, "UPS: terminó: " + txt)
        self.banderas = set(f for f in BANDERAS if f in tokens)

        # Resultado del autotest
        at = vals.get("ups.test.result")
        if at and self.autotest is not None and at != self.autotest:
            self._evento(ts, "autotest", "fail" not in at.lower(), "autotest de la UPS: %s" % at)
        if at:
            self.autotest = at

    # -- hilo
    def iniciar_hilo(self):
        if self.hilo and self.hilo.is_alive():
            return
        cada = float(self.cfg.get("poll_seconds", 10))
        if cada <= 0:
            return

        def _loop():
            while not self.parar.wait(cada):
                try:
                    self.muestrear()
                except Exception:
                    log.exception("%s: error en el muestreo", self.nombre)
        self.hilo = threading.Thread(target=_loop, name="ups_%s" % self.nombre, daemon=True)
        self.hilo.start()

    def detener(self):
        self.parar.set()

    def vaciar(self):
        """Devuelve (eventos, stats, ultima) del período y empieza uno nuevo."""
        with self.lock:
            ev, st, ul = self.eventos, self.stats, self.ultima
            self.eventos = []
            t_prev = st["t_prev"]
            self._reset_stats()
            self.stats["t_prev"] = t_prev
            return ev, st, ul


_muestreadores = {}


def _muestreador(inst, state):
    m = _muestreadores.get(inst["name"])
    previo = state.get("_ups", {}).get(inst["name"])
    if m is not None and m.clave() != Muestreador(inst, previo).clave():
        m.detener()
        m = None
    if m is None:
        m = Muestreador(inst, previo)
        _muestreadores[inst["name"]] = m
    m.cfg = inst
    return m


# ----------------------------------------------------------------- integración con el recolector

def _campo(v):
    n = _num(v)
    if n is not None:
        return repr(n)
    return '"%s"' % str(v).replace("\\", "\\\\").replace('"', '\\"')


def collect_ups(inst, state, col, build_line):
    """Misma interfaz que licel.collect_licel: devuelve (líneas, estadísticas)."""
    m = _muestreador(inst, state)
    m.muestrear()                 # lectura de este ciclo (además de las del hilo)
    m.iniciar_hilo()
    eventos, st, ultima = m.vaciar()
    state.setdefault("_ups", {})[inst["name"]] = m.exportar()

    meas = inst.get("measurement", "ups")
    tags = {"instrumento": inst["name"]}
    tags.update(inst.get("tags", {}))
    lineas = []
    stats = {"archivos": 0, "filas": 0, "ultimo_ts": m.ultimo_ok, "encontrados": 1 if m.comm else 0,
             "extra": [("ups_comunicacion", "true" if m.comm else "false")]}

    if ultima and m.comm:
        ts, vals, fuente = ultima
        mapa = inst.get("fields") or CAMPOS_NUT
        campos = []
        for nombre, var in mapa.items():
            if vals.get(var, "") != "" and vals[var] not in SIN_DATO.get(var, ()):
                campos.append((nombre, _campo(vals[var])))
        estado = vals.get("ups.status", "")
        tokens = estado.split()
        campos += [("estado", _campo(estado)),
                   ("en_red", "true" if "OL" in tokens else "false"),
                   ("en_bateria", "true" if "OB" in tokens else "false"),
                   ("bateria_baja", "true" if "LB" in tokens else "false"),
                   ("reemplazar_bateria", "true" if "RB" in tokens else "false"),
                   ("sobrecarga", "true" if "OVER" in tokens else "false"),
                   ("bypass", "true" if "BYPASS" in tokens else "false"),
                   ("fuente", _campo(fuente)),
                   ("seg_en_bateria", "%di" % int(round(st["seg_bateria"]))),
                   ("muestras", "%di" % st["muestras"])]
        if st["vin_min"] is not None:
            campos += [("entrada_v_min", repr(st["vin_min"])), ("entrada_v_max", repr(st["vin_max"]))]
        if st["carga_max"] is not None:
            campos.append(("carga_max_pct", repr(st["carga_max"])))
        lineas.append(build_line(meas, tags, campos, ts))
        stats["filas"] = 1
        stats["extra"].append(("ups_estado", _campo(estado)))
    elif m.error:
        stats["extra"].append(("ups_error", _campo(m.error[:200])))

    etags = dict(tags)
    for ts, tipo, campos in eventos:
        lineas.append(build_line(meas + "_evento", dict(etags, tipo=tipo), campos, ts))
    if eventos:
        log.info("%s: %d eventos de la UPS en este ciclo", inst["name"], len(eventos))
    return lineas, stats


def main():
    """Prueba rápida sin InfluxDB: python ups_monitor.py [auto|nut|windows] [host] [ups]"""
    logging.basicConfig(level=logging.INFO, format="%(message)s")
    fuente = sys.argv[1] if len(sys.argv) > 1 else "auto"
    inst = {"name": "ups", "source": fuente, "host": sys.argv[2] if len(sys.argv) > 2 else "127.0.0.1",
            "ups": sys.argv[3] if len(sys.argv) > 3 else ""}
    m = Muestreador(inst, None)
    if not m.muestrear():
        print("SIN COMUNICACIÓN:", m.error)
        return 1
    ts, vals, f = m.ultima
    print("Fuente:", f)
    for k in sorted(vals):
        print("  %-32s %s" % (k, vals[k]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
