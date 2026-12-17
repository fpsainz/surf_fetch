"""HTML + CSS + SVG renderer for the 792x272 panoramic screens (CrowPanel 5.79").

Each screen is a standalone HTML page built only from forecast.json
(templates/base.html + templates/screens.css; the SVG charts are generated here).
One headless Chromium (Playwright) per run takes a 792x272 screenshot at
device_scale_factor 4; it is box-averaged back to 792x272 and thresholded to pure 1-bit
without dithering, so curves and big digits come out smooth, the SVG 25% patterns stay
exact and the text stays sharp. Output: the same frames (and
.bin of 26 928 bytes) as the Pillow renderer, which still draws the classic sizes and
is the fallback (--engine pillow).

Pages load from a virtual host answered by Playwright (fonts from fonts/, anything
else blocked): the render is offline and deterministic.
"""
from __future__ import annotations

import functools
import html as _html
import io
import logging
import math
import os
from pathlib import Path
from string import Template

from PIL import Image

from . import model
from . import render as R
from .quality import RATINGS

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = ROOT / "templates"
FONT_DIR = ROOT / "fonts"
FONT_FILES = ("Inter-Regular.woff2", "Inter-SemiBold.woff2", "Inter-Bold.woff2",
              "JetBrainsMono-Medium.ttf", "JetBrainsMono-Bold.ttf",
              "BarlowCondensed-SemiBold.ttf", "BarlowCondensed-Bold.ttf")
ICON_DIR = TEMPLATE_DIR / "icons"   # Phosphor Icons 2.1.1 (MIT), <name>-bold.svg / <name>-fill.svg
SIZE = (792, 272)
SCREENS = R.SCREENS                 # forecast, forecast_14d, weather
SUPERSAMPLE = 4                     # Chromium draws at 4x; box-averaged down to 792x272 before the
THRESHOLD = 165                     # threshold: smoother curves/big digits; 165 keeps small text weight
GOOD_SCORE = 6.0                    # BOM: solid wave markers, black "best time" box
HOST = "http://surf.local/"
CAP = 0.727                         # Inter cap/digit height (em): vertical centring of labels
CHROMIUM_ARGS = ("--font-render-hinting=full", "--disable-lcd-text", "--disable-gpu")
TITLES = {"forecast": "Surf hoje", "forecast_14d": "Surf 14 dias", "weather": "Tempo"}


# ---------------------------------------------------------------- small builders
@functools.lru_cache(maxsize=None)
def _icon_svg(name: str, style: str) -> str:
    # inline SVG in HTML needs no xmlns: dropping it keeps the pages free of URLs
    return (ICON_DIR / f"{name}-{style}.svg").read_text(encoding="utf-8").replace(
        ' xmlns="http://www.w3.org/2000/svg"', "")


def icon(name: str, size: int, style: str = "fill", cls: str = "") -> str:
    """Inline Phosphor icon (templates/icons) at size px, drawn in currentColor."""
    svg = _icon_svg(name, style)
    c = f' class="{cls}"' if cls else ""
    return svg.replace("<svg ", f'<svg width="{size}" height="{size}"{c} ', 1)


def e(s) -> str:
    return _html.escape(str(s), quote=True)


def n(v: float) -> str:
    """Compact SVG number (one decimal)."""
    return f"{round(v, 1):g}"


_FONTS: dict = {}


def text_w(text: str, size: float, weight: int = 700) -> float:
    """Width of an SVG label in Inter with tabular figures, as Chromium lays it out
    (Pillow + raqm, same font file and OpenType 'tnum'): exact collision boxes."""
    from PIL import ImageFont
    name = {400: "Inter-Regular", 600: "Inter-SemiBold"}.get(weight, "Inter-Bold")
    if name not in _FONTS:
        _FONTS[name] = ImageFont.truetype(str(FONT_DIR / f"{name}.woff2"), 1000)
    try:
        w = _FONTS[name].getlength(text, features=["tnum"])
    except (KeyError, OSError, ValueError):  # Pillow without raqm: plain advances
        w = _FONTS[name].getlength(text)
    return w * size / 1000


def _text(x, y, s, size=10, anchor="middle", cls="", weight=None) -> str:
    """SVG text whose (x, y) is the *baseline* point (Inter, tabular figures)."""
    w = f' font-weight="{weight}"' if weight else ""
    c = f' class="{cls}"' if cls else ""
    return f'<text x="{n(x)}" y="{n(y)}" font-size="{size}" text-anchor="{anchor}"{w}{c}>{e(s)}</text>'


def _ctext(x, cy, s, size=10, anchor="middle", cls="", weight=None) -> str:
    """Text vertically centred on cy (digits/caps)."""
    return _text(x, cy + CAP * size / 2, s, size, anchor, cls, weight)


def _path(pts: list[tuple[float, float]]) -> str:
    """Smooth path through the points: Catmull-Rom as cubic Béziers (same curve as
    render._smooth, so a sampled point lies on what is drawn)."""
    if len(pts) < 3:
        return "M" + " L".join(f"{n(x)} {n(y)}" for x, y in pts)
    p = [pts[0]] + pts + [pts[-1]]
    d = [f"M{n(pts[0][0])} {n(pts[0][1])}"]
    for i in range(1, len(p) - 2):
        p0, p1, p2, p3 = p[i - 1], p[i], p[i + 1], p[i + 2]
        c1 = (p1[0] + (p2[0] - p0[0]) / 6, p1[1] + (p2[1] - p0[1]) / 6)
        c2 = (p2[0] - (p3[0] - p1[0]) / 6, p2[1] - (p3[1] - p1[1]) / 6)
        d.append(f"C{n(c1[0])} {n(c1[1])} {n(c2[0])} {n(c2[1])} {n(p2[0])} {n(p2[1])}")
    return " ".join(d)


def _pattern(pid: str) -> str:
    """25% tone: one black pixel per 2x2 cell, pixel-aligned (svg at integer offsets)."""
    return (f'<defs><pattern id="{pid}" width="2" height="2" patternUnits="userSpaceOnUse">'
            f'<rect width="1" height="1" fill="#000"/></pattern></defs>')


def _hline(x0, x1, y, dash=None, width=1) -> str:
    da = f' stroke-dasharray="{dash}"' if dash else ""
    yy = int(y) + 0.5 if width % 2 else round(y)
    return f'<line class="crisp" x1="{n(x0)}" y1="{yy}" x2="{n(x1)}" y2="{yy}" stroke="#000" stroke-width="{width}"{da}/>'


def _svg(w, h, inner: str, cls="layer", style="") -> str:
    st = f' style="{style}"' if style else ""
    return f'<svg class="{cls}" width="{w}" height="{h}" viewBox="0 0 {w} {h}"{st}>{inner}</svg>'


# ---------------------------------------------------------------- icons (inline SVG)
def conf_svg(level, color="#000") -> str:
    k = R.CONF_FILLED.get(level)
    if not k:
        return ""
    dots = "".join(f'<circle cx="{4 + i * 8.5}" cy="4.5" r="{3.2 if i < k else 2.8}" '
                   + (f'fill="{color}"/>' if i < k else f'fill="none" stroke="{color}" stroke-width="1"/>')
                   for i in range(3))
    return f'<span>CONF</span><svg width="26" height="9" viewBox="0 0 26 9">{dots}</svg>'


def sun_tri_svg(up: bool, size=12) -> str:
    d = "M5 1.5 L10 9.5 L0 9.5 Z" if up else "M0 0.5 L10 0.5 L5 8.5 Z"
    return f'<svg width="{size}" height="{size}" viewBox="0 0 10 10"><path d="{d}" fill="#000"/></svg>'


def wx_icon(kind, size=24, storm=False) -> str:
    """Weather glyph (viewBox 24): SOL, LIMPO (moon), NUBL, CHUVA (+ storm bolt)."""
    c, r = 12.0, 10.0
    body = []
    if kind == "SOL":
        body.append(f'<circle cx="12" cy="12" r="{n(r * 0.45)}" fill="#000"/>')
        import math
        for k in range(8):
            a = math.radians(k * 45)
            body.append(f'<line x1="{n(c + math.cos(a) * r * 0.68)}" y1="{n(c + math.sin(a) * r * 0.68)}" '
                        f'x2="{n(c + math.cos(a) * r * 1.05)}" y2="{n(c + math.sin(a) * r * 1.05)}" '
                        'stroke="#000" stroke-width="2.2" stroke-linecap="round"/>')
    elif kind == "LIMPO":  # crescent moon: disc minus an offset disc (icons sit on white)
        body.append('<circle cx="12" cy="12" r="8.5" fill="#000"/><circle cx="16.5" cy="8.5" r="7.5" fill="#fff"/>')
    elif kind in ("NUBL", "CHUVA"):
        top = c - (r * 0.38 if kind == "CHUVA" else -r * 0.1)
        body.append(f'<g fill="#000"><ellipse cx="{n(c - .55 * r)}" cy="{n(top + .175 * r)}" rx="{n(.45 * r)}" ry="{n(.375 * r)}"/>'
                    f'<ellipse cx="{n(c - .05 * r)}" cy="{n(top - .15 * r)}" rx="{n(.5 * r)}" ry="{n(.55 * r)}"/>'
                    f'<ellipse cx="{n(c + .475 * r)}" cy="{n(top + .1 * r)}" rx="{n(.525 * r)}" ry="{n(.45 * r)}"/>'
                    f'<rect x="{n(c - .6 * r)}" y="{n(top + .1 * r)}" width="{n(1.2 * r)}" height="{n(.45 * r)}"/></g>')
        y0 = top + 0.55 * r
        if kind == "CHUVA" and storm:
            pts = [(c + .15 * r, y0), (c - .35 * r, y0 + .55 * r), (c, y0 + .55 * r), (c - .25 * r, y0 + 1.05 * r),
                   (c + .45 * r, y0 + .35 * r), (c + .1 * r, y0 + .35 * r), (c + .35 * r, y0)]
            body.append(f'<polygon points="{" ".join(f"{n(x)},{n(y)}" for x, y in pts)}" fill="#000"/>')
        elif kind == "CHUVA":
            for k in (-1, 0, 1):
                x = c + k * r * 0.5
                body.append(f'<line x1="{n(x)}" y1="{n(y0 + .2 * r)}" x2="{n(x - .22 * r)}" y2="{n(y0 + .8 * r)}" '
                            'stroke="#000" stroke-width="2" stroke-linecap="round"/>')
    else:
        return f'<svg width="{size}" height="{size}"></svg>'
    return f'<svg width="{size}" height="{size}" viewBox="0 0 24 24">{"".join(body)}</svg>'


def _header(fc: dict, sub: str, width: int) -> str:
    """Spot name + subtitle at the same (x, y) on every screen (sub is HTML)."""
    return (f'<div class="hdr" style="width:{width}px"><div class="name fit">{e(fc.get("spot", "?"))}</div>'
            f'<div class="sub">{sub}</div></div>')


def _pager(screen: str, color="#000") -> str:
    """Page indicator: ● ○ ○ / ○ ● ○ / ○ ○ ●."""
    k = SCREENS.index(screen)
    dots = "".join(f'<circle cx="{3.5 + i * 9.5}" cy="4" r="{2.6 if i == k else 2.3}" '
                   + (f'fill="{color}"/>' if i == k else f'fill="none" stroke="{color}" stroke-width="1"/>')
                   for i in range(3))
    return f'<svg class="pager" width="27" height="8" viewBox="0 0 27 8">{dots}</svg>'


# ---------------------------------------------------------------- 1. surf today & 24 h
# Mesma escala do motor (decisão de 16/12/2026): FLAT < 2, RUIM < 4, REGULAR < 6, BOM < 8, CLÁSSICO.
LEVELS = RATINGS


def level(score) -> tuple[int, str]:
    """Condition scale of the engine from the 0-10 score: 1 FLAT .. 5 CLÁSSICO (0 = unknown)."""
    if score is None:
        return 0, "--"
    return next((k + 1, name) for k, (lim, name) in enumerate(LEVELS) if score < lim)


def _extremes(t0: int, tide_cm: list, tides: list) -> list[tuple[int, float, bool]]:
    """Highs/lows of the hourly tide inside the window: parabolic vertex of each local
    max/min, snapped to the exact harmonic extreme from fc['tides'] when one is close."""
    out = []
    for k in range(1, len(tide_cm) - 1):
        a, b, c = tide_cm[k - 1], tide_cm[k], tide_cm[k + 1]
        if None in (a, b, c) or not ((b > a and b >= c) or (b < a and b <= c)):
            continue
        den = a - 2 * b + c
        off = 0.5 * (a - c) / den if den else 0.0
        ts, h = int(t0 + (k + off) * 3600), (b - 0.25 * (a - c) * off) / 100
        near = [t for t in tides if t.get("h") is not None and abs(t["ts"] - ts) <= 3600]
        if near:
            ts, h = near[0]["ts"], near[0]["h"]
        out.append((ts, h, b > a))
    return out


def dec(v: float | None) -> str:
    """Metres with a decimal comma: 0.3 -> '0,3'."""
    return "--" if v is None else f"{v:.1f}".replace(".", ",")


def _range(lo, hi) -> str:
    if hi is None:
        return "--"
    return dec(hi) if lo is None or abs(hi - lo) < 0.05 else f"{dec(lo)}–{dec(hi)}"


WINDOW_MIN = 4.0                    # best window shown only from REGULAR; below, "Próximo bom"
TODAY_X0, TODAY_COL = 256, 32       # focus-day chart: 16 hourly columns of 32 px (pixel grid)
WX_PHOSPHOR = {"SOL": "sun", "LIMPO": "moon", "NUBL": "cloud", "CHUVA": "cloud-rain"}


def wind_arrow(x, y, from_deg, kt, kind) -> str:
    """Pointer arrow towards where the wind blows; 3 sizes by strength (<8, 8-15, >15 kt:
    12/14/18) and the 2 px stroke of the wave bars. kind T/L/M as on the Tempo screen:
    terral solid, maral white, lateral with its right half black."""
    s = 12 if kt < 8 else (14 if kt <= 15 else 18)
    d = f"M0 {-s} L{n(s * .78)} {s} L0 {n(s * .45)} L{n(-s * .78)} {s} Z"
    out = f'<g transform="translate({round(x)} {y}) rotate({(from_deg + 180) % 360:.0f})">'
    if kind == "T":
        out += f'<path d="{d}" fill="#000"/>'
    else:
        out += f'<path d="{d}" fill="#fff" stroke="#000" stroke-width="2" stroke-linejoin="round"/>'
        if kind == "L":
            out += f'<path d="M0 {-s} L{n(s * .78)} {s} L0 {n(s * .45)} Z" fill="#000"/>'
    return out + "</g>"


def _next_good(fc: dict) -> tuple[dict | None, str]:
    """First day after today whose best score reaches WINDOW_MIN, with its 'Sáb 26' label."""
    for i, d in enumerate((fc.get("daily_forecast") or [])[1:], 1):
        if (d.get("best_score") or 0) >= WINDOW_MIN:
            return d, f"{R._dow(fc, i)} {(d.get('date') or '')[:2]}".strip()
    return None, ""


def _wx_strip(fc: dict) -> str:
    """Top band x=256..568: weather now | UV index."""
    wn = fc.get("weather_now") or {}
    if wn.get("temp_c") is None:
        return ""
    storm = (fc.get("daily_forecast") or [{}])[0].get("storm") and wn.get("condition") == "CHUVA"
    ic = "cloud-lightning" if storm else WX_PHOSPHOR.get(wn.get("condition"), "cloud")
    lo, hi = wn.get("temp_min_c"), wn.get("temp_max_c")
    mm = f"{lo}°–{hi}°" if lo is not None and hi is not None else ""
    cells = [f'<div class="cell">{icon(ic, 30, "bold")}<span class="big">{wn["temp_c"]}°</span>'
             f'<span class="txt">{e((wn.get("desc") or "").lower())}<br>{e(mm)}</span></div>']
    if wn.get("uv_index") is not None:
        cells.append(f'<div class="cell">{icon("sun", 30, "bold")}<span class="big">UV {wn["uv_index"]}</span>'
                     f'<span class="txt">índice<br>{e((wn.get("uv_label") or "").lower())}</span></div>')
    return f'<div class="wxs">{"<i></i>".join(cells)}</div>'


def wx_bold(cond, size: int, storm=False) -> str:
    """Phosphor bold (outline) weather icon, the same family as the top band of screen 1."""
    return icon("cloud-lightning" if storm and cond == "CHUVA" else WX_PHOSPHOR.get(cond, "cloud"), size, "bold")


def warn_glyph(big: bool = False) -> str:
    """Swell-alert mark on the pixel grid: black triangle with a white '!' (2 px stroke).
    14x13 in the tag of screen 1, 18x16 beside TENDÊNCIA on screen 2. Phosphor's warning
    lost the '!' in the 1-bit threshold."""
    if big:
        return ('<svg width="18" height="16" viewBox="0 0 18 16">'
                '<path d="M9 1 L17.5 15.5 L0.5 15.5 Z" fill="#000" stroke="#000" stroke-width="1" stroke-linejoin="round"/>'
                '<rect x="8" y="5.5" width="2" height="5.5" fill="#fff"/><rect x="8" y="12" width="2" height="2" fill="#fff"/></svg>')
    return ('<svg width="14" height="13" viewBox="0 0 14 13">'
            '<path d="M7 1 L13.5 12.5 L0.5 12.5 Z" fill="#000" stroke="#000" stroke-width="1" stroke-linejoin="round"/>'
            '<rect x="6" y="4.5" width="2" height="4.5" fill="#fff"/><rect x="6" y="10" width="2" height="1.5" fill="#fff"/></svg>')


def _swell_tag(fc: dict) -> str:
    """Swell alert as a small outlined tag beside 'AGORA': only swells peaking on days
    8-14 are alerted (quality.swell_alerts), so here it just says which day."""
    a = fc.get("swell_alert")
    if not a:
        return ""
    day = (a.get("date_label") or "")[:6].upper()  # "Qua 23/12" -> "QUA 23"
    return f'<span class="swtag">{warn_glyph()}SWELL {e(day)}</span>'


def _today_left(fc: dict) -> tuple[str, dict | None]:
    """Verdict now, height now, best window (or next good day), swell and water."""
    b = (fc.get("blocks") or [{}])[0]
    out = []
    if b:
        h0 = int(b["time"][:2])
        out.append(f'<div class="krow"><span class="kicker">AGORA · {h0:02d}–{(h0 + 3) % 24:02d}h</span>'
                   f'{_swell_tag(fc)}</div>')
    out.append(f'<div class="verdict fit">{e(level(b.get("score"))[1])}</div>')
    hs = _range(b.get("h_min"), b.get("h_max"))
    out.append(f'<div class="hnow">{e(hs)}{"<small>m</small>" if hs != "--" else ""}</div>')
    win = fc.get("best_window_today")
    good = bool(win and (win.get("score") or 0) >= WINDOW_MIN)
    if good:
        box = (f'{icon("star", 14, "fill")}<b>Melhor {e(win["window"].replace("-", "–"))} · '
               f'{e(level(win["score"])[1])}</b>')
    else:
        d, lab = _next_good(fc)
        box = (f'<span>Próximo bom</span><b>{e(lab)} · {dec(d.get("surf_max"))} m</b>' if d
               else '<span>Sem dia bom em 14 dias</span>')
    # CLÁSSICO e REGULAR são longos: a caixa encolhe 1 px para não encostar no gráfico.
    long_ = good and len(level(win["score"])[1]) >= 7
    out.append(f'<div class="wbox{" long" if long_ else ""}">{box}</div>')
    sw = " ".join(t for t in (b.get("swell_card") or "", f"{b['period']}s" if b.get("period") else "") if t) or "--"
    bits = [f'<span>{icon("waves", 20, "bold")}{e(sw)}</span>']
    if fc.get("water_c") is not None:
        bits.append(f'<span>{icon("drop", 20, "bold")}{fc["water_c"]} °C</span>')
    out.append(f'<div class="facts">{"".join(bits)}</div>')
    return f'<div class="left">{"".join(out)}</div>', (win if good else None)


def _chart_hoje(fc: dict, wins: list[dict]) -> str:
    """16 hours from the current 3 h block (moves with each update), x=256..768: wind every
    3 h on top (arrow size = strength, terral solid, lateral half black, maral white), tide
    as a 25% area behind the wave bars, one bar per hour (solid inside a best window that
    is worth it, today's or tomorrow's) with its height every 3 h, 'agora' line. The new
    day's name replaces 00h on the axis."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    day = fc.get("day") or {}
    t0, hs = day.get("t0"), day.get("h") or []
    x0, cw = TODAY_X0, TODAY_COL
    x1 = x0 + 16 * cw
    top, base = 150, 246
    xc = lambda i: x0 + i * cw + cw // 2  # noqa: E731
    g = [_pattern("d25t")]
    if not t0 or not hs:
        g.append(_hline(x0, x1, base))
        g.append(_ctext((x0 + x1) / 2, 200, "SEM PREVISÃO HORÁRIA", 12))
        return _svg(792, 272, "".join(g))
    w, wd, wt = day.get("w") or [], day.get("wd") or [], day.get("wt") or []
    for k in range(0, 16, 3):
        if k < len(w) and w[k] is not None and k < len(wd) and wd[k] is not None:
            g.append(wind_arrow(xc(k), 76, wd[k], w[k], wt[k] if k < len(wt) else None))
            g.append(_text(xc(k), 112, f"{w[k]} kt", 14))
            g.append(_text(xc(k), 125, model.cardinal(wd[k]) or "", 12, weight=600))
    vals = [v for v in hs if v is not None]
    vmax = max(1.0, max(vals, default=0) * 1.1)
    yv = lambda v: round(base - v / vmax * (base - top))  # noqa: E731
    tide = [v for v in (day.get("tide") or [])[:16]]
    if len(tide) >= 2 and None not in tide:
        tlo, thi = min(tide), max(tide)
        ty = lambda v: (base - 26) - (v - tlo) / max(10, thi - tlo) * 50  # noqa: E731 (cm)
        pts = [(x0, ty(tide[0]))] + [(xc(i), ty(v)) for i, v in enumerate(tide)] + [(x1, ty(tide[-1]))]
        d = _path(pts)
        g.append(f'<path d="{d} L{x1} {base} L{x0} {base} Z" fill="url(#d25t)"/>')
        g.append(f'<path d="{d}" fill="none" stroke="#000" stroke-width="2" stroke-linejoin="round"/>')
    spans = [((w["start"] - t0) / 3600, (w["end"] - t0) / 3600) for w in wins
             if w and w.get("start") and w.get("end")]
    inwin = lambda i: any(a <= i < b for a, b in spans)  # noqa: E731
    for i, v in enumerate(hs[:16]):
        if v is None:
            continue
        bx, yt = x0 + i * cw + 3, yv(v)
        bh = max(3, base - yt)
        if inwin(i):
            g.append(f'<rect class="crisp bar win" x="{bx}" y="{yt}" width="26" height="{bh}" fill="#000"/>')
        else:
            g.append(f'<rect class="crisp bar" x="{bx + 1}" y="{yt + 1}" width="24" height="{bh - 1}" '
                     f'fill="#fff" stroke="#000" stroke-width="2"/>')
    def value_box(k):  # where the bar's height label of hour k goes (x0, y0, x1, y1)
        yt = yv(hs[k])
        return (xc(k) - 15, yt + 3, xc(k) + 15, yt + 19) if base - yt >= 22 else \
               (xc(k) - 15, yt - 18, xc(k) + 15, yt - 1)
    vboxes = [value_box(k) for k in range(0, 16, 3) if k < len(hs) and hs[k] is not None]
    hit = lambda b: any(b[0] < v[2] and v[0] < b[2] and b[1] < v[3] and v[1] < b[3] for v in vboxes)  # noqa: E731
    if len(tide) >= 3 and None not in tide:
        for ts, h, high in _extremes(t0, tide, fc.get("tides") or []):
            k = (ts - t0) / 3600
            if 1.5 <= k <= 15:  # an extreme right at 06h would sit on the first bars
                hhmm = datetime.fromtimestamp(ts, ZoneInfo(fc.get("tz") or "America/Sao_Paulo")).strftime("%Hh%M")
                x, y = round(x0 + (k + .5) * cw), round(ty(h * 100))
                # Below the point; if that would cover a bar's height, above it (2026-12-15:
                # "relocar o dado, colocando ele acima ao invés de em baixo da linha").
                dy = 5 if not hit((x - 38, y + 5, x + 38, y + 21)) else -24
                g.append(f'<circle cx="{x}" cy="{y}" r="4" fill="#000" stroke="#fff" stroke-width="2"/>')
                g.append(f'<rect x="{x - 38}" y="{y + dy}" width="76" height="16" rx="3" fill="#fff"/>')
                g.append(_text(x, y + dy + 12, f'{"cheia" if high else "seca"} {hhmm}', 12, weight=600))
    g.append(f'<line class="crisp" x1="{x0}" y1="{base + .5}" x2="{x1}" y2="{base + .5}" stroke="#000" stroke-width="1"/>')
    tz = ZoneInfo(fc.get("tz") or "America/Sao_Paulo")
    for k in range(0, 16, 3):
        t = datetime.fromtimestamp(t0 + k * 3600, tz)
        g.append(_text(xc(k), base + 15, R.DOW_PT[t.weekday()] if t.hour == 0 else f"{t.hour:02d}h", 12,
                       weight=None if t.hour == 0 else 600))
        if k < len(hs) and hs[k] is not None:
            yt = yv(hs[k])
            if base - yt >= 22:
                fill = ' fill="#fff"' if inwin(k) else ""
                g.append(f'<text class="hv" x="{xc(k)}" y="{yt + 16}" font-size="15" text-anchor="middle"{fill}>'
                         f'{dec(hs[k])}</text>')
            else:
                g.append(f'<text class="hv halo" x="{xc(k)}" y="{yt - 5}" font-size="15" text-anchor="middle">'
                         f'{dec(hs[k])}</text>')
    now = fc.get("updated_ts")
    if now and 0 <= (now - t0) / 3600 <= 16:
        nx = round(x0 + ((now - t0) / 3600 + .5) * cw) + .5
        # Only the line (2026-12-15: "Somente a linha é suficiente"); it starts below the
        # weather strip so it never touches its text.
        g.append(f'<line x1="{nx}" y1="60" x2="{nx}" y2="{base}" stroke="#000" stroke-width="1"/>')
    return _svg(792, 272, "".join(g))


def screen_forecast(fc: dict) -> str:
    """Surf today: verdict/height now, best window, swell and water on the left; weather
    now + UV on top; the focus day 06h-21h (wind, tide, waves) on the right.
    x=576..792, y=0..48 stays blank: the ESP32 draws clock, date, Wi-Fi and battery there."""
    hdr = _header(fc, conf_svg(fc.get("confidence")), 240)
    left, win = _today_left(fc)
    tmw = fc.get("best_window_tomorrow")  # at night the chart reaches tomorrow morning
    wins = [win] + ([tmw] if tmw and (tmw.get("score") or 0) >= WINDOW_MIN else [])
    return f'{hdr}{left}{_wx_strip(fc)}{_chart_hoje(fc, wins)}{_pager("forecast")}'


# ---------------------------------------------------------------- 2. surf 14 days
D14_X0, D14_COL, D14_BAR = 20, 54, 32   # 14 columns of 54 px (x=20..776), bars 32 px wide
CLOUD_D = "M-12 11 H12 A6.5 6.5 0 0 0 13.5 -1.8 A10 10 0 0 0 -5 -5.5 A7.6 7.6 0 0 0 -12 11 Z"


def wx_outline(x, cy, cond, storm, tmax) -> str:
    """Day weather as an outline glyph with the max temperature inside: sun = ring with
    rays, cloud, cloud + drops (rain) or + bolt (storm)."""
    import math
    o = [f'<g transform="translate({x} {cy})" fill="none" stroke="#000" stroke-width="2" '
         'stroke-linecap="round" stroke-linejoin="round">']
    if cond in ("SOL", "LIMPO"):
        o.append('<circle r="12"/>')
        for k in range(8):
            a = math.radians(k * 45 + 22.5)
            o.append(f'<line x1="{n(15.5 * math.cos(a))}" y1="{n(15.5 * math.sin(a))}" '
                     f'x2="{n(19 * math.cos(a))}" y2="{n(19 * math.sin(a))}"/>')
        ty = 5.5
    else:
        dy = -4 if cond == "CHUVA" else 0
        o.append(f'<path transform="translate(0 {dy})" d="{CLOUD_D}"/>')
        ty = 7 + dy
        if cond == "CHUVA" and storm:
            o.append('<path d="M2 10 L-3 16 L1 16 L-2 22"/>')
        elif cond == "CHUVA":
            o += [f'<line x1="{xx}" y1="11" x2="{xx - 2}" y2="16"/>' for xx in (-7, 0, 7)]
    o.append("</g>")
    if tmax is not None:
        o.append(f'<text class="hv" x="{x}" y="{n(cy + ty)}" font-size="15" text-anchor="middle">{tmax}°</text>')
    return "".join(o)


def wx_small(cond, storm, size: int = 26) -> str:
    """The outline glyph of screen 2 (wx_outline, no temperature) as a small inline icon
    for lists; the stroke stays 2 px whatever the size."""
    k = size / 44
    g = wx_outline(0, 0, cond, storm, None).replace('stroke-width="2"', f'stroke-width="{n(2 / k)}"', 1)
    return f'<svg width="{size}" height="{size}" viewBox="-22 -22 44 44">{g}</svg>'


def _trend_alerts(fc: dict) -> list[dict]:
    """Swell alerts of the trend week (days 8-14): quality.swell_alerts, or the single
    swell_alert of an older forecast.json when it falls there."""
    alerts = fc.get("swell_alerts")
    if alerts is None:
        alerts = [fc["swell_alert"]] if fc.get("swell_alert") else []
    return [a for a in alerts if (a.get("days_away") or 0) >= 7]


def _alert_line(alerts: list[dict]) -> str:
    """Only the day(s): the bar of that day already shows height, the arrow direction and
    the label below the period. "SWELL Qua 23" / "SWELL Qua 23 · Sáb 26"."""
    return "SWELL " + " · ".join((a.get("date_label") or "")[:6] for a in alerts)


def _best_band(fc: dict, days: list) -> str:
    """Top band x=250..568: the best day of the fortnight | how many days are worth it."""
    good = [(i, d) for i, d in enumerate(days) if (d.get("best_score") or 0) >= WINDOW_MIN]
    if good:
        i, d = max(good, key=lambda t: (t[1]["best_score"], -t[0]))
        lab = "Hoje" if i == 0 else f"{R._dow(fc, i)} {(d.get('date') or '')[:2]}"
        c1 = (f'<div class="cell">{icon("star", 22, "fill")}<span class="big">{e(lab)}</span>'
              f'<span class="txt">melhor dia<br>{dec(d.get("surf_max"))} m</span></div>')
    else:
        c1 = '<div class="cell"><span class="txt">nenhum dia bom<br>nos próximos 14</span></div>'
    k = len(good)
    c2 = (f'<div class="cell"><span class="big">{k}</span>'
          f'<span class="txt">{"dia que vale" if k == 1 else "dias que valem"}<br>o surf</span></div>')
    return f'<div class="best">{c1}<i></i>{c2}</div>'


def _chart_14d(fc: dict, days: list) -> str:
    """Calendar of 14 columns: day on top, weather glyph with the max temperature, wave
    bar (solid when the day is worth it, number inside), swell arrow + direction/period.
    Weekends framed by a dotted line; days 8-14 after a divider: TENDÊNCIA, with the
    trend-week swell alerts beside it."""
    g = [_pattern("d25w")]
    if not days:
        g.append(_ctext(396, 150, "PANORAMA INDISPONÍVEL", 14))
        return _svg(792, 272, "".join(g))
    x0, cw, bw = D14_X0, D14_COL, D14_BAR
    top, base = 134, 224
    vals = [d["surf_max"] for d in days if d.get("surf_max") is not None]
    vmax = max(max(vals, default=0) * 1.2, 0.8)  # a weak fortnight must not look big
    yv = lambda v: round(base - v / vmax * (base - top))  # noqa: E731
    xc = lambda i: x0 + i * cw + cw // 2  # noqa: E731
    over = []
    xs = x0 + 7 * cw + .5
    if len(days) > 7:
        g.append(f'<line x1="{xs}" y1="52" x2="{xs}" y2="266" stroke="#000" stroke-width="1"/>')
    for i, d in enumerate(days):
        x = xc(i)
        if d.get("condition") or d.get("temp_max") is not None:  # no weather: no glyph
            g.append(wx_outline(x, 88, d.get("condition"), d.get("storm"), d.get("temp_max")))
        v = d.get("surf_max")
        if v is not None:
            yt = yv(v)
            bx = x0 + i * cw + (cw - bw) // 2
            good = (d.get("best_score") or 0) >= WINDOW_MIN
            if good:
                g.append(f'<rect class="crisp bar win" x="{bx}" y="{yt}" width="{bw}" height="{base - yt}" fill="#000"/>')
            else:
                sw = 1 if i >= 7 else 2  # trend week: lighter outline
                g.append(f'<rect class="crisp bar" x="{n(bx + sw / 2)}" y="{n(yt + sw / 2)}" width="{bw - sw}" '
                         f'height="{n(base - yt - sw / 2)}" fill="#fff" stroke="#000" stroke-width="{sw}"/>')
            if base - yt >= 24:
                fill = ' fill="#fff"' if good else ""
                over.append(f'<text class="hv" x="{x}" y="{yt + 19}" font-size="17" text-anchor="middle"{fill}>{dec(v)}</text>')
            else:
                over.append(f'<text class="hv halo" x="{x}" y="{yt - 5}" font-size="17" text-anchor="middle">{dec(v)}</text>')
        card = d.get("swell_card")
        if card in R.CARD_DEG:  # where the swell goes (the wind arrows' shape, outlined)
            g.append(f'<path transform="translate({x} 237) rotate({n((R.CARD_DEG[card] + 180) % 360)})" '
                     'd="M0 -8 L6.2 8 L0 3.6 L-6.2 8 Z" fill="#fff" stroke="#000" stroke-width="1.8" stroke-linejoin="round"/>')
        sp = " ".join(t for t in (card or "", f"{d['period']}s" if d.get("period") else "") if t)
        if sp:
            g.append(_text(x, 260, sp, 12, weight=600))
        dow = R._dow(fc, i)
        g.append(_text(x, 64, "Hoje" if i == 0 else f"{dow} {(d.get('date') or '')[:2]}", 12, weight=700))
        if dow == "Sáb" or (dow == "Dom" and i == 0):
            w = (2 if dow == "Sáb" and i < len(days) - 1 else 1) * cw - 2
            g.append(f'<rect class="weekend" x="{x0 + i * cw + 1.75}" y="49.75" width="{w - 1.5}" height="214.5" rx="10" '
                     'fill="none" stroke="#000" stroke-width="1.5" stroke-dasharray="2 3"/>')
    g.append(f'<line class="crisp" x1="{x0}" y1="{base + .5}" x2="{x0 + len(days) * cw}" y2="{base + .5}" '
             'stroke="#000" stroke-width="1"/>')
    g += over
    if len(days) > 7:
        alerts = _trend_alerts(fc)
        if alerts:
            txt = _alert_line(alerts)  # TENDÊNCIA | ⚠ SWELL Qua 23
            g.append(f'<rect x="{xs + 2}" y="110" width="{round(113 + text_w(txt, 12))}" height="20" fill="#fff"/>')
            g.append(f'<line x1="{xs + 80.5}" y1="114" x2="{xs + 80.5}" y2="128" stroke="#000" stroke-width="1.5"/>')
            g.append(f'<g transform="translate({xs + 88} 111)">{warn_glyph(big=True)}</g>')
            g.append(_text(xs + 109, 125, txt, 12, "start", cls="alert14"))
        g.append(_text(xs + 6, 125, "TENDÊNCIA", 11, "start"))
    return _svg(792, 272, "".join(g))


def screen_14d(fc: dict) -> str:
    """Which days of the next two weeks are worth it? Best day + count on top (x=250..568),
    a 14-day calendar below. x=576..792, y=0..48 stays blank: the ESP32 draws the clock."""
    days = (fc.get("daily_forecast") or [])[:14]
    hdr = _header(fc, "", 240)
    return hdr + _best_band(fc, days) + _chart_14d(fc, days) + _pager("forecast_14d")


# ---------------------------------------------------------------- 3. weather
# Three parts without labels: now (x 0..252) | next 24 h (262..518) | next 7 days (534..780).
# x=576..792, y=0..48 stays blank: the ESP32 draws the clock, as on screens 1 and 2.
WX_X0, WX_X1 = 262, 518             # next-24 h chart: 8 slots of 32 px (one per 3 h block)
WK_X0, WK_X1 = 534, 780             # week: 7 columns from tomorrow
FEELS_MIN = 2                       # feels-like shown only when it differs this much (°C)
GUST_MIN, GUST_DELTA = 15, 10       # gust shown when >= 15 kt and 10 kt over the mean (METAR rule)
UV_WORDS = {"BAIXO": "baixo", "MOD": "moderado", "ALTO": "alto", "M.ALTO": "muito alto", "EXTR": "extremo"}
TREND = {"CAINDO": ("caindo", 90), "SUBINDO": ("subindo", -90), "ESTAVEL": ("estável", 0)}
WIND_KIND = {"Offshore": "T", "Cross-shore": "L", "Onshore": "M"}
WIND_KIND_PT = {"T": "terral", "L": "lateral", "M": "maral"}
RAIN_TONES = ((80, "#000"), (50, "url(#r50)"), (20, "url(#n4)"))  # chance -> fill; < 20 % blank
SYNODIC = 29.530588853              # days; reference new moon 2000-01-06 18:14 UTC
NEW_MOON_TS = 947182440


def show_gust(wind_kt, gust_kt) -> bool:
    return (wind_kt is not None and gust_kt is not None
            and gust_kt >= GUST_MIN and gust_kt - wind_kt >= GUST_DELTA)


def wind_kind(deg, facing) -> str | None:
    """T (terral) / L (lateral) / M (maral) for this beach, None without a facing."""
    return WIND_KIND.get(model.wind_type(deg, facing)) if deg is not None and facing is not None else None


def moon_age(ts: float) -> float:
    """Moon age as a fraction of the synodic month: 0 new, .25 first quarter, .5 full."""
    return ((ts - NEW_MOON_TS) / 86400 / SYNODIC) % 1


def moon_glyph(age: float, r: int = 6) -> str:
    """The moon as seen from the southern hemisphere (waxing = lit on the left): dark
    side black, lit side white (limb arc + terminator half-ellipse), 1.5 px ring."""
    c = r + 1
    k = math.cos(2 * math.pi * age)        # 1 new .. -1 full
    left_lit = age < 0.5
    limb = 0 if left_lit else 1
    term = (1 if left_lit else 0) if k > 0 else (0 if left_lit else 1)
    d = f"M{c} {c - r} A{r} {r} 0 0 {limb} {c} {c + r} A{n(abs(k) * r)} {r} 0 0 {term} {c} {c - r} Z"
    return (f'<svg width="{2 * c}" height="{2 * c}" viewBox="0 0 {2 * c} {2 * c}">'
            f'<circle cx="{c}" cy="{c}" r="{r}" fill="#000"/><path d="{d}" fill="#fff"/>'
            f'<circle cx="{c}" cy="{c}" r="{r}" fill="none" stroke="#000" stroke-width="1.5"/></svg>')


def phase_events(fc: dict, first: int = 1, count: int = 7) -> dict[int, float]:
    """{daily index: phase} for the days on which a principal phase (new 0, first quarter
    .25, full .5, last quarter .75) happens, noon to noon in local time."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    ts = fc.get("updated_ts")
    if ts is None:
        return {}
    d0 = datetime.fromtimestamp(ts, ZoneInfo(fc.get("tz") or "UTC")).replace(
        hour=12, minute=0, second=0, microsecond=0).timestamp()
    out = {}
    for i in range(first, first + count):
        a0, a1 = moon_age(d0 + (i - 1) * 86400), moon_age(d0 + i * 86400)
        for q in (0, .25, .5, .75):
            if (a0 < q <= a1) or (q == 0 and a1 < a0):
                out[i] = q
    return out


def tlm_arrow(x, y, deg, kind, s=8, halo=False) -> str:
    """Wind arrow pointing where the wind goes: black = terral, white = maral,
    half black (its right half) = lateral. halo: a 2 px white outline, so the arrow
    stays readable over the 25 % area and the night lines."""
    d = f"M0 {-s} L{n(s * .78)} {s} L0 {n(s * .45)} L{n(-s * .78)} {s} Z"
    out = [f'<g transform="translate({round(x)} {round(y)}) rotate({(deg + 180) % 360:.0f})">']
    if halo:
        out.append(f'<path d="{d}" fill="#fff" stroke="#fff" stroke-width="5.8" stroke-linejoin="round"/>')
    out += [
           f'<path d="{d}" fill="{"#000" if kind == "T" else "#fff"}" stroke="#000" stroke-width="1.8" '
           'stroke-linejoin="round"/>']
    if kind == "L":
        out.append(f'<path d="M0 {-s} L{n(s * .78)} {s} L0 {n(s * .45)} Z" fill="#000"/>')
    return "".join(out) + "</g>"


def beach_compass(deg, facing, r: int = 19) -> str:
    """North-up disc with the coast line (perpendicular to the beach facing) and the wind
    now through the centre: maral = all white; terral = black arrow; lateral = the half
    of the disc on the side the wind comes from (split by the shore-normal) in 25 %."""
    kind = wind_kind(deg, facing)
    c = r + 2
    pt = lambda b: (c + r * math.sin(math.radians(b)), c - r * math.cos(math.radians(b)))  # noqa: E731
    parts = ['<defs><pattern id="bc25" width="2" height="2" patternUnits="userSpaceOnUse">'
             '<rect width="1" height="1" fill="#000"/></pattern></defs>']
    if kind == "L":
        a = facing if (deg - facing) % 360 < 180 else facing + 180
        (x1, y1), (x2, y2) = pt(a), pt(a + 180)
        parts.append(f'<path d="M{c} {c} L{n(x1)} {n(y1)} A{r} {r} 0 0 1 {n(x2)} {n(y2)} Z" fill="url(#bc25)"/>')
    if facing is not None:
        (cx1, cy1), (cx2, cy2) = pt(facing + 90), pt(facing - 90)
        parts.append(f'<line x1="{n(cx1)}" y1="{n(cy1)}" x2="{n(cx2)}" y2="{n(cy2)}" stroke="#000" stroke-width="2"/>')
    parts.append(f'<circle cx="{c}" cy="{c}" r="{r}" fill="none" stroke="#000" stroke-width="1.5"/>')
    parts.append(f'<text x="{c}" y="0" font-size="11" text-anchor="middle">N</text>')
    parts.append(tlm_arrow(c, c, deg, kind, 10))
    return f'<svg width="{2 * c}" height="{2 * c + 9}" viewBox="0 -9 {2 * c} {2 * c + 9}">{"".join(parts)}</svg>'


def _hm(s) -> float | None:
    """'18:48' -> 18.8 (hours)."""
    try:
        return int(s[:2]) + int(s[3:5]) / 60
    except (TypeError, ValueError):
        return None


def _nights(fc: dict, t0: int) -> list[tuple[float, float, bool]]:
    """Night spans in hours from t0, clipped to 0..24 (sunset -> next sunrise, today's
    times every day), with whether the sunset itself is inside the window."""
    wn = fc.get("weather_now") or {}
    ss, sr = _hm(wn.get("sunset")), _hm(wn.get("sunrise"))
    if ss is None or sr is None:
        return []
    h0 = R._local_hour(fc, t0)
    out = []
    for day in (-24, 0, 24):
        a, b = ss + day - h0, sr + day + 24 - h0
        if max(0, a) < min(24, b):
            out.append((max(0, a), min(24, b), a >= 0))
    return out


def _wx_now(fc: dict) -> str:
    """Left column: condition, big temperature (+ feels-like under °C), water and
    humidity, pressure and trend; the wind now with the beach compass at the foot."""
    wn = fc.get("weather_now") or {}
    if wn.get("temp_c") is None:
        return '<div class="none" style="left:0;width:252px;top:152px">SEM DADOS</div>'
    storm = (fc.get("daily_forecast") or [{}])[0].get("storm")
    feels = wn.get("feels_c")
    feels = (f'<span>{icon("thermometer", 17, "bold")}{feels}°</span>'
             if feels is not None and abs(feels - wn["temp_c"]) >= FEELS_MIN else "<span></span>")
    out = [f'<div class="tl"><div class="desc fit">{e((wn.get("desc") or "").capitalize())}</div>'
           f'<div class="nowrow">{wx_bold(wn.get("condition"), 56, storm)}'
           f'<span class="big">{wn["temp_c"]}</span><div class="deg"><b>°C</b>{feels}</div></div>']
    bits = []
    if fc.get("water_c") is not None:
        bits.append(f'{icon("waves", 18, "bold")}água <b>{fc["water_c"]}°C</b>')
    if wn.get("humidity_pct") is not None:
        hum = f'{icon("drop", 18, "bold")}<b>{wn["humidity_pct"]}%</b>'
        bits.append(f"<em>{hum}</em>" if bits else hum)
    if bits:
        out.append(f'<div class="ln">{"".join(bits)}</div>')
    if wn.get("pressure_hpa") is not None:
        word, rot = TREND.get(wn.get("pressure_trend"), ("", 0))
        arrow = (f'<svg width="18" height="18" viewBox="-9 -9 18 18"><g transform="rotate({rot})" fill="none" '
                 'stroke="#000" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">'
                 '<path d="M-6 0 H6 M2 -4 L6 0 L2 4"/></g></svg>') if word else ""
        out.append(f'<div class="ln">{arrow}<b>{wn["pressure_hpa"]} hPa</b> {word}</div>')
    out.append("</div>")
    b = (fc.get("blocks") or [{}])[0]
    if b.get("wind_kt") is not None and b.get("wind_dir") is not None:
        facing = fc.get("facing")
        kind = wind_kind(b["wind_dir"], facing)
        t2 = " · ".join(t for t in (WIND_KIND_PT.get(kind, ""),
                                    f"raj. {b['gust_kt']}" if show_gust(b["wind_kt"], b.get("gust_kt")) else "") if t)
        out.append(f'<div class="wnow">{beach_compass(b["wind_dir"], facing)}<div><div class="t1">'
                   f'{b["wind_kt"]} kt {model.cardinal(b["wind_dir"])}</div><div class="t2">{e(t2)}</div></div></div>')
    return "".join(out)


def _wx_band(fc: dict) -> str:
    """Top band (x 250..568): the rain peak of the next 24 h and today's max UV + its hour."""
    cells = []
    n24 = fc.get("next24") or {}
    rain, t0 = [r for r in (n24.get("rain") or [])[:8]], n24.get("t0")
    if t0 and any(r is not None for r in rain):
        k = max(range(len(rain)), key=lambda i: rain[i] or 0)
        txt = f"chuva<br>às {R._local_hour(fc, t0 + k * 10800):02d}h" if rain[k] else "chuva<br>nas 24 h"
        cells.append(f'<div class="cell">{icon("umbrella", 30, "bold")}<span class="big">{rain[k] or 0}%</span>'
                     f'<span class="txt">{txt}</span></div>')
    wn = fc.get("weather_now") or {}
    uv, lab = wn.get("uv_max", wn.get("uv_index")), wn.get("uv_max_label", wn.get("uv_label"))
    if uv is not None:
        peak = f"<br>pico {e(wn['uv_peak'])}" if wn.get("uv_peak") else ""
        cells.append(f'<div class="cell">{icon("sun", 30, "bold")}<span class="big">UV {uv}</span>'
                     f'<span class="txt">{e(UV_WORDS.get(lab, (lab or "").lower()))}{peak}</span></div>')
    return f'<div class="wxs">{"<i></i>".join(cells)}</div>' if cells else ""


def _sun_row(fc: dict, xh, x0, x1, y) -> list[str]:
    """Sunset/sunrise over the night edges (row y, with a tick down to the chart), never
    overlapping; tonight's moon phase centred between them when it fits."""
    wn = fc.get("weather_now") or {}
    marks = []
    nights = _nights(fc, fc["next24"]["t0"])
    for a, b, starts in nights:
        if starts:
            marks.append((xh(a), wn["sunset"]))
        if xh(b) < x1:
            marks.append((xh(b), wn["sunrise"]))
    g, last, taken = [], x0 - 99, []
    for x, t in sorted(marks):
        txt = t.replace(":", "h")
        w = round(text_w(txt, 12, 600)) + 20
        xs = min(max(round(x - w / 2), x0, last + 8), x1 - w)
        g.append(f'<g transform="translate({xs} {y - 13})">{icon("sun-horizon", 17, "bold")}</g>')
        g.append(_text(xs + 20, y, txt, 12, "start", weight=600))
        g.append(f'<line class="crisp" x1="{round(x) + .5}" y1="{y + 5}" x2="{round(x) + .5}" y2="{y + 12}" '
                 'stroke="#000" stroke-width="1"/>')
        taken.append((xs, xs + w))
        last = xs + w
    if fc.get("updated_ts") is not None:
        for a, b, _ in nights:
            cx = round((xh(a) + min(x1, xh(b))) / 2)
            if all(cx + 9 < lo or cx - 9 > hi for lo, hi in taken) and x0 + 8 < cx < x1 - 8:
                g.append(f'<g transform="translate({cx - 7} {y - 12})">{moon_glyph(moon_age(fc["updated_ts"]))}</g>')
                break
    return g


def _wx_24h(fc: dict) -> list[str]:
    """Next 24 h from the current 3 h block (rolls with every hourly run): sunset/sunrise
    row with the night edges as lines, temperature curve (labels at the high and the
    low), wind curve over a 25 % area with T/L/M arrows every 6 h and the strongest hour
    labelled, rain chance as one strip of 8 cells, hours (the new day's name at 00h)."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    x0, x1 = WX_X0, WX_X1
    n24 = fc.get("next24") or {}
    t0, temps = n24.get("t0"), (n24.get("temp") or [])[:23]
    if not t0 or all(t is None for t in temps):
        return [_ctext((x0 + x1) / 2, 160, "SEM DADOS", 12)]
    slot = (x1 - x0) / 8
    xh = lambda h: x0 + (h / 3 + .5) * slot  # noqa: E731  hour h from t0
    g = [_pattern("n4"), '<defs><pattern id="r50" width="2" height="2" patternUnits="userSpaceOnUse">'
         '<rect width="1" height="1" fill="#000"/><rect x="1" y="1" width="1" height="1" fill="#000"/></pattern></defs>']
    for a, b, _ in _nights(fc, t0):   # night: only its edges, as lines
        for h, edge in ((a, a > 0), (b, xh(b) < x1)):
            if edge:
                g.append(f'<line class="crisp" x1="{round(xh(h)) + .5}" y1="88" x2="{round(xh(h)) + .5}" y2="218" '
                         'stroke="#000" stroke-width="1"/>')
    # temperature lane y 100..140
    tv = [t for t in temps if t is not None]
    lo, hi = min(tv), max(tv)
    ty = lambda t: 140 - (t - lo) / max(1, hi - lo) * 40  # noqa: E731
    for run in R._runs([xh(i) for i in range(len(temps))], temps):
        g.append(f'<path d="{_path([(x, ty(t)) for x, t in run])}" fill="none" stroke="#000" stroke-width="2.5" '
                 'stroke-linejoin="round"/>')
    imax = temps.index(hi)
    imin = temps.index(lo, imax) if lo in temps[imax:] else temps.index(lo)
    for i, above in ((imax, True), (imin, False)) if hi != lo else ((imax, True),):
        x, y = xh(i), ty(temps[i])
        g.append(f'<circle cx="{n(x)}" cy="{n(y)}" r="4" fill="#000" stroke="#fff" stroke-width="2"/>')
        ly = y - 8 if above else y + 21
        lx = min(max(x, x0 + 14), x1 - 14)
        g.append(f'<rect x="{round(lx - 14)}" y="{round(ly - 15)}" width="28" height="18" fill="#fff"/>')
        g.append(f'<text class="hv" x="{n(lx)}" y="{n(ly)}" font-size="18" text-anchor="middle">{temps[i]}°</text>')
    # wind lane y 176..212
    wind, wd = (n24.get("wind") or [])[:23], n24.get("wd") or []
    present = [w for w in wind if w is not None]
    if present:  # an hour without data breaks the line there; nothing is interpolated
        top, bot = 176, 212
        vmax = max(10, max(present))
        yw = lambda w: bot - w / vmax * (bot - top)  # noqa: E731
        xs = [xh(i) for i in range(len(wind))]
        for run in R._runs(xs, wind):
            pts = [(x, yw(w)) for x, w in run]
            if len(pts) == 1:  # an isolated hour: a dot, no line drawn to absent neighbours
                g.append(f'<circle cx="{n(pts[0][0])}" cy="{n(pts[0][1])}" r="2.5" fill="#000"/>')
                continue
            d = _path(pts)
            g.append(f'<path d="{d} L{n(pts[-1][0])} {bot} L{n(pts[0][0])} {bot} Z" fill="url(#n4)"/>')
            g.append(f'<path d="{d}" fill="none" stroke="#000" stroke-width="2" stroke-linejoin="round"/>')
        i = max((j for j in range(len(wind)) if wind[j] is not None), key=lambda j: wind[j])
        x, y = xs[i], yw(wind[i])
        lab = f"{wind[i]} kt"
        w = text_w(lab, 12)
        lx = min(max(x - w / 2, x0), x1 - w)
        g.append(f'<rect x="{round(lx - 3)}" y="{round(y - 26)}" width="{round(w + 6)}" height="16" fill="#fff"/>')
        g.append(_text(lx, y - 13, lab, 12, "start"))
        for h in range(0, len(wind), 6):
            deg = wd[h // 3] if h // 3 < len(wd) else None
            if deg is not None and wind[h] is not None:
                g.append(tlm_arrow(xs[h], yw(wind[h]), deg, wind_kind(deg, fc.get("facing")) or "M", 8, halo=True))
    # rain strip y 226..240
    rain = (n24.get("rain") or [])[:8]
    if any(r is not None for r in rain):
        for k, r in enumerate(rain):
            fill = next((f for lim, f in RAIN_TONES if (r or 0) >= lim), None)
            if fill:
                xa = round(x0 + k * slot) + 1
                g.append(f'<rect x="{xa}" y="226" width="{round(x0 + (k + 1) * slot) - 1 - xa}" height="14" fill="{fill}"/>')
        g.append(f'<rect class="crisp" x="{x0 + .5}" y="225.5" width="{x1 - x0 - 1}" height="15" fill="none" '
                 'stroke="#000" stroke-width="1"/>')
    # hours every 6 h; at midnight the new day's name (its neighbours give way to it)
    tz = ZoneInfo(fc.get("tz") or "UTC")
    hours = [datetime.fromtimestamp(t0 + k * 10800, tz) for k in range(8)]
    mid = next((k for k, t in enumerate(hours) if t.hour == 0), None)
    show = {k for k in range(0, 8, 2) if mid is None or mid % 2 == 0 or abs(k - mid) > 1}
    for k in sorted(show | ({mid} if mid is not None else set())):
        if k == mid:
            g.append(_text(xh(3 * k), 258, R.DOW_PT[hours[k].weekday()], 12))
        else:
            g.append(_text(xh(3 * k), 258, f"{hours[k].hour:02d}h", 12, weight=600))
    return g + _sun_row(fc, xh, x0, x1, 76)


def _wx_week(fc: dict) -> list[str]:
    """Next 7 days (from tomorrow) as narrow columns: weekday, date (+ the moon glyph on
    a principal phase), outline weather glyph, vertical min-max bar on a common scale
    (max above, min below) and the rain chance at the foot."""
    x0, x1 = WK_X0, WK_X1
    days = (fc.get("daily_forecast") or [])[1:8]
    rows = [d for d in days if d.get("temp_min") is not None and d.get("temp_max") is not None]
    if not rows:
        return [_ctext((x0 + x1) / 2, 160, "SEM DADOS", 12)]
    wmin, wmax = min(d["temp_min"] for d in rows), max(d["temp_max"] for d in rows)
    top, bot = 140, 214
    yt = lambda t: bot - (t - wmin) / max(1, wmax - wmin) * (bot - top)  # noqa: E731
    cw = (x1 - x0) / 7
    phases = phase_events(fc)
    g = []
    for i, d in enumerate(days, 1):
        x = round(x0 + (i - .5) * cw)
        g.append(_text(x, 68, R._dow(fc, i), 12))
        date = (d.get("date") or "")[:2]
        if i in phases:
            w = text_w(date, 12, 600) + 3 + 14
            g.append(_text(x - w / 2, 82, date, 12, "start", weight=600))
            g.append(f'<g transform="translate({n(x + w / 2 - 14)} 71)">{moon_glyph(phases[i])}</g>')
        else:
            g.append(_text(x, 82, date, 12, weight=600))
        if d.get("condition"):
            g.append(f'<g transform="translate({x - 13} 88)">{wx_small(d.get("condition"), d.get("storm"), 26)}</g>')
        if d in rows:
            a, b = round(yt(d["temp_max"])), round(yt(d["temp_min"]))
            b = max(b, a + 8)
            g.append(f'<rect x="{x - 4}" y="{a}" width="8" height="{b - a}" rx="4" fill="#000"/>')
            g.append(_text(x, a - 5, f'{d["temp_max"]}°', 12))
            g.append(_text(x, b + 15, f'{d["temp_min"]}°', 12, weight=600))
        if d.get("precip_prob") is not None:
            g.append(_text(x, 259, f'{d["precip_prob"]}%', 11))
    return g


def screen_weather(fc: dict) -> str:
    """Now | next 24 h | next 7 days, without section labels. x=576..792, y=0..48 stays
    blank: the ESP32 draws the clock, date, Wi-Fi, sync and battery there."""
    g = _wx_24h(fc) + _wx_week(fc)
    g += [f'<line class="crisp" x1="{x}" y1="60" x2="{x}" y2="264" stroke="#000" stroke-width="1"/>'
          for x in (252.5, 528.5)]
    return (_header(fc, "", 240) + _wx_now(fc) + _wx_band(fc) + _svg(792, 272, "".join(g))
            + _pager("weather"))


# ---------------------------------------------------------------- pages
BUILDERS = {"forecast": screen_forecast, "forecast_14d": screen_14d, "weather": screen_weather}


def page(screen: str, fc: dict, fonts: str = "fonts/") -> str:
    """Full HTML document of one screen. fonts: URL prefix of the font files."""
    base = Template((TEMPLATE_DIR / "base.html").read_text(encoding="utf-8"))
    css = (TEMPLATE_DIR / "screens.css").read_text(encoding="utf-8")
    cls = {"forecast": "today", "forecast_14d": "d14", "weather": "wx"}[screen]
    return base.substitute(screen=cls, title=e(f"{fc.get('spot', '?')} · {TITLES[screen]}"), fonts=fonts,
                           css=css, body=BUILDERS[screen](fc))


def save_html(fc: dict, outdir: Path) -> list[Path]:
    """Debug copies of the 3 pages (open in a browser to tweak the CSS); fonts are
    referenced relative to the output folder."""
    outdir.mkdir(parents=True, exist_ok=True)
    rel = os.path.relpath(FONT_DIR, outdir).replace(os.sep, "/") + "/"
    paths = []
    for stem in SCREENS:
        p = outdir / f"{stem}.html"
        p.write_text(page(stem, fc, rel), encoding="utf-8")
        paths.append(p)
    return paths


def to_1bit(png: bytes, threshold: int = THRESHOLD) -> Image.Image:
    """Screenshot (SUPERSAMPLE x) -> box-averaged to 792x272 -> pure 1-bit by a fixed
    threshold (no dithering: the 1 px SVG patterns land on whole 4x4 blocks and stay exact)."""
    g = Image.open(io.BytesIO(png)).convert("L")
    if g.size != SIZE:
        g = g.resize(SIZE, Image.BOX)
    return g.point(lambda v: 255 if v >= threshold else 0).convert("1", dither=Image.Dither.NONE)


_DRIVER = {"pw": None, "users": 0}  # one Playwright driver per process, shared


def _driver_acquire():
    if _DRIVER["pw"] is None:
        from playwright.sync_api import sync_playwright
        _DRIVER["pw"] = sync_playwright().start()
    _DRIVER["users"] += 1
    return _DRIVER["pw"]


def _driver_release():
    _DRIVER["users"] -= 1
    if _DRIVER["users"] <= 0 and _DRIVER["pw"] is not None:
        try:
            _DRIVER["pw"].stop()
        finally:
            _DRIVER.update(pw=None, users=0)


class HtmlRenderer:
    """One headless Chromium for a whole run (every spot and screen). Use as a
    context manager; starts lazily on the first frame."""

    launches = 0  # class-wide counter (tests check that a run reuses one browser)

    def __init__(self):
        self._pw = self._browser = self._page = None
        self._html = ""
        self.error: str | None = None  # set by the caller after a failure: stop retrying

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    def start(self):
        if self._page is not None:
            return
        self._pw = _driver_acquire()
        try:
            self._browser = self._pw.chromium.launch(args=list(CHROMIUM_ARGS))
            ctx = self._browser.new_context(viewport={"width": SIZE[0], "height": SIZE[1]},
                                            device_scale_factor=SUPERSAMPLE, locale="pt-BR")
            ctx.route("**/*", self._serve)
            self._page = ctx.new_page()
        except Exception:
            self.close()
            raise
        HtmlRenderer.launches += 1
        log.info("html renderer: chromium %s", self._browser.version)

    def _serve(self, route):
        url = route.request.url
        if not url.startswith(HOST):
            return route.abort()  # offline: nothing leaves the machine
        path = url[len(HOST):].split("?")[0]
        if path == "screen.html":
            return route.fulfill(body=self._html, content_type="text/html; charset=utf-8")
        name = path.removeprefix("fonts/")
        if path.startswith("fonts/") and name in FONT_FILES:
            return route.fulfill(path=str(FONT_DIR / name))
        return route.abort()

    def shot(self, html: str) -> Image.Image:
        self.start()
        self._html = html
        self._page.goto(HOST + "screen.html", wait_until="load")
        self._page.wait_for_function("window.__ready === true", timeout=15000)
        png = self._page.screenshot(type="png", clip={"x": 0, "y": 0, "width": SIZE[0], "height": SIZE[1]},
                                    animations="disabled", caret="hide")
        return to_1bit(png)

    def frames(self, fc: dict) -> dict[str, Image.Image]:
        return {stem: self.shot(page(stem, fc)) for stem in SCREENS}

    def close(self):
        if self._browser is not None:
            try:
                self._browser.close()
            except Exception:  # noqa: BLE001 - closing a dead browser is not an error
                pass
        if self._pw is not None:
            _driver_release()
        self._pw = self._browser = self._page = None


def frames(fc: dict, renderer: HtmlRenderer | None = None) -> dict[str, Image.Image]:
    """{stem: 1-bit 792x272 image} for the 3 screens (one-off browser if none given)."""
    if renderer is not None:
        return renderer.frames(fc)
    with HtmlRenderer() as r:
        return r.frames(fc)
