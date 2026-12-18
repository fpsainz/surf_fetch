"""Open-Meteo multi-location batching (fetch_many) and the --all prefetch."""
import json

import surf_fetch
from surf import openmeteo as OM
from surf.http import ProviderError
from tests.helpers import load
from tests.test_openmeteo import Resp


class BatchSession:
    """Answers like Open-Meteo with comma-separated coordinates: a list of payloads,
    one per location. gfswave016 has no data in this area (400 for the whole batch)."""

    def __init__(self, fail_batches=()):
        self.calls, self.fail_batches = [], set(fail_batches)

    def get(self, url, params=None, timeout=None):
        n = len(params["latitude"].split(","))
        self.calls.append((url, params.get("models"), n, params["latitude"]))
        if params["latitude"] in self.fail_batches:
            return Resp(500, {"error": True})
        if url == OM.WEATHER_URL:
            body = load("om_weather")
        elif params["models"] == "ncep_gfswave016":
            return Resp(400, {"error": True, "reason": "No data is available for this location"})
        else:
            body = load("om_marine_eu" if params["models"] == "best_match" else "om_marine_us")
        return Resp(200, body if n == 1 else [json.loads(json.dumps(body)) for _ in range(n)])


def pts(n):
    return [{"key": f"s{i}", "lat": -23.9 - i / 100, "lon": -46.3, "tz": "America/Sao_Paulo",
             "datum_offset": 0.8} for i in range(n)]


def test_batches_of_batch_size_one_result_per_spot():
    sess = BatchSession()
    out = OM.fetch_many(pts(17), batch_size=15, sess=sess)
    assert list(out) == [f"s{i}" for i in range(17)]
    assert all(isinstance(r, dict) and r["hours"] for r in out.values())
    assert out["s0"]["models_used"] == ["best_match", "ncep_gfswave025", "ecmwf_ifs", "icon_global", "gfs_seamless"]
    sizes = [n for url, m, n, _ in sess.calls if url == OM.WEATHER_URL]
    assert sizes == [15, 2]
    # per batch: best_match, gfswave016 (400) -> gfswave025, weather = 4 requests
    assert len(sess.calls) == 8


def test_failed_batch_only_marks_its_spots():
    p = pts(4)
    bad = ",".join(f"{x['lat']:.5f}" for x in p[2:])
    out = OM.fetch_many(p, batch_size=2, sess=BatchSession(fail_batches={bad}))
    assert isinstance(out["s0"], dict) and isinstance(out["s1"], dict)
    assert isinstance(out["s2"], ProviderError) and isinstance(out["s3"], ProviderError)


def test_single_fetch_is_a_batch_of_one():
    r = OM.fetch(-23.97, -46.35, sess=BatchSession())
    assert r["source"] == "open-meteo" and r["hours"]


def test_all_prefetches_once_and_uses_batched_results(tmp_path, monkeypatch):
    from surf import metar
    spots = json.loads((surf_fetch.ROOT / "spots.json").read_text())
    small = tmp_path / "spots.json"
    small.write_text(json.dumps({k: spots[k] for k in ("quebra-mar", "maresias", "itamambuca")}))
    seen = []

    def fake_many(points, **kw):
        seen.append([p["key"] for p in points])
        from tests.helpers import om_result
        return {p["key"]: om_result() for p in points}
    monkeypatch.setattr(OM, "fetch_many", fake_many)
    monkeypatch.setattr(OM, "fetch", lambda *a, **k: (_ for _ in ()).throw(AssertionError("no single fetch")))
    monkeypatch.setattr(metar, "live_wind", lambda *a, **k: None)
    monkeypatch.setattr(surf_fetch, "ROOT", tmp_path)
    assert surf_fetch.main(["--all", "--provider", "openmeteo", "--spots-file", str(small)]) == 0
    assert seen == [["quebra-mar", "maresias", "itamambuca"]]
    assert json.loads((tmp_path / "output" / "maresias" / "forecast.json").read_text())["spot"] == "Maresias"


def test_batch_error_retries_spot_alone(tmp_path, monkeypatch):
    from surf import metar
    from tests.helpers import om_result
    spots = json.loads((surf_fetch.ROOT / "spots.json").read_text())
    small = tmp_path / "spots.json"
    small.write_text(json.dumps({"maresias": spots["maresias"]}))
    single = []
    monkeypatch.setattr(OM, "fetch_many", lambda points, **kw: {p["key"]: ProviderError("boom") for p in points})
    monkeypatch.setattr(OM, "fetch", lambda *a, **k: single.append(a) or om_result())
    monkeypatch.setattr(metar, "live_wind", lambda *a, **k: None)
    monkeypatch.setattr(surf_fetch, "ROOT", tmp_path)
    assert surf_fetch.main(["--all", "--provider", "openmeteo", "--spots-file", str(small)]) == 0
    assert len(single) == 1


def test_metar_requested_once_per_station(tmp_path, monkeypatch):
    from surf import metar
    from tests.helpers import om_result
    spots = json.loads((surf_fetch.ROOT / "spots.json").read_text())
    small = tmp_path / "spots.json"
    small.write_text(json.dumps({k: spots[k] for k in ("quebra-mar", "morro-do-maluf", "guaruja-tombo")}))
    calls = []
    monkeypatch.setattr(OM, "fetch_many", lambda points, **kw: {p["key"]: om_result() for p in points})
    monkeypatch.setattr(metar, "live_wind", lambda *a, **k: calls.append(a) or None)
    monkeypatch.setattr(surf_fetch, "ROOT", tmp_path)
    assert surf_fetch.main(["--all", "--provider", "openmeteo", "--spots-file", str(small)]) == 0
    assert len(calls) == 1


# ------------------------------------------------ A4: a bad payload costs one spot, not the run
class BrokenPointSession(BatchSession):
    """Marine payload of the second location has a malformed `time` column."""
    def get(self, url, params=None, timeout=None):
        r = super().get(url, params, timeout)
        if url == OM.MARINE_URL and params.get("models") == "best_match" and isinstance(r._body, list):
            r._body[1]["hourly"]["time"] = 12345  # not a list: enumerate() raises TypeError
        return r


def test_parse_error_marks_only_that_spot():
    out = OM.fetch_many(pts(3), batch_size=3, sess=BrokenPointSession())
    assert isinstance(out["s0"], dict) and isinstance(out["s2"], dict)
    assert isinstance(out["s1"], ProviderError) and "TypeError" in str(out["s1"])


class GarbageBatchSession(BatchSession):
    """The whole batch answer has the wrong shape (a list of strings)."""
    def get(self, url, params=None, timeout=None):
        n = len(params["latitude"].split(","))
        return Resp(200, ["garbage"] * n)


def test_batch_parse_error_marks_only_that_batch():
    out = OM.fetch_many(pts(2), batch_size=2, sess=GarbageBatchSession())
    assert set(out) == {"s0", "s1"} and all(isinstance(v, ProviderError) for v in out.values())


def test_all_keeps_going_after_unexpected_error(tmp_path, monkeypatch):
    spots = {k: {"name": k, "lat": -23.9, "lon": -46.3} for k in ("a", "b", "c")}
    (tmp_path / "spots.json").write_text(json.dumps(spots))
    seen = []

    def fake_run_spot(cfg, args, html=None):
        seen.append(cfg["key"])
        if cfg["key"] == "b":
            raise KeyError("swells")  # e.g. a parse/render bug in one spot
        return 0
    monkeypatch.setattr(surf_fetch, "run_spot", fake_run_spot)
    rc = surf_fetch.main(["--all", "--provider", "surfline", "--spots-file", str(tmp_path / "spots.json")])
    assert seen == ["a", "b", "c"] and rc == 1


class LimitedSession(BatchSession):
    """Open-Meteo over quota: 429 with a long Retry-After on every request."""

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, params.get("models"), len(params["latitude"].split(",")), params["latitude"]))
        r = Resp(429, {"error": True, "reason": "Hourly API request limit exceeded"})
        r.headers["Retry-After"] = "3600"
        return r


def test_rate_limit_stops_all_requests_at_once():
    """A 429 must not hang (urllib3 slept Retry-After, 2026-12-17) nor be retried per model
    or per batch: one request, every spot marked RateLimited."""
    from surf.http import RateLimited
    sess = LimitedSession()
    out = OM.fetch_many(pts(17), batch_size=15, sess=sess)
    assert len(sess.calls) == 1
    assert all(isinstance(e, RateLimited) for e in out.values())
    assert "429" in str(out["s0"]) and "Retry-After 3600" in str(out["s0"]) and "Hourly" in str(out["s0"])


def test_rate_limited_batch_is_not_retried_spot_by_spot(tmp_path, monkeypatch):
    from surf import metar
    from surf.http import RateLimited
    spots = json.loads((surf_fetch.ROOT / "spots.json").read_text())
    small = tmp_path / "spots.json"
    small.write_text(json.dumps({k: spots[k] for k in ("quebra-mar", "maresias")}))
    single = []
    monkeypatch.setattr(OM, "fetch_many", lambda points, **kw: {p["key"]: RateLimited("429") for p in points})
    monkeypatch.setattr(OM, "fetch", lambda *a, **k: single.append(a))
    monkeypatch.setattr(metar, "live_wind", lambda *a, **k: None)
    monkeypatch.setattr(surf_fetch, "ROOT", tmp_path)
    surf_fetch.main(["--all", "--provider", "openmeteo", "--spots-file", str(small)])
    assert single == []


def test_session_does_not_sleep_on_retry_after():
    from surf.http import make_session
    retry = make_session().get_adapter("https://x").max_retries
    assert 429 not in retry.status_forcelist and not retry.respect_retry_after_header
