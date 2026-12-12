# Demo + verify + backtest — Phase 4b (2026-12-09)

**Run:** 2026-12-09 ~04:00–04:35 WIB (API timestamps 2026-12-08 21:00–21:25 UTC)
**Code:** `solana-longtail-watch-agent/watch_agent/{cli.py (demo/verify/backtest verbs),
verify.py (new, G4), backtest.py (new, G2 cut-down), coingecko.py
(token_ohlcv_hour added)}`, `README.md` rewritten, `LICENSE` (MIT) added,
`docs/screenshots/README.md` (capture instructions).
**No key material in this report, the code, or the README** (grep §5).
Nothing was tagged, submitted, posted to X, funded, or broadcast.

## 1. `agent demo` — exit 0, DEMO OK

Zero setup / zero key / zero network (~1s). Full output is pasted in the
README ("Try it in 60 seconds"); the run at 2026-12-09 ~04:12 WIB:

- (a) Demo memo: Bonk (Bonk), mint `DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263`,
  built 2026-12-08T21:07:40.322412Z, **PASS 81/100**, snapshot
  `memos/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263/1796764060.json`,
  html `memos/demo/…-1796764060.html`, summary "template summary — LLM unavailable".
- (b) Latest brief: **2026-12-08** (run 2026-12-08T20:58:35Z) — 20 screened,
  5 flagged (CLAUDIA PASS 80; ACR/ANTS/QRL/梁杰财 CAUTION 46–54), 3 screened
  out (pool age < 1h), 12 deferred (memo cap).
- (c) Last alert: **no alerts yet** — no alert has fired in any recorded
  watch run (2026-12-08/09: 0 alerts); watch state holds 1 token (BONK),
  last checked 2026-12-08T20:57:06Z. (Watch prints alerts to the console
  only — there is no alert log file to replay from, and the demo says so
  instead of inventing one.)
- (d) Verify one figure: `price_usd memo=1.8969273e-06 raw=1.8969273e-06 [OK]`.
- (e) Attestation: **dry-run — pending funding — not broadcast**, memo hash
  `dde3e4540d455ec9f8d63241ab1303426b718637b8796236522c7bd078535973`,
  signer `GpVV1sNtVsGiuZay81vnz4FXRFyKVjF478bZMceWgMap`, signature None.

Note: `load_demo_memo()` always renders the NEWEST memo snapshot. A memo
built by the parallel templates agent at 21:07:40Z became the demo memo
during this phase (previously 1796762955, built 20:49:15Z). The README pins
the 21:07:40Z built_at/snapshot so the pasted output stays checkable even
as newer memos land.

## 2. `agent verify <mint>` — VERIFY OK

`agent verify DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263` (newest memo
snapshot 1796763448, built 2026-12-08T20:57:28Z at first run; re-run on the
newest snapshot after the 21:07 memo landed): **13 OK, 0 MISMATCH, 0 SKIP** —
price, FDV, market cap, reserve, 24h volume, GT score, mint/freeze revoked,
top-10 share, holder count, OHLCV rows, recomputed risk score (81) and
verdict (PASS) all match their raw JSON. Cross-check on a second mint:
`agent verify CgG4AYjCMAtuvUxzN43qeuwk9LC3onhQDwcg2iTuzUQ` (ACR): also
**13 OK, 0 MISMATCH, 0 SKIP** (score 51, CAUTION). One bug found and fixed
in-run: the verdict check used identity (`is`) on strings — PASS vs PASS
reported MISMATCH until changed to equality.

## 3. Backtester — headline numbers (published even though imperfect)

Full report: `research/backtest-20261209.md` (+ `.json` with the raw rows).
Run 2026-12-08T21:12:21Z (UTC), window pools created 48–72h before the run.

> **Hour-1 screening would have flagged 14 of 14 RUGGED/SLOW_BLEED and passed 2 of 3 RUNNER/STABLE.**

Evaluated 17 tokens (15 systematic megafilter sample + the 2 pools passing
the scout's own megafilter query in the window, GOTF + UOX): 14
RUGGED/SLOW_BLEED, 3 RUNNER/STABLE, 0 UNKNOWN. The 2 passed good tokens are
GOTF (STABLE +48.6%, PASS 92) and UOX (RUNNER +124.2%, PASS 88). The 1 miss
is the stablecoin USDD (STABLE, BLOCK 38 — flagged on the token-level
reserve quirk: pool $2M, token-level reserve $14).

Honest reading (in the report + README): all 14 bad tokens were RUGGED by
the **staleness rule** (last trade 35–69h ago — pumped, then no trades at
all, no exit), not by a price crash; they were caught mostly by GT < 60 +
current 24h volume $0. One (G0TF) scored PASS 72/100 — the GT screen caught
what the rubric passed. Caveats in the report: Hour-1 figures are
current-value proxies (no time travel), survivorship bias (scan query
enforces current reserve ≥ $200k, so the reserve floor is vacuous in this
sample), n=17, final re-run 13 Dec.

Method fix in-run: the first attempt used daily OHLCV and came back 11/17
UNKNOWN (most 48–72h-old tokens return 1 daily row). Re-ran on HOURLY OHLCV
(`/ohlcv/hour`, limit 72 — new `CoinGeckoClient.token_ohlcv_hour`) plus the
staleness rule; the daily-OHLCV attempt's files were deleted, not kept as a
second report.

## 4. README — rewritten to the §4.1 outline (245 lines)

`solana-longtail-watch-agent/README.md`: one line, 4 verifiable badges
(MIT, Python 3.11, CoinGecko API, Solana Mainnet), hero GIF slot (TODO),
"Try it in 60 seconds" with `agent demo` first + real excerpted output,
loop Mermaid diagram, track-record table (real 2026-12-08 brief, labelled
day 1 of the seed run), calibration line (real backtest numbers, with the
staleness/USDD honesty), real sample memo (BONK, built 2026-12-08T21:07:40Z,
snapshot linked), endpoint table (only endpoints actually called —
`search_pools` is NOT called anywhere and is excluded), "How Solana is used"
(RPC cross-check; Token-2022 extensions NOT claimed — rendered "unknown —
not checked"; Jupiter buy+sell + Exit Trap; agent-signed attestation +
"pending funding" honesty), "What the model writes vs what the rules decide"
(6 lines), published rubric table, "Why not Yan's agent?" (paragraph +
table, repo linked), "What it refuses", full Setup, CLI/API list with real
examples, Attribution & Licence (MIT, Not financial advice). `LICENSE`
(MIT, pikyoe 2026) created — it did not exist before.

## 5. Key-material check

`grep -rE "(api[_-]?key|x-cg-pro-api-key).{0,20}[A-Za-z0-9]{20,}"` over
`watch_agent/{verify,backtest,cli}.py`, `README.md`, `LICENSE`, `docs/` and
`grep -r "CG-"` over the same: **no matches**. The CoinGecko key travels
only via the Secure Vault surrogate and is never printed, logged, or
written to disk. `py_compile` passes on all touched modules.

## 6. Still TODO for 13 Dec (not done here)

- **Hero GIF** `docs/screenshots/demo.gif` — record `agent demo` in a
  1280×720 terminal, ~20s loop. Instructions: `docs/screenshots/README.md`.
- **Screenshots** `docs/screenshots/memo-bonk.png` (live memo page:
  gauge + verdict + KPI strip) and `docs/screenshots/track-record.png`
  (landing §3 table, once ≥ 2 briefs exist) — live pages only, committed
  to the repo.
- **Demo video** ≤3 min (14 Dec) — shot list in
  `research/references-20261209.md` §4.2; not recorded here.
- **Backtest re-run** 13 Dec on a fresh 48–72h window
  (`research/backtest-20261213.md`); this run's numbers are superseded
  then, not silently edited.
- **Clean-clone test** (13 Dec) — the README's code blocks were verified
  by running, not by a clean clone yet.
- The parallel templates agent owns `templates/`, `app.py`, `memo.py`,
  `risk.py`, `scout.py`, `watch.py`, `attest.py`, `llm.py` — untouched here
  (its `templates/memo.html`, `app.py`, `memo.py`, `jupiter.py`,
  `solana_rpc.py`, `templates/landing.html`, `templates/partials/` changes
  in git status are NOT mine).

## 7. Files changed / added by this phase (uncommitted — parent commits after review)

Modified (repo `solana-longtail-watch-agent/`):
- `README.md` — rewritten (245 lines).
- `watch_agent/cli.py` — new `demo` / `verify` / `backtest` verbs.
- `watch_agent/coingecko.py` — new `token_ohlcv_hour()` client method.

Added (repo):
- `watch_agent/verify.py` — G4 per-figure verification.
- `watch_agent/backtest.py` — G2 cut-down one-off backtester.
- `LICENSE` — MIT.
- `docs/screenshots/README.md` — GIF/screenshot capture instructions.

Added (hackathon dir, outside the repo):
- `research/backtest-20261209.md` + `research/backtest-20261209.json` — backtest report + raw rows.
- `research/demo-backtest-20261209.md` — this report.

Generated by runs (untracked, by design — the clients snapshot every fetch):
- `memos/demo/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263-1796763448.html`,
  `…-1796764060.html` — demo renders.
- `memos/<17 backtest mints>/`, `memos/megafilter/`, `memos/simple-price/` —
  raw fetch snapshots from the backtest (token info/data/OHLCV, megafilter
  pages, Jupiter SOL-price calls).
- Deleted in-run: `research/backtest-20261208.{md,json}` (first attempt,
  daily-OHLCV flaw) and `memos/probe-{day,hour}/` (probe scratch).
