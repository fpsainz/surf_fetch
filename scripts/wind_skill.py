#!/usr/bin/env python3
"""Which wind forecast is closest to the measured wind? Weekly check of the engine's
wind models against the METAR of a station (default SBST, Base Aérea de Santos).

Observed: the METAR archive of the Iowa Environmental Mesonet (IEM), which keeps the
whole history (aviationweather.gov keeps only a few days). Forecast: Open-Meteo's
Historical Forecast API, i.e. each model's short-range forecast stitched run by run,
the same thing the hourly job reads. For every model in CANDIDATES, plus the engine's
own mix (surf.openmeteo.WIND_MODELS / WIND_WEIGHTS), it reports over the hours with a
METAR (SBST: 08h-18h local):

  vector  mean error of the wind vector (kt): speed and direction together;
  mae     mean absolute error of the speed (kt); bias: forecast minus observed;
  type    % of hours with the right Terral / Lateral / Maral (or weak, < 3 kt)
          against a beach facing (default 145, Morro do Maluf).

and, for the engine mix, the vector error 1-4 h after a METAR once the model is
corrected by it as quality.apply_live_wind does.

  .venv/bin/python -m scripts.wind_skill                    # last 30 days, SBST
  .venv/bin/python -m scripts.wind_skill --days 60 --facing 190
  .venv/bin/python -m scripts.wind_skill --markdown >> "$GITHUB_STEP_SUMMARY"

Read-only: changes nothing in the repository. Choosing other models stays a decision
of the user (docs/decisoes.md).
"""
from __future__ import annotations

import argparse
import csv
import io
import math
import sys
from datetime import date, datetime, timedelta, timezone

from surf import model
from surf import openmeteo as OM
from surf import quality as Q
from surf.http import ProviderError, get_json, make_session

IEM_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py"
HIST_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
STATIONS = {"SBST": (-23.928, -46.300)}
CANDIDATES = ("ecmwf_ifs", "ecmwf_ifs025", "icon_global", "gfs_seamless",
              "ukmo_global_deterministic_10km", "jma_gsm", "gem_global", "ecmwf_aifs025_single")
WEAK_KT = 3.0


def fetch_metar(sess, station: str, start: date, end: date) -> str:
    """IEM METAR archive as CSV text (station,valid,drct,sknt), times in UTC."""
    r = sess.get(IEM_URL, params=[("station", station), ("data", "drct"), ("data", "sknt"),
                                  ("year1", start.year), ("month1", start.month), ("day1", start.day),
                                  ("year2", end.year), ("month2", end.month), ("day2", end.day),
                                  ("tz", "Etc/UTC"), ("format", "onlycomma"), ("latlon", "no"),
                                  ("missing", "empty"), ("report_type", "3"), ("report_type", "4")],
                 timeout=60)
    if r.status_code != 200:
        raise ProviderError(f"IEM -> HTTP {r.status_code}")
    return r.text


def parse_metar(text: str) -> dict[str, tuple[float, float | None]]:
    """CSV -> {"YYYY-MM-DDTHH:00" (UTC, nearest hour): (kt, dir or None when calm/VRB)}."""
    out = {}
    for row in csv.DictReader(io.StringIO(text)):
        if not row.get("sknt"):
            continue
        t = datetime.strptime(row["valid"], "%Y-%m-%d %H:%M")
        if t.minute >= 30:
            t += timedelta(hours=1)
        kt = float(row["sknt"])
        d = float(row["drct"]) if row.get("drct") and kt > 0 else None
        out[t.strftime("%Y-%m-%dT%H:00")] = (kt, d)
    return out


def fetch_models(sess, lat: float, lon: float, start: date, end: date, models: list[str]) -> dict:
    return get_json(sess, HIST_URL, {"latitude": lat, "longitude": lon, "start_date": start.isoformat(),
                                     "end_date": end.isoformat(), "timezone": "GMT", "wind_speed_unit": "kn",
                                     "hourly": "wind_speed_10m,wind_direction_10m", "models": ",".join(models)})


def series(payload: dict, model: str) -> dict[str, tuple[float, float]] | None:
    """{time: (kt, dir)} of one model, None when it has no data here."""
    h = payload.get("hourly") or {}
    kt, d = h.get(f"wind_speed_10m_{model}") or [], h.get(f"wind_direction_10m_{model}") or []
    out = {t: (k, x) for t, k, x in zip(h.get("time") or [], kt, d) if k is not None and x is not None}
    return out or None


def mix(members: dict[str, dict], weights: dict[str, float]) -> dict[str, tuple[float, float]]:
    """Vector mix of the members present each hour (as surf.openmeteo blends the wind)."""
    out = {}
    for t in set().union(*members.values()):
        got = [(m[t], weights[k]) for k, m in members.items() if t in m]
        tw = sum(w for _, w in got)
        u = sum(w * model.wind_uv(*kv)[0] for kv, w in got) / tw
        v = sum(w * model.wind_uv(*kv)[1] for kv, w in got) / tw
        out[t] = model.wind_from_uv(u, v)
    return out


def wind_kind(kt: float, d: float | None, facing: float) -> str:
    if kt < WEAK_KT or d is None:
        return "fraco"
    off = abs((d - facing + 180) % 360 - 180)  # 0: from the sea
    return "maral" if off < 60 else "terral" if off > 120 else "lateral"


def _vec_err(f: tuple[float, float], o: tuple[float, float | None]) -> float:
    fu, fv = model.wind_uv(*f)
    ou, ov = model.wind_uv(o[0], o[1]) if o[1] is not None else (0.0, 0.0)
    return math.hypot(fu - ou, fv - ov)


def score(fc: dict, obs: dict, facing: float) -> dict | None:
    pairs = [(fc[t], o) for t, o in obs.items() if t in fc]
    if not pairs:
        return None
    n = len(pairs)
    return {"n": n,
            "vector": sum(_vec_err(f, o) for f, o in pairs) / n,
            "mae": sum(abs(f[0] - o[0]) for f, o in pairs) / n,
            "bias": sum(f[0] - o[0] for f, o in pairs) / n,
            "type": 100 * sum(wind_kind(*f, facing) == wind_kind(*o, facing) for f, o in pairs) / n}


def nudged_error(fc: dict, obs: dict, lead: int, decay: float = Q.LIVE_NUDGE_DECAY) -> float | None:
    """Vector error `lead` hours after a METAR, the model corrected by that METAR's error."""
    errs = []
    for t, o in obs.items():
        t0 = (datetime.fromisoformat(t) - timedelta(hours=lead)).strftime("%Y-%m-%dT%H:00")
        base = obs.get(t0)
        if t not in fc or t0 not in fc or base is None or base[1] is None:
            continue
        bu, bv = model.wind_uv(*base)
        mu, mv = model.wind_uv(*fc[t0])
        fu, fv = model.wind_uv(*fc[t])
        k = decay ** lead
        errs.append(_vec_err(model.wind_from_uv(fu + (bu - mu) * k, fv + (bv - mv) * k), o))
    return sum(errs) / len(errs) if errs else None


def report(payload: dict, obs: dict, facing: float, markdown: bool) -> str:
    engine = "MOTOR (" + " + ".join(f"{OM.WIND_WEIGHTS[k]:.0%} {m}" for k, m in OM.WIND_MODELS.items()) + ")"
    members = {k: s for k, m in OM.WIND_MODELS.items() if (s := series(payload, m))}
    rows = [(engine, score(mix(members, OM.WIND_WEIGHTS), obs, facing))] if members else []
    rows += [(m, score(s, obs, facing)) for m in CANDIDATES if (s := series(payload, m))]
    rows = sorted(((m, r) for m, r in rows if r), key=lambda x: x[1]["vector"])
    head = ("modelo", "horas", "erro vetor kt", "erro força kt", "viés kt", "tipo certo %")
    lines = []
    if markdown:
        lines += ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
        lines += [f"| {m} | {r['n']} | {r['vector']:.2f} | {r['mae']:.2f} | {r['bias']:+.2f} | {r['type']:.0f} |"
                  for m, r in rows]
    else:
        lines.append(f"{head[0]:42s} {head[1]:>5s} {head[2]:>13s} {head[3]:>13s} {head[4]:>8s} {head[5]:>12s}")
        lines += [f"{m:42s} {r['n']:5d} {r['vector']:13.2f} {r['mae']:13.2f} {r['bias']:+8.2f} {r['type']:12.0f}"
                  for m, r in rows]
    if members:
        fc = mix(members, OM.WIND_WEIGHTS)
        leads = [(k, nudged_error(fc, obs, k)) for k in range(1, Q.LIVE_NUDGE_MAX_LEAD_H + 1)]
        lines += ["", "Motor corrigido pelo METAR (erro do vetor, kt): "
                  + ", ".join(f"+{k} h {e:.2f}" for k, e in leads if e is not None)]
    return "\n".join(lines)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--station", default="SBST", choices=sorted(STATIONS))
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--facing", type=float, default=145.0, help="beach facing for the wind type (Maluf 145)")
    p.add_argument("--markdown", action="store_true", help="markdown table (for $GITHUB_STEP_SUMMARY)")
    a = p.parse_args(argv)
    end = datetime.now(timezone.utc).date() - timedelta(days=1)
    start = end - timedelta(days=a.days - 1)
    sess = make_session()
    try:
        obs = parse_metar(fetch_metar(sess, a.station, start, end + timedelta(days=1)))
        payload = fetch_models(sess, *STATIONS[a.station], start, end,
                               list(dict.fromkeys([*OM.WIND_MODELS.values(), *CANDIDATES])))
    except ProviderError as e:
        print(f"wind_skill: {e}", file=sys.stderr)
        return 1
    title = f"Vento previsto x METAR {a.station}, {start:%d/%m} a {end:%d/%m}, praia virada a {a.facing:.0f}°"
    print(("### " if a.markdown else "") + title + "\n")
    print(report(payload, obs, a.facing, a.markdown))
    return 0


if __name__ == "__main__":
    sys.exit(main())
