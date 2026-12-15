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
        return render_wide(fc, width, height)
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


def _alert_text(a: dict) -> str:
    n = a.get("days_away")
    when = "agora" if a.get("active") else {0: "hoje", 1: "amanhã"}.get(n, f"em {n}d")
    lo, hi = a.get("h_min"), a.get("h_max")
    size = "" if hi is None else (f"{lo:.1f}-{hi:.1f}m" if lo is not None and hi - lo >= 0.05 else f"{hi:.1f}m")
    wave = " ".join(x for x in (size, f"{a['period']}s" if a.get("period") else "",
                                a.get("direction_cardinal") or "") if x)
    return f"ALERTA SWELL: {a.get('date_label', '')} ({when}) • {wave} • {a.get('rating', '')}"


def render_wide(fc: dict, width: int = 792, height: int = 272) -> Image.Image:
    """Panoramic layout, proportional to a 792x272 reference (CrowPanel 5.79").

    header (0-36): spot, update time, weather now, CONF | best-window box
    alert band (38-60) | 4 blocks (62-204) | tides (206-224) | 14-day strip (226-272)
    """
    sx, sy = width / 792, height / 272
    s = min(sx, sy)
    F = lambda px, bold=False: font(max(8, int(px * s)), bold)  # noqa: E731
    X = lambda v: v * sx  # noqa: E731
    Y = lambda v: v * sy  # noqa: E731
    img = Image.new("L", (width, height), WHITE)
    d = ImageDraw.Draw(img)
    lw = max(1, int(2 * s))

    # ---- header: identity + weather now + confidence
    name = fc.get("spot", "?")
    d.text((X(8), Y(11)), name, font=_fit(d, name, int(19 * s), True, X(232)), fill=BLACK, anchor="lm")
    src = "SL" if fc.get("source") == "surfline" else "OM"
    d.text((X(8), Y(28)), f"{_updated_label(fc)} · {src}", font=F(11), fill=BLACK, anchor="lm")
    wn = fc.get("weather_now") or {}
    if wn.get("temp") is not None or wn.get("wx"):
        _wx_icon(d, X(258), Y(12), 9 * s, wn.get("wx"))
        t = ("--" if wn.get("temp") is None else f"{wn['temp']}°C") + (f" {wn['wx']}" if wn.get("wx") else "")
        d.text((X(273), Y(12)), t, font=_fit(d, t, int(15 * s), True, X(112)), fill=BLACK, anchor="lm")
    if fc.get("confidence"):
        d.text((X(248), Y(28)), "CONF", font=F(10), fill=BLACK, anchor="lm")
        _conf_dots(d, X(248) + d.textlength("CONF ", font=F(10)) + 3 * 2.8 * 3 * s, Y(28), 3 * s,
                   fc.get("confidence"))

    # ---- header: best window box (inverted)
    d.rectangle([X(392), 0, width, Y(35)], fill=BLACK)
    day, win = _best(fc)
    if win:
        d.polygon(_star_pts(X(405), Y(11), 7 * s), fill=WHITE)
        head = f"MELHOR {day} {win['window']} · {win['rating']} {win['score']:.1f}"
        d.text((X(417), Y(11)), head, font=_fit(d, head, int(14 * s), True, width - X(423)),
               fill=WHITE, anchor="lm")
        why = win.get("why") or ""
        d.text((X(417), Y(27)), why, font=_fit(d, why, int(11 * s), False, width - X(423)),
               fill=WHITE, anchor="lm")
    else:
        d.text((X(592), Y(18)), "SEM JANELA DIURNA", font=F(13, True), fill=WHITE, anchor="mm")

    # ---- swell alert band (always present)
    a = fc.get("swell_alert")
    if a:
        d.rectangle([0, Y(38), width, Y(60)], fill=BLACK)
        _warn_icon(d, X(16), Y(49), 8 * s, WHITE, BLACK)
        txt = _alert_text(a)
        right = _conf_dots(d, width - X(8), Y(49), 3 * s, a.get("confidence"), WHITE)
        d.text((X(30), Y(49)), txt, font=_fit(d, txt, int(14 * s), True, right - X(40)),
               fill=WHITE, anchor="lm")
    else:
        d.rectangle([0, Y(38), width - 1, Y(60)], outline=BLACK, width=1)
        tw = fc.get("best_window_tomorrow")
        txt = "SEM ALERTA DE SWELL NOS PRÓXIMOS DIAS"
        if day == "AMANHÃ":  # header already shows tomorrow: point to the best day ahead instead
            ahead = [e for e in (fc.get("daily_forecast") or [])[1:8] if e.get("best_score") is not None]  # 7 days: beyond that it is noise
            if ahead:
                e = max(ahead, key=lambda e: e["best_score"])
                txt += (f" • Melhor dia: {e['dow']} {e['date']} {e['surf_max']:.1f}m"
                        f" nota {e['best_score']:.1f}")
        elif tw:
            txt += f" • Melhor amanhã: {tw['window']} {tw['rating']} {tw['score']:.1f}"
        d.text((width / 2, Y(49)), txt, font=_fit(d, txt, int(12 * s), False, width - X(16)),
               fill=BLACK, anchor="mm")

    # ---- 4 blocks of 3 h
    col = width / 4
    for i, b in enumerate(fc.get("blocks", [])[:4]):
        x0 = col * i
        cx = x0 + col / 2
        fg = BLACK
        if b.get("is_best_slot"):
            d.rectangle([x0 + X(2), Y(62), x0 + col - X(2), Y(204)], fill=BLACK)
            fg = WHITE
        elif i:
            d.line([(x0, Y(66)), (x0, Y(200))], fill=BLACK, width=1)
        cw = col - X(12)
        live = b.get("live")
        d.text((cx, Y(75)), b["time"][:2] + "h", font=F(16, True), fill=fg, anchor="mm")
        _conf_dots(d, x0 + col - X(8), Y(75), 2.6 * s, b.get("confidence"), fg)
        if live:
            _tag(d, x0 + X(24), Y(75), "LIVE", F(10, True), fg)
        lo, hi = b.get("h_min"), b.get("h_max")
        hs = _fmt_h(b) + ("m" if lo is not None or hi is not None else "")
        d.text((cx, Y(102)), hs, font=_fit(d, hs, int(26 * s), True, cw), fill=fg, anchor="mm")
        per = "--" if b.get("period") is None else f"{b['period']}s"
        sw = f"{per} {b.get('swell_card') or ''}".strip()
        if b.get("swell_dir") is not None:
            _arrow(d, x0 + X(18), Y(131), 8 * s, b["swell_dir"], fg)
        d.text((x0 + X(31), Y(131)), sw, font=F(14, True), fill=fg, anchor="lm")
        kt = "--" if b.get("wind_kt") is None else f"{b['wind_kt']}kt"
        wt = f"{kt} {WIND_SHORT.get(b.get('wind_type'), '')}".strip()
        d.text((x0 + col - X(10), Y(131)), wt, font=F(14), fill=fg, anchor="rm")
        if b.get("energy_kj") is not None:
            et = f"{b.get('power_label', '')} {b['energy_kj']:.1f}kJ"
            d.text((cx, Y(153)), et, font=_fit(d, et, int(12 * s), False, cw), fill=fg, anchor="mm")
        _stars(img, cx, Y(173), 7 * s, b.get("score"), fg)
        if b.get("score") is not None:
            rt = f"{b.get('rating', '')} {b['score']:.1f}"
            d.text((cx, Y(194)), rt, font=_fit(d, rt, int(14 * s), True, cw), fill=fg, anchor="mm")

    # ---- tides
    d.line([(0, Y(206)), (width, Y(206))], fill=BLACK, width=lw)
    trend = fc.get("tide_trend")
    d.text((X(8), Y(216)), "MARÉ" + (f" {trend}" if trend else ""), font=F(11, True), fill=BLACK, anchor="lm")
    tcol = (width - X(160)) / 4
    for i, t in enumerate(fc.get("tides", [])[:4]):
        x = X(160) + tcol * i
        _tide_icon(d, x + X(8), Y(216), 5 * s, t["type"] == "CHEIA")
        h = "--" if t.get("h") is None else f"{t['h']:.1f}m"
        d.text((x + X(18), Y(216)), t["time"], font=F(12, True), fill=BLACK, anchor="lm")
        d.text((x + X(18) + d.textlength(t["time"] + " ", font=F(12, True)), Y(216)),
               f"{t['type']} {h}", font=F(11), fill=BLACK, anchor="lm")
    d.line([(0, Y(225)), (width, Y(225))], fill=BLACK, width=1)

    # ---- 14-day strip: day, sky + max temp, best wave of the day
    days = (fc.get("daily_forecast") or [])[:14]
    if not days:
        d.text((width / 2, Y(249)), "PREVISÃO DE 14 DIAS INDISPONÍVEL", font=F(12), fill=BLACK, anchor="mm")
    dw = width / max(1, len(days))
    alert_day = a and (a.get("date_label") or "")[-5:]
    for i, e in enumerate(days):
        x0, cx = dw * i, dw * i + dw / 2
        fg, bg = BLACK, WHITE
        if alert_day and e.get("date") == alert_day:
            d.rectangle([x0 + 1, Y(227), x0 + dw - 1, height], fill=BLACK)
            fg, bg = WHITE, BLACK
        elif i:
            d.line([(x0, Y(229)), (x0, height - Y(3))], fill=BLACK, width=1)
        head = f"{e.get('dow', '')} {(e.get('date') or '')[:2]}"
        d.text((cx, Y(235)), head, font=_fit(d, head, int(11 * s), True, dw - X(4)), fill=fg, anchor="mm")
        tmax = (e.get("temp") or "").split("/")[-1] or "--"
        _wx_icon(d, cx - X(12), Y(250), 6.5 * s, e.get("wx"), bool(e.get("storm")), fg, bg)
        d.text((cx - X(3), Y(250)), tmax, font=F(11), fill=fg, anchor="lm")
        if e.get("surf_max") is None:
            wv = "--"
        else:
            wv = f"{e['surf_max']:.1f}m" + ("" if e.get("best_score") is None else f"·{e['best_score']:.0f}")
        d.text((cx, Y(264)), wv, font=_fit(d, wv, int(11 * s), True, dw - X(4)), fill=fg, anchor="mm")

    return img.convert("1", dither=Image.Dither.NONE)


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
