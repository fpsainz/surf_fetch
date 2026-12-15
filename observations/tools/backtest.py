"""Reconstruct the engine's view of a past day using Open-Meteo past_days."""
import sys, json
from datetime import datetime
from zoneinfo import ZoneInfo
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2]))
import surf.openmeteo as om, surf_fetch as sf
from surf import quality, metar

orig = om.get_json
def patched(sess, url, params, *a, **k):
    params = dict(params); params["past_days"] = 1; params["forecast_days"] = 2
    return orig(sess, url, params, *a, **k)
om.get_json = patched

spots = sf.load_spots(sf.Path("spots.json"))
key = sys.argv[1]; day = sys.argv[2]; hrs = [int(x) for x in sys.argv[3].split(",")]
cfg = dict(spots[key]); cfg["key"] = key; cfg.setdefault("tide_datum_offset", 0.0)
tz = ZoneInfo(cfg["tz"])
res = sf.try_openmeteo(cfg)
sf.apply_tide_model(cfg, res)
prof = quality.profile_from_cfg(cfg)
now = datetime.fromisoformat(day + "T04:00").replace(tzinfo=tz)
out = quality.analyze(res, prof, cfg["tz"], now)
for h in out["hours"]:
    t = datetime.fromtimestamp(h["ts"], tz)
    if t.date().isoformat() == day and t.hour in hrs:
        print(t.strftime("%H:%M"), {k: h.get(k) for k in ("surf_min","surf_max","h_eff","period","swell_dir","wind_kt","gust_kt","wind_dir","wind_type","cleanliness","tide_h","tide_trend","score","rating","confidence")})
print("best_today", out["best_window_today"])
print("models", res.get("models_used"))
