import math
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from surf import quality as Q
from tests.helpers import NOW, SPOTS, TZ, om_result

QM = Q.profile_from_cfg(SPOTS["quebra-mar"])
ML = Q.profile_from_cfg(SPOTS["morro-do-maluf"])
Z = ZoneInfo(TZ)


# ------------------------------------------------------ directional attenuation
@pytest.mark.parametrize("deg,f", [(180, 0.85), (170, 0.85), (225, 0.85), (169, 0.60), (130, 0.60),
                                   (169.4, 0.60), (169.6, 0.85), (100, 0.35), (70, 0.35),
                                   (69, 0.25), (226, 0.25), (300, 0.25), (None, 0.25)])
def test_quebra_mar_sectors(deg, f):
    assert QM.attenuation(deg) == f


@pytest.mark.parametrize("deg,f", [(150, 0.85), (196, 0.65), (230, 0.65), (100, 0.50), (40, 0.30)])
def test_maluf_sectors(deg, f):
    assert ML.attenuation(deg) == f


def test_sector_wraps_through_north():
    p = Q.Profile(sectors=[(340, 20, 0.9)], default_factor=0.1)
    assert (p.attenuation(350), p.attenuation(5), p.attenuation(30)) == (0.9, 0.9, 0.1)


def test_legacy_swell_attenuation_still_works():
    p = Q.profile_from_cfg({"swell_attenuation": 0.6})
    assert p.attenuation(180) == p.attenuation(90) == 0.6
    assert Q.profile_from_cfg({}).attenuation(180) == 1.0


# -------------------------------------------------------- spectral combination
@pytest.mark.parametrize("t,f", [(None, 1.0), (8, 1.0), (10, 1.0), (14, 1.12), (16, 1.18)])
def test_shoaling(t, f):
    assert Q.shoaling(t) == pytest.approx(f)


def test_effective_swell_applies_direction_and_shoaling():
    assert Q.effective_swell({"h": 1.0, "p": 14, "d": 180}, QM) == pytest.approx(0.85 * 1.12)
    assert Q.effective_swell({"h": 1.0, "p": 8, "d": 100}, QM) == pytest.approx(0.35 * Q.period_factor(8))
    assert Q.effective_swell(None, QM) == 0.0


@pytest.mark.parametrize("t,f", [(None, 1.0), (3, 0.45), (5, 0.45), (6, 0.507), (7, 0.644), (8, 0.806),
                                 (9, 0.943), (10, 1.0), (14, 1.0)])
def test_period_factor_attenuates_short_period(t, f):
    assert Q.period_factor(t) == pytest.approx(f, abs=1e-3)


def test_short_period_sea_does_not_inflate_the_break():
    # Maluf, Thu 17/12 12h (real data): 6.5 s SSE "swell" 0.87 m + 3.5 s wind sea 0.6 m.
    # Surfline 0.3-0.6 m, Waves 0.4-0.5 m; the engine gave 1.2 m before the period loss.
    ml = Q.profile_from_cfg(SPOTS["morro-do-maluf"])
    hour = {"ts": 0, "swells": [{"h": 0.87, "p": 6.5, "d": 169}, {"h": 0.16, "p": 3.4, "d": 90}],
            "wind_wave": {"h": 0.6, "p": 3.5, "d": 155}, "wind_kt": 5.5, "wind_dir": 160}
    e = Q.evaluate_hour(hour, ml, [])
    assert 0.35 <= e["surf_min"] and e["surf_max"] <= 0.6
    # organized swell keeps its size and the full set spread
    big = Q.evaluate_hour({"ts": 0, "swells": [{"h": 1.2, "p": 12, "d": 170}], "wind_wave": None,
                           "wind_kt": 3, "wind_dir": 330}, ml, [])
    assert big["h_eff"] == pytest.approx(1.2 * 0.85 * Q.shoaling(12))
    assert big["surf_max"] == pytest.approx(big["h_eff"] * Q.SURF_RANGE[1])


def test_wind_wave_contribution_scales_with_period():
    assert Q.combine(0.6, 0.8, 0.5, 10) == pytest.approx(1.0 + 0.15)
    assert Q.combine(0.6, 0.8, 0.5, 4) == pytest.approx(1.0 + 0.15 * 0.45)


def test_combine_quadratic_plus_wind_wave():
    assert Q.combine(0.6, 0.8, 0.5) == pytest.approx(1.0 + 0.15)
    assert Q.combine(0.6, 0.0, None) == pytest.approx(0.6)


def test_dominant_swell_is_by_energy_at_spot_not_model_label():
    # taller short-period ESE (blocked in Santos) vs smaller long-period S (open)
    ese = {"h": 0.86, "p": 4.2, "d": 119}
    s = {"h": 0.66, "p": 8.0, "d": 172}
    ranked = Q.rank_swells([ese, s], QM)
    assert ranked[0][0] is s


# ------------------------------------------------------------------ energy
def test_energy_and_labels():
    assert Q.energy_kj(1.0, 10) == pytest.approx(4.9)
    assert Q.energy_kj(1.0, None) == 0.0
    assert [Q.power_label(e) for e in (0.5, 1.99, 2.0, 7.9, 8.0, 19.9, 20.0, 80)] == \
        ["FRACA", "FRACA", "MÉDIA", "MÉDIA", "FORTE", "FORTE", "PESADA", "PESADA"]


@pytest.mark.parametrize("s,r", [(0, "FLAT"), (1.9, "FLAT"), (2.0, "RUIM"), (3.9, "RUIM"),
                                 (3.96, "REGULAR"), (5.9, "REGULAR"), (6.0, "BOM"),
                                 (7.9, "BOM"), (8.0, "CLÁSSICO"), (10, "CLÁSSICO")])
def test_rating_labels(s, r):
    assert Q.rating(s) == r


# ------------------------------------------------------------- cleanliness
def clean(**kw):
    base = dict(dom_raw_h=1.0, wind_wave_h=0.0, h1e=0.8, h2e=0.0, d1=180, d2=None,
                wind_kt=0, gust_kt=0, wind_type=None)
    return Q.cleanliness(**{**base, **kw})


def test_clean_baseline_and_offshore_bonus():
    assert clean() == 90
    assert clean(wind_type="Offshore", wind_kt=6) == 100
    assert clean(wind_type="Offshore", wind_kt=16) == 100
    assert clean(wind_type="Offshore", wind_kt=20) == 90 - 12


def test_chop_penalty():
    assert clean(wind_wave_h=0.3) == 90           # ratio 0.3: tolerated
    assert clean(wind_wave_h=1.0) == 50           # ratio 1.0: full -40
    assert clean(wind_wave_h=0.65) == 70          # half way


def test_crossed_sea_penalty():
    assert clean(h2e=0.8, d2=90) == 90 - 25       # equal trains 90 deg apart
    assert clean(h2e=0.4, d2=90) == 90 - 12       # half as big: half penalty
    assert clean(h2e=0.8, d2=150) == 90           # 30 deg apart: same window
    assert clean(h2e=0.3, d2=90) == 90            # secondary too small


def test_onshore_and_gust_penalties():
    assert clean(wind_type="Onshore", wind_kt=5) == 80
    assert clean(wind_type="Onshore", wind_kt=15) == 90 - 51
    assert clean(wind_type="Onshore", wind_kt=30) == 30  # capped at -60
    assert clean(wind_type="Offshore", wind_kt=10, gust_kt=25) == 100 - 25
    assert clean(wind_type="Cross-shore", wind_kt=13) == 70


# ------------------------------------------------------------------ tides
SERIES = [(i * 3600, 0.6 + 0.5 * math.sin(2 * math.pi * i / 12.42)) for i in range(30)]


def test_tide_interpolation_and_trend():
    assert Q.tide_at(1800, [(0, 0.0), (3600, 1.0)]) == pytest.approx(0.5)
    assert Q.tide_at(-1, SERIES) is None
    assert Q.tide_trend(3600, SERIES) == "RISING"
    assert Q.tide_trend(6 * 3600, SERIES) == "FALLING"
    peak = 12.42 / 4 * 3600
    assert Q.tide_trend(peak, SERIES) == "SLACK"


def test_tide_suitability_window():
    ideal = {"min_m": 0.2, "max_m": 1.0, "preferred_trend": "RISING"}
    assert Q.tide_suitability(0.5, "RISING", ideal) == 1.0
    assert Q.tide_suitability(0.5, "FALLING", ideal) == pytest.approx(0.8)
    assert Q.tide_suitability(0.5, "SLACK", ideal) == pytest.approx(0.9)
    assert Q.tide_suitability(1.25, "RISING", ideal) == pytest.approx(0.5)  # 25 cm too full
    assert Q.tide_suitability(1.6, "RISING", ideal) == 0.0
    assert Q.tide_suitability(0.5, "FALLING", {**ideal, "preferred_trend": "ANY"}) == 1.0
    assert Q.tide_suitability(None, None, ideal) == 0.7


# ------------------------------------------------------------------ score
def test_sub_min_capped_even_if_perfect():
    s = Q.final_score(h=0.35, period=16, energy=50, clean=100, tide_s=1.0, min_s=0.4)
    assert s <= 2.5 and Q.rating(s) in ("FLAT", "RUIM")


def test_flat_by_height_whatever_the_wind_and_tide():
    # Abaixo de metade do mínimo surfável é FLAT, mesmo com terral, maré ideal e período longo.
    for h in (0.0, 0.05, 0.1, 0.19):
        s = Q.final_score(h=h, period=13, energy=Q.energy_kj(h, 13), clean=100, tide_s=1.0, min_s=0.4)
        assert Q.rating(s) == "FLAT", (h, s)
    # A nota cresce com a altura (5 cm < 15 cm) e a metade do mínimo já sai do FLAT.
    lo, hi = (Q.final_score(h=h, period=13, energy=Q.energy_kj(h, 13), clean=100, tide_s=1.0, min_s=0.4)
              for h in (0.05, 0.15))
    assert lo < hi
    s = Q.final_score(h=0.2, period=13, energy=Q.energy_kj(0.2, 13), clean=100, tide_s=1.0, min_s=0.4)
    assert Q.rating(s) == "RUIM"


def test_classic_day():
    s = Q.final_score(h=1.4, period=12, energy=Q.energy_kj(1.4, 12), clean=100, tide_s=1.0, min_s=0.4)
    assert s >= 8 and Q.rating(s) == "CLÁSSICO"


def test_messy_onshore_is_bad():
    c = clean(wind_type="Onshore", wind_kt=15, wind_wave_h=0.8)
    s = Q.final_score(h=1.0, period=6, energy=Q.energy_kj(1.0, 6), clean=c, tide_s=0.7, min_s=0.4)
    assert s < 4


def test_cleanliness_moves_score():
    kw = dict(h=0.9, period=9, energy=3.6, tide_s=1.0, min_s=0.4)
    assert Q.final_score(clean=100, **kw) > Q.final_score(clean=40, **kw) + 2


def hour(ts, **kw):
    return {"ts": ts, "swells": [{"h": 1.0, "p": 12, "d": 180}], "wind_wave": {"h": 0.1},
            "wind_kt": 6, "wind_dir": 10, "gust_kt": 9, **kw}


def test_evaluate_hour_open_meteo_path():
    e = Q.evaluate_hour(hour(0), QM, [(0, 0.5), (7200, 0.8)])
    h = 0.85 * 1.06 + 0.3 * 0.1
    assert e["h_eff"] == pytest.approx(h)
    assert (e["surf_min"], e["surf_max"]) == pytest.approx((0.8 * h, 1.2 * h))
    assert e["wind_type"] == "Offshore"  # N wind on a S-facing beach
    assert e["tide_trend"] == "RISING" and e["cleanliness"] == 100
    assert e["rating"] in ("BOM", "CLÁSSICO")


def test_evaluate_hour_surfline_override():
    e = Q.evaluate_hour(hour(0, surf_min=0.6, surf_max=1.0, wind_type="Onshore"), QM, [])
    assert (e["surf_min"], e["surf_max"], e["h_eff"]) == (0.6, 1.0, pytest.approx(0.8))
    assert e["wind_type"] == "Onshore"


# ------------------------------------------------------------ best windows
def day_hours(scores: dict[int, float], day=NOW.date()):
    out = []
    for hr in range(24):
        ts = int(datetime(day.year, day.month, day.day, hr, tzinfo=Z).timestamp())
        out.append({"ts": ts, "score": scores.get(hr, 1.0), "period": 13, "swell_dir": 180,
                    "wind_kt": 6, "wind_type": "Offshore", "tide_trend": "RISING"})
    return out


def test_best_window_finds_contiguous_peak():
    hs = day_hours({7: 6.5, 8: 7.0, 9: 7.2, 10: 4.0, 20: 9.9})  # 20h is night: ignored
    w = Q.best_window(hs, NOW.date(), TZ)
    assert w["window"] == "07h-10h"
    assert w["score"] == pytest.approx(6.9)
    assert w["rating"] == "BOM"
    assert w["why"] == "Swell S 13s • Terral 6kt • Maré enchendo"


def test_best_window_max_four_hours():
    hs = day_hours({h: 6.0 for h in range(6, 18)})
    w = Q.best_window(hs, NOW.date(), TZ)
    assert w["window"] == "06h-10h"


def test_best_window_respects_now_and_daylight():
    hs = day_hours({8: 9.0, 17: 5.0})
    w = Q.best_window(hs, NOW.date(), TZ, NOW.timestamp())  # 16:28: morning already gone
    assert w["window"].startswith("16h") or w["window"].startswith("17h")
    late = NOW.replace(hour=18, minute=30).timestamp()
    assert Q.best_window(hs, NOW.date(), TZ, late) is None


def test_analyze_real_fixture():
    res = om_result()
    q = Q.analyze(res, QM, TZ, NOW)
    assert len(q["hours"]) == 72 and len(q["blocks"]) == 24
    for b in q["blocks"]:
        assert 0 <= b["score"] <= 10 and 0 <= b["cleanliness"] <= 100
        assert b["h_min"] <= b["h_max"] and b["energy_kj"] >= 0
    for k in ("best_window_today", "best_window_tomorrow"):
        assert q[k] and q[k]["window"].endswith("h") and q[k]["why"]
    tom = q["best_window_tomorrow"]
    start = datetime.fromtimestamp(tom["start"], Z)
    assert start.date() == NOW.date() + timedelta(days=1)
    assert Q.is_daylight_hour(tom["start"], Z, QM.lat, QM.lon)  # first light counts: 05h (sunrise 05:11)
    assert q["tide_trend"] in ("ENCHENDO", "VAZANDO", "PARADA")


def test_maluf_more_exposed_than_santos():
    res = om_result()
    qm = Q.analyze(res, QM, TZ, NOW)["hours"]
    ml = Q.analyze(res, ML, TZ, NOW)["hours"]
    assert sum(h["h_eff"] for h in ml) > sum(h["h_eff"] for h in qm)


# --------------------------------------------------------------- confidence
def member(h1, t1, d1=180, h2=0.0, t2=6, d2=120, ww=0.0):
    return {"swells": [{"h": h1, "p": t1, "d": d1}, {"h": h2, "p": t2, "d": d2}], "wind_wave": {"h": ww}}


def conf_hour(eu, us, weu=(6, 10), wus=(6, 10)):
    return {"members": {"eu": eu, "us": us},
            "wind_members": {"eu": {"kt": weu[0], "dir": weu[1]}, "us": {"kt": wus[0], "dir": wus[1]}}}


def test_confidence_high_when_models_agree():
    h = conf_hour(member(1.0, 10), member(1.1, 11), (6, 10), (8, 20))
    assert Q.confidence(h, QM) == "ALTA"


def test_confidence_medium_on_one_divergence():
    h = conf_hour(member(1.0, 10), member(1.5, 11))  # 0.5 m apart
    assert Q.confidence(h, QM) == "MEDIA"


def test_confidence_low_when_models_diverge():
    h = conf_hour(member(1.0, 6), member(1.6, 12), (5, 10), (14, 10))  # height+period+wind
    assert Q.confidence(h, QM) == "BAIXA"


def test_confidence_low_on_offshore_onshore_flip():
    h = conf_hour(member(1.0, 10), member(1.0, 10), (8, 10), (9, 190))  # Terral vs Maral
    assert Q.confidence(h, QM) == "BAIXA"


def test_light_wind_flip_is_ignored():
    h = conf_hour(member(1.0, 10), member(1.0, 10), (3, 10), (4, 190))
    assert Q.confidence(h, QM) == "ALTA"


def test_confidence_needs_two_members():
    assert Q.confidence({"members": {"eu": member(1, 10)}}, QM) is None
    assert Q.confidence({}, QM) is None


def test_overall_confidence_rounding():
    assert Q.overall_confidence(["ALTA", "ALTA", "MEDIA", "MEDIA"]) == "MEDIA"   # 1.5 -> down
    assert Q.overall_confidence(["BAIXA", "MEDIA", "ALTA", "BAIXA"]) == "MEDIA"  # 0.75
    assert Q.overall_confidence(["ALTA", "ALTA", "ALTA", "MEDIA"]) == "ALTA"
    assert Q.overall_confidence([None, None]) is None


def test_block_confidence_is_worst_hour():
    hs = [{"ts": int(NOW.replace(hour=h, minute=0).timestamp()), "surf_min": 0.5, "surf_max": 0.7,
           "period": 9, "swell_dir": 180, "wind_kt": 5, "gust_kt": 7, "wind_dir": 10,
           "wind_type": "Offshore", "energy_kj": 2, "cleanliness": 90, "tide_trend": "RISING",
           "score": 5, "confidence": c, "live": False}
          for h, c in ((15, "ALTA"), (16, "BAIXA"), (17, "ALTA"))]
    assert Q.blocks_from_hours(hs, TZ, 190)[0]["confidence"] == "BAIXA"


def test_water_now_picks_the_closest_hour_within_3h():
    from datetime import datetime, timezone
    now = datetime.fromtimestamp(10_000, timezone.utc)
    hours = [{"ts": 10_000 - 3600, "water_c": 26.4}, {"ts": 10_000 + 1800, "water_c": 27.6},
             {"ts": 10_000 + 600, "water_c": None}]
    assert Q.water_now(hours, now) == 28
    assert Q.water_now([{"ts": 10_000 + 4 * 3600, "water_c": 25}], now) is None
    assert Q.water_now([], now) is None


def test_day_view_has_hourly_wind():
    from tests.helpers import forecast
    d = forecast("morro-do-maluf", days14=True)["day"]
    assert len(d["w"]) == len(d["wd"]) == len(d["wt"]) == len(d["h"]) == len(d["lo"]) == 16
    assert all(lo <= hi for lo, hi in zip(d["lo"], d["h"]))
    assert all(isinstance(v, int) for v in d["w"] + d["wd"])
    assert set(d["wt"]) <= {"T", "L", "M"}


def test_score_ramp_below_min_and_no_flat_with_waves():
    """22/12/2026: FLAT only without waves (< half the minimum); from there to the minimum
    the cap ramps 2.0 -> 2.5, and with waves the score never drops below 2.0."""
    from surf import quality as Q
    kw = dict(period=12, energy=10, clean=100, tide_s=1.0, min_s=0.4)
    assert Q.final_score(h=0.1, **kw) == pytest.approx(0.9, abs=0.05)   # 1.9 * 0.1/0.2
    assert Q.rating(Q.final_score(h=0.19, **kw)) == "FLAT"
    assert Q.final_score(h=0.2, **kw) == 2.0
    assert Q.final_score(h=0.3, **kw) == 2.2  # 2.0 + 0.5 * 0.5 = 2.25 -> rounds to 2.2
    assert Q.final_score(h=0.39, **kw) == pytest.approx(2.5, abs=0.05)
    bad = dict(kw, clean=0, tide_s=0.0, period=5, energy=0)
    for h in (0.2, 0.3, 0.6, 1.5):
        assert Q.final_score(h=h, **bad) >= 2.0 and Q.rating(Q.final_score(h=h, **bad)) != "FLAT"
