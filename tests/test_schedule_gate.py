"""scripts/schedule_gate.py: late scheduled runs skip a slot that was already published."""
from datetime import datetime, timezone

import pytest

from scripts.schedule_gate import decide, latest_slot

DAY, NIGHT = "15 9-23,0 * * *", "15 3,6 * * *"
utc = lambda s: datetime.fromisoformat(s).replace(tzinfo=timezone.utc)  # noqa: E731


def test_latest_slot():
    assert latest_slot(DAY, utc("2026-12-16T14:05:00")) == utc("2026-12-16T13:15:00")
    assert latest_slot(DAY, utc("2026-12-16T13:15:40")) == utc("2026-12-16T13:15:00")
    assert latest_slot(NIGHT, utc("2026-12-16T04:19:00")) == utc("2026-12-16T03:15:00")
    with pytest.raises(ValueError):
        latest_slot("15 9 * * 1", utc("2026-12-16T10:00:00"))


def test_skips_only_a_late_schedule_already_published():
    now = utc("2026-12-16T14:05:00")  # the 13:15 schedule arriving 50 min late
    done = {"last_success_ts": utc("2026-12-16T13:20:30").timestamp()}  # watchdog published
    assert decide("schedule", DAY, done, now)[0] is True
    old = {"last_success_ts": utc("2026-12-16T12:20:00").timestamp()}
    assert decide("schedule", DAY, old, now)[0] is False


@pytest.mark.parametrize("event", ["workflow_dispatch", "push"])
def test_other_events_always_run(event):
    done = {"last_success_ts": utc("2026-12-16T13:20:30").timestamp()}
    assert decide(event, "", done, utc("2026-12-16T14:05:00"))[0] is False


@pytest.mark.parametrize("status,cron", [(None, DAY), ({}, DAY), ({"last_success_ts": "x"}, DAY),
                                         ({"last_success_ts": 1}, "bad cron")])
def test_any_doubt_runs(status, cron):
    assert decide("schedule", cron, status, utc("2026-12-16T14:05:00"))[0] is False
