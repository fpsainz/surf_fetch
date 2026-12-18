import json

import pytest

import surf_fetch
from surf import render
from surf.http import ProviderError
from tests.helpers import NOW, forecast, om_result


# The firmware only downloads the rendered .bin screens (no JSON parsing since v5 screens);
# the budget just keeps forecast.json small for Pages and the history.
BUDGET = 6500


@pytest.fixture(params=["quebra-mar", "morro-do-maluf"])
def fc(request):
    return forecast(request.param)


def test_output_is_small_and_complete(fc):
    raw = json.dumps(fc, ensure_ascii=False, separators=(",", ":"))
    assert len(raw.encode()) < BUDGET
    assert fc["v"] == 5
    assert len(fc["blocks"]) == 4 and len(fc["tides"]) == 4
    assert fc["blocks"][0]["time"] == "15:00"
    for b in fc["blocks"]:
        for k in ("score", "rating", "energy_kj", "power_label", "cleanliness",
                  "tide_trend", "gust_kt", "confidence"):
            assert k in b
        assert b["tide_trend"] in ("ENCHENDO", "VAZANDO", "PARADA")
    assert fc["tide_trend"] in ("ENCHENDO", "VAZANDO", "PARADA")
    assert "best_window_today" in fc and "best_window_tomorrow" in fc
    for k in ("weather_now", "swell_alert", "daily_forecast", "next24", "tide_24h"):
        assert k in fc
    assert all(b.get("is_best_slot", True) is True for b in fc["blocks"])  # only present when true


@pytest.mark.parametrize("spot", ["quebra-mar", "morro-do-maluf"])
def test_v5_output_with_14_days_is_under_budget(spot):
    fc = forecast(spot, days14=True)
    raw = json.dumps(fc, ensure_ascii=False, separators=(",", ":")).encode()
    assert len(raw) < BUDGET
    assert len(fc["daily_forecast"]) == 14 and fc["daily_forecast"][0]["date"] == "15/12"
    assert fc["weather_now"] == {"temp_c": 27, "temp_min_c": 26, "temp_max_c": 33, "humidity_pct": 86,
                                 "uv_index": 1, "uv_label": "BAIXO", "condition": "NUBL", "desc": "NUBLADO",
                                 # Quebra-Mar is ~0.1 deg further west: sunrise rounds 1 min later
                                 "sunrise": "05:12" if spot == "quebra-mar" else "05:11", "sunset": "18:48",
                                 "uv_max": 8, "uv_max_label": "M.ALTO", "uv_peak": "12h",
                                 "pressure_hpa": 1009, "pressure_trend": "ESTAVEL"}
    assert fc["facing"] == {"quebra-mar": 190, "morro-do-maluf": 145}[spot]
    n = fc["next24"]
    assert len(n["wind"]) == 24 and len(n["wd"]) == 8 and all(isinstance(v, int) for v in n["wind"] + n["wd"])
    assert len(n["h"]) == len(n["score"]) == len(n["rain"]) == 8 and len(n["temp"]) == 24
    assert n["t0"] == fc["blocks"][0]["ts"] == fc["tide_24h"]["t0"]  # one time axis for waves and tide
    assert n["rain"] == [14, 15, 53, 75, 72, 63, 51, 35]  # max hourly chance in each 3 h block
    assert len(fc["tide_24h"]["h_cm"]) == 25 and all(isinstance(v, int) for v in fc["tide_24h"]["h_cm"])
    worst = dict(fc, swell_alert={"date_label": "Qui 18/12", "days_away": 3, "ts": 1, "active": False,
                                  "h_min": 1.2, "h_max": 1.7, "period": 13, "direction_cardinal": "SSE",
                                  "score": 6.8, "rating": "CLÁSSICO", "confidence": "MEDIA",
                                  "summary": "Qui 18/12 • 1.2-1.7m 13s SSE (CLÁSSICO)"},
                 fallback="x" * 80, metar_age_min=10, wind_source="METAR_SBST")
    worst["blocks"][0]["live"] = True
    worst["weather_now"] = dict(fc["weather_now"], feels_c=31)  # the fixtures have no apparent_temperature
    assert len(json.dumps(worst, ensure_ascii=False, separators=(",", ":")).encode()) < BUDGET


def _lit(b, spot):
    from zoneinfo import ZoneInfo
    from surf import quality
    from tests.helpers import SPOTS, TZ
    cfg = SPOTS[spot]
    return quality.is_daylight_hour(b["ts"], ZoneInfo(TZ), cfg["lat"], cfg["lon"])


@pytest.mark.parametrize("spot", ["quebra-mar", "morro-do-maluf"])
def test_is_best_slot_at_most_one_and_is_top_daylight_block(spot):
    fc = forecast(spot)
    flagged = [b for b in fc["blocks"] if b.get("is_best_slot")]
    assert len(flagged) <= 1
    if flagged:
        assert _lit(flagged[0], spot)
        assert flagged[0]["score"] == max(b["score"] for b in fc["blocks"] if _lit(b, spot))
        assert flagged[0]["score"] >= 4.0


def test_best_slot_skips_night_blocks(monkeypatch):
    # Maluf fixture: the night blocks score highest (21h 4.4, 00h 4.5) but only a
    # daylight one (15h or 18h, 4.3; sun sets ~19h + twilight) can be the best slot.
    # Scenario built on the pre-calibration sizes: day/night logic, not the period loss.
    from surf import quality
    monkeypatch.setattr(quality, "PERIOD_LOSS_MIN", 1.0)
    fc = forecast("morro-do-maluf")
    scores = {b["time"]: b["score"] for b in fc["blocks"]}
    assert max(scores, key=scores.get) == "00:00"
    best = [b["time"] for b in fc["blocks"] if b.get("is_best_slot")]
    assert len(best) == 1 and best[0] in ("15:00", "18:00")


def test_night_run_never_highlights_03h():
    # real 14-day data, run at 23:10: blocks 21h, 00h, 03h, 06h. The 03h block reaches
    # dawn light (~04:53) in its last hour but starts in the dark: not eligible.
    from datetime import datetime
    from zoneinfo import ZoneInfo
    for spot in ("quebra-mar", "morro-do-maluf"):
        fc = forecast(spot, days14=True, now=datetime(2026, 12, 14, 23, 10, tzinfo=ZoneInfo("America/Sao_Paulo")))
        assert [b["time"] for b in fc["blocks"]] == ["21:00", "00:00", "03:00", "06:00"]
        assert not any(b.get("is_best_slot") for b in fc["blocks"][:3])


def test_night_run_highlights_nothing():
    from surf import model
    blocks = [{"ts": 1797304800 + i * 10800, "score": s, "rating": "x", "daylight": False}
              for i, s in enumerate((6.0, 7.0, 5.0, 4.5))]  # 03h..12h flags forced dark
    out = model.build_output(spot="x", source="s", blocks=blocks, tides=[], tz="America/Sao_Paulo", now=NOW)
    assert not any(b.get("is_best_slot") for b in out["blocks"])
    blocks[3]["daylight"] = True
    out = model.build_output(spot="x", source="s", blocks=blocks, tides=[], tz="America/Sao_Paulo", now=NOW)
    assert [b.get("is_best_slot", False) for b in out["blocks"]][-1] is True


def test_best_slot_threshold():
    from surf import model
    blocks = [{"ts": 1797271200 + i * 10800, "score": s, "rating": "x"} for i, s in enumerate((3.0, 3.9, 2.0, 1.0))]
    out = model.build_output(spot="x", source="s", blocks=blocks, tides=[], tz="America/Sao_Paulo",
                             now=NOW)
    assert not any(b.get("is_best_slot") for b in out["blocks"])  # nothing at least REGULAR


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

    class FrozenDatetime(surf_fetch.datetime):  # a hora das fixtures, não a do relógio
        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW.replace(tzinfo=None)

    monkeypatch.setattr(surf_fetch, "datetime", FrozenDatetime)
    out = tmp_path / "forecast.json"
    assert surf_fetch.main(["--out", str(out), *args]) == 0
    return json.loads(out.read_text())


def test_cli_falls_back_to_openmeteo(tmp_path, monkeypatch):
    fc = run_cli(tmp_path, monkeypatch, args=["--render"])
    assert fc["source"] == "open-meteo" and "403" in fc["fallback"]
    assert (tmp_path / "forecast.bin").stat().st_size == 26928  # 792x272 default: main screen
    assert (tmp_path / "forecast_14d.bin").stat().st_size == 26928  # ...and the 14-day screen
    assert (tmp_path / "forecast_14d.png").exists()


def test_cli_ensemble_fields_without_metar(tmp_path, monkeypatch):
    fc = run_cli(tmp_path, monkeypatch, live=None)  # METAR stale / failed
    assert fc["wind_source"] == "ENSEMBLE"
    assert fc["models_used"] == ["best_match", "ncep_gfswave025", "ecmwf_ifs", "icon_global", "gfs_seamless"]
    assert fc["confidence"] in ("ALTA", "MEDIA", "BAIXA")
    assert fc["tide_source"] == "HARM_SANTOS"
    assert not any(b.get("live") for b in fc["blocks"]) and "metar_age_min" not in fc
    assert len(json.dumps(fc, ensure_ascii=False, separators=(",", ":")).encode()) < BUDGET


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


# ------------------------------------------------------------- panoramic (v5)
ALERT = {"date_label": "Qui 17/12", "days_away": 2, "ts": 1797530400, "active": False, "h_min": 1.2,
         "h_max": 1.7, "period": 13, "direction_cardinal": "S", "score": 6.8, "rating": "BOM",
         "confidence": "MEDIA", "summary": "Qui 17/12 • 1.2-1.7m 13s S (BOM)"}
black = lambda im, box: im.crop(box).convert("L").histogram()[0]  # noqa: E731


def test_wide_frames_are_three_crowpanel_screens():
    fr = render.frames(forecast("morro-do-maluf", days14=True))
    assert list(fr) == ["forecast", "forecast_14d", "weather"] == list(render.SCREENS)
    for img in fr.values():
        assert img.size == (792, 272) and len(render.to_bin(img)) == 26928 == 792 * 272 // 8
    assert render.frames(forecast("quebra-mar"), 400, 300).keys() == {"forecast"}  # classic: one screen


def test_layout_choice_by_aspect():
    fc = forecast("quebra-mar", days14=True)
    assert render.render(fc, 296, 128).tobytes() == render.render_classic(fc, 296, 128).tobytes()
    assert render.render(fc).tobytes() == render.render_today(fc).tobytes()
    assert render.render(fc, 1584, 544).size == (1584, 544)  # panoramic, scaled


def test_alert_on_both_surf_screens_not_on_weather():
    fc = forecast("morro-do-maluf", days14=True)
    plain = render.frames(fc)
    fc["swell_alert"] = ALERT
    alert = render.frames(fc)
    assert black(alert["forecast"], (370, 8, 780, 32)) > black(plain["forecast"], (370, 8, 780, 32)) + 4000
    band = (10, 47, 782, 69)  # 14-day screen: full-width alert band under the header
    assert black(alert["forecast_14d"], band) > black(plain["forecast_14d"], band) + 8000
    thu = (156, 239, 206, 256)  # 3rd day (17/12): inverted date under the axis
    assert black(alert["forecast_14d"], thu) > black(plain["forecast_14d"], thu) + 200
    assert alert["weather"].tobytes() == plain["weather"].tobytes()  # weather screen has no surf


def test_no_alert_leaves_the_top_clean():
    fc = forecast("morro-do-maluf", days14=True)
    assert fc["swell_alert"] is None
    fr = render.frames(fc)
    assert black(fr["forecast"], (360, 0, 600, 34)) == 0      # no pill, no "SEM ALERTA" text
    assert black(fr["forecast_14d"], (10, 0, 360, 6)) == 0
    fc["best_window_today"] = None                            # night run: still no pill
    assert black(render.render_today(fc), (360, 0, 600, 34)) == 0


def test_today_screen_keeps_only_discreet_temperature_and_shows_live():
    fc = forecast("morro-do-maluf", days14=True)
    a = render.render_today(fc)
    wn = fc.pop("weather_now")
    b = render.render_today(fc)
    assert a.crop((0, 44, 792, 272)).tobytes() == b.crop((0, 44, 792, 272)).tobytes()  # body: no weather
    assert a.crop((0, 30, 360, 46)).tobytes() != b.crop((0, 30, 360, 46)).tobytes()    # header: 27°C
    fc["weather_now"] = wn
    fc["blocks"][0]["live"] = True
    c = render.render_today(fc)
    assert a.crop((10, 125, 345, 155)).tobytes() != c.crop((10, 125, 345, 155)).tobytes()


def test_weather_screen_three_columns():
    fc = forecast("morro-do-maluf", days14=True)
    a = render.render_weather(fc)
    px = a.convert("L").load()
    assert all(px[262, y] == 0 for y in range(12, 260)) and all(px[530, y] == 0 for y in range(12, 260))
    fc["weather_now"].pop("sunrise"); fc["weather_now"].pop("sunset")
    b = render.render_weather(fc)
    sun = (130, 215, 260, 240)  # col 1, SOL cell of the 2x2 grid
    assert black(a, sun) > black(b, sun) + 100
    fc["next24"]["rain"] = [None] * 8
    c = render.render_weather(fc)
    bars = (270, 150, 525, 237)  # col 2, rain bars in the lower half
    assert black(b, bars) > black(c, bars) + 3000
    fc["daily_forecast"] = []
    d = render.render_weather(fc)
    assert black(a, (535, 30, 792, 262)) > black(d, (535, 30, 792, 262)) + 2000


def test_tide_area_is_dithered_25_percent():
    img = render.render_today(forecast("morro-do-maluf", days14=True)).convert("L")
    px = img.load()
    # under the tide curve, below the wave line: one black pixel per 2x2 cell
    cell = [px[x, y] for x in range(600, 640) for y in range(206, 228)]
    assert 0.2 <= cell.count(0) / len(cell) <= 0.3


def test_tide_now_marker_moves_with_time():
    fc = forecast("morro-do-maluf", days14=True)
    a = render.render_today(fc)
    fc["updated_ts"] += 6 * 3600
    b = render.render_today(fc)
    chart = (400, 30, 792, 233)
    assert a.crop(chart).tobytes() != b.crop(chart).tobytes()


def test_good_blocks_have_solid_markers():
    fc = forecast("morro-do-maluf", days14=True)
    a = render.render_today(fc)
    fc["next24"]["score"] = [7.0] * 8
    b = render.render_today(fc)
    chart = (395, 60, 784, 230)
    assert black(b, chart) > black(a, chart) + 150


def test_wide_without_weather_or_series():
    fc = forecast("quebra-mar")  # 3-day fixtures: no weather, short outlook
    for k in ("weather_now", "daily_forecast", "swell_alert", "next24", "tide_24h"):
        fc.pop(k)
    for img in render.frames(fc).values():
        assert img.size == (792, 272)
