"""Last.fm similar-artist lookups (artist.getSimilar).

Needs a free API key (LASTFM_API_KEY). The key identifies this server to Last.fm; it is never
sent to browsers or returned by the API. Requests carry artist names only, never user data.
"""

from __future__ import annotations

import logging
import threading
import time

import requests

from app.utility import config

log = logging.getLogger(__name__)

BASE_URL = "https://ws.audioscrobbler.com/2.0/"
ERROR_ARTIST_NOT_FOUND = 6
MIN_INTERVAL = 0.2  # about 5 requests per second, as Last.fm asks

_lock = threading.Lock()
_last_call = 0.0


def _throttle() -> None:
    global _last_call
    with _lock:
        wait = _last_call + MIN_INTERVAL - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        _last_call = time.monotonic()


def _get(params: dict) -> requests.Response:
    """The one HTTP call. Tests replace this."""
    return requests.get(
        BASE_URL,
        params=params,
        timeout=config.CATALOG_TIMEOUT,
        headers={"User-Agent": config.CATALOG_USER_AGENT},
    )


def similar_artists(artist: str, api_key: str, limit: int = 30) -> list[dict] | None:
    """[{"name", "match"}] (match 0-1). [] if Last.fm does not know the artist.
    None on errors, so the answer is not cached. Errors are logged without the request URL,
    because it contains the key."""
    params = {
        "method": "artist.getsimilar",
        "artist": artist,
        "api_key": api_key,
        "format": "json",
        "autocorrect": 1,
        "limit": limit,
    }
    _throttle()
    try:
        resp = _get(params)
    except requests.RequestException as exc:
        log.warning("Last.fm request failed (%s)", type(exc).__name__)
        return None
    if resp.status_code == 429:
        log.warning("Last.fm rate limit reached")
        return None
    try:
        data = resp.json()
    except ValueError:
        log.warning("Last.fm returned non-JSON")
        return None
    if "error" in data:
        if data.get("error") == ERROR_ARTIST_NOT_FOUND:
            return []
        log.warning("Last.fm error %s", data.get("error"))
        return None

    block = data.get("similarartists", {}).get("artist", [])
    if isinstance(block, dict):
        block = [block]
    results = []
    for item in block:
        name = (item.get("name") or "").strip()
        if not name:
            continue
        try:
            match = float(item.get("match", 0))
        except (TypeError, ValueError):
            match = 0.0
        results.append({"name": name, "match": max(0.0, min(1.0, match))})
    return results
