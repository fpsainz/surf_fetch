"""Shared HTTP session: sane headers, timeouts and retries on transient errors."""
from __future__ import annotations

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

TIMEOUT = 15  # seconds

# Plain desktop-browser UA + JSON Accept. This avoids trivial UA-based filters
# only; it does NOT get past a Cloudflare challenge (and we don't try to).
BROWSER_HEADERS = {
    "User-Agent": ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"),
    "Accept": "application/json",
}
API_HEADERS = {"User-Agent": "surf-fetch/1.0", "Accept": "application/json"}


class ProviderError(RuntimeError):
    """A provider could not deliver usable data (blocked, down, bad payload)."""


class RateLimited(ProviderError):
    """HTTP 429: the provider refuses more requests for now. Callers stop asking it
    for the rest of the run instead of retrying spot by spot."""


def make_session(headers: dict | None = None) -> requests.Session:
    s = requests.Session()
    s.headers.update(headers or API_HEADERS)
    # 429 is NOT retried here and Retry-After is ignored: urllib3 sleeps the whole
    # Retry-After with no cap and no log, and a long one (hourly quota, shared runner
    # IPs) hung the Action until its 15-min timeout (2026-12-17). A 429 now fails at
    # once as RateLimited; the watchdog's next run is the retry.
    retry = Retry(total=3, backoff_factor=1.5,
                  status_forcelist=(500, 502, 503, 504),
                  allowed_methods=("GET",), respect_retry_after_header=False)
    s.mount("https://", HTTPAdapter(max_retries=retry))
    return s


def _reason(r) -> str:
    """The provider's own words for an error answer (Open-Meteo: {"reason": ...})."""
    try:
        body = r.json()
    except ValueError:
        return ""
    return str(body.get("reason") or "")[:160] if isinstance(body, dict) else ""


def get_json(session: requests.Session, url: str, params: dict | None = None, *,
             empty_ok: bool = False) -> dict | list | None:
    """GET -> parsed JSON. ProviderError on network errors, non-200, non-JSON; RateLimited
    on 429. empty_ok: HTTP 204 (nothing to report, e.g. no METAR in the window) -> None."""
    try:
        r = session.get(url, params=params, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise ProviderError(f"GET {url} failed: {e}") from e
    ctype = r.headers.get("Content-Type", "")
    if r.status_code == 204 and empty_ok:
        return None
    if r.status_code == 429:
        after = r.headers.get("Retry-After")
        why = _reason(r)
        cf = any(k.lower() == "cf-ray" for k in r.headers)
        raise RateLimited(f"GET {url} -> HTTP 429 (rate limited"
                          + (", Cloudflare/WAF block" if cf else "")
                          + (f", Retry-After {after}" if after else "")
                          + (f": {why}" if why else "") + ")")
    if r.status_code != 200:
        hint = " (Cloudflare/WAF block)" if r.status_code in (403, 429) or "cf-ray" in {k.lower() for k in r.headers} else ""
        raise ProviderError(f"GET {url} -> HTTP {r.status_code}{hint}")
    if "json" not in ctype:
        raise ProviderError(f"GET {url} -> non-JSON response ({ctype or 'no content-type'})")
    try:
        return r.json()
    except ValueError as e:
        raise ProviderError(f"GET {url} -> invalid JSON") from e
