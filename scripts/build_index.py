#!/usr/bin/env python3
"""Build output/index.html: a light preview page with every spot's frame and links.

Reads spots.json for the spot list and output/<spot>/forecast.json for metadata.
Spots without output yet are listed as "sem dados". No external assets.
"""
from __future__ import annotations

import html
import json
import sys
from pathlib import Path
from urllib.parse import quote

ROOT = Path(__file__).resolve().parents[1]
FILES = ("forecast.json", "forecast.bin", "forecast.png", "forecast.bmp",
         "forecast_14d.bin", "forecast_14d.png", "forecast_14d.bmp",
         "weather.bin", "weather.png", "weather.bmp")
SCREENS = (("forecast", "Surf hoje"), ("forecast_14d", "Surf 14 dias"), ("weather", "Tempo"))

CSS = """
body{font-family:system-ui,sans-serif;margin:16px;background:#f4f4f2;color:#111}
h1{font-size:20px;margin:0 0 12px}
.grid{display:flex;flex-wrap:wrap;gap:16px}
.card{background:#fff;border:1px solid #ccc;padding:12px;max-width:820px}
.alert{font-size:13px;font-weight:600;margin:0 0 8px}
.card h2{font-size:16px;margin:0 0 6px}
.meta{font-size:13px;color:#444;margin:4px 0 8px}
.card img{display:block;max-width:100%;height:auto;image-rendering:pixelated;border:1px solid #000}
.card figure{margin:0 0 10px}.card figcaption{font-size:12px;font-weight:600;margin:0 0 3px}
.links{font-size:13px;margin-top:8px}.links a{margin-right:10px}
footer{font-size:12px;color:#666;margin-top:16px}
.status{font-size:12px;color:#555;margin:-6px 0 12px}
.status ul{margin:4px 0 0;padding-left:18px;color:#8a4b00}
h2.region{font-size:17px;margin:22px 0 10px;border-bottom:2px solid #111;padding-bottom:4px}
h2.region small{font-weight:400;color:#666}
"""


def status_html(outdir: Path) -> str:
    """One discreet line from status.json (+ warnings list), empty if absent."""
    try:
        st = json.loads((outdir / "status.json").read_text())
    except (OSError, ValueError):
        return ""
    last = (st.get("last_success") or "nunca")[:16].replace("T", " ")
    gen = (st.get("generated") or "?")[:16].replace("T", " ")
    warns = st.get("warnings") or []
    line = f"última execução completa: {html.escape(last)} · gerado {html.escape(gen)}"
    if st.get("run_url"):
        line += f' · <a href="{html.escape(st["run_url"])}">execução</a>'
    line += ' · <a href="status.json">status.json</a> · <a href="spots_index.json">picos</a>'
    if (outdir / "history" / "index.json").exists():
        line += ' · <a href="history/index.json">histórico</a>'
    items = "".join(f"<li>{html.escape(w)}</li>" for w in warns)
    return f'<div class="status">{line}{f"<ul>{items}</ul>" if items else ""}</div>'



def card(key: str, spot: dict, outdir: Path) -> str:
    d = outdir / key
    name = html.escape(spot.get("name", key))
    fc_path = d / "forecast.json"
    if not fc_path.exists():
        return f'<div class="card"><h2>{name}</h2><p class="meta">sem dados ainda</p></div>'
    try:  # um JSON restaurado corrompido custa só este cartão, não a publicação inteira
        fc = json.loads(fc_path.read_text())
        if not isinstance(fc, dict):
            raise ValueError("not an object")
    except (OSError, ValueError, UnicodeDecodeError):
        return f'<div class="card"><h2>{name}</h2><p class="meta">forecast.json ilegível</p></div>'
    href = html.escape(quote(key))
    best = fc.get("best_window_today") or fc.get("best_window_tomorrow")
    meta = [f"atualizado {html.escape(str(fc.get('updated', '?'))[:16].replace('T', ' '))}",
            f"fonte {html.escape(str(fc.get('source')))}",
            f"confiança {html.escape(str(fc.get('confidence') or '-'))}",
            f"vento {html.escape(str(fc.get('wind_source') or '-'))}",
            f"maré {html.escape(str(fc.get('tide_source') or '-'))}"]
    if best:
        meta.append(f"melhor {html.escape(best['window'])} {html.escape(best['rating'])} {best['score']}")
    a = fc.get("swell_alert")
    alert = (f'<p class="alert">⚠ alerta de swell: {html.escape(a.get("summary") or "")}</p>' if a
             else '<p class="meta">sem alerta de swell no horizonte</p>' if "swell_alert" in fc else "")
    def link_label(f: str) -> str:
        stem, ext = f.rsplit(".", 1)
        tag = {"forecast": "", "forecast_14d": "14D ", "weather": "TEMPO "}.get(stem, stem + " ")
        return f"{tag}{ext.upper()}"
    links = " ".join(f'<a href="{href}/{f}">{link_label(f)}</a>' for f in FILES if (d / f).exists())
    img = "".join(f'<figure><figcaption>{cap}</figcaption><img src="{href}/{stem}.png" alt="{cap}: {name}"></figure>'
                  for stem, cap in SCREENS if (d / f"{stem}.png").exists())
    return (f'<div class="card"><h2>{name}</h2><p class="meta">{" · ".join(meta)}</p>'
            f'{alert}{img}<p class="links">{links}</p></div>')


def safe_card(key: str, spot: dict, outdir: Path) -> str:
    """card() that never raises: a forecast.json with an unexpected shape costs one card."""
    try:
        return card(key, spot, outdir)
    except (KeyError, TypeError, AttributeError, ValueError) as e:
        print(f"index: {key}: {type(e).__name__}: {e}", file=sys.stderr)
        name = html.escape(spot.get("name", key))
        return f'<div class="card"><h2>{name}</h2><p class="meta">forecast.json ilegível</p></div>'


def main(outdir: Path = ROOT / "output", spots_file: Path = ROOT / "spots.json") -> Path:
    spots = {k: v for k, v in json.loads(spots_file.read_text()).items() if not k.startswith("_")}
    regions: dict[str, list[str]] = {}
    for k, v in spots.items():  # sections in order of first appearance in spots.json
        regions.setdefault(v.get("region") or "Outros", []).append(safe_card(k, v, outdir))
    body = "\n".join(f'<h2 class="region">{html.escape(r)} <small>({len(cs)})</small></h2>'
                     f'<div class="grid">{"".join(cs)}</div>' for r, cs in regions.items())
    page = f"""<!DOCTYPE html>
<html lang="pt-BR"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>surf_fetch</title><style>{CSS}</style></head>
<body><h1>surf_fetch: previsões</h1>
{status_html(outdir)}
{body}
<footer>Três telas 1-bit 792x272 (CrowPanel 5.79") por pico: surf hoje (forecast.bin),
surf 14 dias (forecast_14d.bin) e tempo (weather.bin). JSON = dados para o ESP32 (schema v5:
blocos, marés, clima com umidade, UV e nascer/pôr do sol, alerta de swell, 14 dias, séries de
24 h); BIN = framebuffer 1bpp, 26 928 bytes cada (bit 1 = preto).</footer>
</body></html>
"""
    outdir.mkdir(parents=True, exist_ok=True)
    path = outdir / "index.html"
    path.write_text(page, encoding="utf-8")
    return path


if __name__ == "__main__":
    print(f"wrote {main()}", file=sys.stderr)
