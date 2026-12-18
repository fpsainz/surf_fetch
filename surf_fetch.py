#!/usr/bin/env python3
"""Fetch a surf forecast and write a compact output/forecast.json for an ESP32 e-ink display.

Examples:
  python surf_fetch.py                          # first spot in spots.json, auto provider
  python surf_fetch.py --all --render           # every spot in spots.json
  python surf_fetch.py --spot morro-do-maluf -v # spot key from spots.json
  python surf_fetch.py --spot "Itamambuca"      # unknown name: Surfline search
  python surf_fetch.py --spot-id 5842041f4e65fad6a7708efa --name Quebra-Mar
  python surf_fetch.py --provider openmeteo --lat -23.97 --lon -46.33 --facing 165
  python surf_fetch.py --render                 # also write PNG/BIN frames (792x272, HTML engine)
  python surf_fetch.py --render --save-html     # ...plus the HTML of each screen, to tweak the CSS
  python surf_fetch.py --render --engine pillow # 792x272 drawn by Pillow (no browser)
  python surf_fetch.py --render --size 400x300  # classic layout for other panels (Pillow)
"""
from __future__ import annotations

import argparse
import contextlib
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

from datetime import datetime, timezone

from surf import metar, model, openmeteo, quality, surfline, tides
from surf.http import ProviderError, RateLimited

ROOT = Path(__file__).resolve().parent
log = logging.getLogger("surf_fetch")


def load_spots(path: Path) -> dict:
    if not path.exists():
        return {}
    return {k: v for k, v in json.loads(path.read_text()).items() if not k.startswith("_")}


def slug(s: str) -> str:
    return "-".join("".join(c if c.isalnum() else " " for c in s.lower()).split())


def resolve_spot(args, spots: dict, key: str | None = None) -> dict:
    if key is None:
        if args.spot:
            key = slug(args.spot)
        elif args.spot_id:
            key = next((k for k, v in spots.items()
                        if v.get("surfline_spot_id") == args.spot_id), args.spot_id)
        else:
            key = next(iter(spots), None)
    cfg = dict(spots.get(key, {})) if key else {}
    if args.spot and not cfg:
        cfg = {"name": args.spot, "query": args.spot}
    cfg["key"] = key or "spot"
    # legacy name kept working
    if "surfline_id" in cfg:
        cfg.setdefault("surfline_spot_id", cfg.pop("surfline_id"))
    for k in ("lat", "lon", "facing", "tz"):
        if getattr(args, k) is not None:
            cfg[k] = getattr(args, k)
    if args.spot_id:
        cfg["surfline_spot_id"] = args.spot_id
    if args.name:
        cfg["name"] = args.name
    cfg.setdefault("tz", "America/Sao_Paulo")
    cfg.setdefault("tide_datum_offset", 0.0)
    if not cfg.get("name") and not cfg.get("surfline_spot_id"):
        raise SystemExit("no spot: pass --spot/--spot-id or add one to spots.json")
    cfg.setdefault("name", cfg.get("surfline_spot_id"))
    return cfg


def try_surfline(cfg: dict) -> dict:
    sess = surfline.session()
    if cfg.get("surfline_spot_id"):
        log.info("surfline: using configured spotId %s (no search)", cfg["surfline_spot_id"])
    else:
        hit = surfline.search_spot(sess, cfg.get("query") or cfg["name"])
        log.info("surfline: resolved %r -> %s (%s)", cfg["name"], hit["id"], hit["name"])
        cfg["surfline_spot_id"] = hit["id"]
        # search gives coordinates too: useful if we later fall back
        cfg.setdefault("lat", hit["lat"])
        cfg.setdefault("lon", hit["lon"])
    return surfline.fetch(cfg["surfline_spot_id"], sess=sess)


# --all --provider openmeteo fills this with one batched download for every spot
# (openmeteo.fetch_many); try_openmeteo takes its spot's result from here.
OM_PREFETCH: dict[str, dict | ProviderError] = {}
_METAR_CACHE: dict[tuple[str, float], dict | None] = {}


def prefetch_openmeteo(cfgs: list[dict]) -> None:
    pts = [{"key": c["key"], "lat": c["lat"], "lon": c["lon"], "tz": c.get("tz") or "GMT",
            "datum_offset": float(c["tide_datum_offset"])}
           for c in cfgs if c.get("lat") is not None and c.get("lon") is not None]
    t0 = time.monotonic()
    OM_PREFETCH.update(openmeteo.fetch_many(pts))
    bad = [k for k, v in OM_PREFETCH.items() if isinstance(v, ProviderError)]
    log.warning("open-meteo: %d spots in %d batch(es), %.1f s%s", len(pts),
                -(-len(pts) // openmeteo.BATCH_SIZE), time.monotonic() - t0,
                f", failed: {', '.join(bad)}" if bad else "")


def try_openmeteo(cfg: dict) -> dict:
    if cfg.get("lat") is None or cfg.get("lon") is None:
        raise ProviderError("open-meteo needs lat/lon (spots.json or --lat/--lon)")
    pre = OM_PREFETCH.pop(cfg["key"], None)
    if isinstance(pre, dict):
        return pre
    if isinstance(pre, RateLimited):  # a lone retry would be refused too (and cost quota)
        raise pre
    if pre is not None:  # its batch failed: one more try on its own
        log.warning("open-meteo batch failed for %s (%s): retrying alone", cfg["key"], pre)
    log.info("open-meteo: tide_datum_offset=%s", cfg["tide_datum_offset"])
    return openmeteo.fetch(cfg["lat"], cfg["lon"], datum_offset=float(cfg["tide_datum_offset"]),
                           tz=cfg.get("tz") or "GMT")


PROVIDERS = {"surfline": try_surfline, "openmeteo": try_openmeteo}


def apply_tide_model(cfg: dict, res: dict) -> str:
    """Replace the provider tide curve by the harmonic model when configured."""
    name = cfg.get("tide_model")
    if name in tides.STATIONS and res.get("hours"):
        ts = [h["ts"] for h in res["hours"]]
        pressure = [(h["ts"], h["pressure_hpa"]) for h in res["hours"] if h.get("pressure_hpa") is not None]
        tb = tides.build(min(ts), max(ts) + 3600, station=name, z0=cfg.get("tide_z0_m"),
                         pressure=pressure or None)
        res["tide_series"], res["tides"] = tb["tide_series"], tb["tides"]
        log.info("tide: harmonic %s%s", name, " + inverse barometer" if tb["anomaly"] else "")
        return "HARM_SANTOS" if name == "santos_harmonic" else name.upper()
    if name:
        log.warning("unknown tide_model %r: using provider curve", name)
    if res.get("hours") and _too_few_extremes(res):
        # The provider gave (almost) no high/low waters: rather than a screen without the
        # tide, the Santos harmonic fitted to whatever points of this spot's own curve came
        # (shift, scale and level by least squares), or the plain harmonic if none did.
        ts = [h["ts"] for h in res["hours"]]
        p = tides.fit(res.get("tide_series") or [])
        if p:
            tb = tides.build_fitted(min(ts), max(ts) + 3600, p)
            res["tide_series"], res["tides"] = tb["tide_series"], tb["tides"]
            log.warning("tide: provider gave %s extremes; harmonic fitted to %d points "
                        "(shift %+d min, scale %.2f, rmse %.2f m)", "no" if not res["tides"] else "few",
                        p["n"], p["dt"] // 60, p["a"], p["rmse_m"])
            return "HARM_SANTOS_AJUSTE"
        tb = tides.build(min(ts), max(ts) + 3600, z0=cfg.get("tide_z0_m"))
        res["tide_series"], res["tides"] = tb["tide_series"], tb["tides"]
        log.warning("tide: provider gave no usable tide; plain Santos harmonic")
        return "HARM_SANTOS"
    return "SURFLINE" if res["source"] == surfline.SOURCE else "OPEN_METEO"


def _too_few_extremes(res: dict) -> bool:
    """Fewer than 2 high/low waters in the first 48 h (a normal day has ~4)."""
    t0 = min(h["ts"] for h in res["hours"])
    return sum(1 for e in res.get("tides") or [] if t0 <= e["ts"] < t0 + 48 * 3600) < 2


def collect(cfg: dict, provider: str) -> tuple[dict, list[str]]:
    order = ["surfline", "openmeteo"] if provider == "auto" else [provider]
    errors = []
    for name in order:
        try:
            res = PROVIDERS[name](cfg)
            if not res["hours"]:
                raise ProviderError("no forecast hours returned")
            if not res["tides"]:
                log.warning("%s: no tide data", name)
            log.info("%s: ok (%d hours, %d tides)", name, len(res["hours"]), len(res["tides"]))
            return res, errors
        except ProviderError as e:
            log.warning("%s failed: %s", name, e)
            errors.append(f"{name}: {e}")
    raise ProviderError("all providers failed: " + " | ".join(errors))


def write_atomic(path: Path, data: bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + ".")
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.chmod(tmp, 0o644)  # mkstemp creates 0600; the file is meant to be served
    os.replace(tmp, path)


def parse_args(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--spot", help="spot key in spots.json or a name to search on Surfline")
    p.add_argument("--all", action="store_true", help="fetch every spot in spots.json")
    p.add_argument("--spot-id", help="Surfline 24-char spotId (skips search)")
    p.add_argument("--name", help="display name override")
    p.add_argument("--lat", type=float)
    p.add_argument("--lon", type=float)
    p.add_argument("--facing", type=float, help="beach orientation in degrees (towards sea)")
    p.add_argument("--tz", help="IANA timezone, default America/Sao_Paulo")
    p.add_argument("--provider", choices=["auto", "surfline", "openmeteo"], default="auto")
    p.add_argument("--spots-file", type=Path, default=ROOT / "spots.json")
    p.add_argument("--out", type=Path,
                   help="output JSON path (default output/<spot-key>/forecast.json); "
                        "frames are written next to it")
    p.add_argument("--render", action="store_true", help="also write 1-bit PNG/BIN frames")
    p.add_argument("--size", default="792x272",
                   help="e-ink resolution WxH (default 792x272, CrowPanel 5.79\")")
    p.add_argument("--engine", choices=["html", "pillow"], default="html",
                   help="792x272 screens: html = HTML/CSS/SVG in headless Chromium (Playwright), "
                        "pillow = drawn with Pillow; other sizes always use Pillow. "
                        "If Chromium fails, falls back to pillow")
    p.add_argument("--save-html", action="store_true",
                   help="also write <screen>.html next to the frames (792x272; open in a browser)")
    p.add_argument("--print", dest="show", action="store_true", help="pretty-print the JSON")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_args(argv)


def render_frames(fc: dict, w: int, h: int, html=None) -> dict:
    """{stem: 1-bit image}. 792x272 with an HtmlRenderer: the HTML engine; Pillow for
    every other size, for --engine pillow, and as the fallback if Chromium fails."""
    from surf import render, render_html
    if html is not None and (w, h) == render_html.SIZE and not html.error:
        try:
            return render_html.frames(fc, html)
        except Exception as e:  # noqa: BLE001 - never lose a run to the browser
            html.error = f"{type(e).__name__}: {e}"
            html.close()
            log.warning("html renderer failed, using pillow from now on: %s", html.error)
    return render.frames(fc, w, h)


def live_metar(cfg: dict, now: datetime) -> dict | None:
    """The spot's fresh METAR (spots.json "metar"), or None. Spots that share a station
    share one request per run (_METAR_CACHE)."""
    if not cfg.get("metar"):
        return None
    icao, max_age = cfg["metar"], float(cfg.get("metar_max_age_min", metar.MAX_AGE_MIN))
    if (icao, max_age) not in _METAR_CACHE:
        _METAR_CACHE[(icao, max_age)] = metar.live_wind(icao, now, max_age)
    live = _METAR_CACHE[(icao, max_age)]
    log.info("metar %s: %s", icao,
             f"{live['kt']:.0f}kt {live['dir']} code {live.get('code')} ({live['age_min']} min old)"
             if live else "not used")
    return live


def run_spot(cfg: dict, args, html=None) -> int:
    out = args.out or ROOT / "output" / cfg["key"] / "forecast.json"
    log.info("=== %s (%s) ===", cfg["name"], cfg["key"])
    try:
        res, errors = collect(cfg, args.provider)
    except ProviderError as e:
        log.error("%s: %s (previous %s left untouched)", cfg["name"], e, out)
        return 1

    if res.get("weather") is None and cfg.get("lat") is not None and cfg.get("lon") is not None:
        try:  # providers without weather (Surfline): the 14-day strip still gets temp/sky
            res["weather"] = openmeteo.fetch_weather(cfg["lat"], cfg["lon"], tz=cfg.get("tz") or "GMT")
        except ProviderError as e:
            log.warning("weather unavailable: %s", e)

    now = datetime.now(timezone.utc)
    prof = quality.profile_from_cfg(cfg)
    if prof.facing is None:
        log.warning("no beach 'facing' set: wind can't be classified (cleanliness less precise)")
    tide_source = apply_tide_model(cfg, res)
    live = live_metar(cfg, now)
    q = quality.analyze(res, prof, cfg["tz"], now, live_wind=live)
    for day in ("today", "tomorrow"):
        w = q[f"best_window_{day}"]
        log.info("best %s: %s", day, w and f"{w['window']} {w['rating']} {w['score']} ({w['why']})")

    if q["live_wind_used"]:
        wind_source = f"METAR_{live['icao']}"
    else:
        wind_source = "SURFLINE" if res["source"] == surfline.SOURCE else "ENSEMBLE"
    extra = {"confidence": None,
             "wind_source": wind_source,
             "models_used": res.get("models_used") or [res["source"]],
             "tide_source": tide_source,
             "tide_trend": q["tide_trend"],
             "best_window_today": q["best_window_today"],
             "best_window_tomorrow": q["best_window_tomorrow"],
             "weather_now": q["weather_now"],
             "water_c": q["water_c"],
             "facing": cfg.get("facing"),  # beach orientation: the weather screen's wind compass
             "swell_alert": q["swell_alert"], "swell_alerts": q["swell_alerts"],
             "daily_forecast": q["daily_forecast"],
             "next24": q["next24"],
             "next48": q["next48"],
             "tide_24h": q["tide_24h"],
             "day": q["day"],
             **(res.get("extra") or {})}
    if cfg.get("region"):
        extra["region"] = cfg["region"]
    if errors:
        extra["fallback"] = "; ".join(errors)[:80]
    if q["live_wind_used"]:
        extra["metar_age_min"] = live["age_min"]
    fc = model.build_output(spot=cfg["name"], source=res["source"], blocks=q["blocks"],
                            tides=res["tides"], tz=cfg["tz"], now=now, extra=extra)
    fc["confidence"] = quality.overall_confidence([b["confidence"] for b in fc["blocks"]])
    log.info("confidence %s, wind %s, tide %s, models %s", fc["confidence"], wind_source,
             tide_source, ",".join(fc["models_used"]))
    write_atomic(out, json.dumps(fc, ensure_ascii=False, separators=(",", ":")).encode())
    print(f"wrote {out} ({out.stat().st_size} bytes, source={fc['source']})", file=sys.stderr)

    if args.render:
        from surf import render
        w, h = (int(v) for v in args.size.lower().split("x"))
        for stem, img in render_frames(fc, w, h, html).items():  # wide: 3 screens
            for p in render.save_all(img, out.parent, stem):
                print(f"wrote {p} ({p.stat().st_size} bytes)", file=sys.stderr)
        if args.save_html and (w, h) == (792, 272):
            from surf import render_html
            for p in render_html.save_html(fc, out.parent):
                print(f"wrote {p} ({p.stat().st_size} bytes)", file=sys.stderr)
    if args.show:
        print(json.dumps(fc, ensure_ascii=False, indent=2))
    return 0


def run_spot_isolated(cfg: dict, args, html=None) -> int:
    """run_spot that never raises: an unexpected error (payload that changed shape, a
    bug in quality/render) costs only this spot, so --all still updates the others."""
    try:
        return run_spot(cfg, args, html)
    except Exception:  # noqa: BLE001 - one bad spot must not stop the run
        log.exception("%s: unexpected error; files left from before (or partially "
                      "updated) are kept, exit code will be 1", cfg.get("key"))
        return 1


def main(argv=None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(levelname)s %(name)s: %(message)s")
    spots = load_spots(args.spots_file)
    OM_PREFETCH.clear()  # both caches live for one run only
    _METAR_CACHE.clear()
    if args.all:
        if args.out or args.spot or args.spot_id:
            raise SystemExit("--all can't be combined with --out/--spot/--spot-id")
        cfgs = [resolve_spot(args, spots, key) for key in spots]
    else:
        cfgs = [resolve_spot(args, spots)]
    if args.all and args.provider == "openmeteo":
        prefetch_openmeteo(cfgs)
    t0 = time.monotonic()
    with contextlib.ExitStack() as stack:
        html = None
        if args.render and args.engine == "html":
            from surf import render_html
            html = stack.enter_context(render_html.HtmlRenderer())  # one Chromium for every spot
        # exit 1 if any spot failed (its previous files are kept)
        rc = max([run_spot_isolated(cfg, args, html) for cfg in cfgs])
    if len(cfgs) > 1:
        log.warning("%d spots processed in %.1f s", len(cfgs), time.monotonic() - t0)
    return rc


if __name__ == "__main__":
    sys.exit(main())
