# -*- coding: utf-8 -*-
"""
Ventana de configuración de SAVER (tkinter). Edita el archivo config_*.json con el que se inició el programa.

Pestañas: Envío (InfluxDB) · Recolección (intervalos y límites) · Equipos (activar, rutas, parámetros).
Al guardar se valida todo, se deja una copia (.bak) del archivo anterior y se aplica sin reiniciar.
"""
import contextlib
import copy
import io
import json
import logging
import os
import shutil
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

import collector

log = logging.getLogger("saver")


# ----------------------------------------------------------------- archivo de configuración

def load_raw(path):
    with open(path, "r", encoding="utf-8-sig") as f:
        return json.load(f)


def save_raw(path, raw):
    """Escribe el JSON de forma atómica y deja el anterior como <archivo>.bak"""
    texto = json.dumps(raw, indent=2, ensure_ascii=False) + "\n"
    if os.path.isfile(path):
        shutil.copyfile(path, path + ".bak")
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(texto)
    os.replace(tmp, path)


def validar(path, raw, pc=None):
    """Valida un diccionario de configuración con el mismo cargador que usa el programa.
    Devuelve None si está bien, o el texto del error."""
    carpeta = os.path.dirname(os.path.abspath(path))
    tmp = os.path.join(carpeta, ".config_validacion.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(raw, f)
        collector.load_config(tmp, pc=pc)
        return None
    except (collector.ConfigError, ValueError, OSError, KeyError, TypeError) as e:
        return str(e)
    finally:
        try:
            os.remove(tmp)
        except OSError:
            pass


def path_text(p):
    return " | ".join(p) if isinstance(p, list) else str(p)


def path_value(t):
    partes = [x.strip() for x in t.split("|") if x.strip()]
    if not partes:
        raise ValueError("la ruta no puede estar vacía")
    return partes if len(partes) > 1 else partes[0]


# Parámetros editables de cada equipo: (etiqueta, ruta dentro del instrumento, tipo, obligatorio, sólo_licel)
def _specs(inst):
    licel = inst.get("type") == "licel"
    if inst.get("type") == "ups":
        return [("Fuente: auto, nut o windows", ("source",), str, False),
                ("Servidor NUT (vacío = 127.0.0.1)", ("host",), str, False),
                ("Puerto NUT (vacío = 3493)", ("port",), int, False),
                ("Nombre de la UPS en NUT (vacío = la primera)", ("ups",), str, False),
                ("Consultar la UPS cada (s; 0 = sólo una vez por ciclo)", ("poll_seconds",), float, False),
                ("Avisar si no hay datos hace más de (min; vacío = valor general)", ("stale_minutes",), float, False)]
    s = []
    if licel:
        s.append(("Hora de los archivos (horas respecto de UTC, p. ej. -3)", ("utc_offset_hours",), float, True))
    else:
        s.append(("Hora de los datos (horas respecto de UTC, p. ej. -3)", ("timestamp", "utc_offset_hours"), float, False))
        s.append(("Leer sólo los N archivos más nuevos (vacío = todos)", ("newest_files",), int, False))
    s.append(("Avisar si no hay datos hace más de (min; vacío = valor general)", ("stale_minutes",), float, False))
    if licel:
        s += [("Prefijo de los archivos", ("file_prefix",), str, False),
              ("Bin cero (bins que se descartan al inicio)", ("zero_bin",), int, True),
              ("Bins de fondo (al final del perfil)", ("bias_bins",), int, True),
              ("Bins promediados por nivel enviado", ("bins_per_level",), int, True),
              ("Altura máxima enviada (m)", ("max_height_m",), float, True),
              ("Archivos mínimos para enviar la hora en curso", ("min_files",), int, True),
              ("Horas a recuperar al iniciar", ("catchup_hours",), int, True),
              ("Gracia para cerrar una hora (s)", ("grace_seconds",), int, True),
              ("Carpetas diarias a revisar", ("folders_back",), int, True)]
    return s


def _get(d, ruta):
    for k in ruta:
        if not isinstance(d, dict) or k not in d:
            return None
        d = d[k]
    return d


def _set(d, ruta, valor):
    for k in ruta[:-1]:
        d = d.setdefault(k, {})
    if valor is None:
        d.pop(ruta[-1], None)
    else:
        d[ruta[-1]] = valor


def _fmt(v):
    if v is None:
        return ""
    if isinstance(v, float) and v == int(v):
        return str(int(v))
    return str(v)


class _Modal(tk.Toplevel):
    def __init__(self, parent, titulo):
        tk.Toplevel.__init__(self, parent)
        self.title(titulo)
        self.transient(parent)
        self.resizable(False, False)

    def centrar(self, parent):
        self.update_idletasks()
        x = parent.winfo_rootx() + max(0, (parent.winfo_width() - self.winfo_width()) // 2)
        y = parent.winfo_rooty() + max(0, (parent.winfo_height() - self.winfo_height()) // 3)
        self.geometry("+%d+%d" % (x, y))
        self.grab_set()


# ----------------------------------------------------------------- editor de un equipo

class InstrumentDialog(_Modal):
    def __init__(self, parent, inst):
        _Modal.__init__(self, parent, "Equipo: %s" % inst.get("name", "?"))
        self.inst = inst
        self.result = None
        f = ttk.Frame(self, padding=12)
        f.pack(fill="both", expand=True)
        r = 0
        self.v_path = tk.StringVar(value=path_text(inst.get("path", "")))
        if inst.get("type") != "ups":              # la UPS no lee archivos
            ttk.Label(f, text="Ruta de los archivos (varias separadas por  |  ; se admite * y ?)").grid(row=r, column=0, columnspan=3, sticky="w")
            r += 1
            ttk.Entry(f, textvariable=self.v_path, width=70).grid(row=r, column=0, columnspan=2, sticky="we")
            ttk.Button(f, text="Examinar…", command=self.browse).grid(row=r, column=2, padx=(6, 0))
            r += 1
        self.vars = []
        for etiqueta, ruta, tipo, obligatorio in _specs(inst):
            ttk.Label(f, text=etiqueta).grid(row=r, column=0, columnspan=2, sticky="w", pady=(8, 0))
            v = tk.StringVar(value=_fmt(_get(inst, ruta)))
            ttk.Entry(f, textvariable=v, width=14).grid(row=r, column=2, sticky="e", pady=(8, 0))
            self.vars.append((etiqueta, ruta, tipo, obligatorio, v))
            r += 1
        b = ttk.Frame(f)
        b.grid(row=r, column=0, columnspan=3, sticky="e", pady=(14, 0))
        ttk.Button(b, text="Aceptar", command=self.ok).pack(side="left", padx=4)
        ttk.Button(b, text="Cancelar", command=self.destroy).pack(side="left")
        self.bind("<Return>", lambda e: self.ok())
        self.bind("<Escape>", lambda e: self.destroy())
        self.centrar(parent)

    def browse(self):
        if self.inst.get("type") == "licel":
            d = filedialog.askdirectory(parent=self, title="Carpeta que contiene las carpetas diarias (AAAAMMDD)")
            if d:
                self.v_path.set(d)
        else:
            d = filedialog.askopenfilename(parent=self, title="Archivo de datos (después se puede editar con * para varios)")
            if d:
                self.v_path.set(d)

    def ok(self):
        nuevo = copy.deepcopy(self.inst)
        try:
            if self.inst.get("type") != "ups":
                nuevo["path"] = path_value(self.v_path.get())
            for etiqueta, ruta, tipo, obligatorio, v in self.vars:
                t = v.get().strip()
                if not t:
                    if obligatorio:
                        raise ValueError("falta completar: %s" % etiqueta)
                    _set(nuevo, ruta, None)
                    continue
                try:
                    val = tipo(t.replace(",", ".")) if tipo is not str else t
                except ValueError:
                    raise ValueError("valor inválido en «%s»: %s" % (etiqueta, t))
                if tipo is float and val == int(val):
                    val = int(val)
                _set(nuevo, ruta, val)
        except ValueError as e:
            messagebox.showerror("Equipo", str(e), parent=self)
            return
        self.result = nuevo
        self.destroy()


class JsonDialog(_Modal):
    """Editor de texto para el JSON completo de un equipo (opciones avanzadas: columnas, formatos, etc.)."""

    def __init__(self, parent, titulo, texto):
        _Modal.__init__(self, parent, titulo)
        self.resizable(True, True)
        self.result = None
        f = ttk.Frame(self, padding=8)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Editá el JSON del equipo. Se valida al aceptar.").pack(anchor="w")
        cont = ttk.Frame(f)
        cont.pack(fill="both", expand=True, pady=6)
        sb = ttk.Scrollbar(cont, orient="vertical")
        self.txt = tk.Text(cont, width=90, height=28, font=("Consolas", 9), undo=True, yscrollcommand=sb.set)
        sb.config(command=self.txt.yview)
        sb.pack(side="right", fill="y")
        self.txt.pack(side="left", fill="both", expand=True)
        self.txt.insert("1.0", texto)
        b = ttk.Frame(f)
        b.pack(anchor="e")
        ttk.Button(b, text="Aceptar", command=self.ok).pack(side="left", padx=4)
        ttk.Button(b, text="Cancelar", command=self.destroy).pack(side="left")
        self.centrar(parent)

    def ok(self):
        try:
            d = json.loads(self.txt.get("1.0", "end"))
            if not isinstance(d, dict) or not d.get("name"):
                raise ValueError("tiene que ser un objeto con el campo «name»")
        except ValueError as e:
            messagebox.showerror("JSON", "JSON inválido: %s" % e, parent=self)
            return
        self.result = d
        self.destroy()


# ----------------------------------------------------------------- ventana principal de configuración

class SettingsDialog(_Modal):
    def __init__(self, app):
        _Modal.__init__(self, app.root, "Configuración - %s" % os.path.basename(app.cfg_path))
        self.resizable(True, True)
        self.app = app
        self.path = app.cfg_path
        try:
            self.raw = load_raw(self.path)
        except (OSError, ValueError) as e:
            messagebox.showerror("Configuración", "No se pudo leer %s:\n%s" % (self.path, e), parent=app.root)
            self.destroy()
            self.raw = None
            return
        raw = self.raw
        infl, col = raw.setdefault("influx", {}), raw.setdefault("collector", {})
        self.pc = app.pc
        self.todas = raw.setdefault("instruments", [])
        self.multi = any(i.get("pc") for i in self.todas)          # un solo archivo para varias PC
        self.insts = [i for i in self.todas if self._mio(i)]

        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True, padx=8, pady=8)

        # ---- envío
        t1 = ttk.Frame(nb, padding=12)
        nb.add(t1, text="Envío (InfluxDB)")
        self.v_url = tk.StringVar(value=infl.get("url", ""))
        self.v_bucket = tk.StringVar(value=infl.get("bucket", ""))
        self.v_org = tk.StringVar(value=infl.get("org", ""))
        self.v_token = tk.StringVar()
        self._fila(t1, 0, "URL de InfluxDB", self.v_url, 52)
        self._fila(t1, 1, "Bucket", self.v_bucket, 30)
        self._fila(t1, 2, "Organización (opcional)", self.v_org, 30)
        self._fila(t1, 3, "Token (vacío = no cambiarlo)", self.v_token, 52, show="*")
        origen = "variable de entorno %s" % infl.get("token_env", "INFLUX_TOKEN") if os.environ.get(
            infl.get("token_env", "INFLUX_TOKEN")) else (
            "archivo token.txt" if app.cfg["influx"].get("token") else "NO HAY TOKEN CONFIGURADO")
        ttk.Label(t1, text="Token actual: %s.\nSi existe la variable de entorno, tiene prioridad sobre token.txt." % origen,
                  foreground="#555").grid(row=4, column=0, columnspan=2, sticky="w", pady=(6, 0))
        ttk.Button(t1, text="Probar conexión con estos datos", command=self.probar).grid(row=5, column=0, sticky="w", pady=(14, 0))
        self.lbl_prueba = ttk.Label(t1, text="", wraplength=520)
        self.lbl_prueba.grid(row=6, column=0, columnspan=2, sticky="w", pady=(6, 0))

        # ---- recolección
        t2 = ttk.Frame(nb, padding=12)
        nb.add(t2, text="Recolección")
        self.v_pc = tk.StringVar(value=col.get("pc_name", ""))
        self.v_int = tk.StringVar(value=_fmt(col.get("interval_seconds", 60)))
        self.v_batch = tk.StringVar(value=_fmt(col.get("batch_size", 1000)))
        self.v_old = tk.StringVar(value=_fmt(col.get("skip_older_than_days", 30)))
        self.v_stale = tk.StringVar(value=_fmt(col.get("stale_minutes", 120)))
        self.v_qdays = tk.StringVar(value=_fmt(col.get("queue_max_days", 3)))
        if self.multi:
            ttk.Label(t2, text="Esta PC").grid(row=0, column=0, sticky="w", pady=4, padx=(0, 10))
            ttk.Label(t2, text="%s   (los datos llevan la etiqueta pc=%s; se elige al instalar)" % (self.pc, self.pc),
                      foreground="#555").grid(row=0, column=1, sticky="w", pady=4)
        else:
            self._fila(t2, 0, "Nombre de esta PC (etiqueta «pc»)", self.v_pc, 24)
        self._fila(t2, 1, "Cada cuántos segundos recolecta", self.v_int, 10)
        self.lbl_int = ttk.Label(t2, text="", foreground="#555")
        self.lbl_int.grid(row=1, column=2, sticky="w", padx=8)
        self.v_int.trace_add("write", lambda *a: self._int_hint())
        self._int_hint()
        self._fila(t2, 2, "Líneas por envío (lote)", self.v_batch, 10)
        self._fila(t2, 3, "Ignorar datos más viejos que (días)", self.v_old, 10)
        self._fila(t2, 4, "Avisar si un equipo no manda datos hace más de (min)", self.v_stale, 10)
        self._fila(t2, 5, "Días máximos de un lote en la cola sin enviar (0 = sin límite)", self.v_qdays, 10)
        ttk.Label(t2, text="El plan gratuito de InfluxDB Cloud conserva 30 días: no uses más de 30 en «Ignorar datos».\n"
                           "Los lotes que llevan más días en la cola se descartan (esos datos se pierden).\n"
                           "Las carpetas de estado, cola y log se cambian en el archivo .json (requiere reiniciar).",
                  foreground="#555").grid(row=6, column=0, columnspan=3, sticky="w", pady=(14, 0))

        # ---- equipos
        t3 = ttk.Frame(nb, padding=12)
        nb.add(t3, text="Equipos")
        self.tree = ttk.Treeview(t3, columns=("act", "nombre", "tipo", "ruta"), show="headings", height=9, selectmode="browse")
        for c, t, w in (("act", "Activo", 60), ("nombre", "Equipo", 150), ("tipo", "Tipo", 70), ("ruta", "Ruta", 380)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Double-1>", lambda e: self.editar())
        bb = ttk.Frame(t3)
        bb.pack(fill="x", pady=(8, 0))
        for t, cmd in (("Activar/desactivar", self.toggle), ("Editar…", self.editar), ("JSON avanzado…", self.editar_json),
                       ("Agregar desde archivo…", self.agregar), ("Guardar plantilla…", self.plantilla), ("Quitar", self.quitar)):
            ttk.Button(bb, text=t, command=cmd).pack(side="left", padx=(0, 6))
        self.refrescar()

        # ---- botones
        b = ttk.Frame(self)
        b.pack(fill="x", padx=8, pady=(0, 8))
        ttk.Label(b, text="Se guarda una copia del archivo anterior (.bak).", foreground="#555").pack(side="left")
        ttk.Button(b, text="Cancelar", command=self.destroy).pack(side="right", padx=(6, 0))
        ttk.Button(b, text="Guardar y aplicar", command=self.guardar).pack(side="right")
        self.bind("<Escape>", lambda e: self.destroy())
        self.centrar(app.root)

    def _mio(self, inst):
        """True si el equipo corre en esta PC (los que no tienen campo «pc» corren en todas)."""
        p = inst.get("pc")
        return (not p) or p.lower() == self.pc.lower()

    # ---- utilidades de la interfaz
    def _fila(self, f, r, texto, var, ancho, show=None):
        ttk.Label(f, text=texto).grid(row=r, column=0, sticky="w", pady=4, padx=(0, 10))
        ttk.Entry(f, textvariable=var, width=ancho, show=show or "").grid(row=r, column=1, sticky="w", pady=4)

    def _int_hint(self):
        try:
            s = float(self.v_int.get().replace(",", "."))
            self.lbl_int.config(text="= %.1f min" % (s / 60.0))
        except ValueError:
            self.lbl_int.config(text="")

    def refrescar(self):
        for i in self.tree.get_children():
            self.tree.delete(i)
        for n, inst in enumerate(self.insts):
            self.tree.insert("", "end", iid=str(n), values=(
                "sí" if inst.get("enabled", True) else "no", inst.get("name", "?"),
                inst.get("type", "csv"), path_text(inst.get("path", "")) if inst.get("type") != "ups"
                else "%s (%s)" % (inst.get("source", "auto"), inst.get("host", "127.0.0.1"))))

    def _sel(self):
        s = self.tree.selection()
        if not s:
            messagebox.showinfo("Equipos", "Elegí un equipo de la lista.", parent=self)
            return None
        return int(s[0])

    def toggle(self):
        n = self._sel()
        if n is not None:
            self.insts[n]["enabled"] = not self.insts[n].get("enabled", True)
            self.refrescar()
            self.tree.selection_set(str(n))

    def editar(self):
        n = self._sel()
        if n is None:
            return
        d = InstrumentDialog(self, self.insts[n])
        self.wait_window(d)
        if d.result:
            self.insts[n] = d.result
            self.refrescar()
            self.tree.selection_set(str(n))

    def editar_json(self):
        n = self._sel()
        if n is None:
            return
        d = JsonDialog(self, "JSON de %s" % self.insts[n].get("name"), json.dumps(self.insts[n], indent=2, ensure_ascii=False))
        self.wait_window(d)
        if d.result:
            self.insts[n] = d.result
            self.refrescar()

    def agregar(self):
        """Carga equipos desde un archivo .json (un equipo, una lista de equipos o un config completo)."""
        ruta = filedialog.askopenfilename(parent=self, title="Elegí el archivo JSON del equipo",
                                          filetypes=[("Archivos JSON", "*.json"), ("Todos los archivos", "*.*")])
        if not ruta:
            return
        try:
            with open(ruta, "r", encoding="utf-8-sig") as f:
                d = json.load(f)
        except (OSError, ValueError) as e:
            messagebox.showerror("Agregar equipo", "No se pudo leer el archivo:\n%s" % e, parent=self)
            return
        if isinstance(d, dict) and isinstance(d.get("instruments"), list):
            nuevos = d["instruments"]
        elif isinstance(d, dict):
            nuevos = [d]
        elif isinstance(d, list):
            nuevos = d
        else:
            nuevos = []
        if not nuevos:
            messagebox.showerror("Agregar equipo", "El archivo no contiene ningún equipo.", parent=self)
            return
        existentes = set(i.get("name") for i in self.todas + self.insts)
        for n in nuevos:
            if not isinstance(n, dict) or not n.get("name"):
                messagebox.showerror("Agregar equipo", "Cada equipo tiene que ser un objeto con el campo «name».", parent=self)
                return
            try:
                collector.validate_instrument(n)
            except collector.ConfigError as e:
                messagebox.showerror("Agregar equipo", "Equipo no válido: %s" % e, parent=self)
                return
            if n["name"] in existentes:
                messagebox.showerror("Agregar equipo", "Ya hay un equipo llamado «%s»." % n["name"], parent=self)
                return
            existentes.add(n["name"])
        for n in nuevos:
            if self.multi:
                n.setdefault("pc", self.pc)
            self.insts.append(n)
        self.refrescar()
        messagebox.showinfo("Agregar equipo", "Se agregó: %s\n(Se aplica al guardar.)" % ", ".join(n["name"] for n in nuevos), parent=self)

    def plantilla(self):
        """Guarda un archivo de ejemplo con el formato de un equipo CSV, para completar y cargar con «Agregar»."""
        ruta = filedialog.asksaveasfilename(parent=self, title="Guardar plantilla de equipo", defaultextension=".json",
                                            initialfile="equipo_nuevo.json", filetypes=[("Archivos JSON", "*.json")])
        if not ruta:
            return
        pl = {"name": "nuevo_equipo", "enabled": True, "path": "C:/ruta/*.csv",
              "parser": {"type": "csv", "delimiter": ",", "header": True},
              "timestamp": {"column": "fecha", "format": "%Y-%m-%d %H:%M:%S", "utc_offset_hours": -3},
              "tags": {"sitio": "pilar"}, "fields": {"valor": "columna"}}
        try:
            with open(ruta, "w", encoding="utf-8") as f:
                json.dump(pl, f, indent=2, ensure_ascii=False)
        except OSError as e:
            messagebox.showerror("Plantilla", "No se pudo guardar: %s" % e, parent=self)

    def quitar(self):
        n = self._sel()
        if n is not None and messagebox.askyesno("Quitar", "¿Quitar «%s» de la configuración?\n"
                                                           "(Para dejar de leerlo sin perder su configuración, usá Activar/desactivar.)"
                                                           % self.insts[n].get("name"), parent=self):
            del self.insts[n]
            self.refrescar()

    # ---- acciones
    def _influx_actual(self):
        url = self.v_url.get().strip().rstrip("/")
        bucket = self.v_bucket.get().strip()
        if not url.lower().startswith(("http://", "https://")):
            raise ValueError("La URL de InfluxDB tiene que empezar con http:// o https://")
        if not bucket:
            raise ValueError("Falta el bucket.")
        token = self.v_token.get().strip() or self.app.cfg["influx"].get("token", "")
        if not token:
            raise ValueError("No hay token: escribilo en el campo Token.")
        return {"url": url, "bucket": bucket, "org": self.v_org.get().strip(), "token": token}

    def probar(self):
        try:
            infl = self._influx_actual()
        except ValueError as e:
            self.lbl_prueba.config(text=str(e), foreground="#b00020")
            return
        self.lbl_prueba.config(text="Probando…", foreground="#555")

        def _t():
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = collector.test_write(infl)
            msg = " ".join(l for l in buf.getvalue().splitlines() if l.startswith("RESULTADO"))
            self.after(0, lambda: self.lbl_prueba.config(text=msg or "sin respuesta",
                                                         foreground="#1b6e2d" if rc == 0 else "#b00020"))
        threading.Thread(target=_t, daemon=True).start()

    def _num(self, var, nombre, tipo, minimo, maximo):
        try:
            v = tipo(var.get().strip().replace(",", "."))
        except ValueError:
            raise ValueError("«%s» tiene que ser un número." % nombre)
        if not (minimo <= v <= maximo):
            raise ValueError("«%s» tiene que estar entre %s y %s." % (nombre, minimo, maximo))
        return int(v) if isinstance(v, float) and v == int(v) else v

    def guardar(self):
        raw = copy.deepcopy(self.raw)
        try:
            infl = self._influx_actual() if (self.v_token.get().strip() or self.app.cfg["influx"].get("token")) else None
            if infl is None:                 # sin token todavía: se valida el resto igual
                url = self.v_url.get().strip().rstrip("/")
                if not url.lower().startswith(("http://", "https://")) or not self.v_bucket.get().strip():
                    raise ValueError("Completá una URL válida (http/https) y el bucket.")
            ri = raw.setdefault("influx", {})
            ri["url"] = self.v_url.get().strip().rstrip("/")
            ri["bucket"] = self.v_bucket.get().strip()
            if self.v_org.get().strip():
                ri["org"] = self.v_org.get().strip()
            else:
                ri.pop("org", None)
            rc = raw.setdefault("collector", {})
            if not self.multi:
                rc["pc_name"] = self.v_pc.get().strip() or None
                if rc["pc_name"] is None:
                    del rc["pc_name"]
            rc["interval_seconds"] = self._num(self.v_int, "Cada cuántos segundos recolecta", int, 10, 86400)
            rc["batch_size"] = self._num(self.v_batch, "Líneas por envío", int, 1, 50000)
            rc["skip_older_than_days"] = self._num(self.v_old, "Ignorar datos más viejos que", float, 0, 3650)
            rc["stale_minutes"] = self._num(self.v_stale, "Avisar si un equipo no manda datos", float, 1, 525600)
            rc["queue_max_days"] = self._num(self.v_qdays, "Días máximos en la cola", float, 0, 3650)
        except ValueError as e:
            messagebox.showerror("Configuración", str(e), parent=self)
            return
        raw["instruments"] = [i for i in self.todas if not self._mio(i)] + self.insts
        if not any(i.get("enabled", True) for i in self.insts):
            if not messagebox.askyesno("Configuración", "No hay ningún equipo activo: el programa no va a recolectar nada.\n¿Guardar igual?", parent=self):
                return
        err = validar(self.path, raw, self.pc)
        if err:
            messagebox.showerror("Configuración", "La configuración no es válida:\n\n%s" % err, parent=self)
            return
        try:
            nuevo_token = self.v_token.get().strip()
            if nuevo_token:
                tf = self.app.cfg["influx"]["_token_file"]
                with open(tf, "w", encoding="utf-8") as f:
                    f.write(nuevo_token)
            save_raw(self.path, raw)
        except OSError as e:
            messagebox.showerror("Configuración", "No se pudo guardar: %s" % e, parent=self)
            return
        self.app.reload_config()
        self.destroy()


def open_settings(app):
    d = SettingsDialog(app)
    return d
