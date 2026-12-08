"""Solana RPC client — authority / holder cross-check ONLY.

Design.md role: Architecture — ``solana_rpc.py``
(``getAccountInfo``, ``getTokenLargestAccounts``).
Day 1 live verification (research/endpoint-verification-20261209.md)
decided the scope:
  - CoinGecko token-info DOES return mint/freeze authority for Solana,
    so RPC is a CROSS-CHECK only — figures from here are cited with
    ``source: "solana_rpc"``, honestly separated from CoinGecko figures.
  - The public RPC rate-limits hard: ``getTokenLargestAccounts``
    returned 429 after only ~2 RPC calls in the verification run.
    Treat the public endpoint as BEST-EFFORT: exponential backoff,
    then return "unknown" with a citation marked unavailable.
  - An RPC failure must NEVER fail a memo: every method returns a
    result dict with ``"available": bool`` instead of raising on
    transport/rate-limit failure.

Public endpoint default: https://api.mainnet-beta.solana.com
(override with SOLANA_RPC_URL / the ``rpc_url`` argument for a
dedicated RPC such as Helius/QuickNode).
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone

DEFAULT_RPC_URL = "https://api.mainnet-beta.solana.com"

# Token program ids (SPL Token vs Token-2022) — the cross-check that
# tells a memo which program a mint belongs to.
SPL_TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022_PROGRAM = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"

TIMEOUT_SECONDS = 10
MAX_ATTEMPTS = 3            # initial try + 2 backoff retries
BACKOFF_BASE_SECONDS = 1.0  # 1s, 2s exponential backoff on 429/5xx

_USER_AGENT = "solana-longtail-watch-agent/0.1.0"


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _citation(method: str, field: str, *, available: bool,
              elapsed_ms: int | None = None) -> dict:
    cit = {
        "endpoint": f"solana-rpc/{method}",
        "field": field,
        "fetched_at": _utcnow_iso(),
        "source": "solana_rpc",
        "available": bool(available),
    }
    if elapsed_ms is not None:
        cit["elapsed_ms"] = int(elapsed_ms)
    return cit


class SolanaRpcClient:
    """Best-effort public-RPC client. Never raises on 429/transport failure."""

    def __init__(self, rpc_url: str | None = None,
                 timeout: float = TIMEOUT_SECONDS) -> None:
        self.rpc_url = rpc_url or os.environ.get("SOLANA_RPC_URL") or DEFAULT_RPC_URL
        self.timeout = timeout
        self._last_elapsed_ms: int | None = None

    def _post(self, method: str, params: list) -> dict | None:
        """JSON-RPC POST with exponential backoff on 429/5xx/timeout.

        Returns the parsed ``result`` on success, None on final
        failure (rate-limited / unreachable). Never raises. The
        wall-clock latency of the call is kept on
        ``self._last_elapsed_ms`` so the citation can show it.
        """
        t0 = time.perf_counter()
        payload = json.dumps(
            {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
        ).encode()
        last_error: Exception | None = None
        for attempt in range(MAX_ATTEMPTS):
            req = urllib.request.Request(
                self.rpc_url, data=payload,
                headers={"Content-Type": "application/json",
                         "User-Agent": _USER_AGENT})
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                self._last_elapsed_ms = int((time.perf_counter() - t0) * 1000)
                if isinstance(body, dict) and "error" in body:
                    # RPC-level error (incl. 429 surfaced as JSON error).
                    code = (body.get("error") or {}).get("code")
                    if code == 429 and attempt < MAX_ATTEMPTS - 1:
                        time.sleep(BACKOFF_BASE_SECONDS * (2 ** attempt))
                        continue
                    return None
                return body.get("result") if isinstance(body, dict) else None
            except urllib.error.HTTPError as e:
                last_error = e
                if e.code in (429, 500, 502, 503, 504) and attempt < MAX_ATTEMPTS - 1:
                    delay = BACKOFF_BASE_SECONDS * (2 ** attempt)
                    retry_after = e.headers.get("Retry-After") if e.headers else None
                    if retry_after:
                        try:
                            delay = float(retry_after)
                        except ValueError:
                            pass
                    time.sleep(delay)
                    continue
                self._last_elapsed_ms = int((time.perf_counter() - t0) * 1000)
                return None
            except (urllib.error.URLError, TimeoutError, OSError) as e:
                last_error = e
                if attempt < MAX_ATTEMPTS - 1:
                    time.sleep(BACKOFF_BASE_SECONDS * (2 ** attempt))
                    continue
                self._last_elapsed_ms = int((time.perf_counter() - t0) * 1000)
                return None
        self._last_elapsed_ms = int((time.perf_counter() - t0) * 1000)
        return None

    def get_account_info(self, mint: str) -> tuple[dict, dict]:
        """getAccountInfo (jsonParsed) for a mint.

        Returns (result, citation). On success result carries
        ``decimals``, ``mint_authority`` (address or None = revoked),
        ``freeze_authority``, ``program`` ("spl-token" | "token-2022" |
        "unknown") and ``available: True``. On rate-limit/transport
        failure the authorities are "unknown" and ``available`` is
        False — the memo must render "unknown", never invent.
        """
        result = self._post("getAccountInfo",
                            [mint, {"encoding": "jsonParsed"}])
        if not isinstance(result, dict):
            return ({
                "mint": mint,
                "decimals": None,
                "mint_authority": "unknown",
                "freeze_authority": "unknown",
                "program": "unknown",
                "available": False,
                "reason": "solana RPC unavailable (rate-limited or unreachable)",
            }, _citation("getAccountInfo", "result.value.data.parsed.info",
                         available=False, elapsed_ms=self._last_elapsed_ms))
        value = result.get("value") or {}
        owner = value.get("owner")
        program = ("token-2022" if owner == TOKEN_2022_PROGRAM else
                   "spl-token" if owner == SPL_TOKEN_PROGRAM else "unknown")
        info = {}
        try:
            info = value["data"]["parsed"]["info"]
        except (KeyError, TypeError):
            info = {}
        return ({
            "mint": mint,
            "decimals": info.get("decimals"),
            "mint_authority": info.get("mintAuthority"),
            "freeze_authority": info.get("freezeAuthority"),
            "program": program,
            "owner": owner,
            "available": True,
        }, _citation("getAccountInfo", "result.value.data.parsed.info",
                     available=True, elapsed_ms=self._last_elapsed_ms))

    def get_token_largest_accounts(self, mint: str) -> tuple[dict, dict]:
        """getTokenLargestAccounts — best-effort holder cross-check.

        The public endpoint 429s after ~2 calls (verified live), so
        this is best-effort only: on rate-limit it returns
        ``{"accounts": [], "available": False}`` and the memo must fall
        back to CoinGecko top_holders. Never raises.
        """
        result = self._post("getTokenLargestAccounts", [mint])
        if not isinstance(result, dict):
            return ({
                "mint": mint,
                "accounts": [],
                "available": False,
                "reason": "solana RPC unavailable (rate-limited or unreachable)",
            }, _citation("getTokenLargestAccounts", "result.value",
                         available=False, elapsed_ms=self._last_elapsed_ms))
        accounts = result.get("value") or []
        return ({
            "mint": mint,
            "accounts": accounts,
            "available": True,
        }, _citation("getTokenLargestAccounts", "result.value",
                     available=True, elapsed_ms=self._last_elapsed_ms))

    # -- compatibility aliases (scaffold stub names) --------------------

    def get_mint_authorities(self, *, mint: str, rpc_url: str | None = None):
        """Alias of get_account_info (scaffold stub name)."""
        if rpc_url is not None and rpc_url != self.rpc_url:
            return SolanaRpcClient(rpc_url=rpc_url).get_account_info(mint)
        return self.get_account_info(mint)

    def get_largest_holders(self, *, mint: str, rpc_url: str | None = None):
        """Alias of get_token_largest_accounts (scaffold stub name)."""
        if rpc_url is not None and rpc_url != self.rpc_url:
            return SolanaRpcClient(rpc_url=rpc_url).get_token_largest_accounts(mint)
        return self.get_token_largest_accounts(mint)


def get_account_info(mint: str, rpc_url: str | None = None) -> tuple[dict, dict]:
    """Module-level convenience: getAccountInfo for a mint."""
    return SolanaRpcClient(rpc_url=rpc_url).get_account_info(mint)


def get_token_largest_accounts(mint: str,
                               rpc_url: str | None = None) -> tuple[dict, dict]:
    """Module-level convenience: getTokenLargestAccounts (best-effort)."""
    return SolanaRpcClient(rpc_url=rpc_url).get_token_largest_accounts(mint)
