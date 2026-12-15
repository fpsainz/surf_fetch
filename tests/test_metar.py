from datetime import datetime, timedelta, timezone

import requests

from surf import metar, quality
from tests.helpers import NOW, SPOTS, TZ, load, om_result

OBS = datetime.fromtimestamp(1797282000, timezone.utc)  # METAR SBST 142100Z 26003KT


def test_parse_real_payload():
    o = metar.parse(load("metar_sbst"), "SBST")
    assert (o["kt"], o["dir"], o["obs_ts"]) == (3, 260, 1797282000)
    assert o["raw"].startswith("METAR SBST 142100Z")


def test_parse_variable_and_calm():
    vrb = [{"icaoId": "SBST", "obsTime": 10, "wdir": "VRB", "wspd": 2}]
    assert metar.parse(vrb, "SBST")["dir"] is None
    calm = [{"icaoId": "SBST", "obsTime": 10, "wdir": 0, "wspd": 0}]
    assert metar.parse(calm, "SBST")["dir"] is None
    assert metar.parse([{"icaoId": "SBSP", "obsTime": 10, "wspd": 5}], "SBST") is None
    assert metar.parse([], "SBST") is None


def test_freshness_limit_90_min():
    o = metar.parse(load("metar_sbst"), "SBST")
    assert metar.fresh(o, OBS + timedelta(minutes=30))["age_min"] == 30
    assert metar.fresh(o, OBS + timedelta(minutes=90)) is not None
    assert metar.fresh(o, OBS + timedelta(minutes=91)) is None          # stale: base closed
    assert metar.fresh(o, OBS - timedelta(minutes=30)) is None          # from the future
    assert metar.fresh(o, OBS + timedelta(minutes=100), max_age_min=120) is not None


class Sess:
    def __init__(self, resp=None, exc=None):
        self.resp, self.exc = resp, exc

    def get(self, *a, **k):
        if self.exc:
            raise self.exc
        return self.resp


class R:
    def __init__(self, status, ctype, body=None):
        self.status_code, self._body = status, body
        self.headers = {"Content-Type": ctype}

    def json(self):
        return self._body


def test_live_wind_network_failure_returns_none():
    s = Sess(exc=requests.ConnectionError("dns"))
    assert metar.live_wind("SBST", OBS, sess=s) is None
    assert metar.live_wind("SBST", OBS, sess=Sess(R(503, "text/html"))) is None
    assert metar.live_wind("SBST", OBS, sess=Sess(R(200, "text/html"))) is None
    assert metar.live_wind("SBST", OBS, sess=Sess(R(200, "application/json", {"x": 1}))) is None


def test_live_wind_ok_and_stale():
    s = Sess(R(200, "application/json", load("metar_sbst")))
    assert metar.live_wind("SBST", OBS + timedelta(minutes=20), sess=s)["kt"] == 3
    assert metar.live_wind("SBST", OBS + timedelta(hours=3), sess=s) is None


def test_live_wind_only_touches_current_block():
    prof = quality.profile_from_cfg(SPOTS["quebra-mar"])
    live = {"icao": "SBST", "kt": 14.0, "dir": 10.0, "gust": 20.0, "obs_ts": 0}
    q = quality.analyze(om_result(), prof, TZ, NOW, live_wind=live)
    assert q["live_wind_used"]
    cur = [b for b in q["blocks"] if b["live"]]
    assert len(cur) == 1 and cur[0]["ts"] == int(NOW.replace(hour=15, minute=0).timestamp())
    assert cur[0]["wind_kt"] == 14 and cur[0]["wind_type"] == "Offshore"  # N wind, S-facing beach
    base = quality.analyze(om_result(), prof, TZ, NOW)
    nxt = [b for b in q["blocks"] if b["ts"] == cur[0]["ts"] + 10800][0]
    assert nxt == [b for b in base["blocks"] if b["ts"] == nxt["ts"]][0]


def test_no_live_wind_keeps_ensemble():
    prof = quality.profile_from_cfg(SPOTS["quebra-mar"])
    q = quality.analyze(om_result(), prof, TZ, NOW, live_wind=None)
    assert not q["live_wind_used"] and not any(b["live"] for b in q["blocks"])
