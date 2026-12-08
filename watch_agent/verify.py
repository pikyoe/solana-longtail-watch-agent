"""Per-figure verification — ``agent verify <mint>`` (G4).

Design.md memo §10 + references §3 G4: every memo figure links to
its raw JSON snapshot, and this command re-reads the memo snapshot
for a mint and diffs each printed figure against the raw fetch JSON
stored next to it (``memos/<mint>/<timestamp>*.json`` — the
per-endpoint snapshots written by the CoinGecko/Jupiter clients
during the memo build).

What it checks (each reported OK / MISMATCH / SKIP):
  price_usd, fdv_usd, market_cap_usd, total_reserve_in_usd,
  volume_24h_usd — memo ``price_liquidity`` vs the raw token_data
  body (``/onchain/.../tokens/{mint}?include=top_pools``);
  gt_score, mint_authority revoked, freeze_authority revoked,
  top-10 holder share, holder count — memo ``security`` /
  ``holders`` vs the raw token_info body;
  OHLCV rows — memo ``volatility.n_rows`` vs the raw ohlcv_list
  length;
  risk score — recomputed from the memo's own figures with the
  published rubric (``risk.score``) vs the memo's printed score;
  verdict — recomputed from the score + Exit Trap override
  (``risk.verdict_for``) vs the memo's printed verdict.

Raw-snapshot matching: for each endpoint, the raw file whose
filename timestamp is closest to the memo's ``built_at`` (within
300s, preferring a fetch at or before the build) is used. A figure
whose raw snapshot is missing is reported SKIP — never silently
treated as OK, and never treated as a mismatch. A failed read is
never treated as a fact: it is a SKIP with the reason.

No network is used: everything is read from files already on disk.
Exit code for the CLI: 0 when every checked figure is OK (SKIPs
allowed, reported), 1 when any figure MISMATCHes, 2 when no memo
snapshot exists for the mint.
"""

from __future__ import annotations

import json
import math
import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import project_root
from .snapshots import list_snapshots, read_snapshot

# Raw snapshots within this many seconds of the memo build count as
# "the fetch this memo was built from".
MATCH_WINDOW_SECONDS = 300

_REL_TOL = 1e-6


def _to_float(value):
    """Coerce a figure that may arrive as a string (all onchain
    ``price_usd`` values do, and ``total_reserve_in_usd`` is a 100+
    digit decimal string) to float; None stays None."""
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


def _parse_ts(path: Path) -> int | None:
    """Epoch seconds from a snapshot filename stem (``<ts>`` or
    ``<ts>-N``)."""
    m = re.match(r"^(\d+)", path.stem)
    return int(m.group(1)) if m else None


def _iso_to_epoch(value: str | None) -> int | None:
    if not isinstance(value, str):
        return None
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    except ValueError:
        return None


def find_memo_snapshot(mint: str, *, base_dir: str | Path | None = None):
    """Newest memo snapshot (payload with a ``"memo"`` key) for a
    mint. Returns (path, payload) or (None, None)."""
    root = Path(base_dir) if base_dir is not None else project_root() / "memos"
    for path in list_snapshots(mint, base_dir=root):
        try:
            payload = read_snapshot(path)
        except Exception:
            continue
        if isinstance(payload, dict) and isinstance(payload.get("memo"), dict):
            return path, payload
    return None, None


def _raw_bodies(mint: str, *, base_dir: str | Path | None = None) -> list[dict]:
    """All per-endpoint raw snapshots for a mint:
    [{path, ts, endpoint, body}]. Memo snapshots are skipped."""
    root = Path(base_dir) if base_dir is not None else project_root() / "memos"
    out = []
    for path in list_snapshots(mint, base_dir=root):
        ts = _parse_ts(path)
        if ts is None:
            continue
        try:
            payload = read_snapshot(path)
        except Exception:
            continue
        if not isinstance(payload, dict) or "memo" in payload:
            continue
        endpoint = payload.get("endpoint")
        if not isinstance(endpoint, str):
            continue
        out.append({"path": path, "ts": ts, "endpoint": endpoint,
                    "body": payload.get("body")})
    return out


def _match_raw(raws: list[dict], memo_ts: int | None, endpoint_substr: str):
    """The raw snapshot for one endpoint closest to the memo build.
    Returns the entry or None when nothing is within the window."""
    cands = [r for r in raws if endpoint_substr in r["endpoint"]]
    if not cands:
        return None
    if memo_ts is None:
        return cands[0]
    within = [r for r in cands if abs(r["ts"] - memo_ts) <= MATCH_WINDOW_SECONDS]
    if not within:
        return None
    # Prefer a fetch at/before the build; break ties by closeness.
    within.sort(key=lambda r: (r["ts"] > memo_ts, abs(r["ts"] - memo_ts)))
    return within[0]


def _attrs(body):
    if not isinstance(body, dict):
        return {}
    return ((body.get("data") or {}).get("attributes") or {})


def _close(memo_value, raw_value) -> bool:
    """Numeric closeness (relative tolerance); None == None counts
    as close; a missing side is never close."""
    if memo_value is None and raw_value is None:
        return True
    if memo_value is None or raw_value is None:
        return False
    if isinstance(memo_value, bool) or isinstance(raw_value, bool):
        return memo_value is raw_value
    try:
        return math.isclose(float(memo_value), float(raw_value),
                            rel_tol=_REL_TOL, abs_tol=1e-12)
    except (TypeError, ValueError):
        return memo_value == raw_value


def _fmt(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return f"{value:.8g}"
    return str(value)


def verify_memo(mint: str, *, snapshot_path: str | Path | None = None,
                base_dir: str | Path | None = None) -> dict:
    """Verify one memo snapshot's figures against its raw JSON.

    ``snapshot_path`` pins a specific memo snapshot (the demo path);
    otherwise the newest memo snapshot for the mint is used.
    Returns {"mint", "snapshot", "built_at", "checks": [...],
    "n_ok", "n_mismatch", "n_skip", "ok": bool} where ok is True
    when no check MISMATCHed. Raises FileNotFoundError when no memo
    snapshot exists for the mint.
    """
    root = Path(base_dir) if base_dir is not None else project_root() / "memos"
    if snapshot_path is not None:
        payload = read_snapshot(snapshot_path)
        snap_path = Path(snapshot_path)
        if not isinstance(payload, dict) or not isinstance(payload.get("memo"), dict):
            raise ValueError(f"not a memo snapshot: {snapshot_path}")
    else:
        snap_path, payload = find_memo_snapshot(mint, base_dir=root)
        if payload is None:
            raise FileNotFoundError(
                f"no memo snapshot found for {mint} under memos/ — "
                "run a live `agent memo` first")
    memo = payload["memo"]
    memo_ts = _iso_to_epoch(memo.get("built_at")) or _parse_ts(snap_path)
    raws = _raw_bodies(mint, base_dir=root)

    checks: list[dict] = []

    def check(figure: str, memo_value, raw_value, source: str | None,
              *, boolean: bool = False):
        if source is None:
            checks.append({"figure": figure, "memo": _fmt(memo_value),
                           "raw": "no raw snapshot found",
                           "source": None, "status": "SKIP"})
            return
        if boolean:
            ok = memo_value == raw_value
        else:
            ok = _close(memo_value, raw_value)
        checks.append({"figure": figure, "memo": _fmt(memo_value),
                       "raw": _fmt(raw_value), "source": source,
                       "status": "OK" if ok else "MISMATCH"})

    # -- token_data figures -------------------------------------------
    data_raw = _match_raw(
        raws, memo_ts,
        f"/onchain/networks/solana/tokens/{mint}?include=top_pools")
    data_attrs = _attrs(data_raw["body"]) if data_raw else {}
    pl = memo.get("price_liquidity") or {}
    vol24_raw = _to_float((data_attrs.get("volume_usd") or {}).get("h24"))
    for figure, memo_value, raw_value in (
        ("price_usd", pl.get("price_usd"), _to_float(data_attrs.get("price_usd"))),
        ("fdv_usd", pl.get("fdv_usd"), _to_float(data_attrs.get("fdv_usd"))),
        ("market_cap_usd", pl.get("market_cap_usd"), _to_float(data_attrs.get("market_cap_usd"))),
        ("total_reserve_in_usd", pl.get("total_reserve_usd"),
         _to_float(data_attrs.get("total_reserve_in_usd"))),
        ("volume_24h_usd", pl.get("volume_24h_usd"), vol24_raw),
    ):
        check(figure, memo_value, raw_value,
              data_raw["endpoint"] if data_raw else None)

    # -- token_info figures -------------------------------------------
    info_raw = _match_raw(
        raws, memo_ts, f"/onchain/networks/solana/tokens/{mint}/info")
    info_attrs = _attrs(info_raw["body"]) if info_raw else {}
    sec = memo.get("security") or {}
    holders = memo.get("holders") or {}
    dist = ((info_attrs.get("holders") or {}).get("distribution_percentage") or {})

    def _revoked(value):
        if isinstance(value, str):
            return value.strip().lower() == "no"
        return None

    info_src = info_raw["endpoint"] if info_raw else None
    check("gt_score", sec.get("gt_score"), _to_float(info_attrs.get("gt_score")), info_src)
    if info_raw and "mint_authority" in info_attrs:
        check("mint_authority_revoked", sec.get("mint_revoked"),
              _revoked(info_attrs.get("mint_authority")), info_src, boolean=True)
    else:
        check("mint_authority_revoked", sec.get("mint_revoked"), None, None)
    if info_raw and "freeze_authority" in info_attrs:
        check("freeze_authority_revoked", sec.get("freeze_revoked"),
              _revoked(info_attrs.get("freeze_authority")), info_src, boolean=True)
    else:
        check("freeze_authority_revoked", sec.get("freeze_revoked"), None, None)
    check("top10_holders_pct",
          (holders.get("distribution") or {}).get("top_10_pct"),
          _to_float(dist.get("top_10")), info_src)
    check("holder_count", holders.get("count"),
          (info_attrs.get("holders") or {}).get("count"), info_src)

    # -- OHLCV rows ----------------------------------------------------
    ohlcv_raw = _match_raw(
        raws, memo_ts, f"/onchain/networks/solana/tokens/{mint}/ohlcv/day")
    ohlcv_attrs = _attrs(ohlcv_raw["body"]) if ohlcv_raw else {}
    rows = ohlcv_attrs.get("ohlcv_list") or []
    check("ohlcv_day_rows", (memo.get("volatility") or {}).get("n_rows"),
          len(rows) if ohlcv_raw else None,
          ohlcv_raw["endpoint"] if ohlcv_raw else None)

    # -- risk score + verdict, recomputed from the memo's figures -----
    from .risk import score as risk_score, verdict_for

    risk = memo.get("risk") or {}
    figures = {
        "reserve_usd": pl.get("total_reserve_usd"),
        "volume_24h_usd": pl.get("volume_24h_usd"),
        "top10_pct": (holders.get("distribution") or {}).get("top_10_pct"),
        "top40_pct": (holders.get("distribution") or {}).get("top_40_pct"),
        "mint_revoked": sec.get("mint_revoked"),
        "freeze_revoked": sec.get("freeze_revoked"),
        "gt_score": sec.get("gt_score"),
        "max_drawdown_pct": (memo.get("volatility") or {}).get("max_drawdown_pct"),
        "daily_vol_pct": (memo.get("volatility") or {}).get("daily_vol_pct"),
        "n_ohlcv_rows": (memo.get("volatility") or {}).get("n_rows"),
        "reserve_fdv_ratio": (
            (pl.get("total_reserve_usd") / pl.get("fdv_usd"))
            if (pl.get("total_reserve_usd") is not None and pl.get("fdv_usd")) else None),
        "peer_median_reserve_fdv_ratio": (
            (memo.get("comparables") or {}).get("peer_median_reserve_fdv_ratio")),
        "max_sell_impact_pct": (memo.get("execution_gate") or {}).get("max_sell_impact_pct"),
        "exit_trap": bool((memo.get("execution_gate") or {}).get("exit_trap")),
    }
    recomputed = risk_score(figures)
    check("risk_score_0_100", risk.get("score"), recomputed["score"],
          "risk.score (published rubric, recomputed from the memo's figures)")
    gate = memo.get("execution_gate") or {}
    recomputed_verdict = verdict_for(
        recomputed["score"], bool(gate.get("exit_trap")),
        trapped_sizes=gate.get("exit_trap_sizes_usd"),
        max_sell_impact_pct=gate.get("max_sell_impact_pct"))
    check("verdict", memo.get("verdict"), recomputed_verdict,
          "risk.verdict_for (bands + Exit Trap override)", boolean=True)

    n_ok = sum(1 for c in checks if c["status"] == "OK")
    n_mismatch = sum(1 for c in checks if c["status"] == "MISMATCH")
    n_skip = sum(1 for c in checks if c["status"] == "SKIP")
    return {
        "mint": mint,
        "snapshot": str(snap_path),
        "built_at": memo.get("built_at"),
        "verdict": memo.get("verdict"),
        "score": risk.get("score"),
        "checks": checks,
        "n_ok": n_ok,
        "n_mismatch": n_mismatch,
        "n_skip": n_skip,
        "ok": n_mismatch == 0,
    }


def verify_one_figure(mint: str, figure: str, *, snapshot_path=None,
                      base_dir=None) -> dict | None:
    """One figure's check from ``verify_memo`` (the demo's G4 step),
    or None when that figure is not among the checks."""
    result = verify_memo(mint, snapshot_path=snapshot_path, base_dir=base_dir)
    for c in result["checks"]:
        if c["figure"] == figure:
            return {**c, "snapshot": result["snapshot"],
                    "built_at": result["built_at"]}
    return None
