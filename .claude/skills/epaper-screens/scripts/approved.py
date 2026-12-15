"""Gera docs/telas/*.png: as telas aprovadas, como aparecem no aparelho (com o canto do
firmware simulado), em dois cenários cada: dados reais das fixtures e um dia bom
simulado com alerta de swell na semana de tendência.

    .venv/bin/python .claude/skills/epaper-screens/scripts/approved.py

Rode depois de toda mudança de layout aprovada pelo usuário e versione as imagens:
elas são a referência visual do que foi decidido (docs/decisoes.md).
"""
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path[:0] = [str(ROOT), str(HERE)]

from PIL import Image, ImageDraw  # noqa: E402

import preview  # noqa: E402
from firmware_overlay import overlay  # noqa: E402
from surf import render_html as H  # noqa: E402
from tests.test_render_html import fc14  # noqa: E402

OUT = ROOT / "docs" / "telas"
NAMES = {"forecast": "surf-hoje", "forecast_14d": "surf-14d", "weather": "tempo"}


def simulated():
    fc = preview.scenario_bom(fc14(alert=True))
    fc["water_c"] = 28
    for d, c in zip(fc["daily_forecast"], ["SOL", "SOL", "NUBL", "CHUVA", "NUBL", "SOL", "SOL",
                                           "SOL", "NUBL", "CHUVA", "CHUVA", "NUBL", "SOL", "SOL"]):
        d.update(condition=c)
        d.pop("storm", None)
    a = dict(fc["swell_alert"], date_label="Qua 23/12", days_away=8, confidence="BAIXA")
    fc["swell_alert"], fc["swell_alerts"] = a, [a]
    day = fc["day"]  # vento variado: mostra os 3 tamanhos de seta e o terral preenchido
    day["w"] = [4, 4, 4, 10, 10, 10, 18, 18, 18, 12, 12, 12, 6, 6, 6, 22][:len(day["w"])]
    # Maluf olha 145: NO terral, SO lateral, SE maral, ENE lateral, N terral
    day["wd"] = ([315] * 3 + [225] * 3 + [150] * 3 + [120] * 3 + [60] * 3 + [0])[:len(day["w"])]
    day["wt"] = [H.wind_kind(d, 145) for d in day["wd"]]
    fc["daily_forecast"][8].update(surf_max=1.7, best_score=6.8, period=13, swell_card="S")
    return fc


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    cases = (("dados reais (fixtures 15/12/2026)", fc14()), ("SIMULADO: dia bom + alerta de swell", simulated()))
    with H.HtmlRenderer() as r:
        for screen, name in NAMES.items():
            sheet = Image.new("L", (792, 2 * 272 + 2 * 18 + 8), 255)
            d = ImageDraw.Draw(sheet)
            y = 0
            for label, fc in cases:
                d.text((4, y + 3), label, fill=0)
                img = overlay(r.shot(H.page(screen, fc)), clock=True)
                sheet.paste(img, (0, y + 18))
                d.rectangle((0, y + 17, 791, y + 17 + 273), outline=128)
                y += 272 + 18 + 8
            sheet.convert("1").save(OUT / f"{name}.png", optimize=True)
            print(OUT / f"{name}.png")


if __name__ == "__main__":
    main()
