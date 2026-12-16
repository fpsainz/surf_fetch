"""Surfline (unofficial, undocumented) KBYG endpoints.

These are the internal APIs used by surfline.com. They are not a public API,
can change without notice and are behind Cloudflare; treat this provider as
best-effort and always keep the Open-Meteo fallback enabled.
"""
from __future__ import annotations

import logging

from .http import BROWSER_HEADERS, ProviderError, get_json, make_session

log = logging.getLogger(__name__)

BASE = "https://services.surfline.com"
SOURCE = "surfline"

UNITS = {"units[waveHeight]": "M", "units[swellHeight]": "M",
         "units[windSpeed]": "KTS", "units[tideHeight]": "M"}
FT = 0.3048
WIND_TO_KT = {"KTS": 1.0, "KT": 1.0, "KPH": 1 / 1.852, "MPH": 0.868976, "MS": 1.943844}


def session():
    return make_session(BROWSER_HEADERS)


# --------------------------------------------------------------------- search
def parse_search(payload) -> list[dict]:
    """Extract spots from /search/site (a list of Elasticsearch responses)."""
    spots = []
    for section in payload if isinstance(payload, list) else [payload]:
        for hit in (section.get("hits") or {}).get("hits", []):
            src = hit.get("_source") or {}
            if hit.get("_type", "spot") != "spot" and "spot" not in str(hit.get("_index", "")):
                continue
            loc = src.get("location") or {}
            spots.append({
                "id": hit.get("_id"),
                "name": src.get("name"),
                "lat": loc.get("lat"),
                "lon": loc.get("lon"),
                "breadcrumbs": src.get("breadCrumbs") or [],
            })
    return [s for s in spots if s["id"] and len(s["id"]) == 24]


def search_spot(sess, query: str) -> dict:
    payload = get_json(sess, f"{BASE}/search/site",
                       {"q": query, "querySize": 10, "suggestionSize": 10})
    spots = parse_search(payload)
    if not spots:
        raise ProviderError(f"Surfline search found no spot for {query!r}")
    for s in spots:
        log.info("surfline search hit: %s %s %s", s["id"], s["name"], " > ".join(s["breadcrumbs"]))
    return spots[0]


# ------------------------------------------------------------------- forecast
def _units(payload: dict) -> dict:
    return ((payload or {}).get("associated") or {}).get("units") or {}


def _height_factor(units: dict, key: str) -> float:
    return FT if str(units.get(key, "M")).upper() in ("FT", "F") else 1.0


def parse_forecast(wave: dict, wind: dict, tides: dict) -> dict:
    """Normalize Surfline payloads -> {hours, tide_series, tides} (see quality.py).

    Surfline already gives the break height (surf.min/max) and classifies the
    wind relative to the spot, so both are passed through and no attenuation
    is applied. 3-hourly wave rows are expanded to hourly entries.
    """
    wave_rows = ((wave or {}).get("data") or {}).get("wave") or []
    if not wave_rows:
        raise ProviderError("Surfline wave payload has no data.wave")
    hf = _height_factor(_units(wave), "waveHeight")
    sf = _height_factor(_units(wave), "swellHeight")

    wind_rows = ((wind or {}).get("data") or {}).get("wind") or []
    wf = WIND_TO_KT.get(str(_units(wind).get("windSpeed", "KTS")).upper(), 1.0)

    def wind_at(ts):
        if not wind_rows:
            return {}
        return min(wind_rows, key=lambda w: abs(w.get("timestamp", 0) - ts))

    rows = sorted(wave_rows, key=lambda r: r["timestamp"])
    hours = []
    for k, row in enumerate(rows):
        if k + 1 < len(rows):
            step = rows[k + 1]["timestamp"] - row["timestamp"]
        else:  # last row: assume the same interval as the previous one
            step = row["timestamp"] - rows[k - 1]["timestamp"] if k else 3600
        surf = row.get("surf") or {}
        swells = [{"h": sw["height"] * sf, "p": sw.get("period"), "d": sw.get("direction")}
                  for sw in row.get("swells") or [] if (sw.get("height") or 0) > 0]
        for ts in range(row["timestamp"], row["timestamp"] + max(step, 3600), 3600):
            w = wind_at(ts)
            gust = w.get("gust")
            hours.append({
                "ts": ts,
                "swells": swells,
                "wind_wave": None,
                "surf_min": None if surf.get("min") is None else surf["min"] * hf,
                "surf_max": None if surf.get("max") is None else surf["max"] * hf,
                "wind_kt": None if w.get("speed") is None else w["speed"] * wf,
                "wind_dir": w.get("direction"),
                "gust_kt": None if gust is None else gust * wf,
                "wind_type": w.get("directionType"),
            })

    tf = _height_factor(_units(tides), "tideHeight")
    trows = ((tides or {}).get("data") or {}).get("tides") or []
    series = sorted((t["timestamp"], t["height"] * tf) for t in trows if t.get("height") is not None)
    extremes = [{"ts": t["timestamp"], "type": t["type"].upper(), "h": t["height"] * tf}
                for t in trows if str(t.get("type", "")).upper() in ("HIGH", "LOW")
                and t.get("height") is not None]
    return {"hours": hours, "tide_series": series, "tides": extremes}


def parse_conditions(cond: dict) -> dict:
    """Optional day summary: {'rating_am': 'FAIR', 'rating_pm': 'POOR'}."""
    days = ((cond or {}).get("data") or {}).get("conditions") or []
    if not days:
        return {}
    d = days[0]
    out = {}
    for half in ("am", "pm"):
        r = (d.get(half) or {}).get("rating")
        if r:
            out[f"rating_{half}"] = str(r).upper()
    return out


def fetch(spot_id: str, days: int = 2, sess=None) -> dict:
    sess = sess or session()
    common = {"spotId": spot_id, "days": days, **UNITS}
    wave = get_json(sess, f"{BASE}/kbyg/spots/forecasts/wave", {**common, "intervalHours": 3})
    wind = get_json(sess, f"{BASE}/kbyg/spots/forecasts/wind", {**common, "intervalHours": 3})
    tides = get_json(sess, f"{BASE}/kbyg/spots/forecasts/tides", common)
    parsed = parse_forecast(wave, wind, tides)

    extra = {}
    try:
        extra = parse_conditions(get_json(sess, f"{BASE}/kbyg/spots/forecasts/conditions",
                                          {"spotId": spot_id, "days": 1}))
    except ProviderError as e:  # optional, never fatal
        log.info("surfline conditions unavailable: %s", e)
    return {"source": SOURCE, **parsed, "extra": extra}
