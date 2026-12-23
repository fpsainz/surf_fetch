"""Open-Meteo Marine + Weather APIs, multi-model ensemble. Used as fallback.

Waves: two independent models, requested separately (a model with no data at
a point is silently dropped from a combined request, which would mislabel keys):
  - EU: `best_match` (resolves to Météo-France MFWAM on the SP coast)
  - US: NOAA WAVEWATCH III, `ncep_gfswave016` if it covers the point, else
        `ncep_gfswave025` (0.16 deg does not cover Santos as of 2026-12)
Weather, one call with REQUEST_MODELS: wind (+ gusts, sea-level pressure) from
`ecmwf_ifs` (9 km) and `icon_global` 50/50 (WIND_MODELS); sky, temperature, rain and
UV from `ecmwf_ifs` and `gfs_seamless` 60/40 (WX_MODELS). Weather codes are checked
against the rain amounts (`coherent_code`).

Wave members are blended 60% EU / 40% US: heights and periods linearly, directions
as weighted vector means. EU swell periods are scaled by EU_SWELL_PERIOD_SCALE first
(MFWAM gives mean periods, the engine expects peak periods). Swell trains are paired by direction before blending
because each model labels "primary/secondary" by its own offshore height.
Each hour keeps the raw members so quality.py can score model agreement.

Sea level (`sea_level_height_msl`) exists only in the EU member; it is the
fallback tide curve when the harmonic Santos model is disabled.

Horizon: 14 days are requested from both APIs. At Santos (2026-12) MFWAM stops
after ~10 days and GFS-Wave covers all 14; hours a model leaves null are dropped
from that member, so the tail is US-only instead of "blended with zero".
The same weather call also brings temperature/weather code (hourly) and the
daily summary used by the 14-day strip (`parse_weather`).

Batching (`fetch_many`): both APIs take comma-separated coordinate lists and answer
with one payload per location, in order. Spots go in batches of BATCH_SIZE, so
~30 spots cost a handful of HTTP requests instead of ~90. Quota is still counted
per location by Open-Meteo; batching saves latency, not quota. A wave model that
has no data at ANY point of a batch fails the whole request (HTTP 400), so the
EU/US fallback runs per batch. A failed batch only marks its own spots as failed.
"""
from __future__ import annotations

import logging
import math
from datetime import datetime, timedelta, timezone

from . import model
from .http import ProviderError, RateLimited, get_json, make_session

log = logging.getLogger(__name__)

SOURCE = "open-meteo"
MARINE_URL = "https://marine-api.open-meteo.com/v1/marine"
WEATHER_URL = "https://api.open-meteo.com/v1/forecast"
TRAINS = {"swell": "swell_wave", "swell2": "secondary_swell_wave", "wind_wave": "wind_wave"}
MARINE_VARS = ",".join([f"{p}_{k}" for p in TRAINS.values() for k in ("height", "period", "direction")]
                       + ["wave_height", "sea_level_height_msl", "sea_surface_temperature"])
WIND_VARS = ("wind_speed_10m", "wind_direction_10m", "wind_gusts_10m", "pressure_msl")
WX_HOURLY = ("temperature_2m", "weather_code", "relative_humidity_2m", "uv_index", "precipitation_probability",
             "apparent_temperature", "precipitation", "cloud_cover")
DAILY_VARS = ("temperature_2m_max", "temperature_2m_min", "precipitation_probability_max",
              "weather_code", "wind_speed_10m_max", "wind_direction_10m_dominant",
              "uv_index_max", "relative_humidity_2m_mean", "precipitation_sum", "cloud_cover_mean")
# UV: ECMWF returns only nulls at Santos (2026-12), so UV comes from GFS alone
# (a model whose column is all null is left out of the blend by _pick).
FORECAST_DAYS = 14
BATCH_SIZE = 15  # locations per request (URL stays short; one bad batch hurts few spots)
# What a payload with an unexpected shape raises while being parsed: converted to
# ProviderError so it costs one spot (or one batch), never the whole run.
PARSE_ERRORS = (KeyError, IndexError, TypeError, ValueError, AttributeError)

MARINE_EU = ("best_match",)
MARINE_US = ("ncep_gfswave016", "ncep_gfswave025")
WAVE_WEIGHTS = {"eu": 0.6, "us": 0.4}
# MFWAM swell periods are MEAN periods (Open-Meteo has no swell peak period for it); the
# engine's short-period loss expects a peak period. Copernicus at the Maluf cell gave
# peak/mean 1.26 (17/12/2026); on 22/12 the engine read a ~9 s swell as 6.6 s and halved
# it. Swell trains of the EU member only (not wind sea, not the US member, also not when
# the US member stands in for a missing EU one). Decision 22/12/2026, docs/calibracao.md.
EU_SWELL_PERIOD_SCALE = 1.25
# Wind (+ gusts, pressure): ICON global (13 km) and ECMWF IFS at its native 9 km, 50/50.
# Against the SBST METAR (15/11-17/12/2026, 342 h) this mix had a vector error of
# 4.1 kt vs 4.7 kt for the former ECMWF 0.25 + GFS blend (scripts/wind_skill.py).
# ICON reaches ~8 days; past that the wind is ECMWF alone.
WIND_MODELS = {"ecmwf": "ecmwf_ifs", "icon": "icon_global"}
WIND_WEIGHTS = {"ecmwf": 0.5, "icon": 0.5}
# Sky, temperature, rain, humidity, UV: ECMWF + GFS (GFS carries the UV).
WX_MODELS = {"ecmwf": "ecmwf_ifs", "gfs": "gfs_seamless"}
WX_WEIGHTS = {"ecmwf": 0.6, "gfs": 0.4}
FIRST_WIND = next(iter(WIND_MODELS))
REQUEST_MODELS = tuple(dict.fromkeys([*WIND_MODELS.values(), *WX_MODELS.values()]))

# Sky coherence: a rain/drizzle/storm code needs rain that counts. With less than these
# amounts (models' weighted mean) and a rain chance below RAIN_LIKELY, the code is
# replaced by the sky from the cloud cover: ECMWF coded "garoa fraca" for 0.03 mm/h while
# GFS, the 0 % chance and the METAR said dry (2026-12-17). A likely-rain day keeps its
# rain even when little is expected (73 % and 0.8 mm is a rainy day on the screen).
# When the models disagree on rain, it also needs RAIN_CHANCE_MIN.
WET_MM_HOUR = 0.1
WET_MM_DAY = 1.0
RAIN_LIKELY = 50       # same line as the 14-day strip (quality.RAIN_MIN_PCT)
RAIN_CHANCE_MIN = 20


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
    d = math.degrees(math.atan2(x, y)) % 360
    return 0.0 if d >= 360 else d  # -1e-15 % 360 == 360.0: north is 0


def blend_train(a: dict | None, b: dict | None, wa: float, wb: float) -> dict | None:
    if not a or not b:
        return a or b
    d = wdir([(a.get("d"), wa * (a["h"] or 0)), (b.get("d"), wb * (b["h"] or 0))])
    if d is None:  # both heights zero: plain weights (0.0 = north is a real direction)
        d = wdir([(a.get("d"), wa), (b.get("d"), wb)])
    return {"h": wmean([(a["h"], wa), (b["h"], wb)]),
            "p": wmean([(a.get("p"), wa), (b.get("p"), wb)]),
            "d": d}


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
def _marine_member(payload: dict, swell_period_scale: float = 1.0) -> dict[int, dict]:
    ts = _series(payload, "time")

    def train(prefix, i, scale=1.0):
        h = _at(_series(payload, f"{prefix}_height"), i)
        if h is None:
            return None
        p = _at(_series(payload, f"{prefix}_period"), i)
        return {"h": h, "p": None if p is None else p * scale,
                "d": _at(_series(payload, f"{prefix}_direction"), i)}
    out = {}
    for i, t in enumerate(ts):
        swells = [s for s in (train(TRAINS["swell"], i, swell_period_scale),
                              train(TRAINS["swell2"], i, swell_period_scale)) if s]
        ww = train(TRAINS["wind_wave"], i)
        if not swells and ww is None:
            continue  # beyond this model's horizon: no wave data at all this hour
        out[t] = {"swells": swells, "wind_wave": ww,
                  "sea": _at(_series(payload, "sea_level_height_msl"), i),
                  "sst": _at(_series(payload, "sea_surface_temperature"), i)}
    return out


def _has_waves(payload: dict) -> bool:
    return any(v is not None for v in _series(payload, "swell_wave_height") + _series(payload, "wave_height"))


def _weather_models(payload: dict) -> list[str]:
    """REQUEST_MODELS that answered with data at this point (for models_used)."""
    h = (payload or {}).get("hourly") or {}
    return [m for m in REQUEST_MODELS
            if any(any(x is not None for x in h.get(f"{v}_{m}") or []) for v in WIND_VARS + WX_HOURLY)]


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
            out[FIRST_WIND] = member(cols)
    return out


def parse(marine: dict[str, dict], weather: dict, *, datum_offset: float = 0.0) -> dict:
    """marine: {"eu": payload, "us": payload?}. -> provider-normalized result."""
    scale = {"eu": EU_SWELL_PERIOD_SCALE}
    if "eu" not in marine or not _has_waves(marine["eu"]):
        if "us" in marine and _has_waves(marine["us"]):
            marine = {"eu": marine["us"]}  # degrade to the only member we have
            scale = {}                     # GFS-Wave periods are left as they come
        else:
            raise ProviderError("Open-Meteo marine returned only nulls (point on land?)")
    members = {k: _marine_member(v, scale.get(k, 1.0)) for k, v in marine.items() if _has_waves(v)}
    winds = _wind_members(weather)
    ts_all = sorted(set().union(*members.values()))

    hours = []
    for t in ts_all:
        mem = {k: m[t] for k, m in members.items() if t in m}
        eu, us = mem.get("eu"), mem.get("us")
        if eu and us:
            wa, wb = WAVE_WEIGHTS["eu"], WAVE_WEIGHTS["us"]
            swells = [s for s in (blend_train(x, y, wa, wb) for x, y in pair_swells(eu["swells"], us["swells"])) if s]
            ww = blend_train(eu["wind_wave"], us["wind_wave"], wa, wb)
        else:
            only = eu or us
            swells, ww = only["swells"], only["wind_wave"]

        # water temperature: only the ECMWF-based member has it (GFS-Wave: undefined)
        sst = next((m["sst"] for m in (eu, us) if m and m.get("sst") is not None), None)
        wm = {k: w[t] for k, w in winds.items() if t in w and w[t]["kt"] is not None}
        hours.append({
            "ts": t,
            "swells": swells,
            "wind_wave": ww,
            **_blend_wind(wm),
            "water_c": sst,
            "members": {k: {"swells": v["swells"], "wind_wave": v["wind_wave"]} for k, v in mem.items()},
            "wind_members": {k: {"kt": w["kt"], "dir": w["dir"]} for k, w in wm.items()},
        })

    sea = [(t, members["eu"][t]["sea"]) for t in sorted(members["eu"])]
    series = [(t, h + datum_offset) for t, h in sea if h is not None]
    tides = model.tide_extremes([t for t, _ in sea], [None if h is None else h + datum_offset for _, h in sea])
    return {"hours": hours, "tide_series": series, "tides": tides, "weather": parse_weather(weather)}


def _blend_wind(wm: dict[str, dict]) -> dict:
    """One hour of wind from the members present ({tag: {"kt", "dir", "gust", "p"}}):
    speed, gust and pressure as weighted means, direction as the vector mean weighted
    by weight x speed (a calm member barely steers it)."""
    w = WIND_WEIGHTS
    return {"wind_kt": wmean([(m["kt"], w[k]) for k, m in wm.items()]),
            "wind_dir": wdir([(m["dir"], w[k] * max(m["kt"], 0.1)) for k, m in wm.items()]),
            "gust_kt": wmean([(m["gust"], w[k]) for k, m in wm.items()]),
            "pressure_hpa": wmean([(m["p"], w[k]) for k, m in wm.items()])}


def _pick(section: dict, var: str, models: dict[str, str] = WX_MODELS) -> dict[str, list]:
    """Per-model columns of one variable ({tag: [...]}), with the unsuffixed fallback
    (first model's tag) when the API answered for a single model."""
    out = {}
    for tag, m in models.items():
        col = section.get(f"{var}_{m}")
        if col and any(x is not None for x in col):
            out[tag] = col
    if not out and section.get(var):
        out[next(iter(models))] = section[var]
    return out


def _blend_at(cols: dict[str, list], i: int, weights: dict[str, float] = WX_WEIGHTS):
    """Weighted mean of the models' values at index i (None when none has one)."""
    return wmean([(_at(c, i), weights[k]) for k, c in cols.items()])


def _codes_at(cols: dict[str, list], i: int) -> list[int]:
    """The models' weather codes at index i, the preferred model (first tag) first."""
    return [int(v) for c in cols.values() if (v := _at(c, i)) is not None]


def sky_from_cover(cover: float | None) -> int | None:
    """WMO sky code from the cloud cover (%): 0 clear, 1 mainly clear, 2 partly, 3 overcast."""
    if cover is None:
        return None
    return 3 if cover >= 85 else 2 if cover >= 50 else 1 if cover >= 20 else 0


def coherent_code(codes: list[int], wet_mm: float | None, chance: float | None,
                  cover: float | None, wet_min: float) -> int | None:
    """One weather code that agrees with the rain data, both ways.

    codes: the models' codes, the preferred model first; wet_mm and chance: the models'
    weighted rain amount and chance. The preferred code stands unless:
      - it shows precipitation that is not backed: less than wet_min mm with a chance
        below RAIN_LIKELY, or the models disagree on rain with a chance below
        RAIN_CHANCE_MIN -> the sky from the cloud cover (overcast without it);
      - it is dry while rain is backed: at least wet_min mm and a chance of RAIN_LIKELY
        or more -> the other model's precipitation code.
    Without the rain amount (older payloads) the preferred code stands."""
    if not codes:
        return None
    code = codes[0]
    if wet_mm is None:
        return code
    likely = chance is not None and chance >= RAIN_LIKELY
    if code < 51:
        if wet_mm >= wet_min and likely:
            return next((c for c in codes[1:] if c >= 51), code)
        return code
    dry = wet_mm < wet_min and not likely
    disputed = any(c < 51 for c in codes[1:]) and chance is not None and chance < RAIN_CHANCE_MIN
    if not (dry or disputed):
        return code
    sky = sky_from_cover(cover)
    return 3 if sky is None else sky


def parse_weather(weather: dict) -> dict:
    """Hourly weather and the daily summary: sky, temperature, rain and UV from
    WX_MODELS, the day's wind from WIND_MODELS. Weather codes come from the preferred
    model, checked against the rain amounts (coherent_code).
    -> {"hourly": {ts: {"temp", "code", "rh", "uv", "pp", "feels"}},
        "daily": [{"date", "tmax", "tmin", "rain", "code", "wind_kt", "wind_dir", "uv_max", "rh"}]}.
    Missing variables give empty/None fields."""
    weather = weather or {}
    hourly = weather.get("hourly") or {}
    ts = hourly.get("time") or []
    cols = {v: _pick(hourly, v) for v in WX_HOURLY}
    hours = {}
    if any(cols.values()):
        for i, t in enumerate(ts):
            pp = _blend_at(cols["precipitation_probability"], i)
            hours[t] = {"temp": _blend_at(cols["temperature_2m"], i),
                        "code": coherent_code(_codes_at(cols["weather_code"], i),
                                              _blend_at(cols["precipitation"], i), pp,
                                              _blend_at(cols["cloud_cover"], i), WET_MM_HOUR),
                        "rh": _blend_at(cols["relative_humidity_2m"], i), "uv": _blend_at(cols["uv_index"], i),
                        "pp": pp, "feels": _blend_at(cols["apparent_temperature"], i)}

    daily = weather.get("daily") or {}
    dts = daily.get("time") or []
    dc = {v: _pick(daily, v) for v in DAILY_VARS}
    wkt = _pick(daily, "wind_speed_10m_max", WIND_MODELS)
    wdd = _pick(daily, "wind_direction_10m_dominant", WIND_MODELS)
    offset = timedelta(seconds=weather.get("utc_offset_seconds") or 0)
    days = []
    for i, t in enumerate(dts):
        rain = _blend_at(dc["precipitation_probability_max"], i)
        days.append({
            "date": (datetime.fromtimestamp(t, timezone.utc) + offset).date().isoformat(),
            "tmax": _blend_at(dc["temperature_2m_max"], i),
            "tmin": _blend_at(dc["temperature_2m_min"], i),
            "rain": rain,
            "code": coherent_code(_codes_at(dc["weather_code"], i), _blend_at(dc["precipitation_sum"], i),
                                  rain, _blend_at(dc["cloud_cover_mean"], i), WET_MM_DAY),
            "wind_kt": _blend_at(wkt, i, WIND_WEIGHTS),
            "wind_dir": wdir([(_at(c, i), WIND_WEIGHTS[k]) for k, c in wdd.items()]),
            "uv_max": _blend_at(dc["uv_index_max"], i),
            "rh": _blend_at(dc["relative_humidity_2m_mean"], i),
        })
    return {"hourly": hours, "daily": days}


# ------------------------------------------------------------------- fetch
def _coords(points: list[dict]) -> dict:
    return {"latitude": ",".join(f"{p['lat']:.5f}" for p in points),
            "longitude": ",".join(f"{p['lon']:.5f}" for p in points)}


def _get_many(sess, url: str, params: dict, n: int) -> list[dict]:
    """GET for n locations -> n payloads (a single location answers with a dict)."""
    payload = get_json(sess, url, params)
    payloads = payload if isinstance(payload, list) else [payload]
    if len(payloads) != n:
        raise ProviderError(f"GET {url}: {len(payloads)} payloads for {n} locations")
    return payloads


def _first_with_data(sess, models: tuple[str, ...], params: dict, n: int) -> tuple[str, list[dict]] | None:
    for m in models:
        try:
            payloads = _get_many(sess, MARINE_URL, {**params, "models": m}, n)
        except RateLimited:
            raise  # the next model would be refused too: stop asking
        except ProviderError as e:
            log.info("open-meteo marine %s unavailable: %s", m, e)
            continue
        if any(_has_waves(p) for p in payloads):
            return m, payloads
        log.info("open-meteo marine %s: no data at these points", m)
    return None


def weather_params(lat, lon, *, days: int = FORECAST_DAYS, tz: str = "GMT") -> dict:
    return {"latitude": lat, "longitude": lon, "timeformat": "unixtime", "forecast_days": days,
            "timezone": tz, "hourly": ",".join(WIND_VARS + WX_HOURLY), "daily": ",".join(DAILY_VARS),
            "wind_speed_unit": "kn", "models": ",".join(REQUEST_MODELS)}


def fetch_weather(lat: float, lon: float, *, days: int = FORECAST_DAYS, tz: str = "GMT", sess=None) -> dict:
    """Weather only (for providers that bring their own waves, e.g. Surfline)."""
    sess = sess or make_session()
    return parse_weather(get_json(sess, WEATHER_URL, weather_params(lat, lon, days=days, tz=tz)))


def _fetch_batch(sess, points: list[dict], days: int, tz: str) -> dict[str, dict | ProviderError]:
    n = len(points)
    common = {**_coords(points), "timeformat": "unixtime", "forecast_days": days, "timezone": tz}
    mparams = {**common, "hourly": MARINE_VARS, "cell_selection": "sea"}
    members = {}
    for tag, models in (("eu", MARINE_EU), ("us", MARINE_US)):
        got = _first_with_data(sess, models, mparams, n)
        if got:
            members[tag] = got
    if not members:
        raise ProviderError("no Open-Meteo wave model has data for these points")
    weather = _get_many(sess, WEATHER_URL, weather_params(common["latitude"], common["longitude"],
                                                           days=days, tz=tz), n)
    out = {}
    for i, p in enumerate(points):
        marine = {tag: pl[i] for tag, (_, pl) in members.items() if _has_waves(pl[i])}
        try:
            if not marine:
                raise ProviderError("no Open-Meteo wave model has data for this point")
            used = [members[tag][0] for tag in marine]
            used += _weather_models(weather[i])
            res = parse(marine, weather[i], datum_offset=float(p.get("datum_offset") or 0.0))
            out[p["key"]] = {"source": SOURCE, **res, "models_used": used, "extra": {}}
        except ProviderError as e:
            out[p["key"]] = e
        except PARSE_ERRORS as e:
            log.warning("open-meteo: bad payload for %s: %s: %s", p["key"], type(e).__name__, e)
            out[p["key"]] = ProviderError(f"Open-Meteo payload could not be parsed ({type(e).__name__}: {e})")
    return out


def fetch_many(points: list[dict], *, days: int = FORECAST_DAYS, batch_size: int = BATCH_SIZE,
               sess=None) -> dict[str, dict | ProviderError]:
    """14 days of waves + wind + weather for many spots, batched.

    points: [{"key", "lat", "lon", "datum_offset"?, "tz"?}] -> {key: result | ProviderError}.
    Spots are grouped by tz (days start at local midnight) and sent batch_size at a time;
    a batch that fails marks only its own spots with the error. After an HTTP 429
    (RateLimited) no further request is made: every spot not yet fetched gets that error."""
    sess = sess or make_session()
    by_tz: dict[str, list[dict]] = {}
    for p in points:
        by_tz.setdefault(p.get("tz") or "GMT", []).append(p)
    out: dict[str, dict | ProviderError] = {}
    limited: RateLimited | None = None
    for tz, group in by_tz.items():
        for k in range(0, len(group), batch_size):
            chunk = group[k:k + batch_size]
            if limited:
                out.update({p["key"]: limited for p in chunk})
                continue
            try:
                out.update(_fetch_batch(sess, chunk, days, tz))
            except RateLimited as e:
                log.warning("open-meteo rate limited: %s; no more requests in this run", e)
                limited = e
                out.update({p["key"]: e for p in chunk})
            except ProviderError as e:
                log.warning("open-meteo batch of %d spots failed: %s", len(chunk), e)
                out.update({p["key"]: e for p in chunk})
            except PARSE_ERRORS as e:  # e.g. a batch answer that isn't a list of dicts
                log.warning("open-meteo batch of %d spots: bad payload: %s: %s",
                            len(chunk), type(e).__name__, e)
                err = ProviderError(f"Open-Meteo batch payload could not be parsed ({type(e).__name__}: {e})")
                out.update({p["key"]: err for p in chunk})
    return out


def fetch(lat: float, lon: float, *, datum_offset: float = 0.0, days: int = FORECAST_DAYS,
          tz: str = "GMT", sess=None) -> dict:
    """One spot (a batch of one). `tz` makes days start at local midnight
    (timestamps stay unix) so the daily summary lines up with local dates."""
    res = fetch_many([{"key": "spot", "lat": lat, "lon": lon, "datum_offset": datum_offset, "tz": tz}],
                     days=days, sess=sess)["spot"]
    if isinstance(res, ProviderError):
        raise res
    return res
