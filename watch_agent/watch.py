"""Watch — file-state re-check + diff + alerts (CORE, do not cut).

Design.md role: Watch (autonomy) [CHANGED — now CORE] — ``watch.py``.
Foreground ``agent watch`` command + cron every 6h — file-state
snapshots (JSON), re-checks saved tokens, prints alerts + a "changes
since last check" section in the memo. No daemon, no DB, no email/
webhook beyond a console log + optional webhook URL.

Alerts (design.md Scout brief): score band change, mint/freeze
authority flip, top-holder dump >10%, liquidity drop >30%.
Thresholds live in config.json's ``alerts`` section.

State: ``state/state.json`` (JSON file, git-ignored) —
``{"tokens": {mint: snapshot}}`` where a snapshot is the memo fields
the diff needs (verdict, score, GT, authorities, top-10/top-1
holder share, reserve, volume, snapshot ref, last_checked). First
run for a token saves the baseline and reports no alerts; later
runs diff against it.

Noise guard: the "changes since last check" list only records a
field when it moved beyond a small tolerance (reserve >1%,
top-10 >0.5pp, GT >0.5, score/verdict/authorities any move) — live
figures jitter between fetches, and a 0.01% reserve wobble is not a
change worth reporting. Alerts use the config thresholds, far above
the noise floor.
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import load_config, project_root

STATE_FILE = "state/state.json"

# Noise tolerances for the "changes since last check" list (not for
# alerts — alerts use the config thresholds).
RESERVE_CHANGE_PCT = 1.0
TOP10_CHANGE_PP = 0.5
GT_CHANGE = 0.5


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def state_path(path: str | Path | None = None) -> Path:
    """State file path (default ``state/state.json`` under the project root)."""
    if path is not None:
        return Path(path)
    return project_root() / STATE_FILE


def load_state(path: str | Path | None = None) -> dict:
    """Load watch state; missing/corrupt file → empty state (never crash)."""
    p = state_path(path)
    if not p.is_file():
        return {"tokens": {}}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return {"tokens": {}}
    if not isinstance(data, dict) or not isinstance(data.get("tokens"), dict):
        return {"tokens": {}}
    return data


def save_state(state: dict, path: str | Path | None = None) -> Path:
    """Write watch state (creates ``state/``); returns the path."""
    p = state_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=2, sort_keys=True), encoding="utf-8")
    return p


def snapshot_from_memo(memo: dict) -> dict:
    """Extract the watch-relevant fields from a memo dict."""
    security = memo.get("security") or {}
    holders = memo.get("holders") or {}
    price_liq = memo.get("price_liquidity") or {}
    risk = memo.get("risk") or {}
    dist = (holders.get("distribution") or {})
    return {
        "mint": memo.get("mint"),
        "name": memo.get("name"),
        "symbol": memo.get("symbol"),
        "verdict": memo.get("verdict"),
        "score": risk.get("score"),
        "gt_score": security.get("gt_score"),
        "mint_revoked": security.get("mint_revoked"),
        "freeze_revoked": security.get("freeze_revoked"),
        "top10_pct": dist.get("top_10_pct"),
        "top1_pct": holders.get("top_holder_share_pct"),
        "reserve_usd": price_liq.get("total_reserve_usd"),
        "volume_24h_usd": price_liq.get("volume_24h_usd"),
        "snapshot_ref": memo.get("snapshot_ref"),
        "last_checked": memo.get("built_at") or _utcnow_iso(),
    }


def add_to_watch(mint: str, memo: dict, path: str | Path | None = None) -> dict:
    """Add (or refresh) a token in the watch state from its memo.

    Returns the saved snapshot. Idempotent — re-adding overwrites
    the same mint entry.
    """
    state = load_state(path)
    snap = snapshot_from_memo(memo)
    state["tokens"][mint] = snap
    save_state(state, path)
    return snap


def check_token(*, mint: str, previous: dict, current: dict, thresholds: dict) -> list[dict]:
    """Diff previous vs current state and return the alerts that fired.

    Each alert: {type, detail}. Alert types (design.md):
    score_band_change, authority_flip, top_holder_dump, liquidity_drop.
    Thresholds from config.json ``alerts`` (top_holder_dump_pct in
    percentage points of holder share, liquidity_drop_pct in %).
    """
    thresholds = thresholds or {}
    alerts = []
    prev, cur = previous or {}, current or {}

    if prev.get("verdict") is not None and cur.get("verdict") is not None \
            and prev["verdict"] != cur["verdict"]:
        alerts.append({
            "type": "score_band_change",
            "detail": f"verdict {prev['verdict']} ({prev.get('score')}/100) → "
                      f"{cur['verdict']} ({cur.get('score')}/100)",
        })
    elif prev.get("score") is not None and cur.get("score") is not None \
            and prev["score"] != cur["score"] and prev.get("verdict") == cur.get("verdict"):
        # Same band, different score — a change, not an alert (recorded
        # in diff_changes instead). No alert here by design.
        pass

    for field, label in (("mint_revoked", "mint authority"),
                         ("freeze_revoked", "freeze authority")):
        if prev.get(field) is not None and cur.get(field) is not None \
                and prev[field] != cur[field]:
            direction = "revoked" if cur[field] else "LIVE again"
            alerts.append({
                "type": "authority_flip",
                "detail": f"{label} flipped: {'revoked' if prev[field] else 'live'} → {direction}",
            })

    dump_pp = float(thresholds.get("top_holder_dump_pct", 10))
    for field, label in (("top10_pct", "top-10 holders"),
                         ("top1_pct", "top holder")):
        if prev.get(field) is not None and cur.get(field) is not None:
            drop = float(prev[field]) - float(cur[field])
            if drop > dump_pp:
                alerts.append({
                    "type": "top_holder_dump",
                    "detail": f"{label} share fell {prev[field]:.2f}% → {cur[field]:.2f}% "
                              f"(-{drop:.2f}pp, threshold -{dump_pp:g}pp) — holders sold",
                })

    drop_pct = float(thresholds.get("liquidity_drop_pct", 30))
    if prev.get("reserve_usd") and cur.get("reserve_usd") is not None:
        change = (float(cur["reserve_usd"]) - float(prev["reserve_usd"])) / float(prev["reserve_usd"]) * 100.0
        if change < -drop_pct:
            alerts.append({
                "type": "liquidity_drop",
                "detail": f"total reserve fell ${float(prev['reserve_usd']):,.0f} → "
                          f"${float(cur['reserve_usd']):,.0f} ({change:.1f}%, threshold -{drop_pct:g}%)",
            })
    return alerts


def diff_changes(*, previous: dict, current: dict) -> list[str]:
    """Human-readable "changes since last check" (noise-tolerated).

    Only moves beyond the noise tolerances are listed; an empty list
    means no material change.
    """
    prev, cur = previous or {}, current or {}
    changes = []
    if prev.get("verdict") != cur.get("verdict"):
        changes.append(f"verdict: {prev.get('verdict')} → {cur.get('verdict')}")
    if prev.get("score") != cur.get("score"):
        changes.append(f"score: {prev.get('score')} → {cur.get('score')}")
    if prev.get("gt_score") is not None and cur.get("gt_score") is not None \
            and abs(float(cur["gt_score"]) - float(prev["gt_score"])) > GT_CHANGE:
        changes.append(f"GT score: {prev['gt_score']:.1f} → {cur['gt_score']:.1f}")
    for field, label in (("mint_revoked", "mint authority"),
                         ("freeze_revoked", "freeze authority")):
        if prev.get(field) != cur.get(field):
            changes.append(f"{label}: {prev.get(field)} → {cur.get(field)}")
    if prev.get("top10_pct") is not None and cur.get("top10_pct") is not None \
            and abs(float(cur["top10_pct"]) - float(prev["top10_pct"])) > TOP10_CHANGE_PP:
        changes.append(f"top-10 holders: {prev['top10_pct']:.2f}% → {cur['top10_pct']:.2f}%")
    if prev.get("reserve_usd") and cur.get("reserve_usd") is not None:
        change = (float(cur["reserve_usd"]) - float(prev["reserve_usd"])) / float(prev["reserve_usd"]) * 100.0
        if abs(change) > RESERVE_CHANGE_PCT:
            changes.append(f"total reserve: ${float(prev['reserve_usd']):,.0f} → "
                           f"${float(cur['reserve_usd']):,.0f} ({change:+.1f}%)")
    return changes


def _post_webhook(url: str, payload: dict) -> bool:
    """POST the alert payload to the webhook URL (best effort).

    Returns True on 2xx, False otherwise — a webhook failure never
    fails the watch run and never raises.
    """
    try:
        req = urllib.request.Request(
            url, data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"}, method="POST")
        with urllib.request.urlopen(req, timeout=10) as resp:
            return 200 <= resp.status < 300
    except Exception:  # noqa: BLE001 - webhook is best-effort by design
        return False


def run_watch(*, watchlist: list[str] | None = None, config: dict | None = None,
              path: str | Path | None = None, cg=None,
              webhook_url: str | None = None) -> dict:
    """Foreground watch loop — re-check each saved token, diff, alert.

    First run for a token saves the baseline ("baseline saved —
    first check", no alerts). Subsequent runs diff against the saved
    snapshot and update it. Returns {checked_at, tokens: [{mint,
    alerts, changes, baseline}], alerts_total, webhook_sent}.
    """
    from .memo import build_memo

    config = config or load_config()
    thresholds = (config.get("alerts") or {})
    if webhook_url is None:
        webhook_url = os.environ.get("WATCH_WEBHOOK_URL") or None
    state = load_state(path)
    tokens = state.get("tokens") or {}
    mints = watchlist if watchlist is not None else sorted(tokens)
    checked_at = _utcnow_iso()
    results = []
    all_alerts = []
    for mint in mints:
        previous = tokens.get(mint)
        try:
            memo = build_memo(mint, cg=cg, use_llm=False)
        except Exception as exc:  # noqa: BLE001 - one failed re-check must not kill the run
            results.append({"mint": mint, "alerts": [], "changes": [],
                            "baseline": False, "error": f"{type(exc).__name__}: {exc}"})
            continue
        current = snapshot_from_memo(memo)
        if previous is None:
            results.append({"mint": mint, "name": current.get("name"),
                            "symbol": current.get("symbol"),
                            "alerts": [], "changes": ["baseline saved — first check"],
                            "baseline": True})
        else:
            alerts = check_token(mint=mint, previous=previous, current=current,
                                 thresholds=thresholds)
            changes = diff_changes(previous=previous, current=current)
            results.append({"mint": mint, "name": current.get("name"),
                            "symbol": current.get("symbol"),
                            "alerts": alerts, "changes": changes,
                            "baseline": False})
            all_alerts.extend({"mint": mint, **a} for a in alerts)
        state["tokens"][mint] = current
    save_state(state, path)
    webhook_sent = None
    if webhook_url and all_alerts:
        webhook_sent = _post_webhook(webhook_url, {"checked_at": checked_at,
                                                   "alerts": all_alerts})
    return {"checked_at": checked_at, "tokens": results,
            "alerts_total": len(all_alerts), "webhook_sent": webhook_sent}
