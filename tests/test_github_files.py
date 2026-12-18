"""Static checks of the GitHub config files (no network)."""
import json
import re

import pytest

from tests.helpers import ROOT

yaml = pytest.importorskip("yaml")


def load(rel):
    return yaml.safe_load((ROOT / rel).read_text())


WORKFLOWS = (".github/workflows/update_forecast.yml", ".github/workflows/weekly_calibration.yml",
             ".github/workflows/wind_skill.yml")


@pytest.mark.parametrize("rel", WORKFLOWS)
def test_actions_pinned_by_commit(rel):
    """Every action is pinned to a full commit SHA, with its version in a comment (Dependabot
    keeps both up to date). A tag can be moved by whoever controls the action; a SHA cannot."""
    lines = [ln.strip() for ln in (ROOT / rel).read_text().splitlines() if "uses:" in ln]
    assert lines
    for ln in lines:
        assert re.search(r"uses: [\w./-]+@[0-9a-f]{40}\s+# v\d+\.\d+\.\d+$", ln), ln


def test_dependabot_watches_actions():
    d = load(".github/dependabot.yml")
    eco = {u["package-ecosystem"]: u for u in d["updates"]}
    assert eco["github-actions"]["directory"] == "/"
    assert eco["github-actions"]["schedule"]["interval"] in {"weekly", "monthly"}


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
    assert uses[0].startswith("actions/checkout@")  # >= v6.0.3 needed for SHA-256 repos
    runs = " ".join(s.get("run", "") for s in steps)
    assert "--provider openmeteo" in runs and "--size 792x272" in runs and "scripts/pages.py restore" in runs and "finalize" in runs
    names = [s.get("name", s.get("uses", "")) for s in steps]
    chromium = next(i for i, s in enumerate(steps) if "playwright install" in s.get("run", ""))
    assert chromium < names.index("Tests (offline)")  # the HTML-engine tests need the browser
    cache = next(s for s in steps if s.get("uses", "").startswith("actions/cache@"))
    assert cache["with"]["path"] == "~/.cache/ms-playwright" and "playwright.outputs.version" in cache["with"]["key"]
    assert "templates/**" in on["push"]["paths"] and "fonts/**" in on["push"]["paths"]
    assert w["jobs"]["deploy"]["needs"] == "build"
    # late scheduled runs whose slot was already published stop at the gate (watchdog)
    gate = w["jobs"]["gate"]
    assert gate["permissions"] == {"contents": "read"}
    assert any("schedule_gate.py" in s.get("run", "") for s in gate["steps"])
    assert w["jobs"]["build"]["needs"] == "gate"
    assert "!cancelled()" in w["jobs"]["build"]["if"] and "skip != 'true'" in w["jobs"]["build"]["if"]
    assert w["jobs"]["deploy"]["steps"][0]["uses"].startswith("actions/deploy-pages@")
    # nothing fetched: published (old data + status) but the run fails, so the watchdog retries
    assert w["jobs"]["build"]["outputs"]["fresh"] == "${{ steps.fresh.outputs.count }}"
    assert w["jobs"]["deploy"]["steps"][-1]["if"] == "needs.build.outputs.fresh == '0'"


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
    crons = [c["cron"] for c in on["schedule"]]
    # Waves once a week; Surfline once a week + 3 spaced retries (docs/decisoes.md)
    assert len(crons) == 5 and "workflow_dispatch" in on
    assert all(c.split()[0] != "15" and c.split()[4] != "*" for c in crons)  # weekly, not at :15
    env = w["jobs"]["calibrate"]["env"]["SOURCE"]
    assert f"'{crons[0]}'" in env and "'waves'" in env  # first cron = Waves, the others Surfline
    assert w["permissions"] == {"contents": "read"}  # write access only in `persist`
    assert "permissions" not in w["jobs"]["calibrate"]
    steps = w["jobs"]["calibrate"]["steps"]
    assert steps[0]["uses"].startswith("actions/checkout@")
    assert steps[0]["with"]["persist-credentials"] is False
    runs = " ".join(s.get("run", "") for s in steps)
    assert "calibrate_sp.py --spots quebra-mar,morro-do-maluf" in runs
    assert "--sources waves" in runs and "--sources surfline" in runs
    uses = [s.get("uses", "") for s in steps]
    assert any(u.startswith("actions/cache/restore@") for u in uses)  # skip retries once collected
    assert any(u.startswith("actions/cache/save@") for u in uses)
    assert "spots.json" not in runs and "git push" not in runs
    ups = [s for s in steps if s.get("uses", "").startswith("actions/upload-artifact@")]
    up = next(s for s in ups if "calibration/comparison.csv" in s["with"]["path"])
    assert up["if"].startswith("always()") and "calibration/new_pairs.csv" in up["with"]["path"]
    new = next(s for s in ups if s is not up)
    assert new["with"]["path"] == "calibration/new_pairs.csv"
    assert new["with"]["name"] == "new-pairs-${{ github.run_id }}"
    assert "scrapy==" in runs and "scrapy-impersonate==" in runs  # pinned, not "latest"
    assert "cache" not in up["with"]["path"]  # downloaded pages stay out of the artifact


def test_weekly_calibration_persist_job():
    """The job that commits the pairs has write access and nothing else: no Python setup, no
    pip, no scraping; it only validates (stdlib script) and appends to pairs.csv."""
    w = load(".github/workflows/weekly_calibration.yml")
    cal, job = w["jobs"]["calibrate"], w["jobs"]["persist"]
    assert cal["outputs"]["collected"] == "${{ steps.newpairs.outputs.collected }}"
    assert job["needs"] == "calibrate" and "collected == 'true'" in job["if"]
    assert job["permissions"] == {"contents": "write"}
    uses = [s.get("uses", "") for s in job["steps"] if s.get("uses")]
    assert [u.split("@")[0] for u in uses] == ["actions/checkout", "actions/download-artifact"]
    dl = next(s for s in job["steps"] if s.get("uses", "").startswith("actions/download-artifact@"))
    assert dl["with"]["name"] == "new-pairs-${{ github.run_id }}"
    runs = " ".join(s.get("run", "") for s in job["steps"])
    assert "python3 scripts/persist_pairs.py" in runs
    assert "pip" not in runs and "scrapy" not in runs and "spots.json" not in runs
    assert 'git add -- "$f"' in runs and "f=observations/referencias/pairs.csv" in runs
    assert "git push origin HEAD:main" in runs and "pull --rebase" in runs


def test_fetch_step_has_its_own_timeout():
    """A hung fetch stops early and finalize still publishes (hung 3x on 2026-12-17)."""
    w = load(".github/workflows/update_forecast.yml")
    fetch = next(s for s in w["jobs"]["build"]["steps"] if s.get("id") == "fetch")
    assert fetch["continue-on-error"] is True
    assert fetch["timeout-minutes"] < w["jobs"]["build"]["timeout-minutes"] - 5


def test_wind_skill_workflow_is_read_only():
    w = load(".github/workflows/wind_skill.yml")
    assert w["permissions"] == {"contents": "read"}
    assert "permissions" not in w["jobs"]["skill"]
    runs = " ".join(s.get("run", "") for s in w["jobs"]["skill"]["steps"])
    assert "scripts.wind_skill" in runs and "GITHUB_STEP_SUMMARY" in runs
    assert "git push" not in runs and "deploy" not in runs
