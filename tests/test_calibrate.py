"""scripts/calibrate_sp.py: parsing and statistics (no network)."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from scripts import calibrate_sp as C
from surf.http import ProviderError
from tests.helpers import ROOT

TZ = "America/Sao_Paulo"


@pytest.fixture(autouse=True)
def _pairs_in_tmp(tmp_path, monkeypatch):
    """Tests never append fixture pairs to the real observations/referencias/pairs.csv."""
    monkeypatch.setattr(C, "PAIRS_FILE", tmp_path / "pairs_default.csv")
# Synthetic page with the same embedded block the Waves spot pages carry.
PAGE = """<html><body><div class="wf-chart">
<script type="application/json" class="wf-chart__data">[
 {"time": "2026-12-15T06:00", "height": 0.8, "period": 9, "swellDir": 158},
 {"time": "2026-12-15T09:00", "height": 0.6, "period": 9, "swellDir": 158},
 {"time": "2026-12-15T12:00", "height": null}
]</script></div></body></html>"""


def ts(h):
    return int(datetime(2026, 12, 15, h, tzinfo=ZoneInfo(TZ)).timestamp())


def test_parse_waves_local_times():
    got = C.parse_waves(PAGE, TZ)
    assert got == {ts(6): (0.8, 0.8), ts(9): (0.6, 0.6)}


def test_parse_waves_layout_change_is_an_error():
    with pytest.raises(ProviderError, match="wf-chart__data"):
        C.parse_waves("<html>nothing here</html>", TZ)


def test_pairs_and_suggested_factor():
    mine = {ts(h): (0.32, 0.48) for h in range(0, 24)}            # mid 0.40
    ref = {ts(h): (0.8, 0.8) for h in range(0, 24, 3)}             # Waves says 0.80
    now = ts(0) - 1
    rows = C.pairs_for("maresias", "waves", mine, ref, now, days=5, tz=TZ, run="r")
    assert len(rows) == 8 and rows[0]["valid_local"] == "2026-12-15 00:00"
    s = C.summarize(rows, {"height_factor": 1.0, "region": "X"}, "maresias", "waves")
    assert s["bias_m"] == 0.4 and s["ratio_median"] == 2.0 and s["height_factor_suggested"] == 2.0
    assert "poucos pares" in s["note"]  # 8 < MIN_PAIRS
    s = C.summarize(rows, {"height_factor": 1.25}, "maresias", "waves")
    assert s["height_factor_suggested"] == 2.5  # relative to the factor already in use


def test_factor_clamped_and_tiny_waves_ignored():
    mine = {ts(h): (0.05, 0.05) for h in range(24)}
    ref = {ts(h): (1.0, 1.0) for h in range(24)}
    rows = C.pairs_for("x", "waves", mine, ref, ts(0) - 1, 5, TZ, "r")
    s = C.summarize(rows, {}, "x", "waves")
    assert s["ratio_median"] is None and s["height_factor_suggested"] is None  # 0.05 m < MIN_H
    mine = {k: (0.2, 0.2) for k in mine}
    ref = {k: (2.0, 2.0) for k in ref}
    s = C.summarize(C.pairs_for("x", "waves", mine, ref, ts(0) - 1, 5, TZ, "r"), {}, "x", "waves")
    assert s["height_factor_suggested"] == C.FACTOR_RANGE[1]


def test_horizon_and_past_hours_excluded():
    mine = {ts(h): (0.4, 0.4) for h in range(24)}
    ref = dict(mine)
    rows = C.pairs_for("x", "waves", mine, ref, now=ts(12), days=0.25, tz=TZ, run="r")
    assert [r["lead_h"] for r in rows] == [0, 1, 2, 3, 4, 5, 6]


def test_sources_file_matches_spots():
    spots = [k for k in json.loads((ROOT / "spots.json").read_text()) if not k.startswith("_")]
    src = {k: v for k, v in json.loads(C.SOURCES_FILE.read_text()).items() if not k.startswith("_")}
    assert list(src) == spots
    assert all(set(v) == {"waves", "surfline"} for v in src.values())
    assert src["morro-do-maluf"]["waves"] == "guaruja/maluf-pitangueiras"
    assert sum(1 for v in src.values() if v["waves"]) >= 25


def test_polite_delay_floor():
    with pytest.raises(SystemExit):
        C.main(["--delay", "1"])


def test_anchor_keeps_anchor_and_scales_others_relatively():
    rows = [{"spot": "morro-do-maluf", "source": "waves", "ratio_median": 2.0, "height_factor_now": 1.0},
            {"spot": "itamambuca", "source": "waves", "ratio_median": 2.4, "height_factor_now": 1.0},
            {"spot": "barra-do-sahy", "source": "waves", "ratio_median": 1.2, "height_factor_now": 1.0},
            {"spot": "x", "source": "waves", "ratio_median": None, "height_factor_now": 1.0}]
    assert C.anchor(rows, "morro-do-maluf") is None
    got = {r["spot"]: r.get("height_factor_anchored") for r in rows}
    assert got == {"morro-do-maluf": 1.0, "itamambuca": 1.2, "barra-do-sahy": 0.6, "x": None}
    assert "sem razão" in C.anchor([{"spot": "a", "source": "waves", "ratio_median": None,
                                     "height_factor_now": 1.0}], "a")


def _offline(monkeypatch, surfline_exc=None):
    """main() without network: our forecast, the Waves page and Surfline are faked."""
    mine = {ts(h): (0.32, 0.48) for h in range(24)}
    monkeypatch.setattr(C, "ours", lambda cfgs: {k: dict(mine) for k in cfgs})
    monkeypatch.setattr(C.Polite, "get_text", lambda self, url, key: PAGE)
    monkeypatch.setattr(C.time, "time", lambda: ts(0) - 1)
    monkeypatch.setattr(C.time, "sleep", lambda s: None)

    def sl(spot_id, days):
        if surfline_exc:
            raise surfline_exc
        return {ts(6): (0.6, 0.9)}
    monkeypatch.setattr(C, "fetch_surfline", sl)


def test_surfline_block_is_recorded_and_run_succeeds(tmp_path, monkeypatch):
    _offline(monkeypatch, ProviderError("GET https://services.surfline.com/kbyg -> HTTP 403 (Cloudflare/WAF block)"))
    summary = tmp_path / "summary.md"
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    assert C.main(["--spots", "quebra-mar,morro-do-maluf", "--out", str(tmp_path)]) == 0
    st = json.loads((tmp_path / "status.json").read_text())
    assert st["sources"]["waves"] == "ok"
    assert st["sources"]["surfline"].startswith("bloqueado (HTTP 403")
    comp = (tmp_path / "comparison.csv").read_text().splitlines()
    assert comp[0] == ",".join(C.COMPARE_FIELDS) and len(comp) == 1 + 2 * 2  # 2 spots x 2 Waves times
    assert "Surfline" in summary.read_text() and "bloqueado" in summary.read_text()


def test_surfline_ok_lands_side_by_side(tmp_path, monkeypatch):
    _offline(monkeypatch)
    assert C.main(["--spots", "quebra-mar", "--out", str(tmp_path), "--anchor", "none"]) == 0
    rows = (tmp_path / "comparison.csv").read_text().splitlines()
    six = next(r for r in rows if "06:00" in r)
    assert six.endswith(",0.32,0.48,0.8,0.6,0.9")


def test_manual_surfline_csv(tmp_path, monkeypatch):
    _offline(monkeypatch, AssertionError("API must not be called with --surfline-csv"))
    f = tmp_path / "leituras.csv"
    f.write_text("spot,valid_local,surf_min,surf_max\nmorro-do-maluf,2026-12-15 09:00,0.5,0.8\n")
    assert C.main(["--spots", "morro-do-maluf", "--surfline-csv", str(f), "--out", str(tmp_path)]) == 0
    st = json.loads((tmp_path / "status.json").read_text())
    assert st["sources"]["surfline"] == "leitura manual (leituras.csv)"
    nine = next(r for r in (tmp_path / "comparison.csv").read_text().splitlines() if "09:00" in r)
    assert nine.endswith(",0.6,0.5,0.8")


def test_pairs_for_manual_window_keeps_real_lead():
    # CSV manual: aceita 14 dias para trás e 16 para frente, com lead_h medido do agora real
    # (antes, o agora deslocado 14 dias somava +336 h a todo lead_h).
    at = lambda h: ts(0) + h * 3600  # noqa: E731
    now = at(48)
    mine = {at(h): (0.5, 1.0) for h in (24, 48, 60)}
    ref = {at(h): (0.6, 1.1) for h in (24, 48, 60)}
    rows = C.pairs_for("x", "surfline", mine, ref, now, 16, TZ, "r", past_days=14)
    assert [r["lead_h"] for r in rows] == [-24, 0, 12]
    assert C.pairs_for("x", "surfline", mine, ref, now, 16, TZ, "r") == rows[1:]


def test_report_only_uses_saved_pairs_without_network(tmp_path, monkeypatch):
    import csv as _csv
    import requests

    def no_net(*a, **k):
        raise AssertionError("--report-only must not touch the network")
    monkeypatch.setattr(C, "ours", no_net)
    monkeypatch.setattr(requests.Session, "get", no_net)
    pairs = tmp_path / "pairs.csv"
    with pairs.open("w", newline="") as fh:
        w = _csv.DictWriter(fh, C.PAIR_FIELDS)
        w.writeheader()
        for h in range(14):
            w.writerow({"run_utc": "2026-12-15T10:00Z", "spot": "morro-do-maluf", "source": "waves",
                        "valid_local": f"2026-12-16 {h:02d}:00", "lead_h": 20 + h, "ours_min": 0.4,
                        "ours_max": 0.6, "ours_mid": 0.5, "ref_min": 1.0, "ref_max": 1.0, "ref_mid": 1.0})
    before = pairs.read_text()
    rc = C.main(["--report-only", "--pairs", str(pairs), "--out", str(tmp_path / "out"),
                 "--spots", "morro-do-maluf", "--since-days", "0"])
    assert rc == 0
    assert pairs.read_text() == before  # nothing appended
    report = list(_csv.DictReader((tmp_path / "out" / "calibration_report.csv").open()))
    assert report and report[0]["pairs"] == "14"
    st = json.loads((tmp_path / "out" / "status.json").read_text())
    assert all("sem coleta nova" in v for v in st["sources"].values())


def test_report_only_without_pairs_file_fails_cleanly(tmp_path):
    with pytest.raises(SystemExit):
        C.main(["--report-only", "--pairs", str(tmp_path / "nada.csv"), "--out", str(tmp_path)])


def test_waves_run_is_read_from_the_page():
    assert C.waves_run('x"run":"2026121500","bounds":[]') == "2026121500"
    assert C.waves_run("<html></html>") is None
