import csv

import pytest

from scripts import calibrate_sp as C
from scripts import persist_pairs as P

ROW = {"run_utc": "2026-12-16T23:40Z", "spot": "morro-do-maluf", "source": "waves",
       "valid_local": "2026-12-17 09:00", "lead_h": "10", "ours_min": "0.4", "ours_max": "0.6",
       "ours_mid": "0.5", "ref_min": "1.0", "ref_max": "1.0", "ref_mid": "1.0"}


def write(path, rows, fields=P.FIELDS):
    with path.open("w", newline="") as fh:
        w = csv.DictWriter(fh, fields)
        w.writeheader()
        w.writerows(rows)
    return path


def test_fields_match_the_calibration_script():
    assert P.FIELDS == C.PAIR_FIELDS


def test_appends_new_rows_once(tmp_path):
    new = write(tmp_path / "new.csv", [ROW, dict(ROW, valid_local="2026-12-17 12:00")])
    pairs = tmp_path / "ref" / "pairs.csv"
    assert P.persist(new, pairs) == 2
    assert P.persist(new, pairs) == 0  # same run again: nothing duplicated
    assert len(list(csv.DictReader(pairs.open()))) == 2


@pytest.mark.parametrize("bad", [
    {"spot": "nao-existe"}, {"source": "magicseaweed"}, {"run_utc": "ontem"},
    {"valid_local": "17/12 09h"}, {"lead_h": "dez"}, {"ref_max": "abc"}, {"ref_max": "40"},
    {"ours_min": "-1"}, {"spot": "<script>"},
])
def test_refuses_the_whole_file_on_any_bad_row(tmp_path, bad):
    new = write(tmp_path / "new.csv", [ROW, {**ROW, "valid_local": "2026-12-17 12:00", **bad}])
    pairs = tmp_path / "pairs.csv"
    with pytest.raises(P.Refused):
        P.persist(new, pairs)
    assert not pairs.exists()  # nothing written, not even the good row


def test_refuses_a_different_header(tmp_path):
    new = write(tmp_path / "new.csv", [dict(ROW, extra="x")], P.FIELDS + ["extra"])
    with pytest.raises(P.Refused):
        P.persist(new, tmp_path / "pairs.csv")


def test_report_window_drops_old_collections(tmp_path, monkeypatch):
    import json
    pairs = write(tmp_path / "pairs.csv",
                  [dict(ROW, run_utc="2020-01-01T00:00Z", valid_local=f"2020-01-02 {h:02d}:00") for h in range(14)]
                  + [dict(ROW, run_utc=__import__("datetime").datetime.now(__import__("datetime").timezone.utc)
                          .strftime("%Y-%m-%dT%H:%MZ"), valid_local=f"2026-12-17 {h:02d}:00") for h in range(14)])
    monkeypatch.setattr(C, "ours", lambda cfgs: pytest.fail("no network"))
    out = tmp_path / "out"
    assert C.main(["--report-only", "--pairs", str(pairs), "--out", str(out), "--spots", "morro-do-maluf"]) == 0
    rep = list(csv.DictReader((out / "calibration_report.csv").open()))
    assert rep[0]["pairs"] == "14"  # the 2020 collection is outside the 56-day window
    assert json.loads((out / "status.json").read_text())
