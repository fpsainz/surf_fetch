"""Synthetic payloads shaped like Surfline's KBYG responses.

The live API answered 403 (Cloudflare) from this network when this was
written, so these mirror the publicly documented/observed response shape,
NOT a captured response. Replace with a real capture once one is available.
"""
T0 = 1797271200  # 2026-12-14 15:00 -03:00

SEARCH = [
    {"hits": {"hits": [
        {"_index": "spots", "_type": "spot", "_id": "5842041f4e65fad6a7708aaa",
         "_source": {"name": "Quebra-Mar", "location": {"lat": -23.97, "lon": -46.33},
                     "breadCrumbs": ["Brazil", "Sao Paulo", "Santos"]}},
    ]}},
    {"hits": {"hits": [
        {"_index": "subregions", "_type": "subregion", "_id": "58581a836630e24c44878fff",
         "_source": {"name": "Santos"}},
    ]}},
]


def wave(units="M"):
    f = 1 / 0.3048 if units == "FT" else 1.0
    return {"associated": {"units": {"waveHeight": units, "swellHeight": units}},
            "data": {"wave": [
                {"timestamp": T0 + i * 10800, "surf": {"min": 0.6 * f, "max": 1.0 * f},
                 "swells": [{"height": 0.4 * f, "period": 6, "direction": 100, "impact": 0.2},
                            {"height": 0.9 * f, "period": 11, "direction": 170, "impact": 0.7},
                            {"height": 0, "period": 0, "direction": 0, "impact": 0}]}
                for i in range(-1, 8)]}}


def wind(units="KTS"):
    return {"associated": {"units": {"windSpeed": units}},
            "data": {"wind": [
                {"timestamp": T0 + i * 10800, "speed": 10, "direction": 340,
                 "directionType": "Offshore", "gust": 14} for i in range(-1, 8)]}}


TIDES = {"associated": {"units": {"tideHeight": "M"}},
         "data": {"tides": [
             {"timestamp": T0 + 1800 + i * 3600, "type": "NORMAL", "height": 0.5} for i in range(3)
         ] + [
             {"timestamp": T0 + 3600 + i * 6 * 3600, "type": "HIGH" if i % 2 == 0 else "LOW",
              "height": 1.2 if i % 2 == 0 else 0.2} for i in range(6)
         ]}}

CONDITIONS = {"data": {"conditions": [{"am": {"rating": "fair"}, "pm": {"rating": "POOR"}}]}}
