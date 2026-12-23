"""Surf quality engine: effective break height, energy, cleanliness, score, best windows.

Input is the provider-normalized hourly series:

    hour = {ts, swells: [{h, p, d}, ...], wind_wave: {h, p, d} | None,
            wind_kt, wind_dir, gust_kt,
            surf_min?, surf_max?,   # if the provider already knows the break height (Surfline)
            wind_type?}             # if the provider already classifies wind (Surfline)
    tide_series = [(ts, h), ...]    # chart-datum-ish heights, any spacing

Every constant below is a heuristic tuned for SP-coast beach breaks; they are
grouped at the top so calibration doesn't require touching the logic.
"""
from __future__ import annotations

import math
from bisect import bisect_left
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from . import model, sun

# ----------------------------------------------------------------- constants
SURF_RANGE = (0.8, 1.2)        # surf_min/max = H_eff * these (set-wave spread)
WIND_WAVE_WEIGHT = 0.3         # local wind sea contributes little organized surf
SHOAL_REF_PERIOD, SHOAL_PER_S = 10.0, 0.03
# Short-period loss: wind sea / short swell (< 8 s) loses most of its energy on the
# shallow Santos/Guarujá shelf and refracts poorly into the bay. Factor on every train
# (the model often labels a 6 s frontal sea "swell"): PERIOD_LOSS_MIN at <= 5 s,
# smoothstep up to 1.0 at >= 10 s (6 s ~0.51, 7 s ~0.64, 8 s ~0.81, 9 s ~0.94).
PERIOD_LOSS_RANGE = (5.0, 10.0)
PERIOD_LOSS_MIN = 0.45
ENERGY_COEF = 0.49             # rho*g^2/(64*pi) in kW/m: deep-water power per metre of crest
POWER_LABELS = ((2.0, "FRACA"), (8.0, "MÉDIA"), (20.0, "FORTE"), (math.inf, "PESADA"))
RATINGS = ((2.0, "FLAT"), (4.0, "RUIM"), (6.0, "REGULAR"), (8.0, "BOM"), (math.inf, "CLÁSSICO"))
SUB_MIN_CAP = 2.5
# FLAT pela altura (16/12/2026): abaixo de FLAT_FRACTION do mínimo surfável o mar é flat
# qualquer que seja o vento ou a maré; a nota vai de 0 a FLAT_CAP, proporcional à altura.
FLAT_FRACTION, FLAT_CAP = 0.5, 1.9
# Rampa até o mínimo (22/12/2026): "Flat é quando o mar não tem ondas"; nenhum dia surfável
# sai FLAT. Entre FLAT_FRACTION e o mínimo surfável o teto sobe de SUB_MIN_FLOOR a
# SUB_MIN_CAP com a altura, e com onda acima do limite do flat a nota nunca fica abaixo de
# SUB_MIN_FLOOR (o limite de FLAT em RATINGS), por pior que seja o vento ou a maré.
SUB_MIN_FLOOR = 2.0
SLACK_M_PER_H = 0.04
TREND_PT = {"RISING": "ENCHENDO", "FALLING": "VAZANDO", "SLACK": "PARADA"}
WIND_PT = {"Offshore": "Terral", "Onshore": "Maral", "Cross-shore": "Lateral"}
DAY_START_H, DAY_END_H = 6, 18  # fallback daylight (hours 06..17) when the spot has no lat/lon
MIN_LIGHT_MIN = 30              # an hour counts as daylight if >= 30 min of it is in the light
WINDOW_MAX_H, WINDOW_TOL = 4, 1.0
# model agreement (EU vs US members): thresholds and labels
CONF_DH_M, CONF_DT_S, CONF_DW_KT = 0.35, 3.0, 6.0
CONF_FLIP_MIN_KT = 5.0  # below this a Terral<->Maral disagreement is direction noise
CONF_LABELS = ("BAIXA", "MEDIA", "ALTA")  # index = rank
# 14-day outlook / swell alert
DOW_PT = ("Seg", "Ter", "Qua", "Qui", "Sex", "Sáb", "Dom")
DAILY_DAYS = 14
RAIN_MIN_PCT = 50               # a rain code below this probability reads as cloudy
UV_LABELS = ((3, "BAIXO"), (6, "MOD"), (8, "ALTO"), (11, "M.ALTO"), (math.inf, "EXTR"))  # WHO bands
ALERT_MIN_SURF_M, ALERT_MIN_SCORE = 1.0, 6.5
ALERT_MIN_PERIOD_S = 8.0        # the size criterion needs organized swell, not frontal wind sea
ALERT_MIN_DAYS = 7              # only swells peaking on days 8-14 (trend week) are alerted:
                                # from day 7 on the swell is already on the week's screens
ALERT_GAP_H = 6                 # relevant hours closer than this form one event
ALERT_LEAD_CAP = ((7, "BAIXA"), (4, "MEDIA"))  # days ahead -> best confidence allowed


# ------------------------------------------------------------------- profile
@dataclass
class Profile:
    facing: float | None = None
    min_surfable_m: float = 0.3
    sectors: list[tuple[float, float, float]] = field(default_factory=list)
    default_factor: float = 1.0
    ideal_tide: dict | None = None
    lat: float | None = None
    lon: float | None = None
    height_factor: float = 1.0  # per-spot calibration of the engine's break height

    def attenuation(self, deg: float | None) -> float:
        """Directional factor. Sectors are inclusive integer-degree ranges
        [min, max]; min > max wraps through north (e.g. [340, 20])."""
        if deg is None:
            return self.default_factor
        d = int(round(deg)) % 360
        for lo, hi, f in self.sectors:
            if (lo <= d <= hi) if lo <= hi else (d >= lo or d <= hi):
                return f
        return self.default_factor


def profile_from_cfg(cfg: dict) -> Profile:
    sectors = [tuple(map(float, s)) for s in cfg.get("directional_attenuation") or []]
    if "attenuation_default" in cfg:
        default = float(cfg["attenuation_default"])
    else:  # legacy single multiplier (or no attenuation at all)
        default = float(cfg.get("swell_attenuation", 1.0))
    return Profile(facing=cfg.get("facing"),
                   min_surfable_m=float(cfg.get("min_surfable_m", 0.3)),
                   sectors=sectors, default_factor=default,
                   ideal_tide=cfg.get("ideal_tide"), lat=cfg.get("lat"), lon=cfg.get("lon"),
                   height_factor=float(cfg.get("height_factor", 1.0)))


# ----------------------------------------------------------- physics pieces
def clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def shoaling(period: float | None) -> float:
    if not period:
        return 1.0
    return 1.0 + max(0.0, (period - SHOAL_REF_PERIOD) * SHOAL_PER_S)


def period_factor(period: float | None) -> float:
    """Short-period attenuation (1.0 for organized swell >= 10 s or unknown period)."""
    if not period:
        return 1.0
    lo, hi = PERIOD_LOSS_RANGE
    t = clamp((period - lo) / (hi - lo))
    return PERIOD_LOSS_MIN + (1.0 - PERIOD_LOSS_MIN) * t * t * (3 - 2 * t)


def effective_swell(sw: dict | None, prof: Profile) -> float:
    if not sw or not sw.get("h"):
        return 0.0
    return sw["h"] * prof.attenuation(sw.get("d")) * shoaling(sw.get("p")) * period_factor(sw.get("p"))


def rank_swells(swells: list[dict], prof: Profile) -> list[tuple[dict, float]]:
    """Swells with their effective height, ordered by effective energy (H^2*T).

    The model's primary/secondary labels follow offshore height and flip
    between trains hour to hour; what matters is what reaches the spot.
    """
    ranked = [(s, effective_swell(s, prof)) for s in swells or [] if s and s.get("h")]
    return sorted(ranked, key=lambda x: x[1] ** 2 * (x[0].get("p") or 1), reverse=True)


def combine(h1e: float, h2e: float, wind_wave_h: float | None, wind_wave_p: float | None = None) -> float:
    return math.sqrt(h1e ** 2 + h2e ** 2) + WIND_WAVE_WEIGHT * (wind_wave_h or 0.0) * period_factor(wind_wave_p)


def surf_range(h: float, period: float | None) -> tuple[float, float]:
    """Set-wave spread around H_eff; the upper end shrinks with a short period
    (choppy short-period sea has no bigger sets to speak of)."""
    hi = 1.0 + (SURF_RANGE[1] - 1.0) * period_factor(period)
    return h * SURF_RANGE[0], h * hi


def energy_kj(h: float, period: float | None) -> float:
    """Wave energy flux, kJ per second per metre of crest (= kW/m)."""
    return ENERGY_COEF * h ** 2 * (period or 0.0)


def label(value: float, table) -> str:
    for limit, name in table:
        if value < limit:
            return name
    return table[-1][1]


def power_label(e: float) -> str:
    return label(e, POWER_LABELS)


def rating(score: float) -> str:
    return label(round(score, 1), RATINGS)


# --------------------------------------------------------------- cleanliness
def cleanliness(*, dom_raw_h: float, wind_wave_h: float | None, h1e: float, h2e: float,
                d1: float | None, d2: float | None, wind_kt: float | None,
                gust_kt: float | None, wind_type: str | None) -> int:
    c = 90.0
    # chop: local wind sea relative to the dominant swell
    r = (wind_wave_h or 0.0) / max(dom_raw_h, 0.05)
    c -= 40 * clamp((r - 0.3) / 0.7)
    # crossed sea: two significant trains from >45 deg apart
    if (h1e > 0 and h2e >= 0.5 * h1e and h2e >= 0.15
            and d1 is not None and d2 is not None and model.angle_diff(d1, d2) > 45):
        c -= 25 * min(1.0, h2e / h1e)
    kt = wind_kt or 0.0
    if wind_type == "Offshore":
        c += 10 if kt <= 16 else -min(30, (kt - 16) * 3)
    elif wind_type == "Onshore":
        c -= min(60, 30 + (kt - 8) * 3) if kt > 8 else kt * 2
    elif wind_type == "Cross-shore":
        c -= min(40, max(0.0, kt - 5) * 2.5)
    else:  # unknown orientation: penalize only strength
        c -= min(30, max(0.0, kt - 6) * 2)
    if (gust_kt or 0) > 22:
        c -= 25
    return int(round(clamp(c, 0, 100)))


# --------------------------------------------------------------------- tides
def tide_at(ts: float, series: list[tuple[int, float]]) -> float | None:
    if not series or ts < series[0][0] or ts > series[-1][0]:
        return None
    i = bisect_left([t for t, _ in series], ts)
    if series[i][0] == ts:
        return series[i][1]
    (t0, h0), (t1, h1) = series[i - 1], series[i]
    return h0 + (h1 - h0) * (ts - t0) / (t1 - t0)


def tide_trend(ts: float, series: list[tuple[int, float]]) -> str | None:
    a, b = tide_at(ts - 1800, series), tide_at(ts + 1800, series)
    if a is None or b is None:  # series edge: one-sided half-hour difference
        a = a if a is not None else tide_at(ts, series)
        b = b if b is not None else tide_at(ts, series)
        if a is None or b is None:
            return None
        slope = 2 * (b - a)
    else:
        slope = b - a  # metres per hour
    if abs(slope) < SLACK_M_PER_H:
        return "SLACK"
    return "RISING" if slope > 0 else "FALLING"


def tide_suitability(h: float | None, trend: str | None, ideal: dict | None) -> float:
    if h is None or not ideal:
        return 0.7  # unknown: neutral
    lo, hi = ideal.get("min_m", -math.inf), ideal.get("max_m", math.inf)
    dist = lo - h if h < lo else (h - hi if h > hi else 0.0)
    s = clamp(1 - dist / 0.5)
    pref = str(ideal.get("preferred_trend", "ANY")).upper()
    if pref != "ANY" and trend:
        s *= 1.0 if trend == pref else (0.9 if trend == "SLACK" else 0.8)
    return s


# --------------------------------------------------------------------- score
def size_score(h: float, min_s: float) -> float:
    if h < min_s:
        return 0.3 * h / min_s if min_s else 0.0
    s = 0.3 + 0.7 * clamp((h - min_s) / 1.0)
    if h > 2.5:  # beach breaks close out when it gets too big
        s *= max(0.6, 1 - (h - 2.5) * 0.2)
    return s


def period_score(t: float | None) -> float:
    return 0.3 if t is None else clamp((t - 5) / 9, 0.05, 1.0)


def final_score(*, h: float, period: float | None, energy: float, clean: int,
                tide_s: float, min_s: float) -> float:
    s = size_score(h, min_s)
    p = 0.7 * period_score(period) + 0.3 * clamp(energy / 8)
    base = 0.40 * s + 0.35 * p + 0.25 * tide_s
    score = 10 * base * (0.35 + 0.65 * clean / 100)
    flat_h = FLAT_FRACTION * min_s
    if h < flat_h:
        return round(clamp(min(score, FLAT_CAP * h / flat_h), 0, 10), 1)
    if h < min_s:
        t = (h - flat_h) / (min_s - flat_h)
        score = min(score, SUB_MIN_FLOOR + (SUB_MIN_CAP - SUB_MIN_FLOOR) * t)
    return round(clamp(max(score, SUB_MIN_FLOOR), 0, 10), 1)


# --------------------------------------------------------------- confidence
def _member_state(mem: dict, prof: Profile) -> tuple[float, float | None]:
    """(raw combined height before attenuation, dominant period at the spot)."""
    raw = [s for s in mem.get("swells") or [] if s and s.get("h")]
    hs = sorted((s["h"] for s in raw), reverse=True) + [0.0, 0.0]
    h = combine(hs[0], hs[1], (mem.get("wind_wave") or {}).get("h"))
    ranked = rank_swells(raw, prof)
    return h, (ranked[0][0].get("p") if ranked else None)


def confidence(hour: dict, prof: Profile) -> str | None:
    """ALTA/MEDIA/BAIXA from the divergence of the wave models (EU vs US) and of the
    two wind models; None with fewer than 2 members on both.

    Flags: height diff > 0.35 m, dominant period diff > 3 s, wind diff > 6 kt
    (1 each); the models disagreeing Offshore <-> Onshore counts 2 when both
    blow at least CONF_FLIP_MIN_KT (calm-wind direction is noise).
    """
    mem = hour.get("members") or {}
    wm = hour.get("wind_members") or {}
    flags = 0
    compared = False
    if "eu" in mem and "us" in mem:
        compared = True
        (h1, t1), (h2, t2) = _member_state(mem["eu"], prof), _member_state(mem["us"], prof)
        flags += abs(h1 - h2) > CONF_DH_M
        flags += t1 is not None and t2 is not None and abs(t1 - t2) > CONF_DT_S
    if len(wm) >= 2:
        compared = True
        a, b = list(wm.values())[:2]
        flags += abs((a["kt"] or 0) - (b["kt"] or 0)) > CONF_DW_KT
        types = {model.wind_type(a["dir"], prof.facing), model.wind_type(b["dir"], prof.facing)}
        strong = min(a["kt"] or 0, b["kt"] or 0) >= CONF_FLIP_MIN_KT
        if types == {"Offshore", "Onshore"} and strong:
            flags += 2
    if not compared:
        return None
    return CONF_LABELS[max(0, 2 - flags)]


LIVE_NUDGE_MAX_LEAD_H = 3   # hours after the observation still corrected by it (at 4 h: no gain)
LIVE_NUDGE_DECAY = 0.7      # share of the observed-minus-model wind kept per hour of lead


def apply_live_wind(hours: list[dict], live: dict, tz: str, now: datetime) -> int:
    """Fresh METAR -> wind. The current 3 h block takes the observed wind (live=True).
    Later hours up to LIVE_NUDGE_MAX_LEAD_H after the observation keep the model but
    carry its error at the observation hour, as a vector fading by LIVE_NUDGE_DECAY per
    hour of lead (nudged=True). Against SBST (11-12/2026) this cut the vector error from
    4.1 kt to 3.2 kt 1 h ahead and 3.9 kt 3 h ahead (scripts/wind_skill.py). A calm or
    variable report (no direction) sets the current block only. Returns hours changed."""
    start = _block_t0(now, tz)
    end = start + 3 * 3600
    obs_ts = live.get("obs_ts")
    ref = None  # the model's wind at the observation hour, before any replacement
    if obs_ts and live.get("dir") is not None:
        ref = next((h for h in hours if abs(h["ts"] - obs_ts) <= 1800
                    and h.get("wind_kt") is not None and h.get("wind_dir") is not None), None)
        ref = ref and model.wind_uv(ref["wind_kt"], ref["wind_dir"])
    n = 0
    for h in hours:
        if start <= h["ts"] < end:
            h.update(wind_kt=live["kt"], wind_dir=live["dir"], live=True,
                     gust_kt=live["gust"] if live.get("gust") is not None else live["kt"])
            h.pop("wind_type", None)  # reclassify against the spot
            n += 1
    if ref is None:
        return n
    ou, ov = model.wind_uv(live["kt"], live["dir"])
    du, dv = ou - ref[0], ov - ref[1]
    for h in hours:
        lead = (h["ts"] - obs_ts) / 3600
        if h["ts"] < end or lead > LIVE_NUDGE_MAX_LEAD_H or h.get("wind_kt") is None or h.get("wind_dir") is None:
            continue
        k = LIVE_NUDGE_DECAY ** lead
        u, v = model.wind_uv(h["wind_kt"], h["wind_dir"])
        kt, d = model.wind_from_uv(u + du * k, v + dv * k)
        h.update(wind_kt=kt, wind_dir=d, nudged=True)
        if h.get("gust_kt") is not None:
            h["gust_kt"] = max(h["gust_kt"], kt)
        h.pop("wind_type", None)
        n += 1
    return n


def evaluate_hour(hour: dict, prof: Profile, tide_series: list) -> dict:
    ranked = rank_swells(hour.get("swells") or [], prof)
    (sw1, h1e) = ranked[0] if ranked else ({}, 0.0)
    (sw2, h2e) = ranked[1] if len(ranked) > 1 else ({}, 0.0)
    ww = (hour.get("wind_wave") or {}).get("h")
    ww_p = (hour.get("wind_wave") or {}).get("p")

    if hour.get("surf_min") is not None and hour.get("surf_max") is not None:
        smin, smax = hour["surf_min"], hour["surf_max"]  # provider knows better
        h = (smin + smax) / 2
    else:
        h = combine(h1e, h2e, ww, ww_p) * prof.height_factor  # only the engine's own estimate
        smin, smax = surf_range(h, sw1.get("p"))

    wt = hour.get("wind_type") or model.wind_type(hour.get("wind_dir"), prof.facing)
    period = sw1.get("p")
    e = energy_kj(h, period)
    clean = cleanliness(dom_raw_h=sw1.get("h") or 0.0, wind_wave_h=ww, h1e=h1e, h2e=h2e,
                        d1=sw1.get("d"), d2=sw2.get("d"), wind_kt=hour.get("wind_kt"),
                        gust_kt=hour.get("gust_kt"), wind_type=wt)
    th = tide_at(hour["ts"], tide_series)
    tt = tide_trend(hour["ts"], tide_series)
    score = final_score(h=h, period=period, energy=e, clean=clean,
                        tide_s=tide_suitability(th, tt, prof.ideal_tide), min_s=prof.min_surfable_m)
    return {
        "ts": hour["ts"], "h_eff": h, "surf_min": smin, "surf_max": smax,
        "period": period, "swell_dir": sw1.get("d"),
        "wind_kt": hour.get("wind_kt"), "gust_kt": hour.get("gust_kt"),
        "wind_dir": hour.get("wind_dir"), "wind_type": wt,
        "energy_kj": e, "power_label": power_label(e), "cleanliness": clean,
        "tide_h": th, "tide_trend": tt, "score": score, "rating": rating(score),
        "confidence": confidence(hour, prof), "live": bool(hour.get("live")),
        "water_c": hour.get("water_c"), "pressure_hpa": hour.get("pressure_hpa"),
    }


# ------------------------------------------------------------ aggregation
def _mean(xs):
    xs = [x for x in xs if x is not None]
    return sum(xs) / len(xs) if xs else None


def blocks_from_hours(hours: list[dict], tz: str, facing: float | None,
                      lat: float | None = None, lon: float | None = None) -> list[dict]:
    """3 h blocks. `daylight`: the block's first hour (the label on screen) has
    surfable light, same sunrise/sunset window as the best windows (fixed 06-18
    without lat/lon). "Any hour lit" would make the 03h block eligible in summer,
    since dawn light (sunrise - 20 min, ~04:53 in December) reaches its last hour."""
    zone = ZoneInfo(tz)
    groups: dict[int, list[dict]] = {}
    for h in hours:
        start = int(model.block_start(datetime.fromtimestamp(h["ts"], zone)).timestamp())
        groups.setdefault(start, []).append(h)
    out = []
    for start, hs in sorted(groups.items()):
        wd = model.circular_mean([h["wind_dir"] for h in hs])
        types = {h["wind_type"] for h in hs}
        score = round(_mean([h["score"] for h in hs]), 1)
        e = _mean([h["energy_kj"] for h in hs])
        mid = hs[len(hs) // 2]
        out.append({
            "ts": start,
            "h_min": min(h["surf_min"] for h in hs),
            "h_max": max(h["surf_max"] for h in hs),
            "period": _mean([h["period"] for h in hs]),
            "swell_dir": model.circular_mean([h["swell_dir"] for h in hs]),
            "wind_kt": _mean([h["wind_kt"] for h in hs]),
            "gust_kt": max((h["gust_kt"] for h in hs if h["gust_kt"] is not None), default=None),
            "wind_dir": wd,
            "wind_type": types.pop() if len(types) == 1 else model.wind_type(wd, facing) or mid["wind_type"],
            "energy_kj": e,
            "power_label": power_label(e or 0.0),
            "cleanliness": int(round(_mean([h["cleanliness"] for h in hs]))),
            "tide_trend": mid["tide_trend"],
            "score": score,
            "rating": rating(score),
            "confidence": _worst([h["confidence"] for h in hs]),
            "live": any(h["live"] for h in hs),
            "daylight": is_daylight_hour(start, zone, lat, lon),
        })
    return out


def _worst(levels: list[str | None]) -> str | None:
    ranks = [CONF_LABELS.index(x) for x in levels if x]
    return CONF_LABELS[min(ranks)] if ranks else None


def overall_confidence(levels: list[str | None]) -> str | None:
    """Mean rank of the given blocks, rounded (an exact .5 rounds down: pessimistic)."""
    ranks = [CONF_LABELS.index(x) for x in levels if x]
    if not ranks:
        return None
    return CONF_LABELS[math.ceil(sum(ranks) / len(ranks) - 0.5)]


def diagnosis(h: dict) -> str:
    parts = []
    if h.get("swell_dir") is not None:
        p = f" {round(h['period'])}s" if h.get("period") else ""
        parts.append(f"Swell {model.cardinal(h['swell_dir'])}{p}")
    if h.get("wind_kt") is not None:
        parts.append(f"{WIND_PT.get(h.get('wind_type'), 'Vento')} {round(h['wind_kt'])}kt")
    if h.get("tide_trend"):
        parts.append(f"Maré {TREND_PT[h['tide_trend']].lower()}")
    return " • ".join(parts)


def is_daylight_hour(ts: float, zone: ZoneInfo, lat: float | None, lon: float | None) -> bool:
    """Hour [ts, ts+1h) is surfable light: >= MIN_LIGHT_MIN inside sunrise-20min..sunset+20min.
    Without coordinates falls back to the fixed DAY_START_H..DAY_END_H."""
    lt = datetime.fromtimestamp(ts, zone)
    if lat is None or lon is None:
        return DAY_START_H <= lt.hour < DAY_END_H
    light = sun.daylight(lt.date(), lat, lon)
    if not light:
        return False
    start, end = max(ts, light[0].timestamp()), min(ts + 3600, light[1].timestamp())
    return end - start >= MIN_LIGHT_MIN * 60


def best_window(hours: list[dict], day: date, tz: str, now_ts: float | None = None,
                lat: float | None = None, lon: float | None = None) -> dict | None:
    """Best contiguous daylight window on `day`: grow around the peak hour while
    neighbours stay within WINDOW_TOL of it, up to WINDOW_MAX_H hours. Daylight comes
    from the spot's sunrise/sunset (+-20 min civil twilight) when lat/lon are known."""
    zone = ZoneInfo(tz)
    floor = (now_ts // 3600) * 3600 if now_ts is not None else -math.inf
    cand = [h for h in sorted(hours, key=lambda h: h["ts"])
            if h["ts"] >= floor
            and datetime.fromtimestamp(h["ts"], zone).date() == day
            and is_daylight_hour(h["ts"], zone, lat, lon)]
    if not cand:
        return None
    peak = max(range(len(cand)), key=lambda i: (cand[i]["score"], -i))
    lo = hi = peak
    ref = cand[peak]["score"] - WINDOW_TOL

    def ok(i, j):  # j adjacent to i in time and good enough
        return 0 <= j < len(cand) and abs(cand[j]["ts"] - cand[i]["ts"]) == 3600 and cand[j]["score"] >= ref

    while hi - lo + 1 < WINDOW_MAX_H:
        left = cand[lo - 1]["score"] if ok(lo, lo - 1) else None
        right = cand[hi + 1]["score"] if ok(hi, hi + 1) else None
        if left is None and right is None:
            break
        if right is not None and (left is None or right >= left):
            hi += 1
        else:
            lo -= 1
    win = cand[lo:hi + 1]
    start = datetime.fromtimestamp(win[0]["ts"], zone)
    end = datetime.fromtimestamp(win[-1]["ts"], zone) + timedelta(hours=1)
    score = round(_mean([h["score"] for h in win]), 1)
    return {"window": f"{start:%H}h-{end:%H}h", "start": win[0]["ts"], "end": int(end.timestamp()),
            "score": score, "rating": rating(score), "why": diagnosis(cand[peak])}


# ------------------------------------------------- weather / 14-day outlook
def weather_label(code: int | None, rain: float | None = None, day: bool = True) -> str | None:
    """WMO code -> SOL / NUBL / CHUVA (LIMPO instead of SOL at night).

    Open-Meteo's daily code is the most severe of the day, so a summer day with a
    passing shower is coded rain; below RAIN_MIN_PCT probability it reads NUBL."""
    if code is None:
        return None
    code = int(code)
    if code >= 51:
        return "NUBL" if rain is not None and rain < RAIN_MIN_PCT else "CHUVA"
    if code in (2, 3, 45, 48):
        return "NUBL"
    return "SOL" if day else "LIMPO"


WMO_PT = {0: "CÉU LIMPO", 1: "POUCAS NUVENS", 2: "PARC. NUBLADO", 3: "NUBLADO", 45: "NEBLINA",
          48: "NEBLINA", 51: "GAROA FRACA", 53: "GAROA", 55: "GAROA FORTE", 56: "GAROA GELADA",
          57: "GAROA GELADA", 61: "CHUVA LEVE", 63: "CHUVA", 65: "CHUVA FORTE", 66: "CHUVA GELADA",
          67: "CHUVA GELADA", 80: "PANCADAS LEVES", 81: "PANCADAS", 82: "PANCADAS FORTES",
          95: "TROVOADA", 96: "TROVOADA C/ GRANIZO", 99: "TROVOADA C/ GRANIZO"}


def weather_desc(code: int | None) -> str | None:
    """Readable WMO condition in PT for the weather screen (e.g. CHUVA LEVE)."""
    return None if code is None else WMO_PT.get(int(code))


def uv_label(uv: float | None) -> str | None:
    """WHO UV index bands: 0-2 BAIXO, 3-5 MOD, 6-7 ALTO, 8-10 M.ALTO, 11+ EXTR."""
    if uv is None:
        return None
    uv = round(uv)
    return next(lab for lim, lab in UV_LABELS if uv < lim)


def _int(x):
    return None if x is None else int(round(x))


def _block_t0(now: datetime, tz: str) -> int:
    """Start of the current 3 h block (local time), the origin of every chart series."""
    return int(model.block_start(now.astimezone(ZoneInfo(tz))).timestamp())


def _tide_cm(ts: float, series: list) -> int | None:
    h = tide_at(ts, series)
    return None if h is None else _int(h * 100)


P_STEADY_HPA = 1.0   # 3 h barometric tendency within +-1 hPa reads as steady


def pressure_now(hours: list[dict] | None, now: datetime) -> dict:
    """Sea-level pressure of the current hour (hPa, int) and its 3 h tendency, the
    classic front warning: CAINDO / SUBINDO / ESTAVEL (P_STEADY_HPA). {} without data."""
    by_ts = {h["ts"]: h.get("pressure_hpa") for h in hours or [] if h.get("pressure_hpa") is not None}
    if not by_ts:
        return {}
    t = max((ts for ts in by_ts if ts <= now.timestamp()), default=min(by_ts))
    p, before = by_ts[t], by_ts.get(t - 3 * 3600)
    out = {"pressure_hpa": _int(p)}
    if before is not None:
        d = p - before
        out["pressure_trend"] = "CAINDO" if d <= -P_STEADY_HPA else "SUBINDO" if d >= P_STEADY_HPA else "ESTAVEL"
    return out


def uv_peak(weather: dict | None, now: datetime, tz: str) -> dict:
    """Today's highest hourly UV (int) and its local hour ("12h"): the sun to plan for,
    not the UV of this very hour (always low early in the morning)."""
    zone = ZoneInfo(tz)
    today = now.astimezone(zone).date()
    uv = [(v, ts) for ts, h in ((weather or {}).get("hourly") or {}).items()
          if (v := h.get("uv")) is not None and datetime.fromtimestamp(ts, zone).date() == today]
    if not uv:
        return {}
    v, ts = max(uv, key=lambda x: (round(x[0]), -x[1]))
    return {"uv_max": _int(v), "uv_max_label": uv_label(v), "uv_peak": f"{datetime.fromtimestamp(ts, zone):%H}h"}


def weather_now(weather: dict | None, now: datetime, lat: float | None, lon: float | None,
                tz: str | None = None, hours: list[dict] | None = None,
                live: dict | None = None) -> dict | None:
    """Current hour: temperature (+ feels-like), today's min/max, humidity, UV (now and
    today's peak), sky label, sunrise/sunset and the sea-level pressure with its tendency.
    A fresh METAR (live, with a present-weather code) decides the sky: what is measured
    raining or not beats the model's hour."""
    hourly = (weather or {}).get("hourly") or {}
    if not hourly:
        return None
    t = max((ts for ts in hourly if ts <= now.timestamp()), default=min(hourly))
    w = hourly[t]
    if all(w.get(k) is None for k in ("temp", "code", "rh", "uv")):
        return None
    if live and live.get("code") is not None:
        w = {**w, "code": live["code"]}
    st = sun.sun_times(now.astimezone(timezone.utc).date(), lat, lon) if lat is not None and lon is not None else None
    day = st is None or st[0] <= now.astimezone(timezone.utc) <= st[1]
    today = now.astimezone(ZoneInfo(tz)).date().isoformat() if tz else None
    d = next((x for x in (weather or {}).get("daily") or [] if x["date"] == today), {})
    out = {"temp_c": _int(w.get("temp")), "temp_min_c": _int(d.get("tmin")), "temp_max_c": _int(d.get("tmax")),
           "humidity_pct": _int(w.get("rh")), "uv_index": _int(w.get("uv")), "uv_label": uv_label(w.get("uv")),
           "condition": weather_label(w.get("code"), None, day), "desc": weather_desc(w.get("code"))}
    if w.get("feels") is not None:
        out["feels_c"] = _int(w["feels"])
    if tz:
        out.update(uv_peak(weather, now, tz))
    out.update(pressure_now(hours, now))
    if tz and lat is not None and lon is not None:  # local sunrise/sunset for the weather screen
        zone = ZoneInfo(tz)
        st = sun.sun_times(now.astimezone(zone).date(), lat, lon)
        if st:
            out["sunrise"], out["sunset"] = (f"{x.astimezone(zone):%H:%M}" for x in st)
    return out


def _round(x, nd=1):
    return None if x is None else round(x, nd)


def _day_wind(light: list[dict]) -> dict:
    """Daylight wind of one day: the strongest hourly mean (kt, int; the afternoon sea
    breeze is what spoils a session) and the prevailing type as one letter T/L/M
    (Terral/Lateral/Maral). Empty when the day has no wind."""
    kts = [h["wind_kt"] for h in light if h.get("wind_kt") is not None]
    if not kts:
        return {}
    types = [WIND_PT.get(h.get("wind_type"), "?")[0] for h in light if h.get("wind_type")]
    wt = max("TLM", key=types.count) if types else None
    return {"w": round(max(kts)), "wt": wt}


def daily_forecast(hours: list[dict], weather: dict | None, tz: str, today: date,
                   lat: float | None = None, lon: float | None = None, days: int = DAILY_DAYS) -> list[dict]:
    """One compact entry per day from today: weather (when known) + the day's best
    daylight surf. Wave fields are None on days beyond the wave models' horizon."""
    zone = ZoneInfo(tz)
    wx = {d["date"]: d for d in (weather or {}).get("daily") or []}
    by_day: dict[date, list[dict]] = {}
    for h in hours:
        by_day.setdefault(datetime.fromtimestamp(h["ts"], zone).date(), []).append(h)
    out = []
    for k in range(days):
        d = today + timedelta(days=k)
        w = wx.get(d.isoformat()) or {}
        hs = by_day.get(d) or []
        light = [h for h in hs if is_daylight_hour(h["ts"], zone, lat, lon)] or hs
        top = max(light, key=lambda h: (h["score"], -h["ts"])) if light else None
        out.append({
            "date": f"{d:%d/%m}",  # entry i is today + i: the weekday is derivable
            "temp_min": _int(w.get("tmin")), "temp_max": _int(w.get("tmax")),
            "precip_prob": _int(w.get("rain")),
            "condition": weather_label(w.get("code"), w.get("rain")),
            "surf_max": _round(max(h["surf_max"] for h in light)) if light else None,
            "period": None if not top or top["period"] is None else int(round(top["period"])),
            "swell_card": model.cardinal(top["swell_dir"]) if top else None,
            "best_score": top["score"] if top else None,
            **_day_wind(light),
        })
        if w.get("code") is not None and w["code"] >= 95:
            out[-1]["storm"] = True  # icon hint only; the label stays CHUVA/NUBL
    return out


def _lead_cap(level: str | None, days_away: int) -> str:
    level = level or "MEDIA"
    for min_days, cap in ALERT_LEAD_CAP:
        if days_away >= min_days:
            return CONF_LABELS[min(CONF_LABELS.index(level), CONF_LABELS.index(cap))]
    return level


def is_alert_hour(h: dict) -> bool:
    big = h["surf_max"] >= ALERT_MIN_SURF_M and (h["period"] or 0) >= ALERT_MIN_PERIOD_S
    return big or h["score"] >= ALERT_MIN_SCORE


def swell_alerts(hours: list[dict], tz: str, now: datetime,
                 lat: float | None = None, lon: float | None = None) -> list[dict]:
    """Relevant swells (surf_max >= 1.0 m with period >= 8 s, or score >= 6.5) peaking
    in the trend week: days 8-14 (today = day 1), every one of them, in time order.

    Relevant hours closer than ALERT_GAP_H form one event, described at its peak
    (score, then energy; daylight hours preferred). An event peaking before day 8 is
    never alerted (the user decided: the alert warns ahead, and a swell keeps its alert
    only until the end of day 8). Confidence is capped by lead time."""
    zone = ZoneInfo(tz)
    floor = now.timestamp() // 3600 * 3600
    rel = [h for h in sorted(hours, key=lambda h: h["ts"]) if h["ts"] >= floor and is_alert_hour(h)]
    events: list[list[dict]] = []
    for h in rel:
        if events and h["ts"] - events[-1][-1]["ts"] <= ALERT_GAP_H * 3600:
            events[-1].append(h)
        else:
            events.append([h])
    today = now.astimezone(zone).date()
    out = []
    for ev in events:
        light = [h for h in ev if is_daylight_hour(h["ts"], zone, lat, lon)] or ev
        peak = max(light, key=lambda h: (h["score"], h["energy_kj"], -h["ts"]))
        lt = datetime.fromtimestamp(peak["ts"], zone)
        days_away = (lt.date() - today).days
        if not ALERT_MIN_DAYS <= days_away < DAILY_DAYS:
            continue
        day_label = f"{DOW_PT[lt.weekday()]} {lt:%d/%m}"
        lo, hi = _round(peak["surf_min"]), _round(peak["surf_max"])
        per = None if peak["period"] is None else int(round(peak["period"]))
        card = model.cardinal(peak["swell_dir"])
        size = f"{lo:.1f}-{hi:.1f}m" if lo is not None and hi is not None and hi - lo >= 0.05 else f"{hi:.1f}m"
        parts = [size] + ([f"{per}s"] if per else []) + ([card] if card else [])
        out.append({
            "date_label": day_label, "days_away": days_away, "ts": int(peak["ts"]),
            "active": False,  # kept for older readers: an alerted swell is always days ahead
            "h_min": lo, "h_max": hi, "period": per, "direction_cardinal": card,
            "score": peak["score"], "rating": peak["rating"],
            "confidence": _lead_cap(peak.get("confidence"), days_away),
            "summary": f"{day_label} • {' '.join(parts)} ({peak['rating']})",
        })
    return out


def swell_alert(hours: list[dict], tz: str, now: datetime,
                lat: float | None = None, lon: float | None = None) -> dict | None:
    """The first of swell_alerts (or None)."""
    alerts = swell_alerts(hours, tz, now, lat, lon)
    return alerts[0] if alerts else None


def next_24h(blocks: list[dict], weather: dict | None, tz: str, now: datetime,
             hours: list[dict] | None = None) -> dict:
    """Compact series for the 24 h charts: 8 blocks of 3 h from the current block
    (max break height, score, max rain chance, wind direction) + hourly temperature and
    wind speed (kt) from the same start. The window moves with every hourly run."""
    t0 = _block_t0(now, tz)
    bs = [b for b in sorted(blocks, key=lambda b: b["ts"]) if b["ts"] >= t0][:8]
    hourly = (weather or {}).get("hourly") or {}

    def rain(i):
        v = [(hourly.get(t0 + (3 * i + k) * 3600) or {}).get("pp") for k in range(3)]
        v = [x for x in v if x is not None]
        return _int(max(v)) if v else None
    wind = {h["ts"]: h.get("wind_kt") for h in hours or []}
    out = {"t0": t0, "h": [_round(b["h_max"]) for b in bs], "score": [b["score"] for b in bs],
           "temp": [_int((hourly.get(t0 + k * 3600) or {}).get("temp")) for k in range(24)] if hourly else [],
           "rain": [rain(i) for i in range(8)] if hourly else []}
    if wind:
        out["wind"] = [_int(wind.get(t0 + k * 3600)) for k in range(24)]
        out["wd"] = [_int(b.get("wind_dir")) for b in bs]
    return out


def next_48h(blocks: list[dict], tz: str, now: datetime) -> dict:
    """Compact 48 h series (16 blocks of 3 h) for the bottom bar chart.

    Shares t0 and the first 8 wave heights with next24 to stay under the 5.5 KB JSON budget:
    h2 holds hours 24..48 (blocks 8..15), and w holds wind speed (kt) for all 16 blocks.
    """
    t0 = _block_t0(now, tz)
    bs = [b for b in sorted(blocks, key=lambda b: b["ts"]) if b["ts"] >= t0][:16]
    return {"h2": [_round(b["h_max"]) for b in bs[8:]], "w": [_int(b.get("wind_kt")) for b in bs]}


def tide_24h(series: list, now: datetime, tz: str | None = None) -> dict:
    """Hourly tide heights over the 24 h chart window, in cm: 25 points from the start
    of the current 3 h block (same origin as next24, so waves and tide share one axis)."""
    t0 = _block_t0(now, tz) if tz else int(now.timestamp()) // 3600 * 3600
    return {"t0": t0, "h_cm": [_tide_cm(t0 + k * 3600, series) for k in range(25)]}


VIEW_HOURS = (6, 21)            # screen 1 chart: 16 hours (06h-21h in the morning; moves with the clock)
PERIODS = (("MANHÃ", 6, 11), ("TARDE", 12, 16), ("FIM DE TARDE", 17, 19))  # inclusive hours


def focus_day(now: datetime, tz: str, lat: float | None, lon: float | None) -> tuple[date, str]:
    """The day screen 1 talks about: today until sunset, tomorrow after it."""
    local = now.astimezone(ZoneInfo(tz))
    st = sun.sun_times(local.date(), lat, lon) if lat is not None and lon is not None else None
    sunset = st[1] if st else local.replace(hour=18, minute=30, second=0, microsecond=0)
    if now < sunset:
        return local.date(), "HOJE"
    return local.date() + timedelta(days=1), "AMANHÃ"


def day_view(hours: list[dict], series: list, tz: str, now: datetime,
             lat: float | None = None, lon: float | None = None) -> dict:
    """Screen 1 chart data: 16 hours that move with the clock (decided 2026-12-15), starting
    at the current 3 h block (the "AGORA" block of the left column) — 06h-21h in the morning,
    18h-09h at night, across midnight. Hourly break height (top of range), wind (kt,
    direction it comes from, Terral/Lateral/Maral) and tide (cm), the score at each 3 h
    mark. `periods`/`label`: the 3 surf periods (best hour of each) of the focus day."""
    zone = ZoneInfo(tz)
    d, label = focus_day(now, tz, lat, lon)
    at = lambda hr: int(datetime(d.year, d.month, d.day, hr, tzinfo=zone).timestamp())  # noqa: E731
    by_ts = {h["ts"]: h for h in hours}
    t0 = _block_t0(now, tz)
    view = [t0 + i * 3600 for i in range(VIEW_HOURS[1] - VIEW_HOURS[0] + 1)]  # 16 hours
    hs = [by_ts.get(t) for t in view]
    periods = []
    for _, a, b in PERIODS:
        cand = [h for h in (by_ts.get(at(hr)) for hr in range(a, b + 1)) if h]
        if not cand:
            periods.append(None)
            continue
        top = max(cand, key=lambda h: (h["score"], -h["ts"]))
        p = {"lo": _round(top["surf_min"]), "hi": _round(top["surf_max"]), "s": top["score"],
             "p": None if top["period"] is None else int(round(top["period"])),
             "c": model.cardinal(top["swell_dir"]), "w": _int(top["wind_kt"]),
             "wt": WIND_PT.get(top["wind_type"])}
        if label == "HOJE" and now.timestamp() >= at(b) + 3600:
            p["past"] = True
        periods.append(p)
    return {"label": label, "t0": t0,
            "h": [_round(h["surf_max"]) if h else None for h in hs],
            "lo": [_round(h["surf_min"]) if h else None for h in hs],
            "s": [hs[i]["score"] if hs[i] else None for i in range(0, len(hs), 3)],
            "w": [_int(h["wind_kt"]) if h else None for h in hs],
            "wd": [_int(h["wind_dir"]) if h else None for h in hs],
            "wt": [WIND_PT.get(h["wind_type"], "?")[0] if h and h["wind_type"] else None for h in hs],  # T/L/M
            "tide": [_tide_cm(t, series) for t in view],
            "periods": periods}


def water_now(hours: list[dict], now: datetime, max_gap_s: int = 3 * 3600) -> int | None:
    """Sea surface temperature (deg C, rounded) of the hour closest to now."""
    cands = [h for h in hours if h.get("water_c") is not None and abs(h["ts"] - now.timestamp()) <= max_gap_s]
    if not cands:
        return None
    return round(min(cands, key=lambda h: abs(h["ts"] - now.timestamp()))["water_c"])


def analyze(res: dict, prof: Profile, tz: str, now: datetime, live_wind: dict | None = None) -> dict:
    """Full pipeline over a provider result -> blocks, best windows, current tide trend.

    live_wind (fresh METAR) sets the wind of the current block, corrects the next hours
    (apply_live_wind) and decides the sky of weather_now."""
    series = sorted(res.get("tide_series") or [])
    raw = [dict(h) for h in sorted(res["hours"], key=lambda h: h["ts"])]
    live_used = bool(live_wind) and apply_live_wind(raw, live_wind, tz, now) > 0
    hours = [evaluate_hour(h, prof, series) for h in raw]
    today = now.astimezone(ZoneInfo(tz)).date()
    trend_now = tide_trend(now.timestamp(), series)
    blocks = blocks_from_hours(hours, tz, prof.facing, prof.lat, prof.lon)
    return {
        "hours": hours,
        "blocks": blocks,
        "best_window_today": best_window(hours, today, tz, now.timestamp(), prof.lat, prof.lon),
        "best_window_tomorrow": best_window(hours, today + timedelta(days=1), tz, None, prof.lat, prof.lon),
        "tide_trend": TREND_PT.get(trend_now) if trend_now else None,
        "live_wind_used": live_used,
        "weather_now": weather_now(res.get("weather"), now, prof.lat, prof.lon, tz, hours, live_wind),
        "water_c": water_now(hours, now),
        "next24": next_24h(blocks, res.get("weather"), tz, now, hours),
        "next48": next_48h(blocks, tz, now),
        "tide_24h": tide_24h(series, now, tz),
        "day": day_view(hours, series, tz, now, prof.lat, prof.lon),
        "daily_forecast": daily_forecast(hours, res.get("weather"), tz, today, prof.lat, prof.lon),
        "swell_alerts": (alerts := swell_alerts(hours, tz, now, prof.lat, prof.lon)),
        "swell_alert": alerts[0] if alerts else None,  # the first one, for single-alert readers
    }
