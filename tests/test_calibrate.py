"""scripts/calibrate_sp.py: parsing and statistics (no network)."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from scripts import calibrate_sp as C
from surf.http import ProviderError
from tests.helpers import ROOT

TZ = "America/Sao_Paulo"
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
