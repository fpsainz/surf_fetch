#!/usr/bin/env python3
"""Fill the machine columns of observations/log.csv from trustworthy sources.

For every row (one video observation) it fills, without touching what a person
typed:

  pred_*         the forecast the site had actually published before the
                 observation: the last run in the Pages history
                 (history/forecasts_YYYY-MM.jsonl, only spots with history: true)
                 and the 3 h block that contains the observation time;
  pred_run       when that run happened, or "backtest" for rows whose pred_*
                 came from observations/tools/backtest.py (no history yet);
  wind_obs_*     the METAR of the spot's station (spots.json "metar") closest to
                 the observation, at most 40 min away, classified against the
                 beach "facing" with the same rule as the engine;
  wind_src       which report it was ("METAR SBST 151600Z").

size_src (fala / frame / fala+frame / estimativa) and obs_conf (alta / media /
baixa) are typed by hand during review; the script only adds empty columns.

Rows that already have pred_run / wind_src are kept unless --force (pred_*,
wind_obs_*) is given. aviationweather.gov keeps only the last days of METARs,
so run this soon after the videos; older rows simply keep empty wind_obs_*.

  .venv/bin/python -m scripts.obs_match                # fill observations/log.csv
  .venv/bin/python -m scripts.obs_match --dry-run      # show, don't write
  .venv/bin/python -m scripts.obs_match --force        # recompute pred_* and METAR
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import math
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from surf import metar, model  # noqa: E402
from surf.http import API_HEADERS, make_session  # noqa: E402
from surf.quality import WIND_PT  # noqa: E402

LOG = ROOT / "observations" / "log.csv"
PAGES = "https://fpsainz.github.io/surf_fetch/history/forecasts_{ym}.jsonl"
BLOCK_S = 3 * 3600
METAR_WINDOW_S = 40 * 60
METAR_MAX_HOURS = 360  # the API refuses longer look-backs; older data is gone anyway

BASE_COLS = ["obs_local", "spot", "size_min_m", "size_max_m", "score_0_10", "wind_obs",
             "tide_obs", "note", "source", "pred_surf_min_m", "pred_surf_max_m",
             "pred_score", "pred_wind"]
NEW_COLS = ["pred_run", "wind_obs_dir", "wind_obs_kt", "wind_obs_gust", "wind_obs_type",
            "wind_src", "size_src", "obs_conf"]
COLS = BASE_COLS + NEW_COLS
PRED_COLS = ["pred_surf_min_m", "pred_surf_max_m", "pred_score", "pred_wind"]
WIND_COLS = ["wind_obs_dir", "wind_obs_kt", "wind_obs_gust", "wind_obs_type", "wind_src"]
TYPE_PT = {**WIND_PT, None: ""}


def obs_ts(row: dict) -> int:
    """obs_local carries its offset ("2026-12-14T05:00-03:00"); one typed without it is
    São Paulo time, not the time zone of whatever machine runs this."""
    dt = datetime.fromisoformat(row["obs_local"])
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=ZoneInfo("America/Sao_Paulo"))
    return int(dt.timestamp())


def fmt_num(x, nd=2) -> str:
    if x is None:
        return ""
    r = round(float(x), nd)
    return str(int(r)) if r == int(r) else str(r)


def wind_label(wtype: str | None, kt) -> str:
    if kt is None:
        return ""
    name = WIND_PT.get(wtype, "")
    return f"{name} {round(kt)}kt".strip()


# ---------------------------------------------------------------- forecast history

def parse_history(lines) -> list[dict]:
    out = []
    for ln in lines:
        ln = ln.strip()
        if not ln:
            continue
        try:
            d = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if isinstance(d, dict) and d.get("run") and d.get("spot"):
            out.append(d)
    return out


def emitted_prediction(history: list[dict], spot: str, ts: int, cols: list[str]) -> dict | None:
    """Last run before ts for spot, and its block containing ts."""
    runs = [d for d in history if d["spot"] == spot and d["run"] <= ts]
    for d in sorted(runs, key=lambda d: d["run"], reverse=True):
        for b in d.get("b") or []:
            blk = dict(zip(cols, b))
            start = blk.get("ts")
            if start is not None and start <= ts < start + BLOCK_S:
                return {"run": d["run"], **blk}
        # newest run has no block for ts (e.g. ts beyond its 4 blocks): try older
    return None


def load_history(months: set[str], sess, local_dir: Path | None = None) -> list[dict]:
    lines: list[str] = []
    for ym in sorted(months):
        try:
            r = sess.get(PAGES.format(ym=ym), timeout=30)
            if r.status_code == 200:
                lines += r.text.splitlines()
            else:
                print(f"histórico {ym}: HTTP {r.status_code}", file=sys.stderr)
        except Exception as e:  # network: fall back to the local copy only
            print(f"histórico {ym}: {e}", file=sys.stderr)
        if local_dir:
            p = local_dir / f"forecasts_{ym}.jsonl"
            if p.exists():
                lines += p.read_text().splitlines()
    seen, out = set(), []
    for d in parse_history(lines):
        k = (d["run"], d["spot"])
        if k not in seen:
            seen.add(k)
            out.append(d)
    return out


# ---------------------------------------------------------------- METAR

def metar_reports(payload, icao: str) -> list[dict]:
    out = []
    for r in payload or []:
        o = metar.parse([r], icao)
        if o:
            out.append(o)
    return out


def nearest_metar(reports: list[dict], ts: int, window_s: int = METAR_WINDOW_S) -> dict | None:
    cands = [r for r in reports if abs(r["obs_ts"] - ts) <= window_s]
    return min(cands, key=lambda r: abs(r["obs_ts"] - ts)) if cands else None


def fetch_metars(icao: str, oldest_ts: int, sess, now: float | None = None) -> list[dict]:
    now = now or time.time()
    hours = math.ceil((now - oldest_ts) / 3600) + 2
    if hours > METAR_MAX_HOURS:
        hours = METAR_MAX_HOURS
    r = sess.get(metar.URL, params={"ids": icao, "format": "json", "hours": hours}, timeout=30)
    r.raise_for_status()
    return metar_reports(r.json() if r.text.strip() else [], icao)


def metar_id(raw: str | None, icao: str, ts: int) -> str:
    parts = (raw or "").split()
    stamp = next((p for p in parts if p.endswith("Z") and len(p) == 7), None)
    return f"METAR {icao} {stamp or datetime.fromtimestamp(ts, timezone.utc).strftime('%d%H%MZ')}"


def wind_fields(rep: dict, facing: float | None) -> dict:
    kt, d = rep["kt"], rep["dir"]
    if kt == 0:
        wtype = "calmo"
    elif d is None:
        wtype = "variável"
    else:
        wtype = TYPE_PT[model.wind_type(d, facing)]
    return {"wind_obs_dir": fmt_num(d, 0), "wind_obs_kt": fmt_num(kt, 0),
            "wind_obs_gust": fmt_num(rep.get("gust"), 0), "wind_obs_type": wtype,
            "wind_src": metar_id(rep.get("raw"), rep["icao"], rep["obs_ts"])}


# ---------------------------------------------------------------- driver

def fill(rows: list[dict], spots: dict, history: list[dict], metars: dict[str, list[dict]],
         tz_default: str, force: bool = False, block_cols=None) -> list[str]:
    """Mutates rows; returns a human log of what changed."""
    from scripts.pages import BLOCK_COLUMNS
    block_cols = block_cols or BLOCK_COLUMNS
    log = []
    for row in rows:
        for c in COLS:
            row.setdefault(c, "")
            if row[c] is None:
                row[c] = ""
        cfg = spots.get(row["spot"], {})
        ts = obs_ts(row)
        tag = f"{row['obs_local']} {row['spot']}"

        if force or not row["pred_run"]:
            p = emitted_prediction(history, row["spot"], ts, block_cols)
            if p:
                tz = ZoneInfo(cfg.get("tz", tz_default))
                row.update({
                    "pred_surf_min_m": fmt_num(p.get("h_min")),
                    "pred_surf_max_m": fmt_num(p.get("h_max")),
                    "pred_score": fmt_num(p.get("score"), 1),
                    "pred_wind": wind_label(p.get("wind_type"), p.get("wind_kt")),
                    "pred_run": datetime.fromtimestamp(p["run"], tz).isoformat(timespec="minutes"),
                })
                log.append(f"{tag}: previsão publicada {row['pred_run']} -> "
                           f"{row['pred_surf_min_m']}-{row['pred_surf_max_m']} m, "
                           f"nota {row['pred_score']}, {row['pred_wind']}")
            elif any(row[c] for c in PRED_COLS):
                row["pred_run"] = row["pred_run"] or "backtest"
                log.append(f"{tag}: sem histórico publicado; mantém pred_* ({row['pred_run']})")
            else:
                log.append(f"{tag}: sem histórico publicado nem backtest")

        if force or not row["wind_src"]:
            icao = cfg.get("metar")
            rep = nearest_metar(metars.get(icao, []), ts) if icao else None
            if rep:
                row.update(wind_fields(rep, cfg.get("facing")))
                log.append(f"{tag}: {row['wind_src']} -> {row['wind_obs_dir'] or '-'}° "
                           f"{row['wind_obs_kt']} kt ({row['wind_obs_type']})")
            else:
                log.append(f"{tag}: sem METAR {icao or '(spot sem estação)'} a ±40 min")
    return log


def read_log(path: Path) -> list[dict]:
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def write_log(rows: list[dict], path: Path | None = None) -> str:
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=COLS, lineterminator="\n", extrasaction="ignore")
    w.writeheader()
    for r in sorted(rows, key=obs_ts):
        w.writerow({c: r.get(c, "") for c in COLS})
    if path:
        path.write_text(buf.getvalue())
    return buf.getvalue()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--log", type=Path, default=LOG)
    ap.add_argument("--force", action="store_true", help="recompute pred_* and METAR of every row")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args(argv)

    rows = read_log(a.log)
    spots = json.loads((ROOT / "spots.json").read_text())
    tz_default = "America/Sao_Paulo"
    sess = make_session(API_HEADERS)

    months = {datetime.fromisoformat(r["obs_local"]).strftime("%Y-%m") for r in rows}
    history = load_history(months, sess, ROOT / "output" / "history")
    need_wind = [r for r in rows if a.force or not r.get("wind_src")]
    metars: dict[str, list[dict]] = {}
    for icao in {spots.get(r["spot"], {}).get("metar") for r in need_wind} - {None}:
        oldest = min(obs_ts(r) for r in need_wind if spots.get(r["spot"], {}).get("metar") == icao)
        try:
            metars[icao] = fetch_metars(icao, oldest, sess)
        except Exception as e:
            print(f"METAR {icao}: {e}", file=sys.stderr)

    for line in fill(rows, spots, history, metars, tz_default, force=a.force):
        print(line)
    text = write_log(rows, None if a.dry_run else a.log)
    if a.dry_run:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
