"""scripts/obs_match.py: matching observations to the published forecast and METAR (no network)."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

from scripts import obs_match as M
from scripts.pages import BLOCK_COLUMNS
from tests.helpers import SPOTS

TZ = ZoneInfo("America/Sao_Paulo")


def ts(d, h, m=0):
    return int(datetime(2026, 12, d, h, m, tzinfo=TZ).timestamp())


def run(at, blocks, spot="morro-do-maluf"):
    return json.dumps({"run": at, "spot": spot, "b": blocks})


# Two runs of the real 15/12 history: heights halved between them (commit 61ddd12).
HIST = M.parse_history([
    run(ts(15, 0, 37), [[ts(15, 9), 0.4, 0.6, 7, 145, 3, 175, "Onshore", 4.2, "MEDIA"]]),
    run(ts(15, 5, 44), [[ts(15, 9), 0.2, 0.4, 7, 145, 3, 151, "Onshore", 2.5, "ALTA"],
                        [ts(15, 12), 0.3, 0.4, 9, 150, 5, 125, "Onshore", 2.5, "ALTA"]]),
    run(ts(15, 6, 0), [[ts(15, 9), 9, 9, 9, 9, 9, 9, "Onshore", 9, "ALTA"]], spot="quebra-mar"),
    "not json", "",
])


def row(local, **kw):
    return {"obs_local": local, "spot": "morro-do-maluf", **kw}


def test_last_run_before_observation_and_its_block():
    p = M.emitted_prediction(HIST, "morro-do-maluf", ts(15, 9, 10), BLOCK_COLUMNS)
    assert p["run"] == ts(15, 5, 44) and (p["h_min"], p["h_max"], p["score"]) == (0.2, 0.4, 2.5)
    assert M.emitted_prediction(HIST, "morro-do-maluf", ts(15, 6), BLOCK_COLUMNS) is None  # no 06h block
    assert M.emitted_prediction(HIST, "morro-do-maluf", ts(15, 13, 36), BLOCK_COLUMNS)["wind_kt"] == 5


def test_runs_after_the_observation_are_ignored():
    hist = [d for d in HIST if d["run"] < ts(15, 5)]
    p = M.emitted_prediction(hist, "morro-do-maluf", ts(15, 9, 10), BLOCK_COLUMNS)
    assert p["run"] == ts(15, 0, 37) and p["h_max"] == 0.6


REPORTS = M.metar_reports([
    {"icaoId": "SBST", "obsTime": ts(15, 13), "wdir": 210, "wspd": 3, "rawOb": "METAR SBST 151600Z 21003KT"},
    {"icaoId": "SBST", "obsTime": ts(15, 14), "wdir": 240, "wspd": 4, "wgst": 12,
     "rawOb": "METAR SBST 151700Z 24004G12KT"},
    {"icaoId": "SBST", "obsTime": ts(15, 9), "wdir": 150, "wspd": 6, "rawOb": "METAR SBST 151200Z 15006KT"},
    {"icaoId": "SBST", "obsTime": ts(15, 10), "wdir": "VRB", "wspd": 2, "rawOb": "METAR SBST 151300Z VRB02KT"},
    {"icaoId": "SBSP", "obsTime": ts(15, 13), "wdir": 90, "wspd": 9},
], "SBST")


def test_nearest_metar_within_40_min():
    assert M.nearest_metar(REPORTS, ts(15, 13, 20))["dir"] == 210
    assert M.nearest_metar(REPORTS, ts(15, 13, 36))["dir"] == 240
    assert M.nearest_metar(REPORTS, ts(15, 4, 51)) is None         # base closed at night
    assert len(REPORTS) == 4                                        # SBSP dropped


def test_wind_fields_classified_against_facing():
    facing = SPOTS["morro-do-maluf"]["facing"]                     # 145
    se = M.wind_fields(M.nearest_metar(REPORTS, ts(15, 9, 10)), facing)
    assert se == {"wind_obs_dir": "150", "wind_obs_kt": "6", "wind_obs_gust": "",
                  "wind_obs_type": "Maral", "wind_src": "METAR SBST 151200Z"}
    sw = M.wind_fields(M.nearest_metar(REPORTS, ts(15, 13, 50)), facing)
    assert (sw["wind_obs_type"], sw["wind_obs_gust"]) == ("Lateral", "12")
    assert M.wind_fields(M.nearest_metar(REPORTS, ts(15, 10)), facing)["wind_obs_type"] == "variável"
    calm = M.metar_reports([{"icaoId": "SBST", "obsTime": 1, "wdir": 0, "wspd": 0}], "SBST")[0]
    assert M.wind_fields(calm, facing)["wind_obs_type"] == "calmo"


def test_fill_keeps_hand_columns_and_backtest_rows():
    rows = [row("2026-12-15T09:10-03:00", size_min_m="0.5", note="joelho", size_src="frame",
                obs_conf="media"),
            row("2026-12-14T05:00-03:00", pred_surf_min_m="0.51", pred_wind="Terral 1kt")]
    log = M.fill(rows, SPOTS, HIST, {"SBST": REPORTS}, "America/Sao_Paulo")
    a, b = rows
    assert (a["pred_surf_min_m"], a["pred_surf_max_m"], a["pred_score"], a["pred_wind"]) == \
        ("0.2", "0.4", "2.5", "Maral 3kt")
    assert a["pred_run"] == "2026-12-15T05:44-03:00"
    assert (a["wind_obs_type"], a["wind_src"]) == ("Maral", "METAR SBST 151200Z")
    assert (a["size_min_m"], a["note"], a["size_src"], a["obs_conf"]) == ("0.5", "joelho", "frame", "media")
    assert (b["pred_run"], b["pred_surf_min_m"]) == ("backtest", "0.51")
    assert b["wind_src"] == "" and any("sem METAR" in s for s in log)


def test_filled_rows_are_kept_unless_forced():
    r = row("2026-12-15T09:10-03:00", pred_run="manual", pred_score="7", wind_src="relato", wind_obs_kt="1")
    M.fill([r], SPOTS, HIST, {"SBST": REPORTS}, "America/Sao_Paulo")
    assert (r["pred_score"], r["wind_obs_kt"]) == ("7", "1")
    M.fill([r], SPOTS, HIST, {"SBST": REPORTS}, "America/Sao_Paulo", force=True)
    assert (r["pred_score"], r["wind_obs_kt"], r["pred_run"]) == ("2.5", "6", "2026-12-15T05:44-03:00")


def test_write_log_orders_rows_and_columns(tmp_path):
    rows = [row("2026-12-15T09:10-03:00", note='a, "b"'), row("2026-12-14T05:00-03:00")]
    p = tmp_path / "log.csv"
    M.write_log(rows, p)
    back = M.read_log(p)
    assert list(back[0]) == M.COLS
    assert [r["obs_local"][:10] for r in back] == ["2026-12-14", "2026-12-15"]
    assert back[1]["note"] == 'a, "b"'


def test_real_log_has_the_new_columns():
    rows = M.read_log(M.LOG)
    assert rows and list(rows[0]) == M.COLS
    assert all(r["pred_run"] for r in rows)


def test_obs_ts_without_offset_is_sao_paulo_time():
    from scripts.obs_match import obs_ts
    assert obs_ts({"obs_local": "2026-12-14T05:00"}) == obs_ts({"obs_local": "2026-12-14T05:00-03:00"})
