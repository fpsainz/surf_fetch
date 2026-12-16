import datetime
import scrapy


class SurflineSpider(scrapy.Spider):
    name = "surfline"

    custom_settings = {
        "DOWNLOAD_HANDLERS": {
            "http": "scrapy_impersonate.ImpersonateDownloadHandler",
            "https": "scrapy_impersonate.ImpersonateDownloadHandler",
        },
        "TWISTED_REACTOR": "twisted.internet.asyncioreactor.AsyncioSelectorReactor",
        "USER_AGENT": None,
        "ROBOTSTXT_OBEY": False,
        "CONCURRENT_REQUESTS": 1,
        "DOWNLOAD_DELAY": 10,
        "RANDOMIZE_DOWNLOAD_DELAY": True,
        "RETRY_TIMES": 2,
        "RETRY_HTTP_CODES": [403, 429, 500, 502, 503, 504],
    }

    SPOTS = {
        "quebra-mar": "5842041f4e65fad6a7708efa",
        "morro-do-maluf": "5842041f4e65fad6a7708e8c",
    }

    async def start(self):
        for slug, spot_id in self.SPOTS.items():
            url = (
                f"https://services.surfline.com/kbyg/spots/forecasts/surf"
                f"?cacheEnabled=true&days=5&intervalHours=3&spotId={spot_id}&units%5BwaveHeight%5D=M"
            )
            yield scrapy.Request(
                url=url,
                callback=self.parse,
                headers={
                    "Referer": "https://www.surfline.com/",
                    "Origin": "https://www.surfline.com",
                    "Accept": "application/json",
                },
                meta={"impersonate": "chrome", "slug": slug},
            )

    def parse(self, response):
        slug = response.meta["slug"]
        data = response.json()
        items = data.get("data", {}).get("surf", [])

        tz_sp = datetime.timezone(datetime.timedelta(hours=-3))

        for item in items:
            dt = datetime.datetime.fromtimestamp(item["timestamp"], tz=tz_sp)
            surf = item.get("surf", {})
            raw = surf.get("raw")
            if not raw:
                self.logger.warning(
                    "Sem surf.raw para %s em %s — ignorando item arredondado",
                    slug,
                    dt,
                )
                continue
            if raw.get("min") is None or raw.get("max") is None:
                # Um 0 inventado viraria um par falso na calibração: melhor descartar.
                self.logger.warning("surf.raw sem min/max para %s em %s — ignorando", slug, dt)
                continue
            yield {
                "spot": slug,
                "datetime": dt.strftime("%Y-%m-%d %H:%M"),
                "h_min_m": round(raw["min"], 2),
                "h_max_m": round(raw["max"], 2),
            }
