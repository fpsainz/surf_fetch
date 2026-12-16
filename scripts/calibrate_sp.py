#!/usr/bin/env python3
"""Offline calibration: our break height (Open-Meteo + engine) vs Waves and Surfline.

Runs on your machine; weekly in GitHub Actions for the 2 field-calibrated spots
(.github/workflows/weekly_calibration.yml). For every spot in spots.json that has a
source in scripts/calibration_sources.json it:

  1. computes our hourly forecast with the same code as the workflow (batched
     Open-Meteo + quality.evaluate_hour, i.e. directional attenuation, short-period
     loss and the spot's current height_factor);
  2. reads the other forecasts at the same valid times:
       - Waves: the structured JSON embedded in the spot page (`wf-chart__data`,
         3-hourly, spot-adjusted break height). robots.txt is checked first;
       - Surfline: KBYG surf min/max (best effort). From every network tested it answers
         a Cloudflare challenge (HTTP 403), also to a real headless Chromium. The block is
         recorded (report, status.json, Actions summary) and the run goes on; nothing
         tries to get around it (no browser impersonation, no borrowed cookies).
         --surfline-csv takes Surfline values read by hand in your own browser instead;
  3. appends the pairs to observations/referencias/pairs.csv (versioned: one row per
     spot/source/valid time; a collection is done once, at most twice) and writes
     calibration/comparison.csv (side by side: ours vs Waves vs Surfline per valid time),
     calibration/calibration_report.csv and calibration/status.json (what each source
     did), and prints the table: mean bias, MAE, median ratio and the suggested
     height_factor per spot. In GitHub Actions the same goes to the job summary.

Two suggestions per spot:
  - sugerido (absolute): current factor x median(ref / ours). Only meaningful if the
    reference measures the same thing we do. Waves does NOT: on the field-checked
    Maluf sessions of 2026-12-14 (observations/log.csv) the engine matched what was
    seen (0.49 / 0.42 m vs 0.45 / 0.50 m) and Waves said 1.0 / 0.9 m;
  - ancorado (default, --anchor morro-do-maluf): uses the reference only for the
    difference BETWEEN spots, normalized by the anchor's ratio, so the anchor (the spot
    calibrated against real observations) keeps its factor and the others move by how
    much more or less swell the reference gives them:
        factor = current x ratio_spot / ratio_anchor.

The suggestion is only printed: spots.json is never changed by this script.
Heights compared: the middle of our surf_min..surf_max vs Waves `height` (one number)
and vs the middle of Surfline's surf.min..max.

Politeness: one request at a time, --delay seconds (+ random jitter) between requests
to the same site, a plain User-Agent, and pages cached for --cache-hours.

  python scripts/calibrate_sp.py                       # every mapped spot, next 5 days
  python scripts/calibrate_sp.py --spots maresias,itamambuca --days 3
  python scripts/calibrate_sp.py --all-runs            # report over every run in pairs.csv
  python scripts/calibrate_sp.py --report-only         # same report, offline, no new collection
  python scripts/calibrate_sp.py --spots quebra-mar,morro-do-maluf --surfline-csv minhas_leituras.csv

--surfline-csv columns: spot,valid_local,surf_min,surf_max  (valid_local = "2026-12-16 09:00",
local time; read from the Surfline spot page in your browser).
Also accepted (scrapy_surfline output): spot,datetime,h_min_m,h_max_m (datetime in UTC-3).
"""
from __future__ import annotations

import argparse
import csv
import json
import logging
import os
import random
import re
import statistics
import sys
import time
import urllib.robotparser
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from surf import openmeteo, quality, surfline  # noqa: E402
from surf.http import ProviderError  # noqa: E402

log = logging.getLogger("calibrate")
USER_AGENT = "surf-fetch-calibration/1.0"
WAVES_BASE = "https://www.waves.com.br/surf/ondas/picos/sp/"
SOURCES_FILE = ROOT / "scripts" / "calibration_sources.json"
OUT_DIR = ROOT / "calibration"
# Pairs collected from Waves/Surfline: versioned, so a collection (done once, at most twice)
# is never repeated just to see the report again (--report-only reads it offline).
PAIRS_FILE = ROOT / "observations" / "referencias" / "pairs.csv"
MIN_H = 0.15          # pairs below this (either side) don't enter the ratio: noise dominates
MIN_PAIRS = 12        # fewer pairs than this: suggestion flagged as weak
FACTOR_RANGE = (0.3, 3.0)
PAIR_FIELDS = ["run_utc", "spot", "source", "valid_local", "lead_h",
               "ours_min", "ours_max", "ours_mid", "ref_min", "ref_max", "ref_mid"]
REPORT_FIELDS = ["spot", "region", "source", "pairs", "ours_mean", "ref_mean", "bias_m", "mae_m",
                 "ratio_median", "height_factor_now", "height_factor_suggested",
                 "height_factor_anchored", "note"]
DEFAULT_ANCHOR = "morro-do-maluf"  # the spot with field observations (observations/log.csv)


# ------------------------------------------------------------------ fetching
class Polite:
    """One session per site: robots.txt, delay + jitter between requests, page cache."""

    def __init__(self, delay: float, cache_dir: Path, cache_hours: float):
        self.delay, self.cache_dir, self.cache_s = delay, cache_dir, cache_hours * 3600
        self.sess = requests.Session()
        self.sess.headers.update({"User-Agent": USER_AGENT, "Accept-Language": "pt-BR,pt;q=0.9"})
        self.last: dict[str, float] = {}
        self.robots: dict[str, urllib.robotparser.RobotFileParser] = {}

    def allowed(self, url: str) -> bool:
        host = re.match(r"https?://[^/]+", url).group(0)
        if host not in self.robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.sess.get(f"{host}/robots.txt", timeout=20)
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
            except requests.RequestException:
                rp.parse([])
            self.robots[host] = rp
        return self.robots[host].can_fetch(USER_AGENT, url)

    def get_text(self, url: str, cache_key: str) -> str:
        path = self.cache_dir / f"{cache_key}.html"
        if path.exists() and time.time() - path.stat().st_mtime < self.cache_s:
            log.info("cache: %s", cache_key)
            return path.read_text(encoding="utf-8")
        if not self.allowed(url):
            raise ProviderError(f"robots.txt disallows {url}")
        host = re.match(r"https?://[^/]+", url).group(0)
        wait = self.last.get(host, 0) + self.delay + random.uniform(0, 2) - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            r = self.sess.get(url, timeout=40)
        except requests.RequestException as e:
            raise ProviderError(f"GET {url} failed: {e}") from e
        finally:
            self.last[host] = time.monotonic()
        if r.status_code != 200:
            raise ProviderError(f"GET {url} -> HTTP {r.status_code}")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(r.text, encoding="utf-8")
        return r.text


def _run_ts(run: str | None) -> float:
    """'2026-12-15T10:00Z' -> unix time; 0 if unreadable (so it falls out of any window)."""
    try:
        return datetime.strptime(run or "", "%Y-%m-%dT%H:%MZ").replace(tzinfo=timezone.utc).timestamp()
    except ValueError:
        return 0.0


def waves_run(page: str) -> str | None:
    """Model run behind a Waves page ("2026121500" = 15/12 00Z): tells how fresh it was."""
    m = re.search(r'"run":"(\d{10})"', page)
    return m.group(1) if m else None


def parse_waves(page: str, tz: str) -> dict[int, tuple[float, float]]:
    """Waves spot page -> {unix ts: (min, max)}; times in the page are local and naive."""
    m = re.search(r'<script type="application/json" class="wf-chart__data">(.*?)</script>', page, re.S)
    if not m:
        raise ProviderError("Waves page without wf-chart__data (layout changed?)")
    zone = ZoneInfo(tz)
    out = {}
    for row in json.loads(m.group(1)):
        h = row.get("height")
        if h is None or not row.get("time"):
            continue
        ts = int(datetime.fromisoformat(row["time"]).replace(tzinfo=zone).timestamp())
        out[ts] = (float(h), float(h))
    if not out:
        raise ProviderError("Waves page has an empty forecast")
    return out


def fetch_surfline(spot_id: str, days: int) -> dict[int, tuple[float, float]]:
    res = surfline.fetch(spot_id, days=min(days, 5))
    return {h["ts"]: (h["surf_min"], h["surf_max"]) for h in res["hours"]
            if h.get("surf_min") is not None and h.get("surf_max") is not None}


def ours(cfgs: dict[str, dict]) -> dict[str, dict[int, tuple[float, float]]]:
    """Our hourly (surf_min, surf_max) per spot, batched like the workflow."""
    pts = [{"key": k, "lat": c["lat"], "lon": c["lon"], "tz": c.get("tz", "America/Sao_Paulo"),
            "datum_offset": float(c.get("tide_datum_offset", 0.0))} for k, c in cfgs.items()]
    t0 = time.monotonic()
    raw = openmeteo.fetch_many(pts)
    log.warning("open-meteo: %d spots in %.1f s", len(pts), time.monotonic() - t0)
    out = {}
    for k, res in raw.items():
        if isinstance(res, ProviderError):
            log.warning("%s: open-meteo failed: %s", k, res)
            continue
        prof = quality.profile_from_cfg(cfgs[k])
        out[k] = {h["ts"]: (e["surf_min"], e["surf_max"])
                  for h in res["hours"] for e in [quality.evaluate_hour(h, prof, [])]}
    return out


# ------------------------------------------------------------------ analysis
def pairs_for(spot: str, source: str, mine: dict, ref: dict, now: float, days: float,
              tz: str, run: str, past_days: float = 0) -> list[dict]:
    """Pairs with lead_h = hours after `now` (the real run time). past_days > 0 also accepts
    hours before `now` (manual CSV of past observations): their lead_h is negative."""
    zone = ZoneInfo(tz)
    rows = []
    for ts in sorted(set(mine) & set(ref)):
        lead = (ts - now) / 3600
        if lead < -past_days * 24 or lead > days * 24:
            continue
        (a, b), (c, d) = mine[ts], ref[ts]
        rows.append({"run_utc": run, "spot": spot, "source": source,
                     "valid_local": datetime.fromtimestamp(ts, zone).strftime("%Y-%m-%d %H:%M"),
                     "lead_h": round(lead), "ours_min": round(a, 2), "ours_max": round(b, 2),
                     "ours_mid": round((a + b) / 2, 2), "ref_min": round(c, 2), "ref_max": round(d, 2),
                     "ref_mid": round((c + d) / 2, 2)})
    return rows


def summarize(rows: list[dict], cfg: dict, spot: str, source: str) -> dict:
    o = [float(r["ours_mid"]) for r in rows]
    f = [float(r["ref_mid"]) for r in rows]
    ratios = [b / a for a, b in zip(o, f) if a >= MIN_H and b >= MIN_H]
    now_f = float(cfg.get("height_factor", 1.0))
    ratio = statistics.median(ratios) if ratios else None
    sug = None if ratio is None else clamp_factor(now_f * ratio)
    note = "" if len(ratios) >= MIN_PAIRS else f"poucos pares ({len(ratios)} acima de {MIN_H} m)"
    return {"spot": spot, "region": cfg.get("region", ""), "source": source, "pairs": len(rows),
            "ours_mean": round(statistics.fmean(o), 2) if o else None,
            "ref_mean": round(statistics.fmean(f), 2) if f else None,
            "bias_m": round(statistics.fmean(b - a for a, b in zip(o, f)), 2) if o else None,
            "mae_m": round(statistics.fmean(abs(b - a) for a, b in zip(o, f)), 2) if o else None,
            "ratio_median": None if ratio is None else round(ratio, 2),
            "height_factor_now": now_f, "height_factor_suggested": sug,
            "height_factor_anchored": None, "note": note}


def clamp_factor(x: float) -> float:
    return round(min(max(x, FACTOR_RANGE[0]), FACTOR_RANGE[1]), 2)


def anchor(report: list[dict], key: str | None) -> str | None:
    """Fill height_factor_anchored = now x ratio / ratio_anchor (same source). Returns a
    warning when the anchor has no usable ratio."""
    if not key:
        return None
    ref = {r["source"]: r["ratio_median"] for r in report if r["spot"] == key and r["ratio_median"]}
    if not ref:
        return f"âncora {key} sem razão utilizável: coluna 'ancorado' vazia"
    for r in report:
        if r["ratio_median"] and r["source"] in ref:
            r["height_factor_anchored"] = clamp_factor(r["height_factor_now"] * r["ratio_median"] / ref[r["source"]])
    return None


def combined(summaries: list[dict], cfg: dict, spot: str) -> dict | None:
    """All sources together: median of the per-source suggestions, weighted by pairs."""
    ok = [s for s in summaries if s["height_factor_suggested"] is not None]
    if len(ok) < 2:
        return None
    weighted = sorted(x for s in ok for x in [s["height_factor_suggested"]] * s["pairs"])
    return {"spot": spot, "region": cfg.get("region", ""), "source": "todas",
            "pairs": sum(s["pairs"] for s in ok), "ours_mean": None, "ref_mean": None,
            "bias_m": None, "mae_m": None, "ratio_median": None,
            "height_factor_now": float(cfg.get("height_factor", 1.0)),
            "height_factor_suggested": round(statistics.median(weighted), 2),
            "height_factor_anchored": None, "note": ""}


def print_table(report: list[dict]):
    cols = [("spot", 26), ("source", 8), ("pairs", 5), ("ours_mean", 9), ("ref_mean", 8),
            ("bias_m", 7), ("mae_m", 6), ("ratio_median", 6), ("height_factor_now", 7),
            ("height_factor_suggested", 9), ("height_factor_anchored", 8)]
    heads = {"ours_mean": "nosso", "ref_mean": "ref", "bias_m": "viés", "mae_m": "MAE",
             "ratio_median": "razão", "height_factor_now": "fator", "height_factor_suggested": "absoluto",
             "height_factor_anchored": "ancorado",
             "pairs": "pares", "source": "fonte", "spot": "pico"}
    print("  ".join(f"{heads[c]:>{w}}" if c != "spot" else f"{heads[c]:<{w}}" for c, w in cols) + "  obs")
    for r in report:
        cells = []
        for c, w in cols:
            v = r.get(c)
            v = "-" if v is None else (f"{v:.2f}" if isinstance(v, float) else str(v))
            cells.append(f"{v:<{w}}" if c == "spot" else f"{v:>{w}}")
        print("  ".join(cells) + ("  " + r["note"] if r.get("note") else ""))


def read_manual(path: Path, tz: str = "America/Sao_Paulo") -> dict[str, dict[int, tuple[float, float]]]:
    """Hand-read reference values: {spot: {ts: (min, max)}} from spot,valid_local,surf_min,surf_max."""
    zone = ZoneInfo(tz)
    out: dict[str, dict[int, tuple[float, float]]] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            when = (r.get("valid_local") or r["datetime"]).strip()
            lo = r.get("surf_min") or r["h_min_m"]
            hi = r.get("surf_max") or r["h_max_m"]
            ts = int(datetime.strptime(when, "%Y-%m-%d %H:%M").replace(tzinfo=zone).timestamp())
            out.setdefault(r["spot"].strip(), {})[ts] = (float(lo), float(hi))
    return out


COMPARE_FIELDS = ["spot", "valid_local", "lead_h", "ours_min", "ours_max", "waves",
                  "surfline_min", "surfline_max"]


def comparison(rows: list[dict]) -> list[dict]:
    """One line per spot/valid time with every source side by side (blank = no value)."""
    by: dict[tuple[str, str], dict] = {}
    for r in rows:
        line = by.setdefault((r["spot"], r["valid_local"]), {
            "spot": r["spot"], "valid_local": r["valid_local"], "lead_h": r["lead_h"],
            "ours_min": r["ours_min"], "ours_max": r["ours_max"]})
        if r["source"] == "waves":
            line["waves"] = r["ref_mid"]
        elif r["source"] == "surfline":
            line["surfline_min"], line["surfline_max"] = r["ref_min"], r["ref_max"]
    return [by[k] for k in sorted(by)]


def markdown_summary(report: list[dict], status: dict, comp: list[dict]) -> str:
    """Job summary for GitHub Actions."""
    md = ["## Calibração: nosso motor × Waves × Surfline", ""]
    for name, st in status["sources"].items():
        md.append(f"- **{name}**: {st}")
    md += ["", "| pico | fonte | pares | nosso | ref | viés | razão | fator | ancorado |",
           "|---|---|---|---|---|---|---|---|---|"]
    for r in report:
        f = [r["spot"], r["source"], r["pairs"], r["ours_mean"], r["ref_mean"], r["bias_m"],
             r["ratio_median"], r["height_factor_now"], r["height_factor_anchored"]]
        md.append("| " + " | ".join("-" if v is None else str(v) for v in f) + " |")
    days = [c for c in comp if c["valid_local"].endswith(("06:00", "09:00", "12:00", "15:00"))][:16]
    if days:
        md += ["", "Amostra lado a lado (m):", "",
               "| pico | horário | nosso | Waves | Surfline |", "|---|---|---|---|---|"]
        for c in days:
            sl = f"{c['surfline_min']}–{c['surfline_max']}" if c.get("surfline_min") is not None else "-"
            md.append(f"| {c['spot']} | {c['valid_local']} | {c['ours_min']}–{c['ours_max']} | "
                      f"{c.get('waves', '-')} | {sl} |")
    md += ["", "_Nada foi alterado no spots.json._"]
    return "\n".join(md) + "\n"


# ------------------------------------------------------------------ main
def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--spots", help="comma-separated spot keys (default: every mapped spot)")
    p.add_argument("--sources", default="waves,surfline", help="waves,surfline (default both)")
    p.add_argument("--days", type=float, default=5, help="compare valid times up to N days ahead (5)")
    p.add_argument("--delay", type=float, default=6.0, help="seconds between requests to a site (6)")
    p.add_argument("--cache-hours", type=float, default=3.0, help="reuse downloaded pages this long (3)")
    p.add_argument("--all-runs", action="store_true", help="report over every run kept in pairs.csv")
    p.add_argument("--since-days", type=float, default=56,
                   help="--all-runs/--report-only: only pairs collected in the last N days (56). "
                        "Older pairs were computed by an older engine/height_factor; 0 = all")
    p.add_argument("--report-only", action="store_true",
                   help="no network at all: rebuild the report from the pairs already collected (--pairs)")
    p.add_argument("--pairs", type=Path, default=PAIRS_FILE,
                   help="collected pairs, appended by each collection (default observations/referencias/pairs.csv)")
    p.add_argument("--anchor", default=DEFAULT_ANCHOR,
                   help=f"spot calibrated by field observations ({DEFAULT_ANCHOR}); 'none' disables")
    p.add_argument("--surfline-csv", type=Path,
                   help="Surfline values read by hand (spot,valid_local,surf_min,surf_max) instead of the API")
    p.add_argument("--out", type=Path, default=OUT_DIR)
    p.add_argument("-v", "--verbose", action="store_true")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    if args.delay < 3:
        p.error("--delay below 3 s is not polite to the sites")

    spots = {k: v for k, v in json.loads((ROOT / "spots.json").read_text()).items() if not k.startswith("_")}
    sources = {k: v for k, v in json.loads(SOURCES_FILE.read_text()).items() if not k.startswith("_")}
    wanted = args.spots.split(",") if args.spots else [k for k in spots if k in sources]
    unknown = [k for k in wanted if k not in spots]
    if unknown:
        p.error(f"unknown spots: {', '.join(unknown)}")
    use = set(args.sources.split(","))
    cfgs = {k: spots[k] for k in wanted}

    t_start = time.monotonic()
    run = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    now = time.time()
    if args.report_only and not args.pairs.exists():
        p.error(f"--report-only: {args.pairs} does not exist yet (run one collection first)")
    mine = {} if args.report_only else ours(cfgs)  # report-only: no request to any site
    web = Polite(args.delay, args.out / "cache", args.cache_hours)
    manual = read_manual(args.surfline_csv) if args.surfline_csv else None
    surfline_blocked = "surfline" not in use or manual is not None
    if args.report_only:
        use = set()
    status = {"run_utc": run, "spots": list(cfgs), "sources": {
        "waves": "desativado" if "waves" not in use else "ok",
        "surfline": ("desativado" if "surfline" not in use else
                     f"leitura manual ({args.surfline_csv.name})" if manual is not None else "ok")}}
    waves_errors, surfline_pairs, waves_runs = [], 0, set()
    new_rows = []
    for k, cfg in cfgs.items():
        if k not in mine:
            continue
        src = sources.get(k, {})
        tz = cfg.get("tz", "America/Sao_Paulo")
        if "waves" in use and src.get("waves"):
            try:
                page = web.get_text(WAVES_BASE + src["waves"].strip("/") + "/",
                                    f"waves_{src['waves'].replace('/', '__')}")
                new_rows += pairs_for(k, "waves", mine[k], parse_waves(page, tz), now, args.days, tz, run)
                if (wr := waves_run(page)):
                    waves_runs.add(wr)
            except ProviderError as e:
                waves_errors.append(f"{k}: {e}")
                log.warning("%s: waves: %s", k, e)
        if manual is not None and "surfline" in use and k in manual:
            got = pairs_for(k, "surfline", mine[k], manual[k], now, 16, tz, run, past_days=14)
            surfline_pairs += len(got)
            new_rows += got
        elif not surfline_blocked and src.get("surfline"):
            try:
                ref = fetch_surfline(src["surfline"], int(args.days) + 1)
                got = pairs_for(k, "surfline", mine[k], ref, now, args.days, tz, run)
                surfline_pairs += len(got)
                new_rows += got
                time.sleep(args.delay)
            except ProviderError as e:
                surfline_blocked = True
                blocked = "403" in str(e) or "Cloudflare" in str(e)
                status["sources"]["surfline"] = (
                    f"bloqueado ({'HTTP 403, desafio do Cloudflare' if blocked else e}); "
                    "seguiu só com o Waves")
                log.warning("surfline: %s -> no more Surfline requests this run", e)
    if waves_errors:
        status["sources"]["waves"] = f"falhou em {len(waves_errors)}: " + "; ".join(waves_errors)[:300]
    if waves_runs and status["sources"]["waves"] == "ok":
        status["sources"]["waves"] = f"ok (rodada {', '.join(sorted(waves_runs))}Z)"
    if args.report_only:
        status["sources"] = {s: f"sem coleta nova (--report-only, pares de {args.pairs.name})"
                             for s in ("waves", "surfline")}
    elif status["sources"]["surfline"] == "ok" and not surfline_pairs:
        status["sources"]["surfline"] = "sem spotId do Surfline para estes picos"

    args.out.mkdir(parents=True, exist_ok=True)
    pairs_path = args.pairs
    if new_rows:  # only what was really collected is kept (no empty or invented rows)
        pairs_path.parent.mkdir(parents=True, exist_ok=True)
        fresh = not pairs_path.exists()
        with pairs_path.open("a", newline="") as fh:
            w = csv.DictWriter(fh, PAIR_FIELDS)
            if fresh:
                w.writeheader()
            w.writerows(new_rows)
    # This run's pairs alone, for the workflow job that commits them (scripts/persist_pairs.py).
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "new_pairs.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, PAIR_FIELDS)
        w.writeheader()
        w.writerows(new_rows)
    rows = new_rows
    if args.all_runs or args.report_only:
        with pairs_path.open() as fh:
            rows = [r for r in csv.DictReader(fh) if r["spot"] in cfgs]
        if args.since_days > 0:
            cut = datetime.now(timezone.utc).timestamp() - args.since_days * 86400
            rows = [r for r in rows if _run_ts(r.get("run_utc")) >= cut]

    report = []
    for k, cfg in cfgs.items():
        per_src = [summarize(rs, cfg, k, s) for s in ("waves", "surfline")
                   if (rs := [r for r in rows if r["spot"] == k and r["source"] == s])]
        report += per_src
        if (c := combined(per_src, cfg, k)):
            report.append(c)
    anchor_key = None if args.anchor == "none" else args.anchor
    if anchor_key and anchor_key not in cfgs:
        cfgs_note = f"âncora {anchor_key} fora desta execução (use --spots incluindo ela)"
    else:
        cfgs_note = anchor(report, anchor_key)
    with (args.out / "calibration_report.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, REPORT_FIELDS)
        w.writeheader()
        w.writerows(report)
    comp = comparison(rows if args.report_only else new_rows)
    with (args.out / "comparison.csv").open("w", newline="") as fh:
        w = csv.DictWriter(fh, COMPARE_FIELDS)
        w.writeheader()
        w.writerows(comp)
    (args.out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=1))
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as fh:
            fh.write(markdown_summary(report, status, comp))

    print_table(report)
    print(f"\n{len(new_rows)} pares novos, {len(report)} linhas no relatório, "
          f"{time.monotonic() - t_start:.0f} s. Arquivos: {pairs_path}, {args.out / 'calibration_report.csv'}")
    for name, st in status["sources"].items():
        print(f"{name}: {st}")
    if cfgs_note:
        print(cfgs_note)
    elif anchor_key:
        print(f"ancorado = relativo a {anchor_key} (o pico conferido com observações na água); "
              "absoluto = igualar a fonte, que no Waves mede ~2x o que se vê.")
    print("Nada foi alterado no spots.json: copie o height_factor à mão se concordar.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
