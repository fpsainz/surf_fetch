"""Optional server-side rendering of forecast.json into a 1-bit e-ink frame.

Outputs:
  forecast.png  - 1-bit PNG (preview / easy to inspect on GitHub)
  forecast.bin  - raw framebuffer: 1 bit per pixel, row-major, MSB first,
                  rows padded to whole bytes, bit 1 = BLACK. For the default
                  792x272 (CrowPanel 5.79") it's exactly 26928 bytes (99 per row);
                  for 400x300, 15000. Maps 1:1 to GxEPD2's
                  display.drawBitmap(0, 0, buf, W, H, GxEPD_BLACK).

Layouts: wide frames (aspect >= WIDE_ASPECT, e.g. 792x272) get the panoramic
layout with the swell-alert band and the 14-day strip; anything squarer
(400x300, 800x480, 296x128) keeps the classic 4-column layout.
"""
from __future__ import annotations

import math
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps

BLACK, WHITE = 0, 255
# Bundled DejaVu 2.37 first: identical frames on every machine (the render
# regression test hashes them). System copies are only a fallback.
FONT_DIR = Path(__file__).resolve().parents[1] / "fonts"
FONT_PATHS = {
    True: [str(FONT_DIR / "DejaVuSans-Bold.ttf"), "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"],
    False: [str(FONT_DIR / "DejaVuSans.ttf"), "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"],
}
WIND_SHORT = {"Offshore": "OFF", "Cross-shore": "CROSS", "Onshore": "ON"}
WIND_PT_UP = {"Offshore": "TERRAL", "Cross-shore": "LATERAL", "Onshore": "MARAL"}
DEFAULT_SIZE = (792, 272)
WIDE_ASPECT = 2.6
DOW_PT = ("Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom")


@lru_cache(maxsize=64)
def font(size: int, bold: bool = False):
    for p in FONT_PATHS[bold]:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)  # Pillow >= 10.1


def _fmt_h(b: dict) -> str:
    lo, hi = b.get("h_min"), b.get("h_max")
    if lo is None and hi is None:
        return "--"
    if lo is None or hi is None or abs(lo - hi) < 0.05:
        return f"{(hi if hi is not None else lo):.1f}"
    return f"{lo:.1f}-{hi:.1f}"


def _arrow(d: ImageDraw.ImageDraw, cx: float, cy: float, r: float, from_deg: float, fg=BLACK):
    """Arrow pointing where the swell travels (from + 180)."""
    a = math.radians((from_deg + 180) % 360)
    dx, dy = math.sin(a), -math.cos(a)
    px, py = -dy, dx
    tip = (cx + dx * r, cy + dy * r)
    tail = (cx - dx * r, cy - dy * r)
    head = r * 0.55
    base = (tip[0] - dx * head, tip[1] - dy * head)
    w = max(2, int(r / 6))
    d.line([tail, base], fill=fg, width=w)
    d.polygon([tip, (base[0] + px * head * 0.6, base[1] + py * head * 0.6),
               (base[0] - px * head * 0.6, base[1] - py * head * 0.6)], fill=fg)


def _tide_icon(d, cx, cy, s, high: bool, fg=BLACK):
    if high:
        d.polygon([(cx, cy - s), (cx - s, cy + s * 0.7), (cx + s, cy + s * 0.7)], fill=fg)
    else:
        d.polygon([(cx, cy + s), (cx - s, cy - s * 0.7), (cx + s, cy - s * 0.7)], fill=fg)


def _star_pts(cx, cy, r):
    pts = []
    for k in range(10):
        rr = r if k % 2 == 0 else r * 0.45
        a = math.radians(-90 + k * 36)
        pts.append((cx + rr * math.cos(a), cy + rr * math.sin(a)))
    return pts


def _stars(img: Image.Image, cx: float, cy: float, r: float, score: float | None, fg=BLACK):
    """5 stars = score/2, with half stars."""
    d = ImageDraw.Draw(img)
    val = 0.0 if score is None else round(score) / 2  # 0..5 in 0.5 steps
    gap = r * 2.3
    for k in range(5):
        x = cx + (k - 2) * gap
        pts = _star_pts(x, cy, r)
        if val >= k + 1:
            d.polygon(pts, fill=fg)
            continue
        d.polygon(pts, outline=fg)
        if val >= k + 0.5:  # left half filled: star mask cut at the centre line
            mask = Image.new("L", img.size, 0)
            md = ImageDraw.Draw(mask)
            md.polygon(pts, fill=255)
            md.rectangle((int(x) + 1, 0, img.size[0], img.size[1]), fill=0)
            img.paste(fg, mask=mask)


CONF_FILLED = {"ALTA": 3, "MEDIA": 2, "BAIXA": 1}


def _conf_dots(d, x_right: float, cy: float, r: float, level: str | None, fg=BLACK) -> float:
    """Three dots, right-aligned at x_right: filled = ALTA 3 / MEDIA 2 / BAIXA 1.
    Returns the left edge used (x_right when level is unknown)."""
    if level not in CONF_FILLED:
        return x_right
    gap = r * 2.8
    for k in range(3):
        cx = x_right - r - (2 - k) * gap
        box = [cx - r, cy - r, cx + r, cy + r]
        if k < CONF_FILLED[level]:
            d.ellipse(box, fill=fg)
        else:
            d.ellipse(box, outline=fg, width=1)
    return x_right - 2 * r - 2 * gap


def _tag(d, cx: float, cy: float, text: str, f, fg=BLACK):
    """Small inverted label (e.g. LIVE) centred at cx, cy; colours swap on dark bg."""
    bg = WHITE if fg == BLACK else BLACK
    w = d.textlength(text, font=f) + 4
    h = f.size + 2
    d.rectangle([cx - w / 2, cy - h / 2, cx + w / 2, cy + h / 2], fill=fg)
    d.text((cx, cy), text, font=f, fill=bg, anchor="mm")


def _fit(d, text: str, size_px: int, bold: bool, max_w: float):
    """Largest font <= size_px whose text fits max_w."""
    for sz in range(max(8, size_px), 8, -1):
        f = font(sz, bold)
        if d.textlength(text, font=f) <= max_w:
            return f
    return font(8, bold)


def _best(fc: dict) -> tuple[str, dict | None]:
    t, m = fc.get("best_window_today"), fc.get("best_window_tomorrow")
    if t and (not m or t["score"] >= m["score"]):
        return "HOJE", t
    if m:
        return "AMANHÃ", m
    return "", None


def render(fc: dict, width: int = DEFAULT_SIZE[0], height: int = DEFAULT_SIZE[1]) -> Image.Image:
    """Draw the forecast: panoramic layout for wide frames, classic otherwise."""
    if width / height >= WIDE_ASPECT:
        return render_today(fc, width, height)
    return render_classic(fc, width, height)


def render_classic(fc: dict, width: int = 400, height: int = 300) -> Image.Image:
    """Classic 4-column layout, proportional to a 400x300 reference."""
    sx, sy = width / 400, height / 300
    s = min(sx, sy)
    F = lambda px, bold=False: font(max(8, int(px * s)), bold)  # noqa: E731
    X = lambda v: v * sx  # noqa: E731
    Y = lambda v: v * sy  # noqa: E731

    img = Image.new("L", (width, height), WHITE)
    d = ImageDraw.Draw(img)
    lw = max(1, int(2 * s))

    # header
    d.text((X(6), Y(12)), fc.get("spot", "?"), font=F(17, True), fill=BLACK, anchor="lm")
    upd = (fc.get("updated") or "")[11:16]
    src = "SL" if fc.get("source") == "surfline" else "OM"
    d.text((X(394), Y(12)), f"{upd} {src}", font=F(12), fill=BLACK, anchor="rm")
    tw = d.textlength(f"{upd} {src}", font=F(12))
    left = _conf_dots(d, X(394) - tw - X(8), Y(12), 3.2 * s, fc.get("confidence"))
    if fc.get("confidence"):
        d.text((left - X(4), Y(12)), "CONF", font=F(10), fill=BLACK, anchor="rm")

    # best-window band (inverted)
    d.rectangle([0, Y(25), width, Y(61)], fill=BLACK)
    day, win = _best(fc)
    if win:
        head = f"MELHOR {day}  {win['window']}  ·  {win['rating']} {win['score']:.1f}"
        d.text((width / 2, Y(36)), head, font=_fit(d, head, int(15 * s), True, width - X(10)),
               fill=WHITE, anchor="mm")
        why = win.get("why") or ""
        d.text((width / 2, Y(52)), why, font=_fit(d, why, int(12 * s), False, width - X(10)),
               fill=WHITE, anchor="mm")
    else:
        d.text((width / 2, Y(43)), "SEM JANELA DIURNA", font=F(14, True), fill=WHITE, anchor="mm")

    # forecast columns
    col = width / 4
    for i, b in enumerate(fc.get("blocks", [])[:4]):
        x0 = col * i
        cx = x0 + col / 2
        fg = BLACK
        if b.get("is_best_slot"):
            d.rectangle([x0 + X(2), Y(64), x0 + col - X(2), Y(219)], fill=BLACK)
            fg = WHITE
        elif i:
            d.line([(x0, Y(66)), (x0, Y(218))], fill=BLACK, width=1)
        cw = col - X(8)
        live = b.get("live")
        d.text((cx + (X(7) if live else 0), Y(75)), b["time"][:2] + "h", font=F(15, True), fill=fg, anchor="mm")
        _conf_dots(d, x0 + col - X(5), Y(75), 2.2 * s, b.get("confidence"), fg)
        if live:
            _tag(d, x0 + X(17), Y(75), "LIVE", F(9, True), fg)
        lo, hi = b.get("h_min"), b.get("h_max")
        hs = _fmt_h(b) + ("m" if lo is not None or hi is not None else "")
        d.text((cx, Y(97)), hs, font=_fit(d, hs, int(19 * s), True, cw),
               fill=fg, anchor="mm")
        per = "--" if b.get("period") is None else f"{b['period']}s"
        txt = f"{per} {b.get('swell_card') or ''}".strip()
        if b.get("swell_dir") is not None:
            _arrow(d, x0 + X(16), Y(120), 8 * s, b["swell_dir"], fg)
        d.text((cx + X(8), Y(120)), txt, font=F(13, True), fill=fg, anchor="mm")
        kt = "--" if b.get("wind_kt") is None else f"{b['wind_kt']}kt"
        wt = WIND_SHORT.get(b.get("wind_type"), "")
        wtxt = f"{kt} {wt}".strip()
        d.text((cx, Y(140)), wtxt, font=_fit(d, wtxt, int(13 * s), False, cw),
               fill=fg, anchor="mm")
        if b.get("energy_kj") is not None:
            et = f"{b.get('power_label', '')} {b['energy_kj']:.1f}kJ"
            d.text((cx, Y(159)), et, font=_fit(d, et, int(11 * s), False, cw),
                   fill=fg, anchor="mm")
        _stars(img, cx, Y(181), 6.5 * s, b.get("score"), fg)
        if b.get("score") is not None:
            rt = f"{b.get('rating', '')} {b['score']:.1f}"
            d.text((cx, Y(204)), rt, font=_fit(d, rt, int(13 * s), True, cw),
                   fill=fg, anchor="mm")

    # tides
    d.line([(0, Y(222)), (width, Y(222))], fill=BLACK, width=lw)
    trend = fc.get("tide_trend")
    d.text((X(6), Y(232)), "MARÉ" + (f" {trend}" if trend else ""), font=F(11, True), fill=BLACK, anchor="lm")
    for i, t in enumerate(fc.get("tides", [])[:4]):
        cx = col * i + col / 2
        high = t["type"] == "CHEIA"
        _tide_icon(d, cx - X(30), Y(256), 6 * s, high)
        d.text((cx + X(6), Y(256)), t["time"], font=F(16, True), fill=BLACK, anchor="mm")
        h = "--" if t.get("h") is None else f"{t['h']:.1f}m"
        d.text((cx, Y(281)), f"{t['type']} {h}", font=F(11), fill=BLACK, anchor="mm")

    return img.convert("1", dither=Image.Dither.NONE)


# ------------------------------------------------------------ panoramic
def _wx_icon(d, cx: float, cy: float, r: float, wx: str | None, storm: bool = False,
             fg=BLACK, bg=WHITE):
    """Tiny 1-bit weather glyphs drawn as shapes (no font dependency)."""
    if wx == "SOL":
        c = r * 0.45
        d.ellipse([cx - c, cy - c, cx + c, cy + c], fill=fg)
        for k in range(8):
            a = math.radians(k * 45)
            d.line([(cx + math.cos(a) * r * 0.65, cy + math.sin(a) * r * 0.65),
                    (cx + math.cos(a) * r, cy + math.sin(a) * r)], fill=fg, width=max(1, int(r / 6)))
    elif wx == "LIMPO":  # crescent moon
        d.ellipse([cx - r * 0.8, cy - r * 0.8, cx + r * 0.8, cy + r * 0.8], fill=fg)
        d.ellipse([cx - r * 0.35, cy - r, cx + r * 1.05, cy + r * 0.6], fill=bg)
    elif wx in ("NUBL", "CHUVA"):
        top = cy - (r * 0.35 if wx == "CHUVA" else 0)
        d.ellipse([cx - r, top - r * 0.2, cx - r * 0.1, top + r * 0.55], fill=fg)
        d.ellipse([cx - r * 0.55, top - r * 0.7, cx + r * 0.45, top + r * 0.4], fill=fg)
        d.ellipse([cx - r * 0.05, top - r * 0.35, cx + r, top + r * 0.55], fill=fg)
        d.rectangle([cx - r * 0.6, top + r * 0.1, cx + r * 0.6, top + r * 0.55], fill=fg)
        if wx == "CHUVA" and storm:
            y0 = top + r * 0.55
            d.polygon([(cx + r * 0.15, y0), (cx - r * 0.35, y0 + r * 0.55), (cx, y0 + r * 0.55),
                       (cx - r * 0.25, y0 + r * 1.05), (cx + r * 0.45, y0 + r * 0.35),
                       (cx + r * 0.1, y0 + r * 0.35), (cx + r * 0.35, y0)], fill=fg)
        elif wx == "CHUVA":
            for k in (-1, 0, 1):
                x = cx + k * r * 0.5
                d.line([(x, top + r * 0.75), (x - r * 0.2, top + r * 1.3)], fill=fg, width=max(1, int(r / 5)))


def _warn_icon(d, cx: float, cy: float, r: float, fg=BLACK, bg=WHITE):
    d.polygon([(cx, cy - r), (cx - r * 1.1, cy + r * 0.85), (cx + r * 1.1, cy + r * 0.85)], fill=fg)
    d.rectangle([cx - r * 0.12, cy - r * 0.45, cx + r * 0.12, cy + r * 0.3], fill=bg)
    d.rectangle([cx - r * 0.12, cy + r * 0.45, cx + r * 0.12, cy + r * 0.65], fill=bg)


def _updated_label(fc: dict) -> str:
    iso = fc.get("updated") or ""
    try:
        from datetime import datetime
        t = datetime.fromisoformat(iso)
        return f"{DOW_PT[t.weekday()]} {t:%d/%m %H:%M}"
    except ValueError:
        return iso[11:16]


def _when(a: dict) -> str:
    n = a.get("days_away")
    return "agora" if a.get("active") else {0: "hoje", 1: "amanhã"}.get(n, f"em {n}d")


def _alert_wave(a: dict) -> str:
    lo, hi = a.get("h_min"), a.get("h_max")
    size = "" if hi is None else (f"{lo:.1f}-{hi:.1f}m" if lo is not None and hi - lo >= 0.05 else f"{hi:.1f}m")
    return " ".join(x for x in (size, f"{a['period']}s" if a.get("period") else "",
                                a.get("direction_cardinal") or "") if x)


def _alert_text(a: dict) -> str:
    return f"ALERTA SWELL {a.get('date_label', '')} ({_when(a)}) • {_alert_wave(a)} • {a.get('rating', '')}"


def _smooth(pts: list[tuple[float, float]], n: int = 8) -> list[tuple[float, float]]:
    """Catmull-Rom spline through the points (n samples per segment)."""
    if len(pts) < 3:
        return pts
    out = []
    p = [pts[0]] + pts + [pts[-1]]
    for i in range(1, len(p) - 2):
        p0, p1, p2, p3 = p[i - 1], p[i], p[i + 1], p[i + 2]
        for k in range(n):
            t = k / n
            t2, t3 = t * t, t * t * t
            out.append(tuple(0.5 * (2 * p1[j] + (-p0[j] + p2[j]) * t + (2 * p0[j] - 5 * p1[j] + 4 * p2[j] - p3[j]) * t2
                                    + (-p0[j] + 3 * p1[j] - 3 * p2[j] + p3[j]) * t3) for j in (0, 1)))
    out.append(pts[-1])
    return out


def _runs(xs: list, vals: list) -> list[list[tuple[float, float]]]:
    """Split (x, value) into runs without None, for curves with gaps."""
    runs, cur = [], []
    for x, v in zip(xs, vals):
        if v is None:
            if cur:
                runs.append(cur)
            cur = []
        else:
            cur.append((x, v))
    if cur:
        runs.append(cur)
    return runs


def _dashed(d, pts, fg=BLACK, width=1, dash=4.0, gap=3.0):
    """Dashed polyline (1-bit friendly second series)."""
    on, left = True, dash
    for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
        seg = math.hypot(x1 - x0, y1 - y0)
        pos = 0.0
        while pos < seg:
            step = min(left, seg - pos)
            a, b = pos / seg, (pos + step) / seg
            if on:
                d.line([(x0 + (x1 - x0) * a, y0 + (y1 - y0) * a), (x0 + (x1 - x0) * b, y0 + (y1 - y0) * b)],
                       fill=fg, width=width)
            pos += step
            left -= step
            if left <= 1e-9:
                on = not on
                left = dash if on else gap


def _pill(d, box, text: str, f, filled: bool, icon=None):
    """Rounded label: filled (black, white text) or outlined. icon: 'warn' | 'star'."""
    x0, y0, x1, y1 = box
    r = (y1 - y0) / 2
    fg = WHITE if filled else BLACK
    if filled:
        d.rounded_rectangle(box, radius=r, fill=BLACK)
    else:
        d.rounded_rectangle(box, radius=r, outline=BLACK, width=1)
    tx = x0 + r
    if icon == "warn":
        _warn_icon(d, tx + r * 0.35, (y0 + y1) / 2, r * 0.55, fg, BLACK if filled else WHITE)
        tx += r * 1.3
    elif icon == "star":
        d.polygon(_star_pts(tx + r * 0.3, (y0 + y1) / 2, r * 0.55), fill=fg)
        tx += r * 1.2
    d.text((tx, (y0 + y1) / 2), text, font=_fit(d, text, f.size, True, x1 - tx - r * 0.6), fill=fg, anchor="lm")


def _dow(fc: dict, i: int) -> str:
    """Weekday of daily_forecast[i] (entry i = update day + i)."""
    from datetime import datetime, timedelta
    try:
        return DOW_PT[(datetime.fromisoformat(fc.get("updated") or "") + timedelta(days=i)).weekday()]
    except ValueError:
        return ""




def _scale(*fs):
    sx, sy = fs
    s = min(sx, sy)
    return (lambda px, bold=False: font(max(8, int(px * s)), bold),  # noqa: E731
            lambda v: v * sx, lambda v: v * sy, s)


GOOD_SCORE = 6.0   # screen 1: wave markers solid from BOM up, hollow below


def _halo(d, xy, text, f, anchor="la", fg=BLACK, halo=WHITE):
    """Text with a 2 px halo, readable over dither patterns and curves."""
    d.text(xy, text, font=f, fill=fg, anchor=anchor, stroke_width=2, stroke_fill=halo)


def _dither25(img: Image.Image, polygon: list[tuple[float, float]]):
    """Fill a polygon with a 25% pattern: one black pixel in every 2x2 cell."""
    from PIL import ImageChops
    mask = Image.new("L", img.size, 0)
    ImageDraw.Draw(mask).polygon(polygon, fill=255)
    pat = Image.new("L", img.size, 0)
    w, h = img.size
    px = pat.load()
    x0, y0 = int(min(p[0] for p in polygon)), int(min(p[1] for p in polygon))
    x1, y1 = int(max(p[0] for p in polygon)) + 1, int(max(p[1] for p in polygon)) + 1
    for y in range(max(0, y0 - y0 % 2), min(h, y1), 2):
        for x in range(max(0, x0 - x0 % 2), min(w, x1), 2):
            px[x, y] = 255
    img.paste(BLACK, (0, 0), ImageChops.multiply(mask, pat))


def _header(d, fc, F, X, Y, s, subtitle: str, extra: str = "", max_w: float = 320):
    name = fc.get("spot", "?")
    d.text((X(12), Y(17)), name, font=_fit(d, name, int(24 * s), True, X(max_w)), fill=BLACK, anchor="lm")
    sub = f"{subtitle}{_updated_label(fc)}" + (f" · {extra}" if extra else "")
    d.text((X(12), Y(38)), sub, font=F(11), fill=BLACK, anchor="lm")
    return X(12) + d.textlength(sub, font=F(11))


def _legend(d, x_right: float, y: float, items: list[tuple[str, str]], f, s: float):
    """Right-aligned line legend: items = [(label, 'solid'|'dashed')]."""
    x = x_right
    for label, style in reversed(items):
        d.text((x, y), label, font=f, fill=BLACK, anchor="rm")
        x -= d.textlength(label, font=f) + 4 * s
        seg = [(x - 18 * s, y), (x, y)]
        if style == "solid":
            d.line(seg, fill=BLACK, width=max(1, int(3 * s)))
        else:
            _dashed(d, seg, width=1, dash=3 * s, gap=2 * s)
        x -= 18 * s + 12 * s


CARD_DEG = {c: i * 22.5 for i, c in enumerate(("N", "NNE", "NE", "ENE", "L", "ESE", "SE", "SSE",
                                                "S", "SSO", "SO", "OSO", "O", "ONO", "NO", "NNO"))}


def render_today(fc: dict, width: int = 792, height: int = 272) -> Image.Image:
    """Screen 1, surf today & 24 h (792x272 reference). Left: now + best time.
    Right: ONE chart on one 24 h time axis: waves as a thick line with markers
    (solid = score >= 6) and the tide as a smooth dashed curve over a 25% dither."""
    F, X, Y, s = _scale(width / 792, height / 272)
    img = Image.new("L", (width, height), WHITE)
    d = ImageDraw.Draw(img)

    # ---- header (the alert pill only exists when there is an alert)
    wn = fc.get("weather_now") or {}
    src = "SL" if fc.get("source") == "surfline" else "OM"
    temp = f"{wn['temp_c']}°C" if wn.get("temp_c") is not None else ""
    x = _header(d, fc, F, X, Y, s, "", " · ".join(t for t in (src, temp) if t))
    if fc.get("confidence"):
        x += X(12)
        d.text((x, Y(38)), "CONF", font=F(10), fill=BLACK, anchor="lm")
        _conf_dots(d, x + d.textlength("CONF ", font=F(10)) + 3 * 2.8 * 2.8 * s, Y(38), 2.8 * s,
                   fc.get("confidence"))
    day, win = _best(fc)
    a = fc.get("swell_alert")
    if a:
        _pill(d, (X(360), Y(7), width - X(8), Y(33)), _alert_text(a), F(13, True), True, "warn")

    # ---- left column: now + best time
    blocks = fc.get("blocks") or []
    b = blocks[0] if blocks else {}
    if b:
        h0 = int(b["time"][:2])
        d.text((X(12), Y(58)), f"AGORA  {h0:02d}h–{(h0 + 3) % 24:02d}h", font=F(10, True), fill=BLACK, anchor="lm")
        lo, hi = b.get("h_min"), b.get("h_max")
        hs = _fmt_h(b) + ("m" if lo is not None or hi is not None else "")
        d.text((X(10), Y(94)), hs, font=_fit(d, hs, int(54 * s), True, X(224)), fill=BLACK, anchor="lm")
        if b.get("score") is not None:
            _pill(d, (X(240), Y(76), X(340), Y(100)), f"{b.get('rating', '')} {b['score']:.1f}", F(13, True), True)
            _stars(img, X(290), Y(112), 5.5 * s, b["score"])
        y = Y(140)
        x = X(12)
        if b.get("swell_dir") is not None:
            _arrow(d, X(25), y, 13 * s, b["swell_dir"])
            x = X(46)
        sw = " ".join(t for t in (b.get("swell_card") or "", f"{b['period']}s" if b.get("period") else "") if t) or "--"
        d.text((x, y), sw, font=F(21, True), fill=BLACK, anchor="lm")
        x += d.textlength(sw, font=F(21, True)) + X(18)
        kt = "--" if b.get("wind_kt") is None else f"{b['wind_kt']}kt"
        wtxt = f"{kt} {WIND_PT_UP.get(b.get('wind_type'), '')}".strip()
        d.text((x, y), wtxt, font=F(18, True), fill=BLACK, anchor="lm")
        if b.get("live"):
            _tag(d, x + d.textlength(wtxt, font=F(18, True)) + X(24), y, "LIVE", F(10, True))
        bits = []
        if b.get("energy_kj") is not None:
            bits.append(f"Energia {b.get('power_label', '')} {b['energy_kj']:.1f}kJ")
        if fc.get("tide_trend"):
            bits.append(f"Maré {fc['tide_trend']}")
        if b.get("gust_kt") is not None:
            bits.append(f"Rajada {b['gust_kt']}kt")
        if bits:
            t = "  ·  ".join(bits)
            d.text((X(12), Y(176)), t, font=_fit(d, t, int(12 * s), False, X(328)), fill=BLACK, anchor="lm")
    box = (X(10), Y(204), X(340), Y(262))
    d.rounded_rectangle(box, radius=10 * s, fill=BLACK)
    if win:
        d.polygon(_star_pts(X(29), Y(223), 9 * s), fill=WHITE)
        head = f"MELHOR {day}: {win['window']}"
        d.text((X(44), Y(223)), head, font=_fit(d, head, int(19 * s), True, X(290)), fill=WHITE, anchor="lm")
        why = f"{win['rating']} {win['score']:.1f} · {win.get('why') or ''}"
        d.text((X(22), Y(247)), why, font=_fit(d, why, int(11 * s), False, X(312)), fill=WHITE, anchor="lm")
    else:
        d.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), "SEM JANELA DIURNA", font=F(14, True),
               fill=WHITE, anchor="mm")

    # ---- right: one integrated chart, one time axis (waves + tide, both in metres)
    n24, td = fc.get("next24") or {}, fc.get("tide_24h") or {}
    t0 = n24.get("t0") or td.get("t0")
    px0, px1 = X(402), width - X(12)
    pw = px1 - px0
    top_y = Y(50) if a else Y(28)          # no alert: the chart uses the free header space
    axis = Y(234)
    _legend(d, px1, Y(44) if a else Y(18), [("Ondas (m)", "solid"), ("Maré (m)", "dashed")], F(10, True), s)
    d.line([(px0 - X(6), axis), (px1, axis)], fill=BLACK, width=1)
    if not t0:
        d.text(((px0 + px1) / 2, Y(150)), "SEM DADOS", font=F(12, True), fill=BLACK, anchor="mm")
        return img.convert("1", dither=Image.Dither.NONE)
    hs = n24.get("h") or []
    tide = [None if v is None else v / 100 for v in td.get("h_cm") or []]
    tt0 = td.get("t0") or t0
    vals = [v for v in hs + tide if v is not None]
    for t in fc.get("tides") or []:
        if t0 <= t["ts"] <= t0 + 86400 and t.get("h") is not None:
            vals.append(t["h"])
    vmax = max(vals + [1.0]) * 1.12
    inset = X(14)  # keeps the first point and its label clear of the y-axis labels
    tx = lambda ts: px0 + inset + (ts - t0) / 86400 * (pw - inset)  # noqa: E731
    vy = lambda v: axis - v / vmax * (axis - top_y - Y(14))  # noqa: E731
    for mark in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
        if mark < vmax:
            y = vy(mark)
            d.line([(px0 - X(6), y), (px0 - X(2), y)], fill=BLACK, width=1)
            d.text((px0 - X(8), y), f"{mark:.1f}m", font=F(9, True), fill=BLACK, anchor="rm")

    # tide: 25% dither down to the axis, thin dashed curve on top
    xs = [tx(tt0 + k * 3600) for k in range(len(tide))]
    curve = []
    for run in _runs(xs, tide):
        seg = [(x, y) for x, y in _smooth([(x, vy(h)) for x, h in run]) if px0 <= x <= px1]
        if len(seg) < 2:
            continue
        _dither25(img, seg + [(seg[-1][0], axis), (seg[0][0], axis)])
        _dashed(d, seg, width=max(1, int(1.5 * s)), dash=4 * s, gap=3 * s)
        curve += seg
    tlabels = []
    for t in fc.get("tides") or []:
        if t0 <= t["ts"] <= t0 + 86400 and t.get("h") is not None:
            x, y = tx(t["ts"]), vy(t["h"])
            d.ellipse([x - 2.5 * s, y - 2.5 * s, x + 2.5 * s, y + 2.5 * s], fill=BLACK)
            tlabels.append((x, y, f"{t['time']} {t['h']:.1f}m", t["type"] == "CHEIA"))

    # waves: thick line, markers every 3 h (solid if score >= 6), height above each point
    pts = [(tx(t0 + i * 10800), v) for i, v in enumerate(hs[:8])]
    wave_line = []
    for run in _runs([p[0] for p in pts], [p[1] for p in pts]):
        seg = _smooth([(x, vy(v)) for x, v in run])
        d.line(seg, fill=BLACK, width=max(2, int(3 * s)), joint="curve")
        wave_line += seg
    scores = n24.get("score") or []
    wlabels = []
    for i, (x, v) in enumerate(pts):
        if v is None:
            continue
        y, r = vy(v), 4.5 * s
        good = i < len(scores) and scores[i] is not None and scores[i] >= GOOD_SCORE
        d.ellipse([x - r, y - r, x + r, y + r], fill=BLACK if good else WHITE, outline=BLACK, width=max(1, int(2 * s)))
        wlabels.append((x, y - r - Y(3), f"{v:.1f}"))

    # wave labels first; tide labels take the side (above/below) that does not collide
    taken = []
    for x, y, lab in wlabels:
        _halo(d, (x, y), lab, F(11, True), "mb")
        taken.append(d.textbbox((x, y), lab, font=F(11, True), anchor="mb"))
    taken += [(x - 6 * s, vy(v) - 6 * s, x + 6 * s, vy(v) + 6 * s) for x, v in pts if v is not None]
    taken += [(x - 1, y - 2 * s, x + 1, y + 2 * s) for x, y in wave_line]  # the line itself
    now_ts = fc.get("updated_ts")
    if now_ts and curve and t0 <= now_ts <= t0 + 86400:
        x = tx(now_ts)
        y = min(curve, key=lambda p: abs(p[0] - x))[1]
        r = 5.5 * s
        d.ellipse([x - r - 2, y - r - 2, x + r + 2, y + r + 2], fill=WHITE)
        d.ellipse([x - r, y - r, x + r, y + r], fill=BLACK)
        _halo(d, (x, y + r + Y(2)), "agora", F(9, True), "mt")
        lb = d.textbbox((x, y + r + Y(2)), "agora", font=F(9, True), anchor="mt")
        taken += [(x - r - 2, y - r - 2, x + r + 2, y + r + 2), lb]

    def overlap(bb, pad=3):
        area = sum(max(0, min(bb[2] + pad, o[2]) - max(bb[0] - pad, o[0]))
                   * max(0, min(bb[3] + pad, o[3]) - max(bb[1] - pad, o[1])) for o in taken)
        return area + (1e6 if bb[1] < top_y or bb[3] > axis - 1 else 0)

    for x, y, lab, high in tlabels:
        f = F(10, True)
        half = d.textlength(lab, font=f) / 2
        lx = min(max(x, px0 + half), px1 - half)
        vert = [(lx, y - Y(5), "mb"), (lx, y + Y(5), "mt")]
        far = [(lx, y - Y(20), "mb"), (lx, y + Y(20), "mt")]
        cands = ((vert if high else vert[::-1]) + [(x + 11 * s, y, "lm"), (x - 11 * s, y, "rm")]
                 + (far if high else far[::-1]))
        boxes = [d.textbbox((cx, cy), lab, font=f, anchor=an) for cx, cy, an in cands]
        boxes = [bb if bb[0] >= px0 and bb[2] <= px1 else (*bb[:3], 1e6) for bb in boxes]  # off-chart: last resort
        # first candidate free of collisions; otherwise the one that overlaps least
        k = min(range(len(cands)), key=lambda k: (overlap(boxes[k]) > 0, overlap(boxes[k]), k))
        cx, cy, an = cands[k]
        _halo(d, (cx, cy), lab, f, an)
        taken.append(d.textbbox((cx, cy), lab, font=f, anchor=an))
    # time axis: one label per 3 h block, best window as a black pill
    wins = [w for w in (fc.get("best_window_today"), fc.get("best_window_tomorrow")) if w]
    h_first = int(blocks[0]["time"][:2]) if blocks else _local_hour(fc, t0)
    for i in range(8):
        ts = t0 + i * 10800
        x = tx(ts)
        d.line([(x, axis), (x, axis + Y(3))], fill=BLACK, width=1)
        best = any(min(w["end"], ts + 10800) - max(w["start"], ts) >= min(7200, w["end"] - w["start"]) for w in wins)
        lab = f"{(h_first + 3 * i) % 24:02d}h"
        ly = Y(246)
        if best:
            lw_ = d.textlength(lab, font=F(10, True)) + X(8)
            d.rounded_rectangle([x - lw_ / 2, ly - Y(6.5), x + lw_ / 2, ly + Y(6.5)], radius=6 * s, fill=BLACK)
            d.text((x, ly), lab, font=F(10, True), fill=WHITE, anchor="mm")
        else:
            d.text((x, ly), lab, font=F(10), fill=BLACK, anchor="mm")
    return img.convert("1", dither=Image.Dither.NONE)


def _local_hour(fc: dict, ts: int) -> int:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.fromtimestamp(ts, ZoneInfo(fc.get("tz") or "UTC")).hour


def render_14d(fc: dict, width: int = 792, height: int = 272) -> Image.Image:
    """Screen 2, surf 14 days: thick line of the daily max wave (value over each point,
    alert day highlighted) and a thin dashed line of the max temperature (own scale,
    upper band, value on each point). Under the axis: swell arrow, direction+period
    and date for every day. No quality classes."""
    F, X, Y, s = _scale(width / 792, height / 272)
    img = Image.new("L", (width, height), WHITE)
    d = ImageDraw.Draw(img)
    _header(d, fc, F, X, Y, s, "SURF 14 DIAS · ", max_w=380)
    _legend(d, width - X(10), Y(17), [("Onda (m)", "solid"), ("Temp máx (°C)", "dashed")], F(10, True), s)
    a = fc.get("swell_alert")
    if a:
        conf = f" • conf. {a['confidence']}" if a.get("confidence") else ""
        _pill(d, (X(8), Y(46), width - X(8), Y(70)), _alert_text(a) + conf, F(14, True), True, "warn")

    days = (fc.get("daily_forecast") or [])[:14]
    if not days:
        d.text((width / 2, Y(150)), "PANORAMA INDISPONÍVEL", font=F(14, True), fill=BLACK, anchor="mm")
        return img.convert("1", dither=Image.Dither.NONE)
    x0, x1 = X(50), width - X(10)       # y-axis labels (1.0m) need ~40 px on the left
    cw = (x1 - x0) / 14
    cxs = [x0 + cw * (i + 0.5) for i in range(len(days))]
    T = Y(78) if a else Y(50)
    base = Y(200)
    alert_day = a and (a.get("date_label") or "")[-5:]

    # waves: lower band, left axis in metres
    waves = [e.get("surf_max") for e in days]
    wtop = max([v for v in waves if v is not None] + [1.0]) * 1.05
    wy = lambda v: base - v / wtop * (base - T - Y(52))  # noqa: E731
    d.line([(x0 - X(4), base), (x1, base)], fill=BLACK, width=1)
    for mark in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
        if mark <= wtop:
            y = wy(mark)
            d.line([(x0 - X(4), y), (x0, y)], fill=BLACK, width=1)
            d.text((x0 - X(7), y), f"{mark:.1f}m", font=F(9, True), fill=BLACK, anchor="rm")

    # max temperature: upper band, own scale (values written on the points)
    temps = [e.get("temp_max") for e in days]
    tv = [t for t in temps if t is not None]
    if tv:
        lo_t, hi_t = min(tv), max(tv)
        ty = lambda t: T + Y(34) - (t - lo_t) / max(1, hi_t - lo_t) * Y(22)  # noqa: E731
        for run in _runs(cxs, temps):
            _dashed(d, _smooth([(x, ty(t)) for x, t in run]), width=1, dash=4 * s, gap=3 * s)
        for x, t in zip(cxs, temps):
            if t is not None:
                y = ty(t)
                d.ellipse([x - 2.5 * s, y - 2.5 * s, x + 2.5 * s, y + 2.5 * s], fill=WHITE, outline=BLACK)
                _halo(d, (x, y - Y(4)), f"{t}°", F(9, True), "mb")

    for run in _runs(cxs, waves):
        d.line(_smooth([(x, wy(v)) for x, v in run]), fill=BLACK, width=max(2, int(3 * s)), joint="curve")
    for i, (e, x) in enumerate(zip(days, cxs)):
        is_alert = bool(alert_day) and e.get("date") == alert_day
        v = e.get("surf_max")
        if v is None:
            d.text((x, base - Y(8)), "--", font=F(10), fill=BLACK, anchor="mm")
        else:
            y = wy(v)
            r = (6.5 if is_alert else 4) * s
            if is_alert:
                d.ellipse([x - r - 2, y - r - 2, x + r + 2, y + r + 2], fill=WHITE, outline=BLACK, width=2)
            d.ellipse([x - r, y - r, x + r, y + r], fill=BLACK)
            _halo(d, (x, y - r - Y(3)), f"{v:.1f}m", F(10, True), "mb")
        # under the axis: swell arrow, direction + period, date
        card = e.get("swell_card")
        if card in CARD_DEG:
            _arrow(d, x, Y(212), 7 * s, CARD_DEG[card])
        dp = " ".join(t for t in (card or "", f"{e['period']}s" if e.get("period") else "") if t)
        if dp:
            d.text((x, Y(229)), dp, font=_fit(d, dp, int(10 * s), True, cw - X(2)), fill=BLACK, anchor="mm")
        lab = f"{_dow(fc, i)} {(e.get('date') or '')[:2]}"
        ly = Y(247)
        if is_alert:
            w = d.textlength(lab, font=F(10, True)) + X(8)
            d.rounded_rectangle([x - w / 2, ly - Y(6.5), x + w / 2, ly + Y(6.5)], radius=6 * s, fill=BLACK)
            d.text((x, ly), lab, font=F(10, True), fill=WHITE, anchor="mm")
        else:
            d.text((x, ly), lab, font=F(10, True), fill=BLACK, anchor="mm")
    return img.convert("1", dither=Image.Dither.NONE)


def render_weather(fc: dict, width: int = 792, height: int = 272) -> Image.Image:
    """Screen 3, weather only, 3 columns split by thin rules:
    now (+ 2x2 metrics) | next 24 h (temperature curve over rain bars) | next 7 days list
    (min, range bar on the week's track, max, rain)."""
    from . import model
    F, X, Y, s = _scale(width / 792, height / 272)
    img = Image.new("L", (width, height), WHITE)
    d = ImageDraw.Draw(img)
    c1, c2 = X(262), X(530)
    for x in (c1, c2):
        d.line([(x, Y(10)), (x, height - Y(10))], fill=BLACK, width=1)
    wn = fc.get("weather_now") or {}
    days = (fc.get("daily_forecast") or [])[:7]
    n24 = fc.get("next24") or {}

    # ---- column 1: now
    name = fc.get("spot", "?")
    d.text((X(10), Y(16)), name, font=_fit(d, name, int(20 * s), True, c1 - X(20)), fill=BLACK, anchor="lm")
    d.text((X(10), Y(34)), f"TEMPO · {_updated_label(fc)}", font=F(10), fill=BLACK, anchor="lm")
    if any(v is not None for v in wn.values()):
        _wx_icon(d, X(32), Y(72), 20 * s, wn.get("condition"))
        t = "--" if wn.get("temp_c") is None else f"{wn['temp_c']}°C"
        d.text((X(60), Y(70)), t, font=_fit(d, t, int(40 * s), True, c1 - X(70)), fill=BLACK, anchor="lm")
        desc = wn.get("desc") or wn.get("condition") or ""
        d.text((X(60), Y(99)), desc, font=_fit(d, desc, int(12 * s), True, c1 - X(68)), fill=BLACK, anchor="lm")
        if wn.get("temp_min_c") is not None and wn.get("temp_max_c") is not None:
            d.text((X(60), Y(116)), f"Mín {wn['temp_min_c']}° / Máx {wn['temp_max_c']}°", font=F(12),
                   fill=BLACK, anchor="lm")
        d.line([(X(10), Y(132)), (c1 - X(10), Y(132))], fill=BLACK, width=1)
        b = (fc.get("blocks") or [{}])[0]
        wind = None
        if b.get("wind_kt") is not None:
            wind = f"{b['wind_kt']}kt {model.cardinal(b.get('wind_dir')) or ''}".strip()
        cells = [("UMIDADE", None if wn.get("humidity_pct") is None else f"{wn['humidity_pct']}%"),
                 ("ÍNDICE UV", None if wn.get("uv_index") is None else f"{wn['uv_index']} {wn.get('uv_label') or ''}"),
                 ("VENTO" + (" (medido)" if b.get("live") else ""), wind),
                 ("SOL", "sun")]
        cw1 = (c1 - X(20)) / 2
        for k, (lab, val) in enumerate(cells):
            cx, cy = X(12) + cw1 * (k % 2), Y(148) + Y(58) * (k // 2)
            d.text((cx, cy), lab, font=F(9, True), fill=BLACK, anchor="lm")
            if val == "sun":
                if wn.get("sunrise") and wn.get("sunset"):
                    y = cy + Y(22)
                    d.polygon([(cx, y + Y(4)), (cx + X(5), y - Y(4)), (cx + X(10), y + Y(4))], fill=BLACK)
                    d.text((cx + X(13), y), wn["sunrise"], font=F(14, True), fill=BLACK, anchor="lm")
                    x2 = cx + X(13) + d.textlength(wn["sunrise"], font=F(14, True)) + X(8)
                    d.polygon([(x2, y - Y(4)), (x2 + X(5), y + Y(4)), (x2 + X(10), y - Y(4))], fill=BLACK)
                    d.text((x2 + X(13), y), wn["sunset"], font=F(14, True), fill=BLACK, anchor="lm")
                else:
                    d.text((cx, cy + Y(22)), "--", font=F(16, True), fill=BLACK, anchor="lm")
            else:
                v = val or "--"
                d.text((cx, cy + Y(22)), v, font=_fit(d, v, int(17 * s), True, cw1 - X(6)), fill=BLACK, anchor="lm")
    else:
        d.text((c1 / 2, Y(150)), "SEM DADOS", font=F(12, True), fill=BLACK, anchor="mm")

    # ---- column 2: next 24 h meteogram (temperature over rain chance)
    d.text((c1 + X(10), Y(16)), "PRÓXIMAS 24 HORAS", font=F(10, True), fill=BLACK, anchor="lm")
    temps, rain, t0 = n24.get("temp") or [], n24.get("rain") or [], n24.get("t0")
    gx0, gx1 = c1 + X(12), c2 - X(10)
    slot = (gx1 - gx0) / 8
    sx_ = lambda i: gx0 + slot * (i + 0.5)  # noqa: E731
    tbase = Y(112)
    tv = [t for t in temps[:24] if t is not None]
    if tv:
        lo_t, hi_t = min(tv), max(tv)
        ty = lambda t: Y(100) - (t - lo_t) / max(1, hi_t - lo_t) * Y(46)  # noqa: E731
        xs = [sx_(k / 3) for k in range(len(temps[:24]))]
        for run in _runs(xs, temps[:24]):
            seg = _smooth([(x, ty(t)) for x, t in run])
            _dither25(img, seg + [(seg[-1][0], tbase), (seg[0][0], tbase)])
            d.line(seg, fill=BLACK, width=max(1, int(2 * s)), joint="curve")
        d.line([(gx0, tbase), (gx1, tbase)], fill=BLACK, width=1)
        for i in range(8):
            k = 3 * i
            if k < len(temps) and temps[k] is not None:
                x, y = sx_(i), ty(temps[k])
                d.ellipse([x - 2.5 * s, y - 2.5 * s, x + 2.5 * s, y + 2.5 * s], fill=BLACK)
                _halo(d, (x, y - Y(5)), f"{temps[k]}°", F(10, True), "mb")
    rbase = Y(236)
    if any(r is not None for r in rain):
        d.line([(gx0, rbase), (gx1, rbase)], fill=BLACK, width=1)
        for i, r in enumerate(rain[:8]):
            if r is None:
                continue
            x = sx_(i)
            bh = max(Y(1), r / 100 * Y(80))
            d.rectangle([x - X(7), rbase - bh, x + X(7), rbase], fill=BLACK)
            d.text((x, rbase - bh - Y(4)), f"{r}%", font=F(9, True), fill=BLACK, anchor="mb")
        d.text((gx0, Y(124)), "chuva", font=F(9, True), fill=BLACK, anchor="lm")
    if t0 and (tv or rain):
        for i in range(8):
            d.text((sx_(i), Y(249)), f"{_local_hour(fc, t0 + i * 10800):02d}h", font=F(9, True), fill=BLACK,
                   anchor="mm")
    if not tv and not rain:
        d.text(((gx0 + gx1) / 2, Y(150)), "SEM DADOS", font=F(12, True), fill=BLACK, anchor="mm")

    # ---- column 3: next 7 days list
    title = "PRÓXIMOS 7 DIAS"
    d.text((c2 + X(10), Y(16)), title, font=F(10, True), fill=BLACK, anchor="lm")
    d.text((c2 + X(10) + d.textlength(title + "  ", font=F(10, True)), Y(16)), "MÍN / MÁX · CHUVA",
           font=F(9), fill=BLACK, anchor="lm")
    rows = [e for e in days if e.get("temp_min") is not None and e.get("temp_max") is not None]
    if rows:
        wmin = min(e["temp_min"] for e in rows)
        wmax = max(e["temp_max"] for e in rows)
        span = max(1, wmax - wmin)
        tr0, tr1 = c2 + X(114), c2 + X(184)
        for i, e in enumerate(days):
            y = Y(46) + Y(31) * i
            d.text((c2 + X(10), y), f"{_dow(fc, i)} {(e.get('date') or '')[:2]}", font=F(12, True),
                   fill=BLACK, anchor="lm")
            _wx_icon(d, c2 + X(72), y, 7.5 * s, e.get("condition"), bool(e.get("storm")))
            if e.get("temp_min") is None or e.get("temp_max") is None:
                d.text((tr0, y), "--", font=F(12), fill=BLACK, anchor="lm")
                continue
            d.text((tr0 - X(5), y), f"{e['temp_min']}°", font=F(12), fill=BLACK, anchor="rm")
            d.rounded_rectangle([tr0, y - Y(4), tr1, y + Y(4)], radius=4 * s, outline=BLACK, width=1)
            a0 = tr0 + (e["temp_min"] - wmin) / span * (tr1 - tr0)
            a1 = tr0 + (e["temp_max"] - wmin) / span * (tr1 - tr0)
            d.rounded_rectangle([a0, y - Y(4), max(a1, a0 + X(4)), y + Y(4)], radius=4 * s, fill=BLACK)
            d.text((tr1 + X(5), y), f"{e['temp_max']}°", font=F(12, True), fill=BLACK, anchor="lm")
            if e.get("precip_prob") is not None:
                d.text((width - X(8), y), f"{e['precip_prob']}%", font=F(11, True), fill=BLACK, anchor="rm")
    else:
        d.text(((c2 + width) / 2, Y(150)), "SEM DADOS", font=F(12, True), fill=BLACK, anchor="mm")
    return img.convert("1", dither=Image.Dither.NONE)


SCREENS = ("forecast", "forecast_14d", "weather")


CLOCK_AREA = (576, 0, 791, 47)  # x=576..792, y=0..48 (inclusive corners for ImageDraw)


def frames(fc: dict, width: int = DEFAULT_SIZE[0], height: int = DEFAULT_SIZE[1]) -> dict[str, Image.Image]:
    """Every screen for a size: {stem: image}. Wide frames: surf today (forecast),
    surf 14 days (forecast_14d) and weather; other sizes: the classic layout only."""
    if width / height >= WIDE_ASPECT:
        out = {"forecast": render_today(fc, width, height), "forecast_14d": render_14d(fc, width, height),
               "weather": render_weather(fc, width, height)}
        if (width, height) == (792, 272):
            # Contrato com o firmware: x=576..792, y=0..48 vem branco (relógio, data e status
            # são desenhados lá). Este layout é só o reserva de quando o Chromium falha.
            for img in out.values():
                ImageDraw.Draw(img).rectangle(CLOCK_AREA, fill=255)
        return out
    return {"forecast": render_classic(fc, width, height)}


def to_bin(img: Image.Image) -> bytes:
    """Pack as 1bpp MSB-first, bit 1 = black (PIL's native '1' uses 1 = white)."""
    return ImageOps.invert(img.convert("L")).convert("1", dither=Image.Dither.NONE).tobytes()


def save_all(img: Image.Image, outdir: Path, stem: str = "forecast") -> list[Path]:
    outdir.mkdir(parents=True, exist_ok=True)
    """PNG (to look at in a browser) and BIN (what the CrowPanel downloads). The BMP copy
    was dropped on 2026-12-16: nothing used it and it made every run restore and publish
    ~90 extra files."""
    paths = [outdir / f"{stem}.png", outdir / f"{stem}.bin"]
    img.save(paths[0], optimize=True)
    paths[1].write_bytes(to_bin(img))
    return paths
