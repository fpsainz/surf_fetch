"""Live wind from the latest METAR (default SBST, Base Aérea de Santos, Guarujá).

SBST does not report 24/7, so an observation is used only if it is at most
`max_age_min` old (default 90) and not from the future. Any network/parse
failure or a stale report returns None: the caller silently keeps the
multi-model wind. Never raises.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone

from .http import API_HEADERS, ProviderError, get_json, make_session

log = logging.getLogger(__name__)
URL = "https://aviationweather.gov/api/data/metar"
MAX_AGE_MIN = 90
FUTURE_TOLERANCE_S = 600


def _num(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def parse(payload, icao: str) -> dict | None:
    """Newest report for icao -> {icao, obs_ts, kt, dir, gust, raw, code} (code: WMO
    weather code of the present weather, see wmo_code)."""
    rows = [r for r in payload or [] if isinstance(r, dict)
            and str(r.get("icaoId", "")).upper() == icao.upper() and _num(r.get("obsTime"))]
    if not rows:
        return None
    r = max(rows, key=lambda r: _num(r["obsTime"]))
    kt = _num(r.get("wspd"))
    if kt is None:
        return None
    d = _num(r.get("wdir"))  # "VRB" -> None
    if kt == 0:
        d = None  # calm
    return {"icao": icao.upper(), "obs_ts": int(_num(r["obsTime"])), "kt": kt, "dir": d,
            "gust": _num(r.get("wgst")), "raw": r.get("rawOb"),
            "code": wmo_code(r.get("wxString"), r.get("cover"), r.get("clouds"))}


# Present weather (METAR groups) -> WMO code, most severe first. Intensity: "-" light,
# none moderate, "+" heavy. Without precipitation the sky comes from the cloud layers.
_PRECIP = (("TS", (95, 95, 95)), ("SHRA", (80, 81, 82)), ("RA", (61, 63, 65)), ("DZ", (51, 53, 55)))
_COVER = {"FEW": 1, "SCT": 2, "BKN": 2, "OVC": 3, "OVX": 3, "VV": 3}


def wmo_code(wx: str | None, cover: str | None = None, clouds: list | None = None) -> int | None:
    """WMO weather code of what the METAR reports now: thunder, showers, rain or drizzle
    by intensity; else fog (FG); else the sky from the most covered layer (FEW 1,
    SCT/BKN 2, OVC 3; CAVOK/SKC/NSC/CLR 0). None when the report says nothing."""
    for group in (wx or "").split():
        if group.lstrip("+-").startswith(("VC", "RE")):  # in the vicinity / recent: not here, not now
            continue
        level = 0 if group.startswith("-") else 2 if group.startswith("+") else 1
        for key, codes in _PRECIP:
            if key in group:
                return codes[level]
    if any(g.endswith("FG") for g in (wx or "").split()):
        return 45
    layers = [_COVER[c["cover"]] for c in clouds or [] if isinstance(c, dict) and c.get("cover") in _COVER]
    if layers:
        return max(layers)
    if str(cover or "").upper() in ("CAVOK", "SKC", "NSC", "CLR", "NCD"):
        return 0
    return None


def fresh(obs: dict | None, now: datetime, max_age_min: float = MAX_AGE_MIN) -> dict | None:
    if not obs:
        return None
    age = now.timestamp() - obs["obs_ts"]
    if age > max_age_min * 60 or age < -FUTURE_TOLERANCE_S:
        log.info("metar %s discarded: %.0f min old (limit %s)", obs["icao"], age / 60, max_age_min)
        return None
    return {**obs, "age_min": round(age / 60)}


def live_wind(icao: str, now: datetime | None = None, max_age_min: float = MAX_AGE_MIN,
              sess=None) -> dict | None:
    now = now or datetime.now(timezone.utc)
    try:
        sess = sess or make_session(API_HEADERS)
        payload = get_json(sess, URL, {"ids": icao, "format": "json", "hours": 3}, empty_ok=True)
        if payload is None:
            log.info("metar %s: no report in the last 3 h (station closed at night)", icao)
            return None
        obs = parse(payload, icao)
    except (ProviderError, ValueError, TypeError, KeyError) as e:
        log.info("metar %s unavailable: %s", icao, e)
        return None
    return fresh(obs, now, max_age_min)
