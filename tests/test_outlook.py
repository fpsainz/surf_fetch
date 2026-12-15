"""14-day outlook, weather labels and the swell alert (quality.py)."""
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from surf import quality as Q
from tests.helpers import NOW14, SPOTS, TZ, forecast, om_result

ZONE = ZoneInfo(TZ)


@pytest.mark.parametrize("code,rain,day,label", [
    (0, None, True, "SOL"), (1, 10, True, "SOL"), (0, None, False, "LIMPO"),
    (3, 90, True, "NUBL"), (45, None, True, "NUBL"),
    (51, 30, True, "NUBL"), (51, 69, True, "CHUVA"), (95, None, True, "CHUVA"), (None, 50, True, None),
])
def test_weather_label(code, rain, day, label):
    assert Q.weather_label(code, rain, day) == label


def test_weather_now_day_and_night():
    t = int(NOW14.timestamp()) // 3600 * 3600
    w = {"hourly": {t: {"temp": 26.6, "code": 1, "rh": 78.4, "uv": 8.6}},
         "daily": [{"date": "2026-12-15", "tmin": 21.4, "tmax": 30.2}]}
    lat, lon = SPOTS["morro-do-maluf"]["lat"], SPOTS["morro-do-maluf"]["lon"]
    assert Q.weather_now(w, NOW14, lat, lon, TZ) == {
        "temp_c": 27, "temp_min_c": 21, "temp_max_c": 30, "humidity_pct": 78,
        "uv_index": 9, "uv_label": "M.ALTO", "condition": "SOL", "desc": "POUCAS NUVENS",
        "sunrise": "05:11", "sunset": "18:48"}
    night = NOW14.replace(hour=23)
    w = {"hourly": {int(night.timestamp()) // 3600 * 3600: {"temp": 24.0, "code": 0, "rh": 90, "uv": 0}}}
    n = Q.weather_now(w, night, lat, lon, TZ)
    assert n["condition"] == "LIMPO" and n["desc"] == "CÉU LIMPO" and n["uv_label"] == "BAIXO"
    assert n["temp_min_c"] is None
    assert Q.weather_now(None, NOW14, lat, lon) is None


@pytest.mark.parametrize("uv,label", [(0, "BAIXO"), (2.4, "BAIXO"), (2.6, "MOD"), (5, "MOD"), (6, "ALTO"),
                                      (7.4, "ALTO"), (8, "M.ALTO"), (10.4, "M.ALTO"), (11, "EXTR"),
                                      (14, "EXTR"), (None, None)])
def test_uv_label_who_bands(uv, label):
    assert Q.uv_label(uv) == label


def test_daily_forecast_real_14_days():
    fc = forecast("morro-do-maluf", days14=True)
    days = fc["daily_forecast"]
    assert len(days) == 14 and [d["date"] for d in days[:3]] == ["15/12", "16/12", "17/12"]
    d = days[2]
    assert (d["temp_min"], d["temp_max"], d["condition"], d["precip_prob"]) == (23, 25, "CHUVA", 95)
    assert "uv_max" not in d and "humidity_pct" not in d  # no screen uses them: JSON budget
    # cold-front day: a 6 s SSE sea; 1.2 m before the short-period loss, Surfline 0.3-0.6 m
    assert d["surf_max"] == 0.6 and d["period"] == 6
    assert all(e["surf_max"] is not None for e in days)  # GFS-Wave reaches day 14 here


def test_daily_forecast_nulls_beyond_wave_horizon():
    cfg = SPOTS["quebra-mar"]
    res = om_result(cfg["tide_datum_offset"], days14=True)
    cut = (NOW14 + timedelta(days=10)).replace(hour=0, minute=0).timestamp()
    res["hours"] = [h for h in res["hours"] if h["ts"] < cut]  # waves end after day 10
    q = Q.analyze(res, Q.profile_from_cfg(cfg), TZ, NOW14)
    days = q["daily_forecast"]
    assert len(days) == 14
    assert all(d["surf_max"] is not None for d in days[:10])
    for d in days[10:]:
        assert d["surf_max"] is None and d["best_score"] is None and d["period"] is None
        assert d["temp_max"] and d["condition"] and d["precip_prob"] is not None  # weather still known


def test_real_data_has_no_alert_frontal_wind_sea_is_not_swell():
    # Maluf, Thu 17/12: 0.8-1.2 m but 5-6 s (cold-front wind sea): no swell alert
    for spot in ("quebra-mar", "morro-do-maluf"):
        assert forecast(spot, days14=True)["swell_alert"] is None


def hours_from(start: datetime, n: int, over=None):
    """Synthetic evaluated hours: small background sea, overrides by hour index."""
    out = []
    for i in range(n):
        h = {"ts": int(start.timestamp()) + i * 3600, "surf_min": 0.4, "surf_max": 0.6, "period": 8.0,
             "swell_dir": 170.0, "score": 3.0, "rating": "RUIM", "energy_kj": 1.0, "confidence": "ALTA"}
        h.update((over or {}).get(i, {}))
        out.append(h)
    return out


BIG = {"surf_min": 1.0, "surf_max": 1.5, "period": 12.0, "swell_dir": 180.0, "score": 6.2,
       "rating": "BOM", "energy_kj": 9.0}


def test_alert_next_event_peak_and_summary():
    start = NOW14.replace(minute=0)
    peak = dict(BIG, surf_min=1.2, surf_max=1.7, period=13.0, score=6.8)
    over = {i: BIG for i in range(50, 66)} | {56: peak}  # start 07h Tue: 56 = Thu 17/12 15h
    a = Q.swell_alert(hours_from(start, 24 * 5, over), TZ, NOW14, -23.997, -46.256)
    assert a["date_label"] == "Qui 17/12" and a["days_away"] == 2 and not a["active"]
    assert (a["h_min"], a["h_max"], a["period"], a["direction_cardinal"]) == (1.2, 1.7, 13, "S")
    assert a["summary"] == "Qui 17/12 • 1.2-1.7m 13s S (BOM)"
    assert a["confidence"] == "ALTA"


def test_alert_prefers_daylight_peak():
    start = NOW14.replace(minute=0)
    night = dict(BIG, score=7.5)   # Thu 01h: biggest but dark
    over = {i: BIG for i in range(41, 60)} | {41: night}
    a = Q.swell_alert(hours_from(start, 24 * 3, over), TZ, NOW14, -23.997, -46.256)
    assert datetime.fromtimestamp(a["ts"], ZONE).hour in range(5, 19) and a["score"] == 6.2


def test_alert_period_gate_and_score_path():
    start = NOW14.replace(minute=0)
    chop = {i: dict(BIG, period=6.0) for i in range(30, 40)}
    assert Q.swell_alert(hours_from(start, 72, chop), TZ, NOW14) is None
    good = {i: dict(BIG, period=6.0, surf_max=0.9, score=6.6) for i in range(30, 33)}
    assert Q.swell_alert(hours_from(start, 72, good), TZ, NOW14)["score"] == 6.6


def test_alert_active_now():
    start = NOW14.replace(minute=0)
    a = Q.swell_alert(hours_from(start, 48, {i: BIG for i in range(0, 20)}), TZ, NOW14)
    assert a["active"] and a["days_away"] == 0


def test_alert_skips_event_ending_on_screen_when_another_follows():
    start = NOW14.replace(minute=0)
    over = {i: BIG for i in range(0, 4)} | {i: BIG for i in range(60, 66)}
    a = Q.swell_alert(hours_from(start, 96, over), TZ, NOW14)
    assert not a["active"] and a["days_away"] == 2
    only_now = Q.swell_alert(hours_from(start, 96, {i: BIG for i in range(0, 4)}), TZ, NOW14)
    assert only_now["active"] and only_now["days_away"] == 0


@pytest.mark.parametrize("days,conf,expected", [(2, "ALTA", "ALTA"), (5, "ALTA", "MEDIA"),
                                                (8, "ALTA", "BAIXA"), (5, None, "MEDIA"), (5, "BAIXA", "BAIXA")])
def test_alert_confidence_capped_by_lead_time(days, conf, expected):
    assert Q._lead_cap(conf, days) == expected
