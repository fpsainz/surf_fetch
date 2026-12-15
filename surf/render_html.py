"""HTML + CSS + SVG renderer for the 792x272 panoramic screens (CrowPanel 5.79").

Each screen is a standalone HTML page built only from forecast.json
(templates/base.html + templates/screens.css; the SVG charts are generated here).
One headless Chromium (Playwright) per run takes a 792x272 screenshot at
device_scale_factor 1. The PNG is then thresholded to pure 1-bit without dithering, so
the SVG 25% patterns stay exact and the text stays sharp. Output: the same frames (and
.bin of 26 928 bytes) as the Pillow renderer, which still draws the classic sizes and
is the fallback (--engine pillow).

Pages load from a virtual host answered by Playwright (fonts from fonts/, anything
else blocked): the render is offline and deterministic.
"""
from __future__ import annotations

import html as _html
import io
import logging
import os
from pathlib import Path
from string import Template

from PIL import Image

from . import model
from . import render as R

log = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_DIR = ROOT / "templates"
FONT_DIR = ROOT / "fonts"
FONT_FILES = ("Inter-Regular.woff2", "Inter-SemiBold.woff2", "Inter-Bold.woff2",
              "JetBrainsMono-Medium.ttf", "JetBrainsMono-Bold.ttf")
SIZE = (792, 272)
SCREENS = R.SCREENS                 # forecast, forecast_14d, weather
THRESHOLD = 150                     # luminance below this -> black (calibrated on 9-10 px text)
GOOD_SCORE = 6.0                    # BOM: solid wave markers, black "best time" box
HOST = "http://surf.local/"
CAP = 0.727                         # Inter cap/digit height (em): vertical centring of labels
CHROMIUM_ARGS = ("--font-render-hinting=full", "--disable-lcd-text", "--disable-gpu")
TITLES = {"forecast": "Surf hoje", "forecast_14d": "Surf 14 dias", "weather": "Tempo"}


# ---------------------------------------------------------------- small builders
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
def arrow_g(x, y, r, from_deg, width=2.4) -> str:
    """Arrow pointing where the swell travels (from + 180), as an SVG group."""
    head = r * 0.62
    return (f'<g transform="translate({n(x)} {n(y)}) rotate({n((from_deg + 180) % 360)})">'
            f'<line x1="0" y1="{n(r)}" x2="0" y2="{n(-r + head * 0.8)}" stroke="currentColor" stroke-width="{width}"/>'
            f'<path d="M0 {n(-r)} L{n(head * 0.62)} {n(-r + head)} L{n(-head * 0.62)} {n(-r + head)} Z" fill="currentColor"/></g>')


def arrow_svg(from_deg, size=26) -> str:
    h = size / 2
    return (f'<svg width="{size}" height="{size}" viewBox="{-h} {-h} {size} {size}">'
            f'{arrow_g(0, 0, h - 1, from_deg, max(2.0, size / 11))}</svg>')




def conf_svg(level, color="#000") -> str:
    k = R.CONF_FILLED.get(level)
    if not k:
        return ""
    dots = "".join(f'<circle cx="{4 + i * 8.5}" cy="4.5" r="{3.2 if i < k else 2.8}" '
                   + (f'fill="{color}"/>' if i < k else f'fill="none" stroke="{color}" stroke-width="1"/>')
                   for i in range(3))
    return f'<span>CONF</span><svg width="26" height="9" viewBox="0 0 26 9">{dots}</svg>'


def warn_svg(size=15, fg="currentColor", cut="#000") -> str:
    """Warning triangle in fg with the exclamation mark cut out in cut."""
    return (f'<svg width="{size}" height="{size}" viewBox="0 0 24 24"><path d="M12 1.5 L23 21.5 H1 Z" fill="{fg}"/>'
            f'<rect x="10.6" y="8" width="2.8" height="7.5" fill="{cut}"/>'
            f'<rect x="10.6" y="17" width="2.8" height="2.8" fill="{cut}"/></svg>')


def wave_icon_svg(size=44) -> str:
    """Bold curling ocean wave glyph for the main hero block (viewBox 44x38)."""
    return (
        f'<svg class="wave-ic" width="{size}" height="{round(size * 38 / 44)}" viewBox="0 0 44 38">'
        '<path d="M2 29 C8 29 12 23 15 16 C18 8 24 4 31 5 C36 6 39 10 38 15 C37 18 33 19 31 17 '
        'C29 15 30 12 32 12 C28 10 24 13 24 18 C24 23 28 27 35 27 L42 27 L42 32 L2 32 Z" fill="#000"/>'
        '<path d="M2 35 Q12 32 22 35 T42 35" fill="none" stroke="#000" stroke-width="2" stroke-linecap="round"/>'
        '</svg>'
    )


def stars_svg(score, count=5, size=14) -> str:
    """5-star quality rating mapped from 0..10 score (filled, half-filled, or outline)."""
    import math
    s = 0.0 if score is None else max(0.0, min(10.0, float(score)))
    halves = int(s + 0.5)  # 0..10 half-stars -> 0.0 .. 5.0 stars (round-half-up)
    gap = 2
    step = size + gap
    W = count * size + (count - 1) * gap
    star_d = "M7 0.7 L8.9 4.7 L13.3 5.3 L10.1 8.4 L10.9 12.8 L7 10.7 L3.1 12.8 L3.9 8.4 L0.7 5.3 L5.1 4.7 Z"
    out = []
    for i in range(count):
        tx = i * step
        rem = halves - i * 2
        if rem >= 2:
            out.append(f'<g transform="translate({tx} 0)"><path d="{star_d}" fill="#000" stroke="#000" stroke-width="1"/></g>')
        elif rem == 1:
            cid = f"sh{i}"
            out.append(
                f'<defs><clipPath id="{cid}"><rect x="0" y="0" width="7" height="14"/></clipPath></defs>'
                f'<g transform="translate({tx} 0)">'
                f'<path d="{star_d}" fill="#000" clip-path="url(#{cid})"/>'
                f'<path d="{star_d}" fill="none" stroke="#000" stroke-width="1.2"/></g>'
            )
        else:
            out.append(f'<g transform="translate({tx} 0)"><path d="{star_d}" fill="none" stroke="#000" stroke-width="1.2"/></g>')
    return f'<svg class="stars" width="{W}" height="{size}" viewBox="0 0 {W} 14">{"".join(out)}</svg>'


def compass_svg(from_deg, kind="swell", size=74) -> str:
    """Graphic compass rose (circle + cardinal ticks/labels + exact-angle arrow).

    Arrow points where the swell/wind travels (from_deg + 180), with an origin dot
    on the rim at from_deg so both incoming direction and travel vector are obvious.
    """
    import math
    c = size / 2
    r = 25.0
    out = [
        f'<circle cx="{n(c)}" cy="{n(c)}" r="{n(r)}" fill="none" stroke="#000" stroke-width="1.5"/>',
    ]
    # 8 radial ticks around the rim
    for k in range(8):
        ang = math.radians(k * 45 - 90)
        inner = r - (3.5 if k % 2 == 0 else 2.2)
        out.append(
            f'<line x1="{n(c + math.cos(ang) * inner)}" y1="{n(c + math.sin(ang) * inner)}" '
            f'x2="{n(c + math.cos(ang) * r)}" y2="{n(c + math.sin(ang) * r)}" '
            f'stroke="#000" stroke-width="{"1.5" if k % 2 == 0 else "1"}"/>'
        )
    # Cardinal letters around the circle
    out.append(_ctext(c, 5.5, "N", 8.5, weight=700))
    out.append(_ctext(c, size - 5.0, "S", 8, weight=600))
    out.append(_ctext(size - 5.0, c, "L", 8, weight=600))
    out.append(_ctext(5.0, c, "O", 8, weight=600))
    if from_deg is not None:
        travel = (float(from_deg) + 180.0) % 360.0
        # Origin dot at incoming bearing on rim
        a_from = math.radians(float(from_deg) - 90.0)
        ox, oy = c + math.cos(a_from) * (r - 1.5), c + math.sin(a_from) * (r - 1.5)
        out.append(f'<circle cx="{n(ox)}" cy="{n(oy)}" r="2.6" fill="#000"/>')
        ar = r - 6.5
        if kind == "swell":
            out.append(
                f'<g transform="translate({n(c)} {n(c)}) rotate({n(travel)})">'
                f'<line x1="0" y1="{n(ar - 1)}" x2="0" y2="{n(-ar + 8)}" stroke="#000" stroke-width="3" stroke-linecap="round"/>'
                f'<path d="M0 {n(-ar - 1)} L6.5 {n(-ar + 10)} L-6.5 {n(-ar + 10)} Z" fill="#000"/></g>'
            )
        else:
            # Wind arrow: crisply distinct hollow dart + feathered tail
            out.append(
                f'<g transform="translate({n(c)} {n(c)}) rotate({n(travel)})">'
                f'<line x1="0" y1="{n(ar - 1)}" x2="0" y2="{n(-ar + 9)}" stroke="#000" stroke-width="2.2"/>'
                f'<line x1="-4.5" y1="{n(ar - 2)}" x2="4.5" y2="{n(ar - 2)}" stroke="#000" stroke-width="1.8"/>'
                f'<path d="M0 {n(-ar - 1)} L6 {n(-ar + 10.5)} L0 {n(-ar + 7.5)} L-6 {n(-ar + 10.5)} Z" '
                'fill="#fff" stroke="#000" stroke-width="1.8" stroke-linejoin="round"/></g>'
            )
    else:
        out.append(_ctext(c, c, "--", 10))
    return f'<svg class="compass" width="{size}" height="{size}" viewBox="0 0 {size} {size}">{"".join(out)}</svg>'


def _hatch_pattern(pid: str) -> str:
    """Pixel-aligned 4x4 diagonal hatch (25% density) for crisp 1-bit wind bars."""
    return (
        f'<defs><pattern id="{pid}" width="4" height="4" patternUnits="userSpaceOnUse">'
        '<rect x="0" y="3" width="1" height="1" fill="#000"/>'
        '<rect x="1" y="2" width="1" height="1" fill="#000"/>'
        '<rect x="2" y="1" width="1" height="1" fill="#000"/>'
        '<rect x="3" y="0" width="1" height="1" fill="#000"/>'
        '</pattern></defs>'
    )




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


def _legend(items: list[tuple[str, str]], style: str) -> str:
    out = []
    for label, kind in items:
        line = ('<line x1="0" y1="3" x2="18" y2="3" stroke="#000" stroke-width="3"/>' if kind == "solid" else
                '<line class="crisp" x1="0" y1="3.5" x2="18" y2="3.5" stroke="#000" stroke-width="1" stroke-dasharray="4 3"/>')
        out.append(f'<span><svg width="18" height="7" viewBox="0 0 18 7">{line}</svg>{e(label)}</span>')
    return f'<div class="legend" style="{style}">{"".join(out)}</div>'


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


def _alert(a: dict, extra: str = "") -> str:
    return f'<div class="alert">{warn_svg()}<span class="fit">{e(R._alert_text(a) + extra)}</span></div>'


# ---------------------------------------------------------------- label placement
def _overlap(bb, taken, lo_y, hi_y, x0, x1, pad=3) -> float:
    area = sum(max(0, min(bb[2] + pad, o[2]) - max(bb[0] - pad, o[0]))
               * max(0, min(bb[3] + pad, o[3]) - max(bb[1] - pad, o[1])) for o in taken)
    off = bb[1] < lo_y or bb[3] > hi_y or bb[0] < x0 or bb[2] > x1
    return area + (1e6 if off else 0)


def _place(cands, taken, bounds) -> int:
    """First candidate box free of collisions; otherwise the one that overlaps least."""
    scores = [_overlap(bb, taken, *bounds) for bb in cands]
    return min(range(len(cands)), key=lambda k: (scores[k] > 0, scores[k], k))


# ---------------------------------------------------------------- 1. surf today & 24 h
LEVELS = ((4.0, "RUIM"), (6.0, "REGULAR"), (8.0, "BOM"), (float("inf"), "MUITO BOM"))  # Waves-style scale


def level(score) -> tuple[int, str]:
    """4-step condition scale from the 0-10 score: 1 RUIM .. 4 MUITO BOM (0 = unknown)."""
    if score is None:
        return 0, "--"
    return next((k + 1, name) for k, (lim, name) in enumerate(LEVELS) if score < lim)


def seg_svg(n: int, w=14, h=8, gap=3) -> str:
    """Segmented 4-block bar (■■□□), currentColor: also works inverted."""
    out = []
    for k in range(4):
        x = k * (w + gap)
        if k < n:
            out.append(f'<rect class="crisp" x="{x}" y="0" width="{w}" height="{h}" fill="currentColor"/>')
        else:
            out.append(f'<rect class="crisp" x="{x + .5}" y=".5" width="{w - 1}" height="{h - 1}" fill="none" '
                       'stroke="currentColor" stroke-width="1"/>')
    W = 4 * w + 3 * gap
    return f'<svg class="seg" width="{W}" height="{h}" viewBox="0 0 {W} {h}">{"".join(out)}</svg>'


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


def _chart_today(fc: dict, alert: bool) -> str:
    """Focus day 06h-21h (svg 424x272 at x=368): waves (hourly line, markers every 3 h,
    solid when score >= 6) + tide (25% pattern, dashed outline) on one metre scale."""
    from datetime import datetime
    from zoneinfo import ZoneInfo
    W, H = 424, 272
    px0, px1, inset = 40, W - 12, 12
    top, axis = (66 if alert else 38), 234
    day = fc.get("day") or {}
    t0 = day.get("t0")
    out = [_pattern("d25t")]
    if not t0:
        out.append(_hline(px0 - 6, px1, axis))
        out.append(_ctext((px0 + px1) / 2, 150, "SEM DADOS", 12))
        return _svg(W, H, "".join(out))
    span = (len(day.get("h") or []) - 1 or 15) * 3600
    hs = day.get("h") or []
    tide = [None if v is None else v / 100 for v in day.get("tide") or []]
    ext = _extremes(t0, day.get("tide") or [], fc.get("tides") or [])
    vmax = max([v for v in hs + tide if v is not None] + [e[1] for e in ext] + [1.0]) * 1.12
    tx = lambda ts: px0 + inset + (ts - t0) / span * (px1 - px0 - 2 * inset)  # noqa: E731
    vy = lambda v: axis - v / vmax * (axis - top - 14)  # noqa: E731

    for mark in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
        if mark < vmax:
            out.append(_hline(px0, px1, vy(mark), dash="1 3"))
            out.append(_ctext(px0 - 6, vy(mark), f"{mark:.1f}m", 9, "end"))

    curve = []
    xs = [tx(t0 + k * 3600) for k in range(len(tide))]
    for run in R._runs(xs, tide):
        pts = [(x, vy(h)) for x, h in run]
        if len(pts) < 2:
            continue
        d = _path(pts)
        out.append(f'<path class="crisp" d="{d} L{n(pts[-1][0])} {axis} L{n(pts[0][0])} {axis} Z" fill="url(#d25t)"/>')
        out.append(f'<path d="{d}" fill="none" stroke="#000" stroke-width="1.5" stroke-dasharray="4 3"/>')
        curve += R._smooth(pts)
    for ts, h, _ in ext:
        out.append(f'<circle cx="{n(tx(ts))}" cy="{n(vy(h))}" r="2.5" fill="#000"/>')

    wave_line = []
    wx = [tx(t0 + k * 3600) for k in range(len(hs))]
    for run in R._runs(wx, hs):
        line = [(x, vy(v)) for x, v in run]
        out.append(f'<path d="{_path(line)}" fill="none" stroke="#000" stroke-width="3" '
                   'stroke-linejoin="round" stroke-linecap="round"/>')
        wave_line += R._smooth(line)
    scores = day.get("s") or []
    taken, labels = [], []
    for i in range(0, len(hs), 3):
        v = hs[i]
        if v is None:
            continue
        x, y = wx[i], vy(v)
        sc = scores[i // 3] if i // 3 < len(scores) else None
        good = sc is not None and sc >= GOOD_SCORE
        out.append(f'<circle cx="{n(x)}" cy="{n(y)}" r="4.5" fill="{"#000" if good else "#fff"}" stroke="#000" stroke-width="2"/>')
        s, base = f"{v:.1f}", y - 8
        labels.append(_text(x, base, s, 11, cls="halo"))
        taken.append((x - text_w(s, 11) / 2, base - CAP * 11, x + text_w(s, 11) / 2, base))
        taken.append((x - 6, y - 6, x + 6, y + 6))
    taken += [(x - 1, y - 2, x + 1, y + 2) for x, y in wave_line]

    now_ts = fc.get("updated_ts")
    if now_ts and curve and t0 <= now_ts <= t0 + span:
        x = tx(now_ts)
        y = min(curve, key=lambda p: abs(p[0] - x))[1]
        out.append(f'<circle cx="{n(x)}" cy="{n(y)}" r="7.5" fill="#fff"/><circle cx="{n(x)}" cy="{n(y)}" r="5.5" fill="#000"/>')
        labels.append(_text(x, y + 17, "agora", 9, cls="halo", weight=700))
        taken += [(x - 8, y - 8, x + 8, y + 8), (x - 13, y + 9, x + 13, y + 18)]

    zone = ZoneInfo(fc.get("tz") or "UTC")
    for ts, h, high in ext:
        x, y = tx(ts), vy(h)
        s, size = f"{datetime.fromtimestamp(ts, zone):%H:%M} {h:.1f}m", 10
        w, hh = text_w(s, size), CAP * size
        lx = min(max(x, px0 + w / 2), px1 - w / 2)
        vert = [(lx, y - 6, "middle"), (lx, y + 6 + hh, "middle")]
        far = [(lx, y - 20, "middle"), (lx, y + 20 + hh, "middle")]
        cands = ((vert if high else vert[::-1]) + [(x + 11, y + hh / 2, "start"), (x - 11, y + hh / 2, "end")]
                 + (far if high else far[::-1]))
        boxes = []
        for cx, base, anchor in cands:
            bx = cx - w / 2 if anchor == "middle" else (cx if anchor == "start" else cx - w)
            boxes.append((bx, base - hh, bx + w, base))
        k = _place(boxes, taken, (top, axis - 1, px0, px1))
        cx, base, anchor = cands[k]
        labels.append(_text(cx, base, s, size, anchor, cls="halo"))
        taken.append(boxes[k])
    out += labels

    out.append(_hline(px0 - 6, px1, axis))
    win = fc.get("best_window_today") if day.get("label") == "HOJE" else fc.get("best_window_tomorrow")
    h_first = datetime.fromtimestamp(t0, zone).hour
    for i in range(0, len(hs), 3):
        ts = t0 + i * 3600
        x = tx(ts)
        out.append(f'<line class="crisp" x1="{int(x) + .5}" y1="{axis}" x2="{int(x) + .5}" y2="{axis + 4}" stroke="#000"/>')
        best = bool(win) and win["start"] <= ts < win["end"]
        lab = f"{(h_first + i) % 24:02d}h"
        if best:
            out.append(f'<rect x="{n(x - 15)}" y="{axis + 9}" width="30" height="15" rx="7.5" fill="#000"/>')
            out.append(f'<g fill="#fff">{_ctext(x, axis + 16.5, lab, 10)}</g>')
        else:
            out.append(_ctext(x, axis + 16.5, lab, 10, weight=500))
    return _svg(W, H, "".join(out))


def _period_html(name: str, p: dict | None, best: bool) -> str:
    if not p:
        return f'<div class="per past"><div class="pn">{e(name)}</div><div class="ph">--</div></div>'
    k, lab = level(p.get("s"))
    cls = "per" + (" past" if p.get("past") else "") + (" best" if best else "") + (" good" if best and k >= 3 else "")
    lo, hi = p.get("lo"), p.get("hi")
    hs = "--" if hi is None else (f"{hi:.1f}" if lo is None or abs(hi - lo) < 0.05 else f"{lo:.1f}–{hi:.1f}")
    unit = "<small>m</small>" if hi is not None else ""
    sw = " ".join(t for t in (p.get("c") or "", f"{p['p']}s" if p.get("p") else "") if t)
    wind = " ".join(t for t in (f"{p['w']}kt" if p.get("w") is not None else "", p.get("wt") or "") if t)
    info = " · ".join(t for t in (sw, wind) if t)
    tag = " · PASSOU" if p.get("past") else ""
    return (f'<div class="{cls}"><div class="pn">{e(name)}{tag}</div><div class="ph">{e(hs)}{unit}</div>'
            f'<div class="pc">{seg_svg(k, 10, 6, 2)}<span>{e(lab)}</span></div><div class="pw fit">{e(info)}</div></div>')


def _chart_48h(fc: dict) -> str:
    """Bottom 48 h evolution bar chart (792x94 at y=178): paired solid black wave bars (m)
    and diagonal-hatched wind bars (kt) every 3 h, with values on top and hour/day axis."""
    from datetime import datetime
    from zoneinfo import ZoneInfo

    W, H = 792, 94
    gx0, gx1 = 32, W - 8
    top_y, base_y = 16, 75
    n24 = fc.get("next24") or {}
    n48 = fc.get("next48") or {}
    blocks = fc.get("blocks") or []
    t0 = n48.get("t0") or n24.get("t0") or (blocks[0]["ts"] if blocks else None)
    if "h" in n48:
        hs = list(n48["h"])
    elif n24.get("h") or n48.get("h2"):
        hs = list(n24.get("h") or []) + list(n48.get("h2") or [])
    else:
        hs = [b.get("h_max") for b in blocks]
    ws = list(n48.get("w") or [b.get("wind_kt") for b in blocks])
    count = min(16, max(len(hs), len(ws)))
    hs = (hs + [None] * count)[:count]
    ws = (ws + [None] * count)[:count]

    out = [_hatch_pattern("hatch48")]
    if not t0 or count == 0 or (all(v is None for v in hs) and all(v is None for v in ws)):
        out.append(_hline(gx0, gx1, base_y))
        out.append(_ctext((gx0 + gx1) / 2, 46, "EVOLUÇÃO 48H INDISPONÍVEL", 11))
        return _svg(W, H, "".join(out), style="top:178px")

    zone = ZoneInfo(fc.get("tz") or "UTC")
    slot = (gx1 - gx0) / count
    hmax = max([v for v in hs if v is not None] + [1.0]) * 1.05
    wmax = max([v for v in ws if v is not None] + [18]) * 1.05
    plot_h = base_y - top_y

    # Subtle dotted horizontal wave-height guides (at most 2 marks for visual clarity)
    marks = [m for m in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0) if m <= hmax * 0.96]
    if len(marks) > 2:
        marks = [marks[len(marks) // 2 - 1], marks[-1]]
    for m in marks:
        gy = base_y - m / hmax * plot_h
        out.append(_hline(gx0, gx1, gy, dash="1 3"))
        out.append(_ctext(gx0 - 4, gy, f"{m:.1f}m", 8, "end", weight=600))

    bar_w = min(15, max(8, int(slot * 0.34)))
    wind_w = min(13, max(7, int(slot * 0.30)))
    gap = 2
    pair_w = bar_w + gap + wind_w

    for i in range(count):
        ts = t0 + i * 10800
        lt = datetime.fromtimestamp(ts, zone)
        cx = gx0 + slot * (i + 0.5)
        x_wave = round(cx - pair_w / 2)
        x_wind = x_wave + bar_w + gap

        # Midnight divider between days
        if i > 0 and lt.hour == 0:
            dx = int(gx0 + slot * i) + 0.5
            out.append(f'<line class="crisp" x1="{dx}" y1="2" x2="{dx}" y2="{base_y}" '
                       'stroke="#000" stroke-width="1" stroke-dasharray="2 2"/>')

        # Solid black wave height bar
        hv = hs[i]
        if hv is not None:
            bh = max(2, round(hv / hmax * plot_h)) if hv > 0 else 1
            by = base_y - bh
            out.append(f'<rect class="crisp" x="{x_wave}" y="{by}" width="{bar_w}" height="{bh}" fill="#000"/>')
            out.append(_text(x_wave + bar_w / 2, by - 3, f"{hv:.1f}", 8.5, cls="halo", weight=700))

        # Hatched wind speed bar
        wv = ws[i]
        if wv is not None:
            wh = max(2, round(wv / wmax * plot_h)) if wv > 0 else 1
            wy = base_y - wh
            out.append(
                f'<rect class="crisp" x="{x_wind + 0.5}" y="{wy + 0.5}" width="{wind_w - 1}" '
                f'height="{max(1, wh - 1)}" fill="url(#hatch48)" stroke="#000" stroke-width="1"/>'
            )
            out.append(_text(x_wind + wind_w / 2, wy - 3, f"{wv}", 8, cls="halo", weight=600))

        # X-axis hour / day marker
        if lt.hour == 0:
            dow = R.DOW_PT[lt.weekday()]
            out.append(f'<rect x="{n(cx - 16)}" y="{base_y + 4}" width="32" height="13" rx="6.5" fill="#000"/>')
            out.append(f'<g fill="#fff">{_ctext(cx, base_y + 10.5, dow, 9.5, weight=700)}</g>')
        else:
            out.append(_ctext(cx, base_y + 10.5, f"{lt.hour:02d}h", 8.5, weight=700))

    out.append(_hline(gx0 - 2, gx1, base_y))
    return _svg(W, H, "".join(out), style="top:178px")


def _tides_or_period_panel(fc: dict) -> str:
    """Right telemetry column: upcoming tide highs/lows or period trend fallback."""
    tides = (fc.get("tides") or [])[:4]
    if tides:
        trend = fc.get("tide_trend") or ""
        t_short = {"ENCHENDO": "▲ ENCH.", "VAZANDO": "▼ VAZ.", "PARADA": "• PAR."}.get(trend, trend)
        rows = []
        for t in tides:
            hi = t.get("type") == "CHEIA"
            tri = sun_tri_svg(hi, 9)
            hv = "--" if t.get("h") is None else f"{t['h']:.1f}m"
            rows.append(
                f'<div class="trow">{tri}<span class="tt">{e(t.get("time", "--"))}</span>'
                f'<span class="tk">{e("CHEIA" if hi else "SECA")}</span>'
                f'<span class="th">{e(hv)}</span></div>'
            )
        return (
            f'<div class="mhd"><span>MARÉS</span><span class="trend">{e(t_short)}</span></div>'
            f'<div class="tides">{"".join(rows)}</div>'
        )

    # Fallback when tide data isn't available: show swell period trend
    blocks = fc.get("blocks") or []
    rows = []
    ps = [b.get("period") for b in blocks[:4] if b.get("period") is not None]
    if len(ps) >= 2:
        diff = ps[-1] - ps[0]
        trend = "↗ SUBINDO" if diff >= 1 else ("↘ CAINDO" if diff <= -1 else "→ ESTÁVEL")
    else:
        trend = ""
    for b in blocks[:4]:
        per = "--" if b.get("period") is None else f"{b['period']}s"
        card = b.get("swell_card") or ""
        rows.append(
            f'<div class="trow"><span class="tt">{e(b.get("time", "--"))}</span>'
            f'<span class="tk">{e(card)}</span><span class="th">{e(per)}</span></div>'
        )
    if not rows:
        rows.append('<div class="trow"><span>SEM DADOS</span></div>')
    return (
        f'<div class="mhd"><span>PERÍODO</span><span class="trend">{e(trend)}</span></div>'
        f'<div class="tides">{"".join(rows)}</div>'
    )


def screen_forecast(fc: dict) -> str:
    wn = fc.get("weather_now") or {}
    src = "SL" if fc.get("source") == "surfline" else "OM"
    temp = f"{wn['temp_c']}°C" if wn.get("temp_c") is not None else ""
    region = fc.get("region") or ""
    a = fc.get("swell_alert")

    # 1. Inverted header bar (y=0..48), reserving x=576..792 (covers 580..792) completely clean for ESP32 clock
    if a:
        top_right = (
            f'<div class="halert">{warn_svg(13, fg="#000", cut="#fff")}'
            f'<span class="fit">{e(R._alert_text(a))}</span></div>'
        )
        sub_parts = [region, R._updated_label(fc), src, temp]
    else:
        top_right = f'<span class="reg fit">{e(region)}</span>' if region else ""
        sub_parts = [R._updated_label(fc), src, temp]
    sub = " · ".join(t for t in sub_parts if t)
    hdr = (
        '<div class="inv-hdr">'
        '<div class="hl">'
        f'<div class="htop"><span class="hname fit">{e(fc.get("spot", "?"))}</span>{top_right}</div>'
        f'<div class="hsub"><span>{e(sub)}</span>{conf_svg(fc.get("confidence"), "#fff")}</div>'
        '</div>'
        f'{_pager("forecast", "#fff")}'
        '<div class="clock-sep"></div>'
        '<div class="clock-slot"></div>'
        '</div>'
    )

    # 2. Middle row: left hero block + center/right compasses & tides
    blocks = fc.get("blocks") or []
    b = blocks[0] if blocks else {}
    if b:
        h0 = int(b["time"][:2])
        live = '<span class="tag">LIVE</span>' if b.get("live") else ""
        hs = R._fmt_h(b).replace("-", "–")
        unit = "<small>m</small>" if hs != "--" else ""
        sc = b.get("score")
        k, lab = level(sc)
        sc_txt = f"{sc:.1f}" if sc is not None else "--"
        sc_cls = "sc-pill good" if sc is not None and sc >= GOOD_SCORE else "sc-pill"
        bits = []
        if b.get("energy_kj") is not None:
            bits.append(f"Energia {b.get('power_label', '')} {b['energy_kj']:.1f}kJ")
        if b.get("gust_kt") is not None:
            bits.append(f"Rajada {b['gust_kt']}kt")
        if fc.get("tide_trend"):
            bits.append(f"Maré {fc['tide_trend']}")
        detail = f'<div class="detail fit">{e(" · ".join(bits))}</div>' if bits else ""
        hero = (
            f'<div class="krow"><span class="kicker">AGORA · {h0:02d}h–{(h0 + 3) % 24:02d}h</span>{live}</div>'
            f'<div class="now">{wave_icon_svg(44)}<div class="hero fit">{e(hs)}{unit}</div></div>'
            f'<div class="qrow">{stars_svg(sc, 5, 14)}<span class="qlvl fit">{e(lab)}</span>'
            f'<span class="{sc_cls}">{e(sc_txt)}</span></div>'
            f'{detail}'
        )
    else:
        hero = '<div class="kicker">AGORA</div><div class="hero">--</div>'

    # Swell compass module
    sw_per = f"{b['period']}s" if b.get("period") else "--"
    sw_card = b.get("swell_card") or "--"
    sw_deg = f"{b['swell_dir']}°" if b.get("swell_dir") is not None else ""
    sw_dir_txt = " ".join(t for t in (sw_card, sw_deg) if t)
    sw_en = f"{b['energy_kj']:.1f}kJ · {b.get('power_label', '')}" if b.get("energy_kj") is not None else ""
    mod_swell = (
        '<div class="mod mod-sw">'
        '<div class="mhd"><span>SWELL</span></div>'
        f'<div class="cbody">{compass_svg(b.get("swell_dir"), "swell", 74)}'
        f'<div class="cdata"><div class="cbig">{e(sw_per)}</div>'
        f'<div class="cdir fit">{e(sw_dir_txt)}</div>'
        f'<div class="csub fit">{e(sw_en)}</div></div></div>'
        '</div>'
    )

    # Wind compass module
    w_kt = f"{b['wind_kt']}kt" if b.get("wind_kt") is not None else "--"
    w_type = R.WIND_PT_UP.get(b.get("wind_type"), "")
    w_type_cls = "wbadge off" if b.get("wind_type") == "Offshore" else "wbadge"
    w_card = model.cardinal(b.get("wind_dir")) or "--"
    w_deg = f"{b['wind_dir']}°" if b.get("wind_dir") is not None else ""
    w_dir_txt = " ".join(t for t in (w_card, w_deg) if t)
    w_live = '<span class="tag">LIVE</span>' if b.get("live") else ""
    mod_wind = (
        '<div class="mod mod-wd">'
        f'<div class="mhd"><span>VENTO</span>{w_live}</div>'
        f'<div class="cbody">{compass_svg(b.get("wind_dir"), "wind", 74)}'
        f'<div class="cdata"><div class="cbig">{e(w_kt)}</div>'
        + (f'<div class="{w_type_cls}">{e(w_type)}</div>' if w_type else "")
        + f'<div class="csub fit">{e(w_dir_txt)}</div></div></div>'
        '</div>'
    )

    # Tides / Period module
    mod_tides = f'<div class="mod mod-td">{_tides_or_period_panel(fc)}</div>'

    # 3. Bottom 48h evolution bar chart
    leg48 = (
        '<div class="b48-bar">'
        '<span class="b48-title">EVOLUÇÃO 48H</span>'
        '<div class="b48-leg">'
        '<span><svg width="12" height="8" viewBox="0 0 12 8"><rect x="0" y="0" width="12" height="8" fill="#000"/></svg>Onda (m)</span>'
        '<span><svg width="12" height="8" viewBox="0 0 12 8">'
        '<defs><pattern id="lh48" width="4" height="4" patternUnits="userSpaceOnUse">'
        '<rect x="0" y="3" width="1" height="1" fill="#000"/><rect x="1" y="2" width="1" height="1" fill="#000"/>'
        '<rect x="2" y="1" width="1" height="1" fill="#000"/><rect x="3" y="0" width="1" height="1" fill="#000"/>'
        '</pattern></defs>'
        '<rect class="crisp" x="0.5" y="0.5" width="11" height="7" fill="url(#lh48)" stroke="#000" stroke-width="1"/></svg>Vento (kt)</span>'
        '</div></div>'
    )

    return (
        f'{hdr}'
        f'<div class="mid">'
        f'<div class="left">{hero}</div>'
        '<div class="vdiv"></div>'
        f'{mod_swell}'
        '<div class="vdiv"></div>'
        f'{mod_wind}'
        '<div class="vdiv"></div>'
        f'{mod_tides}'
        '</div>'
        '<div class="hdiv"></div>'
        f'{leg48}'
        f'{_chart_48h(fc)}'
    )


R_PERIODS = (("MANHÃ", 6, 11), ("TARDE", 12, 16), ("FIM DE TARDE", 17, 19))


# ---------------------------------------------------------------- 2. surf 14 days
def _chart_14d(fc: dict, days: list, a: dict | None) -> str:
    W, H = 792, 272
    out = [_pattern("d25w")]
    if not days:
        out.append(_ctext(W / 2, 150, "PANORAMA INDISPONÍVEL", 14))
        return _svg(W, H, "".join(out))
    x0, x1 = 50, W - 10
    cw = (x1 - x0) / 14
    cxs = [x0 + cw * (i + 0.5) for i in range(len(days))]
    T, base = (80 if a else 54), 196
    alert_day = a and (a.get("date_label") or "")[-5:]
    waves = [d.get("surf_max") for d in days]
    wtop = max([v for v in waves if v is not None] + [1.0]) * 1.05
    wy = lambda v: base - v / wtop * (base - T - 52)  # noqa: E731
    guides = []
    for mark in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
        if mark <= wtop:
            guides.append(int(wy(mark)) + 0.5)
            out.append(_hline(x0, x1, wy(mark), dash="1 3"))
            out.append(_ctext(x0 - 7, wy(mark), f"{mark:.1f}m", 9, "end"))
    out.append(_hline(x0 - 4, x1, base))

    temps = [d.get("temp_max") for d in days]
    tv = [t for t in temps if t is not None]
    if tv:
        lo, hi = min(tv), max(tv)
        ty = lambda t: T + 34 - (t - lo) / max(1, hi - lo) * 22  # noqa: E731
        for run in R._runs(cxs, temps):
            out.append(f'<path d="{_path([(x, ty(t)) for x, t in run])}" fill="none" stroke="#000" '
                       'stroke-width="1" stroke-dasharray="4 3"/>')
        for x, t in zip(cxs, temps):
            if t is not None:
                out.append(f'<circle cx="{n(x)}" cy="{n(ty(t))}" r="2.5" fill="#fff" stroke="#000" stroke-width="1"/>')
                out.append(_text(x, ty(t) - 5, f"{t}°", 10, cls="halo"))

    # week 1 | week 2: a faint dotted divider between day 7 and day 8
    if len(days) > 7:
        xs = int(x0 + 7 * cw) + 0.5
        out.append(f'<line class="crisp" x1="{xs}" y1="{T + 4}" x2="{xs}" y2="257" stroke="#000" '
                   'stroke-width="1" stroke-dasharray="1 4"/>')
    for run in R._runs(cxs, waves):
        pts = [(x, wy(v)) for x, v in run]
        if len(pts) > 1:  # volume: the same 25% pattern as the tide, down to the axis
            out.append(f'<path class="crisp" d="{_path(pts)} L{n(pts[-1][0])} {base} L{n(pts[0][0])} {base} Z" '
                       'fill="url(#d25w)"/>')
    for run in R._runs(cxs, waves):
        out.append(f'<path d="{_path([(x, wy(v)) for x, v in run])}" fill="none" stroke="#000" stroke-width="3" '
                   'stroke-linejoin="round" stroke-linecap="round"/>')
    for i, (d, x) in enumerate(zip(days, cxs)):
        is_alert = bool(alert_day) and d.get("date") == alert_day
        v = d.get("surf_max")
        if v is None:
            out.append(_ctext(x, base - 8, "--", 10, weight=500))
        else:
            y = wy(v)
            r = 6.5 if is_alert else 4
            if is_alert:
                out.append(f'<circle cx="{n(x)}" cy="{n(y)}" r="{r + 2.5}" fill="#fff" stroke="#000" stroke-width="2"/>')
            out.append(f'<circle cx="{n(x)}" cy="{n(y)}" r="{r}" fill="#000"/>')
            lb = y - r - (6 if is_alert else 4)  # label baseline
            for gy in guides:  # never let a dotted guide run through the digits
                if lb - CAP * 10 - 2 <= gy <= lb + 2:
                    lb = gy - 3
            out.append(_text(x, lb, f"{v:.1f}m", 10, cls="halo"))
        card = d.get("swell_card")
        if card in R.CARD_DEG:
            out.append(f'<g color="#000">{arrow_g(x, 211, 7.5, R.CARD_DEG[card], 2)}</g>')
        dp = " ".join(t for t in (card or "", f"{d['period']}s" if d.get("period") else "") if t)
        if dp:
            out.append(_ctext(x, 230, dp, 10 if len(dp) <= 7 else 9, weight=700))
        dow = R._dow(fc, i)
        lab = f"{dow} {(d.get('date') or '')[:2]}"
        if not is_alert and dow in ("Sáb", "Dom"):  # weekend: thin outline around the date
            out.append(f'<rect class="weekend" x="{n(x - cw / 2 + 3.5)}" y="240.5" width="{n(cw - 7)}" height="14" '
                       'rx="7" fill="none" stroke="#000" stroke-width="1"/>')
        if is_alert:
            out.append(f'<rect x="{n(x - cw / 2 + 3)}" y="240" width="{n(cw - 6)}" height="15" rx="7.5" fill="#000"/>')
            out.append(f'<g fill="#fff">{_ctext(x, 247.5, lab, 10, weight=700)}</g>')
        else:
            out.append(_ctext(x, 247.5, lab, 10, weight=700))
    return _svg(W, H, "".join(out))


def screen_14d(fc: dict) -> str:
    a = fc.get("swell_alert")
    days = (fc.get("daily_forecast") or [])[:14]
    hdr = _header(fc, f'<span>SURF 14 DIAS · {e(R._updated_label(fc))}</span>', 440)
    parts = [_chart_14d(fc, days, a), hdr,
             _legend([("Onda (m)", "solid"), ("Temp máx (°C)", "dashed")], "")]
    if a:
        conf = f" • conf. {a['confidence']}" if a.get("confidence") else ""
        parts.append(_alert(a, conf))
    return "".join(parts) + _pager("forecast_14d")


# ---------------------------------------------------------------- 3. weather
def _meteogram(fc: dict) -> str:
    """Next 24 h: hourly temperature (25% fill) over the rain chance per 3 h block."""
    W, H = 267, 272
    n24 = fc.get("next24") or {}
    temps, rain, t0 = (n24.get("temp") or [])[:24], (n24.get("rain") or [])[:8], n24.get("t0")
    gx0, gx1 = 12, W - 10
    slot = (gx1 - gx0) / 8
    sx = lambda i: gx0 + slot * (i + 0.5)  # noqa: E731
    out = [_pattern("d25m")]
    tv = [t for t in temps if t is not None]
    has_rain = any(r is not None for r in rain)
    if tv:
        lo, hi = min(tv), max(tv)
        tbase = 112
        ty = lambda t: 100 - (t - lo) / max(1, hi - lo) * 46  # noqa: E731
        xs = [sx(k / 3) for k in range(len(temps))]
        for run in R._runs(xs, temps):
            pts = [(x, ty(t)) for x, t in run]
            d = _path(pts)
            out.append(f'<path class="crisp" d="{d} L{n(pts[-1][0])} {tbase} L{n(pts[0][0])} {tbase} Z" fill="url(#d25m)"/>')
            out.append(f'<path d="{d}" fill="none" stroke="#000" stroke-width="2" stroke-linejoin="round"/>')
        out.append(_hline(gx0, gx1, tbase))
        for i in range(8):
            k = 3 * i
            if k < len(temps) and temps[k] is not None:
                x, y = sx(i), ty(temps[k])
                out.append(f'<circle cx="{n(x)}" cy="{n(y)}" r="2.5" fill="#000"/>')
                out.append(_text(x, y - 6, f"{temps[k]}°", 10, cls="halo"))
    if has_rain:
        rbase = 236
        out.append(_text(gx0, 127, "chuva", 9, "start", weight=700))
        out.append(_hline(gx0, gx1, rbase))
        for i, r in enumerate(rain):
            if r is None:
                continue
            x, bh = sx(i), max(1, round(r / 100 * 80))
            out.append(f'<rect class="crisp" x="{round(x - 7)}" y="{rbase - bh}" width="14" height="{bh}" fill="#000"/>')
            out.append(_text(x, rbase - bh - 4, f"{r}%", 9))
    if t0 and (tv or has_rain):
        for i in range(8):
            out.append(_ctext(sx(i), 250, f"{R._local_hour(fc, t0 + i * 10800):02d}h", 9))
    if not tv and not has_rain:
        out.append(_ctext((gx0 + gx1) / 2, 150, "SEM DADOS", 12))
    return _svg(W, H, "".join(out), style="left:263px")


def screen_weather(fc: dict) -> str:
    wn = fc.get("weather_now") or {}
    parts = ['<div class="rule" style="left:262px"></div><div class="rule" style="left:530px"></div>']
    # column 1: now
    c1 = []
    if any(v is not None for v in wn.values()):
        t = "--" if wn.get("temp_c") is None else f"{wn['temp_c']}°C"
        mm = (f"Mín {wn['temp_min_c']}° / Máx {wn['temp_max_c']}°"
              if wn.get("temp_min_c") is not None and wn.get("temp_max_c") is not None else "")
        c1.append(f'<div class="nowrow">{wx_icon(wn.get("condition"), 52)}<div class="txt">'
                  f'<div class="temp">{e(t)}</div><div class="desc fit">{e(wn.get("desc") or wn.get("condition") or "")}</div>'
                  f'<div class="minmax">{e(mm)}</div></div></div><hr>')
        b = (fc.get("blocks") or [{}])[0]
        wind = None
        if b.get("wind_kt") is not None:
            wind = f"{b['wind_kt']}kt {model.cardinal(b.get('wind_dir')) or ''}".strip()
        uv = None if wn.get("uv_index") is None else f"{wn['uv_index']} {wn.get('uv_label') or ''}".strip()
        hum = None if wn.get("humidity_pct") is None else f"{wn['humidity_pct']}%"
        if wn.get("sunrise") and wn.get("sunset"):
            sun = (f'<div class="v sun">{sun_tri_svg(True)}<b>{e(wn["sunrise"])}</b>'
                   f'{sun_tri_svg(False)}<b>{e(wn["sunset"])}</b></div>')
        else:
            sun = '<div class="v">--</div>'
        cells = [("UMIDADE", f'<div class="v">{e(hum or "--")}</div>'),
                 ("ÍNDICE UV", f'<div class="v">{e(uv or "--")}</div>'),
                 ("VENTO" + (" (MEDIDO)" if b.get("live") else ""), f'<div class="v">{e(wind or "--")}</div>'),
                 ("SOL", sun)]
        c1.append('<div class="grid">' + "".join(f'<div class="cell"><div class="k">{k}</div>{v}</div>'
                                                 for k, v in cells) + "</div>")
    else:
        c1.append('<div class="none" style="left:0;width:262px;top:143px">SEM DADOS</div>')
    parts.append(f'<div class="c1">{"".join(c1)}</div>')
    # column 2: next 24 h
    parts.append(_meteogram(fc))
    parts.append('<h2 style="left:275px">PRÓXIMAS 24 HORAS</h2>')
    # column 3: next 7 days
    days = (fc.get("daily_forecast") or [])[:7]
    rows = [d for d in days if d.get("temp_min") is not None and d.get("temp_max") is not None]
    c3 = ['<h2 style="left:10px">PRÓXIMOS 7 DIAS<small>MÍN / MÁX · CHUVA</small></h2>']
    if rows:
        wmin, wmax = min(d["temp_min"] for d in rows), max(d["temp_max"] for d in rows)
        span = max(1, wmax - wmin)
        items = []
        for i, d in enumerate(days):
            dn = f"{R._dow(fc, i)} {(d.get('date') or '')[:2]}"
            icon = wx_icon(d.get("condition"), 18, bool(d.get("storm")))
            if d.get("temp_min") is None or d.get("temp_max") is None:
                items.append(f'<div class="day"><div class="dn">{e(dn)}</div><div class="ic">{icon}</div>'
                             '<div class="tmin">--</div></div>')
                continue
            left = (d["temp_min"] - wmin) / span * 100
            width = max((d["temp_max"] - d["temp_min"]) / span * 100, 6)
            rain = "" if d.get("precip_prob") is None else f"{d['precip_prob']}%"
            items.append(f'<div class="day"><div class="dn">{e(dn)}</div><div class="ic">{icon}</div>'
                         f'<div class="tmin">{d["temp_min"]}°</div>'
                         f'<div class="bar"><b style="left:{left:.1f}%;width:{width:.1f}%"></b></div>'
                         f'<div class="tmax">{d["temp_max"]}°</div><div class="rain">{rain}</div></div>')
        c3.append(f'<div class="days">{"".join(items)}</div>')
    else:
        c3.append('<div class="none" style="left:0;width:261px;top:143px">SEM DADOS</div>')
    parts.append(f'<div class="c3">{"".join(c3)}</div>')
    hdr = _header(fc, f'TEMPO · {e(R._updated_label(fc))}', 240)
    return "".join(parts) + hdr + _pager("weather")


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
    """Screenshot -> pure 1-bit by a fixed threshold (no dithering: SVG patterns and
    text edges map 1:1)."""
    g = Image.open(io.BytesIO(png)).convert("L")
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
                                            device_scale_factor=1, locale="pt-BR")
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
