"""Risk rubric — published weights, reproducible 0–100 score.

Design.md role: Moat §5 + Architecture — ``risk.py``.
Starting weights (ChatGPT proposal, sanity-checked in build):
liquidity 25, holder concentration 20, authority risk 15,
volatility 20, comparables 10, Jupiter gap 10. Weights + thresholds
are printed in the memo itself (memo §8 inline rubric footnote).
The score is labelled as our computation everywhere it appears; the
verdict/score stay rule-based — no LLM ever decides them (see
llm.py / "Where is the AI?").

Verdict bands (published in the memo §8 footnote table):
  score >= 70  -> PASS
  45 <= score < 70 -> CAUTION
  score < 45   -> BLOCK
Exit Trap override (design.md memo §7): a token you cannot sell is
not a PASS. If the Jupiter gate flags an Exit Trap, the verdict is
capped at CAUTION, and BLOCK when the trap fires at the smallest
($100) size or the worst sell impact is >= 5% — regardless of the
0–100 score.

Each factor scores 0–100 (higher = safer). A factor whose input data
is missing scores a neutral 50 and is flagged ``unknown: True`` so a
thin-data token is neither rewarded nor punished for the gap; the gap
itself is listed in the memo's data-gaps section (§9).
"""

from __future__ import annotations

import json
from pathlib import Path

# Starting weights from design.md (Moat §5); live in config.json
# under ``rubric.weights`` — load_weights() reads them, this dict is
# the fallback when no config is available.
DEFAULT_WEIGHTS = {
    "liquidity": 25,
    "holder_concentration": 20,
    "authority_risk": 15,
    "volatility": 20,
    "comparables": 10,
    "jupiter_gap": 10,
}

# Verdict bands: (lower bound inclusive, verdict).
SCORE_BANDS = ((70, "PASS"), (45, "CAUTION"), (0, "BLOCK"))

# Exit Trap -> BLOCK when the trap fires at the smallest quote size
# or the worst sell impact reaches this level.
EXIT_TRAP_BLOCK_SELL_IMPACT_PCT = 5.0
EXIT_TRAP_BLOCK_SIZES_USD = (100,)


def load_weights(config: dict | None = None) -> dict:
    """Weights from config.json ``rubric.weights`` (fallback: DEFAULT_WEIGHTS).

    Validates that the six expected factors are present and sum to
    100; raises ValueError otherwise — a bad rubric must fail loudly,
    never silently re-weight.
    """
    if config is None:
        try:
            from . import load_config
            config = load_config()
        except Exception:
            return dict(DEFAULT_WEIGHTS)
    weights = ((config or {}).get("rubric") or {}).get("weights") or {}
    if not weights:
        return dict(DEFAULT_WEIGHTS)
    missing = sorted(set(DEFAULT_WEIGHTS) - set(weights))
    if missing:
        raise ValueError(f"rubric weights missing factors: {missing}")
    total = sum(float(weights[k]) for k in DEFAULT_WEIGHTS)
    if abs(total - 100.0) > 1e-9:
        raise ValueError(f"rubric weights must sum to 100, got {total}")
    return {k: float(weights[k]) for k in DEFAULT_WEIGHTS}


def _clamp(value: float, low: float = 0.0, high: float = 100.0) -> float:
    return max(low, min(high, float(value)))


# -- factor scorers: each returns (score 0-100, note, unknown bool) ---

def format_ratio(ratio):
    """Display form of a volume/reserve ratio. The stored float stays exact,
    but the printed form is capped: when the reserve rounds to ~$0 the raw
    ratio explodes (live: 401,102,335,261.1x for 梁杰财) and reads as a
    fabrication. Above 1,000,000x the ratio is meaningless anyway."""
    if ratio is None:
        return None
    if ratio > 1_000_000:
        return ">1,000,000x"
    return f"{ratio:.1f}x"


def liquidity_factor(reserve_usd, volume_24h_usd=None):
    """Reserve tiers; a 24h-volume/reserve ratio above 20x caps the
    score at 50 (wash-volume suspicion — e.g. ACR ran ~70x live)."""
    if reserve_usd is None:
        return 50.0, "total reserve unknown — neutral 50", True
    r = float(reserve_usd)
    if r >= 1_000_000:
        s = 100.0
    elif r >= 500_000:
        s = 90.0
    elif r >= 250_000:
        s = 85.0
    elif r >= 100_000:
        s = 75.0
    elif r >= 50_000:
        s = 60.0
    elif r >= 25_000:
        s = 50.0
    elif r >= 10_000:
        s = 40.0
    elif r >= 5_000:
        s = 30.0
    elif r >= 1_000:
        s = 20.0
    else:
        s = 10.0
    note = f"total reserve ${r:,.0f}"
    if volume_24h_usd is not None and r > 0:
        ratio = float(volume_24h_usd) / r
        note += f"; 24h volume/reserve {format_ratio(ratio)}"
        if ratio > 20:
            s = min(s, 50.0)
            note += " — capped at 50 (volume/reserve > 20x, wash-volume suspicion)"
    return s, note, False


def holder_factor(top10_pct, top40_pct=None):
    """Top-10 holder share tiers. >90% top-10 (e.g. ACR 95.96%) is
    near-total concentration."""
    if top10_pct is None:
        return 50.0, "top-10 holder share unknown — neutral 50", True
    t = float(top10_pct)
    if t <= 10:
        s = 100.0
    elif t <= 20:
        s = 90.0
    elif t <= 40:
        s = 80.0
    elif t <= 60:
        s = 60.0
    elif t <= 80:
        s = 40.0
    elif t <= 90:
        s = 20.0
    else:
        s = 5.0
    note = f"top-10 holders hold {t:.2f}%"
    if top40_pct is not None:
        note += f"; top-40 hold {float(top40_pct):.2f}%"
    return s, note, False


def authority_factor(mint_revoked, freeze_revoked, gt_score=None):
    """Both authorities revoked = 100; one revoked = 55; none = 15.
    A low GeckoTerminal score (< 40) subtracts 15, 40–60 subtracts 5.
    Unknown authorities (either side missing) score neutral 50."""
    if mint_revoked is None or freeze_revoked is None:
        return 50.0, "mint/freeze authority unknown — neutral 50", True
    if mint_revoked and freeze_revoked:
        s, base = 100.0, "mint + freeze authorities revoked"
    elif mint_revoked or freeze_revoked:
        s, base = 55.0, "one authority still live"
    else:
        s, base = 15.0, "mint + freeze authorities still live"
    note = base
    if gt_score is not None:
        g = float(gt_score)
        note += f"; GT score {g:.1f}"
        if g < 40:
            s = _clamp(s - 15)
            note += " (GT < 40: -15)"
        elif g < 60:
            s = _clamp(s - 5)
            note += " (GT 40–60: -5)"
    return s, note, False


def volatility_factor(max_drawdown_pct, daily_vol_pct=None, n_rows=None):
    """Max drawdown tiers over the OHLCV window. Fewer than 2 rows
    (fresh token, e.g. 1 OHLCV row) cannot show a drawdown: neutral 50."""
    if max_drawdown_pct is None or (n_rows is not None and n_rows < 2):
        return 50.0, "insufficient OHLCV history for drawdown — neutral 50", True
    d = float(max_drawdown_pct)
    if d <= 10:
        s = 100.0
    elif d <= 20:
        s = 85.0
    elif d <= 30:
        s = 70.0
    elif d <= 40:
        s = 60.0
    elif d <= 50:
        s = 45.0
    elif d <= 70:
        s = 30.0
    else:
        s = 15.0
    note = f"max drawdown {d:.1f}% over {n_rows} daily rows" if n_rows else f"max drawdown {d:.1f}%"
    if daily_vol_pct is not None:
        note += f"; daily-return std {float(daily_vol_pct):.1f}%"
    return s, note, False


def comparables_factor(reserve_fdv_ratio, peer_median_ratio):
    """Token reserve/FDV vs the peer median. Within 0.5–2x of the
    median = in line with peers (80); wider gaps score lower.
    Missing token or peer ratio: neutral 50."""
    if reserve_fdv_ratio is None or peer_median_ratio is None:
        return 50.0, "comparable reserve/FDV ratio unknown — neutral 50", True
    r = float(reserve_fdv_ratio)
    m = float(peer_median_ratio)
    if m <= 0 or r <= 0:
        return 50.0, "comparable reserve/FDV ratio not computable — neutral 50", True
    q = r / m
    if 0.5 <= q <= 2.0:
        s = 80.0
    elif 0.25 <= q <= 4.0:
        s = 60.0
    elif 0.1 <= q <= 10.0:
        s = 40.0
    else:
        s = 25.0
    return s, f"reserve/FDV {r:.3f} vs peer median {m:.3f} ({q:.2f}x)", False


def jupiter_factor(max_sell_impact_pct, exit_trap=False):
    """Worst sell-side price impact across the $100/$500/$2,000 gate.
    An Exit Trap scores 0 — the token cannot be exited reliably."""
    if exit_trap:
        return 0.0, "Exit Trap detected — factor 0", False
    if max_sell_impact_pct is None:
        return 50.0, "Jupiter sell quotes unknown — neutral 50", True
    p = float(max_sell_impact_pct)
    if p <= 0.1:
        s = 100.0
    elif p <= 0.5:
        s = 90.0
    elif p <= 1.0:
        s = 75.0
    elif p <= 2.0:
        s = 50.0
    elif p <= 5.0:
        s = 25.0
    else:
        s = 5.0
    return s, f"worst sell impact {p:.3f}%", False


_FACTOR_FN = {
    "liquidity": lambda f: liquidity_factor(f.get("reserve_usd"), f.get("volume_24h_usd")),
    "holder_concentration": lambda f: holder_factor(f.get("top10_pct"), f.get("top40_pct")),
    "authority_risk": lambda f: authority_factor(f.get("mint_revoked"), f.get("freeze_revoked"), f.get("gt_score")),
    "volatility": lambda f: volatility_factor(f.get("max_drawdown_pct"), f.get("daily_vol_pct"), f.get("n_ohlcv_rows")),
    "comparables": lambda f: comparables_factor(f.get("reserve_fdv_ratio"), f.get("peer_median_reserve_fdv_ratio")),
    "jupiter_gap": lambda f: jupiter_factor(f.get("max_sell_impact_pct"), bool(f.get("exit_trap"))),
}


def factor_scores(memo_figures: dict) -> dict:
    """Per-factor (score, note, unknown) for a memo-figures dict."""
    figures = memo_figures or {}
    out = {}
    for name, fn in _FACTOR_FN.items():
        value, note, unknown = fn(figures)
        out[name] = {"score": round(float(value), 1), "note": note, "unknown": bool(unknown)}
    return out


def score(memo_figures=None, *, factors=None, weights=None, config=None):
    """Compute the 0–100 risk score.

    ``memo_figures`` is the memo's figure dict (reserve, top-10 share,
    authorities, drawdown, peer ratios, Jupiter impacts — see
    factor_scores); ``factors`` may instead be given directly as
    {factor: 0–100}. Returns a dict:
    {"score": int, "factors": {name: {"score", "weight", "contribution",
    "note", "unknown"}}, "weights": {...}, "formula": str}.
    The formula string is printed in the memo §8 footnote so a judge
    can reproduce the score from the cited figures.
    """
    w = load_weights(config) if weights is None else {k: float(weights[k]) for k in DEFAULT_WEIGHTS}
    if factors is None:
        factors = {name: info["score"] for name, info in factor_scores(memo_figures or {}).items()}
        notes = {name: info["note"] for name, info in factor_scores(memo_figures or {}).items()}
        unknowns = {name: info["unknown"] for name, info in factor_scores(memo_figures or {}).items()}
    else:
        notes = {name: "" for name in DEFAULT_WEIGHTS}
        unknowns = {name: False for name in DEFAULT_WEIGHTS}
    total = 0.0
    breakdown = {}
    terms = []
    for name in DEFAULT_WEIGHTS:
        fscore = _clamp(float(factors.get(name, 50.0)))
        contrib = w[name] * fscore / 100.0
        total += contrib
        breakdown[name] = {
            "score": round(fscore, 1),
            "weight": w[name],
            "contribution": round(contrib, 2),
            "note": notes.get(name, ""),
            "unknown": bool(unknowns.get(name, False)),
        }
        terms.append(f"{w[name]:g}×{fscore:g}")
    total_int = int(round(_clamp(total)))
    formula = (
        "score = (" + " + ".join(terms) + ") / 100"
        f" = {total:.2f} → {total_int} (our computation — weights sum to 100)"
    )
    return {"score": total_int, "factors": breakdown, "weights": w, "formula": formula}


def score_value(memo_figures=None, *, factors=None, weights=None, config=None) -> int:
    """Convenience: just the integer 0–100 score."""
    return score(memo_figures, factors=factors, weights=weights, config=config)["score"]


def verdict_for(score_value_, exit_trap=False, *, trapped_sizes=None, max_sell_impact_pct=None) -> str:
    """Verdict from the score bands, with the Exit Trap override.

    Exit Trap caps the verdict at CAUTION, and forces BLOCK when the
    trap fires at the smallest ($100) size or the worst sell impact
    is >= 5% — a token you cannot sell is not a PASS, whatever the
    score says.
    """
    base = "BLOCK"
    for lower, verdict in SCORE_BANDS:
        if score_value_ >= lower:
            base = verdict
            break
    if exit_trap:
        trapped = [float(s) for s in (trapped_sizes or [])]
        worst = float(max_sell_impact_pct) if max_sell_impact_pct is not None else 0.0
        if any(s in EXIT_TRAP_BLOCK_SIZES_USD for s in trapped) or worst >= EXIT_TRAP_BLOCK_SELL_IMPACT_PCT:
            return "BLOCK"
        return "CAUTION" if base == "PASS" else base
    return base
