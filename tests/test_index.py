import json
import shutil

from scripts import build_index
from tests.helpers import ROOT


def test_index_lists_spots_with_frames_and_links(tmp_path):
    out = tmp_path / "output"
    (out / "quebra-mar").mkdir(parents=True)
    fc = {"updated": "2026-12-14T16:28:00-03:00", "source": "open-meteo", "confidence": "MEDIA",
          "wind_source": "ENSEMBLE", "tide_source": "HARM_SANTOS",
          "best_window_today": {"window": "07h-10h", "rating": "BOM", "score": 6.8}}
    (out / "quebra-mar" / "forecast.json").write_text(json.dumps(fc))
    for f in ("forecast.png", "forecast.bin"):
        (out / "quebra-mar" / f).write_bytes(b"x")
    page = build_index.main(out, ROOT / "spots.json").read_text()
    assert '<img src="quebra-mar/forecast.png"' in page
    assert 'href="quebra-mar/forecast.json"' in page and 'href="quebra-mar/forecast.bin"' in page
    assert "07h-10h BOM 6.8" in page
    assert "Morro do Maluf" in page and "sem dados ainda" in page  # no output yet
    assert len(page.encode()) < 8000


def test_index_survives_corrupt_or_odd_forecast(tmp_path):
    from scripts import build_index
    spots = tmp_path / "spots.json"
    spots.write_text(json.dumps({"a": {"name": "A"}, "b": {"name": "B"}, "c": {"name": "C"}}))
    for k in "abc":
        (tmp_path / "out" / k).mkdir(parents=True)
    (tmp_path / "out" / "a" / "forecast.json").write_text("{trunc")
    (tmp_path / "out" / "b" / "forecast.json").write_text(json.dumps({"best_window_today": {"score": 5}}))
    (tmp_path / "out" / "c" / "forecast.json").write_text(json.dumps({"source": "open-meteo"}))
    page = build_index.main(tmp_path / "out", spots).read_text()
    assert page.count("forecast.json ilegível") == 2
    assert "fonte open-meteo" in page
