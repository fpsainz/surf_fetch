"""Astronomical tide prediction for the Port of Santos by harmonic synthesis.

    h(t) = Z0 + sum_i f_i * H_i * cos(V_i(t) + u_i(t) - G_i)  [+ meteorological anomaly]

Constants: tide gauge "Torre Grande" (Porto de Santos, BNDO 50225), semi-amplitudes
and phases from the FEMAR catalogue of Brazilian tide stations (2017), as reproduced
in Prats, R. C. (2017), USP thesis, Tabela 5.1. FEMAR phases are referred to local
time (UTC-3); converted to Greenwich here as G = g + 3h * speed. The conversion was
cross-checked against the whole-year 1980 Greenwich analysis by Harari & Camargo
(1995) quoted in Schettini et al. (2019, Braz. J. Oceanogr. 67:e19265, Table 3):
M2 175 vs 173, S2 181 vs 179, K1 188 vs 187, O1 123 vs 124 degrees.

M4 (2 cm, G=158) is the Harari & Camargo 1980 value from the same table. MS4 was
requested but no published value was found for Santos; it is omitted (amplitude
is a few cm at most).

Z0 = 0.77 m: mean level of Torre Grande above the DHN chart datum, from nautical
chart DHN 1701 as stated in the IO-USP 2026-2027 tide tables (override per spot
with `tide_z0_m`).

Validation against the OFFICIAL DHN table for Porto de Santos (Praticagem station,
21-22 Jul 2026, reproduced in the SP Pilots/CHM bulletin of 21 Jul 2026): main
high/low waters within -44..+6 min and +-5 cm. The neap "double tide" of 22 Jul
afternoon (0.82 / 0.74 / 0.84 m) is not reproduced: it needs the shallow-water
constituents of DHN's 44-constituent set. Global models (Open-Meteo, tide-forecast)
ran ~1 h EARLIER than this harmonic for Dec 2026, while DHN runs ~25 min later,
so the harmonic is the more trustworthy curve here.

Astronomy: mean longitudes (Meeus) and Foreman/T_TIDE conventions for the
equilibrium arguments; nodal factors f/u with the classical Doodson/Schureman
series in the lunar node N.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from . import model

J2000 = 946728000  # 2000-01-01T12:00:00Z


@dataclass(frozen=True)
class Constituent:
    name: str
    doodson: tuple[int, int, int, int, int, int]  # tau, s, h, p, N', p1
    semi: float                                   # extra phase, cycles
    nodal: str                                    # key into NODAL
    H: float                                      # amplitude, m
    g_local: float                                # phase, deg, local time (UTC-3)


# (name, doodson, semi, nodal, H [cm], g [deg, UTC-3]) -- FEMAR / Torre Grande
_TORRE_GRANDE = [
    ("Q1", (1, -2, 0, 1, 0, 0), -0.25, "O1", 2.5, 58),
    ("O1", (1, -1, 0, 0, 0, 0), -0.25, "O1", 11.5, 81),
    ("P1", (1, 1, -2, 0, 0, 0), -0.25, "none", 2.3, 136),
    ("K1", (1, 1, 0, 0, 0, 0), 0.25, "K1", 6.3, 143),
    ("N2", (2, -1, 0, 1, 0, 0), 0.0, "M2", 5.4, 149),
    ("M2", (2, 0, 0, 0, 0, 0), 0.0, "M2", 36.4, 88),
    ("S2", (2, 2, -2, 0, 0, 0), 0.0, "none", 22.5, 91),
    ("K2", (2, 2, 0, 0, 0, 0), 0.0, "K2", 7.4, 82),
    ("M3", (3, 0, 0, 0, 0, 0), 0.5, "M3", 4.9, 234),
]
# Harari & Camargo (1995), 1980 Capitania, Greenwich phase -> stored as local.
_M4_G_GREENWICH, _M4_H = 158.0, 2.0

SANTOS_TZ_HOURS = -3


def _speed(d) -> float:
    """Angular speed, deg/hour, from Doodson numbers."""
    rates = (14.4920521, 0.5490165, 0.0410686, 0.0046418, 0.0022064, 0.0000020)
    return sum(k * r for k, r in zip(d, rates))


def _build_santos() -> list[Constituent]:
    out = [Constituent(n, d, s, nod, H / 100, g) for n, d, s, nod, H, g in _TORRE_GRANDE]
    m4 = (4, 0, 0, 0, 0, 0)
    g_local = (_M4_G_GREENWICH + SANTOS_TZ_HOURS * _speed(m4)) % 360
    out.append(Constituent("M4", m4, 0.0, "M4", _M4_H / 100, g_local))
    return out


STATIONS = {
    "santos_harmonic": {
        "name": "Porto de Santos - Torre Grande (FEMAR)",
        "tz_hours": SANTOS_TZ_HOURS,
        "z0": 0.77,
        "constituents": _build_santos(),
    }
}


# ---------------------------------------------------------------- astronomy
def astro(ts: float) -> dict:
    """Mean longitudes (deg) at unix time ts. T in Julian centuries from J2000."""
    T = (ts - J2000) / 86400 / 36525
    s = 218.3164477 + 481267.88123421 * T      # Moon
    h = 280.46646 + 36000.76983 * T            # Sun
    p = 83.3532465 + 4069.0137287 * T          # lunar perigee
    N = 125.04452 - 1934.136261 * T            # lunar ascending node
    p1 = 282.93768 + 1.71946 * T               # solar perigee
    ut_h = (ts % 86400) / 3600
    tau = 15 * ut_h + h - s                    # mean lunar time (Foreman convention)
    return {"tau": tau, "s": s, "h": h, "p": p, "Np": -N, "p1": p1, "N": N}


def nodal(kind: str, N_deg: float) -> tuple[float, float]:
    """Nodal factor f and phase correction u (deg)."""
    N = math.radians(N_deg)
    c, s_ = math.cos, math.sin
    if kind in ("M2", "M3", "M4"):
        f = 1.0004 - 0.0373 * c(N) + 0.0002 * c(2 * N)
        u = -2.14 * s_(N)
        k = {"M2": 1, "M3": 1.5, "M4": 2}[kind]
        return f ** k, u * k
    if kind == "O1":
        return (1.0089 + 0.1871 * c(N) - 0.0147 * c(2 * N) + 0.0014 * c(3 * N),
                10.80 * s_(N) - 1.34 * s_(2 * N) + 0.19 * s_(3 * N))
    if kind == "K1":
        return (1.0060 + 0.1150 * c(N) - 0.0088 * c(2 * N) + 0.0006 * c(3 * N),
                -8.86 * s_(N) + 0.68 * s_(2 * N) - 0.07 * s_(3 * N))
    if kind == "K2":
        return (1.0241 + 0.2863 * c(N) + 0.0083 * c(2 * N) - 0.0015 * c(3 * N),
                -17.74 * s_(N) + 0.68 * s_(2 * N) - 0.04 * s_(3 * N))
    return 1.0, 0.0


def predict(ts: float, station: str = "santos_harmonic", z0: float | None = None) -> float:
    """Astronomical tide height, m above chart datum (station Z0 unless z0 given)."""
    st = STATIONS[station]
    a = astro(ts)
    args = (a["tau"], a["s"], a["h"], a["p"], a["Np"], a["p1"])
    h = st["z0"] if z0 is None else z0
    for c in st["constituents"]:
        V = sum(k * x for k, x in zip(c.doodson, args)) + 360 * c.semi
        f, u = nodal(c.nodal, a["N"])
        G = c.g_local - st["tz_hours"] * _speed(c.doodson)  # local -> Greenwich
        h += f * c.H * math.cos(math.radians(V + u - G))
    return h


def series(t0: int, t1: int, step: int = 360, anomaly=None, **kw) -> list[tuple[int, float]]:
    """Predicted heights; `anomaly(ts) -> m` adds a meteorological residual."""
    return [(t, predict(t, **kw) + (anomaly(t) if anomaly else 0.0))
            for t in range(int(t0), int(t1) + 1, step)]


def extremes(t0: int, t1: int, anomaly=None, **kw) -> list[dict]:
    """High/low waters between t0 and t1 (6-min sampling + parabolic refinement)."""
    sr = series(t0, t1, 360, anomaly=anomaly, **kw)
    return model.tide_extremes([t for t, _ in sr], [h for _, h in sr], min_range=0.05)


def hourly_anomaly(points: list[tuple[int, float]]):
    """Linear interpolation of (ts, metres) points, held flat beyond the first/last point;
    0 when empty. Repeated timestamps keep their first value (no division by zero)."""
    pts = []
    for t, v in sorted(points):
        if not pts or t != pts[-1][0]:
            pts.append((t, v))

    def f(ts):
        if not pts or ts <= pts[0][0]:
            return pts[0][1] if pts else 0.0
        if ts >= pts[-1][0]:
            return pts[-1][1]
        for (t0, a), (t1, b) in zip(pts, pts[1:]):
            if t0 <= ts <= t1:
                return a + (b - a) * (ts - t0) / (t1 - t0)
        return 0.0
    return f


def build(t0: int, t1: int, *, station: str = "santos_harmonic", z0: float | None = None,
          pressure: list[tuple[int, float]] | None = None) -> dict:
    """Harmonic tide for [t0, t1]: 30-min series + extremes, with the inverse
    barometer anomaly when hourly sea-level pressure is available. Wind setup
    is not modelled."""
    anomaly = None
    if pressure:
        anomaly = hourly_anomaly([(t, inverse_barometer(p)) for t, p in pressure if p is not None])
    return {"tide_series": series(t0, t1, 1800, anomaly=anomaly, station=station, z0=z0),
            "tides": extremes(t0, t1, anomaly=anomaly, station=station, z0=z0),
            "anomaly": anomaly is not None}


def inverse_barometer(pressure_hpa: float | None) -> float:
    """Static sea-level response to air pressure: -1 cm per hPa above 1013.25."""
    if pressure_hpa is None:
        return 0.0
    return -(pressure_hpa - 1013.25) / 100


# ------------------------------------------------------------- fitted fallback
FIT_SHIFT_MIN = 120      # search the harmonic's time shift within +-2 h ...
FIT_STEP_MIN = 6         # ... in 6-min steps
FIT_MIN_POINTS = 6       # fewer provider points than this: no fit, plain harmonic
FIT_SCALE = (0.5, 2.0)   # amplitude ratio outside this range is not trusted (a=1 instead)


def fit(points: list[tuple[int, float]], station: str = "santos_harmonic") -> dict | None:
    """Harmonic of `station` fitted to a spot's own tide points (recent and future hours of
    the provider): h(t) ~ a * H(t + dt) + b, with dt on a 6-min grid within +-2 h and a, b
    by least squares; the (dt, a, b) of minimum squared error wins. None if there are
    too few points (or they span < 6 h) to fit anything."""
    pts = sorted((int(t), float(h)) for t, h in points if h is not None)
    if len(pts) < FIT_MIN_POINTS or pts[-1][0] - pts[0][0] < 6 * 3600:
        return None
    ys = [h for _, h in pts]
    best = None
    for dt in range(-FIT_SHIFT_MIN * 60, FIT_SHIFT_MIN * 60 + 1, FIT_STEP_MIN * 60):
        xs = [predict(t + dt, station, z0=0.0) for t, _ in pts]
        n = len(xs)
        mx, my = sum(xs) / n, sum(ys) / n
        sxx = sum((x - mx) ** 2 for x in xs)
        a = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx if sxx else 1.0
        if not FIT_SCALE[0] <= a <= FIT_SCALE[1]:
            a = 1.0
        b = my - a * mx
        sse = sum((a * x + b - y) ** 2 for x, y in zip(xs, ys))
        if best is None or sse < best["sse"]:
            best = {"dt": dt, "a": a, "b": b, "sse": sse}
    best["rmse_m"] = math.sqrt(best["sse"] / len(pts))
    best["n"] = len(pts)
    return best


def build_fitted(t0: int, t1: int, params: dict, station: str = "santos_harmonic") -> dict:
    """Series (30 min) and extremes of a * H(t + dt) + b over [t0, t1]."""
    f = lambda t: params["a"] * predict(t + params["dt"], station, z0=0.0) + params["b"]  # noqa: E731
    fine = [(t, f(t)) for t in range(int(t0), int(t1) + 1, 360)]
    return {"tide_series": [(t, f(t)) for t in range(int(t0), int(t1) + 1, 1800)],
            "tides": model.tide_extremes([t for t, _ in fine], [h for _, h in fine], min_range=0.05)}
