"""Sunrise/sunset vs the `astral` library (independent NOAA implementation),
reference values computed for Quebra-Mar (-23.972, -46.351), local time UTC-3."""
from datetime import date, datetime
from zoneinfo import ZoneInfo

import pytest

from surf import quality, sun
from tests.helpers import NOW, SPOTS, TZ

Z = ZoneInfo(TZ)
LAT, LON = -23.972, -46.351
ASTRAL = [  # date, sunrise, sunset (astral 3.2)
    (date(2026, 12, 15), "05:12:31", "18:48:44"),
    (date(2026, 6, 21), "06:47:50", "17:26:40"),
    (date(2026, 3, 20), "06:09:15", "18:15:58"),
    (date(2026, 9, 22), "05:55:10", "18:01:22"),
]


@pytest.mark.parametrize("d,rise,sset", ASTRAL)
def test_sun_times_match_astral(d, rise, sset):
    r, s = sun.sun_times(d, LAT, LON)

    def mins(dt, hhmmss):
        ref = datetime.combine(d, datetime.strptime(hhmmss, "%H:%M:%S").time(), Z)
        return abs((dt - ref).total_seconds()) / 60
    assert mins(r, rise) < 1.5 and mins(s, sset) < 1.5


def test_daylight_margin():
    r, s = sun.sun_times(date(2026, 12, 15), LAT, LON)
    a, b = sun.daylight(date(2026, 12, 15), LAT, LON)
    assert (r - a).total_seconds() == (b - s).total_seconds() == 20 * 60


def test_polar_returns_none():
    assert sun.sun_times(date(2026, 6, 21), 80.0, 0.0) is None


def test_daylight_hours_follow_season():
    def hours(d):
        return [h for h in range(24)
                if quality.is_daylight_hour(datetime(d.year, d.month, d.day, h, tzinfo=Z).timestamp(), Z, LAT, LON)]
    summer, winter = hours(date(2026, 12, 15)), hours(date(2026, 6, 21))
    assert summer[0] == 5 and summer[-1] == 18      # 04:52 .. 19:08 of light
    assert winter[0] == 6 and winter[-1] == 17      # 06:27 .. 17:46
    assert quality.is_daylight_hour(NOW.replace(hour=5).timestamp(), Z, None, None) is False  # fallback 6-18


def test_best_window_can_start_at_dawn_in_summer():
    day = NOW.date()
    hs = [{"ts": int(datetime(day.year, day.month, day.day, h, tzinfo=Z).timestamp()),
           "score": 8.0 if h == 5 else 2.0, "period": 10, "swell_dir": 180, "wind_kt": 3,
           "wind_type": "Offshore", "tide_trend": "RISING"} for h in range(24)]
    assert quality.best_window(hs, day, TZ, lat=LAT, lon=LON)["window"].startswith("05h")
    assert not quality.best_window(hs, day, TZ)["window"].startswith("05h")  # fixed 6-18 fallback


def test_profile_carries_coordinates():
    p = quality.profile_from_cfg(SPOTS["morro-do-maluf"])
    assert (p.lat, p.lon) == (-23.997, -46.256)
