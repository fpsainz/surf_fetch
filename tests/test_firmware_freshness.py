"""Compiles and runs the host-side C++ tests of firmware/src/freshness.h (the logic that
decides when the e-paper re-checks a screen: Last-Modified parsing and the :40/:55
retries), so they run with the rest of the suite. Skipped where there is no g++."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIRMWARE = ROOT / "firmware"
GXX = shutil.which("g++")


@pytest.mark.skipif(GXX is None, reason="g++ not installed")
def test_freshness_cpp(tmp_path):
    exe = tmp_path / "test_freshness"
    build = subprocess.run(
        [GXX, "-std=c++17", "-Wall", "-Wextra", "-Werror", f"-I{FIRMWARE / 'src'}",
         str(FIRMWARE / "test" / "test_freshness.cpp"), "-o", str(exe)],
        capture_output=True, text=True, timeout=120)
    assert build.returncode == 0, build.stderr
    run = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
    assert run.returncode == 0, run.stdout + run.stderr
    assert run.stdout.strip().endswith("OK")


def test_publish_lead_matches_cron_minute():
    """freshness.h treats Last-Modified before slot - PUBLISH_LEAD_S as last hour's file.
    The slot (WAKE_MINUTE) minus that lead must be the minute the Action starts."""
    main = (FIRMWARE / "src" / "main.cpp").read_text(encoding="utf-8")
    fresh = (FIRMWARE / "src" / "freshness.h").read_text(encoding="utf-8")
    wake = int(re.search(r"constexpr int WAKE_MINUTE = (\d+);", main).group(1))
    lead = int(re.search(r"PUBLISH_LEAD_S = (\d+) \* 60;", fresh).group(1))
    workflow = (ROOT / ".github" / "workflows" / "update_forecast.yml").read_text(encoding="utf-8")
    cron_minutes = {int(m) for m in re.findall(r'cron:\s*"(\d+) ', workflow)}
    assert cron_minutes == {wake - lead}
