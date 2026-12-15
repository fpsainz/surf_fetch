"""Optional server-side rendering of forecast.json into a 1-bit e-ink frame.

Outputs:
  forecast.png  - 1-bit PNG (preview / easy to inspect on GitHub)
  forecast.bmp  - 1-bit BMP
  forecast.bin  - raw framebuffer: 1 bit per pixel, row-major, MSB first,
                  rows padded to whole bytes, bit 1 = BLACK. For 400x300 it's
                  exactly 15000 bytes and maps 1:1 to GxEPD2's
                  display.drawBitmap(0, 0, buf, W, H, GxEPD_BLACK).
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


def render(fc: dict, width: int = 400, height: int = 300) -> Image.Image:
    """Draw the forecast. Layout is proportional to a 400x300 reference."""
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
