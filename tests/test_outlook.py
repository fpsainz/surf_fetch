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


def test_weather_now_feels_like_and_pressure_trend():
    t = int(NOW14.timestamp()) // 3600 * 3600
    w = {"hourly": {t: {"temp": 26.6, "feels": 29.4, "code": 3, "rh": 86, "uv": 1},
                    t + 4 * 3600: {"temp": 30, "code": 3, "rh": 70, "uv": 11.2},
                    t + 5 * 3600: {"temp": 30, "code": 3, "rh": 70, "uv": 10.6}}}
    lat, lon = SPOTS["morro-do-maluf"]["lat"], SPOTS["morro-do-maluf"]["lon"]
    for before, trend in ((1013.5, "CAINDO"), (1011.4, "ESTAVEL"), (1010.0, "SUBINDO")):
        hours = [{"ts": t - 3 * 3600, "pressure_hpa": before}, {"ts": t, "pressure_hpa": 1012.2}]
        n = Q.weather_now(w, NOW14, lat, lon, TZ, hours=hours)
        assert (n["feels_c"], n["pressure_hpa"], n["pressure_trend"]) == (29, 1012, trend)
    assert (n["uv_max"], n["uv_max_label"], n["uv_peak"]) == (11, "EXTR", f"{(NOW14.hour + 4) % 24:02d}h")
    # without the 3 h-old reading there is no tendency; without pressure, no keys
    assert "pressure_trend" not in Q.pressure_now([{"ts": t, "pressure_hpa": 1012.2}], NOW14)
    assert Q.pressure_now([], NOW14) == {} and Q.uv_peak(None, NOW14, TZ) == {}


def test_weather_now_day_and_night():
    t = int(NOW14.timestamp()) // 3600 * 3600
    w = {"hourly": {t: {"temp": 26.6, "code": 1, "rh": 78.4, "uv": 8.6}},
         "daily": [{"date": "2026-12-15", "tmin": 21.4, "tmax": 30.2}]}
    lat, lon = SPOTS["morro-do-maluf"]["lat"], SPOTS["morro-do-maluf"]["lon"]
    assert Q.weather_now(w, NOW14, lat, lon, TZ) == {
        "temp_c": 27, "temp_min_c": 21, "temp_max_c": 30, "humidity_pct": 78,
        "uv_index": 9, "uv_label": "M.ALTO", "condition": "SOL", "desc": "POUCAS NUVENS",
        "sunrise": "05:11", "sunset": "18:48", "uv_max": 9, "uv_max_label": "M.ALTO", "uv_peak": "07h"}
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
    # cold-front day: a short SSE sea; 1.2 m before the short-period loss, Surfline 0.3-0.6 m
    # (7 s since the MFWAM mean swell period is scaled x1.25 to a peak period, 22/12/2026)
    assert d["surf_max"] == 0.7 and d["period"] == 7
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


D8 = 7 * 24  # hour index of day 8 (Tue 22/12) 07h, from the Tue 15/12 07h start


def test_alert_peak_in_the_trend_week_and_summary():
    start = NOW14.replace(minute=0)
    peak = dict(BIG, surf_min=1.2, surf_max=1.7, period=13.0, score=6.8)
    over = {D8 + i: BIG for i in range(26, 42)} | {D8 + 32: peak}  # Wed 23/12 15h
    a = Q.swell_alert(hours_from(start, 24 * 14, over), TZ, NOW14, -23.997, -46.256)
    assert a["date_label"] == "Qua 23/12" and a["days_away"] == 8 and not a["active"]
    assert (a["h_min"], a["h_max"], a["period"], a["direction_cardinal"]) == (1.2, 1.7, 13, "S")
    assert a["summary"] == "Qua 23/12 • 1.2-1.7m 13s S (BOM)"
    assert a["confidence"] == "BAIXA"  # 8 days ahead: a trend, never more than BAIXA


def test_no_alert_for_swells_peaking_in_the_first_7_days():
    start = NOW14.replace(minute=0)
    for first, last in ((50, 66), (0, 20), (6 * 24, 6 * 24 + 10)):  # Thu 17, now, day 7 (Mon 21)
        hs = hours_from(start, 24 * 14, {i: BIG for i in range(first, last)})
        assert Q.swell_alerts(hs, TZ, NOW14) == [] and Q.swell_alert(hs, TZ, NOW14) is None


def test_alert_lasts_until_the_end_of_day_8():
    start = NOW14.replace(minute=0)
    over = {D8 + i: BIG for i in range(2, 8)}  # Tue 22/12, day 8
    assert Q.swell_alert(hours_from(start, 24 * 14, over), TZ, NOW14)["days_away"] == 7
    tomorrow = NOW14 + timedelta(days=1)       # the same swell is now on day 7: no more alert
    assert Q.swell_alert(hours_from(start, 24 * 14, over), TZ, tomorrow) is None


def test_week1_swell_is_ignored_and_every_trend_swell_is_alerted():
    start = NOW14.replace(minute=0)
    over = ({i: BIG for i in range(50, 66)}                       # Thu 17 (day 3): not alerted
            | {D8 + i: BIG for i in range(2, 8)}                   # Tue 22 (day 8)
            | {D8 + i: BIG for i in range(24 * 4 + 2, 24 * 4 + 8)})  # Sat 26 (day 12)
    alerts = Q.swell_alerts(hours_from(start, 24 * 14, over), TZ, NOW14)
    assert [a["date_label"] for a in alerts] == ["Ter 22/12", "Sáb 26/12"]
    assert Q.swell_alert(hours_from(start, 24 * 14, over), TZ, NOW14) == alerts[0]


def test_alert_prefers_daylight_peak():
    start = NOW14.replace(minute=0)
    night = dict(BIG, score=7.5)   # Wed 23/12 01h: biggest but dark
    over = {D8 + i: BIG for i in range(18, 37)} | {D8 + 18: night}
    a = Q.swell_alert(hours_from(start, 24 * 14, over), TZ, NOW14, -23.997, -46.256)
    assert datetime.fromtimestamp(a["ts"], ZONE).hour in range(5, 19) and a["score"] == 6.2


def test_alert_period_gate_and_score_path():
    start = NOW14.replace(minute=0)
    chop = {D8 + i: dict(BIG, period=6.0) for i in range(2, 12)}
    assert Q.swell_alert(hours_from(start, 24 * 14, chop), TZ, NOW14) is None
    good = {D8 + i: dict(BIG, period=6.0, surf_max=0.9, score=6.6) for i in range(2, 5)}
    assert Q.swell_alert(hours_from(start, 24 * 14, good), TZ, NOW14)["score"] == 6.6


@pytest.mark.parametrize("days,conf,expected", [(2, "ALTA", "ALTA"), (5, "ALTA", "MEDIA"),
                                                (8, "ALTA", "BAIXA"), (5, None, "MEDIA"), (5, "BAIXA", "BAIXA")])
def test_alert_confidence_capped_by_lead_time(days, conf, expected):
    assert Q._lead_cap(conf, days) == expected
