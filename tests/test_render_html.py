"""HTML/CSS/SVG engine of the 792x272 screens (surf/render_html.py).

Page tests check the generated HTML (no browser). Frame tests screenshot it in
headless Chromium (Playwright): they are skipped locally when Chromium isn't
installed (`python -m playwright install chromium`), but fail in CI.

Visual regression: golden PNGs in tests/fixtures/html/. Text antialiasing may vary
slightly between machines, so a few pixels may differ (HTML_TOLERANCE). After an
INTENTIONAL layout change:  UPDATE_GOLDEN=1 python -m pytest tests/test_render_html.py
"""
import os
import re

import pytest
from PIL import Image, ImageChops

import surf_fetch
from surf import render, render_html as H
from tests.helpers import FX, forecast
from tests.test_render_cli import ALERT, run_cli

GOLDEN_DIR = FX / "html"
HTML_TOLERANCE = 0.005  # share of the 215 424 pixels allowed to differ from the golden


def fc14(spot="morro-do-maluf", alert=False, live=False):
    fc = forecast(spot, days14=True)
    if alert:
        fc["swell_alert"] = dict(ALERT)
    if live:
        fc["blocks"][0]["live"] = True
    return fc


def pages(fc):
    return {s: H.page(s, fc) for s in H.SCREENS}


# ---------------------------------------------------------------- pages (no browser)
def test_pages_are_offline_and_use_local_fonts():
    for screen, html in pages(fc14(alert=True, live=True)).items():
        assert html.startswith("<!DOCTYPE html>")
        assert "://" not in html, screen  # no CDN, no web font service: renders offline
        fonts = re.findall(r'url\("fonts/([^"]+)"\)', html)
        assert sorted(fonts) == sorted(H.FONT_FILES) and all((H.FONT_DIR / f).is_file() for f in fonts)
    assert (H.FONT_DIR / "LICENSE-Inter.txt").is_file() and (H.FONT_DIR / "LICENSE-JetBrainsMono.txt").is_file()


def test_alert_only_when_set_and_never_a_no_alert_text():
    plain = pages(fc14())
    for html in plain.values():
        assert "ALERTA" not in html and "SEM ALERTA" not in html and "SWELL" not in html
    alert = pages(fc14(alert=True))  # fixture alert: Qui 17/12, 2 days ahead
    assert "SWELL QUI 17</span>" in alert["forecast"] and 'class="swtag"' not in plain["forecast"]
    assert 'class="wxs"' in alert["forecast"]  # the weather band stays: the alert is a tag beside AGORA
    assert ">LIVE<" not in pages(fc14(alert=True, live=True))["forecast"]  # METAR wind: no tag on screen
    assert "SWELL" not in alert["forecast_14d"]  # day 3: not in the trend week
    assert alert["weather"] == plain["weather"]  # the weather screen has no surf
def test_14d_best_day_count_and_no_quality_words():
    fc = fc14()
    html = pages(fc)["forecast_14d"]
    for word in ("REGULAR", "FRACO", "RUIM", "CLÁSSICO"):
        assert word not in html
    good = [d for d in fc["daily_forecast"] if (d["best_score"] or 0) >= 4]
    assert f'<span class="big">{len(good)}</span><span class="txt">dias que valem<br>o surf' in html
    assert html.count('class="crisp bar win"') == len(good)  # solid bars = days worth it
    assert '<span class="big">Dom 27</span>' in html  # the best of them
def test_condition_scale_is_the_engine_scale():
    assert [H.level(v) for v in (None, 1.9, 2.0, 3.9, 4.0, 5.9, 6.0, 7.9, 8.0, 9.5)] == [
        (0, "--"), (1, "FLAT"), (2, "RUIM"), (2, "RUIM"), (3, "REGULAR"), (3, "REGULAR"),
        (4, "BOM"), (4, "BOM"), (5, "CLÁSSICO"), (5, "CLÁSSICO")]


def test_long_level_shrinks_the_best_window_box():
    fc = fc14()
    fc["best_window_today"] = dict(fc.get("best_window_today") or {}, window="09h-12h", score=9.0)
    assert '<div class="wbox long">' in H.page("forecast", fc)
    fc["best_window_today"]["score"] = 7.0  # BOM: tamanho normal
    assert '<div class="wbox">' in H.page("forecast", fc)
def test_screen1_hero_weather_and_uv():
    fc = fc14()
    html = H.page("forecast", fc)
    assert '<div class="verdict fit">RUIM</div>' in html and '<div class="hnow">0,2–0,4<small>m</small></div>' in html
    assert ">27°</span>" in html and "nublado<br>26°–33°" in html
    assert ">UV 1</span>" in html and "índice<br>baixo" in html
    assert "°C</span>" not in html  # no water temperature in the fixture: the item is left out
    fc["water_c"] = 28
    assert "28 °C</span>" in H.page("forecast", fc)
def test_best_window_only_from_regular_else_next_good_day():
    fc = fc14()
    html = H.page("forecast", fc)  # today's best window is RUIM (2.5): show the next good day instead
    assert "Melhor" not in html and "<span>Próximo bom</span><b>Ter 22 · 0,6 m</b>" in html
    assert 'class="crisp bar win"' not in html
    fc["best_window_today"].update(score=6.4, window="09h-12h")
    fc["best_window_today"]["start"] = fc["day"]["t0"] + 3 * 3600
    fc["best_window_today"]["end"] = fc["day"]["t0"] + 6 * 3600
    html = H.page("forecast", fc)
    assert "<b>Melhor 09h–12h · BOM</b>" in html and "Próximo bom" not in html
    assert html.count('class="crisp bar win"') == 3  # 09h, 10h, 11h: the window's bars turn solid
    for d in fc["daily_forecast"]:
        d["best_score"] = 1.0
    fc["best_window_today"]["score"] = 3.0
    assert "Sem dia bom em 14 dias" in H.page("forecast", fc)
def test_chart_covers_the_focus_day_06h_21h():
    fc = fc14()
    html = H.page("forecast", fc)
    hours = re.findall(r'>(\d\dh)</text>', html)
    assert hours == ["06h", "09h", "12h", "15h", "18h", "21h"]
    assert html.count('class="crisp bar') == 16  # one bar per hour
    assert re.findall(r'class="hv[^"]*"[^>]*>([\d,]+)<', html) == ["0,4", "0,3", "0,5", "0,4", "0,3", "0,5"]
def test_wind_every_3h_tide_behind_the_bars_and_now_line():
    fc = fc14()
    html = H.page("forecast", fc)
    arrows = re.findall(r'<g transform="translate\((\d+) 76\) rotate\((\d+)\)"><path d="M0 -(\d+) [^"]*" '
                        r'fill="(#\w+)"[^>]*/>(<path d="M0 -\d+ [^"]*" fill="#000"/>)?', html)
    assert [int(r) for _, r, *_ in arrows] == [(fc["day"]["wd"][k] + 180) % 360 for k in range(0, 16, 3)]
    assert all(s == "12" for _, _, s, *_ in arrows)  # < 8 kt: the small arrow
    kinds = ["T" if f == "#000" else "L" if half else "M" for *_, f, half in arrows]
    assert kinds == fc["day"]["wt"][::3] == ["T", "L", "M", "M", "L", "L"]  # SSO and L at Maluf: lateral
    assert ">3 kt</text>" in html and ">ONO</text>" in html
    assert html.index('fill="url(#d25t)"') < html.index('class="crisp bar')  # tide drawn first, behind
    assert ">seca 12h58</text>" in html and ">cheia 18h35</text>" in html
    assert ">AGORA</text>" not in html  # only the line (2026-12-15)
    assert re.search(r'<line x1="[\d.]+" y1="60" x2="[\d.]+" y2="246"', html)
    fc["day"]["w"] = [20] * 16
    fc["day"]["wt"] = ["T"] * 16
    html = H.page("forecast", fc)
    assert 'd="M0 -18 ' in html and 'fill="#000"/>' in html  # strong offshore: big solid arrow
def test_tide_extremes_from_the_hourly_curve():
    ext = H._extremes(0, [100, 120, 130, 120, 100, 80, 70, 80], [])
    assert [(round(ts / 3600, 2), round(h, 2), hi) for ts, h, hi in ext] == [(2.0, 1.3, True), (6.0, 0.7, False)]
    exact = [{"ts": 7400, "h": 1.31, "type": "CHEIA"}]
    assert H._extremes(0, [100, 120, 130, 120, 100], exact) == [(7400, 1.31, True)]  # snapped to the harmonic


def test_14d_arrows_follow_the_swell_direction():
    fc = fc14()
    html = H.page("forecast_14d", fc)
    rot = [float(r) for r in re.findall(r"translate\(\d+ 237\) rotate\(([\d.]+)\)", html)]
    want = [(render.CARD_DEG[d["swell_card"]] + 180) % 360 for d in fc["daily_forecast"] if d.get("swell_card")]
    assert rot == want and len(rot) == 14
    assert rot[6] == 0  # Seg 21, swell from S: the arrow points north (where it travels)
def test_weather_page_now_24h_and_week():
    fc = fc14()
    html = H.page("weather", fc)
    for text in ("Nublado", ">27<", "1009 hPa</b> estável", "86%", "3 kt OSO", "lateral",  # now
                 ">75%<", "às 15h", "UV 8", "muito alto", "pico 12h",                     # top band
                 ">18h48<", ">Qua<", ">31°<", ">26°<"):                                   # next 24 h
        assert text in html
    for gone in ("TEMPO", "AGORA", "PRÓXIMAS 24 HORAS", "PRÓXIMOS 7 DIAS", "raj.", "água"):
        assert gone not in html  # no section labels; no gust (3 kt); no water in the fixtures
    assert html.count('class="crisp" x1="252.5"') == 1 and html.count('x1="528.5"') == 1
    week = re.findall(r'<text x="(\d+)" y="68" font-size="12" text-anchor="middle">(\w+)</text>', html)
    assert [d for _, d in week] == ["Qua", "Qui", "Sex", "Sáb", "Dom", "Seg", "Ter"]  # from tomorrow
    assert html.count('y="259" font-size="11"') == 7


def test_weather_feels_like_gust_and_water_only_when_they_matter():
    fc = fc14()
    fc["weather_now"]["feels_c"] = 28  # 1° off: hidden
    assert "thermometer" not in H.page("weather", fc) and '°</span></div></div>' not in H.page("weather", fc)
    fc["weather_now"]["feels_c"] = 29
    assert "29°</span>" in H.page("weather", fc)
    b = fc["blocks"][0]
    b.update(wind_kt=14, gust_kt=20)  # 6 kt over the mean: not a gust
    assert "raj." not in H.page("weather", fc)
    b.update(wind_kt=12, gust_kt=27)
    assert "raj. 27" in H.page("weather", fc)
    fc["water_c"] = 22
    assert "água <b>22°C</b>" in H.page("weather", fc)


@pytest.mark.parametrize("facing,deg,kind", [(145, 315, "T"), (190, 315, "L"), (145, 45, "L"),
                                              (190, 30, "T"), (145, 140, "M"), (190, 180, "M")])
def test_beach_compass_kinds_per_spot(facing, deg, kind):
    # Maluf faces SE (145): NO is terral; Quebra-Mar faces S (190): NO is lateral, NNE terral
    assert H.wind_kind(deg, facing) == kind
    svg = H.beach_compass(deg, facing)
    assert ('fill="url(#bc25)"/>' in svg.split("</defs>")[1]) == (kind == "L")  # side of the wind toned
    arrow = re.search(r'<g transform="translate\(21 21\)[^>]*><path d="[^"]+" fill="(#\w+)"', svg).group(1)
    assert arrow == ("#000" if kind == "T" else "#fff")


def test_moon_phases_southern_hemisphere():
    from datetime import datetime, timezone
    full = datetime(2026, 12, 24, 1, 28, tzinfo=timezone.utc).timestamp()  # full moon (USNO)
    assert abs(H.moon_age(full) - .5) < .02
    fc = fc14()
    ev = H.phase_events(fc)
    assert all(q in (0, .25, .5, .75) for q in ev.values()) and 1 <= len(ev) <= 2


def test_weather_hour_labels_name_the_new_day():
    fc = fc14()
    fc["next24"]["t0"] += 3 * 3600  # window from 09h: midnight falls on an odd slot
    html = H.page("weather", fc)
    labels = re.findall(r'y="258" font-size="12" text-anchor="middle"[^>]*>([^<]+)<', html)
    assert "Qua" in labels and "21h" not in labels and "03h" not in labels  # neighbours give way


def test_label_widths_are_measured_with_tabular_figures():
    assert H.text_w("00.0", 10) == pytest.approx(H.text_w("11.1", 10))  # tnum: digits share one width
    assert 15 < H.text_w("0.7", 11) < 25


def test_save_html_links_fonts_relatively(tmp_path):
    out = tmp_path / "a" / "b"
    paths = H.save_html(fc14(), out)
    assert [p.name for p in paths] == ["forecast.html", "forecast_14d.html", "weather.html"]
    for p in paths:
        for f in re.findall(r'url\("([^"]+)"\)', p.read_text()):
            assert (p.parent / f).resolve().is_file(), f


def test_falls_back_to_pillow_and_stops_retrying(monkeypatch):
    calls = []

    def broken(self):
        calls.append(1)
        raise RuntimeError("no chromium")

    monkeypatch.setattr(H.HtmlRenderer, "start", broken)
    fc = fc14()
    r = H.HtmlRenderer()
    a = surf_fetch.render_frames(fc, 792, 272, r)
    b = surf_fetch.render_frames(fc, 792, 272, r)
    assert calls == [1] and "no chromium" in r.error
    pillow = render.frames(fc, 792, 272)["forecast"]  # the fallback keeps the clock corner blank
    assert a["forecast"].tobytes() == pillow.tobytes() == b["forecast"].tobytes()
    px = pillow.convert("L").load()
    assert not any(px[x, y] < 128 for x in range(576, 792) for y in range(48))
    assert surf_fetch.render_frames(fc, 400, 300, None).keys() == {"forecast"}  # classic: Pillow


# ---------------------------------------------------------------- frames (Chromium)
@pytest.fixture(scope="module")
def chromium():
    r = H.HtmlRenderer()
    try:
        r.start()
    except Exception as e:  # noqa: BLE001
        r.close()
        if os.environ.get("CI"):
            raise
        pytest.skip(f"headless Chromium unavailable ({e}); run: python -m playwright install chromium")
    yield r
    r.close()


@pytest.fixture(scope="module")
def maluf(chromium):
    return H.frames(fc14(), chromium)


def black(img, box):
    return img.crop(box).convert("L").histogram()[0]


def test_frames_are_crowpanel_bins(maluf):
    assert list(maluf) == list(H.SCREENS)
    for img in maluf.values():
        assert img.mode == "1" and img.size == (792, 272)
        assert len(render.to_bin(img)) == 26928 == 792 * 272 // 8
        assert set(img.convert("L").get_flattened_data()) == {0, 255}  # pure 1-bit, no grey left


def white(img, box):
    return img.crop(box).convert("L").histogram()[255]


def test_clock_area_is_blank_and_fills_are_25_percent(maluf):
    # Reserved ESP32 area (x=576..792, y=0..48) on screens 1 and 2: the firmware draws
    # clock/date/status black on white
    for screen in ("forecast", "forecast_14d"):
        assert black(maluf[screen], (576, 0, 792, 48)) == 0, screen
    # tide area between two wave bars (x=286..289) and under the lowest tide: one black
    # pixel per 2x2 cell, on even x/y - exact even after the 4x supersampling
    px = maluf["forecast"].convert("L").load()
    cells = [(x, y) for x in range(286, 290) for y in range(234, 244)]
    assert all((px[x, y] == 0) == (x % 2 == 0 and y % 2 == 0) for x, y in cells)
def test_no_alert_top_is_clean_and_alert_is_drawn(chromium, maluf):
    tag = (130, 58, 250, 80)  # beside "AGORA · 06–09h": the swell alert tag
    row = (504, 112, 776, 130)  # beside TENDÊNCIA on screen 2
    fc = fc14(alert=True)
    fc["swell_alert"].update(date_label="Qua 23/12", days_away=8)
    fc["swell_alerts"] = [fc["swell_alert"]]
    alert = H.frames(fc, chromium)
    assert black(maluf["forecast"], tag) == 0 < 150 < black(alert["forecast"], tag)
    assert black(maluf["forecast_14d"], row) < 100 < 400 < black(alert["forecast_14d"], row)
    assert black(alert["forecast"], (576, 0, 792, 48)) == 0
    assert alert["weather"].tobytes() == maluf["weather"].tobytes()
def test_best_window_bars_turn_black(chromium, maluf):
    fc = fc14()
    fc["best_window_today"].update(score=6.4, window="09h-12h", start=fc["day"]["t0"] + 3 * 3600,
                                   end=fc["day"]["t0"] + 6 * 3600)
    good = chromium.shot(H.page("forecast", fc))
    bars = (256 + 3 * 32 + 6, 226, 256 + 6 * 32 - 6, 244)  # inside the 09h-11h bars
    assert black(maluf["forecast"], bars) < 400 < 1000 < black(good, bars)
def test_one_chromium_per_run(tmp_path, monkeypatch, chromium):
    before = H.HtmlRenderer.launches
    run_cli(tmp_path, monkeypatch, args=["--render", "--save-html"])
    assert H.HtmlRenderer.launches == before + 1  # 3 screens, one browser
    for stem in H.SCREENS:
        assert (tmp_path / f"{stem}.bin").stat().st_size == 26928
        assert (tmp_path / f"{stem}.html").is_file()
    run_cli(tmp_path, monkeypatch, args=["--render", "--engine", "pillow"])
    assert H.HtmlRenderer.launches == before + 1  # pillow engine: no browser


GOLDEN_CASES = {
    "morro-do-maluf": dict(spot="morro-do-maluf"),
    "quebra-mar_alert_live": dict(spot="quebra-mar", alert=True, live=True),
}


@pytest.mark.parametrize("case", list(GOLDEN_CASES) + ["quebra-mar_no_weather"])
def test_frames_match_golden(case, chromium, tmp_path):
    fc = fc14(**GOLDEN_CASES[case]) if case in GOLDEN_CASES else forecast("quebra-mar")
    for stem, img in H.frames(fc, chromium).items():
        png = GOLDEN_DIR / f"{case}_{stem}.png"
        if os.environ.get("UPDATE_GOLDEN"):
            png.parent.mkdir(parents=True, exist_ok=True)
            img.save(png, optimize=True)
            continue
        if not png.exists():
            pytest.fail(f"missing golden {png}: UPDATE_GOLDEN=1 python -m pytest tests/test_render_html.py")
        diff = ImageChops.difference(img.convert("L"), Image.open(png).convert("L"))
        changed = sum(1 for p in diff.get_flattened_data() if p)
        if changed > HTML_TOLERANCE * 792 * 272:
            out = tmp_path / f"actual_{case}_{stem}.png"
            img.save(out)
            pytest.fail(f"{case}/{stem}: {changed} pixels differ (> {HTML_TOLERANCE:.1%}). actual: {out}, "
                        f"golden: {png}. If intentional: UPDATE_GOLDEN=1 python -m pytest tests/test_render_html.py")


# ---------------------------------------------------------------- shared header / screen 2 polish
def test_same_header_and_page_indicator_on_every_screen():
    for i, (screen, html) in enumerate(pages(fc14(alert=True)).items()):
        assert html.count('<div class="hdr"') == 1 and ">Morro do Maluf</div>" in html
        dots = re.search(r'<svg class="pager".*?</svg>', html).group(0)
        filled = [m.start() for m in re.finditer(r'fill="#000"', dots)]
        assert len(filled) == 1 and dots.count('fill="none"') == 2
        assert dots.index('fill="#000"') > (dots.index('fill="none"') if i else -1)  # ● ○ ○ / ○ ● ○ / ○ ○ ●


def test_14d_weekends_week_divider_and_trend_alerts():
    fc = fc14()
    html = H.page("forecast_14d", fc)
    assert html.count('class="weekend"') == 2  # Sáb 19-Dom 20 and Sáb 26-Dom 27, one frame each
    assert ">TENDÊNCIA</text>" in html and "SWELL" not in html
    a = {"date_label": "Qua 23/12", "days_away": 8, "h_min": 1.2, "h_max": 1.7, "period": 13,
         "direction_cardinal": "S", "rating": "BOM"}
    fc["swell_alerts"] = [a]
    html = H.page("forecast_14d", fc)  # only the day: the bar already shows height and period
    assert ">SWELL Qua 23</text>" in html and "13s S · BOM" not in html and "1,2–1,7" not in html
    fc["swell_alerts"] = [a, dict(a, date_label="Sáb 26/12", days_away=11, h_min=1.0, h_max=1.4)]
    assert ">SWELL Qua 23 · Sáb 26</text>" in H.page("forecast_14d", fc)  # both
    fc["swell_alerts"] = [dict(a, days_away=5)]
    assert "SWELL" not in H.page("forecast_14d", fc)  # days 1-7: never alerted here


def test_14d_header_has_no_update_time():
    html = H.page("forecast_14d", fc14())
    assert '<div class="sub"></div>' in html  # the sync time is in the firmware corner


def test_name_row_is_pixel_identical_across_screens(maluf):
    rows = [maluf[s].crop((0, 0, 250, 33)).tobytes() for s in H.SCREENS]
    assert rows[0] == rows[1] == rows[2]


def test_clock_corner_is_blank_on_screen_3(chromium, maluf):
    # x=576..792, y=0..48: the ESP32 draws the clock, date and status there, as on screens 1-2
    alert = H.frames(fc14(alert=True), chromium)
    for frames in (maluf, alert):
        assert black(frames["weather"], (576, 0, 792, 48)) == 0
def test_icons_inline_and_new_fonts_are_served():
    icons = sorted(p.stem for p in H.ICON_DIR.glob("*.svg"))
    assert len(icons) >= 50 and (H.ICON_DIR / "LICENSE-Phosphor.txt").exists()
    for stem in icons:
        name, style = stem.rsplit("-", 1)
        svg = H.icon(name, 24, style)
        assert svg.startswith('<svg width="24" height="24"') and 'fill="currentColor"' in svg
    for f in H.FONT_FILES:
        assert (H.FONT_DIR / f).exists()
    assert (H.FONT_DIR / "LICENSE-BarlowCondensed.txt").exists()


def test_wind_line_breaks_only_where_hours_are_missing():
    # 2026-12-15: uma hora sem dado interrompe a linha ali (sem interpolar); antes, a faixa
    # de vento sumia inteira.
    fc = fc14()
    full = H.page("weather", fc)
    w = fc["next24"]["wind"]
    for k in (8, 9, 10):
        w[k] = None
    gap = H.page("weather", fc)
    lines = lambda h: len(re.findall(r'<path d="M[^"]*" fill="none" stroke="#000" stroke-width="2" stroke-linejoin', h))  # noqa: E731
    assert lines(gap) == lines(full) + 1  # the wind line split in two runs
    assert "kt</text>" in gap
    fc["next24"]["wind"] = [None] * len(w)
    assert lines(H.page("weather", fc)) == lines(full) - 1  # no data at all: no wind line


def test_chart_moves_with_the_clock_at_night():
    # 2026-12-15: o gráfico anda a cada atualização (bloco de 3 h atual + 16 h), com a
    # linha AGORA; a meia-noite mostra o nome do dia; a melhor janela de amanhã que
    # caia no gráfico fica preta.
    from datetime import datetime
    from zoneinfo import ZoneInfo
    from tests import helpers
    now = datetime(2026, 12, 15, 20, 10, tzinfo=ZoneInfo("America/Sao_Paulo"))
    fc = helpers.forecast("morro-do-maluf", days14=True, now=now)
    assert fc["day"]["t0"] == int(now.replace(hour=18, minute=0).timestamp())
    t0 = fc["day"]["t0"]
    fc["best_window_tomorrow"] = {"window": "06h-09h", "start": t0 + 12 * 3600, "end": t0 + 15 * 3600,
                                  "score": 6.5, "rating": "BOM", "why": "-"}
    html = H.page("forecast", fc)
    axis = re.findall(r'y="261"[^>]*>([^<]+)</text>', html)
    assert axis == ["18h", "21h", "Qua", "03h", "06h", "09h"]
    assert html.count('class="crisp bar win"') == 3
    assert re.search(r'<line x1="[\d.]+" y1="60" x2="[\d.]+" y2="246"', html)  # the now line


def test_tide_label_moves_above_the_curve_instead_of_covering_a_bar_value():
    fc = fc14()
    html = H.page("forecast", fc)
    labels = re.findall(r'<rect x="(\d+)" y="(-?\d+)" width="76" height="16" rx="3" fill="#fff"/>', html)
    dots = re.findall(r'<circle cx="(\d+)" cy="(\d+)" r="4" fill="#000"', html)
    assert labels and len(labels) == len(dots)
    vals = [(float(x), float(y)) for x, y in re.findall(r'class="hv[^"]*" x="([\d.]+)" y="([\d.]+)"', html)]
    for (lx, ly), (cx, cy) in zip(labels, dots):
        lx, ly = int(lx), int(ly)
        for vx, vy in vals:  # value glyphs span ~vy-11..vy (15 px digits), ~±12 px around vx
            x_overlap = abs(vx - (lx + 38)) < 38 + 12
            y_overlap = vy - 11 < ly + 16 and vy > ly
            assert not (x_overlap and y_overlap), (lx, ly, vx, vy)
