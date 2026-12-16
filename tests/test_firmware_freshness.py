"""Compiles and runs the host-side C++ tests of firmware/src/freshness.h (the logic that
decides when the e-paper re-checks a screen: Last-Modified parsing and the :40/:55
retries) and of firmware/src/rotation.h (the automatic screen rotation), so they run with
the rest of the suite. Skipped where there is no g++."""
import re
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
FIRMWARE = ROOT / "firmware"
GXX = shutil.which("g++")


@pytest.mark.skipif(GXX is None, reason="g++ not installed")
@pytest.mark.parametrize("name", ["test_freshness", "test_rotation"])
def test_firmware_logic_cpp(tmp_path, name):
    exe = tmp_path / name
    build = subprocess.run(
        [GXX, "-std=c++17", "-Wall", "-Wextra", "-Werror", f"-I{FIRMWARE / 'src'}",
         str(FIRMWARE / "test" / f"{name}.cpp"), "-o", str(exe)],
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


def test_rotation_wired_into_firmware():
    """The rotation rule (rotation.h, tested above) is applied on each minute wake, and the
    other 5 screens (3 per spot, 2 spots) are fetched in the same Wi-Fi session."""
    main = (FIRMWARE / "src" / "main.cpp").read_text(encoding="utf-8")
    rot = (FIRMWARE / "src" / "rotation.h").read_text(encoding="utf-8")
    assert "applyRotation();" in main and "prefetchOthers();" in main
    assert "panel.everyMin" in main and "rtcManualTs" not in main  # no pause after a click
    assert "constexpr int DEFAULT_EVERY_MIN = 30;" in rot
    assert "constexpr int OPTIONS_MIN[] = {10, 15, 20, 30, 60};" in rot
    # the clock mode decides when the board wakes (no fixed 1-minute sleep any more)
    assert "secondsToNextWake()" in main and "secondsToNextMinute" not in main
    assert "panel.clock == NO_CLOCK" in main


def test_portal_shows_battery_estimates():
    """The phone page offers the clock modes, the night switch and an estimate per option,
    computed from battery_model.h (the same numbers the C++ test checks)."""
    portal = (FIRMWARE / "src" / "wifi_portal.cpp").read_text(encoding="utf-8")
    for s in ("name=clock", "name=night5", "battery::perDay", "id=est", "Sem relógio"):
        assert s in portal
    model = (FIRMWARE / "src" / "battery_model.h").read_text(encoding="utf-8")
    assert "constexpr double CAPACITY_MAH = 3000;" in model
    assert "SLEEP_MA" in model and "não medido" in model  # the unknown stays explicit


def test_spots_list_header_up_to_date():
    """The phone setup page offers the spots of spots.json; the header is generated."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_spots_list", FIRMWARE / "tools" / "make_spots_list.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    header = (FIRMWARE / "src" / "spots_list.h").read_text(encoding="utf-8")
    assert header == mod.render(), "run: python firmware/tools/make_spots_list.py"
    # the default spots of the panel exist in the list
    cfg = (FIRMWARE / "src" / "panel_config.h").read_text(encoding="utf-8")
    for key in re.search(r'spot\[2\] = \{"([^"]+)", "([^"]+)"\}', cfg).groups():
        assert f'{{"{key}",' in header


def test_portal_shows_board_diagnostics():
    """The phone page has a 'Diagnóstico da placa' block fed by main.cpp, escaped by the
    portal; RSSI and crashes are written to NVS only when they change or happen."""
    portal = (FIRMWARE / "src" / "wifi_portal.cpp").read_text(encoding="utf-8")
    main = (FIRMWARE / "src" / "main.cpp").read_text(encoding="utf-8")
    assert "Diagnóstico da placa" in portal and "esc(d.substring(" in portal
    assert "runWifiPortal({drawWifiSetup, portalTick, portalDiagnostics}" in main
    for s in ("Firmware de ", "Última atualização", "Sinal do Wi-Fi", "Bateria", "Última falha"):
        assert s in main
    assert 'abs(rssi - prefs.getChar("rssi", 0)) >= 3' in main
