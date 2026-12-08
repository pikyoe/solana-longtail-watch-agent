"""Memo builder — figures from API/RPC JSON only, never from a model.

Design.md role: Memo structure (§0–§10) + Architecture — ``memo.py``.
Verdict-first (PASS / CAUTION / BLOCK), one cited sentence per
reason; sections: identity, price & liquidity, security flags,
holders, volatility & drawdown, comparables, Jupiter execution gate
(§7, Exit Trap), risk score 0–100 with inline rubric footnote,
data gaps ("unknown", never invented), citations[] array with
``source`` field (``coingecko`` | ``solana_rpc`` — Jupiter quotes
carry ``source: "jupiter"``, honestly labelled since they are
neither), and a snapshot reference (see snapshots.py).

Grounding rules (non-negotiable): figures only from API/RPC JSON;
every figure carries a citation {endpoint, field, fetched_at,
source}; "unknown" where data is missing — a failed client call
renders its section "unknown" with the reason and NEVER fabricates
a figure or crashes the memo.

Live-data quirks handled (verified 2026-12-09, see
research/endpoint-verification-20261209.md and
research/client-smoke-20261209.md):
  - OHLCV rows arrive NEWEST-FIRST (rows[0] is today) — sorted
    explicitly by timestamp before any stat is computed.
  - All onchain ``price_usd`` values arrive as STRINGS — coerced to
    float via Decimal before any arithmetic.
  - ``total_reserve_in_usd`` is a 100+ digit decimal string — the
    client parses it via Decimal; this module still coerces defensively.
  - ``market_cap_usd`` can be null (fresh tokens) — kept as None.
  - ``is_honeypot`` is "unknown" even for BONK — rendered unknown,
    never "safe".
  - Fresh tokens may have 1 OHLCV row — volatility stats then report
    "insufficient history", not a zero.
  - Solana public RPC ``getTokenLargestAccounts`` 429s after ~2 calls
    and takes ~23–35s to fail — it is NOT called on the memo path.
    CoinGecko ``top_holders`` is the primary holder source; the RPC
    is used only for the authority / Token-2022 cross-check
    (``getAccountInfo``), which is fast.
"""

from __future__ import annotations

import math
import os
import statistics
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .risk import factor_scores, format_ratio, score as risk_score, verdict_for
from .snapshots import snapshot_path, write_snapshot

WSOL_MINT = "So11111111111111111111111111111111111111112"
BONK_MINT = "DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263"

TEMPLATE_SUMMARY_LABEL = "template summary — LLM unavailable"


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _to_float(value):
    """Coerce a figure that may arrive as a string (all onchain
    ``price_usd`` values do) to float; None stays None, unparseable
    stays None — never raises."""
    if value is None:
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        try:
            return float(Decimal(value.strip()))
        except (InvalidOperation, ValueError, AttributeError):
            return None
    return None


def _attrs(body):
    """``data.attributes`` of a CoinGecko onchain response ({} if missing)."""
    if not isinstance(body, dict):
        return {}
    return ((body.get("data") or {}).get("attributes") or {})


def _err_citation(endpoint: str, field: str, source: str, reason: str) -> dict:
    return {
        "endpoint": endpoint,
        "field": field,
        "fetched_at": _utcnow_iso(),
        "source": source,
        "live": False,
        "error": reason,
    }


def _safe(fn, endpoint: str, field: str, source: str):
    """Run one client call; on failure return (None, error citation,
    reason) — a failed call never raises out of the memo build."""
    try:
        body, cit = fn()
        if isinstance(cit, dict):
            return body, cit, None
        return body, _err_citation(endpoint, field, source, "no citation returned"), None
    except Exception as exc:  # noqa: BLE001 - every failure mode must be caught
        return None, _err_citation(endpoint, field, source, f"{type(exc).__name__}: {exc}"), str(exc)


# ---------------------------------------------------------------------------
# OHLCV stats (rows are newest-first on the wire — sort explicitly)
# ---------------------------------------------------------------------------

def ohlcv_stats(rows):
    """Stats over OHLCV rows ``[ts, open, high, low, close, volume]``.

    Returns dict with n_rows, closes sorted oldest->newest,
    period_return_pct, max_drawdown_pct, mean_daily_return_pct,
    daily_vol_pct (std of daily returns), change_7d_pct,
    change_30d_pct. With < 2 rows the window stats are None and
    ``insufficient_history`` is True — never a zero.
    """
    rows = [r for r in (rows or []) if isinstance(r, (list, tuple)) and len(r) >= 5]
    rows = sorted(rows, key=lambda r: r[0])
    closes = [_to_float(r[4]) for r in rows]
    closes = [c for c in closes if c is not None]
    n = len(closes)
    out = {
        "n_rows": n,
        "insufficient_history": n < 2,
        # Daily closes oldest->newest [[unix_ts, close_usd], ...] — the
        # §2 price chart is drawn from these (server-side SVG); kept in
        # the memo so the chart is reproducible from the snapshot.
        "closes": [[int(r[0]), _to_float(r[4])] for r in rows
                   if _to_float(r[4]) is not None],
        "first_close": closes[0] if n else None,
        "last_close": closes[-1] if n else None,
        "period_return_pct": None,
        "max_drawdown_pct": None,
        "mean_daily_return_pct": None,
        "daily_vol_pct": None,
        "change_7d_pct": None,
        "change_30d_pct": None,
    }
    if n < 2:
        return out
    if closes[0]:
        out["period_return_pct"] = (closes[-1] - closes[0]) / closes[0] * 100.0
    peak = closes[0]
    worst_dd = 0.0
    for c in closes:
        peak = max(peak, c)
        if peak:
            worst_dd = max(worst_dd, (peak - c) / peak * 100.0)
    out["max_drawdown_pct"] = worst_dd
    rets = [(closes[i] - closes[i - 1]) / closes[i - 1] * 100.0
            for i in range(1, n) if closes[i - 1]]
    if rets:
        out["mean_daily_return_pct"] = statistics.fmean(rets)
        out["daily_vol_pct"] = statistics.stdev(rets) if len(rets) >= 2 else 0.0
    if n >= 8 and closes[-8]:
        out["change_7d_pct"] = (closes[-1] - closes[-8]) / closes[-8] * 100.0
    if n >= 30 and closes[0]:
        out["change_30d_pct"] = (closes[-1] - closes[0]) / closes[0] * 100.0
    return out


def correlation_vs_sol(token_rows, sol_rows):
    """Pearson correlation of daily returns vs SOL (WSOL OHLCV).

    Aligns by calendar day; needs >= 3 overlapping return pairs,
    else returns {"value": None, "n_pairs": 0, "note": ...}.
    """
    def closes_by_day(rows):
        rows = [r for r in (rows or []) if isinstance(r, (list, tuple)) and len(r) >= 5]
        rows = sorted(rows, key=lambda r: r[0])
        out = {}
        for r in rows:
            c = _to_float(r[4])
            if c is not None:
                out[int(r[0]) // 86400] = c
        return out

    tok = closes_by_day(token_rows)
    sol = closes_by_day(sol_rows)
    days = sorted(set(tok) & set(sol))
    pairs = []
    for a, b in zip(days, days[1:]):
        if b - a == 1 and tok[a] and sol[a]:
            pairs.append(((tok[b] - tok[a]) / tok[a], (sol[b] - sol[a]) / sol[a]))
    if len(pairs) < 3:
        return {"value": None, "n_pairs": len(pairs),
                "note": f"only {len(pairs)} overlapping daily-return pairs — insufficient history for a correlation"}
    xs = [p[0] for p in pairs]
    ys = [p[1] for p in pairs]
    mx, my = statistics.fmean(xs), statistics.fmean(ys)
    num = sum((x - mx) * (y - my) for x, y in pairs)
    den = math.sqrt(sum((x - mx) ** 2 for x in xs) * sum((y - my) ** 2 for y in ys))
    if den == 0:
        return {"value": None, "n_pairs": len(pairs),
                "note": "no variance in overlapping returns — correlation undefined"}
    return {"value": num / den, "n_pairs": len(pairs),
            "note": f"Pearson r over {len(pairs)} overlapping daily returns"}


# ---------------------------------------------------------------------------
# Fetch (parallel where independent)
# ---------------------------------------------------------------------------

def _fetch_all(mint, *, cg, rpc, config, data=None):
    """Fetch every source the memo needs. ``data`` (optional, for
    tests) maps section name -> (body, citation) or body; missing
    sections are fetched live. Returns {name: (body, citation, error)}.
    """
    entries = {}

    def _norm(name, value):
        if value is None:
            return None
        if isinstance(value, tuple) and len(value) == 2:
            return (value[0], value[1], None)
        if isinstance(value, tuple) and len(value) == 3:
            return value
        return value, {"endpoint": "provided", "field": name,
                       "fetched_at": _utcnow_iso(), "source": "coingecko"}, None

    if data:
        for name, value in data.items():
            entries[name] = _norm(name, value)

    def need(name):
        return name not in entries

    tasks = {}
    with ThreadPoolExecutor(max_workers=8) as pool:
        if need("info"):
            tasks["info"] = pool.submit(
                _safe, lambda: cg.token_info(mint),
                f"/onchain/networks/solana/tokens/{mint}/info", "data.attributes", "coingecko")
        if need("data"):
            tasks["data"] = pool.submit(
                _safe, lambda: cg.token_data(mint),
                f"/onchain/networks/solana/tokens/{mint}?include=top_pools", "data.attributes", "coingecko")
        if need("ohlcv"):
            tasks["ohlcv"] = pool.submit(
                _safe, lambda: cg.token_ohlcv_day(mint, limit=30),
                f"/onchain/networks/solana/tokens/{mint}/ohlcv/day", "data.attributes.ohlcv_list", "coingecko")
        if need("holders"):
            tasks["holders"] = pool.submit(
                _safe, lambda: cg.top_holders(mint),
                f"/onchain/networks/solana/tokens/{mint}/top_holders", "data.attributes.holders", "coingecko")
        if need("trades"):
            tasks["trades"] = pool.submit(
                _safe, lambda: cg.token_trades(mint),
                f"/onchain/networks/solana/tokens/{mint}/trades", "data", "coingecko")
        if need("rpc"):
            tasks["rpc"] = pool.submit(
                _safe, lambda: rpc.get_account_info(mint),
                "solana-rpc/getAccountInfo", "result.value.data.parsed.info", "solana_rpc")
        if need("sol_ohlcv"):
            tasks["sol_ohlcv"] = pool.submit(
                _safe, lambda: cg.token_ohlcv_day(WSOL_MINT, limit=30),
                f"/onchain/networks/solana/tokens/{WSOL_MINT}/ohlcv/day", "data.attributes.ohlcv_list", "coingecko")
        if need("gate"):
            from .jupiter import quote_gate

            def _gate_call():
                gate = quote_gate(mint, cg=cg, rpc=rpc, config=config)
                return gate, {"endpoint": "https://lite-api.jup.ag/swap/v1/quote",
                              "field": "priceImpactPct",
                              "fetched_at": gate.get("fetched_at"),
                              "elapsed_ms": gate.get("elapsed_ms"),
                              "source": "jupiter"}

            tasks["gate"] = pool.submit(
                _safe, _gate_call,
                "https://lite-api.jup.ag/swap/v1/quote", "priceImpactPct", "jupiter")
        for name, fut in tasks.items():
            entries[name] = fut.result()

    # Comparables (phase 2 — small, parallel; each failure is per-peer).
    comparables = (config or {}).get("comparables") or []
    comp_entries = {}
    if data and "comparables" in data:
        comp_entries = data["comparables"]
    else:
        def _fetch_peer(peer):
            body, cit, err = _safe(
                lambda: cg.token_data(peer["mint"]),
                f"/onchain/networks/solana/tokens/{peer['mint']}?include=top_pools",
                "data.attributes", "coingecko")
            return peer, body, cit, err

        with ThreadPoolExecutor(max_workers=5) as pool:
            futs = {pool.submit(_fetch_peer, p): p for p in comparables}
            for fut in futs:
                peer, body, cit, err = fut.result()
                comp_entries[peer["symbol"]] = (peer, body, cit, err)
    entries["comparables"] = comp_entries
    return entries


# ---------------------------------------------------------------------------
# Memo assembly
# ---------------------------------------------------------------------------

def _fmt_usd(value):
    if value is None:
        return "unknown"
    if abs(value) >= 1_000_000:
        return f"${value:,.0f}"
    if abs(value) >= 1:
        return f"${value:,.2f}"
    return f"${value:.8g}"


def _fmt_pct(value):
    return "unknown" if value is None else f"{value:.2f}%"


def build_memo(mint=None, *, data=None, cg=None, rpc=None, config=None,
               snapshot_dir=None, fetch_comparables=True,
               use_llm: bool | None = None):
    """Build the diligence memo dict for one Solana mint (§0–§10).

    Fetches live via the implemented clients (CoinGecko, Jupiter,
    Solana RPC) in parallel; a failed call renders its section
    "unknown" with the reason and never fabricates a figure. Pass
    ``data`` (section -> (body, citation)) to build from supplied
    JSON instead of the network (tests / demo replays).

    ``use_llm``: optional Layer-2 narrative (design.md "Where is the
    AI?"). None (default) = attempt the LLM only when APINEX_API_KEY
    is configured; True/False force on/off. The LLM writes prose
    only — never a figure, verdict, or score — and any failure falls
    back to the template summary, labelled. The memo builds fully
    without it.
    """
    if mint is None:
        if data and isinstance(data, dict) and data.get("mint"):
            mint = data["mint"]
        else:
            raise ValueError("build_memo requires a mint address")
    if config is None:
        try:
            from . import load_config
            config = load_config()
        except Exception:
            config = {}
    if cg is None or rpc is None:
        if data is None:
            from .coingecko import CoinGeckoClient
            from .solana_rpc import SolanaRpcClient
            cg = cg or CoinGeckoClient()
            rpc = rpc or SolanaRpcClient()

    fetched = _fetch_all(mint, cg=cg, rpc=rpc, config=config if fetch_comparables else {**config, "comparables": []}, data=data)
    citations = []
    seen_cit = set()

    def _cit(cit):
        if isinstance(cit, dict):
            key = (cit.get("endpoint"), cit.get("field"), cit.get("fetched_at"))
            if key not in seen_cit:
                seen_cit.add(key)
                citations.append(cit)
        return cit

    def _entry(name):
        body, cit, err = fetched.get(name, (None, None, "not fetched"))
        _cit(cit)
        return body, cit, err

    gaps = []

    def _gap(section, field, reason):
        gaps.append({"section": section, "field": field, "reason": reason})

    built_at = _utcnow_iso()

    # -- §1 identity + §2 price & liquidity -------------------------------
    info_body, info_cit, info_err = _entry("info")
    data_body, data_cit, data_err = _entry("data")
    info = _attrs(info_body)
    dattrs = _attrs(data_body)
    name = info.get("name") or dattrs.get("name")
    symbol = info.get("symbol") or dattrs.get("symbol")
    if info_err:
        _gap("identity", "name/symbol/gt_score", f"token_info failed: {info_err}")
    if data_err:
        _gap("price_liquidity", "price/fdv/reserve", f"token_data failed: {data_err}")

    price = _to_float(dattrs.get("price_usd"))
    fdv = _to_float(dattrs.get("fdv_usd"))
    mcap = _to_float(dattrs.get("market_cap_usd"))
    reserve = _to_float(dattrs.get("total_reserve_in_usd"))
    vol24h = _to_float((dattrs.get("volume_usd") or {}).get("h24"))
    if mcap is None and not data_err:
        _gap("price_liquidity", "market_cap_usd", "market_cap_usd is null in the API response (fresh token)")

    # Both primary sources failed: nothing is known about this token —
    # not even that it exists. Returning an all-unknown memo would
    # score a neutral 50/100 (CAUTION) out of pure ignorance, which is
    # a fabricated assessment (live: /memo/not-a-mint rendered a full
    # CAUTION memo for a mint CoinGecko 404s on every endpoint). Fail
    # loudly instead — the CLI exits 1, the web route returns 503, the
    # scout records "memo build failed" — per the app.py contract
    # ("a build failure is a 503, not a fabricated memo"). One source
    # succeeding is enough to proceed: the token is then known to
    # exist and the memo says what is unknown about it.
    if info_err and data_err:
        if "404" in info_err or "404" in data_err:
            raise ValueError(
                f"token {mint} not found on CoinGecko "
                f"(HTTP 404 on token_info/token_data)")
        raise ValueError(
            f"CoinGecko token_info and token_data both failed: "
            f"info: {info_err}; data: {data_err}")

    top_pools = []
    for inc in (data_body.get("included") or []) if isinstance(data_body, dict) else []:
        pa = (inc.get("attributes") or {})
        top_pools.append({
            "address": pa.get("address"),
            "name": pa.get("name"),
            "dex": ((inc.get("relationships") or {}).get("dex") or {}).get("data", {}).get("id"),
            "reserve_usd": _to_float(pa.get("reserve_in_usd")),
            "volume_24h_usd": _to_float((pa.get("volume_usd") or {}).get("h24")),
            "price_change_24h_pct": _to_float((pa.get("price_change_percentage") or {}).get("h24")),
            "pool_created_at": pa.get("pool_created_at"),
        })
    price_change_24h = top_pools[0]["price_change_24h_pct"] if top_pools else None

    identity = {
        "name": name, "symbol": symbol, "mint": mint, "chain": "Solana",
        "coingecko_coin_id": info.get("coingecko_coin_id"),
        "decimals": dattrs.get("decimals") if dattrs.get("decimals") is not None else info.get("decimals"),
        "categories": info.get("categories"),
        "top_pool_created_at": top_pools[0]["pool_created_at"] if top_pools else None,
        "launchpad_or_graduation": None,  # not in any fetched payload — unknown, never guessed
        "developer_address": info.get("developer_address"),
        "status": "unknown" if info_err else "ok",
        "reason": info_err,
        "citations": [c for c in (info_cit, data_cit) if isinstance(c, dict)],
    }
    if identity["launchpad_or_graduation"] is None:
        _gap("identity", "launchpad/graduation", "no launchpad or graduation field in token_info / top_pools")

    price_liquidity = {
        "price_usd": price, "price_change_24h_pct": price_change_24h,
        "fdv_usd": fdv, "market_cap_usd": mcap,
        "total_reserve_usd": reserve, "volume_24h_usd": vol24h,
        "volume_reserve_ratio": (vol24h / reserve) if (vol24h is not None and reserve) else None,
        # Display form only — the raw ratio is kept exact above. When the
        # reserve rounds to ~$0 the raw ratio explodes (401bn x live) and
        # must never be printed as-is.
        "volume_reserve_ratio_display": format_ratio(
            (vol24h / reserve) if (vol24h is not None and reserve) else None),
        "top_pools": top_pools,
        "status": "unknown" if data_err else "ok",
        "reason": data_err,
        "citations": [c for c in (data_cit,) if isinstance(c, dict)],
    }

    # -- §3 security flags --------------------------------------------------
    def _revoked(value):
        # CoinGecko: "no" = revoked; an address = still live.
        # RPC: None = revoked; an address = still live.
        if value is None:
            return None
        if isinstance(value, str):
            return value.strip().lower() == "no"
        return None

    cg_mint_auth = info.get("mint_authority")
    cg_freeze_auth = info.get("freeze_authority")
    mint_revoked = _revoked(cg_mint_auth) if "mint_authority" in info else None
    freeze_revoked = _revoked(cg_freeze_auth) if "freeze_authority" in info else None
    if "mint_authority" not in info and not info_err:
        _gap("security", "mint_authority", "token_info response carries no mint_authority field")
    if "freeze_authority" not in info and not info_err:
        _gap("security", "freeze_authority", "token_info response carries no freeze_authority field")

    rpc_body, rpc_cit, rpc_err = _entry("rpc")
    rpc_info = rpc_body if isinstance(rpc_body, dict) else {}
    rpc_available = bool(rpc_info.get("available"))
    rpc_mint_revoked = None
    rpc_freeze_revoked = None
    if rpc_available:
        rpc_mint_revoked = rpc_info.get("mint_authority") is None
        rpc_freeze_revoked = rpc_info.get("freeze_authority") is None
    elif not rpc_err:
        _gap("security", "rpc cross-check", rpc_info.get("reason") or "Solana RPC getAccountInfo unavailable")
    program = rpc_info.get("program") if rpc_available else None
    if program is None:
        _gap("security", "token program (SPL vs Token-2022)", "RPC getAccountInfo unavailable or returned no program owner")

    gt_score = _to_float(info.get("gt_score"))
    gt_details = info.get("gt_score_details")
    honeypot = info.get("is_honeypot")
    # "unknown" is a value, not a verdict — never render it as "safe".
    if honeypot not in (True, False) and not info_err:
        _gap("security", "is_honeypot", 'is_honeypot is "unknown" in the API response (even for BONK) — not "safe"')
    dev_hold = _to_float(info.get("developer_holding_percentage"))

    authorities_agree = None
    if mint_revoked is not None and rpc_mint_revoked is not None:
        authorities_agree = (mint_revoked == rpc_mint_revoked and freeze_revoked == rpc_freeze_revoked)

    security = {
        "mint_authority": cg_mint_auth, "mint_revoked": mint_revoked,
        "freeze_authority": cg_freeze_auth, "freeze_revoked": freeze_revoked,
        "rpc_mint_revoked": rpc_mint_revoked, "rpc_freeze_revoked": rpc_freeze_revoked,
        "authorities_agree": authorities_agree,
        "token_program": program,
        "gt_score": gt_score, "gt_score_details": gt_details,
        "is_honeypot": honeypot,
        "developer_holding_percentage": dev_hold,
        "developer_address": info.get("developer_address"),
        "status": "unknown" if info_err else "ok",
        "reason": info_err,
        "citations": [c for c in (info_cit, rpc_cit) if isinstance(c, dict)],
    }

    # -- §4 holders ---------------------------------------------------------
    holders_body, holders_cit, holders_err = _entry("holders")
    holders_attrs = _attrs(holders_body)
    dist = ((info.get("holders") or {}).get("distribution_percentage") or {})
    top10 = _to_float(dist.get("top_10"))
    dist_11_20 = _to_float(dist.get("11_20"))
    dist_21_40 = _to_float(dist.get("21_40"))
    dist_rest = _to_float(dist.get("rest"))
    top40 = None
    if top10 is not None and dist_11_20 is not None and dist_21_40 is not None:
        top40 = top10 + dist_11_20 + dist_21_40
    # Distribution buckets are shares of supply: each must be in [0, 100]
    # and the four must sum to ~100. CoinGecko has returned corrupt values
    # live (2026-12-08 21:30 UTC, ACR: top_10 1416.93%, rest -1347.25%,
    # LP top holder 1242.16% / $4.35bn on a ~$65k FDV token). An impossible
    # share must never be printed as fact — the whole block becomes
    # unknown and the holder factor falls back to neutral 50.
    _dist_values = [top10, dist_11_20, dist_21_40, dist_rest]
    _dist_valid = (
        all(v is not None for v in _dist_values)
        and all(0 <= v <= 100 for v in _dist_values)
        and 99 <= sum(_dist_values) <= 101
    )
    _dist_invalid = any(v is not None for v in _dist_values) and not _dist_valid
    if _dist_invalid and not info_err:
        _gap("holders", "distribution_percentage",
             "distribution percentages are inconsistent "
             f"(top-10 {top10}%, 11–20 {dist_11_20}%, 21–40 {dist_21_40}%, "
             f"rest {dist_rest}% — sum "
             f"{sum(v for v in _dist_values if v is not None):.2f}%) — treated as unknown")
    if not _dist_valid:
        top10 = dist_11_20 = dist_21_40 = dist_rest = top40 = None
    holder_count = ((info.get("holders") or {}).get("count"))
    top_list = []
    for h in (holders_attrs.get("holders") or []):
        top_list.append({
            "address": h.get("address"), "label": h.get("label"),
            "percentage": _to_float(h.get("percentage")),
            "value_usd": _to_float(h.get("value")),
        })
    # Same corruption class as the distribution block: a top-holder share
    # outside [0, 100]% (or a negative value) is provably wrong, so the
    # whole list's percentages/values become unknown rather than printed.
    _top_list_valid = all(
        (h["percentage"] is None or 0 <= h["percentage"] <= 100)
        and (h["value_usd"] is None or h["value_usd"] >= 0)
        for h in top_list
    )
    if top_list and not _top_list_valid and not holders_err:
        _gap("holders", "top_holders",
             "top_holders percentages are inconsistent "
             f"(largest entry {top_list[0]['percentage']}%) — percentages and values treated as unknown")
        for h in top_list:
            h["percentage"] = None
            h["value_usd"] = None
    top1_share = top_list[0]["percentage"] if top_list else None
    if holders_err:
        _gap("holders", "top_holders", f"top_holders failed: {holders_err}")
    if top10 is None and not info_err and not _dist_invalid:
        _gap("holders", "distribution_percentage", "token_info carries no holder distribution")
    holders = {
        "count": holder_count,
        "distribution": {"top_10_pct": top10, "pct_11_20": dist_11_20,
                         "pct_21_40": dist_21_40, "rest_pct": dist_rest,
                         "top_40_pct": top40},
        "top_holders": top_list,
        "top_holder_share_pct": top1_share,
        # RPC getTokenLargestAccounts is deliberately NOT called here:
        # the public endpoint 429s after ~2 calls and takes ~23–35s
        # to fail (verified live); CoinGecko top_holders is primary.
        "rpc_largest_accounts": "not fetched — public RPC rate-limits getTokenLargestAccounts (429 after ~2 calls, verified 2026-12-09); CoinGecko top_holders is the primary holder source",
        "status": "unknown" if holders_err else "ok",
        "reason": holders_err,
        "citations": [c for c in (info_cit, holders_cit) if isinstance(c, dict)],
    }

    # -- §5 volatility & drawdown -------------------------------------------
    ohlcv_body, ohlcv_cit, ohlcv_err = _entry("ohlcv")
    sol_body, sol_cit, sol_err = _entry("sol_ohlcv")
    trades_body, trades_cit, trades_err = _entry("trades")
    ohlcv_rows = ((_attrs(ohlcv_body).get("ohlcv_list")) or []) if not ohlcv_err else []
    sol_rows = ((_attrs(sol_body).get("ohlcv_list")) or []) if not sol_err else []
    stats = ohlcv_stats(ohlcv_rows)
    corr = correlation_vs_sol(ohlcv_rows, sol_rows)
    if ohlcv_err:
        _gap("volatility", "ohlcv", f"ohlcv/day failed: {ohlcv_err}")
    elif stats["insufficient_history"]:
        _gap("volatility", "drawdown/volatility",
             f"only {stats['n_rows']} OHLCV row(s) — token too fresh for drawdown/volatility stats")
    if corr["value"] is None:
        _gap("volatility", "token-vs-SOL correlation", corr["note"] + (f"; SOL ohlcv failed: {sol_err}" if sol_err else ""))

    anomalous = None
    n_trades = None
    if not trades_err and isinstance(trades_body, dict):
        trades = trades_body.get("data") or []
        n_trades = len(trades)
        anomalous = sum(1 for t in trades if ((t.get("attributes") or {}).get("is_anomalous")))
    elif trades_err:
        _gap("volatility", "wash footnote (trades)", f"token_trades failed: {trades_err}")
    vol_reserve = price_liquidity["volume_reserve_ratio"]
    wash_note = None
    if anomalous is not None:
        wash_note = f"{anomalous} anomalous of {n_trades} sampled trades"
    if vol_reserve is not None and vol_reserve > 10:
        wash_note = (wash_note + "; " if wash_note else "") + (
            f"24h volume is {format_ratio(vol_reserve)} total reserve — wash-volume flag territory")
    if wash_note is None:
        wash_note = "no wash signal in the sampled data (see data gaps if trades are unknown)"

    corr_sentence = "unknown"
    if corr["value"] is not None:
        direction = "moves with SOL" if corr["value"] > 0.3 else ("moves against SOL" if corr["value"] < -0.3 else "shows little linear relation to SOL")
        corr_sentence = (f"Token vs SOL daily-return correlation r = {corr['value']:.2f} "
                         f"({corr['n_pairs']} overlapping days) — the token {direction}.")

    volatility = {
        "n_rows": stats["n_rows"], "insufficient_history": stats["insufficient_history"],
        "closes": stats["closes"],
        # SOL closes (same shape) — only used as the value of the SOL
        # OHLCV citation; the correlation sentence is the visible use.
        "sol_closes": [[int(r[0]), _to_float(r[4])] for r in sorted(
            [r for r in (sol_rows or []) if isinstance(r, (list, tuple)) and len(r) >= 5],
            key=lambda r: r[0]) if _to_float(r[4]) is not None],
        "first_close_usd": stats["first_close"], "last_close_usd": stats["last_close"],
        "period_return_pct": stats["period_return_pct"],
        "max_drawdown_pct": stats["max_drawdown_pct"],
        "mean_daily_return_pct": stats["mean_daily_return_pct"],
        "daily_vol_pct": stats["daily_vol_pct"],
        "change_7d_pct": stats["change_7d_pct"],
        "change_30d_pct": stats["change_30d_pct"],
        "correlation_vs_sol": corr["value"], "correlation_n_pairs": corr["n_pairs"],
        "correlation_sentence": corr_sentence,
        "trades_sampled": n_trades, "anomalous_trades": anomalous,
        "wash_footnote": wash_note,
        "status": "unknown" if ohlcv_err else "ok",
        "reason": ohlcv_err,
        "citations": [c for c in (ohlcv_cit, sol_cit, trades_cit) if isinstance(c, dict)],
    }

    # -- §6 comparables ------------------------------------------------------
    comp_rows = []
    peer_ratios = []
    for peer_symbol, entry in (fetched.get("comparables") or {}).items():
        peer, body, cit, err = entry
        _cit(cit)
        if err or not isinstance(body, dict):
            comp_rows.append({"name": peer.get("name"), "symbol": peer_symbol,
                              "mint": peer.get("mint"), "category": peer.get("category"),
                              "status": "unknown", "reason": err or "no data"})
            _gap("comparables", peer_symbol, f"comparable fetch failed: {err or 'no data'}")
            continue
        pa = _attrs(body)
        p_price = _to_float(pa.get("price_usd"))
        p_fdv = _to_float(pa.get("fdv_usd"))
        p_reserve = _to_float(pa.get("total_reserve_in_usd"))
        ratio = (p_reserve / p_fdv) if (p_reserve is not None and p_fdv) else None
        if ratio is not None:
            peer_ratios.append(ratio)
        comp_rows.append({"name": peer.get("name"), "symbol": peer_symbol,
                          "mint": peer.get("mint"), "category": peer.get("category"),
                          "price_usd": p_price, "fdv_usd": p_fdv,
                          "total_reserve_usd": p_reserve, "reserve_fdv_ratio": ratio,
                          "status": "ok", "citations": [cit] if isinstance(cit, dict) else []})
    peer_median = statistics.median(peer_ratios) if peer_ratios else None
    if peer_median is None:
        _gap("comparables", "peer median reserve/FDV", "no comparable peer returned both reserve and FDV")
    comparables = {"peers": comp_rows, "peer_median_reserve_fdv_ratio": peer_median}

    # -- §7 execution gate ---------------------------------------------------
    gate_body, gate_cit, gate_err = _entry("gate")
    gate = gate_body if isinstance(gate_body, dict) else {}
    exit_trap = bool(gate.get("exit_trap")) if gate else False
    trapped_sizes = gate.get("exit_trap_sizes") or []
    max_sell_impact = None
    if gate:
        for _size, q in (gate.get("sizes") or {}).items():
            sell = (q or {}).get("sell") or {}
            if "priceImpactPct" in sell:
                imp = _to_float(sell.get("priceImpactPct"))
                if imp is not None:
                    max_sell_impact = imp if max_sell_impact is None else max(max_sell_impact, imp)
        _cit(gate_cit)
    if gate_err or not gate:
        _gap("execution_gate", "jupiter quotes", f"Jupiter gate failed: {gate_err or 'no gate data'}")
    execution_gate = {
        "exit_trap": exit_trap, "exit_trap_sizes_usd": trapped_sizes,
        "thresholds": gate.get("thresholds"),
        "sizes": gate.get("sizes"),
        "max_sell_impact_pct": max_sell_impact,
        "status": "unknown" if (gate_err or not gate) else "ok",
        "reason": gate_err,
        "citations": [c for c in (gate_cit,) if isinstance(c, dict)],
    }

    # -- §8 risk score -------------------------------------------------------
    reserve_fdv = (reserve / fdv) if (reserve is not None and fdv) else None
    figures = {
        "reserve_usd": reserve, "volume_24h_usd": vol24h,
        "top10_pct": top10, "top40_pct": top40,
        "mint_revoked": mint_revoked, "freeze_revoked": freeze_revoked,
        "gt_score": gt_score,
        "max_drawdown_pct": stats["max_drawdown_pct"],
        "daily_vol_pct": stats["daily_vol_pct"], "n_ohlcv_rows": stats["n_rows"],
        "reserve_fdv_ratio": reserve_fdv, "peer_median_reserve_fdv_ratio": peer_median,
        "max_sell_impact_pct": max_sell_impact, "exit_trap": exit_trap,
    }
    risk = risk_score(figures, config=config)
    risk["label"] = "our computation"
    verdict = verdict_for(risk["score"], exit_trap,
                          trapped_sizes=trapped_sizes, max_sell_impact_pct=max_sell_impact)
    risk["verdict"] = verdict
    risk["bands"] = {"PASS": "score >= 70", "CAUTION": "45 <= score < 70", "BLOCK": "score < 45"}
    risk["exit_trap_override"] = (
        "Exit Trap caps the verdict at CAUTION, and forces BLOCK when it fires "
        "at $100 or worst sell impact >= 5% — regardless of score."
    )

    # -- §0 verdict reasons (one sentence per reason, each cited) -----------
    def _reason(text, cit):
        return {"text": text, "citation": cit if isinstance(cit, dict) else None}

    reasons = []
    worst = min(risk["factors"].items(), key=lambda kv: kv[1]["score"])
    if exit_trap:
        reasons.append(_reason(
            f"Exit Trap detected at ${', $'.join(str(int(s)) for s in trapped_sizes)} — "
            f"sell impact reaches {max_sell_impact:.3f}% while buy impact stays far lower, "
            f"so exiting a position is materially harder than entering one.",
            gate_cit))
    reasons.append(_reason(
        f"Risk score {risk['score']}/100 (our computation): weakest factor is "
        f"{worst[0].replace('_', ' ')} at {worst[1]['score']}/100 — {worst[1]['note']}.",
        {"authority_risk": info_cit, "holder_concentration": info_cit,
         "liquidity": data_cit, "comparables": data_cit,
         "volatility": ohlcv_cit, "jupiter_gap": gate_cit}.get(worst[0], data_cit)))
    if top10 is not None and top10 > 60:
        reasons.append(_reason(
            f"Holder concentration is extreme: the top 10 holders control {top10:.2f}% of supply.",
            info_cit))
    if mint_revoked is False or freeze_revoked is False:
        live = [a for a, v in (("mint", mint_revoked), ("freeze", freeze_revoked)) if v is False]
        reasons.append(_reason(
            f"Authority risk: the {' and '.join(live)} authorit{'y is' if len(live) == 1 else 'ies are'} still live.",
            info_cit))
    if reserve is not None and reserve < 100_000:
        reasons.append(_reason(
            f"Thin liquidity: total reserve is only {_fmt_usd(reserve)}.",
            data_cit))
    if stats["insufficient_history"]:
        reasons.append(_reason(
            f"Volatility is unmeasurable: only {stats['n_rows']} daily OHLCV row(s) exist, so no drawdown can be computed.",
            ohlcv_cit))
    elif stats["max_drawdown_pct"] is not None and stats["max_drawdown_pct"] > 50:
        reasons.append(_reason(
            f"Deep drawdown: the token fell {stats['max_drawdown_pct']:.1f}% from its 30-day peak.",
            ohlcv_cit))
    if not reasons:
        reasons.append(_reason(
            f"No blocking flag: authorities revoked, reserve {_fmt_usd(reserve)}, "
            f"top-10 holders {top10:.2f}%." if top10 is not None else
            f"No blocking flag: authorities revoked, reserve {_fmt_usd(reserve)}.",
            info_cit))

    # -- template summary (LLM layer not built yet — labelled fallback) ------
    label = name or symbol or mint[:8]
    summary = (
        f"{label} ({symbol or 'no symbol'}) scores {risk['score']}/100 "
        f"(our computation) — verdict {verdict}. "
        f"Price {_fmt_usd(price)}"
        f"{f', 24h {_fmt_pct(price_change_24h)}' if price_change_24h is not None else ''}; "
        f"FDV {_fmt_usd(fdv)}; total reserve {_fmt_usd(reserve)}; "
        f"24h volume {_fmt_usd(vol24h)}. "
        f"GT score {gt_score:.1f}." if gt_score is not None else
        f"{label} ({symbol or 'no symbol'}) scores {risk['score']}/100 "
        f"(our computation) — verdict {verdict}. "
        f"Price {_fmt_usd(price)}; FDV {_fmt_usd(fdv)}; "
        f"total reserve {_fmt_usd(reserve)}; 24h volume {_fmt_usd(vol24h)}. "
        f"GT score unknown."
    )
    if exit_trap:
        summary += " Exit Trap detected — exiting is materially harder than entering."
    if top10 is not None:
        summary += f" Top-10 holders control {top10:.2f}% of supply."

    # -- Layer-2 LLM narrative (optional, prose only) ---------------------
    # The LLM receives ONLY structured figures and writes prose — it
    # never produces a figure, verdict, or score. Any failure (no key,
    # timeout, validation) keeps the template summary, labelled.
    summary_kind = TEMPLATE_SUMMARY_LABEL
    want_llm = use_llm if use_llm is not None else bool(
        os.environ.get("APINEX_API_KEY")
        and os.environ.get("APINEX_API_KEY", "").strip().lower()
        not in ("", "your_apinex_api_key", "<redacted>"))
    if want_llm:
        try:
            from .llm import LLM_SUMMARY_LABEL, narrative_summary
            llm_figures = {
                "name": name, "symbol": symbol, "mint": mint,
                "verdict": verdict, "score": risk["score"],
                "price_usd": price, "fdv_usd": fdv,
                "reserve_usd": reserve, "volume_24h_usd": vol24h,
                "gt_score": gt_score, "top10_pct": top10,
                "mint_revoked": mint_revoked, "freeze_revoked": freeze_revoked,
                "max_drawdown_pct": stats["max_drawdown_pct"],
                "exit_trap": exit_trap,
            }
            llm_text, used_llm = narrative_summary(figures=llm_figures)
            if used_llm:
                summary, summary_kind = llm_text, LLM_SUMMARY_LABEL
        except Exception:  # noqa: BLE001 - LLM is optional; never break a memo build
            pass

    # -- cache badge ----------------------------------------------------------
    cached_ats = [c.get("cached_at") for c in citations
                  if isinstance(c, dict) and c.get("cached")]
    live_flags = [c.get("live") for c in citations
                  if isinstance(c, dict) and "live" in c]
    cache_badge = {
        "cached_at": max(cached_ats) if cached_ats else None,
        "stale": bool(live_flags) and not all(live_flags),
        "live": bool(live_flags) and all(live_flags),
    }

    memo = {
        "mint": mint, "name": name, "symbol": symbol,
        "built_at": built_at, "demo": False,
        "verdict": verdict, "verdict_reasons": reasons,
        "summary": summary, "summary_kind": summary_kind,
        "identity": identity, "price_liquidity": price_liquidity,
        "security": security, "holders": holders,
        "volatility": volatility, "comparables": comparables,
        "execution_gate": execution_gate, "risk": risk,
        "data_gaps": gaps, "citations": citations,
        "cache_badge": cache_badge,
        "attestation": {"status": "pending funding",
                        "note": "Agent-signed SPL Memo attestation needs keypair funding approval (design.md Risks §9) — no tx faked."},
        "snapshot_path": None, "snapshot_ref": None,
    }

    # -- §10 snapshot reference ----------------------------------------------
    _enrich_citations(memo)
    ts = int(time.time())
    base = Path(snapshot_dir) if snapshot_dir is not None else Path(__file__).resolve().parent.parent / "memos"
    try:
        written = write_snapshot(mint, {"memo": memo, "generated_at": built_at,
                                        "generator": "watch_agent.memo.build_memo"},
                                 timestamp=ts, base_dir=base)
        # Use the ACTUAL path returned (same-second collisions get a
        # -1/-2 suffix — see snapshots.py), relativised to the repo root.
        try:
            rel = written.relative_to(Path(__file__).resolve().parent.parent)
        except ValueError:
            rel = written
        memo["snapshot_path"] = str(rel)
        memo["snapshot_ref"] = memo["snapshot_path"]
        # The memo dict inside the file still says snapshot_path None
        # (it was written before the path was known) — rewrite it once
        # with the final path so the snapshot is self-consistent.
        from .snapshots import strip_secrets as _strip
        with written.open("w", encoding="utf-8") as fh:
            import json as _json
            _json.dump(_strip({"memo": memo, "generated_at": built_at,
                               "generator": "watch_agent.memo.build_memo"}),
                       fh, indent=2, sort_keys=True)
    except Exception:
        memo["snapshot_path"] = None
        memo["snapshot_ref"] = None
        gaps.append({"section": "snapshot", "field": "snapshot_path",
                     "reason": "failed to write the memo snapshot file"})
    return memo


# ---------------------------------------------------------------------------
# Citations: numbering, figure values, cit_map (Phase 4a, §2.4 #15)
# ---------------------------------------------------------------------------

def _fmt_price_small(value):
    """Compact price string for tiny long-tail prices (no fake precision)."""
    if value is None:
        return None
    v = float(value)
    if abs(v) >= 1:
        return f"${v:,.2f}"
    if abs(v) >= 0.01:
        return f"${v:.4f}"
    return f"${v:.2e}"


def _enrich_citations(memo: dict) -> dict:
    """Number citations [1]..[N], attach each citation's actual figure
    as ``value``, and build ``cit_map`` (semantic key -> citation n).

    Idempotent: only fills a missing ``n`` / ``value`` / ``cit_map``
    entry, so memos built before Phase 4a (stored snapshots without
    numbers) render correctly too. ``elapsed_ms`` is left untouched
    when absent — an old snapshot genuinely has no latency recorded,
    and inventing one would be fabrication.
    """
    citations = [c for c in (memo.get("citations") or []) if isinstance(c, dict)]
    for i, c in enumerate(citations, 1):
        c.setdefault("n", i)

    mint = memo.get("mint") or ""
    pl = memo.get("price_liquidity") or {}
    sec = memo.get("security") or {}
    h = memo.get("holders") or {}
    vol = memo.get("volatility") or {}
    gate = memo.get("execution_gate") or {}
    dist = (h.get("distribution") or {})

    def _value_for(cit):
        ep = cit.get("endpoint") or ""
        if ep.endswith("/info"):
            gt = sec.get("gt_score")
            return f"GT {gt:.1f}" if gt is not None else (memo.get("name") or "—")
        if "include=top_pools" in ep:
            return _fmt_price_small(pl.get("price_usd"))
        if "ohlcv/day" in ep:
            if WSOL_MINT in ep:
                sol_closes = vol.get("sol_closes") or []
                return _fmt_price_small(sol_closes[-1][1]) if sol_closes else None
            return _fmt_price_small(vol.get("last_close_usd"))
        if ep.endswith("/top_holders"):
            top10 = dist.get("top_10_pct")
            return f"top-10 {top10:.2f}%" if top10 is not None else None
        if ep.endswith("/trades"):
            n = vol.get("trades_sampled")
            a = vol.get("anomalous_trades")
            return f"{a} anomalous / {n} sampled" if n is not None else None
        if "getAccountInfo" in ep:
            return sec.get("token_program") or None
        if "jup.ag" in ep:
            worst = gate.get("max_sell_impact_pct")
            return f"worst sell {worst:.3f}%" if worst is not None else None
        return None

    for c in citations:
        if "value" not in c or c.get("value") is None:
            v = _value_for(c)
            if v is not None:
                c["value"] = v

    def _classify(cit):
        ep = cit.get("endpoint") or ""
        src = cit.get("source") or ""
        if src == "jupiter" or "jup.ag" in ep:
            return ["gate"]
        if src == "solana_rpc" or "getAccountInfo" in ep:
            return ["rpc"]
        if ep.endswith("/info"):
            return ["info", "gt_score"]
        if "include=top_pools" in ep:
            return ["price", "reserve", "volume", "fdv", "token_data"]
        if "ohlcv/day" in ep:
            return ["sol_ohlcv"] if WSOL_MINT in ep else ["volatility"]
        if ep.endswith("/top_holders"):
            return ["top_holders", "holders"]
        if ep.endswith("/trades"):
            return ["wash"]
        return []

    cit_map: dict = {}
    # Prefer citations whose endpoint names the subject mint; a peer's
    # token_data citation must never win the subject's KPI marker.
    for prefer_subject in (True, False):
        for c in citations:
            ep = c.get("endpoint") or ""
            if prefer_subject and mint and mint not in ep:
                continue
            for key in _classify(c):
                cit_map.setdefault(key, c["n"])
    memo["cit_map"] = cit_map
    return memo


# ---------------------------------------------------------------------------
# Server-side SVG contexts (Phase 4a, §2.4 #2/#8/#9/#10/#11) — computed
# here so the Jinja templates stay arithmetic-free.
# ---------------------------------------------------------------------------

GAUGE_ARC_LEN = math.pi * 80  # semicircle radius 80 -> ~251.3
_VERDICT_COLORS = {"PASS": "#15803d", "CAUTION": "#b45309", "BLOCK": "#b91c1c"}


def gauge_context(memo: dict) -> dict:
    """Risk gauge geometry (§2.4 #2): centre (100,105), radius 80,
    arc length pi*80. Ticks at 45 (CAUTION floor) and 70 (PASS floor).
    A missing score renders grey 'unknown' — never 0 as a score."""
    risk = memo.get("risk") or {}
    score = risk.get("score")
    verdict = memo.get("verdict") or "CAUTION"
    if score is None:
        return {"score": None, "verdict": verdict, "unknown": True,
                "color": "#6b675c", "dash": "0", "arc_len": f"{GAUGE_ARC_LEN:.1f}",
                "ticks": []}
    ticks = []
    for t in (45, 70):
        ang = math.radians(180 - t / 100.0 * 180)
        ticks.append({
            "x1": round(100 + 72 * math.cos(ang), 1),
            "y1": round(105 - 72 * math.sin(ang), 1),
            "x2": round(100 + 88 * math.cos(ang), 1),
            "y2": round(105 - 88 * math.sin(ang), 1),
            "label": str(t),
        })
    return {"score": score, "verdict": verdict, "unknown": False,
            "color": _VERDICT_COLORS.get(verdict, "#b45309"),
            "dash": f"{score / 100.0 * GAUGE_ARC_LEN:.1f}",
            "arc_len": f"{GAUGE_ARC_LEN:.1f}", "ticks": ticks}


def _closes_for_chart(memo: dict):
    """Daily closes [[ts, close], ...] for the §2 price chart.

    New memos carry them in volatility.closes; pre-Phase-4a snapshots
    do not, so fall back to the raw OHLCV snapshot files in
    memos/<mint>/ (real fetched JSON, newest first). Returns [] when
    neither source has them — the template then renders the
    'insufficient history' empty frame, never a fabricated line.
    """
    vol = memo.get("volatility") or {}
    closes = vol.get("closes") or []
    if len(closes) >= 2:
        return sorted(closes, key=lambda r: r[0])
    mint = memo.get("mint") or ""
    if mint:
        root = Path(__file__).resolve().parent.parent / "memos" / mint
        if root.is_dir():
            import json as _json
            candidates = []
            for path in root.glob("*.json"):
                try:
                    payload = _json.loads(path.read_text(encoding="utf-8"))
                except Exception:
                    continue
                ep = (payload.get("endpoint") or "")
                if "ohlcv/day" not in ep or WSOL_MINT in ep:
                    continue
                rows = (((payload.get("body") or {}).get("data") or {})
                        .get("attributes") or {}).get("ohlcv_list") or []
                rows = [r for r in rows if isinstance(r, (list, tuple)) and len(r) >= 5]
                if rows:
                    candidates.append((path.stat().st_mtime, rows))
            if candidates:
                rows = sorted(max(candidates, key=lambda c: c[0])[1], key=lambda r: r[0])
                return [[int(r[0]), _to_float(r[4])] for r in rows
                        if _to_float(r[4]) is not None]
    return [[int(ts), float(c)] for ts, c in closes if c is not None]


def price_chart_context(memo: dict) -> dict:
    """§2 price chart: closes polyline + area, min/max labels, dashed
    open line, 3 gridlines, first/last dates. viewBox 800x180."""
    vol = memo.get("volatility") or {}
    closes = _closes_for_chart(memo)
    n = len(closes)
    if n < 2:
        return {"insufficient": True, "n_rows": vol.get("n_rows", n)}
    vals = [c for _, c in closes]
    lo, hi = min(vals), max(vals)
    span = (hi - lo) or (abs(hi) or 1.0)
    W, H, TOP, BOT = 800, 180, 14, 156
    def _x(i):
        return 10 + i * (W - 20) / (n - 1)
    def _y(v):
        return TOP + (1 - (v - lo) / span) * (BOT - TOP)
    pts = " ".join(f"{_x(i):.1f},{_y(v):.1f}" for i, (_, v) in enumerate(closes))
    area = f"M {_x(0):.1f},{BOT} L " + " L ".join(
        f"{_x(i):.1f},{_y(v):.1f}" for i, (_, v) in enumerate(closes)) + f" L {_x(n-1):.1f},{BOT} Z"
    i_min = vals.index(lo)
    i_max = vals.index(hi)
    def _date(ts):
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")
    return {
        "insufficient": False, "n_rows": n,
        "points": pts, "area": area,
        "open_y": round(_y(closes[0][1]), 1),
        "open_label": f"open {_fmt_price_small(closes[0][1])}",
        "min_label": {"x": round(_x(i_min), 1), "y": round(_y(lo) - 6, 1),
                      "text": f"min {_fmt_price_small(lo)}"},
        "max_label": {"x": round(_x(i_max), 1), "y": round(_y(hi) - 6, 1),
                      "text": f"max {_fmt_price_small(hi)}"},
        "grid": [{"y": round(_y(lo), 1), "label": _fmt_price_small(lo)},
                 {"y": round(_y((lo + hi) / 2), 1), "label": _fmt_price_small((lo + hi) / 2)},
                 {"y": round(_y(hi), 1), "label": _fmt_price_small(hi)}],
        "first_date": _date(closes[0][0]), "last_date": _date(closes[-1][0]),
        "baseline_y": BOT,
    }


def holder_bar_context(memo: dict) -> dict | None:
    """§4 stacked distribution bar: Top-10 / 11–20 / 21–40 / Rest,
    danger (red) -> diffuse (grey) left to right."""
    h = memo.get("holders") or {}
    dist = h.get("distribution") or {}
    top10 = dist.get("top_10_pct")
    if top10 is None:
        return None
    segs = [
        ("Top-10", top10, "#b91c1c"),
        ("11–20", dist.get("pct_11_20"), "#b45309"),
        ("21–40", dist.get("pct_21_40"), "#0d9e6a"),
        ("Rest", dist.get("rest_pct"), "#e3e0d6"),
    ]
    out = []
    for label, pct, color in segs:
        if pct is None:
            continue
        out.append({"label": label, "pct": round(float(pct), 2),
                    "width": round(float(pct), 2), "color": color,
                    "show_label": float(pct) >= 8})
    return {"segments": out, "total_shown": round(sum(s["pct"] for s in out), 2)}


def peer_chart_context(memo: dict) -> dict | None:
    """§6 peer bar chart: reserve/FDV per peer + the subject token,
    highlighted. Returns None when no ratio is computable."""
    pl = memo.get("price_liquidity") or {}
    reserve = pl.get("total_reserve_usd")
    fdv = pl.get("fdv_usd")
    subject_ratio = (reserve / fdv) if (reserve is not None and fdv) else None
    rows = []
    if subject_ratio is not None:
        rows.append({"name": memo.get("name") or memo.get("symbol") or "Subject",
                     "symbol": memo.get("symbol") or "", "ratio": subject_ratio,
                     "is_subject": True})
    for p in (memo.get("comparables") or {}).get("peers") or []:
        r = p.get("reserve_fdv_ratio")
        if r is not None:
            rows.append({"name": p.get("name") or p.get("symbol") or "?",
                         "symbol": p.get("symbol") or "", "ratio": float(r),
                         "is_subject": False})
    if not rows:
        return None
    top = max(r["ratio"] for r in rows) or 1.0
    for r in rows:
        r["width"] = round(r["ratio"] / top * 100, 1)
        r["ratio_str"] = f"{r['ratio']:.3f}"
    return {"rows": rows}


def slope_chart_context(memo: dict) -> dict | None:
    """§7 mini buy-vs-sell slope chart: impact % vs size (log x-axis).
    viewBox 800x160."""
    gate = memo.get("execution_gate") or {}
    sizes = gate.get("sizes") or {}
    pts_buy, pts_sell = [], []
    for key in sorted(sizes, key=lambda k: float(k)):
        q = sizes[key]
        size = float(key)
        b = (q or {}).get("buy") or {}
        s = (q or {}).get("sell") or {}
        if "priceImpactPct" in b:
            pts_buy.append((size, float(b["priceImpactPct"])))
        if "priceImpactPct" in s:
            pts_sell.append((size, float(s["priceImpactPct"])))
    if not pts_buy and not pts_sell:
        return None
    all_impacts = [v for _, v in pts_buy + pts_sell]
    top = max(all_impacts) if all_impacts else 1.0
    top = max(top, 0.1)
    W, H, TOP, BOT = 800, 160, 14, 138
    def _x(size):
        # log10 scale over $100..$2000
        return 60 + (math.log10(size) - 2) / (math.log10(2000) - 2) * (W - 80)
    def _y(v):
        return TOP + (1 - v / top) * (BOT - TOP)
    def _line(pts):
        return " ".join(f"{_x(s):.1f},{_y(v):.1f}" for s, v in pts)
    return {
        "buy_points": _line(pts_buy), "sell_points": _line(pts_sell),
        "buy_dots": [{"x": round(_x(s), 1), "y": round(_y(v), 1),
                      "label": f"${int(s)}: {v:.3f}%"} for s, v in pts_buy],
        "sell_dots": [{"x": round(_x(s), 1), "y": round(_y(v), 1),
                       "label": f"${int(s)}: {v:.3f}%"} for s, v in pts_sell],
        "x_ticks": [{"x": round(_x(s), 1), "label": f"${int(s)}"} for s in (100, 500, 2000)],
        "top_label": f"{top:.2f}%", "baseline_y": BOT,
    }


def gate_summary_context(memo: dict) -> dict:
    """§7 numbers the template needs without dict-key gymnastics:
    worst sell/buy impact at the largest quoted size, and the worst
    sell impact overall. Size keys arrive as floats (live build) or
    strings (JSON-loaded snapshot) — normalised here."""
    gate = memo.get("execution_gate") or {}
    sizes = gate.get("sizes") or {}
    best = {"max_size": None, "buy_at_max": None, "sell_at_max": None,
            "worst_sell": gate.get("max_sell_impact_pct")}
    for key, q in sizes.items():
        try:
            size = float(key)
        except (TypeError, ValueError):
            continue
        if best["max_size"] is None or size > best["max_size"]:
            best["max_size"] = size
            b = (q or {}).get("buy") or {}
            s = (q or {}).get("sell") or {}
            best["buy_at_max"] = b.get("priceImpactPct")
            best["sell_at_max"] = s.get("priceImpactPct")
    return best


def latency_by_source(memo: dict) -> dict:
    """Slowest recorded fetch latency per source (for the §10 card).
    Sources with no recorded latency are omitted, never invented."""
    out: dict = {}
    for c in memo.get("citations") or []:
        if not isinstance(c, dict):
            continue
        ms = c.get("elapsed_ms")
        src = c.get("source")
        if ms is None or not src:
            continue
        out[src] = max(out.get(src, 0), int(ms))
    return out


# ---------------------------------------------------------------------------
# Demo mode (no key, no network) + rendering
# ---------------------------------------------------------------------------

def find_demo_snapshot(mint=BONK_MINT, *, base_dir=None):
    """Newest SHIPPED memo snapshot (payload with a "memo" key) for a mint.

    The shipped demo snapshot is a real memo built live from fetched
    data — never a hand-written sample. Returns (path, payload) or
    (None, None) when no memo snapshot exists yet.

    The demo must be stable: the README quotes its output (built time,
    snapshot path, memo hash). Local runs (``agent memo`` / ``agent
    watch`` / the web server) keep writing newer snapshots next to it,
    so "newest file wins" made the demo drift — after one watch run it
    silently switched to a newer memo and the README excerpt went stale.
    Prefer a snapshot tracked in git (the curated, shipped one); fall
    back to the newest local snapshot when git is unavailable or
    nothing is tracked (e.g. a tarball without .git).
    """
    from .snapshots import list_snapshots, read_snapshot
    root = Path(base_dir) if base_dir is not None else Path(__file__).resolve().parent.parent / "memos"
    paths = list_snapshots(mint, base_dir=root)
    tracked = _tracked_snapshot_paths(mint, root)
    if tracked:
        paths = sorted(paths, key=lambda p: (p.name in tracked, p.name), reverse=True)
    for path in paths:
        try:
            payload = read_snapshot(path)
        except Exception:
            continue
        if isinstance(payload, dict) and isinstance(payload.get("memo"), dict):
            return path, payload
    return None, None


def _tracked_snapshot_paths(mint: str, memos_root: Path) -> set[str]:
    """Filenames under memos/<mint>/ tracked in git ({} if unavailable)."""
    try:
        import subprocess
        repo_root = Path(__file__).resolve().parent.parent
        out = subprocess.run(
            ["git", "ls-files", f"memos/{mint}/"],
            cwd=repo_root, capture_output=True, text=True, timeout=10,
        )
        return {Path(line).name for line in out.stdout.splitlines() if line.strip()}
    except Exception:  # noqa: BLE001 - git is a preference, never a requirement
        return set()


def load_demo_memo(mint=BONK_MINT, *, base_dir=None):
    """Load the shipped demo memo (zero setup, zero key, zero network).

    Marks the memo as cached demo data with its original fetched_at
    (``built_at``) preserved. Raises FileNotFoundError when no demo
    snapshot has been shipped yet.
    """
    path, payload = find_demo_snapshot(mint, base_dir=base_dir)
    if payload is None:
        raise FileNotFoundError(
            f"no demo memo snapshot found for {mint} under memos/ — "
            "run a live `agent memo` first to ship one")
    memo = dict(payload["memo"])
    memo["demo"] = True
    memo["demo_snapshot_path"] = str(path)
    return memo


def render_memo_html(memo: dict) -> str:
    """Render templates/memo.html for a memo dict (Jinja2).

    Enriches citations (numbers/values/cit_map) idempotently so
    pre-Phase-4a stored snapshots render with [N] markers too, and
    passes the server-computed SVG contexts (gauge, price chart,
    holder bar, peer chart, slope chart) plus the memo SHA-256 and
    the agent's public key for the §10 attestation card.
    """
    from jinja2 import Environment, FileSystemLoader, select_autoescape
    templates_dir = Path(__file__).resolve().parent.parent / "templates"
    env = Environment(loader=FileSystemLoader(str(templates_dir)),
                      autoescape=select_autoescape(["html"]))
    template = env.get_template("memo.html")
    _enrich_citations(memo)
    memo_sha256 = None
    agent_pubkey = None
    try:
        from .attest import canonical_memo_json, memo_sha256 as _sha
        memo_sha256 = _sha(canonical_memo_json(memo))
    except Exception:
        memo_sha256 = None
    try:
        from .attest import ensure_keypair
        _, agent_pubkey, _ = ensure_keypair()
    except Exception:
        agent_pubkey = None
    ctx = {
        "memo": memo,
        "mint": memo.get("mint"),
        "verdict": memo.get("verdict"),
        "verdict_reasons": [r.get("text") for r in memo.get("verdict_reasons") or []],
        "summary": memo.get("summary"),
        "citations": memo.get("citations") or [],
        "cit_map": memo.get("cit_map") or {},
        "snapshot_url": memo.get("snapshot_ref"),
        "cache_badge": memo.get("cache_badge") or {"cached_at": None, "stale": True, "live": False},
        "attestation_url": None,
        "gauge": gauge_context(memo),
        "price_chart": price_chart_context(memo),
        "holder_bar": holder_bar_context(memo),
        "peer_chart": peer_chart_context(memo),
        "slope_chart": slope_chart_context(memo),
        "gate_summary": gate_summary_context(memo),
        "latency_by_source": latency_by_source(memo),
        "memo_sha256": memo_sha256,
        "agent_pubkey": agent_pubkey,
    }
    return template.render(**ctx)


def write_memo_html(memo: dict, path: str | Path) -> Path:
    """Write the rendered memo HTML to ``path``; returns the path."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_memo_html(memo), encoding="utf-8")
    return path


def verdict_for(score_value_, exit_trap=False, **kwargs):  # noqa: F811
    """Re-export of risk.verdict_for for memo callers (design.md §0/§7)."""
    from .risk import verdict_for as _vf
    return _vf(score_value_, exit_trap, **kwargs)
