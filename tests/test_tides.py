"""Harmonic Santos tide vs the OFFICIAL DHN prediction.

Reference: "Previsão DHN-CHM para o Porto de Santos" (Tábua [DHN] column, station
Praticagem) in the SP Pilots / CHM bulletin of 21 Jul 2026. Times UTC-3, metres
above chart datum.
"""
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from surf import tides

Z = ZoneInfo("America/Sao_Paulo")
DHN_MAIN = [  # (local time, type, height) - main semidiurnal turns
    ("2026-07-21 06:46", "HIGH", 1.08),
    ("2026-07-21 12:55", "LOW", 0.61),
    ("2026-07-21 18:51", "HIGH", 0.83),
    ("2026-07-22 02:51", "LOW", 0.52),
    ("2026-07-22 08:02", "HIGH", 1.02),
    ("2026-07-22 13:25", "LOW", 0.73),
]


def ts(s):
    return int(datetime.strptime(s, "%Y-%m-%d %H:%M").replace(tzinfo=Z).timestamp())


@pytest.fixture(scope="module")
def predicted():
    t0, t1 = ts("2026-07-21 00:00"), ts("2026-07-22 18:00")
    return tides.extremes(t0, t1)


@pytest.mark.parametrize("when,kind,h", DHN_MAIN)
def test_matches_dhn_table(predicted, when, kind, h):
    ref = ts(when)
    m = min((e for e in predicted if e["type"] == kind), key=lambda e: abs(e["ts"] - ref))
    assert abs(m["ts"] - ref) <= 50 * 60, f"{when}: off by {(m['ts'] - ref) / 60:+.0f} min"
    assert m["h"] == pytest.approx(h, abs=0.08)


def test_constituents_and_z0():
    st = tides.STATIONS["santos_harmonic"]
    names = [c.name for c in st["constituents"]]
    assert names == ["Q1", "O1", "P1", "K1", "N2", "M2", "S2", "K2", "M3", "M4"]
    assert st["z0"] == 0.77
    m2 = next(c for c in st["constituents"] if c.name == "M2")
    assert tides._speed(m2.doodson) == pytest.approx(28.9841042, abs=1e-6)
    assert (m2.H, m2.g_local) == (0.364, 88)


@pytest.mark.parametrize("iso,elong", [("2026-12-09T06:00", 0), ("2026-12-24T00:00", 180)])
def test_astronomy_moon_phase(iso, elong):
    a = tides.astro(datetime.fromisoformat(iso).replace(tzinfo=timezone.utc).timestamp())
    d = (a["s"] - a["h"] - elong) % 360
    assert min(d, 360 - d) < 5


def test_nodal_factors_bounded():
    for N in range(0, 360, 30):
        for k in ("M2", "O1", "K1", "K2"):
            f, u = tides.nodal(k, N)
            assert 0.7 < f < 1.4 and abs(u) < 20


def test_spring_range_bigger_than_neap():
    def rng(day):
        ex = tides.extremes(ts(f"{day} 00:00"), ts(f"{day} 23:59"))
        hs = [e["h"] for e in ex]
        return max(hs) - min(hs)
    assert rng("2026-12-10") > rng("2026-12-17") + 0.2  # new moon 9 Dec, quarter 17 Dec


def test_inverse_barometer_and_build():
    assert tides.inverse_barometer(1003.25) == pytest.approx(0.10)
    assert tides.inverse_barometer(None) == 0.0
    t0, t1 = ts("2026-12-14 00:00"), ts("2026-12-14 12:00")
    plain = tides.build(t0, t1)
    low_p = tides.build(t0, t1, pressure=[(t0, 1003.25), (t1, 1003.25)])
    assert plain["anomaly"] is False and low_p["anomaly"] is True
    assert [h for _, h in low_p["tide_series"]] == pytest.approx([h + 0.10 for _, h in plain["tide_series"]])
    assert plain["tide_series"][1][0] - plain["tide_series"][0][0] == 1800


def test_fit_recovers_shift_scale_and_level():
    from surf import tides as T
    t0 = 1797300000
    pts = [(t0 + h * 3600, 0.8 * T.predict(t0 + h * 3600 + 40 * 60, z0=0.0) + 0.55) for h in range(48)]
    p = T.fit(pts)
    assert abs(p["dt"] - 40 * 60) <= 3 * 60 and abs(p["a"] - 0.8) < 0.01 and abs(p["b"] - 0.55) < 0.01
    assert p["rmse_m"] < 0.005
    tb = T.build_fitted(t0, t0 + 24 * 3600, p)
    assert len(tb["tides"]) >= 3  # ~4 high/low waters a day


def test_fit_needs_enough_points():
    from surf import tides as T
    assert T.fit([]) is None
    assert T.fit([(0, 1.0), (3600, 1.1), (7200, 1.2)]) is None


def test_pipeline_falls_back_to_fitted_harmonic_when_provider_has_no_extremes():
    import surf_fetch as SF
    from surf import tides as T
    t0 = 1797300000
    hours = [{"ts": t0 + h * 3600} for h in range(72)]
    pts = [(t0 + h * 3600, 0.9 * T.predict(t0 + h * 3600 - 30 * 60, z0=0.0) + 0.7) for h in range(0, 72, 6)]
    res = {"source": "open-meteo", "hours": hours, "tide_series": pts, "tides": []}
    assert SF.apply_tide_model({}, res) == "HARM_SANTOS_AJUSTE"
    assert len(res["tides"]) >= 8 and len(res["tide_series"]) > len(pts)
    res = {"source": "open-meteo", "hours": hours, "tide_series": [], "tides": []}
    assert SF.apply_tide_model({}, res) == "HARM_SANTOS"
    ok = {"source": "open-meteo", "hours": hours, "tide_series": pts,
          "tides": [{"ts": t0 + 6 * 3600, "type": "HIGH", "h": 1.2}, {"ts": t0 + 12 * 3600, "type": "LOW", "h": 0.3}]}
    assert SF.apply_tide_model({}, ok) == "OPEN_METEO" and len(ok["tides"]) == 2  # provider kept


def test_hourly_anomaly_repeated_timestamp_and_edges():
    from surf.tides import hourly_anomaly
    f = hourly_anomaly([(0, 0.1), (3600, 0.3), (3600, 0.9), (7200, 0.5)])
    assert f(3600) == pytest.approx(0.3)          # repeated ts: first value, no ZeroDivisionError
    assert f(1800) == pytest.approx(0.2)
    assert f(-10) == pytest.approx(0.1) and f(99999) == pytest.approx(0.5)  # held flat outside
    assert hourly_anomaly([])(123) == 0.0
