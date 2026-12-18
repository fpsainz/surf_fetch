import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from surf import model, openmeteo, quality

FX = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).resolve().parents[1]
TZ = "America/Sao_Paulo"
NOW = datetime(2026, 12, 14, 16, 28, tzinfo=ZoneInfo(TZ))  # inside the fixtures' first day
# 14-day captures (Morro do Maluf point, taken 2026-12-14 ~23h, forecast_days=15,
# hourly precipitation_probability merged in on 2026-12-15 for the same dates,
# timezone=America/Sao_Paulo): MFWAM ends 2026-12-23 21h, GFS-Wave covers all.
NOW14 = datetime(2026, 12, 15, 7, 40, tzinfo=ZoneInfo(TZ))
EXTRA_KEYS = ("tide_trend", "best_window_today", "best_window_tomorrow",
              "weather_now", "swell_alert", "swell_alerts", "daily_forecast", "next24", "next48", "tide_24h", "day")
SPOTS = json.loads((ROOT / "spots.json").read_text())


def load(name):
    return json.loads((FX / f"{name}.json").read_text())


def payloads():
    """Real Open-Meteo captures (2026-12-14, Quebra-Mar): ({eu, us}, weather)."""
    return {"eu": load("om_marine_eu"), "us": load("om_marine_us")}, load("om_weather")


def payloads14():
    return {"eu": load("om14_marine_eu"), "us": load("om14_marine_us")}, load("om14_weather")


def om_result(datum_offset=0.8, days14=False):
    marine, weather = payloads14() if days14 else payloads()
    return {"source": "open-meteo", **openmeteo.parse(marine, weather, datum_offset=datum_offset),
            "models_used": ["best_match", "ncep_gfswave025", "ecmwf_ifs", "icon_global", "gfs_seamless"], "extra": {}}


def forecast(spot="quebra-mar", live=None, days14=False, now=None):
    """Same assembly as surf_fetch.run_spot. days14: real 14-day fixtures at NOW14
    with the harmonic tide; default: the 3-day fixtures (no weather) at NOW."""
    cfg = SPOTS[spot]
    now = now or (NOW14 if days14 else NOW)
    res = om_result(cfg["tide_datum_offset"], days14)
    if days14:
        import surf_fetch
        surf_fetch.apply_tide_model(dict(cfg), res)
    q = quality.analyze(res, quality.profile_from_cfg(cfg), TZ, now, live_wind=live)
    extra = {k: q[k] for k in EXTRA_KEYS}
    extra["facing"] = cfg.get("facing")
    if cfg.get("region"):
        extra["region"] = cfg["region"]
    fc = model.build_output(spot=cfg["name"], source=res["source"], blocks=q["blocks"],
                            tides=res["tides"], tz=TZ, now=now, extra=extra)
    fc["confidence"] = quality.overall_confidence([b["confidence"] for b in fc["blocks"]])
    return fc
