#!/usr/bin/env python3
"""Append a calibration run's pairs to observations/referencias/pairs.csv, after checking them.

Runs in the workflow job that commits the file (weekly_calibration.yml, job `persist`), the
only job with write access. That job installs nothing: this script is stdlib only, and it
trusts nothing from the collection job (which ran scrapy and talked to the sites). Every row
must look exactly like a pair, or the whole file is refused and nothing is written:

  - the header is exactly calibrate_sp.PAIR_FIELDS;
  - spot is a key of spots.json, source is waves or surfline;
  - run_utc is "YYYY-MM-DDTHH:MMZ", valid_local is "YYYY-MM-DD HH:MM";
  - lead_h is an integer, heights are numbers between 0 and 15 m.

Rows already in the file (same run_utc, spot, source, valid_local) are skipped.

  python scripts/persist_pairs.py calibration/new_pairs.csv
"""
from __future__ import annotations

import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PAIRS_FILE = ROOT / "observations" / "referencias" / "pairs.csv"
FIELDS = ["run_utc", "spot", "source", "valid_local", "lead_h",
          "ours_min", "ours_max", "ours_mid", "ref_min", "ref_max", "ref_mid"]
HEIGHTS = FIELDS[5:]
RUN_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}Z$")
VALID_RE = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
MAX_ROWS = 5000  # one weekly run brings ~100; far more than this is not a calibration run


class Refused(ValueError):
    pass


def check(rows: list[dict], spots: set[str]) -> None:
    if len(rows) > MAX_ROWS:
        raise Refused(f"{len(rows)} rows (max {MAX_ROWS})")
    for n, r in enumerate(rows, 2):
        if r.get("spot") not in spots:
            raise Refused(f"line {n}: unknown spot {r.get('spot')!r}")
        if r.get("source") not in ("waves", "surfline"):
            raise Refused(f"line {n}: unknown source {r.get('source')!r}")
        if not RUN_RE.match(r.get("run_utc") or ""):
            raise Refused(f"line {n}: bad run_utc {r.get('run_utc')!r}")
        if not VALID_RE.match(r.get("valid_local") or ""):
            raise Refused(f"line {n}: bad valid_local {r.get('valid_local')!r}")
        if not re.fullmatch(r"-?\d{1,4}", r.get("lead_h") or ""):
            raise Refused(f"line {n}: bad lead_h {r.get('lead_h')!r}")
        for k in HEIGHTS:
            try:
                v = float(r.get(k) or "")
            except ValueError:
                raise Refused(f"line {n}: {k} is not a number ({r.get(k)!r})") from None
            if not 0 <= v <= 15:
                raise Refused(f"line {n}: {k}={v} outside 0..15 m")


def persist(new_file: Path, pairs_file: Path = PAIRS_FILE, spots_file: Path = ROOT / "spots.json") -> int:
    """Number of rows appended. Raises Refused (and writes nothing) on any bad row."""
    with new_file.open(newline="", encoding="utf-8") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames != FIELDS:
            raise Refused(f"header {reader.fieldnames} != {FIELDS}")
        rows = list(reader)
    spots = {k for k in json.loads(spots_file.read_text()) if not k.startswith("_")}
    check(rows, spots)
    key = lambda r: (r["run_utc"], r["spot"], r["source"], r["valid_local"])  # noqa: E731
    seen = set()
    if pairs_file.exists():
        with pairs_file.open(newline="", encoding="utf-8") as fh:
            seen = {key(r) for r in csv.DictReader(fh)}
    fresh = [r for r in rows if key(r) not in seen]
    if not fresh:
        return 0
    pairs_file.parent.mkdir(parents=True, exist_ok=True)
    new = not pairs_file.exists()
    with pairs_file.open("a", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, FIELDS)
        if new:
            w.writeheader()
        w.writerows({k: r[k] for k in FIELDS} for r in fresh)
    return len(fresh)


def main(argv=None) -> int:
    args = sys.argv[1:] if argv is None else argv
    if len(args) != 1:
        print(__doc__, file=sys.stderr)
        return 2
    try:
        n = persist(Path(args[0]))
    except (Refused, OSError, csv.Error) as e:
        print(f"::error::pairs refused: {e}", file=sys.stderr)
        return 1
    print(f"appended {n} pairs to {PAIRS_FILE.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
