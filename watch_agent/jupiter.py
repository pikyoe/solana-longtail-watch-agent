"""Jupiter Quote API — the execution gate (memo §7).

Design.md role: memo §7 + Architecture — ``jupiter.py``.
Buy AND sell quotes at $100 / $500 / $2,000; spot-vs-quote gap per
size and side. If sell slippage is far worse than buy slippage at the
same size, flag "Exit Trap Detected" — the flag can force
CAUTION/BLOCK regardless of the 0–100 score.

ENDPOINT SUBSTITUTION (verified live 2026-12-09, see
research/endpoint-verification-20261209.md):
  - ``https://quote-api.jup.ag/v6/quote`` is UNREACHABLE from this VM:
    TLS handshake completes, then "Empty reply from server" (verified
    with both urllib and ``curl -v`` — not a 4xx/5xx, not auth).
  - ``https://lite-api.jup.ag/swap/v1/quote`` WORKS and returns the
    same response shape (``inAmount`` / ``outAmount`` /
    ``priceImpactPct`` / ``routePlan``). ``api.jup.ag/swap/v1/quote``
    was also verified working.
  - This module therefore uses the lite-api v1 endpoint. Re-check v6
    from the cloud VM / judge environment before demo day — the v6
    failure may be egress-specific. (Also noted in README.md.)

No key needed. A single quote failure never fails the whole gate —
it is recorded as an ``{"error": ...}`` entry for that size/side.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from .cache import Cache, cache as _default_cache
from .snapshots import write_snapshot

# v6 is dead from this VM (empty reply after TLS handshake, verified
# live 2026-12-09); v1 on lite-api works with the same response shape.
QUOTE_URL = "https://lite-api.jup.ag/swap/v1/quote"
QUOTE_URL_V6 = "https://quote-api.jup.ag/v6/quote"  # kept for reference only

# Memo §7 quote sizes (USD).
QUOTE_SIZES_USD = (100, 500, 2000)

WSOL = "So11111111111111111111111111111111111111112"
LAMPORTS_PER_SOL = 1_000_000_000
DEFAULT_SLIPPAGE_BPS = 100

TIMEOUT_SECONDS = 30
MAX_RETRIES = 1
RETRY_DELAY_SECONDS = 1.0

_USER_AGENT = "solana-longtail-watch-agent/0.1.0"


class JupiterError(Exception):
    """Raised when a single quote fetch fails after its retry."""


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _to_float(value):
    """Coerce a price that may arrive as a string (CoinGecko onchain
    ``price_usd`` is a string) to float; None stays None."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _fetch_quote(input_mint: str, output_mint: str, amount: int,
                 slippage_bps: int = DEFAULT_SLIPPAGE_BPS) -> tuple[dict, float]:
    """One raw quote GET with a single retry on 5xx/timeout.

    Returns (parsed_body, elapsed_ms) — the fetch latency is carried
    on the parsed quote so the memo citation can show it.
    """
    url = (f"{QUOTE_URL}?inputMint={input_mint}&outputMint={output_mint}"
           f"&amount={amount}&slippageBps={slippage_bps}")
    t0 = time.perf_counter()
    last_error: Exception | None = None
    for attempt in range(MAX_RETRIES + 1):
        req = urllib.request.Request(url, headers={"User-Agent": _USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if not isinstance(body, dict) or "outAmount" not in body:
                    raise JupiterError(
                        f"Jupiter quote returned unexpected shape "
                        f"({input_mint[:8]}->{output_mint[:8]} amount={amount})")
                return body, (time.perf_counter() - t0) * 1000
        except urllib.error.HTTPError as e:
            last_error = e
            if e.code in (429, 500, 502, 503, 504) and attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY_SECONDS)
                continue
            raise JupiterError(
                f"Jupiter quote failed: HTTP {e.code} "
                f"({input_mint[:8]}->{output_mint[:8]} amount={amount})"
            ) from None
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_error = e
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY_SECONDS)
                continue
            raise JupiterError(
                f"Jupiter quote failed: {type(e).__name__} "
                f"({input_mint[:8]}->{output_mint[:8]} amount={amount})"
            ) from None
    raise JupiterError(f"Jupiter quote failed: {last_error}") from None


def _parse_quote(raw: dict, *, side: str, size_usd: float,
                 elapsed_ms: float | None = None) -> dict:
    """Normalise one raw quote to the gate's per-size record."""
    route = []
    for step in raw.get("routePlan") or []:
        label = (step.get("swapInfo") or {}).get("label")
        if label:
            route.append(label)
    out = {
        "side": side,
        "size_usd": size_usd,
        "inAmount": int(raw["inAmount"]),
        "outAmount": int(raw["outAmount"]),
        "priceImpactPct": float(raw.get("priceImpactPct") or 0.0),
        "route": route,
        "fetched_at": _utcnow_iso(),
        "source": "jupiter",
    }
    if elapsed_ms is not None:
        out["elapsed_ms"] = int(elapsed_ms)
    return out


def quote(*, mint: str, size_usd: float, side: str,
          token_price_usd: float | None = None,
          sol_price_usd: float | None = None,
          decimals: int | None = None,
          slippage_bps: int = DEFAULT_SLIPPAGE_BPS,
          cg=None, rpc=None) -> dict:
    """Fetch one Jupiter quote for ``mint``.

    ``side`` is "buy" (WSOL -> token) or "sell" (token -> WSOL).
    Prices/decimals may be passed in; otherwise they are fetched once
    via the CoinGecko client (token price + decimals from token_data,
    SOL price from simple/price) with the RPC as a decimals fallback.
    Returns the parsed quote record (inAmount/outAmount/
    priceImpactPct/route). Raises JupiterError on failure.
    """
    if side not in ("buy", "sell"):
        raise ValueError(f"side must be 'buy' or 'sell', got {side!r}")
    # CoinGecko onchain price_usd arrives as a string — coerce.
    token_price_usd = _to_float(token_price_usd)
    sol_price_usd = _to_float(sol_price_usd)
    if token_price_usd is None or sol_price_usd is None or (
            side == "sell" and decimals is None):
        if cg is None:
            from .coingecko import CoinGeckoClient
            cg = CoinGeckoClient()
        if sol_price_usd is None:
            body, _ = cg.simple_price("solana", "usd")
            sol_price_usd = (body.get("solana") or {}).get("usd")
        if token_price_usd is None or decimals is None:
            body, _ = cg.token_data(mint)
            attrs = ((body.get("data") or {}).get("attributes") or {})
            if token_price_usd is None:
                token_price_usd = attrs.get("price_usd")
            if decimals is None:
                decimals = attrs.get("decimals")
        if decimals is None and side == "sell":
            if rpc is None:
                from .solana_rpc import SolanaRpcClient
                rpc = SolanaRpcClient()
            info, _ = rpc.get_account_info(mint)
            decimals = info.get("decimals")
    # Prices fetched above may be strings (CoinGecko onchain
    # price_usd is a string) — coerce again after the fetch.
    token_price_usd = _to_float(token_price_usd)
    sol_price_usd = _to_float(sol_price_usd)
    if not sol_price_usd or not token_price_usd:
        raise JupiterError(
            f"cannot size {side} quote for {mint[:8]}: missing price "
            f"(sol=${sol_price_usd}, token=${token_price_usd})")
    if side == "buy":
        amount = int(size_usd / sol_price_usd * LAMPORTS_PER_SOL)
        raw, elapsed_ms = _fetch_quote(WSOL, mint, amount, slippage_bps)
    else:
        if decimals is None:
            raise JupiterError(
                f"cannot size sell quote for {mint[:8]}: token decimals unknown")
        amount = int(size_usd / token_price_usd * (10 ** int(decimals)))
        raw, elapsed_ms = _fetch_quote(mint, WSOL, amount, slippage_bps)
    return _parse_quote(raw, side=side, size_usd=size_usd, elapsed_ms=elapsed_ms)


def exit_trap_check(buy_quotes: dict, sell_quotes: dict, *,
                    ratio: float = 5.0,
                    min_sell_impact_pct: float = 1.0) -> bool:
    """True when sell slippage is far worse than buy at the same size.

    ``buy_quotes`` / ``sell_quotes`` map size (USD) -> parsed quote
    record (``priceImpactPct``). A size is trapped when its sell
    impact is at least ``min_sell_impact_pct`` AND at least ``ratio``
    times the buy impact at the same size (buy impact floored at
    0.01% so a ~0% buy does not divide by zero). Returns True if ANY
    size is trapped. Defaults come from config.json ``jupiter``.
    """
    for size, sell in (sell_quotes or {}).items():
        buy = (buy_quotes or {}).get(size)
        if not isinstance(sell, dict) or "priceImpactPct" not in sell:
            continue
        if not isinstance(buy, dict) or "priceImpactPct" not in buy:
            continue
        sell_pct = float(sell["priceImpactPct"])
        buy_pct = max(float(buy["priceImpactPct"]), 0.01)
        if sell_pct >= min_sell_impact_pct and sell_pct >= ratio * buy_pct:
            return True
    return False


def exit_trap_sizes(buy_quotes: dict, sell_quotes: dict, *,
                    ratio: float = 5.0,
                    min_sell_impact_pct: float = 1.0) -> list:
    """Sizes (USD) where the Exit Trap condition fires (see above)."""
    trapped = []
    for size, sell in (sell_quotes or {}).items():
        buy = (buy_quotes or {}).get(size)
        if not isinstance(sell, dict) or "priceImpactPct" not in sell:
            continue
        if not isinstance(buy, dict) or "priceImpactPct" not in buy:
            continue
        sell_pct = float(sell["priceImpactPct"])
        buy_pct = max(float(buy["priceImpactPct"]), 0.01)
        if sell_pct >= min_sell_impact_pct and sell_pct >= ratio * buy_pct:
            trapped.append(size)
    return trapped


def quote_gate(mint: str, sizes: tuple | list = QUOTE_SIZES_USD, *,
               cg=None, rpc=None, config: dict | None = None,
               cache: Cache | None = None,
               snapshot_dir: str | Path | None = None) -> dict:
    """Buy AND sell quotes per size + the Exit Trap flag.

    Returns {"mint", "sizes": {usd: {"buy": quote|{"error"}, "sell":
    quote|{"error"}, "exit_trap": bool}}, "exit_trap": bool,
    "exit_trap_sizes": [...], "fetched_at", "source": "jupiter",
    "elapsed_ms": total gate latency (all six quotes)}.
    Thresholds come from config.json ``jupiter`` (exit_trap_ratio,
    exit_trap_min_sell_impact_pct, slippage_bps); defaults 5.0 / 1.0% /
    100 bps. A failed quote for one size/side is recorded, never fatal.
    """
    gate_t0 = time.perf_counter()
    if config is None:
        try:
            from . import load_config
            config = load_config()
        except Exception:
            config = {}
    jcfg = (config or {}).get("jupiter") or {}
    ratio = float(jcfg.get("exit_trap_ratio", 5.0))
    min_sell = float(jcfg.get("exit_trap_min_sell_impact_pct", 1.0))
    slippage_bps = int(jcfg.get("slippage_bps", DEFAULT_SLIPPAGE_BPS))

    if cg is None:
        from .coingecko import CoinGeckoClient
        cg = CoinGeckoClient()
    body, _ = cg.simple_price("solana", "usd")
    sol_price = _to_float((body.get("solana") or {}).get("usd"))
    data_body, _ = cg.token_data(mint)
    attrs = ((data_body.get("data") or {}).get("attributes") or {})
    token_price = _to_float(attrs.get("price_usd"))
    decimals = attrs.get("decimals")
    if decimals is None:
        if rpc is None:
            from .solana_rpc import SolanaRpcClient
            rpc = SolanaRpcClient()
        info, _ = rpc.get_account_info(mint)
        decimals = info.get("decimals")

    sizes_out: dict = {}
    buy_quotes: dict = {}
    sell_quotes: dict = {}
    for size in sizes:
        size = float(size)
        try:
            bq = quote(mint=mint, size_usd=size, side="buy",
                       token_price_usd=token_price, sol_price_usd=sol_price,
                       decimals=decimals, slippage_bps=slippage_bps)
            buy_quotes[size] = bq
        except JupiterError as e:
            bq = {"error": str(e), "side": "buy", "size_usd": size}
        try:
            sq = quote(mint=mint, size_usd=size, side="sell",
                       token_price_usd=token_price, sol_price_usd=sol_price,
                       decimals=decimals, slippage_bps=slippage_bps,
                       cg=cg, rpc=rpc)
            sell_quotes[size] = sq
        except JupiterError as e:
            sq = {"error": str(e), "side": "sell", "size_usd": size}
        sizes_out[size] = {"buy": bq, "sell": sq}
    trapped = exit_trap_sizes(buy_quotes, sell_quotes,
                              ratio=ratio, min_sell_impact_pct=min_sell)

    result = {
        "mint": mint,
        "sizes": sizes_out,
        "exit_trap": bool(trapped),
        "exit_trap_sizes": trapped,
        "thresholds": {"exit_trap_ratio": ratio,
                       "exit_trap_min_sell_impact_pct": min_sell},
        "fetched_at": _utcnow_iso(),
        "source": "jupiter",
        "elapsed_ms": int((time.perf_counter() - gate_t0) * 1000),
    }
    # Cache + snapshot the gate result (raw quotes carry no keys).
    c = cache if cache is not None else _default_cache
    c.set(f"jupiter:gate:{mint}", result, live=True)
    try:
        base = (Path(snapshot_dir) if snapshot_dir is not None
                else Path(__file__).resolve().parent.parent / "memos")
        write_snapshot(mint, {"endpoint": QUOTE_URL, "body": result},
                       base_dir=base)
    except Exception:
        pass
    return result
