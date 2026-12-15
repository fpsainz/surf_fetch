"""Visual regression: the e-ink frames rendered from the fixtures must not change
by accident (font, Pillow/FreeType, layout constants).

Golden data: tests/fixtures/render_golden.json (+ one golden PNG per case for
eyeballing). After an INTENTIONAL layout change, refresh with:

    UPDATE_GOLDEN=1 python -m pytest tests/test_render_regression.py

Fonts are bundled in fonts/ (so the hash is machine-independent); the test is
skipped only if they are missing or Pillow differs from the pinned version.
"""
import hashlib
import json
import os
from pathlib import Path

import PIL
import pytest
from PIL import Image, ImageChops

from surf import render
from tests.helpers import FX, forecast

GOLDEN = FX / "render_golden.json"
PINNED_PILLOW = "13.0.0"
FONT = Path(render.__file__).resolve().parents[1] / "fonts" / "DejaVuSans-Bold.ttf"
CASES = {
    # name: (spot, size, mutate); "14d" = real 14-day fixtures (weather + outlook)
    "quebra-mar_400x300": ("quebra-mar", (400, 300), None),
    "morro-do-maluf_800x480": ("morro-do-maluf", (800, 480), None),
    "morro-do-maluf_400x300_live": ("morro-do-maluf", (400, 300), "live"),
    # panoramic: both screens (main "forecast", extended "forecast_14d") per scenario
    "morro-do-maluf_792x272": ("morro-do-maluf", (792, 272), "14d"),
    "morro-do-maluf_792x272_14d": ("morro-do-maluf", (792, 272), "14d+screen14"),
    "quebra-mar_792x272_alert_live": ("quebra-mar", (792, 272), "14d+alert+live"),
    "quebra-mar_792x272_alert_14d": ("quebra-mar", (792, 272), "14d+alert+screen14"),
    "quebra-mar_792x272_no_weather": ("quebra-mar", (792, 272), None),
    "quebra-mar_792x272_no_weather_14d": ("quebra-mar", (792, 272), "screen14"),
    "morro-do-maluf_792x272_weather": ("morro-do-maluf", (792, 272), "14d+weather"),
    "quebra-mar_792x272_weather_live": ("quebra-mar", (792, 272), "14d+live+weather"),
    "quebra-mar_792x272_no_weather_weather": ("quebra-mar", (792, 272), "weather"),
}
ALERT = {"date_label": "Sex 18/12", "days_away": 3, "ts": 1797615000, "active": False, "h_min": 1.2,
         "h_max": 1.7, "period": 13, "direction_cardinal": "S", "score": 6.8, "rating": "BOM",
         "confidence": "MEDIA", "summary": "Sex 18/12 • 1.2-1.7m 13s S (BOM)"}
UPDATE = os.environ.get("UPDATE_GOLDEN") == "1"

pytestmark = [
    pytest.mark.skipif(not FONT.exists(), reason="bundled DejaVu fonts missing"),
    pytest.mark.skipif(PIL.__version__ != PINNED_PILLOW,
                       reason=f"render hash pinned to Pillow {PINNED_PILLOW}, found {PIL.__version__}"),
]


def frame(spot, size, mutate):
    mutate = mutate or ""
    fc = forecast(spot, days14="14d" in mutate)
    if "live" in mutate:
        fc["blocks"][0]["live"] = True
        fc["confidence"] = "ALTA"
    if "alert" in mutate:
        fc["swell_alert"] = ALERT
    if "screen14" in mutate:
        return render.render_14d(fc, *size)
    if "weather" in mutate:
        return render.render_weather(fc, *size)
    return render.render(fc, *size)


@pytest.mark.parametrize("name", CASES)
def test_frame_matches_golden(name, tmp_path):
    spot, size, mutate = CASES[name]
    img = frame(spot, size, mutate)
    data = render.to_bin(img)
    digest = hashlib.sha256(data).hexdigest()
    png = FX / f"golden_{name}.png"
    golden = json.loads(GOLDEN.read_text()) if GOLDEN.exists() else {}

    if UPDATE:
        golden[name] = {"bytes": len(data), "sha256": digest, "pillow": PIL.__version__}
        GOLDEN.write_text(json.dumps(golden, indent=1, sort_keys=True) + "\n")
        img.save(png, optimize=True)
        pytest.skip(f"golden updated for {name}")

    assert name in golden, f"no golden for {name}: run with UPDATE_GOLDEN=1"
    exp = golden[name]
    assert len(data) == exp["bytes"] == (size[0] + 7) // 8 * size[1]
    if digest != exp["sha256"]:
        out = tmp_path / f"actual_{name}.png"
        img.save(out)
        diff = ImageChops.difference(img.convert("L"), Image.open(png).convert("L"))
        changed = sum(1 for p in diff.get_flattened_data() if p)
        pytest.fail(f"{name}: frame changed ({changed} pixels differ). actual: {out}, golden: {png}. "
                    "If intentional: UPDATE_GOLDEN=1 python -m pytest tests/test_render_regression.py")


def test_frame_is_deterministic():
    a = render.to_bin(frame("quebra-mar", (400, 300), None))
    b = render.to_bin(frame("quebra-mar", (400, 300), None))
    assert a == b
