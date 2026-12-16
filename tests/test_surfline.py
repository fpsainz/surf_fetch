import pytest

from surf import surfline
from surf.http import ProviderError, get_json
from tests.fixtures import surfline_sample as S


def test_parse_search_keeps_only_spots():
    spots = surfline.parse_search(S.SEARCH)
    assert [s["id"] for s in spots] == ["5842041f4e65fad6a7708aaa"]
    assert spots[0]["lat"] == -23.97


def test_parse_forecast_metric_hourly():
    r = surfline.parse_forecast(S.wave(), S.wind(), S.TIDES)
    hours = r["hours"]
    assert len(hours) == 9 * 3  # 3-hourly rows expanded to hourly
    assert all(b["ts"] - a["ts"] == 3600 for a, b in zip(hours, hours[1:]))
    h = hours[3]
    assert (h["surf_min"], h["surf_max"]) == (0.6, 1.0)
    assert len(h["swells"]) == 2  # zero-height swell dropped
    assert (h["wind_kt"], h["gust_kt"], h["wind_type"]) == (10, 14, "Offshore")
    assert [t["type"] for t in r["tides"]] == ["HIGH", "LOW"] * 3
    assert len(r["tide_series"]) == 9  # NORMAL rows kept for interpolation


def test_parse_forecast_converts_imperial():
    h = surfline.parse_forecast(S.wave("FT"), S.wind("KPH"), S.TIDES)["hours"][3]
    assert h["surf_max"] == pytest.approx(1.0)
    assert h["swells"][1]["h"] == pytest.approx(0.9)
    assert h["wind_kt"] == pytest.approx(10 / 1.852)


def test_parse_forecast_empty_raises():
    with pytest.raises(ProviderError):
        surfline.parse_forecast({"data": {"wave": []}}, {}, {})


def test_parse_conditions():
    assert surfline.parse_conditions(S.CONDITIONS) == {"rating_am": "FAIR", "rating_pm": "POOR"}
    assert surfline.parse_conditions({}) == {}


class FakeResp:
    def __init__(self, status, ctype, body=None, headers=None):
        self.status_code = status
        self.headers = {"Content-Type": ctype, **(headers or {})}
        self._body = body

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, resp):
        self.resp = resp

    def get(self, *a, **k):
        return self.resp


def test_cloudflare_block_is_provider_error():
    sess = FakeSession(FakeResp(403, "text/html", headers={"cf-ray": "abc"}))
    with pytest.raises(ProviderError, match="403.*Cloudflare"):
        get_json(sess, "https://services.surfline.com/x")


def test_html_200_is_provider_error():
    with pytest.raises(ProviderError, match="non-JSON"):
        get_json(FakeSession(FakeResp(200, "text/html")), "https://x")


def test_parse_forecast_skips_tide_extreme_without_height():
    import copy
    tides = copy.deepcopy(S.TIDES)
    rows = tides["data"]["tides"]
    first = next(t for t in rows if t["type"].upper() in ("HIGH", "LOW"))
    first["height"] = None
    r = surfline.parse_forecast(S.wave(), S.wind(), tides)
    assert len(r["tides"]) == 5
    assert all(t["h"] is not None for t in r["tides"])
