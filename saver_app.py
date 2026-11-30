# -*- coding: utf-8 -*-
"""
SAVERNET - Nodo PILAR: aplicación de bandeja del recolector.

* Corre el recolector en segundo plano y muestra su estado en un icono de la barra de tareas
  (verde = todo bien, amarillo = advertencia, rojo = error, gris = en pausa).
* Click derecho sobre el icono -> Abrir: ventana (tkinter) con el estado de cada equipo y la salida del programa.
* Sólo usa la biblioteca estándar (ctypes para el icono de la bandeja, tkinter para la ventana).

Uso:   pythonw saver_app.py --config config_lidar.json        (python en lugar de pythonw para ver errores en consola)
"""
import argparse
import ctypes
import datetime
import hashlib
import io
import contextlib
import logging
import logging.handlers
import os
import queue
import sys
import threading
import time
import traceback

import collector

log = logging.getLogger("saver")

# ============================================================== icono de la bandeja (Windows, ctypes)

IS_WIN = sys.platform.startswith("win")

COLORS = {            # (relleno, borde)
    "ok": ((46, 160, 67), (22, 90, 40)),
    "warn": ((235, 170, 20), (140, 95, 0)),
    "error": ((215, 50, 50), (120, 20, 20)),
    "paused": ((150, 150, 150), (80, 80, 80)),
    "start": ((60, 130, 210), (25, 65, 120)),
}

if IS_WIN:
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    shell32 = ctypes.WinDLL("shell32", use_last_error=True)
    gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

    LRESULT = ctypes.c_ssize_t
    HANDLE = ctypes.c_void_p
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, HANDLE, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSW(ctypes.Structure):
        _fields_ = [("style", wintypes.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                    ("cbWndExtra", ctypes.c_int), ("hInstance", HANDLE), ("hIcon", HANDLE),
                    ("hCursor", HANDLE), ("hbrBackground", HANDLE), ("lpszMenuName", wintypes.LPCWSTR),
                    ("lpszClassName", wintypes.LPCWSTR)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", HANDLE), ("uID", wintypes.UINT),
                    ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", HANDLE),
                    ("szTip", ctypes.c_wchar * 128), ("dwState", wintypes.DWORD),
                    ("dwStateMask", wintypes.DWORD), ("szInfo", ctypes.c_wchar * 256),
                    ("uTimeout", wintypes.UINT), ("szInfoTitle", ctypes.c_wchar * 64),
                    ("dwInfoFlags", wintypes.DWORD), ("guidItem", ctypes.c_ubyte * 16),
                    ("hBalloonIcon", HANDLE)]

    class ICONINFO(ctypes.Structure):
        _fields_ = [("fIcon", wintypes.BOOL), ("xHotspot", wintypes.DWORD), ("yHotspot", wintypes.DWORD),
                    ("hbmMask", HANDLE), ("hbmColor", HANDLE)]

    class MSG(ctypes.Structure):
        _fields_ = [("hwnd", HANDLE), ("message", wintypes.UINT), ("wParam", wintypes.WPARAM),
                    ("lParam", wintypes.LPARAM), ("time", wintypes.DWORD), ("pt", wintypes.POINT)]

    user32.DefWindowProcW.argtypes = [HANDLE, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.DefWindowProcW.restype = LRESULT
    user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
    user32.RegisterClassW.restype = wintypes.ATOM
    user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                       ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                       HANDLE, HANDLE, HANDLE, ctypes.c_void_p]
    user32.CreateWindowExW.restype = HANDLE
    user32.GetMessageW.argtypes = [ctypes.POINTER(MSG), HANDLE, wintypes.UINT, wintypes.UINT]
    user32.GetMessageW.restype = ctypes.c_int
    user32.TranslateMessage.argtypes = [ctypes.POINTER(MSG)]
    user32.DispatchMessageW.argtypes = [ctypes.POINTER(MSG)]
    user32.DispatchMessageW.restype = LRESULT
    user32.PostMessageW.argtypes = [HANDLE, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
    user32.PostMessageW.restype = wintypes.BOOL
    user32.PostQuitMessage.argtypes = [ctypes.c_int]
    user32.DestroyWindow.argtypes = [HANDLE]
    user32.CreatePopupMenu.restype = HANDLE
    user32.AppendMenuW.argtypes = [HANDLE, wintypes.UINT, ctypes.c_size_t, wintypes.LPCWSTR]
    user32.SetMenuDefaultItem.argtypes = [HANDLE, wintypes.UINT, wintypes.UINT]
    user32.TrackPopupMenu.argtypes = [HANDLE, wintypes.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                      HANDLE, ctypes.c_void_p]
    user32.TrackPopupMenu.restype = wintypes.UINT
    user32.DestroyMenu.argtypes = [HANDLE]
    user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    user32.SetForegroundWindow.argtypes = [HANDLE]
    user32.RegisterWindowMessageW.argtypes = [wintypes.LPCWSTR]
    user32.RegisterWindowMessageW.restype = wintypes.UINT
    user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    user32.CreateIconIndirect.argtypes = [ctypes.POINTER(ICONINFO)]
    user32.CreateIconIndirect.restype = HANDLE
    user32.DestroyIcon.argtypes = [HANDLE]
    user32.LoadImageW.argtypes = [HANDLE, wintypes.LPCWSTR, wintypes.UINT, ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.LoadImageW.restype = HANDLE
    user32.MessageBoxW.argtypes = [HANDLE, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT]
    gdi32.CreateBitmap.argtypes = [ctypes.c_int, ctypes.c_int, wintypes.UINT, wintypes.UINT, ctypes.c_void_p]
    gdi32.CreateBitmap.restype = HANDLE
    gdi32.DeleteObject.argtypes = [HANDLE]
    shell32.Shell_NotifyIconW.argtypes = [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]
    shell32.Shell_NotifyIconW.restype = wintypes.BOOL
    kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
    kernel32.GetModuleHandleW.restype = HANDLE
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = HANDLE

WM_DESTROY, WM_LBUTTONUP, WM_LBUTTONDBLCLK, WM_RBUTTONUP = 0x0002, 0x0202, 0x0203, 0x0205
WM_TRAY, WM_APP_UPDATE, WM_APP_QUIT = 0x0400 + 20, 0x0400 + 21, 0x0400 + 22
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 1, 2, 4
MF_STRING, MF_SEPARATOR = 0, 0x800
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_BOTTOMALIGN = 0x2, 0x100, 0x20


def make_icon(rgb_fill, rgb_border, size):
    """Crea un HICON (círculo de color con borde) del tamaño pedido."""
    n = size
    c = (n - 1) / 2.0
    radio = n / 2.0 - 0.5
    px = bytearray()
    for y in range(n):
        for x in range(n):
            d = ((x - c) ** 2 + (y - c) ** 2) ** 0.5
            a = max(0.0, min(1.0, radio + 0.5 - d))
            borde = d > radio - max(1.2, n / 10.0)
            r, g, b = rgb_border if borde else rgb_fill
            # brillo suave arriba a la izquierda
            if not borde and (x - c) + (y - c) < -n * 0.35:
                r, g, b = min(255, r + 45), min(255, g + 45), min(255, b + 45)
            al = int(a * 255)
            px += bytes((b * al // 255, g * al // 255, r * al // 255, al))   # BGRA premultiplicado
    mask = bytes(((n + 15) // 16) * 2 * n)
    buf = (ctypes.c_ubyte * len(px)).from_buffer(px)
    mbuf = (ctypes.c_ubyte * len(mask)).from_buffer_copy(mask)
    hcolor = gdi32.CreateBitmap(n, n, 1, 32, ctypes.addressof(buf))
    hmask = gdi32.CreateBitmap(n, n, 1, 1, ctypes.addressof(mbuf))
    info = ICONINFO(True, 0, 0, hmask, hcolor)
    hicon = user32.CreateIconIndirect(ctypes.byref(info))
    gdi32.DeleteObject(hcolor)
    gdi32.DeleteObject(hmask)
    return hicon


class Tray(object):
    """Icono de la bandeja del sistema. Vive en su propio hilo (con su bucle de mensajes de Windows)."""

    def __init__(self, on_command, is_paused):
        self.on_command = on_command        # on_command("open" | "run" | "pause" | "quit")
        self.is_paused = is_paused
        self.level, self.tip = "start", "SAVER"
        self.hwnd = None
        self.icons = {}
        self.ready = threading.Event()
        self.ok = False
        self.thread = threading.Thread(target=self._run, name="bandeja", daemon=True)
        self._proc = None
        self._tbcreated = 0

    def start(self):
        self.thread.start()
        self.ready.wait(5)
        return self.ok

    def update(self, level, tip):
        self.level, self.tip = level, tip
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_APP_UPDATE, 0, 0)

    def stop(self):
        if self.hwnd:
            user32.PostMessageW(self.hwnd, WM_APP_QUIT, 0, 0)
            self.thread.join(3)

    # ---- hilo de la bandeja
    def _nid(self):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        return nid

    def _icon(self, level):
        if level not in self.icons:
            size = user32.GetSystemMetrics(49) or 16      # SM_CXSMICON
            h = None
            ruta = os.path.join(icons_dir(), "saver_%s.ico" % level)
            if os.path.isfile(ruta):                       # icono del programa con un punto de color según el estado
                h = user32.LoadImageW(None, ruta, 1, size, size, 0x10)   # IMAGE_ICON, LR_LOADFROMFILE
            if not h:                                      # sin el archivo: círculo de color dibujado
                fill, border = COLORS.get(level, COLORS["start"])
                h = make_icon(fill, border, size)
            self.icons[level] = h
        return self.icons[level]

    def _notify(self, msg):
        nid = self._nid()
        nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self._icon(self.level)
        nid.szTip = self.tip[:127]
        return shell32.Shell_NotifyIconW(msg, ctypes.byref(nid))

    def _menu(self):
        menu = user32.CreatePopupMenu()
        user32.AppendMenuW(menu, MF_STRING, 1, "Abrir")
        user32.AppendMenuW(menu, MF_STRING, 2, "Ejecutar ahora")
        user32.AppendMenuW(menu, MF_STRING, 3, "Reanudar" if self.is_paused() else "Pausar")
        user32.AppendMenuW(menu, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(menu, MF_STRING, 4, "Salir")
        user32.SetMenuDefaultItem(menu, 1, 0)
        pt = wintypes.POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)          # necesario para que el menú se cierre al hacer click afuera
        cmd = user32.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_BOTTOMALIGN,
                                    pt.x, pt.y, 0, self.hwnd, None)
        user32.PostMessageW(self.hwnd, 0, 0, 0)         # WM_NULL
        user32.DestroyMenu(menu)
        return {1: "open", 2: "run", 3: "pause", 4: "quit"}.get(cmd)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == WM_TRAY:
                ev = lparam & 0xFFFF
                if ev in (WM_LBUTTONUP, WM_LBUTTONDBLCLK):
                    self.on_command("open")
                elif ev == WM_RBUTTONUP:
                    cmd = self._menu()
                    if cmd:
                        self.on_command(cmd)
                return 0
            if msg == WM_APP_UPDATE:
                self._notify(NIM_MODIFY)
                return 0
            if msg == WM_APP_QUIT:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid()))
                user32.DestroyWindow(hwnd)
                return 0
            if self._tbcreated and msg == self._tbcreated:     # el explorador se reinició: volver a poner el icono
                self._notify(NIM_ADD)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            log.exception("error en el icono de la bandeja")
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _run(self):
        try:
            self._proc = WNDPROC(self._wndproc)           # se guarda la referencia para que no la recoja el GC
            hinst = kernel32.GetModuleHandleW(None)
            wc = WNDCLASSW()
            wc.lpfnWndProc = self._proc
            wc.hInstance = hinst
            wc.lpszClassName = "SaverTrayWnd%d" % os.getpid()
            if not user32.RegisterClassW(ctypes.byref(wc)):
                raise ctypes.WinError(ctypes.get_last_error())
            self.hwnd = user32.CreateWindowExW(0, wc.lpszClassName, "SAVER", 0, 0, 0, 0, 0, None, None, hinst, None)
            if not self.hwnd:
                raise ctypes.WinError(ctypes.get_last_error())
            self._tbcreated = user32.RegisterWindowMessageW("TaskbarCreated")
            if not self._notify(NIM_ADD):
                raise RuntimeError("Shell_NotifyIcon no pudo agregar el icono")
            self.ok = True
        except Exception:
            log.exception("no se pudo crear el icono de la bandeja")
            self.ok = False
        finally:
            self.ready.set()
        if not self.ok:
            return
        msg = MSG()
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            user32.TranslateMessage(ctypes.byref(msg))
            user32.DispatchMessageW(ctypes.byref(msg))
        for h in self.icons.values():
            user32.DestroyIcon(h)


# ============================================================== utilidades

class QueueHandler(logging.Handler):
    def __init__(self, q):
        logging.Handler.__init__(self)
        self.q = q

    def emit(self, record):
        try:
            self.q.put(self.format(record))
        except Exception:
            pass


def hace(seg):
    seg = int(max(0, seg))
    d, r = divmod(seg, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    if d:
        return "%d d %d h" % (d, h)
    if h:
        return "%d h %d min" % (h, m)
    return "%d min" % m


def single_instance(clave):
    """True si es la única copia corriendo con esta configuración."""
    if not IS_WIN:
        return True, None
    nombre = "Local\\SAVER_" + hashlib.md5(clave.lower().encode("utf-8")).hexdigest()
    h = kernel32.CreateMutexW(None, False, nombre)
    if ctypes.get_last_error() == 183:                    # ERROR_ALREADY_EXISTS
        return False, h
    return True, h


FROZEN = "__compiled__" in globals()      # True cuando está compilado con Nuitka


def app_dir():
    """Carpeta del programa (del .exe si está compilado, del .py si no)."""
    return os.path.dirname(os.path.abspath(sys.argv[0] if FROZEN else __file__))


def icons_dir():
    return os.path.join(app_dir(), "icons")


def load_prefs(path):
    try:
        import json
        with open(path, "r", encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_prefs(path, prefs):
    try:
        import json
        with open(path, "w", encoding="utf-8") as f:
            json.dump(prefs, f, indent=2)
    except OSError as e:
        log.warning("no se pudieron guardar las preferencias: %s", e)


def autostart_command(cfg_path, pc=None):
    pcarg = (' --pc "%s"' % pc) if pc else ""
    if FROZEN:
        return '"%s" --config "%s"%s' % (os.path.abspath(sys.argv[0]), os.path.abspath(cfg_path), pcarg)
    exe = sys.executable
    pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
    if os.path.isfile(pyw):
        exe = pyw
    return '"%s" "%s" --config "%s"%s' % (exe, os.path.abspath(__file__), os.path.abspath(cfg_path), pcarg)


RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def autostart_get(nombre):
    if not IS_WIN:
        return False
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            winreg.QueryValueEx(k, nombre)
            return True
    except OSError:
        return False


def autostart_set(nombre, comando):
    import winreg
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if comando:
            winreg.SetValueEx(k, nombre, 0, winreg.REG_SZ, comando)
        else:
            try:
                winreg.DeleteValue(k, nombre)
            except OSError:
                pass


# ============================================================== aplicación

class App(object):
    def __init__(self, cfg, cfg_path, show):
        import tkinter as tk
        from tkinter import ttk, scrolledtext
        self.tk, self.ttk = tk, ttk
        self.cfg, self.cfg_path = cfg, cfg_path
        self.col = cfg["collector"]
        self.pc = self.col["pc_name"]
        self.interval = int(self.col["interval_seconds"])
        self.stale_default = float(self.col.get("stale_minutes", 120))
        self.logq = queue.Queue()
        self.cmdq = queue.Queue()
        self.stop = threading.Event()
        self.wake = threading.Event()
        self.paused = False
        self.running = False
        self.fatal = None
        self.last_res = None
        self.last_cycle = None
        self.next_at = None
        self.ultimos = {}
        self.cache_level = None
        self.show_at_start = show
        self.prefs_path = os.path.join(os.path.dirname(cfg_path), "ui_prefs.json")
        self.prefs = load_prefs(self.prefs_path)

        self._setup_logging()
        self._load_last_known()

        self.root = tk.Tk()
        self.root.title("SAVERNET - Nodo PILAR - %s" % self.pc)
        self.root.geometry("860x560")
        self.root.minsize(640, 400)
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        ico = os.path.join(icons_dir(), "saver.ico")
        if IS_WIN and os.path.isfile(ico):
            try:
                self.root.iconbitmap(default=ico)         # icono de la ventana y de la barra de tareas
            except Exception as e:
                log.warning("no se pudo poner el icono de la ventana: %s", e)
        self.root.report_callback_exception = lambda *a: log.error("error en la interfaz: %s",
                                                                   "".join(traceback.format_exception(*a)))
        self._build_ui(scrolledtext)

        self.tray = None
        if IS_WIN:
            self.tray = Tray(self.cmdq.put, lambda: self.paused)
            if not self.tray.start():
                log.warning("sin icono en la bandeja: se muestra la ventana")
                self.tray = None
                self.show_at_start = True
        else:
            log.info("(no es Windows: sin icono de bandeja; sólo ventana)")
            self.show_at_start = True

        self.worker = threading.Thread(target=self._worker, name="recolector", daemon=True)

    # ---- logging
    def _setup_logging(self):
        fmt = logging.Formatter("%(asctime)s %(levelname)-7s %(message)s", "%H:%M:%S")
        log.setLevel(logging.INFO)
        for h in list(log.handlers):
            log.removeHandler(h)
        d = os.path.dirname(self.col["log_file"])
        if d:
            os.makedirs(d, exist_ok=True)
        fh = logging.handlers.RotatingFileHandler(self.col["log_file"], maxBytes=2000000, backupCount=3,
                                                  encoding="utf-8")
        fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)-7s %(message)s"))
        qh = QueueHandler(self.logq)
        qh.setFormatter(fmt)
        log.addHandler(fh)
        log.addHandler(qh)

    def _load_last_known(self):
        try:
            st = collector.load_state(self.col["state_file"])
            self.ultimos = {k: int(v) // collector.NS for k, v in st.get("_ultimo_ts", {}).items() if v}
        except Exception:
            self.ultimos = {}

    # ---- interfaz
    def _build_ui(self, scrolledtext):
        tk, ttk = self.tk, self.ttk
        r = self.root
        mb = tk.Menu(r)
        m = tk.Menu(mb, tearoff=0)
        m.add_command(label="Configuración…", command=self.open_settings)
        m.add_separator()
        m.add_command(label="Ejecutar ahora", command=self.run_now)
        self.pause_label_idx = 3
        m.add_command(label="Pausar", command=self.toggle_pause)
        m.add_command(label="Probar conexión con InfluxDB", command=self.test_conn)
        m.add_separator()
        m.add_command(label="Configurar token de InfluxDB…", command=self.ask_token)
        self.autostart_var = tk.BooleanVar(value=autostart_get("SAVER-" + self.pc))
        m.add_checkbutton(label="Iniciar con Windows", variable=self.autostart_var, command=self.toggle_autostart,
                          state="normal" if IS_WIN else "disabled")
        m.add_separator()
        m.add_command(label="Abrir carpeta del programa", command=lambda: self.open_path(os.path.dirname(os.path.abspath(self.cfg_path))))
        m.add_command(label="Abrir archivo de log", command=lambda: self.open_path(self.col["log_file"]))
        m.add_command(label="Abrir carpeta de la cola", command=lambda: self.open_path(self.col["spool_dir"]))
        m.add_separator()
        self.var_cerrar = tk.StringVar(value=self.prefs.get("al_cerrar", "preguntar"))
        cm = tk.Menu(m, tearoff=0)
        for etq, val in (("Preguntar", "preguntar"), ("Minimizar a la bandeja", "minimizar"), ("Cerrar el programa", "cerrar")):
            cm.add_radiobutton(label=etq, value=val, variable=self.var_cerrar, command=self.set_al_cerrar)
        m.add_cascade(label="Al cerrar la ventana (X)", menu=cm)
        m.add_command(label="Ocultar a la bandeja", command=self.hide)
        m.add_command(label="Salir (detiene el recolector)", command=self.confirm_quit)
        mb.add_cascade(label="Archivo", menu=m)
        v = tk.Menu(mb, tearoff=0)
        v.add_command(label="Limpiar pantalla de salida", command=self.clear_log)
        mb.add_cascade(label="Ver", menu=v)
        r.config(menu=mb)
        self.file_menu = m

        top = ttk.Frame(r, padding=8)
        top.pack(fill="x")
        self.dot = tk.Canvas(top, width=22, height=22, highlightthickness=0)
        self.dot.pack(side="left")
        self.dot_item = self.dot.create_oval(2, 2, 20, 20, fill="#3c82d2", outline="#194178", width=2)
        box = ttk.Frame(top)
        box.pack(side="left", padx=8, fill="x", expand=True)
        self.lbl_status = ttk.Label(box, text="Iniciando…", font=("Segoe UI", 12, "bold"))
        self.lbl_status.pack(anchor="w")
        self.lbl_detail = ttk.Label(box, text="")
        self.lbl_detail.pack(anchor="w")
        btns = ttk.Frame(top)
        btns.pack(side="right")
        ttk.Button(btns, text="Configuración…", command=self.open_settings).pack(side="left", padx=2)
        ttk.Button(btns, text="Ejecutar ahora", command=self.run_now).pack(side="left", padx=2)
        self.btn_pause = ttk.Button(btns, text="Pausar", command=self.toggle_pause)
        self.btn_pause.pack(side="left", padx=2)

        cols = ("equipo", "ultimo", "edad", "estado")
        self.tree = ttk.Treeview(r, columns=cols, show="headings", height=6)
        for c, t, w in (("equipo", "Equipo", 180), ("ultimo", "Último dato (hora de esta PC)", 220),
                        ("edad", "Hace", 120), ("estado", "Estado", 220)):
            self.tree.heading(c, text=t)
            self.tree.column(c, width=w, anchor="w")
        self.tree.tag_configure("viejo", foreground="#b00020")
        self.tree.tag_configure("ok", foreground="#1b6e2d")
        self.tree.pack(fill="x", padx=8)

        ttk.Label(r, text="Salida del programa", padding=(8, 8, 8, 0)).pack(anchor="w")
        self.txt = scrolledtext.ScrolledText(r, height=14, font=("Consolas", 9), wrap="none", state="disabled")
        self.txt.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        self.txt.tag_configure("WARNING", foreground="#a05a00")
        self.txt.tag_configure("ERROR", foreground="#b00020")
        self.txt.tag_configure("INFO", foreground="#222222")

    def hide(self):
        self.root.withdraw()

    def set_al_cerrar(self):
        self.prefs["al_cerrar"] = self.var_cerrar.get()
        save_prefs(self.prefs_path, self.prefs)

    def on_close(self):
        """Botón X de la ventana: minimizar a la bandeja o cerrar el programa (pregunta, salvo que se haya recordado)."""
        if not self.tray:                      # sin icono en la bandeja no hay forma de volver: se cierra de verdad
            self.confirm_quit()
            return
        pref = self.prefs.get("al_cerrar", "preguntar")
        if pref == "minimizar":
            self.hide()
        elif pref == "cerrar":
            self.quit()
        else:
            self.ask_close()

    def ask_close(self):
        tk, ttk = self.tk, self.ttk
        d = tk.Toplevel(self.root)
        d.title("SAVER")
        d.transient(self.root)
        d.resizable(False, False)
        f = ttk.Frame(d, padding=16)
        f.pack()
        ttk.Label(f, text="¿Qué querés hacer?", font=("Segoe UI", 11, "bold")).pack(anchor="w")
        ttk.Label(f, text="Si cerrás el programa, se detiene la recolección de datos.\n"
                          "Si lo minimizás, sigue funcionando en la bandeja (junto al reloj).",
                  justify="left").pack(anchor="w", pady=(6, 10))
        recordar = tk.BooleanVar(value=False)
        ttk.Checkbutton(f, text="Recordar mi elección (se cambia en Archivo > Al cerrar la ventana)",
                        variable=recordar).pack(anchor="w", pady=(0, 12))

        def elegir(accion):
            if recordar.get():
                self.prefs["al_cerrar"] = accion
                self.var_cerrar.set(accion)
                save_prefs(self.prefs_path, self.prefs)
            d.destroy()
            if accion == "minimizar":
                self.hide()
            else:
                self.quit()
        b = ttk.Frame(f)
        b.pack(anchor="e")
        mn = ttk.Button(b, text="Minimizar a la bandeja", command=lambda: elegir("minimizar"))
        mn.pack(side="left", padx=4)
        ttk.Button(b, text="Cerrar el programa", command=lambda: elegir("cerrar")).pack(side="left", padx=4)
        ttk.Button(b, text="Cancelar", command=d.destroy).pack(side="left", padx=4)
        d.bind("<Escape>", lambda e: d.destroy())
        d.bind("<Return>", lambda e: elegir("minimizar"))
        d.update_idletasks()
        x = self.root.winfo_rootx() + max(0, (self.root.winfo_width() - d.winfo_width()) // 2)
        y = self.root.winfo_rooty() + max(0, (self.root.winfo_height() - d.winfo_height()) // 3)
        d.geometry("+%d+%d" % (x, y))
        d.grab_set()
        mn.focus_set()

    def show(self):
        self.root.deiconify()
        self.root.lift()
        try:
            self.root.focus_force()
        except Exception:
            pass

    def clear_log(self):
        self.txt.config(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.config(state="disabled")

    def open_path(self, p):
        try:
            if IS_WIN:
                os.startfile(p)
            else:
                log.info("abrir: %s", p)
        except Exception as e:
            log.warning("no se pudo abrir %s (%s)", p, e)

    def toggle_autostart(self):
        nombre = "SAVER-" + self.pc
        try:
            autostart_set(nombre, autostart_command(self.cfg_path, self.pc) if self.autostart_var.get() else None)
            log.info("inicio con Windows: %s", "activado" if self.autostart_var.get() else "desactivado")
        except Exception as e:
            log.error("no se pudo cambiar el inicio con Windows: %s", e)
            self.autostart_var.set(not self.autostart_var.get())

    def open_settings(self):
        import settings_ui
        self.show()
        settings_ui.open_settings(self)

    def reload_config(self):
        """Vuelve a leer el archivo de configuración y lo aplica sin reiniciar el programa."""
        try:
            nuevo = collector.load_config(self.cfg_path, pc=self.pc)
        except Exception as e:
            log.error("no se pudo recargar la configuración: %s", e)
            return False
        viejo = self.col
        self.cfg = nuevo
        self.col = nuevo["collector"]
        self.pc = self.col["pc_name"]
        self.interval = int(self.col["interval_seconds"])
        self.stale_default = float(self.col.get("stale_minutes", 120))
        self.last_res = None
        self.cache_level = None
        self._load_last_known()
        for k in ("log_file", "state_file", "spool_dir"):
            if viejo.get(k) != self.col.get(k):
                log.warning("cambió %s: se aplica al reiniciar el programa", k)
        log.info("configuración guardada y aplicada (%d equipos activos, cada %d s)",
                 len([i for i in nuevo["instruments"] if i.get("enabled", True)]), self.interval)
        self.root.title("SAVERNET - Nodo PILAR - %s" % self.pc)
        self.wake.set()
        return True

    def ask_token(self):
        from tkinter import simpledialog, messagebox
        self.show()
        t = simpledialog.askstring("Token de InfluxDB", "Pegá el token de InfluxDB.\nSe guarda en:\n%s" %
                                   self.cfg["influx"]["_token_file"], show="*", parent=self.root)
        if t and t.strip():
            self.cfg["influx"]["token"] = t.strip()
            try:
                with open(self.cfg["influx"]["_token_file"], "w", encoding="utf-8") as f:
                    f.write(t.strip())
                log.info("token guardado")
            except OSError as e:
                messagebox.showwarning("Token", "Se usará en esta sesión, pero no se pudo guardar: %s" % e,
                                       parent=self.root)
            self.wake.set()

    def test_conn(self):
        def _t():
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = collector.test_write(self.cfg["influx"])
            for l in buf.getvalue().splitlines():
                (log.info if rc == 0 else log.error)("prueba: %s", l)
        if not self.cfg["influx"]["token"]:
            log.error("prueba: falta el token")
            return
        threading.Thread(target=_t, daemon=True).start()

    def run_now(self):
        if self.paused:
            self.toggle_pause()
        else:
            self.wake.set()

    def toggle_pause(self):
        self.paused = not self.paused
        log.info("recolector %s", "en pausa" if self.paused else "reanudado")
        self.wake.set()

    def confirm_quit(self):
        from tkinter import messagebox
        if messagebox.askyesno("Salir", "¿Detener el recolector y cerrar el programa?", parent=self.root):
            self.quit()

    def quit(self):
        log.info("cerrando…")
        self.stop.set()
        self.wake.set()
        if self.tray:
            self.tray.stop()
        self.root.destroy()

    # ---- hilo del recolector
    def _worker(self):
        while not self.stop.is_set():
            if self.paused or not self.cfg["influx"]["token"]:
                self.next_at = None
                self.wake.wait()
                self.wake.clear()
                continue
            self.running = True
            try:
                res = collector.run_cycle(self.cfg, False)
                if res:
                    self.last_res = res
                    for k, v in res["instrumentos"].items():
                        if v["ultimo_ts"]:
                            self.ultimos[k] = v["ultimo_ts"]
                self.fatal = None
            except Exception as e:
                log.exception("error inesperado en el ciclo")
                self.fatal = "Error en el ciclo: %s" % e
            self.running = False
            self.last_cycle = time.time()
            self.next_at = time.time() + self.interval
            self.wake.wait(self.interval)
            self.wake.clear()

    # ---- evaluación del estado
    def stale_list(self):
        now = time.time()
        out = []
        for inst in self.cfg["instruments"]:
            if not inst.get("enabled", True):
                continue
            thr = float(inst.get("stale_minutes", self.stale_default)) * 60
            ts = self.ultimos.get(inst["name"])
            if ts is None:
                out.append((inst["name"], None))
            elif now - ts > thr:
                out.append((inst["name"], now - ts))
        return out

    def evaluate(self):
        if not self.cfg["influx"]["token"]:
            return "error", "Falta el token de InfluxDB (Archivo > Configurar token)"
        if self.paused:
            return "paused", "En pausa"
        if self.fatal:
            return "error", self.fatal
        if self.last_res is None:
            return "start", "Iniciando…"
        est = self.last_res["estado"]
        if est == "auth":
            return "error", "InfluxDB rechazó el token"
        if est in ("red", "reintentar"):
            return "warn", "Sin envío a InfluxDB (%d lotes en cola)" % self.last_res["pendientes"]
        sl = self.stale_list()
        if sl:
            return "warn", "Sin datos nuevos: " + ", ".join(n for n, _ in sl)
        return "ok", "Funcionando"

    # ---- refresco periódico (hilo de tkinter)
    def tick(self):
        # comandos de la bandeja
        try:
            while True:
                c = self.cmdq.get_nowait()
                if c == "open":
                    self.show()
                elif c == "run":
                    self.run_now()
                elif c == "pause":
                    self.toggle_pause()
                elif c == "quit":
                    self.quit()
                    return
        except queue.Empty:
            pass
        # salida del programa
        n = 0
        try:
            while n < 300:
                line = self.logq.get_nowait()
                n += 1
                self._append(line)
        except queue.Empty:
            pass
        if self.tick_count % 5 == 0:
            self.refresh_status()
        self.tick_count += 1
        self.root.after(200, self.tick)

    tick_count = 0

    def _append(self, line):
        tag = "ERROR" if " ERROR" in line[:20] else "WARNING" if " WARNING" in line[:22] else "INFO"
        al_final = self.txt.yview()[1] >= 0.999
        self.txt.config(state="normal")
        self.txt.insert("end", line + "\n", tag)
        if int(self.txt.index("end-1c").split(".")[0]) > 3000:
            self.txt.delete("1.0", "500.0")
        self.txt.config(state="disabled")
        if al_final:
            self.txt.see("end")

    def refresh_status(self):
        level, text = self.evaluate()
        fill, border = COLORS[level]
        self.dot.itemconfig(self.dot_item, fill="#%02x%02x%02x" % fill, outline="#%02x%02x%02x" % border)
        self.lbl_status.config(text=text)
        partes = []
        if self.running:
            partes.append("Ejecutando ciclo…")
        elif self.last_cycle:
            partes.append("Último ciclo: %s" % datetime.datetime.fromtimestamp(self.last_cycle).strftime("%H:%M:%S"))
            if self.next_at and not self.paused:
                partes.append("próximo en %s" % hace(self.next_at - time.time()) if self.next_at - time.time() > 60
                              else "próximo en %d s" % max(0, int(self.next_at - time.time())))
        if self.last_res:
            partes.append("cola: %d lotes" % self.last_res["pendientes"])
        partes.append("PC: %s" % self.pc)
        self.lbl_detail.config(text="   |   ".join(partes))
        self.btn_pause.config(text="Reanudar" if self.paused else "Pausar")
        self.file_menu.entryconfig(self.pause_label_idx, label="Reanudar" if self.paused else "Pausar")

        # tabla de equipos
        viejos = dict(self.stale_list())
        filas = []
        for inst in self.cfg["instruments"]:
            if not inst.get("enabled", True):
                continue
            nombre = inst["name"]
            ts = self.ultimos.get(nombre)
            if ts is None:
                filas.append((nombre, "—", "—", "sin datos", ("viejo",)))
                continue
            edad = time.time() - ts
            loc = datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%d %H:%M:%S")
            if nombre in viejos:
                filas.append((nombre, loc, hace(edad), "sin datos nuevos", ("viejo",)))
            else:
                filas.append((nombre, loc, hace(edad), "al día", ("ok",)))
        actual = [(self.tree.item(i, "values"), i) for i in self.tree.get_children()]
        if [tuple(str(x) for x in a[0]) for a in actual] != [f[:4] for f in filas]:
            for _v, i in actual:
                self.tree.delete(i)
            for f in filas:
                self.tree.insert("", "end", values=f[:4], tags=f[4])

        key = (level, text)
        if key != self.cache_level:
            self.cache_level = key
            if self.tray:
                self.tray.update(level, "SAVER %s: %s" % (self.pc, text))

    def run(self):
        self.tray and self.tray.update("start", "SAVER %s: iniciando" % self.pc)
        if not self.show_at_start:
            self.root.withdraw()
        self.worker.start()
        self.root.after(200, self.tick)
        if getattr(self, "first_run", False):
            log.info("primer inicio: se creó %s con valores por defecto; completá la configuración", self.cfg_path)
            self.root.after(600, self.open_settings)
        elif not self.cfg["influx"]["token"]:
            self.root.after(600, self.ask_token)
        self.root.mainloop()


PLANTILLA = {
    "influx": {"url": "https://us-east-1-1.aws.cloud2.influxdata.com", "bucket": "PILAR", "token_env": "INFLUX_TOKEN"},
    "collector": {"pc_name": "", "interval_seconds": 300, "state_file": "estado/state.json", "spool_dir": "cola",
                  "log_file": "logs/collector.log", "batch_size": 5000, "skip_older_than_days": 25, "stale_minutes": 120},
    "instruments": [],
}


def elegir_config():
    """Sin --config: usa la última elegida; si no, la única config*.json de la carpeta; si hay varias, pregunta;
    si no hay ninguna, crea config.json con valores por defecto. Devuelve (ruta, es_nueva)."""
    import glob
    base = app_dir()
    ultima = os.path.join(base, "ultima_config.txt")
    try:
        with open(ultima, "r", encoding="utf-8") as f:
            p = f.read().strip()
        if p and os.path.isfile(p):
            return p, False
    except OSError:
        pass
    unico = os.path.join(base, "config.json")
    cands = [unico] if os.path.isfile(unico) else sorted(
        p for p in glob.glob(os.path.join(base, "config*.json")) if not p.endswith(".bak"))
    elegido, nueva = None, False
    if len(cands) == 1:
        elegido = cands[0]
    elif len(cands) > 1:
        import tkinter as tk
        from tkinter import filedialog
        r = tk.Tk()
        r.withdraw()
        elegido = filedialog.askopenfilename(parent=r, initialdir=base, title="SAVER: elegí el archivo de configuración de esta PC",
                                             filetypes=[("Configuración", "config*.json"), ("JSON", "*.json")])
        r.destroy()
        if not elegido:
            return None, False
    else:
        import json
        import socket
        elegido = os.path.join(base, "config.json")
        pl = json.loads(json.dumps(PLANTILLA))
        pl["collector"]["pc_name"] = socket.gethostname()
        with open(elegido, "w", encoding="utf-8") as f:
            json.dump(pl, f, indent=2, ensure_ascii=False)
        nueva = True
    try:
        with open(ultima, "w", encoding="utf-8") as f:
            f.write(elegido)
    except OSError:
        pass
    return elegido, nueva


def elegir_pc_dialogo(pcs):
    """Pregunta a qué PC pertenece esta instalación (sólo la primera vez; se recuerda en ultima_pc.txt)."""
    import tkinter as tk
    from tkinter import ttk
    r = tk.Tk()
    r.title("SAVER")
    r.resizable(False, False)
    v = tk.StringVar(value=pcs[0])
    f = ttk.Frame(r, padding=16)
    f.pack()
    ttk.Label(f, text="¿En qué PC se está instalando SAVER?\n(Se recuerda para los próximos inicios.)").pack(anchor="w", pady=(0, 8))
    for p in pcs:
        ttk.Radiobutton(f, text=p, value=p, variable=v).pack(anchor="w")
    res = []
    ttk.Button(f, text="Aceptar", command=lambda: (res.append(v.get()), r.destroy())).pack(anchor="e", pady=(12, 0))
    r.protocol("WM_DELETE_WINDOW", r.destroy)
    r.mainloop()
    return res[0] if res else None


def main():
    ap = argparse.ArgumentParser(description="SAVERNET - recolector con icono en la bandeja")
    ap.add_argument("--pc", default=None, help="PC de esta instalación (pasivos1, pasivos2, lidar…)")
    ap.add_argument("--config", default=None, help="archivo de configuración (por defecto: el que esté junto al programa)")
    ap.add_argument("--show", action="store_true", help="abrir la ventana al iniciar")
    args = ap.parse_args()
    primera_vez = False
    if args.config:
        cfg_path = args.config
        if not os.path.isabs(cfg_path) and not os.path.isfile(cfg_path):
            cfg_path = os.path.join(app_dir(), cfg_path)       # al lado del programa, aunque se lo inicie desde otra carpeta
    else:
        cfg_path, primera_vez = elegir_config()
        if not cfg_path:
            return 0
    cfg_path = os.path.abspath(cfg_path)
    base = os.path.dirname(cfg_path)
    try:
        try:
            cfg = collector.load_config(cfg_path, pc=args.pc)
        except collector.PcRequired as e:
            elegido = elegir_pc_dialogo(e.pcs)
            if not elegido:
                return 0
            try:
                with open(os.path.join(base, "ultima_pc.txt"), "w", encoding="utf-8") as f:
                    f.write(elegido)
            except OSError:
                pass
            cfg = collector.load_config(cfg_path, pc=elegido)
    except Exception as e:
        msg = "Error en la configuración (%s): %s" % (cfg_path, e)
        if IS_WIN:
            user32.MessageBoxW(None, msg, "SAVER", 0x10)
        else:
            print(msg, file=sys.stderr)
        return 2
    ok, _mutex = single_instance(cfg_path + "|" + cfg["_pc"])
    if not ok:
        if IS_WIN:
            user32.MessageBoxW(None, "SAVER ya está corriendo con esta configuración.\nBuscá el icono en la bandeja (junto al reloj).",
                               "SAVER", 0x40)
        return 0
    try:
        app = App(cfg, cfg_path, args.show or primera_vez)
        app.first_run = primera_vez
        log.info("SAVERNET v%s - PC %s - %d equipos", collector.VERSION, app.pc,
                 len([i for i in cfg["instruments"] if i.get("enabled", True)]))
        app.run()
    except Exception:
        with open(os.path.join(base, "saver_app_error.txt"), "a", encoding="utf-8") as f:
            f.write("%s\n%s\n" % (datetime.datetime.now(), traceback.format_exc()))
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
