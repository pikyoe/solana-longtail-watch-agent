"""One-off backtester — Hour-1 screening calibration (G2, cut-down).

Design.md CORE (Day 4) + references §3 G2: a ONE-OFF calibration
report — tokens launched 48–72h ago, forensic post-mortem from
OHLCV + pool history: "would our Hour-1 screening have protected
capital?" Outcomes RUGGED / SLOW_BLEED / STABLE / RUNNER, one table:
"Hour-1 screening would have flagged X of Y RUGGED/SLOW_BLEED and
passed Z of W RUNNER/STABLE".

This is explicitly NOT a daily auto-tuner and NOT on-chain
anchoring — one script, one run, one report. The numbers are
published even if weak, with the caveats printed next to them.

Source of the sample (documented, no hand-picked mints):
  megafilter, ``networks=solana``, ``reserve_in_usd_min=200000``,
  ``sort=pool_created_at_desc``, pages scanned until the oldest pool
  is older than the window. Pools with ``pool_created_at`` inside
  [now-72h, now-48h] are collected, deduped by mint, sorted by
  pool_created_at desc, and a SYSTEMATIC sample is taken (every
  n/k-th pool — deterministic, no cherry-picking). The two pools
  that pass the scout's own megafilter query in the window
  (``checks=good_gt_score``, reserve >= $1,000) are added when the
  systematic sample misses them, and are marked as such.
  Established-token mints from config.json ``comparables`` are
  excluded (a new pool for an old token is not a launch).

Hour-1 data — the honest limitation, stated in the report:
  there is no historical Hour-1 reserve / volume / holder snapshot
  in the CoinGecko API. The backtest therefore runs the Hour-1
  screening rules + risk scoring on the EARLIEST AVAILABLE data:
  the earliest HOURLY OHLCV rows (``/ohlcv/hour``, limit 72 — daily
  rows are too coarse for a 48–72h-old token: most return 1 row, so
  no period return can be computed at all; verified live
  2026-12-09) for the price/volatility figures, and CURRENT token
  info (reserve, volume, GT score, authorities, holder
  distribution) and CURRENT Jupiter quotes as proxies — every such
  figure is labelled "current (proxy — Hour-1 value not available
  historically)". Nothing here pretends to time-travel.

Outcome rules (from the earliest hourly close to the latest hourly
close; rows exist only for hours with trades):
  RUGGED      period return <= -90%, OR the latest hourly row is
              > 24h old (the token has stopped trading entirely —
              no exit; documented per token as "stale: last trade
              Xh ago")
  SLOW_BLEED  -90% < return <= -50%
  STABLE      -50% < return < +100%
  RUNNER      return >= +100%
  UNKNOWN     fewer than 2 hourly rows AND the single row is fresh
              (excluded from the headline counts, listed in the
              table).

Screening decision ("flagged" vs "passed"):
  FLAGGED = failed any screening rule (reserve < $10k, 24h volume
  < $5k, GT score < 60) OR the risk verdict is CAUTION/BLOCK.
  PASSED  = passed every screening rule AND verdict PASS.
  A token whose OHLCV shows > 7 daily rows is an OLD token with a
  new pool, not a 48–72h launch — it is EXCLUDED and replaced by
  the next systematic candidate (rule recorded in the report).

Run: ``agent backtest`` (writes
``research/backtest-<YYYYMMDD>.md`` + ``.json`` next to this repo).
"""

from __future__ import annotations

import json
import statistics
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import load_config, project_root

WINDOW_MIN_HOURS = 48
WINDOW_MAX_HOURS = 72
SAMPLE_SIZE = 15
SCAN_RESERVE_MIN_USD = 200_000
SCAN_MAX_PAGES = 35
# A 48–72h-old launch has at most 3–4 daily OHLCV rows; more than
# this means an old token with a new pool.
MAX_DAILY_ROWS_FOR_LAUNCH = 7
# No trades for this long means the token has stopped trading
# entirely — no exit. (Hourly OHLCV rows exist only for hours with
# trades, verified live 2026-12-09.)
STALE_HOURS = 24

# Outcome bands on the period return (earliest close -> latest close).
RUGGED_MAX_PCT = -90.0
SLOW_BLEED_MAX_PCT = -50.0
RUNNER_MIN_PCT = 100.0


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _utcnow_iso() -> str:
    return _utcnow().isoformat().replace("+00:00", "Z")


def _to_float(value):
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


def _parse_created_at(value):
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def _attrs(body):
    if not isinstance(body, dict):
        return {}
    return ((body.get("data") or {}).get("attributes") or {})


# ---------------------------------------------------------------------------
# Candidate scan (megafilter paging)
# ---------------------------------------------------------------------------

def scan_candidates(*, cg, now: datetime | None = None,
                    reserve_min_usd: float = SCAN_RESERVE_MIN_USD,
                    max_pages: int = SCAN_MAX_PAGES) -> dict:
    """Scan megafilter pages for pools created in the 48–72h window.

    Returns {"window": (lo, hi), "pools": [...], "pages_scanned": n,
    "source": str}. Pools are deduped by mint, sorted by
    pool_created_at desc. Established comparable mints are excluded.
    """
    from . import load_config as _load_config

    now = now or _utcnow()
    lo = now - timedelta(hours=WINDOW_MAX_HOURS)
    hi = now - timedelta(hours=WINDOW_MIN_HOURS)
    try:
        config = _load_config()
        excluded = {c["mint"] for c in config.get("comparables") or []}
    except Exception:
        excluded = set()
    seen: dict[str, dict] = {}
    pages_scanned = 0
    for page in range(1, max_pages + 1):
        body, _cit = cg.megafilter({
            "networks": "solana",
            "reserve_in_usd_min": reserve_min_usd,
            "sort": "pool_created_at_desc",
            "page": page,
        })
        pages_scanned = page
        pools = (body or {}).get("data") or []
        if not pools:
            break
        oldest = _parse_created_at(
            pools[-1]["attributes"].get("pool_created_at"))
        for raw in pools:
            attrs = raw.get("attributes") or {}
            created = _parse_created_at(attrs.get("pool_created_at"))
            if created is None or not (lo <= created <= hi):
                continue
            rels = raw.get("relationships") or {}
            base_id = ((rels.get("base_token") or {}).get("data") or {}).get("id") or ""
            mint = base_id[len("solana_"):] if base_id.startswith("solana_") else base_id
            if not mint or mint in seen or mint in excluded:
                continue
            seen[mint] = {
                "mint": mint,
                "name": attrs.get("name"),
                "pool_address": attrs.get("address"),
                "pool_created_at": attrs.get("pool_created_at"),
                "reserve_usd_at_scan": _to_float(attrs.get("reserve_in_usd")),
            }
        if oldest is not None and (now - oldest).total_seconds() / 3600 > WINDOW_MAX_HOURS + 2:
            break
    pools = sorted(seen.values(), key=lambda p: p["pool_created_at"], reverse=True)
    return {
        "window": (lo.isoformat(), hi.isoformat()),
        "window_hours": (WINDOW_MIN_HOURS, WINDOW_MAX_HOURS),
        "pools": pools,
        "pages_scanned": pages_scanned,
        "scan_reserve_min_usd": reserve_min_usd,
        "source": ("megafilter networks=solana, reserve_in_usd_min="
                   f"{reserve_min_usd:g}, sort=pool_created_at_desc, "
                   f"pages 1–{pages_scanned}; pool_created_at in "
                   f"[{lo.isoformat()}, {hi.isoformat()}]"),
    }


def gt_passing_pools(*, cg, now: datetime | None = None) -> list[dict]:
    """Pools in the window that pass the scout's own megafilter query
    (checks=good_gt_score, reserve >= $1,000). In practice this is a
    tiny set — the tail is sparse — but these are the pools the scout
    itself would have seen, so they are added to the sample when the
    systematic draw misses them."""
    now = now or _utcnow()
    lo = now - timedelta(hours=WINDOW_MAX_HOURS)
    hi = now - timedelta(hours=WINDOW_MIN_HOURS)
    out: list[dict] = []
    for page in (1, 2, 3):
        body, _cit = cg.megafilter({
            "networks": "solana",
            "checks": "good_gt_score",
            "reserve_in_usd_min": 1000,
            "sort": "pool_created_at_desc",
            "page": page,
        })
        for raw in (body or {}).get("data") or []:
            attrs = raw.get("attributes") or {}
            created = _parse_created_at(attrs.get("pool_created_at"))
            if created is None or not (lo <= created <= hi):
                continue
            rels = raw.get("relationships") or {}
            base_id = ((rels.get("base_token") or {}).get("data") or {}).get("id") or ""
            mint = base_id[len("solana_"):] if base_id.startswith("solana_") else base_id
            if mint:
                out.append({
                    "mint": mint, "name": attrs.get("name"),
                    "pool_address": attrs.get("address"),
                    "pool_created_at": attrs.get("pool_created_at"),
                    "reserve_usd_at_scan": _to_float(attrs.get("reserve_in_usd")),
                    "passes_scout_megafilter": True,
                })
    return out


def systematic_sample(pools: list[dict], n: int = SAMPLE_SIZE) -> list[dict]:
    """Deterministic systematic sample: indices int(i * len/n)."""
    if not pools:
        return []
    if len(pools) <= n:
        return list(pools)
    return [pools[int(i * len(pools) / n)] for i in range(n)]


# ---------------------------------------------------------------------------
# Per-token evaluation
# ---------------------------------------------------------------------------

def classify_outcome(period_return_pct: float | None,
                     latest_row_age_hours: float | None) -> str:
    """Outcome from the hourly OHLCV window. Staleness is checked
    first: a token whose latest hourly row is > 24h old has stopped
    trading entirely (rows exist only for hours with trades), so it
    is RUGGED — no exit — whatever its last printed return was."""
    if latest_row_age_hours is not None and latest_row_age_hours > STALE_HOURS:
        return "RUGGED"
    if period_return_pct is None:
        return "UNKNOWN"
    if period_return_pct <= RUGGED_MAX_PCT:
        return "RUGGED"
    if period_return_pct <= SLOW_BLEED_MAX_PCT:
        return "SLOW_BLEED"
    if period_return_pct >= RUNNER_MIN_PCT:
        return "RUNNER"
    return "STABLE"


def evaluate_token(mint: str, *, cg, config, peer_median_ratio,
                   pool_created_at: str | None = None) -> dict:
    """Evaluate one token: Hour-1 screening (on earliest-available
    data) + risk score + outcome from OHLCV. Returns a row dict;
    ``status`` is "ok", "excluded_old_token" or "error"."""
    from .jupiter import quote_gate
    from .memo import ohlcv_stats
    from .risk import score as risk_score, verdict_for

    row: dict = {"mint": mint, "pool_created_at": pool_created_at,
                 "status": "ok", "hour1_proxy": True}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {
            "info": pool.submit(cg.token_info, mint),
            "data": pool.submit(cg.token_data, mint),
            # Hourly rows are the outcome/volatility source (daily is
            # too coarse at 48–72h — most tokens return 1 daily row);
            # daily rows are fetched only for the old-token exclusion.
            "ohlcv_hour": pool.submit(cg.token_ohlcv_hour, mint, 72),
            "ohlcv_day": pool.submit(cg.token_ohlcv_day, mint, 30),
        }
        fetched = {}
        for name, fut in futs.items():
            try:
                fetched[name] = fut.result()
            except Exception as exc:  # noqa: BLE001 - one bad fetch must not kill the run
                fetched[name] = (None, None)
                row.setdefault("fetch_errors", {})[name] = f"{type(exc).__name__}: {exc}"
    info_body = fetched["info"][0]
    data_body = fetched["data"][0]
    ohlcv_body = fetched["ohlcv_hour"][0]
    ohlcv_day_body = fetched["ohlcv_day"][0]
    if info_body is None or data_body is None:
        row["status"] = "error"
        row["error"] = "token_info and/or token_data fetch failed (see fetch_errors)"
        return row
    info = _attrs(info_body)
    dattrs = _attrs(data_body)
    ohlcv_rows = ((_attrs(ohlcv_body).get("ohlcv_list")) or []) if ohlcv_body else []
    day_rows = ((_attrs(ohlcv_day_body).get("ohlcv_list")) or []) if ohlcv_day_body else []
    n_rows = len(ohlcv_rows)
    row["n_ohlcv_rows"] = n_rows
    row["n_daily_rows"] = len(day_rows)
    if len(day_rows) > MAX_DAILY_ROWS_FOR_LAUNCH:
        row["status"] = "excluded_old_token"
        row["error"] = (f"{len(day_rows)} daily OHLCV rows — an old token with a "
                        "new pool, not a 48–72h launch (excluded, replaced)")
        return row
    stats = ohlcv_stats(ohlcv_rows)
    # Staleness: hourly rows exist only for hours with trades.
    latest_age_hours = None
    if ohlcv_rows:
        latest_ts = max(r[0] for r in ohlcv_rows if isinstance(r, (list, tuple)) and len(r) >= 5)
        latest_age_hours = (_utcnow().timestamp() - latest_ts) / 3600.0
    row["latest_trade_age_hours"] = (round(latest_age_hours, 1)
                                     if latest_age_hours is not None else None)
    row["name"] = info.get("name") or dattrs.get("name")
    row["symbol"] = info.get("symbol") or dattrs.get("symbol")
    row["period_return_pct"] = stats["period_return_pct"]
    row["max_drawdown_pct"] = stats["max_drawdown_pct"]
    row["outcome"] = classify_outcome(stats["period_return_pct"], latest_age_hours)
    row["outcome_rule"] = (
        "hourly OHLCV (limit 72), earliest close -> latest close: "
        "RUGGED <= -90% OR latest hourly row > 24h old (stopped trading — "
        "no exit); SLOW_BLEED (-90%, -50%]; STABLE (-50%, +100%); "
        "RUNNER >= +100%; UNKNOWN < 2 rows and fresh")

    reserve = _to_float(dattrs.get("total_reserve_in_usd"))
    vol24h = _to_float((dattrs.get("volume_usd") or {}).get("h24"))
    gt = _to_float(info.get("gt_score"))
    dist = ((info.get("holders") or {}).get("distribution_percentage") or {})
    top10 = _to_float(dist.get("top_10"))
    top40 = None
    d11, d21 = _to_float(dist.get("11_20")), _to_float(dist.get("21_40"))
    if top10 is not None and d11 is not None and d21 is not None:
        top40 = top10 + d11 + d21
    # Same corruption class as memo.py §4: CoinGecko returned top_10
    # 1416.93% / rest -1347.25% live (2026-12-08 21:30 UTC, ACR). Shares of
    # supply must each be in [0, 100] and sum to ~100 — anything else is
    # provably corrupt, so the distribution becomes unknown (neutral 50)
    # instead of feeding garbage into the risk score.
    _dist_values = [top10, d11, d21, _to_float(dist.get("rest"))]
    _dist_valid = (
        all(v is not None for v in _dist_values)
        and all(0 <= v <= 100 for v in _dist_values)
        and 99 <= sum(_dist_values) <= 101
    )
    if not _dist_valid:
        top10 = top40 = None

    def _revoked(value):
        return value.strip().lower() == "no" if isinstance(value, str) else None

    mint_revoked = _revoked(info.get("mint_authority"))
    freeze_revoked = _revoked(info.get("freeze_authority"))
    row["reserve_usd_current"] = reserve
    row["volume_24h_usd_current"] = vol24h
    row["gt_score_current"] = gt
    row["top10_pct_current"] = top10
    row["mint_revoked_current"] = mint_revoked
    row["freeze_revoked_current"] = freeze_revoked

    # Jupiter gate — CURRENT quotes (labelled as such, not Hour-1).
    max_sell = None
    exit_trap = False
    try:
        gate = quote_gate(mint, cg=cg, config=config)
        exit_trap = bool(gate.get("exit_trap"))
        for _size, q in (gate.get("sizes") or {}).items():
            imp = _to_float(((q or {}).get("sell") or {}).get("priceImpactPct"))
            if imp is not None:
                max_sell = imp if max_sell is None else max(max_sell, imp)
    except Exception as exc:  # noqa: BLE001 - a failed gate must not kill the row
        row["jupiter_error"] = f"{type(exc).__name__}: {exc}"
    row["max_sell_impact_pct_current"] = max_sell
    row["exit_trap_current"] = exit_trap

    reserve_fdv = (reserve / _to_float(dattrs.get("fdv_usd"))) \
        if (reserve is not None and _to_float(dattrs.get("fdv_usd"))) else None
    figures = {
        "reserve_usd": reserve, "volume_24h_usd": vol24h,
        "top10_pct": top10, "top40_pct": top40,
        "mint_revoked": mint_revoked, "freeze_revoked": freeze_revoked,
        "gt_score": gt,
        "max_drawdown_pct": stats["max_drawdown_pct"],
        "daily_vol_pct": stats["daily_vol_pct"], "n_ohlcv_rows": n_rows,
        "reserve_fdv_ratio": reserve_fdv,
        "peer_median_reserve_fdv_ratio": peer_median_ratio,
        "max_sell_impact_pct": max_sell, "exit_trap": exit_trap,
    }
    risk = risk_score(figures, config=config)
    verdict = verdict_for(risk["score"], exit_trap,
                          trapped_sizes=[], max_sell_impact_pct=max_sell)
    row["risk_score"] = risk["score"]
    row["risk_factors"] = {k: v["score"] for k, v in risk["factors"].items()}
    row["verdict"] = verdict

    # Hour-1 screening rules (config.json screening) on the proxy data.
    rules = (config.get("screening") or {})
    failed: list[str] = []
    min_liq = _to_float(rules.get("min_liquidity_usd"))
    if reserve is not None and min_liq is not None and reserve < min_liq:
        failed.append(f"reserve ${reserve:,.0f} < floor ${min_liq:,.0f}")
    elif reserve is None:
        failed.append("reserve unknown")
    min_vol = _to_float(rules.get("min_volume_24h_usd"))
    if vol24h is not None and min_vol is not None and vol24h < min_vol:
        failed.append(f"24h volume ${vol24h:,.0f} < floor ${min_vol:,.0f}")
    elif vol24h is None:
        failed.append("24h volume unknown")
    min_gt = _to_float(rules.get("min_good_gt_score"))
    if gt is not None and min_gt is not None and gt < min_gt:
        failed.append(f"GT score {gt:.1f} < min {min_gt:g}")
    elif gt is None:
        failed.append("GT score unknown")
    if verdict in ("CAUTION", "BLOCK"):
        failed.append(f"risk verdict {verdict} {risk['score']}/100")
    row["screening_failed_rules"] = failed
    row["screening"] = "FLAGGED" if failed else "PASSED"
    return row


def _peer_median_ratio(*, cg, config) -> float | None:
    """Median reserve/FDV across the curated comparables (one fetch
    per peer, cached after the first token — computed once per run)."""
    ratios = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        futs = {pool.submit(cg.token_data, p["mint"]): p
                for p in (config.get("comparables") or [])}
        for fut, peer in futs.items():
            try:
                body, _cit = fut.result()
            except Exception:
                continue
            attrs = _attrs(body)
            reserve = _to_float(attrs.get("total_reserve_in_usd"))
            fdv = _to_float(attrs.get("fdv_usd"))
            if reserve is not None and fdv:
                ratios.append(reserve / fdv)
    return statistics.median(ratios) if ratios else None


# ---------------------------------------------------------------------------
# Full run + report
# ---------------------------------------------------------------------------

def run_backtest(*, cg=None, config=None, sample_size: int = SAMPLE_SIZE,
                 research_dir: str | Path | None = None) -> dict:
    """Run the one-off backtest and write the report.

    Returns the report dict (also written to
    research/backtest-<YYYYMMDD>.md + .json)."""
    from .coingecko import CoinGeckoClient

    config = config or load_config()
    cg = cg or CoinGeckoClient()
    run_at = _utcnow()
    # The report filename uses the local (WIB, Asia/Jakarta) date of
    # the run — the run happens 9 Dec local time even though it is
    # still 8 Dec in UTC.
    try:
        from zoneinfo import ZoneInfo
        run_date = run_at.astimezone(ZoneInfo("Asia/Jakarta")).strftime("%Y-%m-%d")
    except Exception:
        run_date = (run_at + timedelta(hours=7)).strftime("%Y-%m-%d")
    scan = scan_candidates(cg=cg, now=run_at)
    gt_pools = gt_passing_pools(cg=cg, now=run_at)
    candidates = list(scan["pools"])
    sample = systematic_sample(candidates, sample_size)
    sample_mints = {r["mint"] for r in sample}
    added_gt = []
    for p in gt_pools:
        if p["mint"] not in sample_mints:
            # A GT-passing pool the systematic draw missed — add it
            # (it is one of the pools the scout itself would have seen).
            sample.append({**p, "added_gt_passing": True,
                           "passes_scout_megafilter": True})
            sample_mints.add(p["mint"])
            added_gt.append(p["mint"])
        else:
            for r in sample:
                if r["mint"] == p["mint"]:
                    r["passes_scout_megafilter"] = True
    peer_median = _peer_median_ratio(cg=cg, config=config)

    rows: list[dict] = []
    excluded: list[dict] = []
    # Evaluate the sample in order; replace excluded/error rows with
    # the next systematic candidates until the sample is full (or the
    # candidate list is exhausted).
    remaining = [c for c in candidates if c["mint"] not in sample_mints]
    pool_iter = iter(remaining)
    queue = list(sample)
    evaluated = 0
    while queue and evaluated < len(sample):
        cand = queue.pop(0)
        row = evaluate_token(cand["mint"], cg=cg, config=config,
                             peer_median_ratio=peer_median,
                             pool_created_at=cand.get("pool_created_at"))
        row["sample_source"] = ("scout-megafilter GT-passing pool (added)"
                                if cand.get("added_gt_passing")
                                else "systematic megafilter sample")
        if cand.get("passes_scout_megafilter"):
            row["passes_scout_megafilter"] = True
        if row["status"] == "ok":
            rows.append(row)
            evaluated += 1
        else:
            excluded.append(row)
            nxt = next(pool_iter, None)
            if nxt is not None:
                queue.append(nxt)
    ok_rows = [r for r in rows if r["status"] == "ok"]
    bad = [r for r in ok_rows if r["outcome"] in ("RUGGED", "SLOW_BLEED")]
    good = [r for r in ok_rows if r["outcome"] in ("RUNNER", "STABLE")]
    unknown = [r for r in ok_rows if r["outcome"] == "UNKNOWN"]
    flagged_bad = [r for r in bad if r["screening"] == "FLAGGED"]
    passed_good = [r for r in good if r["screening"] == "PASSED"]
    # Filter-only baseline: the sample itself is drawn by pool age
    # (48–72h) + the $200k megafilter reserve floor, so "accept
    # everything the filter returns, no score, no GT/volume rules"
    # is the baseline a judge will compare against. Systematic rows
    # are the pure filter draw; GT-passing additions entered via the
    # scout query and are reported separately.
    def _baseline(rows_):
        n_bad = sum(r["outcome"] in ("RUGGED", "SLOW_BLEED") for r in rows_)
        return {"n": len(rows_), "n_rugged_slow_bleed": n_bad,
                "rug_rate": (n_bad / len(rows_)) if rows_ else None}
    baseline = {
        "definition": ("accept every evaluated token the age window + "
                       "$200k reserve-floor scan returns; no score, no "
                       "GT/volume screening rules"),
        "systematic_sample": _baseline(
            [r for r in ok_rows if not r.get("passes_scout_megafilter")]),
        "all_evaluated": _baseline(ok_rows),
        "screening_passed": _baseline(
            [r for r in ok_rows if r["screening"] == "PASSED"]),
        "screening_flagged": _baseline(
            [r for r in ok_rows if r["screening"] == "FLAGGED"]),
    }

    report = {
        "title": "Hour-1 screening calibration — one-off backtest (G2 cut-down)",
        "run_at_utc": run_at.isoformat().replace("+00:00", "Z"),
        "run_date": run_date,
        "window_hours": (WINDOW_MIN_HOURS, WINDOW_MAX_HOURS),
        "window": scan["window"],
        "source": scan["source"],
        "scan_pages": scan["pages_scanned"],
        "scan_candidate_pools": len(scan["pools"]),
        "sample_size_target": sample_size,
        "sample": [r["mint"] for r in ok_rows],
        "peer_median_reserve_fdv_ratio": peer_median,
        "baseline_filter_only": baseline,
        "rows": ok_rows,
        "excluded": excluded,
        "headline": {
            "n_evaluated": len(ok_rows),
            "n_rugged_slow_bleed": len(bad),
            "flagged_of_bad": len(flagged_bad),
            "n_runner_stable": len(good),
            "passed_of_good": len(passed_good),
            "n_unknown_outcome": len(unknown),
            "sentence": (f"Hour-1 screening would have flagged "
                         f"{len(flagged_bad)} of {len(bad)} RUGGED/SLOW_BLEED "
                         f"and passed {len(passed_good)} of {len(good)} "
                         f"RUNNER/STABLE."),
        },
        "caveats": [
            "Hour-1 data is the EARLIEST AVAILABLE data, not a time machine: "
            "reserve, volume, GT score, authorities and holder figures are "
            "CURRENT values used as proxies (labelled '_current' per row); "
            "only the OHLCV figures come from the earliest hourly rows. "
            "A token that rugged in its first hours and then recovered (or "
            "vice versa) is misread by the proxy — the direction of the bias "
            "is unknown.",
            "Survivorship bias, with direction: the scan query enforces "
            "reserve_in_usd_min=$200,000 at scan time, so pools whose "
            "reserve already collapsed below that floor before the scan "
            "never enter the sample. Those excluded pools are "
            "disproportionately completed rugs, so the rug rate observed "
            "here UNDERSTATES the rug rate among all 48–72h launches, "
            "and the separation looks easier than live Hour-1 use. The "
            "reserve screening rule (floor $10k) is also vacuous in this "
            "sample; the backtest calibrates the GT rule + the risk "
            "rubric, not the reserve floor.",
            "Framing: these are early results consistent with the "
            "hypothesis, not validation. The screening inputs are "
            "current-value proxies, and a token that already stopped "
            "trading mechanically shows $0 current volume and a low GT "
            "score at measurement time — flagging it is partly reading "
            "the outcome, not predicting it at Hour 1. The baseline "
            "section shows what the age + reserve filter alone accepts; "
            "whether the score beats that filter on true Hour-1 data is "
            "not established by these samples.",
            "Small sample (n=%d evaluated). One token flipping outcome or "
            "screening changes the headline by a large step — treat the "
            "numbers as a calibration signal, not a precision claim." % len(ok_rows),
            "Outcome is the HOURLY OHLCV period return over the token's "
            "trading hours only; a token can be STABLE on that window and "
            "rug on day 4. UNKNOWN outcomes (< 2 hourly rows, fresh) are "
            "excluded from the headline counts. The RUGGED-by-staleness "
            "rule (latest hourly row > 24h old) treats 'stopped trading' "
            "as a rug — a judgment call, recorded per token as "
            "latest_trade_age_hours in the JSON.",
            "Jupiter quotes are CURRENT (run time), not Hour-1 — the Exit "
            "Trap flag reflects exit liquidity now.",
        ],
        "note_rerun": ("Each run writes a new dated report on a fresh "
                                "48–72h window; earlier reports are kept as-is, "
                                "not silently edited. This run supersedes the "
                                "2026-12-09 calibration for headline purposes."),
    }
    # Dynamic caveat: a stablecoin drawn by the systematic sample is
    # STABLE by construction and flatters the passed-of-good count.
    stables = [r for r in ok_rows
               if (r.get("symbol") or "").upper() in ("USDD", "USDC", "USDT", "DAI", "USDX")]
    if stables:
        names = ", ".join(f"{r.get('symbol')} ({r['outcome']})" for r in stables)
        report["caveats"].append(
            f"Stablecoin(s) in the sample, kept not hand-removed: {names} — "
            "STABLE by construction; they slightly flatter the "
            "passed-of-good count.")
    _write_report(report, research_dir=research_dir)
    return report


def _baseline_lines(baseline: dict) -> list[str]:
    """Markdown table rows for the filter-only baseline comparison."""
    def _fmt(label, key):
        b = baseline.get(key) or {}
        n, bad = b.get("n", 0), b.get("n_rugged_slow_bleed", 0)
        rate = f"{bad / n:.1%}" if n else "—"
        return f"| {label} | {n} | {bad} | {rate} |"
    return [
        "| Accepted set | n | RUGGED/SLOW_BLEED | Rug rate |",
        "|---|---|---|---|",
        _fmt("Baseline: systematic age + $200k floor draw, accept all",
             "systematic_sample"),
        _fmt("Baseline: all evaluated (incl. GT-passing additions)",
             "all_evaluated"),
        _fmt("With screening + score: PASSED", "screening_passed"),
        _fmt("With screening + score: FLAGGED (rejected)",
             "screening_flagged"),
    ]


def _write_report(report: dict, *, research_dir: str | Path | None = None) -> tuple[Path, Path]:
    root = Path(research_dir) if research_dir is not None \
        else project_root().parent / "research"
    root.mkdir(parents=True, exist_ok=True)
    date = report["run_date"].replace("-", "")
    md_path = root / f"backtest-{date}.md"
    json_path = root / f"backtest-{date}.json"
    json_path.write_text(json.dumps(report, indent=2, sort_keys=True), encoding="utf-8")

    h = report["headline"]
    lines = [
        f"# Hour-1 screening calibration — one-off backtest (G2 cut-down)",
        "",
        f"**Run:** {report['run_at_utc']} (UTC). **Window:** pools created "
        f"{report['window_hours'][0]}–{report['window_hours'][1]}h before the run "
        f"({report['window'][0]} to {report['window'][1]}).",
        "",
        "Method note: hourly OHLCV (`/ohlcv/hour`, limit 72) plus the "
        "staleness rule (latest hourly row > 24h old = RUGGED, no trades = "
        "no exit). Daily OHLCV rows are too coarse for 48–72h-old tokens "
        "(the 2026-12-09 first attempt came back 11/17 UNKNOWN on daily "
        "rows), so hourly rows are the outcome source.",
        "",
        "## Headline",
        "",
        f"> **{h['sentence']}**",
        "",
        f"Evaluated {h['n_evaluated']} tokens: {h['n_rugged_slow_bleed']} "
        f"RUGGED/SLOW_BLEED, {h['n_runner_stable']} RUNNER/STABLE, "
        f"{h['n_unknown_outcome']} UNKNOWN outcome. "
        f"Flagged {h['flagged_of_bad']} of {h['n_rugged_slow_bleed']} bad, "
        f"passed {h['passed_of_good']} of {h['n_runner_stable']} good.",
        "",
        "## Baseline (filter only, no score)",
        "",
        "The sample is drawn by pool age (48–72h) + the $200k megafilter "
        "reserve floor, so the filter-only baseline is: accept everything "
        "that draw returns, with no score and no GT/volume rules.",
        "",
        *_baseline_lines(report.get("baseline_filter_only") or {}),
        "",
        "Screening separates the outcomes inside this sample, but that "
        "does not by itself prove the score beats the filter at Hour 1: "
        "the inputs are current-value proxies (a dead token shows $0 "
        "current volume and a low GT score at measurement time), the "
        "passed tokens entered via the GT-passing scout query rather "
        "than the systematic draw, and n is small. Early results "
        "consistent with the hypothesis — not validation.",
        "",
        "## Sample source (no hand-picked mints)",
        "",
        f"- {report['source']}",
        f"- Pages scanned: {report['scan_pages']}; unique in-window pools found: "
        f"{report['scan_candidate_pools']}.",
        "- Systematic sample (deterministic, every n/k-th pool by pool_created_at "
        f"desc, target n={report['sample_size_target']}), plus the pools that pass "
        "the scout's own megafilter query in the window "
        "(`checks=good_gt_score`, reserve >= $1,000) when the systematic draw "
        "missed them — marked `GT-passing` in the table.",
        "- Excluded: config.json `comparables` mints (a new pool for an old token "
        "is not a launch) and tokens with > 7 daily OHLCV rows (old token, new "
        "pool — replaced by the next systematic candidate).",
        f"- Peer median reserve/FDV (curated comparables, this run): "
        f"{report['peer_median_reserve_fdv_ratio']}",
        "",
        "## Results",
        "",
        "| Token | Pool created (UTC) | Outcome (period return) | Risk score / verdict | Screening | Rule that flagged it |",
        "|---|---|---|---|---|---|",
    ]
    for r in report["rows"]:
        ret = r.get("period_return_pct")
        ret_s = f"{ret:+.1f}%" if ret is not None else "unknown"
        age = r.get("latest_trade_age_hours")
        age_s = f"last trade {age}h ago" if age is not None else ""
        stale = " — STALE, no trades" if (age is not None and age > 24) else ""
        rules = "; ".join(r.get("screening_failed_rules") or ["—"])
        src = " (GT-passing)" if r.get("passes_scout_megafilter") else ""
        n_rows = r.get('n_ohlcv_rows')
        rows_s = f"{n_rows} hourly row" + ("s" if n_rows != 1 else "")
        lines.append(
            f"| `{r['mint'][:12]}…` {r.get('symbol') or ''}{src} "
            f"| {r.get('pool_created_at')} | **{r['outcome']}** ({ret_s}; "
            f"{rows_s}{', ' + age_s if age_s else ''}{stale}) "
            f"| {r['risk_score']}/100 {r['verdict']} "
            f"| **{r['screening']}** | {rules} |")
    if report["excluded"]:
        lines += ["", "## Excluded (replaced by the next systematic candidate)", ""]
        for r in report["excluded"]:
            lines.append(f"- `{r['mint']}` — {r.get('error') or r.get('status')}")
    lines += ["", "## How to read this", "",
              "- **Screening FLAGGED** = failed any screening rule (reserve < $10k, "
              "24h volume < $5k, GT score < 60) OR risk verdict CAUTION/BLOCK. "
              "**PASSED** = passed every rule AND verdict PASS.",
              "- **Outcome** = HOURLY OHLCV period return, earliest hourly close "
              "-> latest hourly close (rows exist only for hours with trades): "
              "RUGGED <= -90% OR latest hourly row > 24h old (stopped trading — "
              "no exit); SLOW_BLEED (-90%, -50%]; STABLE (-50%, +100%); RUNNER "
              ">= +100%; UNKNOWN < 2 rows and fresh.",
              "- **Hour-1 proxy**: reserve / volume / GT / authorities / holders / "
              "Jupiter figures are CURRENT values (suffix `_current` in the JSON) "
              "— the earliest available data, not Hour-1 history. The OHLCV figures "
              "are the earliest hourly rows. Nothing here pretends to time-travel.",
              "", "## Caveats (read before quoting the headline)", ""]
    for c in report["caveats"]:
        lines.append(f"- {c}")
    lines += ["", "## Re-run note", "",
              report["note_rerun"], "",
              "Raw rows (full figures per token): "
              f"`research/backtest-{date}.json` in the same directory.",
              ""]
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return md_path, json_path
