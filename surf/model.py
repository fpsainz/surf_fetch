"""Provider-agnostic helpers and the final (ESP32-facing) output builder.

Every provider returns the same internal shape:

    blocks: list of {ts, h_min, h_max, period, swell_dir, wind_kt, gust_kt, wind_dir,
                     wind_type, energy_kj, power_label, cleanliness, tide_trend,
                     score, rating}   (built by surf.quality)
    tides:  list of {ts, type ("HIGH"|"LOW"), h}

`build_output` then trims it to what the e-ink screen needs.
"""
from __future__ import annotations

import math
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

SCHEMA_VERSION = 5
BEST_SLOT_MIN_SCORE = 4.0  # only highlight a block that is at least REGULAR
# ...and only a block with daylight (block["daylight"], from quality.py): a night run
# must not highlight 03h. Blocks without the flag (older callers) count as daylight.
BLOCK_HOURS = 3
N_BLOCKS = 4
N_TIDES = 4

COMPASS_PT = ["N", "NNE", "NE", "ENE", "L", "ESE", "SE", "SSE",
              "S", "SSO", "SO", "OSO", "O", "ONO", "NO", "NNO"]
TIDE_LABEL = {"HIGH": "CHEIA", "LOW": "SECA"}
TREND_LABEL = {"RISING": "ENCHENDO", "FALLING": "VAZANDO", "SLACK": "PARADA"}


def cardinal(deg: float | None) -> str | None:
    """Degrees -> 16-point compass (Portuguese: L=leste, O=oeste)."""
    if deg is None:
        return None
    return COMPASS_PT[int((deg % 360) / 22.5 + 0.5) % 16]


def angle_diff(a: float, b: float) -> float:
    """Smallest absolute difference between two bearings (0..180)."""
    d = abs(a - b) % 360
    return 360 - d if d > 180 else d


def wind_uv(kt: float, d: float) -> tuple[float, float]:
    """Wind vector (where it blows to) from the speed and the bearing it comes from."""
    r = math.radians(d)
    return -kt * math.sin(r), -kt * math.cos(r)


def wind_from_uv(u: float, v: float) -> tuple[float, float]:
    """(speed, bearing it comes from) of a wind vector."""
    return math.hypot(u, v), math.degrees(math.atan2(-u, -v)) % 360


def wind_type(wind_from_deg: float | None, beach_facing_deg: float | None) -> str | None:
    """Classify wind relative to the beach.

    beach_facing_deg is the direction the beach looks at (towards the sea),
    e.g. 180 for a beach facing south. Wind bearings are "coming from".
    Onshore wind comes from the sea, i.e. from the direction the beach faces.
    """
    if wind_from_deg is None or beach_facing_deg is None:
        return None
    d = angle_diff(wind_from_deg, beach_facing_deg)
    if d <= 45:
        return "Onshore"
    if d >= 135:
        return "Offshore"
    return "Cross-shore"


def block_start(dt: datetime, hours: int = BLOCK_HOURS) -> datetime:
    """Floor an aware datetime to the start of its N-hour block (local time)."""
    return dt.replace(hour=dt.hour - dt.hour % hours, minute=0, second=0, microsecond=0)


def circular_mean(degs: list[float]) -> float | None:
    degs = [d for d in degs if d is not None]
    if not degs:
        return None
    s = sum(math.sin(math.radians(d)) for d in degs)
    c = sum(math.cos(math.radians(d)) for d in degs)
    return math.degrees(math.atan2(s, c)) % 360


def tide_extremes(ts: list[int], heights: list[float | None], min_range: float = 0.1) -> list[dict]:
    """Find highs/lows in an evenly spaced series, refined by parabolic fit.

    Turns smaller than `min_range` metres (model ripples on a plateau) are
    discarded so the result always alternates HIGH/LOW.
    """
    raw = []
    if len(ts) < 3:
        return []
    step = ts[1] - ts[0]
    for i in range(1, len(heights) - 1):
        a, b, c = heights[i - 1], heights[i], heights[i + 1]
        if a is None or b is None or c is None:
            continue
        if b > a and b >= c:
            kind = "HIGH"
        elif b < a and b <= c:
            kind = "LOW"
        else:
            continue
        denom = a - 2 * b + c
        off = 0.5 * (a - c) / denom if denom else 0.0
        off = max(-0.5, min(0.5, off))
        raw.append({"ts": int(round(ts[i] + off * step)),
                    "type": kind,
                    "h": b - 0.25 * (a - c) * off})

    out: list[dict] = []
    for e in raw:
        if out and out[-1]["type"] != e["type"] and abs(e["h"] - out[-1]["h"]) < min_range:
            out.pop()  # insignificant turn: drop it, e may now merge below
        if out and out[-1]["type"] == e["type"]:
            if (e["h"] > out[-1]["h"]) == (e["type"] == "HIGH"):
                out[-1] = e  # keep the more extreme of two same-type turns
            continue
        out.append(e)
    return out


def _r(x: float | None, nd: int = 1):
    return None if x is None else round(x, nd)


def _i(x: float | None, mod: int | None = None):
    if x is None:
        return None
    v = int(round(x))
    return v % mod if mod else v


def build_output(*, spot: str, source: str, blocks: list[dict], tides: list[dict],
                 tz: str, now: datetime | None = None, extra: dict | None = None) -> dict:
    """Trim normalized provider data into the compact JSON consumed by the ESP32."""
    zone = ZoneInfo(tz)
    now = (now or datetime.now(timezone.utc)).astimezone(zone)
    first = block_start(now).timestamp()

    def hhmm(ts: int) -> str:
        return datetime.fromtimestamp(ts, zone).strftime("%H:%M")

    out_blocks, lit = [], []
    for b in sorted(blocks, key=lambda b: b["ts"]):
        if b["ts"] < first:
            continue
        out_blocks.append({
            "time": hhmm(b["ts"]),
            "ts": int(b["ts"]),
            "h_min": _r(b.get("h_min")),
            "h_max": _r(b.get("h_max")),
            "period": _i(b.get("period")),
            "swell_dir": _i(b.get("swell_dir"), 360),
            "swell_card": cardinal(b.get("swell_dir")),
            "wind_kt": _i(b.get("wind_kt")),
            "gust_kt": _i(b.get("gust_kt")),
            "wind_dir": _i(b.get("wind_dir"), 360),
            "wind_type": b.get("wind_type"),
            "energy_kj": _r(b.get("energy_kj")),
            "power_label": b.get("power_label"),
            "cleanliness": b.get("cleanliness"),
            "tide_trend": TREND_LABEL.get(b.get("tide_trend"), b.get("tide_trend")),
            "score": _r(b.get("score")),
            "rating": b.get("rating"),
            "confidence": b.get("confidence"),
        })
        lit.append(b.get("daylight", True))
        if b.get("live"):
            out_blocks[-1]["live"] = True
        if len(out_blocks) == N_BLOCKS:
            break
    scored = [b for b, day in zip(out_blocks, lit) if b["score"] is not None and day]
    if scored:
        top = max(scored, key=lambda b: (b["score"], -b["ts"]))
        if top["score"] >= BEST_SLOT_MIN_SCORE:
            top["is_best_slot"] = True  # only present when true (like "live"): saves bytes

    out_tides = []
    for t in sorted(tides, key=lambda t: t["ts"]):
        if t["ts"] < now.timestamp() or t["type"] not in TIDE_LABEL:
            continue
        out_tides.append({"time": hhmm(t["ts"]), "ts": int(t["ts"]),
                          "type": TIDE_LABEL[t["type"]], "h": _r(t["h"], 2)})
        if len(out_tides) == N_TIDES:
            break

    out = {
        "v": SCHEMA_VERSION,
        "spot": spot,
        "source": source,
        "updated": now.replace(microsecond=0).isoformat(),
        "updated_ts": int(now.timestamp()),
        "tz": tz,
        "blocks": out_blocks,
        "tides": out_tides,
    }
    if extra:
        out.update(extra)
    return out

