"""Open-Meteo Marine + Weather APIs, multi-model ensemble. Used as fallback.

Waves: two independent models, requested separately (a model with no data at
a point is silently dropped from a combined request, which would mislabel keys):
  - EU: `best_match` (resolves to Météo-France MFWAM on the SP coast)
  - US: NOAA WAVEWATCH III, `ncep_gfswave016` if it covers the point, else
        `ncep_gfswave025` (0.16 deg does not cover Santos as of 2026-12)
Wind (+ gusts, sea-level pressure): `ecmwf_ifs025` and `gfs_seamless` in one call.

Members are blended 60% EU / 40% US: heights and periods linearly, directions
as weighted vector means. Swell trains are paired by direction before blending
because each model labels "primary/secondary" by its own offshore height.
Each hour keeps the raw members so quality.py can score model agreement.

Sea level (`sea_level_height_msl`) exists only in the EU member; it is the
fallback tide curve when the harmonic Santos model is disabled.
"""
from __future__ import annotations

import logging
import math

from . import model
from .http import ProviderError, get_json, make_session

log = logging.getLogger(__name__)

SOURCE = "open-meteo"
MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
TRAINS = {"swell": "swell_wave", "swell2": "secondary_swell_wave", "wind_wave": "wind_wave"}
MARINE_VARS = ",".join([f"{p}_{k}" for p in TRAINS.values() for k in ("height", "period", "direction")]
                       + ["wave_height", "sea_level_height_msl"])
WIND_VARS = ("wind_speed_10m", "wind_direction_10m", "wind_gusts_10m", "pressure_msl")

MARINE_EU = ("best_match",)
MARINE_US = ("ncep_gfswave016", "ncep_gfswave025")
WIND_MODELS = {"eu": "ecmwf_ifs025", "us": "gfs_seamless"}
WEIGHTS = {"eu": 0.6, "us": 0.4}


# ----------------------------------------------------------------- helpers
def _series(payload: dict, key: str) -> list:
    return ((payload or {}).get("hourly") or {}).get(key) or []


def _at(seq: list, i: int):
    return seq[i] if i is not None and i < len(seq) else None


def wmean(pairs: list[tuple[float | None, float]]) -> float | None:
    pairs = [(v, w) for v, w in pairs if v is not None]
    tw = sum(w for _, w in pairs)
    return sum(v * w for v, w in pairs) / tw if tw else None


def wdir(pairs: list[tuple[float | None, float]]) -> float | None:
    """Weighted vector mean of bearings."""
    pairs = [(d, w) for d, w in pairs if d is not None and w > 0]
    if not pairs:
        return None
    x = sum(w * math.sin(math.radians(d)) for d, w in pairs)
    y = sum(w * math.cos(math.radians(d)) for d, w in pairs)
    if abs(x) < 1e-9 and abs(y) < 1e-9:
        return pairs[0][0]
    return math.degrees(math.atan2(x, y)) % 360


def blend_train(a: dict | None, b: dict | None, wa: float, wb: float) -> dict | None:
    if not a or not b:
        return a or b
    return {"h": wmean([(a["h"], wa), (b["h"], wb)]),
            "p": wmean([(a.get("p"), wa), (b.get("p"), wb)]),
            "d": wdir([(a.get("d"), wa * (a["h"] or 0)), (b.get("d"), wb * (b["h"] or 0))])
            or wdir([(a.get("d"), wa), (b.get("d"), wb)])}


def pair_swells(a: list[dict], b: list[dict]) -> list[tuple[dict | None, dict | None]]:
    """Match up to two trains per model by direction (identity vs swapped)."""
    a = (a + [None, None])[:2]
    b = (b + [None, None])[:2]

    def cost(x, y):
        if not x or not y or x.get("d") is None or y.get("d") is None:
            return 0.0
        return model.angle_diff(x["d"], y["d"])
    straight = cost(a[0], b[0]) + cost(a[1], b[1])
    swapped = cost(a[0], b[1]) + cost(a[1], b[0])
    if swapped < straight:
        b = [b[1], b[0]]
    return [(a[0], b[0]), (a[1], b[1])]


# ------------------------------------------------------------------- parse
def _marine_member(payload: dict) -> dict[int, dict]:
    ts = _series(payload, "time")

    def train(prefix, i):
        h = _at(_series(payload, f"{prefix}_height"), i)
        if h is None:
            return None
        return {"h": h, "p": _at(_series(payload, f"{prefix}_period"), i),
                "d": _at(_series(payload, f"{prefix}_direction"), i)}
    out = {}
    for i, t in enumerate(ts):
        out[t] = {"swells": [s for s in (train(TRAINS["swell"], i), train(TRAINS["swell2"], i)) if s],
                  "wind_wave": train(TRAINS["wind_wave"], i),
                  "sea": _at(_series(payload, "sea_level_height_msl"), i)}
    return out


def _has_waves(payload: dict) -> bool:
    return any(v is not None for v in _series(payload, "swell_wave_height") + _series(payload, "wave_height"))


def _wind_members(payload: dict) -> dict[str, dict[int, dict]]:
    """Weather API with models=a,b returns keys suffixed by model name."""
    ts = _series(payload, "time")

    def member(cols):
        return {t: {"kt": _at(cols["wind_speed_10m"], i), "dir": _at(cols["wind_direction_10m"], i),
                    "gust": _at(cols["wind_gusts_10m"], i), "p": _at(cols["pressure_msl"], i)}
                for i, t in enumerate(ts)}
    out = {}
    for tag, m in WIND_MODELS.items():
        cols = {v: _series(payload, f"{v}_{m}") for v in WIND_VARS}
        if any(x is not None for x in cols["wind_speed_10m"]):
            out[tag] = member(cols)
    if not out:  # API dropped a model and answered with unsuffixed keys
        cols = {v: _series(payload, v) for v in WIND_VARS}
        if any(x is not None for x in cols["wind_speed_10m"]):
            out["eu"] = member(cols)
    return out


def parse(marine: dict[str, dict], weather: dict, *, datum_offset: float = 0.0) -> dict:
    """marine: {"eu": payload, "us": payload?}. -> provider-normalized result."""
    if "eu" not in marine or not _has_waves(marine["eu"]):
        if "us" in marine and _has_waves(marine["us"]):
            marine = {"eu": marine["us"]}  # degrade to the only member we have
        else:
            raise ProviderError("Open-Meteo marine returned only nulls (point on land?)")
    members = {k: _marine_member(v) for k, v in marine.items() if _has_waves(v)}
    winds = _wind_members(weather)
    ts_all = sorted(members["eu"])

    hours = []
    for t in ts_all:
        mem = {k: m[t] for k, m in members.items() if t in m}
        eu, us = mem.get("eu"), mem.get("us")
        if eu and us:
            swells = [s for s in (blend_train(x, y, WEIGHTS["eu"], WEIGHTS["us"])
                                  for x, y in pair_swells(eu["swells"], us["swells"])) if s]
            ww = blend_train(eu["wind_wave"], us["wind_wave"], WEIGHTS["eu"], WEIGHTS["us"])
        else:
            only = eu or us
            swells, ww = only["swells"], only["wind_wave"]

        wm = {k: w[t] for k, w in winds.items() if t in w and w[t]["kt"] is not None}
        pw = [(w["kt"], WEIGHTS[k]) for k, w in wm.items()]
        hours.append({
            "ts": t,
            "swells": swells,
            "wind_wave": ww,
            "wind_kt": wmean(pw),
            "wind_dir": wdir([(w["dir"], WEIGHTS[k] * max(w["kt"], 0.1)) for k, w in wm.items()]),
            "gust_kt": wmean([(w["gust"], WEIGHTS[k]) for k, w in wm.items()]),
            "pressure_hpa": wmean([(w["p"], WEIGHTS[k]) for k, w in wm.items()]),
            "members": {k: {"swells": v["swells"], "wind_wave": v["wind_wave"]} for k, v in mem.items()},
            "wind_members": {k: {"kt": w["kt"], "dir": w["dir"]} for k, w in wm.items()},
        })

    sea = [(t, members["eu"][t]["sea"]) for t in ts_all]
    series = [(t, h + datum_offset) for t, h in sea if h is not None]
    tides = model.tide_extremes([t for t, _ in sea], [None if h is None else h + datum_offset for _, h in sea])
    return {"hours": hours, "tide_series": series, "tides": tides}


# ------------------------------------------------------------------- fetch
def _first_with_data(sess, models: tuple[str, ...], params: dict) -> tuple[str, dict] | None:
    for m in models:
        try:
            payload = get_json(sess, MARINE_URL, {**params, "models": m})
        except ProviderError as e:
            log.info("open-meteo marine %s unavailable: %s", m, e)
            continue
        if _has_waves(payload):
            return m, payload
        log.info("open-meteo marine %s: no data at this point", m)
    return None


def fetch(lat: float, lon: float, *, datum_offset: float = 0.0, days: int = 3, sess=None) -> dict:
    """days=3 covers today + tomorrow's daylight + at least 48 h ahead."""
    sess = sess or make_session()
    common = {"latitude": lat, "longitude": lon, "timeformat": "unixtime", "forecast_days": days}
    mparams = {**common, "hourly": MARINE_VARS, "cell_selection": "sea"}
    marine, used = {}, []
    for tag, models in (("eu", MARINE_EU), ("us", MARINE_US)):
        got = _first_with_data(sess, models, mparams)
        if got:
            used.append(got[0])
            marine[tag] = got[1]
    if not marine:
        raise ProviderError("no Open-Meteo wave model has data for this point")
    weather = get_json(sess, WEATHER_URL, {**common, "hourly": ",".join(WIND_VARS),
                                           "wind_speed_unit": "kn", "models": ",".join(WIND_MODELS.values())})
    winds = _wind_members(weather)
    used += [WIND_MODELS[k] for k in winds]
    res = parse(marine, weather, datum_offset=datum_offset)
    return {"source": SOURCE, **res, "models_used": used, "extra": {}}
