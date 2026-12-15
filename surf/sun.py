"""Sunrise / sunset (the "sunrise equation", NOAA-style; ~1 min accuracy at SP latitudes).

Used by quality.best_window so the surf window follows real daylight instead of a
fixed 06h-18h (Santos: ~05:10-18:45 in December, ~06:45-17:30 in June).
"""
from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

ZENITH_OFFICIAL = 90.833  # refraction + solar radius
CIVIL_MARGIN_MIN = 20     # surfable light before sunrise / after sunset


def _jd(d: date) -> float:
    """Julian day at 12:00 UTC of a calendar date."""
    return datetime(d.year, d.month, d.day, 12, tzinfo=timezone.utc).timestamp() / 86400 + 2440587.5


def _from_jd(jd: float) -> datetime:
    return datetime.fromtimestamp((jd - 2440587.5) * 86400, timezone.utc)


def sun_times(d: date, lat: float, lon: float, zenith: float = ZENITH_OFFICIAL) -> tuple[datetime, datetime] | None:
    """(sunrise, sunset) as aware UTC datetimes for the local date d; None in polar day/night.

    lon is east-positive (Santos is about -46.3).
    """
    n = round(_jd(d) - 2451545.0 + 0.0008)
    j_star = n - lon / 360
    M = (357.5291 + 0.98560028 * j_star) % 360
    Mr = math.radians(M)
    C = 1.9148 * math.sin(Mr) + 0.0200 * math.sin(2 * Mr) + 0.0003 * math.sin(3 * Mr)
    lam = math.radians((M + C + 180 + 102.9372) % 360)
    j_transit = 2451545.0 + j_star + 0.0053 * math.sin(Mr) - 0.0069 * math.sin(2 * lam)
    sin_d = math.sin(lam) * math.sin(math.radians(23.4397))
    cos_d = math.cos(math.asin(sin_d))
    phi = math.radians(lat)
    cos_w = (math.cos(math.radians(zenith)) - math.sin(phi) * sin_d) / (math.cos(phi) * cos_d)
    if not -1 <= cos_w <= 1:
        return None
    w = math.degrees(math.acos(cos_w)) / 360
    return _from_jd(j_transit - w), _from_jd(j_transit + w)


def daylight(d: date, lat: float, lon: float, margin_min: float = CIVIL_MARGIN_MIN) -> tuple[datetime, datetime] | None:
    """Surfable light: sunrise - margin .. sunset + margin (UTC)."""
    st = sun_times(d, lat, lon)
    if not st:
        return None
    m = timedelta(minutes=margin_min)
    return st[0] - m, st[1] + m
