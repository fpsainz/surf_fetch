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


def make_session(headers: dict | None = None) -> requests.Session:
    s = requests.Session()
    s.headers.update(headers or API_HEADERS)
    retry = Retry(total=3, backoff_factor=1.5,
                  status_forcelist=(429, 500, 502, 503, 504),
                  allowed_methods=("GET",), respect_retry_after_header=True)
    s.mount("https://", HTTPAdapter(max_retries=retry))
    return s


def get_json(session: requests.Session, url: str, params: dict | None = None) -> dict | list:
    try:
        r = session.get(url, params=params, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise ProviderError(f"GET {url} failed: {e}") from e
    ctype = r.headers.get("Content-Type", "")
    if r.status_code != 200:
        hint = " (Cloudflare/WAF block)" if r.status_code in (403, 429) or "cf-ray" in {k.lower() for k in r.headers} else ""
        raise ProviderError(f"GET {url} -> HTTP {r.status_code}{hint}")
    if "json" not in ctype:
        raise ProviderError(f"GET {url} -> non-JSON response ({ctype or 'no content-type'})")
    try:
        return r.json()
    except ValueError as e:
        raise ProviderError(f"GET {url} -> invalid JSON") from e
