"""Static checks of the GitHub config files (no network)."""
import json

import pytest

from tests.helpers import ROOT

yaml = pytest.importorskip("yaml")


def load(rel):
    return yaml.safe_load((ROOT / rel).read_text())


def test_workflow_shape():
    w = load(".github/workflows/update_forecast.yml")
    on = w.get("on", w.get(True))  # PyYAML reads `on:` as True
    assert [c["cron"] for c in on["schedule"]] == ["15 9-23,0 * * *", "15 3,6 * * *"]
    assert "workflow_dispatch" in on and on["push"]["branches"] == ["main"]
    # least privilege: publishing rights only in the deploy job
    assert w["permissions"] == {"contents": "read"}
    assert w["jobs"]["build"]["permissions"] == {"contents": "read", "pages": "read"}
    assert w["jobs"]["deploy"]["permissions"] == {"pages": "write", "id-token": "write"}
    assert w["concurrency"] == {"group": "pages", "cancel-in-progress": False}
    steps = w["jobs"]["build"]["steps"]
    uses = [s.get("uses") for s in steps if s.get("uses")]
    assert uses[0] == "actions/checkout@v7"  # >= v6.0.3 needed for SHA-256 repos
    runs = " ".join(s.get("run", "") for s in steps)
    assert "--provider openmeteo" in runs and "--size 792x272" in runs and "scripts/pages.py restore" in runs and "finalize" in runs
    names = [s.get("name", s.get("uses", "")) for s in steps]
    chromium = next(i for i, s in enumerate(steps) if "playwright install" in s.get("run", ""))
    assert chromium < names.index("Tests (offline)")  # the HTML-engine tests need the browser
    cache = next(s for s in steps if s.get("uses", "").startswith("actions/cache@"))
    assert cache["with"]["path"] == "~/.cache/ms-playwright" and "playwright.outputs.version" in cache["with"]["key"]
    assert "templates/**" in on["push"]["paths"] and "fonts/**" in on["push"]["paths"]
    assert w["jobs"]["deploy"]["needs"] == "build"
    assert w["jobs"]["deploy"]["steps"][0]["uses"].startswith("actions/deploy-pages@")


def test_issue_form():
    f = load(".github/ISSUE_TEMPLATE/surf_log.yml")
    assert f["labels"] == ["surf-log"]
    by_id = {b["id"]: b for b in f["body"] if "id" in b}
    assert set(by_id) >= {"spot", "datetime", "size_m", "score", "note"}
    spots = [k for k in json.loads((ROOT / "spots.json").read_text()) if not k.startswith("_")]
    assert by_id["spot"]["attributes"]["options"] == spots
    assert by_id["score"]["attributes"]["options"] == [str(i) for i in range(11)]
    for k in ("spot", "datetime", "size_m", "score"):
        assert by_id[k]["validations"]["required"] is True
    for b in f["body"]:
        assert b["type"] in {"markdown", "input", "textarea", "dropdown", "checkboxes"}


def test_weekly_calibration_workflow():
    w = load(".github/workflows/weekly_calibration.yml")
    on = w.get("on", w.get(True))
    assert len(on["schedule"]) == 1 and "workflow_dispatch" in on
    minute, hour, dom, month, dow = on["schedule"][0]["cron"].split()
    assert dow != "*" and minute != "15"  # weekly, not on top of the hourly forecast runs
    assert w["permissions"] == {"contents": "read"}  # never pushes, never deploys
    steps = w["jobs"]["calibrate"]["steps"]
    assert steps[0]["uses"] == "actions/checkout@v7"
    runs = " ".join(s.get("run", "") for s in steps)
    assert "calibrate_sp.py --spots quebra-mar,morro-do-maluf" in runs
    assert "spots.json" not in runs and "git push" not in runs
    up = next(s for s in steps if s.get("uses", "").startswith("actions/upload-artifact@"))
    assert up["if"] == "always()" and "calibration/comparison.csv" in up["with"]["path"]
    assert "cache" not in up["with"]["path"]  # downloaded pages stay out of the artifact
