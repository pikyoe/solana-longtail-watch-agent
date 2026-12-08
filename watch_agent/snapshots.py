"""Raw JSON snapshot store — one file per memo, keys stripped.

Design.md role: Memo structure §10 [NEW — ChatGPT] — ``snapshots.py``.
Every memo links its raw fetch JSON (``memos/<mint>/<timestamp>.json``,
keys stripped) so a judge can reproduce every figure. The no-key demo
mode ships a real snapshot, not a hand-written sample.

Real implementation (Day 1 scaffold): write/read/list snapshots
under ``memos/`` (snapshots ship as demo data — ``memos/`` is NOT
git-ignored). ``strip_secrets`` removes anything that looks like a
credential before writing, recursively.

FIX 2026-12-09 (Phase 2b): the original ``strip_secrets`` matched
credential substrings anywhere in a key name, so it silently deleted
legitimate API fields — ``mint_authority`` / ``freeze_authority``
(contain "auth" inside "authority") and any ``*_token`` relationship
key (contain "token"). A snapshot that cannot reproduce the memo's
§3 authority figures defeats §10. The denylist is now exact
(normalised) credential key names plus a ``password``/``secret``
substring guard; "authority" and "token" as parts of data-field names
are preserved.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path

SNAPSHOT_DIR = "memos"

# Credential key names (normalised: lowercased, separators removed).
# Matched EXACTLY after normalisation — "mint_authority" normalises to
# "mintauthority" and "base_token" to "basetoken", neither of which is
# in this set, so real API fields survive.
_SECRET_NAMES = frozenset({
    "apikey",
    "xcgproapikey",
    "secret",
    "clientsecret",
    "password",
    "passwd",
    "authtoken",
    "accesstoken",
    "refreshtoken",
    "idtoken",
    "privatekey",
    "bearer",
    "authorization",
    "credential",
    "credentials",
    "seed",
    "seedphrase",
    "mnemonic",
    "apitoken",
    "authkey",
    "apikey",
})


def _normalise_key(key: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(key).lower())


def strip_secrets(obj: object) -> object:
    """Recursively drop dict keys that look like credentials.

    Lists and nested dicts are walked; everything else is returned
    unchanged. A dropped key is gone, not redacted — a snapshot must
    contain no key material at all. Only exact credential key names
    (after normalisation) are dropped, plus any key containing
    "password" or "secret" — data fields such as ``mint_authority``,
    ``freeze_authority`` and ``base_token`` are preserved.
    """
    if isinstance(obj, dict):
        out = {}
        for k, v in obj.items():
            norm = _normalise_key(k)
            if norm in _SECRET_NAMES or "password" in norm or "secret" in norm:
                continue
            out[k] = strip_secrets(v)
        return out
    if isinstance(obj, list):
        return [strip_secrets(v) for v in obj]
    return obj


def snapshot_path(mint: str, timestamp: int | None = None) -> Path:
    """``memos/<mint>/<timestamp>.json`` (timestamp = epoch seconds)."""
    ts = int(timestamp if timestamp is not None else time.time())
    return Path(SNAPSHOT_DIR) / mint / f"{ts}.json"


def write_snapshot(
    mint: str,
    payload: dict,
    *,
    timestamp: int | None = None,
    base_dir: str | Path | None = None,
) -> Path:
    """Write a raw fetch JSON snapshot with secrets stripped.

    Returns the path written. ``base_dir`` overrides the project
    ``memos/`` directory (used by tests / clean-clone runs).

    FIX 2026-12-09 (Phase 2b): parallel fetches in one memo build
    often land in the SAME epoch second, so several snapshots used
    to overwrite each other under one ``<timestamp>.json`` name
    (a live BONK run kept only 3 of 6 per-fetch snapshots). When
    the name is taken, ``-1``, ``-2``, … is appended and the
    ACTUAL path is returned — callers must use the return value,
    not reconstruct the name.
    """
    root = Path(base_dir) if base_dir is not None else Path(SNAPSHOT_DIR)
    ts = int(timestamp if timestamp is not None else time.time())
    path = root / mint / f"{ts}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    cleaned = strip_secrets(payload)
    if path.exists():
        n = 1
        while (root / mint / f"{ts}-{n}.json").exists():
            n += 1
        path = root / mint / f"{ts}-{n}.json"
    with path.open("w", encoding="utf-8") as fh:
        json.dump(cleaned, fh, indent=2, sort_keys=True)
    return path


def read_snapshot(path: str | Path) -> dict:
    """Read a snapshot file back as a dict."""
    with Path(path).open("r", encoding="utf-8") as fh:
        data = json.load(fh)
    if not isinstance(data, dict):
        raise ValueError(f"snapshot must contain a JSON object: {path}")
    return data


def list_snapshots(mint: str, *, base_dir: str | Path | None = None) -> list[Path]:
    """All snapshot files for a mint, newest first."""
    root = Path(base_dir) if base_dir is not None else Path(SNAPSHOT_DIR)
    folder = root / mint
    if not folder.is_dir():
        return []
    return sorted(folder.glob("*.json"), reverse=True)
