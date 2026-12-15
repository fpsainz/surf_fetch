#!/usr/bin/env python3
"""Folha de pré-visualização das 3 telas, renderizadas pelo pipeline real (1-bit).

Cenários (dados das fixtures de teste, 2026-12-15, Morro do Maluf):
  real   - o dia das fixtures (mar fraco, RUIM)
  bom    - mesmo dia com swell/nota/vento simulados (BOM, janela, terral) - SIMULADO
  alerta - fixtures com swell_alert ligado
Cada tela sai em 1x (como no painel) e 2x (para inspecionar pixels).

  .venv/bin/python .claude/skills/epaper-screens/scripts/preview.py OUT_DIR [--scenarios real,bom]
  .venv/bin/python .claude/skills/epaper-screens/scripts/preview.py OUT_DIR --html mockup.html
Rode da raiz do projeto. Saída: OUT_DIR/<cenario>_<tela>.png e OUT_DIR/sheet.png.
"""
import argparse
import copy
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))
from surf import render_html as H  # noqa: E402
from surf.quality import rating  # noqa: E402
from tests.test_render_html import fc14  # noqa: E402

LABEL_H = 18


def scenario_bom(fc):
    fc = copy.deepcopy(fc)
    fc["day"]["h"] = [0.9, 1.0, 1.1, 1.2, 1.2, 1.3, 1.4, 1.4, 1.4, 1.5, 1.5, 1.5, 1.4, 1.3, 1.2, 1.2]
    fc["day"]["s"] = [4.0, 5.0, 6.8, 7.6, 6.2, 3.5]
    fc["next24"]["h"] = [0.9, 1.1, 1.3, 1.4, 1.3, 1.2, 1.0, 0.9]
    fc["next24"]["score"] = [4.0, 5.0, 6.8, 7.6, 6.2, 3.5, 3.0, 2.5]
    for b, ty, kt, per, sc in zip(fc["blocks"], ["Offshore", "Offshore", "Cross-shore", "Onshore"],
                                  (6, 8, 10, 12), (11, 11, 12, 12), (5.0, 6.8, 7.6, 6.2)):
        b.update(wind_type=ty, wind_kt=kt, period=per, score=sc, h_min=1.0, h_max=1.3, rating=rating(sc))
    for p, v in zip(fc["day"]["periods"], [(0.9, 1.2, 6.8, 11, "SE", 7, "Terral"),
                                           (1.3, 1.5, 7.6, 12, "SSE", 11, "Lateral"),
                                           (1.2, 1.4, 4.2, 11, "SSE", 14, "Maral")]):
        p.update(dict(zip(("lo", "hi", "s", "p", "c", "w", "wt"), v)))
    fc["best_window_today"] = {"window": "09h-12h", "start": fc["day"]["t0"] + 3 * 3600,
                               "end": fc["day"]["t0"] + 6 * 3600, "score": 7.6, "rating": "BOM",
                               "why": "Swell SSE 12s • Terral 8kt • Maré enchendo"}
    for i, d in enumerate(fc["daily_forecast"][:14]):
        d["surf_max"] = [0.6, 1.4, 1.2, 0.8, 0.5, 0.7, 1.6, 1.8, 1.1, 0.6, 0.5, 0.9, 1.2, 1.0][i]
        d["best_score"] = [3.0, 7.6, 6.2, 4.0, 2.5, 3.5, 7.0, 8.2, 5.0, 3.0, 2.5, 4.0, 6.0, 4.5][i]
    return fc


SCENARIOS = {
    "real": lambda: fc14(),
    "bom": lambda: scenario_bom(fc14()),
    "alerta": lambda: fc14(alert=True),
}


def stamp(img, text, scale):
    w, h = img.size
    out = Image.new("L", (w * scale, h * scale + LABEL_H), 255)
    out.paste(img.convert("L").resize((w * scale, h * scale), Image.NEAREST), (0, LABEL_H))
    ImageDraw.Draw(out).text((4, 3), text, fill=0)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("out", type=Path)
    ap.add_argument("--scenarios", default="real,bom")
    ap.add_argument("--html", type=Path, help="renderiza um HTML de mockup em vez das telas")
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    tiles = []
    with H.HtmlRenderer() as r:
        if a.html:
            img = r.shot(a.html.read_text(encoding="utf-8"))
            img.save(a.out / f"{a.html.stem}.png")
            tiles += [stamp(img, f"{a.html.name} 1x", 1), stamp(img, "2x", 2)]
        else:
            for name in a.scenarios.split(","):
                fc = SCENARIOS[name]()
                for stem, img in r.frames(fc).items():
                    img.save(a.out / f"{name}_{stem}.png")
                    sim = " (SIMULADO)" if name == "bom" else ""
                    tiles.append(stamp(img, f"{name}{sim} - {stem}", 1))
    W = max(t.size[0] for t in tiles)
    sheet = Image.new("L", (W, sum(t.size[1] + 6 for t in tiles)), 160)
    y = 0
    for t in tiles:
        sheet.paste(t, (0, y))
        y += t.size[1] + 6
    sheet.save(a.out / "sheet.png")
    print(a.out / "sheet.png")


if __name__ == "__main__":
    main()
