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
    assert len(raw.encode()) < 5000  # ESP32-S3 / ArduinoJson budget (v4 with 14 days)
    assert fc["v"] == 4
    assert len(fc["blocks"]) == 4 and len(fc["tides"]) == 4
    assert fc["blocks"][0]["time"] == "15:00"
    for b in fc["blocks"]:
        for k in ("score", "rating", "energy_kj", "power_label", "cleanliness",
                  "tide_trend", "is_best_slot", "gust_kt", "confidence"):
            assert k in b
        assert b["tide_trend"] in ("ENCHENDO", "VAZANDO", "PARADA")
    assert fc["tide_trend"] in ("ENCHENDO", "VAZANDO", "PARADA")
    assert "best_window_today" in fc and "best_window_tomorrow" in fc
    for k in ("weather_now", "swell_alert", "daily_forecast"):
        assert k in fc


@pytest.mark.parametrize("spot", ["quebra-mar", "morro-do-maluf"])
def test_v4_output_with_14_days_is_under_budget(spot):
    fc = forecast(spot, days14=True)
    raw = json.dumps(fc, ensure_ascii=False, separators=(",", ":")).encode()
    assert len(raw) < 5000
    assert len(fc["daily_forecast"]) == 14 and fc["daily_forecast"][0]["date"] == "15/12"
    assert fc["weather_now"] == {"temp": 27, "wx": "NUBL", "code": 3}
    worst = dict(fc, swell_alert={"date_label": "Qui 18/12", "days_away": 3, "ts": 1, "active": False,
                                  "h_min": 1.2, "h_max": 1.7, "period": 13, "direction_cardinal": "SSE",
                                  "score": 6.8, "rating": "CLÁSSICO", "confidence": "MEDIA",
                                  "summary": "Qui 18/12 • 1.2-1.7m 13s SSE (CLÁSSICO)"},
                 fallback="x" * 120, metar_age_min=10)
    assert len(json.dumps(worst, ensure_ascii=False, separators=(",", ":")).encode()) < 5000


def _lit(b, spot):
    from zoneinfo import ZoneInfo
    from surf import quality
    from tests.helpers import SPOTS, TZ
    cfg = SPOTS[spot]
    return quality.is_daylight_hour(b["ts"], ZoneInfo(TZ), cfg["lat"], cfg["lon"])


@pytest.mark.parametrize("spot", ["quebra-mar", "morro-do-maluf"])
def test_is_best_slot_at_most_one_and_is_top_daylight_block(spot):
    fc = forecast(spot)
    flagged = [b for b in fc["blocks"] if b["is_best_slot"]]
    assert len(flagged) <= 1
    if flagged:
        assert _lit(flagged[0], spot)
        assert flagged[0]["score"] == max(b["score"] for b in fc["blocks"] if _lit(b, spot))
        assert flagged[0]["score"] >= 4.0


def test_best_slot_skips_night_blocks():
    # Maluf fixture: 00h scores 4.5 (night), 18h scores 4.3 (sun sets ~19h + twilight)
    fc = forecast("morro-do-maluf")
    best = {b["time"]: b["is_best_slot"] for b in fc["blocks"]}
    assert best == {"15:00": False, "18:00": True, "21:00": False, "00:00": False}


def test_night_run_never_highlights_03h():
    # real 14-day data, run at 23:10: blocks 21h, 00h, 03h, 06h. The 03h block reaches
    # dawn light (~04:53) in its last hour but starts in the dark: not eligible.
    from datetime import datetime
    from zoneinfo import ZoneInfo
    for spot in ("quebra-mar", "morro-do-maluf"):
        fc = forecast(spot, days14=True, now=datetime(2026, 12, 14, 23, 10, tzinfo=ZoneInfo("America/Sao_Paulo")))
        assert [b["time"] for b in fc["blocks"]] == ["21:00", "00:00", "03:00", "06:00"]
        assert not any(b["is_best_slot"] for b in fc["blocks"][:3])


def test_night_run_highlights_nothing():
    from surf import model
    blocks = [{"ts": 1797304800 + i * 10800, "score": s, "rating": "x", "daylight": False}
              for i, s in enumerate((6.0, 7.0, 5.0, 4.5))]  # 03h..12h flags forced dark
    out = model.build_output(spot="x", source="s", blocks=blocks, tides=[], tz="America/Sao_Paulo", now=NOW)
    assert not any(b["is_best_slot"] for b in out["blocks"])
    blocks[3]["daylight"] = True
    out = model.build_output(spot="x", source="s", blocks=blocks, tides=[], tz="America/Sao_Paulo", now=NOW)
    assert [b["is_best_slot"] for b in out["blocks"]][-1] is True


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
    plain = render.render(fc, 400, 300)
    fc["blocks"][2]["is_best_slot"] = True
    inv = render.render(fc, 400, 300)
    # column 3 (x 200..300) gets much darker when highlighted
    box = (205, 70, 295, 215)
    dark = lambda im: im.crop(box).convert("L").histogram()[0]  # noqa: E731  black pixels
    assert dark(inv) > dark(plain) + 5000


def test_render_without_windows():
    fc = forecast()
    fc["best_window_today"] = fc["best_window_tomorrow"] = None
    assert render.render(fc, 400, 300).size == (400, 300)
    assert render.render(fc).size == (792, 272)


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
    assert (tmp_path / "forecast.bin").stat().st_size == 26928  # 792x272 default


def test_cli_ensemble_fields_without_metar(tmp_path, monkeypatch):
    fc = run_cli(tmp_path, monkeypatch, live=None)  # METAR stale / failed
    assert fc["wind_source"] == "ENSEMBLE"
    assert fc["models_used"] == ["best_match", "ncep_gfswave025", "ecmwf_ifs025", "gfs_seamless"]
    assert fc["confidence"] in ("ALTA", "MEDIA", "BAIXA")
    assert fc["tide_source"] == "HARM_SANTOS"
    assert not any(b.get("live") for b in fc["blocks"]) and "metar_age_min" not in fc
    assert len(json.dumps(fc, ensure_ascii=False, separators=(",", ":")).encode()) < 5000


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
    a = render.render(fc, 400, 300)
    fc["confidence"] = None
    fc["blocks"][0].pop("live")
    b = render.render(fc, 400, 300)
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


# ------------------------------------------------------------- panoramic
ALERT = {"date_label": "Qui 17/12", "days_away": 2, "ts": 1797530400, "active": False, "h_min": 1.2,
         "h_max": 1.7, "period": 13, "direction_cardinal": "S", "score": 6.8, "rating": "BOM",
         "confidence": "MEDIA", "summary": "Qui 17/12 • 1.2-1.7m 13s S (BOM)"}
black = lambda im, box: im.crop(box).convert("L").histogram()[0]  # noqa: E731


def test_wide_frame_is_crowpanel_size():
    img = render.render(forecast("morro-do-maluf", days14=True))
    assert img.size == (792, 272) and len(render.to_bin(img)) == 26928 == 792 * 272 // 8


def test_layout_choice_by_aspect():
    fc = forecast("quebra-mar", days14=True)
    assert render.render(fc, 296, 128).tobytes() == render.render_classic(fc, 296, 128).tobytes()
    assert render.render(fc, 1584, 544).size == (1584, 544)  # panoramic, scaled


def test_alert_band_and_alert_day_inverted():
    fc = forecast("morro-do-maluf", days14=True)
    plain = render.render(fc)
    fc["swell_alert"] = ALERT
    alert = render.render(fc)
    band = (0, 39, 792, 60)
    assert black(alert, band) > black(plain, band) + 10000  # filled band
    thu = (114, 228, 167, 271)  # 3rd column of the 14-day strip = 17/12
    assert black(alert, thu) > black(plain, thu) + 1000


def test_wide_without_weather_or_daily():
    fc = forecast("quebra-mar")  # 3-day fixtures: no weather, short outlook
    fc.pop("weather_now"); fc.pop("daily_forecast"); fc.pop("swell_alert")
    assert render.render(fc).size == (792, 272)


def test_no_alert_band_points_to_best_day_when_header_shows_tomorrow():
    fc = forecast("morro-do-maluf", days14=True)
    a = render.render(fc)
    fc["best_window_today"] = None  # night run: header switches to AMANHÃ
    b = render.render(fc)
    band = (0, 39, 792, 60)
    assert a.crop(band).tobytes() != b.crop(band).tobytes()
