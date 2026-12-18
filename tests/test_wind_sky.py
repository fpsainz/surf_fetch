"""Sky coherence (rain codes need rain), METAR present weather and the METAR wind nudge."""
from datetime import datetime, timezone

import pytest

from surf import metar, quality as Q
from surf import openmeteo as OM

UTC = timezone.utc


@pytest.mark.parametrize("codes, mm, chance, cover, expected", [
    ([51, 3], 0.03, 0, 78, 2),      # 2026-12-17 21h: ECMWF drizzle on 0.03 mm, GFS overcast -> partly cloudy
    ([51, 3], 0.03, 0, None, 3),    # no cloud cover: plain overcast
    ([61, 61], 0.8, 70, 100, 61),   # real rain, models agree: kept
    ([61, 3], 0.4, 10, 95, 3),      # wet enough, but disputed with a low chance: dropped
    ([61, 3], 0.4, 60, 95, 61),     # disputed but likely: kept
    ([95, 95], None, None, None, 95),  # no rain amount (old payloads): the code stands
    ([3, 81], 12.5, 95, 96, 81),    # 18/12: ECMWF dry, GFS 31 mm, 95 %: rain (the GFS code)
    ([3, 55], 1.6, 73, 88, 55),     # likely and wet enough for a day... with WET_MM_HOUR
    ([2, 61], 0.05, 80, 60, 2),     # likely but no amount: the dry code stays
    ([2, 3], 1.0, 80, 60, 2),       # no model codes rain: nothing to take
    ([61, 61], 0.05, 73, 90, 61),   # little rain but likely: still a rainy hour
    ([], 0.0, 0, 10, None),
])
def test_coherent_code(codes, mm, chance, cover, expected):
    assert OM.coherent_code(codes, mm, chance, cover, OM.WET_MM_HOUR) == expected


def test_sky_from_cover_bands():
    assert [OM.sky_from_cover(c) for c in (0, 19, 20, 49, 50, 84, 85, 100, None)] == [0, 0, 1, 1, 2, 2, 3, 3, None]


def test_parse_weather_drops_unbacked_drizzle():
    w = {"utc_offset_seconds": 0,
         "hourly": {"time": [0, 3600],
                    "weather_code_ecmwf_ifs": [51, 61], "weather_code_gfs_seamless": [3, 61],
                    "precipitation_ecmwf_ifs": [0.03, 1.2], "precipitation_gfs_seamless": [0.0, 0.9],
                    "precipitation_probability_ecmwf_ifs": [0, 80], "precipitation_probability_gfs_seamless": [0, 90],
                    "cloud_cover_ecmwf_ifs": [78, 100], "cloud_cover_gfs_seamless": [100, 100]},
         "daily": {"time": [0], "weather_code_ecmwf_ifs": [61], "weather_code_gfs_seamless": [3],
                   "precipitation_sum_ecmwf_ifs": [0.4], "precipitation_sum_gfs_seamless": [0.0],
                   "precipitation_probability_max_ecmwf_ifs": [30], "precipitation_probability_max_gfs_seamless": [10],
                   "cloud_cover_mean_ecmwf_ifs": [40], "cloud_cover_mean_gfs_seamless": [60]}}
    r = OM.parse_weather(w)
    assert r["hourly"][0]["code"] == 3        # 0.6*78 + 0.4*100 = 86.8 % cover -> overcast
    assert r["hourly"][3600]["code"] == 61
    assert r["daily"][0]["code"] == 1         # 0.24 mm/day < 1 mm: sky from 48 % mean cover


@pytest.mark.parametrize("wx, cover, clouds, expected", [
    ("-DZ", None, [{"cover": "OVC", "base": 600}], 51),
    ("-DZ BR", None, [], 51),
    ("+SHRA", None, [], 82),
    ("TSRA", None, [], 95),
    ("RA", None, [], 63),
    ("VCSH", None, [{"cover": "BKN", "base": 1000}], 2),   # showers nearby: not here
    ("BR", None, [{"cover": "FEW", "base": 1800}, {"cover": "BKN", "base": 6000}], 2),
    ("FG", None, [], 45),
    (None, "CAVOK", [], 0),
    (None, None, [{"cover": "OVC", "base": 300}], 3),
    (None, None, [], None),
])
def test_metar_wmo_code(wx, cover, clouds, expected):
    assert metar.wmo_code(wx, cover, clouds) == expected


def test_metar_parse_carries_the_code():
    row = {"icaoId": "SBST", "obsTime": 1797552000, "wdir": 140, "wspd": 7, "rawOb": "x",
           "wxString": None, "cover": "BKN", "clouds": [{"cover": "FEW", "base": 1800}, {"cover": "BKN", "base": 6000}]}
    assert metar.parse([row], "SBST")["code"] == 2


def test_weather_now_follows_the_metar_sky():
    now = datetime(2026, 12, 17, 21, 20, tzinfo=UTC)
    t = int(datetime(2026, 12, 17, 21, tzinfo=UTC).timestamp())
    weather = {"hourly": {t: {"temp": 22, "code": 51, "rh": 88, "uv": 0, "pp": 0, "feels": 25}}, "daily": []}
    assert Q.weather_now(weather, now, None, None)["desc"] == "GAROA FRACA"
    assert Q.weather_now(weather, now, None, None, live={"code": 2})["desc"] == "PARC. NUBLADO"
    assert Q.weather_now(weather, now, None, None, live={"code": None})["desc"] == "GAROA FRACA"


def _hours(t0, n, kt, d):
    return [{"ts": t0 + i * 3600, "wind_kt": kt, "wind_dir": d, "gust_kt": kt + 2} for i in range(n)]


def test_live_wind_sets_the_block_and_nudges_the_next_hours():
    tz = "America/Sao_Paulo"
    now = datetime(2026, 12, 17, 13, 20, tzinfo=UTC)        # 10:20 local: block 09-12h
    t0 = int(datetime(2026, 12, 17, 12, tzinfo=UTC).timestamp())  # 09h local
    hours = _hours(t0, 9, 4.0, 180.0)                         # model: 4 kt from S
    obs_ts = t0 + 3600                                        # METAR 10h local: 4 kt from W (terral)
    n = Q.apply_live_wind(hours, {"kt": 4.0, "dir": 270.0, "gust": None, "obs_ts": obs_ts}, tz, now)
    assert [h.get("live", False) for h in hours[:4]] == [True, True, True, False]
    assert all(h["wind_dir"] == 270.0 for h in hours[:3])
    nudged = hours[3:6]                                       # 12h..14h local: lead 2..4 h
    assert [h.get("nudged", False) for h in nudged] == [True, True, False]
    dirs = [h["wind_dir"] for h in nudged[:2]]
    assert 180 < dirs[1] < dirs[0] < 270                      # back towards the model with the lead
    assert hours[5]["wind_dir"] == 180.0 and n == 5
    assert all(h["gust_kt"] >= h["wind_kt"] for h in hours)


def test_calm_metar_sets_only_the_block():
    tz = "America/Sao_Paulo"
    now = datetime(2026, 12, 17, 13, 20, tzinfo=UTC)
    t0 = int(datetime(2026, 12, 17, 12, tzinfo=UTC).timestamp())
    hours = _hours(t0, 6, 4.0, 180.0)
    assert Q.apply_live_wind(hours, {"kt": 0.0, "dir": None, "gust": None, "obs_ts": t0 + 3600}, tz, now) == 3
    assert not any(h.get("nudged") for h in hours)


def test_wind_skill_scores_and_nudge():
    from scripts import wind_skill as W
    obs = W.parse_metar("station,valid,drct,sknt\nSBST,2026-12-01 11:00,270.00,6.00\n"
                        "SBST,2026-12-01 12:00,270.00,6.00\nSBST,2026-12-01 13:00,,0.00\n")
    assert obs["2026-12-01T13:00"] == (0.0, None)
    fc = {"2026-12-01T11:00": (6.0, 180.0), "2026-12-01T12:00": (6.0, 180.0), "2026-12-01T13:00": (6.0, 180.0)}
    r = W.score(fc, obs, 145)
    assert r["n"] == 3 and r["mae"] == 2.0 and r["type"] == 0
    assert W.nudged_error(fc, obs, 1) < W.score(fc, {k: obs[k] for k in ("2026-12-01T12:00",)}, 145)["vector"]
    m = W.mix({"a": {"t": (4.0, 90.0)}, "b": {"t": (4.0, 270.0)}}, {"a": 0.5, "b": 0.5})
    assert m["t"][0] < 1e-9                                   # opposite winds cancel


def test_metar_204_means_no_report(monkeypatch):
    from tests.test_openmeteo import Resp

    class Empty:
        def get(self, url, params=None, timeout=None):
            r = Resp(204, None)
            r.headers = {}
            return r
    assert metar.live_wind("SBST", sess=Empty()) is None


def test_wind_vectors_round_trip():
    from surf import model
    for kt, d in ((5.0, 0.0), (7.0, 145.0), (3.0, 270.0)):
        k2, d2 = model.wind_from_uv(*model.wind_uv(kt, d))
        assert abs(k2 - kt) < 1e-9 and abs((d2 - d + 180) % 360 - 180) < 1e-9
