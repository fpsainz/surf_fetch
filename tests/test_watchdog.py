"""Runs the Node tests of the Cloudflare watchdog (cloudflare/watchdog/).

They also parse the real .github/workflows/update_forecast.yml, so a cron the
watchdog cannot read fails here. Skipped when Node is not installed.
"""
import shutil
import subprocess
from pathlib import Path

import pytest

WATCHDOG = Path(__file__).resolve().parent.parent / "cloudflare" / "watchdog"


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js não instalado")
def test_watchdog_node_tests():
    tests = sorted(str(p.relative_to(WATCHDOG)) for p in (WATCHDOG / "test").glob("*.test.js"))
    assert tests
    proc = subprocess.run(["node", "--test", *tests], cwd=WATCHDOG,
                          capture_output=True, text=True, timeout=120)
    assert proc.returncode == 0, proc.stdout[-3000:] + proc.stderr[-2000:]
