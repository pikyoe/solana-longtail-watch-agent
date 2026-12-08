"""Scout — megafilter screening + daily brief (the headline mode).

Design.md role: Scout brief [NEW] — ``scout.py``.
``agent scout`` (foreground command + cron on the cloud VM, every 6h):
megafilter screens new Solana pools against the published rules in
config.json (good_gt_score, liquidity floor, age, volume floor) →
each pass gets a memo (same pipeline) → daily brief: flagged pools
with verdict + one-line reason each, plus what was screened OUT and
why (evidence of judgment).

Seeded runs start the evening of Day 2 (11 Dec) so the 13–14 Dec
demo shows a real 2–3 day brief history, including any overnight
score move.

Screening notes (live-verified against megafilter output):
  - megafilter returns NO per-pool GT score and NO symbol (``included``
    is empty; the base-token mint comes from
    ``relationships.base_token.data.id`` as ``solana_<mint>``). The
    ``checks=good_gt_score`` filter runs server-side; the config's
    min-GT-60 rule is enforced at the memo stage, from the memo's
    ``security.gt_score`` — a pool whose memo GT < 60 is recorded as
    screened out with that reason.
  - Pool age, reserve and 24h volume ARE in the pool attributes and
    are screened client-side, with the reason recorded per pool.

Idempotency: a run writes ``briefs/<YYYY-MM-DD>.json`` / ``.md`` —
re-running the same day overwrites the same files (same date, same
shape), never appends a duplicate brief. Full memos are capped
(``MAX_FULL_MEMOS_PER_RUN`` = 5): further passing pools are listed
as deferred with the reason, not silently dropped.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from . import load_config, project_root

MAX_FULL_MEMOS_PER_RUN = 5

MEGAFILTER_PARAMS = {
    "networks": "solana",
    "checks": "good_gt_score",
    "sort": "pool_created_at_desc",
}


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


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_created_at(value):
    if not isinstance(value, str):
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def extract_pool(pool: dict) -> dict:
    """Normalise one megafilter pool entry.

    Returns {mint, pool_address, name, dex, reserve_usd,
    volume_24h_usd, fdv_usd, pool_created_at, age_hours}.
    The mint comes from ``relationships.base_token.data.id``
    (``solana_<mint>``); ``included`` is empty for megafilter, so no
    symbol is available at this stage — the memo resolves it.
    """
    attrs = (pool or {}).get("attributes") or {}
    rels = (pool or {}).get("relationships") or {}
    base_id = ((rels.get("base_token") or {}).get("data") or {}).get("id") or ""
    mint = base_id[len("solana_"):] if base_id.startswith("solana_") else base_id
    created = _parse_created_at(attrs.get("pool_created_at"))
    now = datetime.now(timezone.utc)
    age_hours = (now - created).total_seconds() / 3600.0 if created else None
    return {
        "mint": mint,
        "pool_address": attrs.get("address"),
        "name": attrs.get("name"),
        "dex": ((rels.get("dex") or {}).get("data") or {}).get("id"),
        "reserve_usd": _to_float(attrs.get("reserve_in_usd")),
        "volume_24h_usd": _to_float((attrs.get("volume_usd") or {}).get("h24")),
        "fdv_usd": _to_float(attrs.get("fdv_usd")),
        "pool_created_at": attrs.get("pool_created_at"),
        "age_hours": age_hours,
    }


def screen_pools(*, pools: list[dict], rules: dict) -> tuple[list[dict], list[dict]]:
    """Split pools into (passed, screened_out) per config screening rules.

    Rules (config.json ``screening``): min_liquidity_usd,
    min_volume_24h_usd, min_pool_age_hours, max_pool_age_hours.
    (min_good_gt_score is enforced at the memo stage — megafilter
    carries no per-pool GT score; see module docstring.)
    Each screened-out pool carries its reasons (evidence of
    judgment). Pools with no mint are screened out, never passed.
    """
    rules = rules or {}
    min_liq = _to_float(rules.get("min_liquidity_usd"))
    min_vol = _to_float(rules.get("min_volume_24h_usd"))
    min_age = _to_float(rules.get("min_pool_age_hours"))
    max_age = _to_float(rules.get("max_pool_age_hours"))
    passed, screened_out = [], []
    for raw in pools or []:
        pool = extract_pool(raw)
        reasons = []
        if not pool["mint"]:
            reasons.append("no base-token mint in pool relationships")
        if pool["reserve_usd"] is None:
            reasons.append("reserve unknown")
        elif min_liq is not None and pool["reserve_usd"] < min_liq:
            reasons.append(f"reserve ${_to_float(pool['reserve_usd']):,.0f} < floor ${min_liq:,.0f}")
        if pool["volume_24h_usd"] is None:
            reasons.append("24h volume unknown")
        elif min_vol is not None and pool["volume_24h_usd"] < min_vol:
            reasons.append(f"24h volume ${pool['volume_24h_usd']:,.0f} < floor ${min_vol:,.0f}")
        if pool["age_hours"] is None:
            reasons.append("pool age unknown")
        else:
            if min_age is not None and pool["age_hours"] < min_age:
                reasons.append(f"pool age {pool['age_hours']:.1f}h < min {min_age:g}h (too fresh to judge)")
            if max_age is not None and pool["age_hours"] > max_age:
                reasons.append(f"pool age {pool['age_hours']:.1f}h > max {max_age:g}h (no longer new)")
        if reasons:
            screened_out.append({**pool, "screened_out_reasons": reasons})
        else:
            passed.append(pool)
    return passed, screened_out


def _one_line_reason(memo: dict) -> str:
    reasons = memo.get("verdict_reasons") or []
    if reasons:
        return reasons[0].get("text") or ""
    risk = memo.get("risk") or {}
    return f"Score {risk.get('score')}/100 (our computation), no reason recorded."


def write_brief(*, flagged: list[dict], screened_out: list[dict],
                deferred: list[dict] | None = None,
                date: str | None = None, rules: dict | None = None,
                screened_total: int | None = None,
                briefs_dir: str | Path | None = None,
                run_at: str | None = None) -> tuple[Path, Path]:
    """Write the daily brief (JSON + Markdown) for one scout run.

    Flagged pools carry verdict + one-line reason each; screened-out
    pools carry their reasons; deferred pools passed screening but
    got no full memo (per-run cap). Returns (json_path, md_path).
    The filename is the brief date, so re-runs are idempotent.
    """
    root = Path(briefs_dir) if briefs_dir is not None else project_root() / "briefs"
    date = date or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    run_at = run_at or _utcnow_iso()
    deferred = deferred or []
    brief = {
        "date": date,
        "run_at": run_at,
        "rules": rules or {},
        "screened_total": screened_total if screened_total is not None else len(flagged) + len(screened_out) + len(deferred),
        "flagged_count": len(flagged),
        "screened_out_count": len(screened_out),
        "deferred_count": len(deferred),
        "flagged": flagged,
        "screened_out": screened_out,
        "deferred": deferred,
    }
    root.mkdir(parents=True, exist_ok=True)
    json_path = root / f"{date}.json"
    json_path.write_text(json.dumps(brief, indent=2, sort_keys=True), encoding="utf-8")

    lines = [f"# Scout brief — {date}", "",
             f"Run at {run_at}. Screening rules (config.json): "
             + (", ".join(f"{k}={v}" for k, v in sorted((rules or {}).items())
                          if not str(k).startswith("_")) or "none recorded"),
             f"Screened {brief['screened_total']} pools: "
             f"{len(flagged)} flagged, {len(screened_out)} screened out, "
             f"{len(deferred)} deferred (memo cap).", ""]
    lines.append("## Flagged pools")
    if flagged:
        for f in flagged:
            lines.append(
                f"- **{f.get('name') or f.get('symbol') or f['mint'][:8]}** "
                f"(`{f['mint']}`) — **{f.get('verdict')}** "
                f"{f.get('score')}/100: {f.get('reason') or ''} "
                f"[memo]({f.get('snapshot_ref') or ''})")
    else:
        lines.append("- None — no pool passed screening this run.")
    lines.append("")
    lines.append("## Screened out (and why)")
    if screened_out:
        for p in screened_out:
            reasons = "; ".join(p.get("screened_out_reasons") or ["no reason recorded"])
            lines.append(f"- `{p.get('mint') or p.get('pool_address') or '?'}` "
                         f"({p.get('name') or 'unnamed pool'}): {reasons}")
    else:
        lines.append("- None.")
    lines.append("")
    lines.append("## Deferred (passed screening, no full memo — cap reached)")
    if deferred:
        for p in deferred:
            lines.append(f"- `{p.get('mint')}` ({p.get('name') or 'unnamed pool'}): "
                         f"{p.get('reason') or 'memo deferred (cap)'}")
    else:
        lines.append("- None.")
    lines.append("")
    md_path = root / f"{date}.md"
    md_path.write_text("\n".join(lines), encoding="utf-8")
    return json_path, md_path


def run_scout(*, config: dict | None = None,
              briefs_dir: str | Path | None = None,
              max_memos: int = MAX_FULL_MEMOS_PER_RUN,
              cg=None) -> dict:
    """One scout run: megafilter → screen → memos (capped) → brief.

    Returns the brief dict (also written to briefs/<date>.json/.md).
    A memo whose GT score is below the config minimum is recorded
    as screened out at the memo stage, with that reason.
    """
    from .memo import build_memo

    config = config or load_config()
    rules = (config.get("screening") or {})
    min_gt = _to_float(rules.get("min_good_gt_score"))
    if cg is None:
        from .coingecko import CoinGeckoClient
        cg = CoinGeckoClient()
    params = dict(MEGAFILTER_PARAMS)
    if rules.get("min_liquidity_usd") is not None:
        params["reserve_in_usd_min"] = rules["min_liquidity_usd"]
    body, _cit = cg.megafilter(params)
    pools = (body or {}).get("data") or []
    passed, screened_out = screen_pools(pools=pools, rules=rules)

    # Dedupe by mint (same token, several pools) — newest pool first
    # (megafilter already sorts pool_created_at_desc).
    seen: set[str] = set()
    unique_passed = []
    for pool in passed:
        if pool["mint"] in seen:
            continue
        seen.add(pool["mint"])
        unique_passed.append(pool)

    flagged, deferred = [], []
    for i, pool in enumerate(unique_passed):
        if i >= max_memos:
            deferred.append({**pool, "reason": f"passed screening — memo deferred (cap: {max_memos} full memos per run)"})
            continue
        try:
            memo = build_memo(pool["mint"], cg=cg, use_llm=False)
        except Exception as exc:  # noqa: BLE001 - one bad memo must not kill the brief
            screened_out.append({**pool, "screened_out_reasons": [f"memo build failed: {type(exc).__name__}: {exc}"]})
            continue
        gt = (memo.get("security") or {}).get("gt_score")
        if min_gt is not None and isinstance(gt, (int, float)) and gt < min_gt:
            screened_out.append({**pool, "screened_out_reasons": [f"GT score {gt:.1f} < min {min_gt:g} (checked in memo)"]})
            continue
        risk = memo.get("risk") or {}
        # The loop is discover → diligence → watch → alert (design.md):
        # a flagged token must enter the watch state, otherwise `agent
        # watch` only ever re-checks tokens added by hand (--watch) and
        # the alert leg never fires for scouted tokens. A state-write
        # failure must not kill the scout run.
        try:
            from .watch import add_to_watch
            add_to_watch(pool["mint"], memo)
        except Exception:  # noqa: BLE001 - watch enrolment is best-effort here
            pass
        flagged.append({
            "mint": pool["mint"],
            "pool_address": pool["pool_address"],
            "name": memo.get("name") or pool["name"],
            "symbol": memo.get("symbol"),
            "dex": pool["dex"],
            "pool_created_at": pool["pool_created_at"],
            "age_hours": round(pool["age_hours"], 2) if pool["age_hours"] is not None else None,
            "reserve_usd": pool["reserve_usd"],
            "volume_24h_usd": pool["volume_24h_usd"],
            "fdv_usd": pool["fdv_usd"],
            "gt_score": gt,
            "verdict": memo.get("verdict"),
            "score": risk.get("score"),
            "reason": _one_line_reason(memo),
            "snapshot_ref": memo.get("snapshot_ref"),
        })
    date = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    json_path, md_path = write_brief(
        flagged=flagged, screened_out=screened_out, deferred=deferred,
        date=date, rules=rules, screened_total=len(pools),
        briefs_dir=briefs_dir)
    return {
        "date": date,
        "run_at": _utcnow_iso(),
        "brief_json": str(json_path),
        "brief_md": str(md_path),
        "screened_total": len(pools),
        "flagged": flagged,
        "screened_out": screened_out,
        "deferred": deferred,
    }
