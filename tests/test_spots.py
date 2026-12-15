import json
from pathlib import Path

import pytest

import surf_fetch
from surf import openmeteo, surfline
from tests.fixtures import surfline_sample as S

ROOT = Path(__file__).resolve().parents[1]
SPOTS = surf_fetch.load_spots(ROOT / "spots.json")


def cfg_for(key, *argv):
    return surf_fetch.resolve_spot(surf_fetch.parse_args(list(argv)), SPOTS, key)


def test_spots_json_has_both_peaks():
    assert SPOTS["quebra-mar"]["surfline_spot_id"] == "5842041f4e65fad6a7708efa"
    assert SPOTS["morro-do-maluf"]["surfline_spot_id"] == "5842041f4e65fad6a7708e8c"
    for s in SPOTS.values():
        assert len(s["surfline_spot_id"]) == 24


def test_defaults_for_calibration():
    from surf import quality
    cfg = surf_fetch.resolve_spot(surf_fetch.parse_args(["--spot", "Nowhere", "--lat", "1", "--lon", "2"]), {})
    assert cfg["tide_datum_offset"] == 0.0
    assert quality.profile_from_cfg(cfg).attenuation(180) == 1.0


def test_spot_id_maps_back_to_config():
    cfg = surf_fetch.resolve_spot(surf_fetch.parse_args(["--spot-id", "5842041f4e65fad6a7708e8c"]), SPOTS)
    assert cfg["key"] == "morro-do-maluf" and cfg["facing"] == 145


def test_configured_id_skips_search(monkeypatch):
    def no_search(*a, **k):
        raise AssertionError("search must not be called when surfline_spot_id is set")
    seen = {}
    monkeypatch.setattr(surfline, "search_spot", no_search)
    monkeypatch.setattr(surfline, "fetch", lambda sid, sess=None: seen.setdefault("id", sid) and
                        {"source": "surfline", "hours": [], "tide_series": [], "tides": [], "extra": {}})
    surf_fetch.try_surfline(cfg_for("quebra-mar"))
    assert seen["id"] == "5842041f4e65fad6a7708efa"


def test_datum_offset_passed_to_openmeteo(monkeypatch):
    calls = {}

    def fake_om(lat, lon, **kw):
        calls.update(kw, lat=lat, lon=lon)
        return {"source": "open-meteo", "hours": [], "tide_series": [], "tides": [], "extra": {}}
    monkeypatch.setattr(openmeteo, "fetch", fake_om)
    surf_fetch.try_openmeteo(cfg_for("quebra-mar"))
    assert calls == {"datum_offset": 0.8, "lat": -23.972, "lon": -46.351, "tz": "America/Sao_Paulo"}


def test_spots_enable_harmonic_tide_and_metar():
    for cfg in SPOTS.values():
        assert cfg["tide_model"] == "santos_harmonic"
        assert cfg["metar"] == "SBST" and cfg["metar_max_age_min"] == 90


def test_surfline_break_height_not_attenuated():
    from surf import quality
    hours = surfline.parse_forecast(S.wave(), S.wind(), S.TIDES)["hours"]
    e = quality.evaluate_hour(hours[3], quality.profile_from_cfg(SPOTS["quebra-mar"]), [])
    assert (e["surf_min"], e["surf_max"]) == (0.6, 1.0)


def test_profiles_in_spots_json():
    for key in SPOTS:
        cfg = SPOTS[key]
        assert cfg["min_surfable_m"] > 0 and cfg["ideal_tide"]["preferred_trend"] in ("RISING", "FALLING", "ANY")
        assert all(len(s) == 3 for s in cfg["directional_attenuation"])
        assert "swell_attenuation" not in cfg


def test_all_writes_one_folder_per_spot(tmp_path, monkeypatch):
    from surf import metar
    from tests.helpers import om_result
    monkeypatch.setattr(metar, "live_wind", lambda *a, **k: None)
    monkeypatch.setattr(surf_fetch, "ROOT", tmp_path)
    monkeypatch.setitem(surf_fetch.PROVIDERS, "surfline", lambda cfg: om_result())
    assert surf_fetch.main(["--all", "--render", "--spots-file", str(ROOT / "spots.json")]) == 0
    for key, name in (("quebra-mar", "Quebra-Mar"), ("morro-do-maluf", "Morro do Maluf")):
        fc = json.loads((tmp_path / "output" / key / "forecast.json").read_text())
        assert fc["spot"] == name
        assert (tmp_path / "output" / key / "forecast.bin").exists()


def test_all_rejects_out():
    with pytest.raises(SystemExit):
        surf_fetch.main(["--all", "--out", "x.json"])
