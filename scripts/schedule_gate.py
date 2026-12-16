#!/usr/bin/env python3
"""Should this `schedule` run of Update forecast be skipped?

GitHub delays scheduled runs (up to ~1 h) and the Cloudflare watchdog
(cloudflare/watchdog/) dispatches the workflow when a slot is missed. A late scheduled
run whose slot was already published would fetch and publish a second time in the same
hour: Open-Meteo quota and duplicate history lines. This reads the published
status.json and prints `skip=true` when the last fully successful run happened at or
after the slot of the cron that triggered this run.

Anything other than a `schedule` event, and any doubt (status unreachable, odd cron),
prints `skip=false`: running twice is harmless, skipping a needed run is not.

Env: EVENT (github.event_name), CRON (github.event.schedule), STATUS_URL.
Stdlib only: runs before the project's dependencies are installed.
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone


def _field(text: str, lo: int, hi: int) -> set[int]:
    out: set[int] = set()
    for part in text.split(","):
        rng, _, step = part.partition("/")
        step_n = int(step) if step else 1
        if rng == "*":
            a, b = lo, hi
        elif "-" in rng:
            a, b = (int(v) for v in rng.split("-"))
        else:
            a = int(rng)
            b = hi if step else a
        if not (lo <= a <= b <= hi) or step_n < 1:
            raise ValueError(f"bad cron field {text!r}")
        out.update(range(a, b + 1, step_n))
    return out


def latest_slot(cron: str, now: datetime) -> datetime:
    """Most recent minute (UTC) at or before `now` matching `cron` (minute/hour only)."""
    f = cron.split()
    if len(f) != 5 or any(x != "*" for x in f[2:]):
        raise ValueError(f"unsupported cron {cron!r}")
    minutes, hours = _field(f[0], 0, 59), _field(f[1], 0, 23)
    t = now.astimezone(timezone.utc).replace(second=0, microsecond=0)
    for _ in range(48 * 60):
        if t.minute in minutes and t.hour in hours:
            return t
        t -= timedelta(minutes=1)
    raise ValueError(f"no slot of {cron!r} in 48 h")


def decide(event: str, cron: str, status: dict | None, now: datetime) -> tuple[bool, str]:
    if event != "schedule":
        return False, f"event {event}: always run"
    if not status:
        return False, "status.json unavailable"
    try:
        slot = latest_slot(cron, now)
    except ValueError as e:
        return False, str(e)
    last = status.get("last_success_ts")
    if not isinstance(last, (int, float)):
        return False, "no fully successful run on record"
    if last >= slot.timestamp():
        return True, f"slot {slot:%H:%M} UTC already published at {datetime.fromtimestamp(last, timezone.utc):%H:%M} UTC"
    return False, f"slot {slot:%H:%M} UTC not published yet"


def fetch_status(url: str, timeout: float = 15) -> dict | None:
    try:
        req = urllib.request.Request(f"{url}?cb={int(time.time())}", headers={"User-Agent": "surf-fetch/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:  # noqa: S310 - fixed https URL
            return json.loads(r.read())
    except Exception as e:  # noqa: BLE001 - any doubt means "run"
        print(f"status.json: {e}", file=sys.stderr)
        return None


def main() -> int:
    event = os.environ.get("EVENT", "")
    status = fetch_status(os.environ["STATUS_URL"]) if event == "schedule" else None
    skip, why = decide(event, os.environ.get("CRON", ""), status, datetime.now(timezone.utc))
    print(f"gate: {'skip' if skip else 'run'} ({why})", file=sys.stderr)
    print(f"skip={'true' if skip else 'false'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
