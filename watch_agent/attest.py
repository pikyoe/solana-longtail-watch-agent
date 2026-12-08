"""Agent-signed SPL Memo attestation of the memo SHA-256.

Design.md role: Architecture + Solana integration [AMENDED 2026-12-09]
— ``attest.py``. The agent's own keypair notarizes each memo/brief
hash onchain (SPL Memo); the Explorer link goes in the memo header.
This is table stakes vs Yan Chen's agent (v0.5.0 already ships SPL
Memo attestation), NOT the moat — kept because it is cheap and is the
demo's Solana moment. The user-signed Blink/Action is CUT.

Keypair path comes from ``.env`` (AGENT_KEYPAIR_PATH) — path only,
never key material, and the keypair file is git-ignored (see
.gitignore). Funding the keypair (~0.05 SOL) needs Riandi's explicit
approval (design.md Risks §9) — do NOT fund, swap, or top up anything
without it. Until funded, ``attest()`` returns a clearly-labelled
DRY-RUN result ("pending funding — not broadcast"): the memo
instruction is built, nothing is signed, nothing is broadcast, and
no fake transaction signature is ever produced.
"""

from __future__ import annotations

import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path

MEMO_PROGRAM_ID = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
DRY_RUN_LABEL = "pending funding — not broadcast"

# SPL Memo instruction data limit is 566 bytes; our text is far under it.
MAX_MEMO_BYTES = 566


def memo_sha256(memo_json: bytes) -> str:
    """SHA-256 hex of the canonical memo JSON (the attested hash)."""
    return hashlib.sha256(memo_json).hexdigest()


def canonical_memo_json(memo: dict) -> bytes:
    """Canonical JSON bytes of a memo dict (sorted keys, compact)."""
    return json.dumps(memo, sort_keys=True, separators=(",", ":"),
                      default=str).encode("utf-8")


def keypair_path_from_env(default: str = "agent-keypair.json") -> Path:
    """Agent keypair path from ``.env`` AGENT_KEYPAIR_PATH.

    A relative path resolves against the project root (not the CWD),
    so ``agent attest`` works from anywhere. Path only — never key
    material.
    """
    raw = os.environ.get("AGENT_KEYPAIR_PATH") or default
    path = Path(raw)
    if not path.is_absolute():
        path = Path(__file__).resolve().parent.parent / path
    return path


def ensure_keypair(path: str | Path | None = None):
    """Load the agent keypair, generating it (free) when missing.

    Returns (keypair, pubkey_str, created: bool). A generated keypair
    is written as the Solana CLI JSON byte array with mode 0o600 and
    is NEVER printed or logged — only the public key is returned.
    Generation is free; funding (~0.05 SOL) is a separate, approved
    step (design.md Risks §9) and is NOT done here.
    """
    from solders.keypair import Keypair

    path = Path(path) if path is not None else keypair_path_from_env()
    if path.is_file():
        raw = json.loads(path.read_text(encoding="utf-8"))
        keypair = Keypair.from_bytes(bytes(raw))
        return keypair, str(keypair.pubkey()), False
    keypair = Keypair()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(list(bytes(keypair))), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass
    return keypair, str(keypair.pubkey()), True


def build_memo_instruction(memo_hash: str, timestamp: str | None = None) -> dict:
    """Build the SPL Memo instruction payload for a memo hash.

    Returns {program_id, memo_text, data_hex, signer_note}. This is
    the instruction that WILL be notarized once the keypair is
    funded — building it costs nothing and broadcasts nothing.
    """
    ts = timestamp or datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    memo_text = f"solana-longtail-watch-agent memo {memo_hash} {ts}"
    data = memo_text.encode("utf-8")
    if len(data) > MAX_MEMO_BYTES:
        raise ValueError(f"memo instruction too long: {len(data)} > {MAX_MEMO_BYTES} bytes")
    return {
        "program_id": MEMO_PROGRAM_ID,
        "memo_text": memo_text,
        "data_hex": data.hex(),
        "timestamp": ts,
    }


def attest(*, memo_hash: str, keypair_path: str | Path | None = None,
           timestamp: str | None = None) -> dict:
    """Dry-run attestation of a memo SHA-256 (no funding, no broadcast).

    Ensures the agent keypair exists (generating it free when
    missing), builds the SPL Memo instruction for ``memo_hash``,
    and returns a clearly-labelled dry-run result. ``signature``
    and ``explorer_url`` are None — a dry run has no transaction,
    and this function NEVER fabricates one. The live broadcast path
    (fetch blockhash, sign, send) is intentionally not implemented
    until the keypair funding is approved (design.md Risks §9).
    """
    if not isinstance(memo_hash, str) or len(memo_hash) != 64:
        raise ValueError("memo_hash must be a 64-char SHA-256 hex string")
    try:
        bytes.fromhex(memo_hash)
    except ValueError as exc:
        raise ValueError("memo_hash must be hex") from exc
    keypair, pubkey, created = ensure_keypair(keypair_path)
    instruction = build_memo_instruction(memo_hash, timestamp)
    return {
        "status": "dry-run",
        "label": DRY_RUN_LABEL,
        "memo_hash": memo_hash,
        "memo_text": instruction["memo_text"],
        "program_id": instruction["program_id"],
        "instruction_data_hex": instruction["data_hex"],
        "signer": pubkey,
        "keypair_created": created,
        "keypair_path": str(keypair_path_from_env()
                            if keypair_path is None else Path(keypair_path)),
        "signature": None,
        "explorer_url": None,
        "broadcast": False,
        "note": ("Keypair is unfunded — funding (~0.05 SOL) needs Riandi's "
                 "explicit approval (design.md Risks §9). No transaction was "
                 "built, signed, or broadcast; no signature is claimed."),
    }


def attest_memo(memo: dict, *, keypair_path: str | Path | None = None) -> dict:
    """Attest a memo dict (dry-run): hash its canonical JSON, then
    attest the hash. Returns the dry-run result with ``memo_hash``."""
    return attest(memo_hash=memo_sha256(canonical_memo_json(memo)),
                  keypair_path=keypair_path)
