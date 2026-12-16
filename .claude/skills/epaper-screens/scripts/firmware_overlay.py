"""Desenha sobre um frame 792x272 o que o firmware desenha no aparelho: hora, data,
Wi-Fi/sync e bateria, com as mesmas fontes (firmware/src/fonts_ui.h) e a mesma
geometria de drawClockOverlay (firmware/src/main.cpp). Só para prévias: o .bin
publicado deixa essa área em branco.

    from firmware_overlay import overlay
    img = overlay(img)                      # relógio de exemplo: 07:40, ter 15/12, sync 07:35
"""
import re
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[4]
SRC = (ROOT / "firmware" / "src" / "fonts_ui.h").read_text(encoding="utf-8")
WIFI = [0x0F, 0xF0, 0x38, 0x1C, 0x60, 0x06, 0x03, 0xC0, 0x0E, 0x70, 0x18, 0x18,
        0x03, 0xC0, 0x06, 0x60, 0x00, 0x00, 0x01, 0x80, 0x03, 0xC0, 0x01, 0x80]


def _font(name):
    bm = bytes(int(x, 16) for x in re.findall(r"0x([0-9A-F]{2})", re.search(
        name + r"Bitmaps\[\] PROGMEM = \{(.*?)\};", SRC, re.S).group(1)))
    gl = [tuple(map(int, g)) for g in re.findall(
        r"\{\s*(-?\d+),\s*(-?\d+),\s*(-?\d+),\s*(-?\d+),\s*(-?\d+),\s*(-?\d+)\}",
        re.search(name + r"Glyphs\[\] PROGMEM = \{(.*?)\n\};", SRC, re.S).group(1))]
    return bm, gl, int(re.search(name + r"Glyphs, 0x([0-9A-F]+)", SRC).group(1), 16)


FONTS = {n: _font(n) for n in ("BarlowClock34", "InterSemi12")}


def _adv(font, s):
    _, gl, f = FONTS[font]
    return sum(gl[ord(c) - f][3] for c in s)


def _text(px, font, x, y, s):
    bm, gl, f = FONTS[font]
    for c in s:
        o, w, h, a, xo, yo = gl[ord(c) - f]
        for k in range(w * h):
            if bm[o + k // 8] >> (7 - k % 8) & 1:
                px[x + xo + k % w, y + yo + k // w] = 0
        x += a


def _status(px, xr, base, sync, batt=3):
    tw = _adv("InterSemi12", sync)
    x = xr - (16 + 4 + tw + 5 + 18)
    for r in range(12):
        for c in range(16):
            if WIFI[r * 2 + c // 8] >> (7 - c % 8) & 1:
                px[x + c, base - 10 + r] = 0
    _text(px, "InterSemi12", x + 20, base, sync)
    bx, by = xr - 18, base - 9
    for i in range(16):
        px[bx + i, by] = px[bx + i, by + 8] = 0
    for j in range(9):
        px[bx, by + j] = px[bx + 15, by + j] = 0
    for j in range(2, 7):
        px[bx + 16, by + j] = px[bx + 17, by + j] = 0
        for b in range(batt):
            px[bx + 2 + b * 3, by + j] = px[bx + 3 + b * 3, by + j] = 0
    return x


def overlay(img: Image.Image, clock=True, hm="07:40", date="ter 15/12", sync="07:35",
            digits=True) -> Image.Image:
    """clock=True: canto do relógio (x=576..792, y=0..48); False: só o status (y=0..24).
    digits=False: modo "sem relógio" escolhido no celular (16/12/2026): o canto fica só com
    a data e o status, sem a hora grande."""
    img = img.convert("L").copy()
    px = img.load()
    if not clock:
        for x in range(696, 792):
            for y in range(24):
                px[x, y] = 255
        _status(px, 788, 17, sync)
        return img
    for x in range(576, 792):
        for y in range(48):
            px[x, y] = 255
    right = 776
    dw = _adv("InterSemi12", date)
    _text(px, "InterSemi12", right - dw, 21, date)
    sx = _status(px, right, 38, sync)
    if not digits:
        return img
    _text(px, "BarlowClock34", min(right - dw, sx) - 10 - _adv("BarlowClock34", hm), 38, hm)
    return img
