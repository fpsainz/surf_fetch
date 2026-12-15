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
from pathlib import Path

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
        assert "ALERTA" not in html and "SEM ALERTA" not in html
    alert = pages(fc14(alert=True))
    assert "ALERTA SWELL Qui 17/12" in alert["forecast"] and "ALERTA SWELL Qui 17/12" in alert["forecast_14d"]
    assert "conf. MEDIA" in alert["forecast_14d"]
    assert alert["weather"] == plain["weather"]  # the weather screen has no surf


def test_14d_has_no_quality_classes():
    html = pages(fc14())["forecast_14d"]
    for word in ("BOM", "REGULAR", "FRACO", "RUIM", "CLÁSSICO"):
        assert word not in html
    assert "Onda (m)" in html and "Temp máx (°C)" in html


def test_condition_scale_has_4_levels():
    assert [H.level(v) for v in (None, 1.0, 3.9, 4.0, 5.9, 6.0, 7.9, 8.0, 9.5)] == [
        (0, "--"), (1, "RUIM"), (1, "RUIM"), (2, "REGULAR"), (2, "REGULAR"), (3, "BOM"), (3, "BOM"),
        (4, "MUITO BOM"), (4, "MUITO BOM")]
    bar = H.seg_svg(3)
    assert bar.count('fill="currentColor"') == 3 and bar.count('fill="none"') == 1


def test_screen1_has_inverted_header_stars_wave_icon_and_compasses():
    fc = fc14()
    html = H.page("forecast", fc)
    assert '<div class="inv-hdr">' in html
    assert ">Morro do Maluf<" in html and ">Baixada e Guarujá<" in html
    assert '<div class="clock-slot"></div>' in html
    assert 'class="wave-ic"' in html and 'class="stars"' in html
    assert html.count('class="compass"') == 2
    assert f"rotate({(fc['blocks'][0]['swell_dir'] + 180) % 360:g})" in html
    assert f"rotate({(fc['blocks'][0]['wind_dir'] + 180) % 360:g})" in html
    assert '<span class="qlvl fit">RUIM</span>' in html


def test_screen1_tides_and_period_trend_fallback():
    fc = fc14()
    html = H.page("forecast", fc)
    assert ">MARÉS<" in html and "12:59" in html and "18:36" in html
    fc["tides"] = []
    fb = H.page("forecast", fc)
    assert ">PERÍODO<" in fb and ">MARÉS<" not in fb and "SUBINDO" in fb


def test_screen1_48h_bar_chart_and_wind_hatch():
    fc = fc14()
    html = H.page("forecast", fc)
    assert "EVOLUÇÃO 48H" in html and "Onda (m)" in html and "Vento (kt)" in html
    assert '<pattern id="hatch48" width="4" height="4"' in html and 'fill="url(#hatch48)"' in html
    # 16 3-hour blocks = 48h: 14 hour labels + 2 midnight day pills (Qua, Qui)
    hours = re.findall(r'>(\d\dh)</text>', html)
    assert len(hours) == 14 and ">Qua</text>" in html and ">Qui</text>" in html


def test_screen1_score_pill_and_wind_badge():
    fc = fc14()
    html = H.page("forecast", fc)
    assert 'class="sc-pill">2.5<' in html and 'class="sc-pill good"' not in html
    fc["blocks"][0]["score"] = 6.8
    fc["blocks"][0]["wind_type"] = "Offshore"
    good = H.page("forecast", fc)
    assert 'class="sc-pill good">6.8<' in good and 'class="wbadge off">TERRAL<' in good


def test_tide_extremes_from_the_hourly_curve():
    ext = H._extremes(0, [100, 120, 130, 120, 100, 80, 70, 80], [])
    assert [(round(ts / 3600, 2), round(h, 2), hi) for ts, h, hi in ext] == [(2.0, 1.3, True), (6.0, 0.7, False)]
    exact = [{"ts": 7400, "h": 1.31, "type": "CHEIA"}]
    assert H._extremes(0, [100, 120, 130, 120, 100], exact) == [(7400, 1.31, True)]  # snapped to the harmonic


def test_14d_arrows_follow_the_swell_direction():
    fc = fc14()
    html = H.page("forecast_14d", fc)
    rot = [float(r) for r in re.findall(r"rotate\(([\d.]+)\)", html)]
    want = [(render.CARD_DEG[d["swell_card"]] + 180) % 360 for d in fc["daily_forecast"] if d.get("swell_card")]
    assert rot == want and len(rot) == 14
    assert rot[4] == 0  # Sáb 19, swell from S: the arrow points north (where it travels)


def test_weather_page_three_columns():
    html = H.page("weather", fc14())
    for text in ("PRÓXIMAS 24 HORAS", "PRÓXIMOS 7 DIAS", "UMIDADE", "ÍNDICE UV", "VENTO", "SOL",
                 "NUBLADO", "05:11", "18:48", "75%"):
        assert text in html
    assert html.count('<div class="day">') == 7 and html.count('class="rule"') == 2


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
    assert a["forecast"].tobytes() == render.render_today(fc).tobytes() == b["forecast"].tobytes()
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


def test_clock_slot_is_pure_black_and_14d_fill_is_25_percent(maluf):
    # Reserved ESP32 clock box (x=576..792, y=0..48, covering 580..792) must stay 100% clean black
    assert white(maluf["forecast"], (576, 0, 792, 48)) == 0
    # 14d wave area: exact 25% pattern (one black pixel per 2x2 cell)
    px = maluf["forecast_14d"].convert("L").load()
    cells = [(x, y) for x in range(100, 140) for y in range(174, 194)]
    assert sum(px[c] == 0 for c in cells) == len(cells) // 4


def test_no_alert_top_is_clean_and_alert_is_drawn(chromium, maluf):
    assert black(maluf["forecast_14d"], (8, 46, 784, 52)) == 0
    alert = H.frames(fc14(alert=True), chromium)
    # Alert pill in inverted header adds a white pill inside x=140..480, y=5..26, leaving clock slot 100% black
    assert white(alert["forecast"], (140, 5, 480, 26)) > white(maluf["forecast"], (140, 5, 480, 26)) + 2000
    assert white(alert["forecast"], (576, 0, 792, 48)) == 0
    assert black(alert["forecast_14d"], (10, 47, 782, 69)) > 10000
    assert alert["weather"].tobytes() == maluf["weather"].tobytes()


def test_good_score_and_offshore_badges_invert_black(chromium, maluf):
    fc = fc14()
    fc["blocks"][0]["score"] = 7.4
    fc["blocks"][0]["wind_type"] = "Offshore"
    good = chromium.shot(H.page("forecast", fc))
    assert black(good, (110, 114, 240, 142)) > black(maluf["forecast"], (110, 114, 240, 142)) + 150
    assert black(good, (530, 96, 610, 122)) > black(maluf["forecast"], (530, 96, 610, 122)) + 250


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
        if screen == "forecast":
            assert html.count('<div class="inv-hdr">') == 1 and ">Morro do Maluf<" in html
            dot_color = "#fff"
        else:
            assert html.count('<div class="hdr"') == 1 and ">Morro do Maluf</div>" in html
            dot_color = "#000"
        dots = re.search(r'<svg class="pager".*?</svg>', html).group(0)
        filled = [m.start() for m in re.finditer(f'fill="{dot_color}"', dots)]
        assert len(filled) == 1 and dots.count('fill="none"') == 2
        assert dots.index(f'fill="{dot_color}"') > (dots.index('fill="none"') if i else -1)  # ● ○ ○ / ○ ● ○ / ○ ○ ●


def test_14d_wave_area_weekends_and_week_divider():
    fc = fc14()
    html = H.page("forecast_14d", fc)
    assert html.count('fill="url(#d25w)"') == 1               # 25% volume under the wave line
    weekend = [H.R._dow(fc, i) in ("Sáb", "Dom") for i in range(14)]
    assert html.count('class="weekend"') == sum(weekend) == 4  # Sáb 19, Dom 20, Sáb 26, Dom 27
    assert html.count('stroke-dasharray="1 4"') == 1           # week 1 | week 2
    fc["swell_alert"] = dict(ALERT, date_label="Sáb 19/12")    # an alert day keeps the black pill
    assert H.page("forecast_14d", fc).count('class="weekend"') == 3


def test_14d_labels_never_sit_on_a_guide():
    fc = fc14()
    for d, v in zip(fc["daily_forecast"], (0.4, 0.45, 0.5, 0.55, 0.3, 0.35) * 3):
        d["surf_max"] = v
    html = H.page("forecast_14d", fc)
    guides = [float(y) for y in re.findall(r'<line class="crisp" x1="[\d.]+" y1="([\d.]+)" x2="[\d.]+" y2="\1" '
                                           r'stroke="#000" stroke-width="1" stroke-dasharray="1 3"', html)]
    labels = [float(y) for y in re.findall(r'<text x="[\d.]+" y="([\d.]+)" font-size="10" text-anchor="middle" '
                                           r'class="halo">\d\.\dm<', html)]
    assert guides and len(labels) == 14
    for base in labels:
        assert all(not (base - H.CAP * 10 - 2 <= g <= base + 2) for g in guides)


def test_secondary_screens_share_header_and_forecast_has_inverted_bar(maluf):
    assert maluf["forecast_14d"].crop((0, 0, 250, 33)).tobytes() == maluf["weather"].crop((0, 0, 250, 33)).tobytes()
    assert black(maluf["forecast"], (0, 0, 792, 48)) > 30000  # inverted black header bar across the full top
