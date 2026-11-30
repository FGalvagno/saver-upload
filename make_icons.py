# -*- coding: utf-8 -*-
"""Genera icons/*.ico a partir de icons/favicon_original.ico (sólo para desarrollo; requiere Pillow).
   saver.ico = icono del programa; saver_<estado>.ico = el mismo con un punto de color (estado) para la bandeja."""
import os
import struct
from PIL import Image, ImageDraw

HERE = os.path.dirname(os.path.abspath(__file__))
ICONS = os.path.join(HERE, "icons")
SIZES = (16, 20, 24, 32, 48)
ESTADOS = {"ok": ((46, 160, 67), (15, 70, 30)), "warn": ((240, 175, 20), (120, 80, 0)),
           "error": ((220, 50, 50), (110, 15, 15)), "paused": ((150, 150, 150), (70, 70, 70)),
           "start": ((60, 130, 210), (20, 55, 110))}


def base(size, src):
    return src.copy() if size == 16 else src.resize((size, size), Image.LANCZOS)


def con_punto(img, fill, border):
    n = img.size[0]
    k = 8
    big = Image.new("RGBA", (n * k, n * k), (0, 0, 0, 0))
    d = ImageDraw.Draw(big)
    cx = cy = (0.70 if n <= 16 else 0.72) * n * k
    r = (0.31 if n <= 16 else 0.28) * n * k
    ring = max(1.0, 0.075 * n) * k
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=border + (255,))
    d.ellipse([cx - r + ring, cy - r + ring, cx + r - ring, cy + r - ring], fill=fill + (255,))
    dot = big.resize((n, n), Image.LANCZOS)
    out = img.copy()
    out.alpha_composite(dot)
    return out


def dib(img):
    """Entrada de ICO en formato BMP (32 bits + máscara AND), compatible con Windows 7."""
    n = img.size[0]
    pix = img.convert("RGBA")
    filas = []
    for y in range(n - 1, -1, -1):                       # de abajo hacia arriba
        fila = bytearray()
        for x in range(n):
            r, g, b, a = pix.getpixel((x, y))
            fila += bytes((b, g, r, a))
        filas.append(bytes(fila))
    mascara = bytes(((n + 31) // 32) * 4 * n)
    cab = struct.pack("<IiiHHIIiiII", 40, n, n * 2, 1, 32, 0, n * n * 4 + len(mascara), 0, 0, 0, 0)
    return cab + b"".join(filas) + mascara


def guardar_ico(path, frames):
    datos = [dib(f) for f in frames]
    out = struct.pack("<HHH", 0, 1, len(frames))
    off = 6 + 16 * len(frames)
    for f, d in zip(frames, datos):
        n = f.size[0]
        out += struct.pack("<BBBBHHII", n, n, 0, 0, 1, 32, len(d), off)
        off += len(d)
    with open(path, "wb") as fh:
        fh.write(out + b"".join(datos))


if __name__ == "__main__":
    src = Image.open(os.path.join(ICONS, "favicon_original.ico")).convert("RGBA")
    guardar_ico(os.path.join(ICONS, "saver.ico"), [base(s, src) for s in SIZES])
    for nombre, (fill, border) in ESTADOS.items():
        guardar_ico(os.path.join(ICONS, "saver_%s.ico" % nombre),
                    [con_punto(base(s, src), fill, border) for s in SIZES])
    print("icons:", sorted(os.listdir(ICONS)))
