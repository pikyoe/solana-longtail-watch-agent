"""Cache with pre-fetch store and a visible "cached at" badge.

Design.md role: Cache [CHANGED — ChatGPT] — ``cache.py``.
Background pre-fetch keeps the last 24h for demo tokens + watchlist.
If a live call fails or rate-limits, serve cache with a visible
"cached at <timestamp> — live data unavailable" badge. Never silently
serve stale data as live.

Real implementation (Day 1 scaffold): in-memory TTL cache (default
5-min TTL) plus a pre-fetch store. ``get()`` returns the entry plus
badge metadata; ``badge()`` builds the metadata dict the memo
template renders. No network calls here — callers fetch live data
and hand it to ``set()`` / ``prefetch()``.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

DEFAULT_TTL_SECONDS = 300          # 5-min TTL (design.md)
PREFETCH_RETENTION_SECONDS = 86400  # pre-fetch keeps the last 24h


@dataclass
class CacheEntry:
    value: object
    fetched_at: float = field(default_factory=time.time)
    live: bool = True  # False when this entry was served from a stale fallback


class Cache:
    """TTL cache with pre-fetch store and stale-badge metadata."""

    def __init__(self, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> None:
        self.ttl_seconds = ttl_seconds
        self._store: dict[str, CacheEntry] = {}
        # Pre-fetch store: key -> entry, retained up to 24h.
        self._prefetch: dict[str, CacheEntry] = {}

    def set(self, key: str, value: object, *, live: bool = True) -> None:
        self._store[key] = CacheEntry(value=value, live=live)

    def get(self, key: str) -> tuple[object | None, dict]:
        """Return (value, badge). Badge carries ``cached_at`` (ISO-ish
        epoch seconds), ``stale`` and ``live`` flags for the memo
        template. A missing key returns (None, badge with live=False).
        """
        entry = self._store.get(key)
        if entry is None:
            return None, {"cached_at": None, "stale": True, "live": False}
        stale = (time.time() - entry.fetched_at) > self.ttl_seconds
        return entry.value, self.badge(key, entry=entry, stale=stale)

    def badge(
        self,
        key: str,
        *,
        entry: CacheEntry | None = None,
        stale: bool | None = None,
    ) -> dict:
        """Badge metadata for one cache key.

        Rendered by templates/memo.html as e.g.
        "cached at <timestamp> — live data unavailable" when the entry
        is stale or not live. Never claim stale data is live.
        """
        entry = entry if entry is not None else self._store.get(key)
        if entry is None:
            return {"cached_at": None, "stale": True, "live": False}
        if stale is None:
            stale = (time.time() - entry.fetched_at) > self.ttl_seconds
        return {
            "cached_at": entry.fetched_at,
            "stale": bool(stale),
            "live": bool(entry.live and not stale),
        }

    def prefetch(self, entries: dict[str, object]) -> None:
        """Store pre-fetched entries (demo tokens + watchlist).

        Real plumbing: callers (scout/watch, Day 3) fill this in the
        background; entries older than 24h are dropped on read.
        """
        now = time.time()
        for key, value in entries.items():
            self._prefetch[key] = CacheEntry(value=value, fetched_at=now)
        self._prefetch = {
            k: v
            for k, v in self._prefetch.items()
            if now - v.fetched_at <= PREFETCH_RETENTION_SECONDS
        }

    def get_prefetched(self, key: str) -> tuple[object | None, dict]:
        """Read the pre-fetch store with the same badge metadata."""
        entry = self._prefetch.get(key)
        if entry is None:
            return None, {"cached_at": None, "stale": True, "live": False}
        stale = (time.time() - entry.fetched_at) > PREFETCH_RETENTION_SECONDS
        return entry.value, self.badge(key, entry=entry, stale=stale)


# Module-level default cache (one per process).
cache = Cache()
