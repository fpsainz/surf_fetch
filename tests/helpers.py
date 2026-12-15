import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from surf import model, openmeteo, quality

FX = Path(__file__).parent / "fixtures"
ROOT = Path(__file__).resolve().parents[1]
TZ = "America/Sao_Paulo"
NOW = datetime(2026, 12, 14, 16, 28, tzinfo=ZoneInfo(TZ))  # inside the fixtures' first day
SPOTS = json.loads((ROOT / "spots.json").read_text())


def load(name):
    return json.loads((FX / f"{name}.json").read_text())


def payloads():
    """Real Open-Meteo captures (2026-12-14, Quebra-Mar): ({eu, us}, weather)."""
    return {"eu": load("om_marine_eu"), "us": load("om_marine_us")}, load("om_weather")


def om_result(datum_offset=0.8):
    marine, weather = payloads()
    return {"source": "open-meteo", **openmeteo.parse(marine, weather, datum_offset=datum_offset),
            "models_used": ["best_match", "ncep_gfswave025", "ecmwf_ifs025", "gfs_seamless"], "extra": {}}


def forecast(spot="quebra-mar", live=None):
    cfg = SPOTS[spot]
    res = om_result(cfg["tide_datum_offset"])
    q = quality.analyze(res, quality.profile_from_cfg(cfg), TZ, NOW, live_wind=live)
    extra = {k: q[k] for k in ("tide_trend", "best_window_today", "best_window_tomorrow")}
    fc = model.build_output(spot=cfg["name"], source=res["source"], blocks=q["blocks"],
                            tides=res["tides"], tz=TZ, now=NOW, extra=extra)
    fc["confidence"] = quality.overall_confidence([b["confidence"] for b in fc["blocks"]])
    return fc
