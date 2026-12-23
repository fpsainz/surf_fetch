import json

import pytest

from surf import openmeteo as OM
from surf.http import ProviderError
from tests.helpers import load, payloads


def test_requests_all_spectral_components_and_models():
    for v in ("swell_wave_height", "secondary_swell_wave_period", "wind_wave_direction",
              "sea_level_height_msl", "sea_surface_temperature"):
        assert v in OM.MARINE_VARS
    assert {"wind_gusts_10m", "pressure_msl"} <= set(OM.WIND_VARS)
    assert OM.MARINE_US == ("ncep_gfswave016", "ncep_gfswave025")
    assert OM.WIND_MODELS == {"ecmwf": "ecmwf_ifs", "icon": "icon_global"}
    assert OM.WX_MODELS == {"ecmwf": "ecmwf_ifs", "gfs": "gfs_seamless"}
    assert OM.WIND_WEIGHTS == {"ecmwf": 0.5, "icon": 0.5} and OM.WAVE_WEIGHTS == {"eu": 0.6, "us": 0.4}
    assert OM.REQUEST_MODELS == ("ecmwf_ifs", "icon_global", "gfs_seamless")
    assert {"precipitation", "cloud_cover"} <= set(OM.WX_HOURLY)


def test_parse_real_ensemble():
    r = OM.parse(*payloads())
    assert len(r["hours"]) == 72
    h = r["hours"][12]
    assert set(h["members"]) == {"eu", "us"} and set(h["wind_members"]) == {"ecmwf", "icon"}
    assert len(h["swells"]) == 2 and h["pressure_hpa"] > 950
    assert all(x["gust_kt"] >= x["wind_kt"] - 0.5 for x in r["hours"])


def test_blend_weights_and_vector_direction():
    a, b = {"h": 1.0, "p": 10, "d": 350}, {"h": 0.5, "p": 15, "d": 10}
    m = OM.blend_train(a, b, 0.6, 0.4)
    assert m["h"] == pytest.approx(0.8) and m["p"] == pytest.approx(12)
    assert min(m["d"], 360 - m["d"]) < 10  # through north, not 180
    assert OM.blend_train(a, None, 0.6, 0.4) is a


def test_wdir_vector_mean():
    assert OM.wdir([(350, 1), (10, 1)]) == pytest.approx(0, abs=1e-6) or \
        OM.wdir([(350, 1), (10, 1)]) == pytest.approx(360, abs=1e-6)
    assert OM.wdir([(90, 3), (180, 1)]) == pytest.approx(108.4, abs=0.1)
    assert OM.wdir([]) is None


def test_pair_swells_matches_by_direction():
    eu = [{"h": 0.9, "p": 4, "d": 120}, {"h": 0.6, "p": 8, "d": 172}]
    us = [{"h": 0.7, "p": 9, "d": 168}, {"h": 0.5, "p": 5, "d": 115}]  # labels swapped
    pairs = OM.pair_swells(eu, us)
    assert pairs[0] == (eu[0], us[1]) and pairs[1] == (eu[1], us[0])


def test_single_member_when_us_missing():
    marine, weather = payloads()
    r = OM.parse({"eu": marine["eu"]}, weather)
    assert all(set(h["members"]) == {"eu"} for h in r["hours"])
    assert r["hours"][5]["swells"] == r["hours"][5]["members"]["eu"]["swells"]


def test_wind_members_unsuffixed_fallback():
    w = {"hourly": {"time": [1, 2], "wind_speed_10m": [3, 4], "wind_direction_10m": [90, 90],
                    "wind_gusts_10m": [5, 6], "pressure_msl": [1010, 1011]}}
    assert set(OM._wind_members(w)) == {"ecmwf"}


def test_tides_alternate_and_datum_offset():
    a = OM.parse(*payloads())
    b = OM.parse(*payloads(), datum_offset=0.8)
    types = [t["type"] for t in a["tides"]]
    assert len(types) >= 8 and all(x != y for x, y in zip(types, types[1:]))
    assert [t["h"] for t in b["tides"]] == pytest.approx([t["h"] + 0.8 for t in a["tides"]])


def test_all_null_marine_raises():
    marine, weather = payloads()
    eu = json.loads(json.dumps(marine["eu"]))
    n = len(eu["hourly"]["time"])
    for k in ("wave_height", "swell_wave_height"):
        eu["hourly"][k] = [None] * n
    with pytest.raises(ProviderError, match="nulls"):
        OM.parse({"eu": eu}, weather)


class Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body
        self.headers = {"Content-Type": "application/json"}

    def json(self):
        return self._body


class ModelSession:
    """Fake session: ncep_gfswave016 has no data at Santos (HTTP 400, as live)."""
    def __init__(self):
        self.calls = []

    def get(self, url, params=None, timeout=None):
        m = params.get("models")
        self.calls.append(m)
        if url == OM.WEATHER_URL:
            return Resp(200, load("om_weather"))
        if m == "ncep_gfswave016":
            return Resp(400, {"error": True, "reason": "No data is available for this location"})
        return Resp(200, load("om_marine_eu" if m == "best_match" else "om_marine_us"))


def test_fetch_falls_back_to_gfswave025():
    sess = ModelSession()
    r = OM.fetch(-23.97, -46.35, sess=sess)
    assert r["models_used"] == ["best_match", "ncep_gfswave025", "ecmwf_ifs", "icon_global", "gfs_seamless"]
    assert sess.calls[:3] == ["best_match", "ncep_gfswave016", "ncep_gfswave025"]


# ----------------------------------------------------------- 14-day horizon
from tests.helpers import payloads14  # noqa: E402


def test_parse_14_days_us_only_tail():
    r = OM.parse(*payloads14())
    assert len(r["hours"]) == 15 * 24
    tail = [h for h in r["hours"] if set(h["members"]) == {"us"}]
    assert len(tail) == 123  # MFWAM stops 2026-12-23 21h at this point
    assert all(h["swells"] for h in tail)  # US data used as is, not blended with nulls
    assert all(set(h["members"]) == {"eu", "us"} for h in r["hours"][:200])
    assert r["hours"][-1]["ts"] > tail[0]["ts"]


def test_parse_weather_daily_and_hourly():
    w = OM.parse_weather(payloads14()[1])
    assert [d["date"] for d in w["daily"][:2]] == ["2026-12-14", "2026-12-15"] and len(w["daily"]) == 15
    d = w["daily"][1]
    assert d["code"] == 95  # categorical: ECMWF wins, never averaged
    assert 25 < d["tmax"] < 34 and d["tmin"] < d["tmax"] and 0 <= d["rain"] <= 100
    assert len(w["hourly"]) == 360 and all(v["temp"] is not None for v in w["hourly"].values())


def test_parse_weather_tolerates_old_payload_and_single_model():
    assert OM.parse_weather(load("om_weather")) == {"hourly": {}, "daily": []}
    single = {"utc_offset_seconds": -10800,
              "daily": {"time": [1797217200], "temperature_2m_max": [30.0], "temperature_2m_min": [22.0],
                        "weather_code": [3], "precipitation_probability_max": [10]}}
    d = OM.parse_weather(single)["daily"][0]
    assert d["date"] == "2026-12-14" and d["tmax"] == 30.0 and d["code"] == 3 and d["wind_kt"] is None


def test_fetch_requests_14_days_local_tz_and_daily_vars():
    seen = []

    class S(ModelSession):
        def get(self, url, params=None, timeout=None):
            seen.append((url, params))
            return super().get(url, params, timeout)
    OM.fetch(-23.97, -46.35, tz="America/Sao_Paulo", sess=S())
    for url, p in seen:
        assert p["forecast_days"] == 14 and p["timezone"] == "America/Sao_Paulo"
    wp = [p for u, p in seen if u == OM.WEATHER_URL][0]
    assert {"temperature_2m", "weather_code", "wind_speed_10m"} <= set(wp["hourly"].split(","))
    assert set(wp["daily"].split(",")) == set(OM.DAILY_VARS)


# ------------------------------------------------ B6: north (0 deg) is a real direction
def test_blend_train_keeps_north_from_weighted_mean():
    # b has zero height: its direction must not pull the blend. The height-weighted mean
    # is exactly 0.0 (north); the old `or` took that as "missing" and fell back to the
    # plain-weight mean (~34 deg, dragged towards b's 90 deg).
    a, b = {"h": 1.0, "p": 10, "d": 0.0}, {"h": 0.0, "p": 8, "d": 90.0}
    assert OM.blend_train(a, b, 0.6, 0.4)["d"] == 0.0


def test_blend_train_zero_heights_fall_back_to_plain_weights():
    a, b = {"h": 0.0, "p": 10, "d": 0.0}, {"h": 0.0, "p": 8, "d": 90.0}
    assert 30 < OM.blend_train(a, b, 0.6, 0.4)["d"] < 40


def test_wdir_north_is_zero_not_360():
    d = OM.wdir([(30.0, 0.24), (330.0, 0.24)])  # symmetric around north
    assert 0.0 <= d < 360.0 and min(d, 360 - d) < 1e-9


def test_water_temperature_from_the_ecmwf_member_only():
    marine, weather = payloads()
    marine = json.loads(json.dumps(marine))
    n = len(marine["eu"]["hourly"]["time"])
    marine["eu"]["hourly"]["sea_surface_temperature"] = [26.6] * (n - 1) + [None]
    marine["us"]["hourly"]["sea_surface_temperature"] = [None] * len(marine["us"]["hourly"]["time"])
    r = OM.parse(marine, weather)
    assert r["hours"][0]["water_c"] == 26.6
    assert OM.parse(*payloads())["hours"][0]["water_c"] is None     # old captures: no SST


def test_parse_weather_hourly_feels_like():
    payload = {"utc_offset_seconds": -10800,
               "hourly": {"time": [1797217200, 1797220800], "temperature_2m": [26.6, 27.0],
                          "apparent_temperature": [29.4, None]}}
    h = OM.parse_weather(payload)["hourly"]
    assert [h[t]["feels"] for t in sorted(h)] == [pytest.approx(29.4), None]
    assert "apparent_temperature" in OM.WX_HOURLY


def test_eu_swell_periods_scaled_to_peak():
    """MFWAM gives mean swell periods: x1.25 on the EU swell trains only (22/12/2026)."""
    marine, weather = payloads()
    assert OM.EU_SWELL_PERIOD_SCALE == 1.25
    r = OM.parse({"eu": marine["eu"]}, weather)
    raw = marine["eu"]["hourly"]
    i = next(k for k, p in enumerate(raw["swell_wave_period"]) if p)
    h = next(x for x in r["hours"] if x["ts"] == raw["time"][i])
    assert h["swells"][0]["p"] == pytest.approx(raw["swell_wave_period"][i] * 1.25)
    ww_p = raw["wind_wave_period"][i]
    if h["wind_wave"] and ww_p is not None:
        assert h["wind_wave"]["p"] == pytest.approx(ww_p)  # wind sea untouched


def test_us_periods_unscaled_even_as_stand_in():
    marine, weather = payloads()
    raw = marine["us"]["hourly"]
    r = OM.parse({"us": marine["us"]}, weather)  # EU missing: US takes its slot
    i = next(k for k, p in enumerate(raw["swell_wave_period"]) if p)
    h = next(x for x in r["hours"] if x["ts"] == raw["time"][i])
    assert h["swells"][0]["p"] == pytest.approx(raw["swell_wave_period"][i])
