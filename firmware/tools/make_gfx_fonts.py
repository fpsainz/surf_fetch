"""Gera firmware/src/fonts_ui.h: fontes Adafruit-GFX (1-bit) iguais às das telas.

O relógio e a linha de status do firmware usam as mesmas fontes do renderer Python
(Barlow Condensed SemiBold para a hora, Inter SemiBold para data e status) e a mesma
rasterização: desenho em 4x, média 4x4 e limiar 165 (surf/render_html.py).

    .venv/bin/python firmware/tools/make_gfx_fonts.py
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[2]
FONTS = ROOT / "fonts"
OUT = ROOT / "firmware" / "src" / "fonts_ui.h"
SS, THRESHOLD = 4, 165

SPECS = (  # nome C, arquivo, px, primeiro, último caractere
    ("BarlowClock34", "BarlowCondensed-SemiBold.ttf", 34, "-", ":"),
    ("InterSemi12", "Inter-SemiBold.woff2", 12, " ", "~"),
)


def glyph(font: ImageFont.FreeTypeFont, ch: str, px: int):
    """(bits, w, h, xAdvance, xOffset, yOffset) de um caractere, origem na linha de base."""
    pad = px * 2
    size = pad * 2 + px * 2
    img = Image.new("L", (size * SS, size * SS), 255)
    ImageDraw.Draw(img).text((pad * SS, pad * 2 * SS), ch, font=font, fill=0, anchor="ls")
    small = img.resize((size, size), Image.BOX).point(lambda v: 0 if v < THRESHOLD else 255)
    adv = round(font.getlength(ch) / SS)
    bbox = Image.eval(small, lambda v: 255 - v).getbbox()
    if not bbox:
        return [], 0, 0, adv, 0, 0
    x0, y0, x1, y1 = bbox
    px_ = small.load()
    bits = [1 if px_[x, y] == 0 else 0 for y in range(y0, y1) for x in range(x0, x1)]
    return bits, x1 - x0, y1 - y0, adv, x0 - pad, y0 - pad * 2


def font_c(name, file, px, first, last) -> str:
    font = ImageFont.truetype(str(FONTS / file), px * SS)
    data, glyphs, ymin, ymax = [], [], 0, 0
    tab = max(glyph(font, d, px)[3] for d in "0123456789")  # algarismos tabulares: a hora não "dança"
    for code in range(ord(first), ord(last) + 1):
        bits, w, h, adv, xo, yo = glyph(font, chr(code), px)
        if chr(code).isdigit():
            xo, adv = xo + (tab - adv) // 2, tab
        glyphs.append((len(data), w, h, adv, xo, yo, chr(code)))
        packed = [sum(b << (7 - i) for i, b in enumerate(bits[k:k + 8])) for k in range(0, len(bits), 8)]
        data += packed
        if h:
            ymin, ymax = min(ymin, yo), max(ymax, yo + h)
    rows = ",\n".join("    " + ", ".join(f"0x{b:02X}" for b in data[i:i + 16]) for i in range(0, len(data), 16))
    gl = "\n".join(f"    {{{o:5d}, {w:3d}, {h:3d}, {a:3d}, {xo:4d}, {yo:4d}}},  // {c!r}"
                   for o, w, h, a, xo, yo, c in glyphs)
    return (f"// {file} {px}px, '{first}'..'{last}'\n"
            f"const uint8_t {name}Bitmaps[] PROGMEM = {{\n{rows or '    0x00'}\n}};\n\n"
            f"const GFXglyph {name}Glyphs[] PROGMEM = {{\n{gl}\n}};\n\n"
            f"const GFXfont {name} PROGMEM = {{(uint8_t *){name}Bitmaps, (GFXglyph *){name}Glyphs, "
            f"0x{ord(first):02X}, 0x{ord(last):02X}, {ymax - ymin + 2}}};\n")


def main():
    body = "\n".join(font_c(*s) for s in SPECS)
    OUT.write_text("// Gerado por firmware/tools/make_gfx_fonts.py: não editar à mão.\n"
                   "// Barlow Condensed e Inter: SIL Open Font License 1.1 (fonts/LICENSE-*.txt).\n"
                   "#pragma once\n#include <Adafruit_GFX.h>\n\n" + body, encoding="utf-8")
    print(f"{OUT.relative_to(ROOT)}: {OUT.stat().st_size} bytes")


if __name__ == "__main__":
    main()
