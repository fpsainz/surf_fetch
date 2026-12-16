import math
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from surf import model

TZ = "America/Sao_Paulo"


@pytest.mark.parametrize("deg,card", [(0, "N"), (359, "N"), (11, "N"), (12, "NNE"), (90, "L"),
                                      (180, "S"), (225, "SO"), (270, "O"), (315, "NO"), (-45, "NO")])
def test_cardinal(deg, card):
    assert model.cardinal(deg) == card


def test_cardinal_none():
    assert model.cardinal(None) is None


@pytest.mark.parametrize("wind,facing,exp", [
    (165, 165, "Onshore"), (130, 165, "Onshore"), (345, 165, "Offshore"),
    (20, 165, "Offshore"), (255, 165, "Cross-shore"), (75, 165, "Cross-shore"),
    (10, 350, "Onshore"), (170, 350, "Offshore"),  # wrap-around
    (None, 165, None), (100, None, None),
])
def test_wind_type(wind, facing, exp):
    assert model.wind_type(wind, facing) == exp


def test_block_start():
    z = ZoneInfo(TZ)
    assert model.block_start(datetime(2026, 12, 14, 16, 28, tzinfo=z)).hour == 15
    assert model.block_start(datetime(2026, 12, 14, 0, 5, tzinfo=z)).hour == 0


def test_circular_mean_wraps():
    assert model.circular_mean([350, 10]) == pytest.approx(0, abs=1e-6) or \
        model.circular_mean([350, 10]) == pytest.approx(360, abs=1e-6)
    assert model.circular_mean([]) is None


def test_tide_extremes_sine():
    period = 12.42 * 3600
    ts = [i * 3600 for i in range(49)]
    h = [math.sin(2 * math.pi * t / period) for t in ts]
    ex = model.tide_extremes(ts, h)
    types = [e["type"] for e in ex]
    assert len(types) == 8  # turns every 6.21 h starting at 3.1 h -> 8 in 48 h
    assert types[0] == "HIGH" and all(a != b for a, b in zip(types, types[1:]))
    assert ex[0]["ts"] == pytest.approx(period / 4, abs=300)  # within 5 min
    assert ex[0]["h"] == pytest.approx(1.0, abs=0.01)


def test_tide_extremes_filters_plateau_ripple():
    # Real Open-Meteo shape that produced two consecutive highs
    h = [-0.27, -0.07, 0.06, 0.11, 0.11, 0.12, 0.11, 0.06, -0.04, -0.16, -0.23, -0.17]
    ex = model.tide_extremes([i * 3600 for i in range(len(h))], h)
    assert [e["type"] for e in ex] == ["HIGH", "LOW"]
    assert ex[0]["h"] == pytest.approx(0.12, abs=0.01)


def test_build_output_trims_and_formats():
    z = ZoneInfo(TZ)
    now = datetime(2026, 12, 14, 16, 28, tzinfo=z)
    t15 = int(datetime(2026, 12, 14, 15, tzinfo=z).timestamp())
    blocks = [{"ts": t15 + i * 10800, "h_min": 0.94, "h_max": 1.26, "period": 9.6,
               "swell_dir": 172.4, "wind_kt": 7.5, "wind_dir": 345, "wind_type": "Offshore"}
              for i in range(-2, 10)]
    tides = [{"ts": int(now.timestamp()) + i * 6 * 3600, "type": "HIGH" if i % 2 else "LOW", "h": 0.5}
             for i in range(-1, 8)]
    out = model.build_output(spot="X", source="s", blocks=blocks, tides=tides, tz=TZ, now=now)
    assert [b["time"] for b in out["blocks"]] == ["15:00", "18:00", "21:00", "00:00"]
    b = out["blocks"][0]
    assert (b["h_min"], b["h_max"], b["period"], b["swell_card"], b["wind_kt"]) == (0.9, 1.3, 10, "S", 8)
    assert len(out["tides"]) == 4 and out["tides"][0]["type"] in ("CHEIA", "SECA")
    assert all(t["ts"] >= now.timestamp() for t in out["tides"])
    assert out["updated"].startswith("2026-12-14T16:28:00-03:00")


def test_tide_extremes_short_series_is_empty():
    assert model.tide_extremes([], []) == []
    assert model.tide_extremes([0, 3600], [1.0, 1.2]) == []
