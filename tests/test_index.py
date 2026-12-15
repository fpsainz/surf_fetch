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
