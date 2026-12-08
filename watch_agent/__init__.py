"""Solana Long-Tail Watch Agent.

Autonomous agent that scans new Solana pools (scout), writes citable
diligence memos (memo), and keeps watching flagged tokens (watch/alert),
per ~/workspace/coingecko-hackathon/design.md.

Implemented for real in this scaffold:
  - load_config(): reads config.json (curated comparables, screening
    rules, rubric weights, alert thresholds).
  - snapshots.py: raw-JSON snapshot store (keys stripped).
  - cache.py: pre-fetch cache with visible "cached at" badge metadata.

Everything else is a stub with a TODO pointing at its design.md section.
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
