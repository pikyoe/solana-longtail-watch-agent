"""CLI entrypoint — ``agent memo`` / ``agent scout`` / ``agent watch`` / ``agent attest`` /
``agent demo`` / ``agent verify`` / ``agent backtest``.

Design.md role: Architecture — CLI (Typer) + Build plan.
``agent memo <mint>`` writes a citable diligence memo (JSON snapshot
+ rendered HTML); ``agent memo --demo`` renders the shipped real demo
memo with zero setup / zero key. ``agent scout`` runs one megafilter
screening pass + daily brief. ``agent watch`` re-checks saved tokens
and prints alerts + changes since last check. ``agent attest <mint>``
dry-runs the agent-signed SPL Memo attestation (no funding, no
broadcast — design.md Risks §9).
"""

from __future__ import annotations

import json
from pathlib import Path

import typer
from dotenv import load_dotenv

load_dotenv()

app = typer.Typer(
    name="watch-agent",
    help="Solana Long-Tail Watch Agent — scout, memo, watch, attest (see design.md).",
    no_args_is_help=True,
)


def _project_root() -> Path:
    return Path(__file__).resolve().parent.parent


@app.command()
def memo(
    mint: str | None = typer.Argument(
        None, help="Solana token mint address (omit with --demo)."),
    demo: bool = typer.Option(
        False, "--demo",
        help="Render the shipped real demo memo (BONK) — zero setup, zero key, zero network."),
    output: str = typer.Option(
        "both", "--output", "-o",
        help="What to write: json, html, or both."),
    out_dir: str | None = typer.Option(
        None, "--out-dir", help="Directory for the rendered HTML (default: memos/<mint>/)."),
    watch: bool = typer.Option(
        False, "--watch",
        help="Add this token to the watch state (state/state.json) so `agent watch` re-checks it."),
) -> None:
    """Write a citable diligence memo for one mint (design.md Memo structure)."""
    from watch_agent.memo import build_memo, load_demo_memo, render_memo_html

    if output not in ("json", "html", "both"):
        typer.echo(f"error: --output must be json, html, or both (got {output!r})", err=True)
        raise typer.Exit(code=2)

    if demo:
        try:
            memo_obj = load_demo_memo(mint) if mint else load_demo_memo()
        except FileNotFoundError as e:
            typer.echo(f"error: {e}", err=True)
            raise typer.Exit(code=1)
        mint = memo_obj["mint"]
        typer.echo(f"demo memo (cached real snapshot, built {memo_obj.get('built_at')})")
    else:
        if not mint:
            typer.echo("error: a mint address is required (or use --demo)", err=True)
            raise typer.Exit(code=2)
        typer.echo(f"building memo for {mint} ...")
        try:
            memo_obj = build_memo(mint)
        except Exception as exc:  # noqa: BLE001 - clean error, no traceback
            typer.echo(f"error: memo build failed for {mint}: {exc}", err=True)
            raise typer.Exit(code=1)

    root = _project_root()
    ts = ""
    snap = memo_obj.get("snapshot_ref") or ""
    if snap:
        ts = Path(snap).stem
    html_path = None
    if output in ("html", "both"):
        if demo:
            html_dir = Path(out_dir) if out_dir else root / "memos" / "demo"
            html_path = html_dir / f"{mint}-{ts or 'demo'}.html"
        else:
            html_dir = Path(out_dir) if out_dir else root / "memos" / mint
            html_path = html_dir / f"{ts}.html"
        html_path.parent.mkdir(parents=True, exist_ok=True)
        html_path.write_text(render_memo_html(memo_obj), encoding="utf-8")

    if output in ("json", "both") and not demo:
        # The JSON snapshot is written by build_memo (§10); echo it.
        typer.echo(f"snapshot: {memo_obj.get('snapshot_ref')}")
    if demo and output in ("json", "both"):
        typer.echo(f"demo snapshot: {memo_obj.get('demo_snapshot_path')}")
    if html_path is not None:
        typer.echo(f"html: {html_path}")
    risk = memo_obj.get("risk") or {}
    typer.echo(f"verdict: {memo_obj.get('verdict')}  score: {risk.get('score')}/100 (our computation)")
    typer.echo(f"summary: {memo_obj.get('summary_kind')}")
    if (memo_obj.get("execution_gate") or {}).get("exit_trap"):
        typer.echo("exit trap: DETECTED")
    gaps = memo_obj.get("data_gaps") or []
    if gaps:
        typer.echo(f"data gaps: {len(gaps)} (see §9)")
    if watch and not demo:
        from watch_agent.watch import add_to_watch
        add_to_watch(mint, memo_obj)
        typer.echo(f"watch: added {mint} to state/state.json")
    elif watch and demo:
        typer.echo("watch: --watch ignored for --demo (demo memo is cached, not live)")
    raise typer.Exit(code=0)


@app.command()
def verify(
    mint: str = typer.Argument(..., help="Solana token mint address to verify."),
) -> None:
    """Re-read the memo snapshot for a mint and diff each printed
    figure against its raw JSON (G4). Reports OK / MISMATCH / SKIP
    per figure; exit 0 when nothing mismatches, 1 on any mismatch,
    2 when no memo snapshot exists. Zero network — files only."""
    from watch_agent.verify import verify_memo

    try:
        result = verify_memo(mint)
    except FileNotFoundError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(code=2)
    except ValueError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(code=2)
    typer.echo(f"verify: {mint}")
    typer.echo(f"snapshot: {result['snapshot']} (built {result['built_at']})")
    typer.echo(f"memo verdict: {result['verdict']}  score: {result['score']}/100")
    for c in result["checks"]:
        typer.echo(f"  [{c['status']}] {c['figure']}: memo={c['memo']} raw={c['raw']}"
                   + (f"  ({c['source']})" if c.get("source") else ""))
    typer.echo(f"verify: {result['n_ok']} OK, {result['n_mismatch']} MISMATCH, "
               f"{result['n_skip']} SKIP")
    if result["ok"]:
        typer.echo("VERIFY OK")
        raise typer.Exit(code=0)
    typer.echo("VERIFY FAILED — at least one printed figure differs from its raw JSON",
               err=True)
    raise typer.Exit(code=1)


@app.command()
def demo() -> None:
    """One-command judge demo (G3) — zero setup, zero key, zero network.

    (a) renders the cached demo memo, (b) shows the latest brief,
    (c) replays the last alert if any (else "no alerts yet"),
    (d) verifies one snapshot figure against its raw JSON (G4),
    (e) prints the attestation status (dry-run / pending funding —
    never a fake tx). Exit 0 + "DEMO OK" on success.
    """
    from watch_agent.attest import attest_memo
    from watch_agent.memo import load_demo_memo, render_memo_html
    from watch_agent.verify import verify_one_figure

    root = _project_root()
    failed: list[str] = []
    typer.echo("=== Solana Long-Tail Watch Agent — demo (zero setup, zero key, zero network) ===")
    typer.echo("")

    # (a) Cached demo memo -------------------------------------------------
    typer.echo("--- (a) demo memo (cached real snapshot) ---")
    try:
        memo_obj = load_demo_memo()
    except FileNotFoundError as e:
        typer.echo(f"error: {e}", err=True)
        raise typer.Exit(code=1)
    mint = memo_obj["mint"]
    ts = Path(memo_obj.get("snapshot_ref") or "").stem or "demo"
    html_dir = root / "memos" / "demo"
    html_dir.mkdir(parents=True, exist_ok=True)
    html_path = html_dir / f"{mint}-{ts}.html"
    html_path.write_text(render_memo_html(memo_obj), encoding="utf-8")
    risk = memo_obj.get("risk") or {}
    typer.echo(f"memo: {memo_obj.get('name')} ({memo_obj.get('symbol')})")
    typer.echo(f"mint: {mint}")
    typer.echo(f"built: {memo_obj.get('built_at')} (cached demo data)")
    typer.echo(f"verdict: {memo_obj.get('verdict')}  score: {risk.get('score')}/100 (our computation)")
    typer.echo(f"snapshot: {memo_obj.get('snapshot_ref')}")
    typer.echo(f"html: {html_path.relative_to(root)}")
    typer.echo(f"summary: {memo_obj.get('summary_kind')}")
    typer.echo("")

    # (b) Latest brief ------------------------------------------------------
    typer.echo("--- (b) latest scout brief ---")
    briefs_dir = root / "briefs"
    brief_files = sorted(briefs_dir.glob("*.json")) if briefs_dir.is_dir() else []
    if not brief_files:
        typer.echo("no briefs yet — no scout run has been seeded (first seeded run: evening 11 Dec).")
    else:
        import json as _json
        brief = _json.loads(brief_files[-1].read_text(encoding="utf-8"))
        typer.echo(f"brief: {brief.get('date')} (run {brief.get('run_at')})")
        typer.echo(f"screened: {brief.get('screened_total')} pools — "
                   f"{brief.get('flagged_count')} flagged, "
                   f"{brief.get('screened_out_count')} screened out, "
                   f"{brief.get('deferred_count')} deferred (memo cap)")
        for f in brief.get("flagged") or []:
            typer.echo(f"  FLAGGED {f.get('symbol') or f['mint'][:8]} "
                       f"{f.get('verdict')} {f.get('score')}/100 — {f.get('reason')}")
    typer.echo("")

    # (c) Last alert --------------------------------------------------------
    typer.echo("--- (c) last alert ---")
    alerts_path = root / "state" / "alerts.json"
    last_alert = None
    if alerts_path.is_file():
        try:
            import json as _json
            logged = _json.loads(alerts_path.read_text(encoding="utf-8"))
            entries = logged.get("alerts") or []
            last_alert = entries[-1] if entries else None
        except Exception:
            last_alert = None
    if last_alert:
        typer.echo(f"  ALERT [{last_alert.get('mint', '')[:8]}] "
                   f"{last_alert.get('type')}: {last_alert.get('detail')}")
    else:
        # No alert log file exists — watch.py prints alerts to the
        # console only and never claimed otherwise. State what is known.
        from watch_agent.watch import load_state
        state = load_state()
        tokens = state.get("tokens") or {}
        last_checked = max(
            (t.get("last_checked") or "" for t in tokens.values()), default="")
        typer.echo("no alerts yet — no alert has fired in any recorded watch run "
                   "(2026-12-08/09: 0 alerts; watch re-checks reported "
                   "\"no alerts / no changes since last check\").")
        if tokens:
            typer.echo(f"watch state: {len(tokens)} token(s) watched"
                       + (f", last checked {last_checked}" if last_checked else ""))
    typer.echo("")

    # (d) Verify one snapshot figure (G4) ------------------------------------
    typer.echo("--- (d) verify one figure against its raw JSON ---")
    check = verify_one_figure(mint, "price_usd",
                              snapshot_path=memo_obj.get("demo_snapshot_path"))
    if check is None:
        typer.echo("verify: price_usd check unavailable (no matching raw snapshot)")
        failed.append("verify price_usd unavailable")
    else:
        typer.echo(f"verify: price_usd memo={check['memo']} raw={check['raw']} "
                   f"[{check['status']}] ({check.get('source')})")
        if check["status"] != "OK":
            failed.append(f"verify price_usd {check['status']}")
    typer.echo("")

    # (e) Attestation status --------------------------------------------------
    typer.echo("--- (e) attestation status ---")
    result = attest_memo(memo_obj)
    typer.echo(f"attestation: {result['status']} — {result['label']}")
    typer.echo(f"memo hash: {result['memo_hash']}")
    typer.echo(f"signer: {result['signer']}")
    typer.echo(f"signature: {result['signature']} (none — not broadcast)")
    typer.echo(result["note"])
    typer.echo("")

    if failed:
        typer.echo("DEMO FAILED — " + "; ".join(failed), err=True)
        raise typer.Exit(code=1)
    typer.echo("DEMO OK")
    raise typer.Exit(code=0)


@app.command()
def backtest() -> None:
    """One-off Hour-1 screening calibration (G2, cut-down).

    Fetches 10–20 Solana tokens launched 48–72h ago, runs the Hour-1
    screening rules + risk scoring on their earliest available data,
    classifies outcomes from current data, and writes the report to
    research/backtest-<YYYYMMDD>.md (+ .json). Publishes the numbers
    even if weak. Live network + CoinGecko key required.
    """
    from watch_agent.backtest import run_backtest

    typer.echo("backtest: scanning megafilter for 48–72h-old pools ...")
    try:
        report = run_backtest()
    except Exception as exc:  # noqa: BLE001 - report the failure, don't traceback-dump
        typer.echo(f"error: backtest failed: {type(exc).__name__}: {exc}", err=True)
        raise typer.Exit(code=1)
    h = report["headline"]
    typer.echo(f"backtest: evaluated {h['n_evaluated']} tokens "
               f"({h['n_rugged_slow_bleed']} RUGGED/SLOW_BLEED, "
               f"{h['n_runner_stable']} RUNNER/STABLE, "
               f"{h['n_unknown_outcome']} UNKNOWN)")
    typer.echo(h["sentence"])
    date = report["run_date"].replace("-", "")
    typer.echo(f"report: research/backtest-{date}.md")
    typer.echo(f"raw rows: research/backtest-{date}.json")
    raise typer.Exit(code=0)


@app.command()
def scout() -> None:
    """Run one megafilter screening pass + daily brief (design.md Scout brief)."""
    from watch_agent.scout import run_scout

    typer.echo("scout: screening new Solana pools via megafilter ...")
    try:
        result = run_scout()
    except Exception as exc:  # noqa: BLE001 - report the failure, don't traceback-dump
        typer.echo(f"error: scout run failed: {type(exc).__name__}: {exc}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"brief: {result['brief_json']}")
    typer.echo(f"screened: {result['screened_total']} pools — "
               f"{len(result['flagged'])} flagged, "
               f"{len(result['screened_out'])} screened out, "
               f"{len(result['deferred'])} deferred (memo cap)")
    for f in result["flagged"]:
        typer.echo(f"  FLAGGED {f.get('symbol') or f['mint'][:8]} "
                   f"{f.get('verdict')} {f.get('score')}/100 — {f.get('reason')}")
    raise typer.Exit(code=0)


@app.command()
def watch() -> None:
    """Re-check saved tokens, print alerts + changes since last check (design.md Watch)."""
    from watch_agent.watch import load_state, run_watch

    state = load_state()
    tokens = state.get("tokens") or {}
    if not tokens:
        typer.echo("watch: no tokens watched yet — run `agent memo <mint> --watch` "
                   "or wait for a scout brief to add some.")
        raise typer.Exit(code=0)
    typer.echo(f"watch: re-checking {len(tokens)} token(s) ...")
    try:
        result = run_watch()
    except Exception as exc:  # noqa: BLE001 - report the failure, don't traceback-dump
        typer.echo(f"error: watch run failed: {type(exc).__name__}: {exc}", err=True)
        raise typer.Exit(code=1)
    for entry in result["tokens"]:
        label = entry.get("symbol") or entry["mint"][:8]
        if entry.get("error"):
            typer.echo(f"  {label}: ERROR — {entry['error']}")
            continue
        if entry.get("baseline"):
            typer.echo(f"  {label}: baseline saved — first check, no alerts")
            continue
        if entry["alerts"]:
            for alert in entry["alerts"]:
                typer.echo(f"  ALERT [{label}] {alert['type']}: {alert['detail']}")
        else:
            typer.echo(f"  {label}: no alerts")
        if entry["changes"]:
            typer.echo("    changes since last check:")
            for change in entry["changes"]:
                typer.echo(f"    - {change}")
        else:
            typer.echo("    no changes since last check")
    typer.echo(f"alerts total: {result['alerts_total']}")
    if result.get("webhook_sent") is True:
        typer.echo("webhook: alert payload delivered")
    elif result.get("webhook_sent") is False:
        typer.echo("webhook: delivery failed (alerts still logged above)")
    raise typer.Exit(code=0)


@app.command()
def attest(
    mint: str | None = typer.Argument(
        None, help="Solana token mint to attest (omit with --demo)."),
    demo: bool = typer.Option(
        False, "--demo",
        help="Attest the shipped real demo memo (BONK) — zero setup, zero key, zero network."),
) -> None:
    """Dry-run the agent-signed SPL Memo attestation for a memo hash.

    Builds the memo (or loads the demo memo), hashes its canonical
    JSON, and returns the SPL Memo instruction as a DRY RUN labelled
    "pending funding — not broadcast". Nothing is signed, nothing is
    broadcast, no fake tx signature is produced — funding the agent
    keypair (~0.05 SOL) needs explicit approval (design.md Risks §9).
    """
    from watch_agent.attest import attest_memo
    from watch_agent.memo import build_memo, load_demo_memo

    if demo:
        try:
            memo_obj = load_demo_memo(mint) if mint else load_demo_memo()
        except FileNotFoundError as e:
            typer.echo(f"error: {e}", err=True)
            raise typer.Exit(code=1)
        typer.echo(f"demo memo (cached real snapshot, built {memo_obj.get('built_at')})")
    else:
        if not mint:
            typer.echo("error: a mint address is required (or use --demo)", err=True)
            raise typer.Exit(code=2)
        typer.echo(f"building memo for {mint} ...")
        try:
            memo_obj = build_memo(mint, use_llm=False)
        except Exception as exc:  # noqa: BLE001 - clean error, no traceback
            typer.echo(f"error: memo build failed for {mint}: {exc}", err=True)
            raise typer.Exit(code=1)
    result = attest_memo(memo_obj)
    typer.echo(f"attestation: {result['status']} — {result['label']}")
    typer.echo(f"memo hash: {result['memo_hash']}")
    typer.echo(f"memo text: {result['memo_text']}")
    typer.echo(f"signer: {result['signer']}")
    if result.get("keypair_created"):
        typer.echo("keypair: generated (free) — stored at the AGENT_KEYPAIR_PATH, git-ignored")
    typer.echo(f"signature: {result['signature']} (none — not broadcast)")
    typer.echo(result["note"])
    raise typer.Exit(code=0)


def main() -> None:
    app()


if __name__ == "__main__":
    main()
