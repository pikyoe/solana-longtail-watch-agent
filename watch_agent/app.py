"""FastAPI app — landing page + one plain-HTML memo endpoint (Jinja, no JS).

Design.md role: Architecture — FastAPI + polished memo page + landing/
demo page. ``GET /`` serves templates/landing.html (the §2.5 spec, six
blocks, numbers read from the real brief/memo files at render time);
``GET /memo/{mint}`` builds the memo live and renders
templates/memo.html; ``?format=json`` returns the memo JSON instead.
``GET /demo`` renders the shipped real demo memo with zero setup.
``GET /briefs/{date}`` and ``GET /memos/{mint}/{file}`` serve the
stored brief/snapshot files the pages link to (read-only, traversal
guarded). A failed live build returns 503 with the reason — a failed
read is never presented as a memo.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from jinja2 import Environment, FileSystemLoader, select_autoescape

from watch_agent.memo import (
    build_memo,
    gauge_context,
    load_demo_memo,
    render_memo_html,
)

app = FastAPI(title="Solana Long-Tail Watch Agent")

_ROOT = Path(__file__).resolve().parent.parent
_TEMPLATES = _ROOT / "templates"
_BRIEFS = _ROOT / "briefs"
_MEMOS = _ROOT / "memos"

_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_MINT_RE = re.compile(r"^[A-Za-z0-9]{32,44}$")
_FILE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")


def _load_briefs() -> list[dict]:
    """Read the real brief JSON files at render time (never typed-in
    numbers). Each brief carries screened/flagged/screened-out counts
    plus the per-verdict split and the top screened-out reason."""
    out = []
    if not _BRIEFS.is_dir():
        return out
    for jf in sorted(_BRIEFS.glob("*.json")):
        try:
            data = json.loads(jf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict) or "date" not in data:
            continue
        flagged = data.get("flagged") or []
        counts = {"PASS": 0, "CAUTION": 0, "BLOCK": 0}
        for f in flagged:
            v = (f or {}).get("verdict")
            if v in counts:
                counts[v] += 1
        screened_out = data.get("screened_out") or []
        reasons = []
        for s in screened_out:
            reasons.extend((s or {}).get("screened_out_reasons") or [])
        # No alert has ever fired (watch runs to date: clean, no
        # alerts) — the brief JSONs carry no alert field, and none is
        # invented here. If a future brief records one, this reads it.
        alert = data.get("alert") if isinstance(data.get("alert"), dict) else None
        out.append({
            "date": data["date"],
            "screened_total": data.get("screened_total", 0),
            "flagged_count": data.get("flagged_count", len(flagged)),
            "screened_out_count": data.get("screened_out_count", len(screened_out)),
            "deferred_count": data.get("deferred_count", 0),
            "verdict_counts": counts,
            "top_reason": reasons[0] if reasons else None,
            "alert_fired": bool(alert),
            "alert": alert,
        })
    return out


def _landing_context() -> dict:
    """Context for templates/landing.html — all numbers from real
    brief/memo files, or static copy. Nothing live is typed in."""
    briefs = _load_briefs()
    latest = briefs[-1] if briefs else None
    demo = load_demo_memo()
    demo_snapshot_rel = None
    snap_path = demo.get("demo_snapshot_path")
    if snap_path:
        try:
            demo_snapshot_rel = str(Path(snap_path).relative_to(_ROOT))
        except ValueError:
            demo_snapshot_rel = None
    overnight_alert = None
    if latest and latest.get("alert"):
        a = latest["alert"]
        overnight_alert = {
            "token": a.get("token") or a.get("symbol") or a.get("mint", "?"),
            "detail": a.get("detail") or a.get("type", "alert"),
            "old": a.get("old", "?"),
            "new": a.get("new", "?"),
            "memo_link": a.get("memo_link") or "/demo",
        }
    return {
        "briefs": briefs,
        "latest_brief": latest,
        "totals": {
            "screened": sum(b["screened_total"] for b in briefs),
            "flagged": sum(b["flagged_count"] for b in briefs),
            "rejected": sum(b["screened_out_count"] for b in briefs),
        },
        "overnight_alert": overnight_alert,
        "demo_memo": demo,
        "demo_gauge": gauge_context(demo),
        "demo_snapshot_rel": demo_snapshot_rel,
    }


def _render_landing() -> str:
    env = Environment(loader=FileSystemLoader(str(_TEMPLATES)),
                      autoescape=select_autoescape(["html"]))
    return env.get_template("landing.html").render(**_landing_context())


@app.get("/", response_class=HTMLResponse)
async def index() -> HTMLResponse:
    """Landing / demo page (§2.5 spec): hero, loop, track record from
    the real brief files, embedded demo memo hero, how-it-works,
    run-it footer."""
    return HTMLResponse(content=_render_landing())


@app.get("/demo", response_class=HTMLResponse)
async def demo_page() -> HTMLResponse:
    """The shipped real demo memo (BONK) — zero setup, zero key."""
    return HTMLResponse(content=render_memo_html(load_demo_memo()))


@app.get("/briefs/{date}")
async def brief_file(date: str):
    """Serve one stored scout brief (read-only)."""
    if not _DATE_RE.match(date):
        return JSONResponse(status_code=404, content={"error": "no such brief"})
    path = _BRIEFS / f"{date}.md"
    if not path.is_file():
        return JSONResponse(status_code=404, content={"error": "no such brief"})
    return PlainTextResponse(content=path.read_text(encoding="utf-8"))


@app.get("/memos/{mint}/{filename}")
async def memo_file(mint: str, filename: str):
    """Serve one stored memo snapshot JSON / rendered HTML (read-only).

    Only files directly under memos/<mint>/ with a safe name and a
    .json/.html suffix — no traversal, no key material (snapshots are
    key-stripped by snapshots.py).
    """
    if not _MINT_RE.match(mint) or not _FILE_RE.match(filename):
        return JSONResponse(status_code=404, content={"error": "no such file"})
    if not (filename.endswith(".json") or filename.endswith(".html")):
        return JSONResponse(status_code=404, content={"error": "no such file"})
    path = (_MEMOS / mint / filename).resolve()
    if not path.is_relative_to(_MEMOS.resolve()) or not path.is_file():
        return JSONResponse(status_code=404, content={"error": "no such file"})
    if filename.endswith(".json"):
        return JSONResponse(content=json.loads(path.read_text(encoding="utf-8")))
    return HTMLResponse(content=path.read_text(encoding="utf-8"))


@app.get("/memo/{mint}")
async def memo_page(request: Request, mint: str, format: str = "html"):
    """Build the diligence memo for one mint and serve it.

    HTML by default (templates/memo.html); ``?format=json`` returns
    the memo JSON. A build failure is a 503, not a fabricated memo.
    A malformed mint address is a 400 — never fetched.
    """
    if not _MINT_RE.match(mint):
        return JSONResponse(
            status_code=400,
            content={"error": f"invalid mint address: {mint!r}"},
        )
    try:
        memo_obj = build_memo(mint)
    except Exception as exc:  # noqa: BLE001 - surfaced as a 503, not a memo
        return JSONResponse(
            status_code=503,
            content={"error": f"memo build failed for {mint}: {type(exc).__name__}: {exc}"},
        )
    if format == "json":
        return JSONResponse(content=memo_obj)
    return HTMLResponse(content=render_memo_html(memo_obj))
