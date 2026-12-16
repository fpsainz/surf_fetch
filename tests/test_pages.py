import json
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from scripts import pages
from tests.helpers import ROOT, forecast

SPOTS = ROOT / "spots.json"
NOW = datetime(2026, 12, 15, 1, 15, tzinfo=timezone.utc)  # 22:15 BRT on Dec 14
RUN = int(NOW.timestamp()) - 60


def write_fc(out: Path, key: str, updated_ts: int):
    fc = forecast(key)
    fc["updated_ts"] = updated_ts
    (out / key).mkdir(parents=True, exist_ok=True)
    (out / key / "forecast.json").write_text(json.dumps(fc))


class FakeSite:
    """Serves files from a dict; missing -> 404 (False); names in `broken` raise."""
    def __init__(self, files: dict[str, bytes], broken=()):
        self.files, self.broken, self.calls = files, set(broken), []

    def __call__(self, base, rel, dest):
        self.calls.append(rel)
        if rel in self.broken:
            raise urllib.error.URLError("timeout")
        if rel not in self.files:
            return False
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(self.files[rel])
        return True


def test_restore_first_run(tmp_path):
    got = pages.restore("https://x", tmp_path, SPOTS, fetch=FakeSite({}))
    assert got == {"spot_files": 0, "history_files": 0}


def test_restore_all_history_months(tmp_path):
    idx = json.dumps({"files": ["forecasts_2026-11.jsonl", "forecasts_2026-12.jsonl"]}).encode()
    site = FakeSite({"history/index.json": idx, "history/forecasts_2026-11.jsonl": b"a\n",
                     "history/forecasts_2026-12.jsonl": b"b\n", "quebra-mar/forecast.json": b"{}"})
    got = pages.restore("https://x", tmp_path, SPOTS, fetch=site)
    assert got == {"spot_files": 1, "history_files": 2}
    assert (tmp_path / "history/forecasts_2026-11.jsonl").read_text() == "a\n"


def test_restore_aborts_when_history_unreachable(tmp_path):
    idx = json.dumps({"files": ["forecasts_2026-12.jsonl"]}).encode()
    site = FakeSite({"history/index.json": idx}, broken={"history/forecasts_2026-12.jsonl"})
    with pytest.raises(pages.RestoreError, match="truncated history"):
        pages.restore("https://x", tmp_path, SPOTS, fetch=site)


def test_restore_spot_failure_is_only_a_warning(tmp_path):
    site = FakeSite({}, broken={"quebra-mar/forecast.bin"})
    pages.restore("https://x", tmp_path, SPOTS, fetch=site)  # no raise


def test_finalize_appends_fresh_spots_only(tmp_path):
    write_fc(tmp_path, "quebra-mar", RUN + 30)        # fetched now
    write_fc(tmp_path, "morro-do-maluf", RUN - 3600)  # restored copy: fetch failed
    st = pages.finalize(tmp_path, SPOTS, RUN, NOW)
    lines = (tmp_path / "history/forecasts_2026-12.jsonl").read_text().splitlines()  # BRT month
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["spot"] == "quebra-mar" and len(row["b"]) == 4 and len(row["b"][0]) == len(pages.BLOCK_COLUMNS)
    assert len(lines[0]) < 1200
    idx = json.loads((tmp_path / "history/index.json").read_text())
    assert idx["files"] == ["forecasts_2026-12.jsonl"] and idx["line"]["b"] == pages.BLOCK_COLUMNS
    assert st["spots"]["quebra-mar"]["ok_this_run"] and not st["spots"]["morro-do-maluf"]["ok_this_run"]
    assert st["last_success_ts"] is None  # not every spot succeeded
    assert any("morro-do-maluf: coleta falhou" in w for w in st["warnings"])
    page = (tmp_path / "index.html").read_text()
    assert "última execução completa: nunca" in page and "coleta falhou" in page
    assert 'href="history/index.json"' in page


def test_history_accumulates_across_runs(tmp_path):
    for i in range(3):
        write_fc(tmp_path, "quebra-mar", RUN + 30 + i * 3600)
        write_fc(tmp_path, "morro-do-maluf", RUN + 30 + i * 3600)
        pages.finalize(tmp_path, SPOTS, RUN + i * 3600, NOW + timedelta(hours=i))
    lines = (tmp_path / "history/forecasts_2026-12.jsonl").read_text().splitlines()
    assert len(lines) == 6


def test_history_one_line_per_spot_and_hour(tmp_path):
    """Watchdog dispatch + late GitHub schedule in the same hour: no duplicate lines."""
    for i in range(2):
        write_fc(tmp_path, "quebra-mar", RUN + 30 + i * 600)
        write_fc(tmp_path, "morro-do-maluf", RUN + 30 + i * 600)
        pages.finalize(tmp_path, SPOTS, RUN + i * 600, NOW + timedelta(minutes=10 * i))
    hist = tmp_path / "history/forecasts_2026-12.jsonl"
    rows = [json.loads(ln) for ln in hist.read_text().splitlines()]
    assert sorted(r["spot"] for r in rows) == ["morro-do-maluf", "quebra-mar"]
    # the newest of the hour stays: it is the one that was live on Pages afterwards
    assert {r["run"] for r in rows} == {int((NOW + timedelta(minutes=10)).timestamp())}


def test_history_cleans_old_duplicates_and_keeps_unreadable_lines(tmp_path):
    hist = tmp_path / "history/forecasts_2026-12.jsonl"
    hist.parent.mkdir(parents=True)
    old = int(NOW.timestamp()) - 3 * 3600
    hist.write_text("\n".join([json.dumps({"spot": "quebra-mar", "run": old}),
                               json.dumps({"spot": "quebra-mar", "run": old + 900}),
                               "not json"]) + "\n")
    write_fc(tmp_path, "quebra-mar", RUN + 30)
    write_fc(tmp_path, "morro-do-maluf", RUN + 30)
    pages.finalize(tmp_path, SPOTS, RUN, NOW)
    lines = hist.read_text().splitlines()
    assert "not json" in lines
    runs = [json.loads(ln)["run"] for ln in lines if ln != "not json" and json.loads(ln)["spot"] == "quebra-mar"]
    assert runs == [old + 900, int(NOW.timestamp())]


def test_status_counts_consecutive_failures_and_staleness(tmp_path):
    write_fc(tmp_path, "quebra-mar", RUN + 30)
    write_fc(tmp_path, "morro-do-maluf", RUN - 4 * 3600)
    for i in range(3):
        st = pages.write_status(tmp_path, ["quebra-mar", "morro-do-maluf"], RUN, NOW)
    m = st["spots"]["morro-do-maluf"]
    assert m["consecutive_failures"] == 3 and m["age_min"] == 4 * 60 + 1
    assert "morro-do-maluf: coleta falhou nesta execução (3 seguidas)" in st["warnings"]
    assert "morro-do-maluf: dados com 4 h" in st["warnings"]


def test_status_all_ok(tmp_path):
    for k in ("quebra-mar", "morro-do-maluf"):
        write_fc(tmp_path, k, RUN + 30)
    st = pages.write_status(tmp_path, ["quebra-mar", "morro-do-maluf"], RUN, NOW)
    assert st["last_success_ts"] == int(NOW.timestamp()) and st["warnings"] == []
    assert st["generated"].startswith("2026-12-14T22:15")


def test_cli_requires_args():
    with pytest.raises(SystemExit):
        pages.main(["restore"])
    with pytest.raises(SystemExit):
        pages.main(["finalize"])


def test_finalize_writes_spots_index(tmp_path):
    pages.finalize(tmp_path, SPOTS, run_start=0, now=datetime(2026, 12, 15, 12, tzinfo=timezone.utc))
    rows = json.loads((tmp_path / "spots_index.json").read_text())
    spots = {k: v for k, v in json.loads(SPOTS.read_text()).items() if not k.startswith("_")}
    assert [r["slug"] for r in rows] == list(spots)
    assert set(rows[0]) == {"slug", "name", "region"} and rows[0]["name"] == "Quebra-Mar"
    assert b" " not in (tmp_path / "spots_index.json").read_bytes().split(b'"name"')[0]  # compact


def test_history_only_for_flagged_spots(tmp_path):
    keys = pages.history_keys(SPOTS)
    assert keys == ["quebra-mar", "morro-do-maluf"]
    for k in ("quebra-mar", "maresias"):
        (tmp_path / k).mkdir()
        (tmp_path / k / "forecast.json").write_text(json.dumps(forecast("quebra-mar")))
    now = datetime(2026, 12, 15, 12, tzinfo=timezone.utc)
    pages.finalize(tmp_path, SPOTS, run_start=0, now=now)
    lines = (tmp_path / "history" / "forecasts_2026-12.jsonl").read_text().splitlines()
    assert [json.loads(x)["spot"] for x in lines] == ["quebra-mar"]  # maresias: no history flag


# ------------------------------------------------ A3: transient 404 of the history index
def test_restore_aborts_when_index_404_on_published_site(tmp_path):
    site = FakeSite({"status.json": b"{}"})  # site exists, history index answers 404
    with pytest.raises(pages.RestoreError, match="already published"):
        pages.restore("https://x", tmp_path, SPOTS, fetch=site)
    assert not (tmp_path / "history").exists()


def test_restore_aborts_when_status_unknown_and_index_404(tmp_path):
    site = FakeSite({}, broken={"status.json"})  # can't tell whether the site exists
    with pytest.raises(pages.RestoreError):
        pages.restore("https://x", tmp_path, SPOTS, fetch=site)


def test_restore_allow_empty_history_overrides(tmp_path):
    site = FakeSite({"status.json": b"{}"})
    got = pages.restore("https://x", tmp_path, SPOTS, fetch=site, allow_empty_history=True)
    assert got["history_files"] == 0


def test_restore_cli_exit_code_on_missing_index(tmp_path, monkeypatch):
    orig, site = pages.restore, FakeSite({"status.json": b"{}"})
    monkeypatch.setattr(pages, "restore", lambda *a, **k: orig(*a, fetch=site, **k))
    assert pages.main(["restore", "--base-url", "https://x", "--out", str(tmp_path)]) == 1
    assert pages.main(["restore", "--base-url", "https://x", "--out", str(tmp_path),
                       "--allow-empty-history"]) == 0


def test_restore_aborts_on_corrupt_index(tmp_path):
    site = FakeSite({"status.json": b"{}", "history/index.json": b"<html>oops"})
    with pytest.raises(pages.RestoreError, match="not valid JSON"):
        pages.restore("https://x", tmp_path, SPOTS, fetch=site)


# ------------------------------------------------ B4: history file names are validated
@pytest.mark.parametrize("bad", ["../../etc/passwd", "forecasts_2026-12.jsonl/../../x",
                                 "/abs/forecasts_2026-12.jsonl", "forecasts_26-1.jsonl",
                                 "forecasts_2026-12.jsonl.sh", 42, None])
def test_restore_drops_invalid_history_names(tmp_path, bad):
    idx = json.dumps({"files": [bad, "forecasts_2026-12.jsonl"]}).encode()
    site = FakeSite({"status.json": b"{}", "history/index.json": idx,
                     "history/forecasts_2026-12.jsonl": b"b\n"})
    got = pages.restore("https://x", tmp_path, SPOTS, fetch=site)
    assert got["history_files"] == 1
    assert [c for c in site.calls if c.startswith("history/")] == [
        "history/index.json", "history/forecasts_2026-12.jsonl"]  # the bad name is never fetched
    assert json.loads((tmp_path / "history/index.json").read_text())["files"] == ["forecasts_2026-12.jsonl"]


# ------------------------------------------------ B5: forecast.json without updated_ts
def test_status_tolerates_forecast_without_updated_ts(tmp_path):
    (tmp_path / "quebra-mar").mkdir()
    (tmp_path / "quebra-mar" / "forecast.json").write_text(json.dumps({"source": "open-meteo"}))
    st = pages.write_status(tmp_path, ["quebra-mar"], RUN, NOW)
    s = st["spots"]["quebra-mar"]
    assert s["age_min"] is None and not s["ok_this_run"]
    assert "quebra-mar: forecast.json sem updated_ts" in st["warnings"]


def _http_error(code):
    import urllib.error
    return urllib.error.HTTPError("https://x", code, "err", {}, None)


class _Resp:
    def __init__(self, data):
        self.data = data

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        return self.data


def test_download_retries_transient_errors(tmp_path, monkeypatch):
    calls = []

    def fake(req, timeout):
        calls.append(req.full_url)
        if len(calls) < 3:
            raise _http_error(502)
        return _Resp(b"ok")
    monkeypatch.setattr(pages.urllib.request, "urlopen", fake)
    assert pages.download("https://x", "a.json", tmp_path / "a.json", sleep=lambda s: None)
    assert len(calls) == 3 and (tmp_path / "a.json").read_bytes() == b"ok"


def test_download_404_and_permanent_errors_do_not_retry(tmp_path, monkeypatch):
    import pytest
    calls = []

    def fake(req, timeout, code=[404]):
        calls.append(1)
        raise _http_error(code[0])
    monkeypatch.setattr(pages.urllib.request, "urlopen", fake)
    assert pages.download("https://x", "a", tmp_path / "a", sleep=lambda s: None) is False
    assert len(calls) == 1
    fake.__defaults__[0][0] = 403
    with pytest.raises(Exception):
        pages.download("https://x", "a", tmp_path / "a", sleep=lambda s: None)
    assert len(calls) == 2


def test_download_gives_up_after_the_last_try(tmp_path, monkeypatch):
    import pytest
    calls = []

    def fake(req, timeout):
        calls.append(1)
        raise _http_error(503)
    monkeypatch.setattr(pages.urllib.request, "urlopen", fake)
    with pytest.raises(Exception):
        pages.download("https://x", "a", tmp_path / "a", sleep=lambda s: None)
    assert len(calls) == pages.DOWNLOAD_TRIES
