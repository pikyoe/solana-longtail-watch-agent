"""CoinGecko Pro client (``pro-api.coingecko.com``, header ``x-cg-pro-api-key``).

Design.md role: Architecture — ``coingecko.py`` (pro-api client).
Live-verified Day 1 (research/endpoint-verification-20261209.md):
  - token-info DOES return mint/freeze authority for Solana, so the RPC
    client (solana_rpc.py) is a cross-check only.
  - top_holders is ALIVE for Solana after the 1 Dec 2026 holder-data
    removal (10 holders, percentage + value + label fields).
  - ``total_reserve_in_usd`` arrives as a string with 100+ decimal
    digits — parsed via Decimal here, never displayed raw.
  - ``market_cap_usd`` can be null on fresh tokens — kept as None,
    never crashed on.
  - Fresh tokens may return 1 OHLCV row — returned as-is; callers must
    handle short history ("insufficient history", not a zero).
  - ``is_honeypot`` is "unknown" even for BONK — passed through as-is;
    never rendered "safe" by this client.
  - No ``x-ratelimit-*`` headers are returned — the client relies on
    429 handling + cache, not header quota reads.
  - First full verification run timed out wholesale at a 30s timeout
    (transient egress slowness, recovered seconds later) — the client
    uses a 60s timeout + retry-on-timeout.

Auth: the CoinGecko Pro key is supplied ONLY via the Secure Vault
surrogate — the exact pattern from
research/verify-endpoints-20261209.py (``add_surrogate_to_request``).
The key is never printed, logged, committed, or included in any
exception message. There is no other auth path in this module.

Every method returns ``(parsed_json, citation)`` where citation is
``{"endpoint", "field", "fetched_at", "source": "coingecko"}`` plus
``cached`` / ``cached_at`` / ``live`` when the value came from cache.
Every live fetch is written to the TTL cache, the 24h pre-fetch store,
and a raw-JSON snapshot (keys stripped, see snapshots.py).
"""

from __future__ import annotations

import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

# Secure Vault surrogate — the proven working pattern from
# research/verify-endpoints-20261209.py. This is the ONLY auth path.
sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
try:
    from dynamic_credentials import add_surrogate_to_request, read_json_response
except ImportError as exc:  # pragma: no cover - environment without the surrogate
    raise ImportError(
        "CoinGecko client requires the Secure Vault surrogate helper "
        "(/opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py). "
        "No fallback auth path exists by design."
    ) from exc

from .cache import Cache, cache as _default_cache
from .snapshots import write_snapshot

BASE_URL = "https://pro-api.coingecko.com/api/v3"
TIMEOUT_SECONDS = 60  # verification: 30s timed out once on transient egress slowness
MAX_RETRIES = 1       # one retry on 429 / 5xx / timeout, then fail (or serve cache)
RETRY_DELAY_SECONDS = 2.0

# Key-like field names must never appear in an exception message.
_KEYLIKE = ("api_key", "api-key", "x-cg-pro-api-key", "key", "token")


class CoinGeckoError(Exception):
    """Raised when a CoinGecko call fails and no cache can serve it.

    The message carries the endpoint + HTTP status only — never key
    material, never a request header.
    """


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _to_number(value):
    """Parse a numeric field that may arrive as a high-precision string.

    ``total_reserve_in_usd`` comes back as a string with 100+ decimal
    digits; Decimal parses it exactly, float() makes it usable. Returns
    None for null / unparseable values (never raises).
    """
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return float(Decimal(value))
        except (InvalidOperation, ValueError):
            return None
    return None


def _citation(endpoint: str, field: str, *, cached: bool = False,
              cached_at: str | None = None, live: bool = True,
              elapsed_ms: int | None = None) -> dict:
    cit = {
        "endpoint": endpoint,
        "field": field,
        "fetched_at": _utcnow_iso(),
        "source": "coingecko",
        "cached": bool(cached),
        "live": bool(live),
    }
    if cached_at is not None:
        cit["cached_at"] = cached_at
    if elapsed_ms is not None:
        cit["elapsed_ms"] = int(elapsed_ms)
    return cit


class CoinGeckoClient:
    """Pro CoinGecko client: cache -> live (1 retry) -> stale cache -> error."""

    def __init__(self, *, cache: Cache | None = None,
                 snapshot_dir: str | Path | None = None,
                 timeout: float = TIMEOUT_SECONDS) -> None:
        self.cache = cache if cache is not None else _default_cache
        self.snapshot_dir = (
            Path(snapshot_dir) if snapshot_dir is not None
            else Path(__file__).resolve().parent.parent / "memos"
        )
        self.timeout = timeout

    # -- low-level fetch -------------------------------------------------

    def _fetch_live(self, path: str) -> tuple[int, dict | list]:
        """One live GET with a single retry on 429/5xx/timeout.

        Returns (http_status, parsed_json). Raises CoinGeckoError on
        final failure. Never includes key material in the error.
        """
        url = BASE_URL + path
        last_error: Exception | None = None
        for attempt in range(MAX_RETRIES + 1):
            req = urllib.request.Request(url)
            # Secure Vault surrogate ONLY — see module docstring.
            add_surrogate_to_request(
                req, "custom.coingecko",
                allowed_hosts=["pro-api.coingecko.com"],
            )
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    return resp.status, read_json_response(resp)
            except urllib.error.HTTPError as e:
                last_error = e
                if e.code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES:
                    delay = RETRY_DELAY_SECONDS
                    retry_after = e.headers.get("Retry-After") if e.headers else None
                    if retry_after:
                        try:
                            delay = float(retry_after)
                        except ValueError:
                            pass
                    time.sleep(delay)
                    continue
                raise CoinGeckoError(
                    f"CoinGecko {path} failed: HTTP {e.code}"
                ) from None
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last_error = e
                if attempt < MAX_RETRIES:
                    time.sleep(RETRY_DELAY_SECONDS)
                    continue
                raise CoinGeckoError(
                    f"CoinGecko {path} failed: {type(e).__name__}"
                ) from None
        raise CoinGeckoError(f"CoinGecko {path} failed: {last_error}") from None

    def _get(self, path: str, field: str, snapshot_label: str) -> tuple[dict | list, dict]:
        """Cache-first GET; live on miss; stale cache on live failure.

        Every citation carries ``elapsed_ms`` — the wall-clock latency
        of this call (a cache hit measures the cache lookup, a live
        fetch the HTTP round-trip), so "live" is provable per figure.
        """
        t0 = time.perf_counter()
        cache_key = f"coingecko:{path}"
        value, badge = self.cache.get(cache_key)
        if value is not None and not badge.get("stale"):
            cached_at = datetime.fromtimestamp(
                badge["cached_at"], tz=timezone.utc
            ).isoformat().replace("+00:00", "Z")
            return value, _citation(path, field, cached=True,
                                    cached_at=cached_at, live=True,
                                    elapsed_ms=(time.perf_counter() - t0) * 1000)
        try:
            status, body = self._fetch_live(path)
        except CoinGeckoError:
            # Live failed — serve any cache we have (even stale) with a
            # visible badge; never silently serve stale data as live.
            if value is not None:
                cached_at = datetime.fromtimestamp(
                    badge["cached_at"], tz=timezone.utc
                ).isoformat().replace("+00:00", "Z")
                return value, _citation(path, field, cached=True,
                                        cached_at=cached_at, live=False,
                                        elapsed_ms=(time.perf_counter() - t0) * 1000)
            prefetched, pbadge = self.cache.get_prefetched(cache_key)
            if prefetched is not None:
                cached_at = datetime.fromtimestamp(
                    pbadge["cached_at"], tz=timezone.utc
                ).isoformat().replace("+00:00", "Z")
                return prefetched, _citation(path, field, cached=True,
                                             cached_at=cached_at, live=False,
                                             elapsed_ms=(time.perf_counter() - t0) * 1000)
            raise
        # Live success: cache + pre-fetch store + raw snapshot.
        self.cache.set(cache_key, body, live=True)
        self.cache.prefetch({cache_key: body})
        try:
            write_snapshot(snapshot_label,
                           {"endpoint": path, "http_status": status, "body": body},
                           base_dir=self.snapshot_dir)
        except Exception:
            # A snapshot failure must never fail a fetch.
            pass
        return body, _citation(path, field, cached=False, live=True,
                               elapsed_ms=(time.perf_counter() - t0) * 1000)

    # -- public endpoints ------------------------------------------------

    def ping(self) -> tuple[dict, dict]:
        """GET /ping — liveness check. Returns (body, citation)."""
        return self._get("/ping", "gecko_says", "ping")

    def simple_price(self, ids: str, vs_currencies: str = "usd") -> tuple[dict, dict]:
        """GET /simple/price — e.g. ids="solana", vs_currencies="usd"."""
        path = (f"/simple/price?ids={urllib.parse.quote(ids)}"
                f"&vs_currencies={urllib.parse.quote(vs_currencies)}")
        return self._get(path, f"{ids}.{vs_currencies}", "simple-price")

    def token_info(self, mint: str) -> tuple[dict, dict]:
        """GET /onchain/networks/solana/tokens/{mint}/info.

        Returns gt_score + breakdown, mint/freeze authority ("no" or an
        address), is_honeypot ("unknown" even for BONK — passed through,
        never rendered "safe"), developer holding, holder distribution.
        """
        path = f"/onchain/networks/solana/tokens/{mint}/info"
        return self._get(path, "data.attributes", mint)

    def token_data(self, mint: str, include: str = "top_pools") -> tuple[dict, dict]:
        """GET /onchain/networks/solana/tokens/{mint}?include=top_pools.

        Normalises ``total_reserve_in_usd`` (high-precision string) to a
        float via Decimal; ``market_cap_usd`` may be null on fresh tokens
        and is kept as None. The raw string is preserved in the snapshot.
        """
        path = f"/onchain/networks/solana/tokens/{mint}?include={include}"
        body, citation = self._get(path, "data.attributes", mint)
        if isinstance(body, dict):
            attrs = ((body.get("data") or {}).get("attributes") or {})
            if "total_reserve_in_usd" in attrs:
                attrs["total_reserve_in_usd"] = _to_number(
                    attrs.get("total_reserve_in_usd"))
        return body, citation

    def token_ohlcv_day(self, mint: str, limit: int = 30) -> tuple[dict, dict]:
        """GET .../tokens/{mint}/ohlcv/day?limit=N.

        Fresh tokens may return 1 row — returned as-is; callers handle
        short history ("insufficient history", not a zero).
        """
        path = f"/onchain/networks/solana/tokens/{mint}/ohlcv/day?limit={limit}"
        return self._get(path, "data.attributes.ohlcv_list", mint)

    def top_holders(self, mint: str) -> tuple[dict, dict]:
        """GET .../tokens/{mint}/top_holders.

        Alive for Solana (verified live Day 1): 10 holders by default,
        each with percentage + value + optional label (e.g. "LP").
        """
        path = f"/onchain/networks/solana/tokens/{mint}/top_holders"
        return self._get(path, "data.attributes.holders", mint)

    def token_trades(self, mint: str) -> tuple[dict, dict]:
        """GET .../tokens/{mint}/trades.

        300 trades by default; each trade carries ``is_anomalous`` —
        the wash footnote source (memo §5). Works on the Analyst key.
        """
        path = f"/onchain/networks/solana/tokens/{mint}/trades"
        return self._get(path, "data", mint)

    def token_ohlcv_hour(self, mint: str, limit: int = 72) -> tuple[dict, dict]:
        """GET .../tokens/{mint}/ohlcv/hour?limit=N.

        Added for the one-off backtester (``watch_agent/backtest.py``):
        daily rows are too coarse for a 48–72h-old token (most return
        1 row, so no period return can be computed); hourly rows give
        2–72 points over the same window. Verified live 2026-12-09:
        a token with 1 daily row returned 2 hourly rows; a token
        with 3 daily rows returned 64 hourly rows. Rows exist only
        for hours with trades — a token whose latest hourly row is
        >24h old has stopped trading entirely.
        """
        path = f"/onchain/networks/solana/tokens/{mint}/ohlcv/hour?limit={limit}"
        return self._get(path, "data.attributes.ohlcv_list", mint)

    def megafilter(self, params: dict | None = None) -> tuple[dict, dict]:
        """GET /onchain/pools/megafilter — scout screening source.

        ``params`` e.g. {"networks": "solana", "checks": "good_gt_score",
        "reserve_in_usd_min": 10000, "sort": "pool_created_at_desc"}.
        Default page size is 20 pools. ``included`` carries base/quote
        token + dex objects; base-token ids use the ``solana_<mint>``
        format.
        """
        params = params or {}
        query = urllib.parse.urlencode(params, doseq=True)
        path = "/onchain/pools/megafilter" + (f"?{query}" if query else "")
        return self._get(path, "data", "megafilter")

    def search_pools(self, query: str, network: str = "solana") -> tuple[dict, dict]:
        """GET /onchain/search/pools?query=...&network=solana.

        Resolves a ticker to pools; tickers are not unique, so callers
        must show the mint (base-token id ``solana_<mint>``).
        """
        path = ("/onchain/search/pools?query="
                f"{urllib.parse.quote(query)}&network={urllib.parse.quote(network)}")
        return self._get(path, "data", "search-pools")


def get_client(*, cache: Cache | None = None,
               snapshot_dir: str | Path | None = None) -> CoinGeckoClient:
    """Build the pro-api client (Secure Vault surrogate auth)."""
    return CoinGeckoClient(cache=cache, snapshot_dir=snapshot_dir)
