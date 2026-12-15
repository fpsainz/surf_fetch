import json

import pytest

import surf_fetch
from surf import render
from surf.http import ProviderError
from tests.helpers import NOW, forecast, om_result


@pytest.fixture(params=["quebra-mar", "morro-do-maluf"])
def fc(request):
    return forecast(request.param)


def test_output_is_small_and_complete(fc):
    raw = json.dumps(fc, ensure_ascii=False, separators=(",", ":"))
    assert len(raw.encode()) < 2500  # ESP32 / ArduinoJson budget
    assert fc["v"] == 3
    assert len(fc["blocks"]) == 4 and len(fc["tides"]) == 4
    assert fc["blocks"][0]["time"] == "15:00"
    for b in fc["blocks"]:
        for k in ("score", "rating", "energy_kj", "power_label", "cleanliness",
                  "tide_trend", "is_best_slot", "gust_kt", "confidence"):
            assert k in b
        assert b["tide_trend"] in ("ENCHENDO", "VAZANDO", "PARADA")
    assert fc["tide_trend"] in ("ENCHENDO", "VAZANDO", "PARADA")
    assert "best_window_today" in fc and "best_window_tomorrow" in fc


def test_is_best_slot_at_most_one_and_is_top(fc):
    flagged = [b for b in fc["blocks"] if b["is_best_slot"]]
    assert len(flagged) <= 1
    if flagged:
        assert flagged[0]["score"] == max(b["score"] for b in fc["blocks"])
        assert flagged[0]["score"] >= 4.0


def test_best_slot_threshold():
    from surf import model
    blocks = [{"ts": 1797271200 + i * 10800, "score": s, "rating": "x"} for i, s in enumerate((3.0, 3.9, 2.0, 1.0))]
    out = model.build_output(spot="x", source="s", blocks=blocks, tides=[], tz="America/Sao_Paulo",
                             now=NOW)
    assert not any(b["is_best_slot"] for b in out["blocks"])  # nothing at least REGULAR


@pytest.mark.parametrize("w,h", [(400, 300), (800, 480), (296, 128)])
def test_render_sizes(fc, w, h):
    img = render.render(fc, w, h)
    assert img.mode == "1" and img.size == (w, h)
    data = render.to_bin(img)
    assert len(data) == ((w + 7) // 8) * h
    ones = sum(bin(b).count("1") for b in data)
    assert 0 < ones < w * h * 0.5


def test_best_slot_is_inverted():
    fc = forecast("morro-do-maluf")
    for b in fc["blocks"]:
        b["is_best_slot"] = False
    plain = render.render(fc)
    fc["blocks"][2]["is_best_slot"] = True
    inv = render.render(fc)
    # column 3 (x 200..300) gets much darker when highlighted
    box = (205, 70, 295, 215)
    dark = lambda im: im.crop(box).convert("L").histogram()[0]  # noqa: E731  black pixels
    assert dark(inv) > dark(plain) + 5000


def test_render_without_windows():
    fc = forecast()
    fc["best_window_today"] = fc["best_window_tomorrow"] = None
    assert render.render(fc).size == (400, 300)


def test_bin_polarity():
    from PIL import Image
    img = Image.new("1", (8, 1), 1)
    img.putpixel((0, 0), 0)  # one black pixel at x=0
    assert render.to_bin(img) == bytes([0b10000000])


def _blocked(cfg):
    raise ProviderError("HTTP 403 (Cloudflare/WAF block)")


def run_cli(tmp_path, monkeypatch, live=None, args=()):
    from surf import metar
    monkeypatch.setitem(surf_fetch.PROVIDERS, "surfline", _blocked)
    monkeypatch.setitem(surf_fetch.PROVIDERS, "openmeteo", lambda cfg: om_result())
    monkeypatch.setattr(metar, "live_wind", lambda *a, **k: live)
    out = tmp_path / "forecast.json"
    assert surf_fetch.main(["--out", str(out), *args]) == 0
    return json.loads(out.read_text())


def test_cli_falls_back_to_openmeteo(tmp_path, monkeypatch):
    fc = run_cli(tmp_path, monkeypatch, args=["--render"])
    assert fc["source"] == "open-meteo" and "403" in fc["fallback"]
    assert (tmp_path / "forecast.bin").stat().st_size == 15000


def test_cli_ensemble_fields_without_metar(tmp_path, monkeypatch):
    fc = run_cli(tmp_path, monkeypatch, live=None)  # METAR stale / failed
    assert fc["wind_source"] == "ENSEMBLE"
    assert fc["models_used"] == ["best_match", "ncep_gfswave025", "ecmwf_ifs025", "gfs_seamless"]
    assert fc["confidence"] in ("ALTA", "MEDIA", "BAIXA")
    assert fc["tide_source"] == "HARM_SANTOS"
    assert not any(b.get("live") for b in fc["blocks"]) and "metar_age_min" not in fc
    assert len(json.dumps(fc, ensure_ascii=False, separators=(",", ":")).encode()) < 2500


def test_cli_uses_fresh_metar(tmp_path, monkeypatch):
    import time
    live = {"icao": "SBST", "kt": 9.0, "dir": 20.0, "gust": None, "obs_ts": int(time.time()) - 600,
            "age_min": 10, "raw": "METAR SBST"}
    fc = run_cli(tmp_path, monkeypatch, live=live)
    assert fc["wind_source"] == "METAR_SBST" and fc["metar_age_min"] == 10
    b0 = fc["blocks"][0]
    assert b0["live"] is True and b0["wind_kt"] == 9 and b0["wind_type"] == "Offshore"


def test_cli_tide_model_off_uses_open_meteo(tmp_path, monkeypatch):
    spots = json.loads((surf_fetch.ROOT / "spots.json").read_text())
    spots["quebra-mar"].pop("tide_model")
    f = tmp_path / "spots.json"
    f.write_text(json.dumps(spots))
    fc = run_cli(tmp_path, monkeypatch, args=["--spots-file", str(f)])
    assert fc["tide_source"] == "OPEN_METEO"


def test_render_confidence_and_live():
    fc = forecast("morro-do-maluf")
    fc["confidence"] = "ALTA"
    fc["blocks"][0]["live"] = True
    a = render.render(fc)
    fc["confidence"] = None
    fc["blocks"][0].pop("live")
    b = render.render(fc)
    hdr = (150, 0, 330, 24)
    blk = (2, 64, 45, 86)
    black = lambda im, box: im.crop(box).convert("L").histogram()[0]  # noqa: E731
    assert black(a, hdr) > black(b, hdr)   # CONF + dots drawn
    assert black(a, blk) != black(b, blk)  # LIVE tag drawn


def test_cli_keeps_previous_file_when_all_fail(tmp_path, monkeypatch):
    def fail(cfg):
        raise ProviderError("down")
    monkeypatch.setitem(surf_fetch.PROVIDERS, "surfline", fail)
    monkeypatch.setitem(surf_fetch.PROVIDERS, "openmeteo", fail)
    out = tmp_path / "forecast.json"
    out.write_text('{"old":true}')
    assert surf_fetch.main(["--out", str(out)]) == 1
    assert out.read_text() == '{"old":true}'
