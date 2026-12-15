"""Optional server-side rendering of forecast.json into a 1-bit e-ink frame.

Outputs:
  forecast.png  - 1-bit PNG (preview / easy to inspect on GitHub)
  forecast.bmp  - 1-bit BMP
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


def _vtext(img: Image.Image, x: float, y: float, text: str, f, fg=BLACK):
    """Vertical text (reads bottom-up), centred at (x, y): chart titles in the gutter."""
    tmp = ImageDraw.Draw(img)
    w, h = int(tmp.textlength(text, font=f)) + 2, f.size + 4
    lab = Image.new("L", (w, h), 0)
    ImageDraw.Draw(lab).text((1, h / 2), text, font=f, fill=255, anchor="lm")
    lab = lab.rotate(90, expand=True)
    img.paste(fg, (int(x - lab.width / 2), int(y - lab.height / 2)), mask=lab)


def _best_day_ahead(fc: dict, days: int = 7) -> tuple[int, dict] | None:
    ahead = [(i, e) for i, e in enumerate((fc.get("daily_forecast") or [])[:days + 1])
             if i and e.get("best_score") is not None]
    return max(ahead, key=lambda ie: ie[1]["best_score"]) if ahead else None


def _scale(*fs):
    sx, sy = fs
    s = min(sx, sy)
    return (lambda px, bold=False: font(max(8, int(px * s)), bold),  # noqa: E731
            lambda v: v * sx, lambda v: v * sy, s)


GOOD_SCORE = 6.0   # BOM and up: solid bars
FAIR_SCORE = 4.0   # REGULAR: hatched bars; below: outlined


def _halo(d, xy, text, f, anchor="la", fg=BLACK, halo=WHITE):
    """Text with a 2 px halo, readable over dither patterns and curves."""
    d.text(xy, text, font=f, fill=fg, anchor=anchor, stroke_width=2, stroke_fill=halo)


def _dither25(img: Image.Image, polygon: list[tuple[float, float]]):
    """Fill a polygon with a 25% pattern: one black pixel in every 2x2 cell."""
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
    from PIL import ImageChops
    img.paste(BLACK, (0, 0), ImageChops.multiply(mask, pat))


def _hatch(d, rect, step: float = 4.0, fg=BLACK):
    """Outlined bar with 45-degree hatching (REGULAR days)."""
    x0, y0, x1, y1 = rect
    k = x0 - (y1 - y0)
    while k < x1:
        # line from (k, y1) going up-right; clip to the rectangle
        ax, ay = k, y1
        bx, by = k + (y1 - y0), y0
        if ax < x0:
            ay -= x0 - ax
            ax = x0
        if bx > x1:
            by += bx - x1
            bx = x1
        if ay >= y0 and by <= y1 and ax <= bx:
            d.line([(ax, ay), (bx, by)], fill=fg, width=1)
        k += step
    d.rectangle(rect, outline=fg, width=1)


def _bar(d, rect, score, s: float, force_solid: bool = False):
    if force_solid or (score is not None and score >= GOOD_SCORE):
        d.rectangle(rect, fill=BLACK)
    elif score is not None and score >= FAIR_SCORE:
        _hatch(d, rect, 4 * s)
    else:
        d.rectangle(rect, outline=BLACK, width=max(1, int(2 * s)))


def _header(d, fc, F, X, Y, s, subtitle: str, extra: str = ""):
    name = fc.get("spot", "?")
    d.text((X(12), Y(17)), name, font=_fit(d, name, int(24 * s), True, X(320)), fill=BLACK, anchor="lm")
    sub = f"{subtitle}{_updated_label(fc)}" + (f" · {extra}" if extra else "")
    d.text((X(12), Y(38)), sub, font=F(11), fill=BLACK, anchor="lm")
    return X(12) + d.textlength(sub, font=F(11))


def render_today(fc: dict, width: int = 792, height: int = 272) -> Image.Image:
    """Screen 1, surf today & 24 h (792x272 reference). Weather stays on its own screen:
    only the current temperature appears, discreetly, in the header."""
    F, X, Y, s = _scale(width / 792, height / 272)
    img = Image.new("L", (width, height), WHITE)
    d = ImageDraw.Draw(img)

    # ---- header: spot, time, source, current temperature, confidence | alert / best pill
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
    pill = (X(360), Y(7), width - X(8), Y(33))
    if a:
        _pill(d, pill, _alert_text(a), F(13, True), True, "warn")
    else:
        tw = fc.get("best_window_tomorrow")
        txt = "SEM ALERTA DE SWELL NOS PRÓXIMOS 14 DIAS"
        if day == "HOJE" and tw:
            txt = f"SEM ALERTA DE SWELL • MELHOR AMANHÃ {tw['window']} {tw['rating']} {tw['score']:.1f}"
        elif (ie := _best_day_ahead(fc)) and ie[1].get("surf_max") is not None:
            i, e = ie
            txt = (f"SEM ALERTA DE SWELL • MELHOR DIA {_dow(fc, i)} {e['date']} "
                   f"{e['surf_max']:.1f}m {e['best_score']:.1f}")
        _pill(d, pill, txt, F(12, True), False, "star")

    # ---- left column: now (more breathing room without the weather block)
    blocks = fc.get("blocks") or []
    b = blocks[0] if blocks else {}
    if b:
        h0 = int(b["time"][:2])
        d.text((X(12), Y(58)), f"AGORA  {h0:02d}h–{(h0 + 3) % 24:02d}h", font=F(10, True), fill=BLACK, anchor="lm")
        lo, hi = b.get("h_min"), b.get("h_max")
        hs = _fmt_h(b) + ("m" if lo is not None or hi is not None else "")
        d.text((X(10), Y(94)), hs, font=_fit(d, hs, int(54 * s), True, X(224)), fill=BLACK, anchor="lm")
        if b.get("score") is not None:
            rt = f"{b.get('rating', '')} {b['score']:.1f}"
            _pill(d, (X(240), Y(76), X(340), Y(100)), rt, F(13, True), True)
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

    # ---- right column, chart 1: 24 h wave bars (no temperature: it lives on the weather screen)
    n24 = fc.get("next24") or {}
    px0, px1 = X(388), width - X(8)
    pw = px1 - px0
    hs = n24.get("h") or []
    _vtext(img, X(370), Y(100), "ONDAS 24h", F(9, True))
    base = Y(144)
    d.line([(X(380), base), (px1, base)], fill=BLACK, width=1)
    t0 = n24.get("t0")
    if hs and t0:
        slot = pw / 8
        top = max([v for v in hs if v is not None] + [1.0])
        wins = [w for w in (fc.get("best_window_today"), fc.get("best_window_tomorrow")) if w]
        h_first = int(blocks[0]["time"][:2]) if blocks else _local_hour(fc, t0)
        scores = n24.get("score") or []
        for i, v in enumerate(hs[:8]):
            cx = px0 + slot * (i + 0.5)
            ts = t0 + i * 10800
            best = any(min(w["end"], ts + 10800) - max(w["start"], ts) >= min(7200, w["end"] - w["start"])
                       for w in wins)
            lab = f"{(h_first + 3 * i) % 24:02d}h"
            ly = Y(153)  # 4 px higher than before: digits/"h" clear of the chart below
            if best:
                lw_ = d.textlength(lab, font=F(10, True)) + X(8)
                d.rounded_rectangle([cx - lw_ / 2, ly - Y(6.5), cx + lw_ / 2, ly + Y(6.5)], radius=6 * s, fill=BLACK)
                d.text((cx, ly), lab, font=F(10, True), fill=WHITE, anchor="mm")
            else:
                d.text((cx, ly), lab, font=F(10), fill=BLACK, anchor="mm")
            if v is None:
                d.text((cx, base - Y(8)), "--", font=F(10), fill=BLACK, anchor="mm")
                continue
            bh = max(Y(2), v / top * Y(70))
            _bar(d, [cx - X(13), base - bh, cx + X(13), base], scores[i] if i < len(scores) else None, s)
            d.text((cx, base - bh - Y(8)), f"{v:.1f}", font=F(11, True), fill=BLACK, anchor="mm")

    # ---- right column, chart 2: tide curve with 25% dither fill, "now" marker
    td = fc.get("tide_24h") or {}
    _vtext(img, X(370), Y(213), "MARÉ 24h", F(9, True))
    axis = Y(246)
    d.line([(X(380), axis), (px1, axis)], fill=BLACK, width=1)
    th, tt0 = [None if v is None else v / 100 for v in td.get("h_cm") or []], td.get("t0")
    vals = [v for v in th if v is not None]
    if vals and tt0:
        lo_h, hi_h = min(vals), max(vals)
        for t in fc.get("tides") or []:
            if tt0 <= t["ts"] <= tt0 + 86400 and t.get("h") is not None:
                lo_h, hi_h = min(lo_h, t["h"]), max(hi_h, t["h"])
        span = max(0.1, hi_h - lo_h)
        tx = lambda ts: px0 + (ts - tt0) / 86400 * pw  # noqa: E731
        hy = lambda h: Y(226) - (h - lo_h) / span * Y(36)  # noqa: E731
        xs = [tx(tt0 + k * 3600) for k in range(len(th))]
        curve = []
        for run in _runs(xs, th):
            seg = _smooth([(x, hy(h)) for x, h in run])
            _dither25(img, seg + [(seg[-1][0], axis), (seg[0][0], axis)])
            curve += seg
            d.line(seg, fill=BLACK, width=max(1, int(2 * s)), joint="curve")
        labels = []
        for t in fc.get("tides") or []:
            if not (tt0 <= t["ts"] <= tt0 + 86400) or t.get("h") is None:
                continue
            x, y = tx(t["ts"]), hy(t["h"])
            d.ellipse([x - 2.5 * s, y - 2.5 * s, x + 2.5 * s, y + 2.5 * s], fill=BLACK)
            labels.append((x, y, f"{t['time']} {t['h']:.1f}m", t["type"] == "CHEIA"))
        now_ts = fc.get("updated_ts")
        if now_ts and curve and tt0 <= now_ts <= tt0 + 86400:
            x = tx(now_ts)
            y = min(curve, key=lambda p: abs(p[0] - x))[1]
            r = 6 * s
            d.ellipse([x - r - 2, y - r - 2, x + r + 2, y + r + 2], fill=WHITE)
            d.ellipse([x - r, y - r, x + r, y + r], fill=BLACK)
            upper = y < hy((lo_h + hi_h) / 2)
            _halo(d, (x + r + X(3), y + r if upper else y - r), "agora", F(9, True), "lt" if upper else "lb")
        for x, y, lab, high in labels:
            f = F(10, True)
            half = d.textlength(lab, font=f) / 2
            lx = min(max(x, px0 + half), px1 - half)
            _halo(d, (lx, y - Y(6) if high else y + Y(6)), lab, f, "mb" if high else "mt")
        first = tt0 + ((6 - (_local_hour(fc, tt0) % 6)) % 6) * 3600
        for k in range(5):
            ts = first + k * 6 * 3600
            if ts > tt0 + 86400:
                break
            x = tx(ts)
            d.line([(x, axis), (x, axis + Y(3))], fill=BLACK, width=1)
            d.text((x, Y(255)), f"{_local_hour(fc, ts):02d}h", font=F(9), fill=BLACK, anchor="mm")  # 4 px up
    else:
        d.text(((px0 + px1) / 2, Y(215)), "SEM DADOS DE MARÉ", font=F(11), fill=BLACK, anchor="mm")

    return img.convert("1", dither=Image.Dither.NONE)


def _local_hour(fc: dict, ts: int) -> int:
    from datetime import datetime
    from zoneinfo import ZoneInfo
    return datetime.fromtimestamp(ts, ZoneInfo(fc.get("tz") or "UTC")).hour


def render_14d(fc: dict, width: int = 792, height: int = 272) -> Image.Image:
    """Screen 2, surf 14 days & swell alert: the whole screen is the wave outlook.
    Bars: solid = BOM+ (>= 6), hatched = REGULAR (4-6), outlined = weaker; alert day
    solid with a warning sign and inverted date. On top of each bar: score and
    period/direction; under the date, the height."""
    F, X, Y, s = _scale(width / 792, height / 272)
    img = Image.new("L", (width, height), WHITE)
    d = ImageDraw.Draw(img)
    _header(d, fc, F, X, Y, s, "SURF 14 DIAS · ")

    a = fc.get("swell_alert")
    band = (X(8), Y(46), width - X(8), Y(70))
    if a:
        conf = f" • conf. {a['confidence']}" if a.get("confidence") else ""
        _pill(d, band, _alert_text(a) + conf, F(14, True), True, "warn")
    else:
        _pill(d, band, "SEM ALERTA DE SWELL NOS PRÓXIMOS 14 DIAS", F(13, True), False)
    x = width - X(10)  # legend, right to left: swatches drawn as shapes (no glyphs)
    for label, score in (("FRACO", 0.0), ("REGULAR", FAIR_SCORE), ("BOM+", GOOD_SCORE)):
        d.text((x, Y(17)), label, font=F(10, True), fill=BLACK, anchor="rm")
        x -= d.textlength(label, font=F(10, True)) + X(5)
        _bar(d, [x - X(11), Y(12), x, Y(23)], score, s * 0.6)
        x -= X(22)

    days = (fc.get("daily_forecast") or [])[:14]
    if not days:
        d.text((width / 2, Y(160)), "PANORAMA INDISPONÍVEL", font=F(14, True), fill=BLACK, anchor="mm")
        return img.convert("1", dither=Image.Dither.NONE)
    x0, x1 = X(39), width - X(6)  # 5 px further right than before: the y-axis labels fit
    cw = (x1 - x0) / 14
    alert_day = a and (a.get("date_label") or "")[-5:]
    base, hmax_px = Y(222), Y(112)
    top = max([e["surf_max"] for e in days if e.get("surf_max") is not None] + [1.0])
    d.line([(x0 - X(4), base), (x1, base)], fill=BLACK, width=1)
    for mark in (0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
        if mark <= top:
            y = base - mark / top * hmax_px
            d.line([(x0 - X(4), y), (x0 - X(1), y)], fill=BLACK, width=1)
            d.text((x0 - X(6), y), f"{mark:g}m", font=F(9), fill=BLACK, anchor="rm")
    for i, e in enumerate(days):
        cx = x0 + cw * (i + 0.5)
        is_alert = bool(alert_day) and e.get("date") == alert_day
        v = e.get("surf_max")
        if v is None:
            d.text((cx, base - Y(8)), "--", font=F(10), fill=BLACK, anchor="mm")
        else:
            bh = max(Y(2), v / top * hmax_px)
            _bar(d, [cx - X(13), base - bh, cx + X(13), base], e.get("best_score"), s, force_solid=is_alert)
            y = base - bh - Y(8)
            if e.get("best_score") is not None:
                d.text((cx, y), f"{e['best_score']:.1f}", font=F(11, True), fill=BLACK, anchor="mm")
            pd = " ".join(t for t in (e.get("swell_card") or "", f"{e['period']}s" if e.get("period") else "") if t)
            if pd:
                d.text((cx, y - Y(13)), pd, font=_fit(d, pd, int(9 * s), False, cw - X(2)), fill=BLACK, anchor="mm")
            if is_alert:
                _warn_icon(d, cx, y - Y(27), 6 * s)
        lab = f"{_dow(fc, i)} {(e.get('date') or '')[:2]}"
        f = F(10, True)
        ly = Y(233)
        if is_alert:
            w = d.textlength(lab, font=f) + X(8)
            d.rounded_rectangle([cx - w / 2, ly - Y(6.5), cx + w / 2, ly + Y(6.5)], radius=6 * s, fill=BLACK)
            d.text((cx, ly), lab, font=f, fill=WHITE, anchor="mm")
        else:
            d.text((cx, ly), lab, font=f, fill=BLACK, anchor="mm")
        if v is not None:
            d.text((cx, Y(250)), f"{v:.1f}m", font=F(11, True), fill=BLACK, anchor="mm")
    return img.convert("1", dither=Image.Dither.NONE)


def render_weather(fc: dict, width: int = 792, height: int = 272) -> Image.Image:
    """Screen 3, local weather only (no waves/tide): now on the left (sky, temperature,
    min/max, humidity, UV, wind, sunrise/sunset), 24 h temperature curve top right and
    the 14-day outlook (max solid / min dashed, sky, rain chance, UV) bottom right."""
    from . import model
    F, X, Y, s = _scale(width / 792, height / 272)
    img = Image.new("L", (width, height), WHITE)
    d = ImageDraw.Draw(img)
    _header(d, fc, F, X, Y, s, "PREVISÃO DO TEMPO · ")
    wn = fc.get("weather_now") or {}
    days = (fc.get("daily_forecast") or [])[:14]
    temps = (fc.get("next24") or {}).get("temp") or []
    if not any(v is not None for v in wn.values()) and not any(e.get("temp_max") is not None for e in days):
        d.text((width / 2, Y(150)), "PREVISÃO DO TEMPO INDISPONÍVEL", font=F(14, True), fill=BLACK, anchor="mm")
        return img.convert("1", dither=Image.Dither.NONE)

    # ---- left: now
    _wx_icon(d, X(42), Y(86), 26 * s, wn.get("condition"))
    t = "--" if wn.get("temp_c") is None else f"{wn['temp_c']}°C"
    d.text((X(80), Y(84)), t, font=F(46, True), fill=BLACK, anchor="lm")
    if wn.get("condition"):
        d.text((X(42), Y(123)), wn["condition"], font=F(12, True), fill=BLACK, anchor="mm")
    rows = []
    if wn.get("temp_min_c") is not None and wn.get("temp_max_c") is not None:
        rows.append((f"mín {wn['temp_min_c']}°  /  máx {wn['temp_max_c']}°", True))
    if wn.get("humidity_pct") is not None:
        rows.append((f"Umidade {wn['humidity_pct']}%", False))
    if wn.get("uv_index") is not None:
        rows.append((f"UV {wn['uv_index']} {wn.get('uv_label') or ''}".strip(), True))
    b = (fc.get("blocks") or [{}])[0]
    if b.get("wind_kt") is not None:
        card = model.cardinal(b.get("wind_dir")) or ""
        rows.append((f"Vento {b['wind_kt']}kt {card}".strip() + (" (medido)" if b.get("live") else ""), False))
    for k, (txt, bold) in enumerate(rows):
        d.text((X(80), Y(122 + 22 * k) + (Y(4) if k else 0)), txt, font=F(15, bold), fill=BLACK, anchor="lm")
    if wn.get("sunrise") and wn.get("sunset"):
        y = Y(250)
        _wx_icon(d, X(22), y, 9 * s, "SOL")
        d.polygon([(X(36), y + Y(3)), (X(42), y - Y(4)), (X(48), y + Y(3))], fill=BLACK)
        d.text((X(52), y), wn["sunrise"], font=F(15, True), fill=BLACK, anchor="lm")
        _wx_icon(d, X(130), y, 9 * s, "SOL")
        d.polygon([(X(144), y - Y(3)), (X(150), y + Y(4)), (X(156), y - Y(3))], fill=BLACK)
        d.text((X(160), y), wn["sunset"], font=F(15, True), fill=BLACK, anchor="lm")

    # ---- right top: 24 h temperature curve (dithered area under it)
    rx0, rx1 = X(330), width - X(8)
    rw = rx1 - rx0
    _vtext(img, X(312), Y(90), "TEMP 24h", F(9, True))
    axis = Y(117)
    d.line([(X(322), axis), (rx1, axis)], fill=BLACK, width=1)
    tv = [v for v in temps[:24] if v is not None]
    if tv:
        lo_t, hi_t = min(tv), max(tv)
        span = max(1, hi_t - lo_t)
        ty = lambda v: Y(101) - (v - lo_t) / span * Y(40)  # noqa: E731
        xs = [rx0 + (k + 0.5) * rw / 24 for k in range(len(temps[:24]))]
        for run in _runs(xs, temps[:24]):
            seg = _smooth([(x, ty(v)) for x, v in run])
            _dither25(img, seg + [(seg[-1][0], axis), (seg[0][0], axis)])
            d.line(seg, fill=BLACK, width=max(1, int(2 * s)), joint="curve")
        for target, above in ((hi_t, True), (lo_t, False)):
            k = temps.index(target)
            x, y = xs[k], ty(target)
            d.ellipse([x - 3 * s, y - 3 * s, x + 3 * s, y + 3 * s], fill=BLACK)
            _halo(d, (x, y - Y(6) if above else y - Y(6)), f"{target}°", F(11, True), "mb")
            if hi_t == lo_t:
                break
        t0 = (fc.get("next24") or {}).get("t0")
        if t0:
            for k in range(0, 24, 3):
                x = rx0 + (k + 0.5) * rw / 24
                d.line([(x, axis), (x, axis + Y(2))], fill=BLACK, width=1)
                d.text((x, Y(127)), f"{_local_hour(fc, t0 + k * 3600):02d}h", font=F(9), fill=BLACK, anchor="mm")

    # ---- right bottom: 14 days
    if days:
        _vtext(img, X(312), Y(205), "14 DIAS", F(9, True))
        cw = rw / 14
        cxs = [rx0 + cw * (i + 0.5) for i in range(len(days))]
        for i, cx in enumerate(cxs):  # two lines: the 14 columns are ~32 px wide
            d.text((cx, Y(142)), _dow(fc, i), font=F(9, True), fill=BLACK, anchor="mm")
            d.text((cx, Y(153)), (days[i].get("date") or "")[:2], font=F(9, True), fill=BLACK, anchor="mm")
        tmax = [e.get("temp_max") for e in days]
        tmin = [e.get("temp_min") for e in days]
        allv = [v for v in tmax + tmin if v is not None]
        if allv:
            lo_t, hi_t = min(allv), max(allv)
            span = max(1, hi_t - lo_t)
            ty = lambda v: Y(200) - (v - lo_t) / span * Y(26)  # noqa: E731
            for vals, solid in ((tmax, True), (tmin, False)):
                for run in _runs(cxs, vals):
                    pts = _smooth([(x, ty(v)) for x, v in run])
                    if solid:
                        d.line(pts, fill=BLACK, width=max(1, int(2 * s)), joint="curve")
                    else:
                        _dashed(d, pts, width=max(1, int(1.5 * s)))
                for x, v in zip(cxs, vals):
                    if v is None:
                        continue
                    y = ty(v)
                    r = 2.3 * s
                    d.ellipse([x - r, y - r, x + r, y + r], fill=BLACK if solid else WHITE, outline=BLACK)
                    _halo(d, (x, y - Y(5) if solid else y + Y(5)), f"{v}°", F(9, solid), "mb" if solid else "mt")
        for e, cx in zip(days, cxs):
            _wx_icon(d, cx, Y(221), 6.5 * s, e.get("condition"), bool(e.get("storm")))
            p = e.get("precip_prob")
            d.text((cx, Y(239)), "--" if p is None else f"{p}%", font=F(9, True), fill=BLACK, anchor="mm")
            uv = e.get("uv_max")
            d.text((cx, Y(253)), "--" if uv is None else f"UV{uv}", font=F(9, True), fill=BLACK, anchor="mm")
    return img.convert("1", dither=Image.Dither.NONE)


SCREENS = ("forecast", "forecast_14d", "weather")


def frames(fc: dict, width: int = DEFAULT_SIZE[0], height: int = DEFAULT_SIZE[1]) -> dict[str, Image.Image]:
    """Every screen for a size: {stem: image}. Wide frames: surf today (forecast),
    surf 14 days (forecast_14d) and weather; other sizes: the classic layout only."""
    if width / height >= WIDE_ASPECT:
        return {"forecast": render_today(fc, width, height), "forecast_14d": render_14d(fc, width, height),
                "weather": render_weather(fc, width, height)}
    return {"forecast": render_classic(fc, width, height)}


def to_bin(img: Image.Image) -> bytes:
    """Pack as 1bpp MSB-first, bit 1 = black (PIL's native '1' uses 1 = white)."""
    return ImageOps.invert(img.convert("L")).convert("1", dither=Image.Dither.NONE).tobytes()


def save_all(img: Image.Image, outdir: Path, stem: str = "forecast") -> list[Path]:
    outdir.mkdir(parents=True, exist_ok=True)
    paths = [outdir / f"{stem}.png", outdir / f"{stem}.bmp", outdir / f"{stem}.bin"]
    img.save(paths[0], optimize=True)
    img.save(paths[1])
    paths[2].write_bytes(to_bin(img))
    return paths
