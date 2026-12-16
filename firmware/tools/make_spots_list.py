#!/usr/bin/env python3
"""Generate firmware/src/spots_list.h from spots.json: the spots the phone setup page offers
(key = the folder on GitHub Pages, name and region for the list). Run again after adding or
renaming a spot; tests/test_firmware_freshness.py fails while the header is out of date.

  python firmware/tools/make_spots_list.py
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "firmware" / "src" / "spots_list.h"


def c_str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def render() -> str:
    spots = json.loads((ROOT / "spots.json").read_text(encoding="utf-8"))
    rows = [(k, v["name"], v.get("region", "")) for k, v in spots.items() if not k.startswith("_")]
    lines = [
        "// Gerado por firmware/tools/make_spots_list.py a partir do spots.json. Não edite à mão.",
        "// Picos que a página de configuração (celular) oferece; a chave é a pasta no Pages.",
        "#pragma once",
        "",
        "struct SpotInfo {",
        "  const char *key;",
        "  const char *name;",
        "  const char *region;",
        "};",
        "",
        "static const SpotInfo ALL_SPOTS[] = {",
    ]
    lines += [f"    {{{c_str(k)}, {c_str(n)}, {c_str(r)}}}," for k, n, r in rows]
    lines += [
        "};",
        "constexpr int N_ALL_SPOTS = sizeof(ALL_SPOTS) / sizeof(ALL_SPOTS[0]);",
        "",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    OUT.write_text(render(), encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)}")
