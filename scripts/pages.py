#!/usr/bin/env python3
"""GitHub Pages state for surf_fetch: restore, history, status, index.

A Pages deploy (upload-pages-artifact) REPLACES the whole site, so everything that
must survive between runs is pulled back from the live site first:

  restore   download the last published spot files, status.json and every month
            of history/ into output/. A spot file that can't be fetched is only a
            warning; a history file that can't be fetched (network/5xx) ABORTS, so
            a truncated history is never published over the good one.
  finalize  after surf_fetch ran: append one compact JSON line per freshly
            fetched spot with "history": true to history/forecasts_YYYY-MM.jsonl,
            write status.json and spots_index.json, build index.html.

History stays out of the git repo (and out of `main`): it only lives on Pages.
Stdlib only, so it runs before/without the project's dependencies.
"""
from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import build_index  # noqa: E402

SPOT_FILES = ("forecast.json", "forecast.png", "forecast.bin",
              "forecast_14d.png", "forecast_14d.bin",
              "weather.png", "weather.bin")
HISTORY_DIR = "history"
HISTORY_INDEX = f"{HISTORY_DIR}/index.json"
HISTORY_NAME = re.compile(r"^forecasts_\d{4}-\d{2}\.jsonl$")  # the only names we ever write
RESTORE_WORKERS = 8  # spot files are independent: ~30 spots x 7 files in parallel
DOWNLOAD_TRIES = 3   # a transient 5xx/429/timeout from Pages is retried before it counts
DOWNLOAD_BACKOFF_S = 2.0
SPOTS_INDEX = "spots_index.json"
STALE_MIN = 180      # data older than this is flagged (hourly schedule -> 3 missed runs)
FAIL_ALERT = 3       # consecutive failed fetches that deserve attention
TZ = "America/Sao_Paulo"
BLOCK_COLUMNS = ["ts", "h_min", "h_max", "period", "swell_dir", "wind_kt", "wind_dir",
                 "wind_type", "score", "confidence"]


class RestoreError(RuntimeError):
    pass


def spot_keys(spots_file: Path) -> list[str]:
    return [k for k in json.loads(spots_file.read_text()) if not k.startswith("_")]


def history_keys(spots_file: Path) -> list[str]:
    """Spots with "history": true (the field-calibrated ones): only they get history lines."""
    return [k for k, v in json.loads(spots_file.read_text()).items()
            if not k.startswith("_") and isinstance(v, dict) and v.get("history")]


def _transient(e: Exception) -> bool:
    if isinstance(e, urllib.error.HTTPError):
        return e.code == 429 or e.code >= 500
    return isinstance(e, (urllib.error.URLError, TimeoutError, ConnectionError))


def download(base_url: str, rel: str, dest: Path, timeout: float = 20,
             tries: int = DOWNLOAD_TRIES, sleep=time.sleep) -> bool:
    """True if saved, False if the site doesn't have it (404). Other errors raise, after
    DOWNLOAD_TRIES attempts for transient ones (5xx, 429, timeouts, connection errors).
    A query string busts the Pages CDN cache (max-age=600)."""
    for attempt in range(1, tries + 1):
        url = f"{base_url.rstrip('/')}/{rel}?cb={int(time.time())}"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "surf-fetch/1.0"}),
                                        timeout=timeout) as r:
                data = r.read()
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return False
            if attempt == tries or not _transient(e):
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == tries or not _transient(e):
                raise
        sleep(DOWNLOAD_BACKOFF_S * attempt)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    return True


def _warn(msg: str):
    print(f"::warning::{msg}" if os.environ.get("GITHUB_ACTIONS") else f"WARNING: {msg}", file=sys.stderr)


def restore(base_url: str, outdir: Path, spots_file: Path, fetch=download,
            allow_empty_history: bool = False) -> dict:
    """A missing history index (404) only means "first run" when the site has no
    status.json either: a site that was already published but answers 404 for the index
    (transient Pages/CDN error, wrong base URL) aborts, so an empty history never replaces
    the real one. allow_empty_history=True overrides that, for a deliberate fresh start."""
    got = {"spot_files": 0, "history_files": 0}

    def one(rel: str) -> bool:
        try:
            return bool(fetch(base_url, rel, outdir / rel))
        except Exception as e:  # noqa: BLE001 - a missing preview is not fatal
            _warn(f"restore {rel} failed: {e}")
            return False
    rels = [f"{key}/{f}" for key in spot_keys(spots_file) for f in SPOT_FILES]
    with concurrent.futures.ThreadPoolExecutor(RESTORE_WORKERS) as pool:
        got["spot_files"] = sum(pool.map(one, rels))
    try:
        site_published = bool(fetch(base_url, "status.json", outdir / "status.json"))
    except Exception as e:  # noqa: BLE001
        _warn(f"restore status.json failed: {e}")
        site_published = True  # unknown: assume there is a history to protect

    try:
        has_index = fetch(base_url, HISTORY_INDEX, outdir / HISTORY_INDEX)
    except Exception as e:  # noqa: BLE001
        raise RestoreError(f"history index unreachable ({e}); refusing to publish a truncated history") from e
    if not has_index:
        if site_published and not allow_empty_history:
            raise RestoreError("history index missing (404) on a site that was already published; "
                               "refusing to replace the history with an empty one "
                               "(use --allow-empty-history to start over on purpose)")
        return got  # first run: no history yet
    try:
        index = json.loads((outdir / HISTORY_INDEX).read_text())
    except ValueError as e:
        raise RestoreError(f"history index is not valid JSON ({e}); refusing to publish a truncated history") from e
    kept = []
    for name in index.get("files", []):
        if not isinstance(name, str) or not HISTORY_NAME.match(name):
            _warn(f"history index lists an invalid file name {name!r}; dropping it")
            continue
        try:
            if fetch(base_url, f"{HISTORY_DIR}/{name}", outdir / HISTORY_DIR / name):
                kept.append(name)
                got["history_files"] += 1
            else:
                _warn(f"history file {name} listed but missing on Pages; dropping it from the index")
        except Exception as e:  # noqa: BLE001
            raise RestoreError(f"history file {name} unreachable ({e}); refusing to publish a truncated history") from e
    index["files"] = kept
    (outdir / HISTORY_INDEX).write_text(json.dumps(index, indent=1))
    return got


# -------------------------------------------------------------------- history
def history_line(key: str, fc: dict, run_ts: int) -> dict:
    def win(w):
        return [w["window"], w["score"], w["rating"]] if w else None
    return {
        "run": run_ts, "spot": key, "upd": fc.get("updated_ts"), "src": fc.get("source"),
        "conf": fc.get("confidence"), "wind": fc.get("wind_source"), "tide": fc.get("tide_source"),
        "b": [[b.get(c) for c in BLOCK_COLUMNS] for b in fc.get("blocks", [])],
        "best": [win(fc.get("best_window_today")), win(fc.get("best_window_tomorrow"))],
        "tides": [[t["ts"], t["type"], t["h"]] for t in fc.get("tides", [])],
        "alert": alert_row(fc.get("swell_alert")),
        "days": [[e.get("date"), e.get("surf_max"), e.get("best_score")] for e in fc.get("daily_forecast") or []],
    }


def alert_row(a: dict | None) -> list | None:
    return [a.get("ts"), a.get("h_min"), a.get("h_max"), a.get("period"), a.get("direction_cardinal"),
            a.get("score"), a.get("rating")] if a else None


def _load(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return None


def _hour_key(line: str):
    """(spot, clock hour of the run) of a history line, or the line itself if unreadable
    (kept as is: never drop data we don't understand)."""
    try:
        row = json.loads(line)
        return (row["spot"], int(row["run"]) // 3600)
    except (ValueError, KeyError, TypeError):
        return line


def append_history(outdir: Path, keys: list[str], run_start: int, now: datetime) -> list[str]:
    """Add a line for each spot fetched in this run (updated_ts >= run_start), keeping at
    most one line per spot and clock hour: the newest. A second run in the same hour (late
    GitHub schedule after the watchdog's dispatch) replaced the first one on Pages, and
    obs_match looks for the last forecast published before each observation. Older
    duplicates already in the file are removed the same way."""
    month = now.astimezone(ZoneInfo(TZ)).strftime("%Y-%m")
    name = f"forecasts_{month}.jsonl"
    path = outdir / HISTORY_DIR / name
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        old = [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    except OSError:
        old = []
    new, appended = [], []
    for key in keys:
        fc = _load(outdir / key / "forecast.json")
        if fc and (fc.get("updated_ts") or 0) >= run_start:
            new.append(json.dumps(history_line(key, fc, int(now.timestamp())),
                                  ensure_ascii=False, separators=(",", ":")))
            appended.append(key)
    rows: dict = {}  # insertion order = time order; a newer line of the same hour wins
    for ln in old + new:
        k = _hour_key(ln)
        rows.pop(k, None)
        rows[k] = ln
    tmp = path.with_suffix(".tmp")
    tmp.write_text("".join(ln + "\n" for ln in rows.values()), encoding="utf-8")
    tmp.replace(path)
    index = _load(outdir / HISTORY_INDEX) or {}
    files = sorted(set(index.get("files", [])) | {name})
    (outdir / HISTORY_INDEX).write_text(json.dumps({
        "files": files,
        "line": {"run": "unix time of the run", "upd": "forecast updated_ts", "b": BLOCK_COLUMNS,
                 "best": "[today, tomorrow] as [window, score, rating]", "tides": "[ts, type, h]",
                 "alert": "swell alert peak [ts, h_min, h_max, period, dir, score, rating] or null",
                 "days": "14-day outlook [dd/mm, surf_max, best_score] (null beyond the wave horizon)"},
    }, indent=1))
    return appended


# --------------------------------------------------------------------- status
def write_status(outdir: Path, keys: list[str], run_start: int, now: datetime) -> dict:
    prev = _load(outdir / "status.json") or {}
    prev_spots = prev.get("spots", {})
    now_ts = int(now.timestamp())
    spots, warnings = {}, []
    for key in keys:
        fc = _load(outdir / key / "forecast.json")
        p = prev_spots.get(key, {})
        fresh = bool(fc) and (fc.get("updated_ts") or 0) >= run_start
        fails = 0 if fresh else int(p.get("consecutive_failures", 0)) + 1
        s = {"ok_this_run": fresh, "consecutive_failures": fails,
             "last_ok_ts": now_ts if fresh else p.get("last_ok_ts")}
        if fc:
            upd = fc.get("updated_ts")
            age = round((now_ts - upd) / 60) if isinstance(upd, (int, float)) else None
            s.update(updated=fc.get("updated"), age_min=age,
                     source=fc.get("source"), confidence=fc.get("confidence"),
                     wind_source=fc.get("wind_source"))
            if age is None:
                warnings.append(f"{key}: forecast.json sem updated_ts")
            elif age > STALE_MIN:
                warnings.append(f"{key}: dados com {age // 60} h")
        else:
            warnings.append(f"{key}: sem dados publicados")
        if not fresh:
            msg = f"{key}: coleta falhou nesta execução"
            warnings.append(msg + (f" ({fails} seguidas)" if fails >= FAIL_ALERT else ""))
        spots[key] = s
    all_ok = all(s["ok_this_run"] for s in spots.values())
    last_ok = now_ts if all_ok else prev.get("last_success_ts")
    status = {
        "generated": now.astimezone(ZoneInfo(TZ)).replace(microsecond=0).isoformat(),
        "generated_ts": now_ts,
        "last_success_ts": last_ok,
        "last_success": (datetime.fromtimestamp(last_ok, ZoneInfo(TZ)).isoformat() if last_ok else None),
        "run_url": _run_url(),
        "spots": spots,
        "warnings": warnings,
    }
    (outdir / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=1))
    return status


def _run_url() -> str | None:
    e = os.environ
    if e.get("GITHUB_RUN_ID") and e.get("GITHUB_REPOSITORY"):
        return f"{e.get('GITHUB_SERVER_URL', 'https://github.com')}/{e['GITHUB_REPOSITORY']}/actions/runs/{e['GITHUB_RUN_ID']}"
    return None


# ---------------------------------------------------------------- spot index
def write_spots_index(outdir: Path, spots_file: Path) -> Path:
    """spots_index.json: [{slug, name, region}] in spots.json order, for the ESP32 setup page."""
    spots = {k: v for k, v in json.loads(spots_file.read_text()).items() if not k.startswith("_")}
    rows = [{"slug": k, "name": v.get("name", k), "region": v.get("region", "")} for k, v in spots.items()]
    path = outdir / SPOTS_INDEX
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return path


def finalize(outdir: Path, spots_file: Path, run_start: int, now: datetime | None = None) -> dict:
    now = now or datetime.now(timezone.utc)
    keys = spot_keys(spots_file)
    appended = append_history(outdir, history_keys(spots_file), run_start, now)
    status = write_status(outdir, keys, run_start, now)
    write_spots_index(outdir, spots_file)
    build_index.main(outdir, spots_file)
    for w in status["warnings"]:
        _warn(w)
    print(f"history: +{len(appended)} lines ({', '.join(appended) or '-'}); "
          f"warnings: {len(status['warnings'])}", file=sys.stderr)
    return status


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("command", choices=["restore", "finalize"])
    p.add_argument("--base-url", help="published Pages URL (restore)")
    p.add_argument("--allow-empty-history", action="store_true",
                   help="restore: accept a missing history index on an already published site "
                        "(starts the history over; only for a deliberate reset)")
    p.add_argument("--run-start", type=int, help="unix time just before surf_fetch ran (finalize)")
    p.add_argument("--out", type=Path, default=ROOT / "output")
    p.add_argument("--spots-file", type=Path, default=ROOT / "spots.json")
    a = p.parse_args(argv)
    if a.command == "restore":
        if not a.base_url:
            p.error("restore needs --base-url")
        try:
            got = restore(a.base_url, a.out, a.spots_file, allow_empty_history=a.allow_empty_history)
        except RestoreError as e:
            print(f"::error::{e}", file=sys.stderr)
            return 1
        print(f"restored {got}", file=sys.stderr)
        return 0
    if a.run_start is None:
        p.error("finalize needs --run-start")
    finalize(a.out, a.spots_file, a.run_start)
    return 0


if __name__ == "__main__":
    sys.exit(main())
