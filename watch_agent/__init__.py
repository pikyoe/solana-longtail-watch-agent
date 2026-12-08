"""Solana Long-Tail Watch Agent.

Autonomous agent that scans new Solana pools (scout), writes citable
diligence memos (memo), keeps watching flagged tokens (watch/alert),
and dry-runs agent-signed SPL Memo attestations (attest), per
~/workspace/coingecko-hackathon/design.md.

Modules (all implemented, no stubs):
  - load_config(): reads config.json (curated comparables, screening
    rules, rubric weights, alert thresholds).
  - snapshots.py: raw-JSON snapshot store (keys stripped).
  - cache.py: pre-fetch cache with visible "cached at" badge metadata.
  - coingecko.py: Pro API client (cache -> live -> stale cache -> error).
  - jupiter.py: buy/sell quote gate incl. Exit Trap detection.
  - risk.py: the published 6-factor rubric (weights sum to 100).
  - memo.py: the citable diligence memo builder + HTML renderer.
  - scout.py: megafilter screening pass + dated daily brief.
  - watch.py: file-state re-check, diff, alerts.
  - attest.py: agent-signed SPL Memo attestation (dry-run until funded).
  - app.py: FastAPI web server (landing, demo, briefs, memos).
  - cli.py: Typer CLI (``agent demo/memo/scout/watch/verify/attest``).
  - llm.py: optional Layer-2 narrative (prose only, validated, template fallback).
  - backtest.py: one-off Hour-1 screening backtester.
  - verify.py: re-reads a memo snapshot and diffs each figure vs raw JSON.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

__version__ = "0.1.0"

_DEFAULT_CONFIG_NAMES = ("config.json",)


def project_root() -> Path:
    """Directory containing config.json (the project root)."""
    return Path(__file__).resolve().parent.parent


def load_config(path: str | Path | None = None) -> dict:
    """Load config.json (comparables, screening rules, rubric, alerts).

    Real implementation (Day 1 scaffold). ``path`` may be a file path;
    otherwise ``WATCH_AGENT_CONFIG`` is honoured, else ``config.json``
    next to this package. Raises FileNotFoundError / ValueError on a
    missing or malformed file — a failed config read must never be
    treated as an empty config.
    """
    if path is None:
        env_path = os.environ.get("WATCH_AGENT_CONFIG")
        path = Path(env_path) if env_path else project_root() / "config.json"
    path = Path(path)
    if not path.is_file():
        raise FileNotFoundError(f"config file not found: {path}")
    with path.open("r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    if not isinstance(cfg, dict):
        raise ValueError(f"config file must contain a JSON object: {path}")
    for key in ("comparables", "screening", "rubric", "alerts"):
        if key not in cfg:
            raise ValueError(f"config file is missing required key: {key}")
    return cfg
