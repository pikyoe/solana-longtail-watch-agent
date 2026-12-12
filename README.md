# Solana Long-Tail Watch Agent

> It watches new Solana pools while you sleep, writes you a citable screening memo for each one worth a look, and alerts you when a flagged token changes. For a Solana trader about to buy a long-tail token.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](pyproject.toml)
[![Data by CoinGecko API](https://img.shields.io/badge/data-CoinGecko%20API-4CC38A.svg)](https://www.coingecko.com/en/api)
[![Solana Mainnet](https://img.shields.io/badge/Solana-Mainnet-9945FF.svg)](https://solana.com)

![agent demo — real terminal output, 2026-12-12](docs/screenshots/demo-terminal.png)

[Live demo memo](memos/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263/1796764060.json) · Demo video ≤3 min — recorded 14 Dec · [Briefs](briefs/) · [Snapshots](memos/) · [Backtest](research/backtest-20261212.md)

## Try it in 60 seconds (no key, no wallet)

```bash
git clone https://github.com/pikyoe/solana-longtail-watch-agent.git
cd solana-longtail-watch-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -e .
agent demo            # renders the real cached BONK memo + latest brief + last alert + verifies one figure
```

Expected output (real run, 2026-12-12 — your `built_at`, memo hash and signer will differ; the brief section shows the latest dated brief in `briefs/`):

```
=== Solana Long-Tail Watch Agent — demo (zero setup, zero key, zero network) ===

--- (a) demo memo (cached real snapshot) ---
memo: Bonk (Bonk)
mint: DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263
built: 2026-12-08T21:07:40.322412Z (cached demo data)
verdict: PASS  score: 81/100 (our computation)
snapshot: memos/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263/1796764060.json
html: memos/demo/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263-1796764060.html
summary: template summary — LLM unavailable

--- (b) latest scout brief ---
brief: 2026-12-11 (run 2026-12-11T13:57:34.388921Z)
screened: 20 pools — 5 flagged, 6 screened out, 9 deferred (memo cap)
  FLAGGED UOF PASS 82/100 — Risk score 82/100 (our computation): weakest factor is comparables at 25.0/100 — reserve/FDV 0.001 vs peer median 0.010 (0.08x).
  FLAGGED UOF PASS 82/100 — Risk score 82/100 (our computation): weakest factor is comparables at 40.0/100 — reserve/FDV 0.001 vs peer median 0.010 (0.11x).
  FLAGGED NBR PASS 82/100 — Risk score 82/100 (our computation): weakest factor is volatility at 50.0/100 — insufficient OHLCV history for drawdown — neutral 50.
  FLAGGED NBR PASS 82/100 — Risk score 82/100 (our computation): weakest factor is volatility at 50.0/100 — insufficient OHLCV history for drawdown — neutral 50.
  FLAGGED STONK PASS 82/100 — Risk score 82/100 (our computation): weakest factor is comparables at 40.0/100 — reserve/FDV 0.066 vs peer median 0.010 (6.37x).

--- (c) last alert ---
no alerts yet — no alert has fired in any recorded watch run (2026-12-08/09: 0 alerts; watch re-checks reported "no alerts / no changes since last check").
watch state: 11 token(s) watched, last checked 2026-12-11T13:57:34.380821Z

--- (d) verify one figure against its raw JSON ---
verify: price_usd memo=1.8969273e-06 raw=1.8969273e-06 [OK] (/onchain/networks/solana/tokens/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263?include=top_pools)

--- (e) attestation status ---
attestation: dry-run — pending funding — not broadcast
memo hash: dde3e4540d455ec9f8d63241ab1303426b718637b8796236522c7bd078535973
signer: GpVV1sNtVsGiuZay81vnz4FXRFyKVjF478bZMceWgMap
signature: None (none — not broadcast)
Keypair is unfunded — funding (~0.05 SOL) needs Riandi's explicit approval (design.md Risks §9). No transaction was built, signed, or broadcast; no signature is claimed.

DEMO OK
```

> Note on section (e): that is the demo's cached attestation text. The demo memo hash above (`dde3e454…35973`) was attested on-chain for real on 2026-12-12 with operator approval — SPL Memo tx [explorer](https://explorer.solana.com/tx/5CNN47mFGcKBwMiPeWLo2atcyh8tziUg26G3yiaqs67Q3CXkkcgk97hQ7RzGFtsZMnqqLBGQHDmHu8kEPozuxLe7), fee 0.000005 SOL, signed by the agent keypair. See "How Solana is used" below.

## What it does (the loop)

```mermaid
flowchart LR
    A[Discover\nmegafilter, operator-scheduled] --> B[Screening\ncitable memo]
    B --> C[Watch\nre-check saved tokens]
    C --> D[Alert\nbrief + webhook]
    D --> A
```

- **Discover** — `agent scout` screens new Solana pools via megafilter against the published rules (`config.json`: GT ≥ 60, reserve ≥ $10k, 24h volume ≥ $5k, pool age 1–72h) and writes a dated brief to `briefs/<YYYY-MM-DD>.json` / `.md`.
- **Screening memo** — each passing pool gets a full memo: verdict first (PASS / CAUTION / BLOCK), one cited sentence per reason, screening score 0–100 with the rubric printed in the memo, and a raw JSON snapshot per memo so every figure is reproducible. The score combines liquidity/volume, holder concentration, mint/freeze authority status, volatility, reserve/FDV vs peers, and Jupiter exit impact — it does not audit contract code or team, and Token-2022 extensions render "unknown — not checked".
- **Watch** — `agent watch` re-checks saved tokens against their snapshots and alerts on score-band change, mint/freeze authority flip, top-holder dump > 10pp, or liquidity drop > 30%.
- **Alert** — alerts print to the console and (optionally) POST to a webhook. No email, no daemon, no database — state is one JSON file.

**Semi-autonomous, precisely:** once invoked, screening, memo building, watch diffing and alerting run by themselves with no prompt. What does not run by itself today: scheduling (`agent scout` / `agent watch` are CLI commands an operator puts on cron — the dated briefs below were seeded runs), and attestation broadcast (each broadcast needs explicit operator approval; the first was sent 2026-12-12 — see "How Solana is used").

## Early results (dated briefs)

| Date | Screened | Flagged | Rejected (top reason) | Alert |
|---|---|---|---|---|
| [2026-12-08](briefs/2026-12-08.md) | 20 | 5 (1 PASS, 4 CAUTION) | 3 (pool age < 1h, too fresh to judge) | none yet |
| [2026-12-11](briefs/2026-12-11.md) | 20 | 5 (5 PASS, all 82/100: UOF ×2 mints, NBR ×2 mints, STONK) | 6 (pool age > 72h, no longer new) | none yet |
| [2026-12-12](briefs/2026-12-12.md) | 20 | 5 (2 PASS: NBR 82/100, NBR 80/100; 3 CAUTION 51/100: meetmotes, UOF, NBR — holder concentration) | 0 | none yet |

Three seeded scout runs so far (8, 11 and 12 Dec UTC; the latest run at 2026-12-12T18:31Z); the watch list grew to 16 tokens after the 12 Dec run. The brief files are the early record: every flagged pool links to its memo snapshot, every screened-out pool names its rule and its number. Deferred pools (passed screening, memo cap reached) are listed too — nothing is silently dropped.

![Scout brief 2026-12-11 — real output](docs/screenshots/brief-2026-12-11.png)

Early evaluation — does the rubric mean anything? Two dated backtest runs on tokens launched 48–72h before each run (systematic megafilter sample, no hand-picked mints):

- **2026-12-12 run (n=16): Hour-1 screening would have flagged 15 of 15 RUGGED/SLOW_BLEED and passed 1 of 1 RUNNER/STABLE.** All 15 bad tokens were RUGGED by the staleness rule (last trade 37–71h ago — no trades, no exit) and every one also scored CAUTION (48–69/100, none PASS) with GT < 60 and current 24h volume $0. The one stable token (USOV, +24% over 58 hourly rows, still trading) scored PASS 92/100 and passed every rule. Full report: [research/backtest-20261212.md](research/backtest-20261212.md).
- **2026-12-09 run (n=17): flagged 14 of 14 RUGGED/SLOW_BLEED, passed 2 of 3 RUNNER/STABLE** — one rugged token (G0TF) scored PASS 72/100 and was caught by the GT screen only; the one miss was the stablecoin USDD, flagged on a token-level reserve quirk. Full report: [research/backtest-20261209.md](research/backtest-20261209.md).

Baseline (filter only, no score): the samples are drawn by pool age (48–72h) + the $200k megafilter reserve floor, so accepting everything that draw returns — no score, no GT/volume rules — accepts 15/15 RUGGED/SLOW_BLEED in the systematic draw on 2026-12-12 (14/15 on 2026-12-09; combined 29/30, 96.7%). With screening + score, PASSED was 1 token on 2026-12-12 and 2 on 2026-12-09, 0 of 3 rugged; FLAGGED was 30 tokens, 29 rugged and 1 stable (the USDD stablecoin). That is separation inside these samples, not proof the score beats the filter at Hour 1: the inputs are current-value proxies (a token that already stopped trading mechanically shows $0 current volume and a low GT score when measured), every PASSED token entered via the GT-passing scout query rather than the systematic draw, and n is small. Early results consistent with the hypothesis — not validation.

Read both with the caveats printed in the reports: small samples, Hour-1 figures are current-value proxies (not time travel), and the scan's $200k reserve floor excludes pools whose reserve already collapsed below it — disproportionately completed rugs — so the observed rug rate understates the rate among all 48–72h launches and the reserve rule itself is not evaluated by these samples. Screening thresholds and rubric weights did not change between the two runs; one data-validity bugfix did land after the 2026-12-09 run (corrupt holder distribution → unknown/neutral instead of feeding the score), which affected the holder factor in 15 of 16 rows on 2026-12-12 — disclosed in that report, not outcome tuning.

## A real memo (sample — BONK, built live 2026-12-08T21:07:40Z)

See the live memo page — gauge, verdict pill, KPI strip — at `GET /memo/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263` when the API is running. Every printed figure diffs clean against its raw JSON snapshot (`agent verify`, 13 OK / 0 MISMATCH, run 2026-12-12). That proves the printed figures are reproducible from the stored data — it says nothing about prediction quality:

![agent verify BONK — 13/13 figures match the raw snapshot](docs/screenshots/verify-bonk.png)

- **Verdict: PASS 81/100** — weakest factor holder concentration 60/100 (top-10 hold 40.74%); authorities revoked, GT 56.6, reserve $1,305,031, worst sell impact 0.002% (no Exit Trap).
- Full memo HTML: `memos/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263/1796764060.json` is the raw snapshot; the rendered page is served at `GET /memo/<mint>`.
- No hand-written sample anywhere in this repo — the demo memo is a real memo built by `watch_agent.memo.build_memo` from live fetched data.

## How CoinGecko API is used

Only endpoints the code actually calls (no others):

| Capability | Endpoint | Role |
|---|---|---|
| Scout: screen new pools | `GET /onchain/pools/megafilter` | New Solana pools, `good_gt_score` check, reserve floor, newest first |
| Memo §1–2: identity, price, liquidity, FDV | `GET /onchain/networks/solana/tokens/{mint}/info` | Name/symbol, GT score + breakdown, mint/freeze authority, holder distribution |
| Memo §1–2: price, reserve, volume, top pools | `GET /onchain/networks/solana/tokens/{mint}?include=top_pools` | Price, FDV, market cap, total reserve, 24h volume |
| Memo §5: volatility & drawdown | `GET /onchain/networks/solana/tokens/{mint}/ohlcv/day?limit=30` | Daily closes (newest-first on the wire, sorted before use) |
| Backtest: hourly outcomes | `GET /onchain/networks/solana/tokens/{mint}/ohlcv/hour?limit=72` | Hourly closes — daily rows are too coarse for 48–72h-old tokens |
| Memo §4: holder concentration | `GET /onchain/networks/solana/tokens/{mint}/top_holders` | Top-10 holders (percentage + value + label); alive for Solana after the 1 Dec 2026 holder-data removal |
| Memo §5: wash footnote | `GET /onchain/networks/solana/tokens/{mint}/trades` | 300 sampled trades, `is_anomalous` flag |
| Jupiter gate: SOL price | `GET /simple/price?ids=solana&vs_currencies=usd` | SOL/USD for sizing Jupiter quotes |

Every figure carries a citation (`endpoint` + `field` + `fetched_at` + `source`: `coingecko` | `solana_rpc` | `jupiter`) and every memo links its raw fetch JSON snapshot (`memos/<mint>/<timestamp>.json`, keys stripped). `agent verify <mint>` re-reads the snapshot and diffs each printed figure against the raw JSON — 13/13 OK on BONK (run 2026-12-09); reproducibility evidence, not prediction evidence.

## How Solana is used

- **Solana RPC** (`SOLANA_RPC_URL`, public default): `getAccountInfo` cross-checks mint/freeze authority and SPL vs Token-2022 against CoinGecko's answer. Token-2022 extensions (`transferFeeConfig`, `permanentDelegate`, `transferHook`, `nonTransferable`) are **NOT checked** — the memo renders them "unknown — not checked", never "safe". `getTokenLargestAccounts` is deliberately NOT called: the public RPC 429s it after ~2 calls and takes ~23–35s to fail (verified 2026-12-09); CoinGecko `top_holders` is the primary holder source.
- **Jupiter Quote API v1** (`lite-api.jup.ag/swap/v1/quote`, free, read-only): the execution gate (memo §7) — buy AND sell quotes at $100 / $500 / $2,000. If sell slippage is far worse than buy slippage at the same size, the memo flags **Exit Trap Detected**, which caps the verdict at CAUTION and forces BLOCK at the $100 size or ≥ 5% worst sell impact — regardless of the 0–100 score. (v6 `quote-api.jup.ag/v6/quote` returns empty replies from this VM, verified 2026-12-09; v1 has the same response shape and works.)
- **Agent-signed SPL Memo attestation**: the agent's own keypair notarizes each memo/brief SHA-256 onchain; the Explorer link goes in the memo header. The keypair is generated free on first use (`agent-keypair.json`, git-ignored, mode 0600) and was funded with 0.001 SOL on 2026-12-09 (signer `GpVV1sNtVsGiuZay81vnz4FXRFyKVjF478bZMceWgMap`). **First attestation broadcast on-chain 2026-12-12** (operator-approved): SPL Memo tx [explorer](https://explorer.solana.com/tx/5CNN47mFGcKBwMiPeWLo2atcyh8tziUg26G3yiaqs67Q3CXkkcgk97hQ7RzGFtsZMnqqLBGQHDmHu8kEPozuxLe7) notarizes the demo memo hash `dde3e454…35973`, fee 0.000005 SOL, finalized at slot 480676201. The `agent attest` CLI still defaults to a clearly-labelled dry-run; broadcasting needs explicit operator approval each time, and no fake tx signature is ever produced.

## What the model writes vs what the rules decide

1. **The agent architecture is the AI answer.** It PERCEIVES (CoinGecko onchain + Solana RPC + Jupiter, once invoked), REASONS (published rubric → verdict, screening rules → flagged pools, diff → alerts), and ACTS (writes memos/briefs and builds an SPL Memo attestation of each hash with its own keypair — first broadcast on-chain 2026-12-12 with operator approval, [explorer](https://explorer.solana.com/tx/5CNN47mFGcKBwMiPeWLo2atcyh8tziUg26G3yiaqs67Q3CXkkcgk97hQ7RzGFtsZMnqqLBGQHDmHu8kEPozuxLe7)). Semi-autonomous: the loop runs itself; scheduling and broadcast approval are the operator's.
2. **Rule-based, auditable decisions are a feature.** Every verdict is reproducible from the cited JSON — a black-box LLM verdict would be LESS grounded, not more.
3. **The LLM writes the summary prose only** (`watch_agent/llm.py`, Apinex free tier — DeepSeek v4 Pro first, GLM 5.3 fallback). It receives ONLY structured figures and writes prose — never a figure, a verdict, or a score (output is validated: any digit or verdict word rejects it to the template).
4. **If the LLM call fails, times out, or no key is configured**, the memo falls back to the template narrative and labels it ("template summary — LLM unavailable").
5. **The product works fully without the LLM.** Scout and watch builds run with the LLM off (fast, deterministic); it is for on-demand `agent memo` only.
6. **What we do NOT do:** no LLM at runtime for screening, verdicts, scores, or alerts; no free-tier dependence on the critical path.

## Risk rubric (published — weights + bands + formula)

| Factor | Weight | What it measures |
|---|---|---|
| Liquidity | 25 | Total reserve tiers; 24h volume/reserve > 20x caps at 50 (wash-volume suspicion) |
| Holder concentration | 20 | Top-10 holder share tiers |
| Authority risk | 15 | Mint/freeze revoked or live; GT score < 40: −15, 40–60: −5 |
| Volatility | 20 | Max drawdown tiers over the OHLCV window; < 2 rows = neutral 50 |
| Comparables | 10 | Reserve/FDV vs the peer median (curated peers in `config.json`) |
| Jupiter gap | 10 | Worst sell-side price impact; Exit Trap = 0 |

Bands: **PASS ≥ 70, CAUTION 45–69, BLOCK < 45**. Formula (printed in every memo §8): `score = (25×liquidity + 20×holders + 15×authority + 20×volatility + 10×comparables + 10×jupiter) / 100`. The score is labelled "our computation" everywhere it appears. **Exit Trap override:** a token you cannot sell is not a PASS — the trap caps the verdict at CAUTION, forces BLOCK at $100 or ≥ 5% worst sell impact, regardless of score.

Early evaluation: see the early-results section above — the dated backtests ([2026-12-12](research/backtest-20261212.md), [2026-12-09](research/backtest-20261209.md)) measure what these weights would have done on tokens launched 48–72h before each run, against a filter-only baseline, with current-value proxies. Consistent with the hypothesis; not validation.

## Why not Yan's agent?

[Yan Chen's `coingecko-longtail-agent`](https://github.com/xgbtxy/coingecko-longtail-agent) (v0.5.0) is the strongest public entry in this track: an on-demand due-diligence agent with a live Judge Terminal, a 44-second demo video, MCP server, Blinks, and an x402 paywall for its premium dossier. It answers when asked — and answers well.

Ours is a different shape, not a better version of the same shape: it is built for an operator's schedule (semi-autonomous — the loop runs itself once invoked), stores what it finds, and shows its work over days. The honest comparison:

| | Yan's agent | This agent |
|---|---|---|
| Trigger | On-demand (you ask) | Operator-scheduled scout + watch loop (semi-autonomous) |
| History | None stored — each answer is fresh | Dated briefs in `briefs/` + snapshots in `memos/` |
| Screened-out pools | Not published | Listed with rule + number in every brief |
| Watch / alerts | None | Re-check + diff + alerts over days |
| Citations | End-table, no stored file | Numbered `[N]` markers + raw JSON snapshot per memo + `agent verify` |
| Exit check | Sell-side only | Buy AND sell at $100/$500/$2,000 + Exit Trap flag |
| Attestation | SPL Memo (user-signed flow) | SPL Memo, agent-signed with its own keypair (first attestation broadcast 2026-12-12, operator-approved) |
| Rubric | Score, weights not published | Weights + bands + formula printed in the memo; early-evaluated vs dated backtests + filter-only baseline |
| Paywall / MCP / Blinks | x402 premium dossier, MCP server, Blinks | None, by design — the agent runs on a schedule, it does not wait to be called |

## What it refuses

- **An Exit Trap token.** Sell impact far worse than buy impact at the same size → verdict capped at CAUTION, forced BLOCK at $100 or ≥ 5% — whatever the score says.
- **A BLOCK-band token.** Score < 45 is BLOCK, no matter how good the story is.
- **A pool that fails screening.** Reserve < $10k, 24h volume < $5k, GT < 60, or pool age outside 1–72h — screened out, listed with the rule and the number, not silently passed.
- **A figure it cannot source.** Missing data renders "unknown" with the reason (memo §9) — never invented, never a silent zero. `is_honeypot` is "unknown" even for BONK; Token-2022 extensions are "unknown — not checked".
- **A fake transaction.** Attestation was labelled dry-run / "not broadcast" until the first real transaction was sent on 2026-12-12 ([explorer](https://explorer.solana.com/tx/5CNN47mFGcKBwMiPeWLo2atcyh8tziUg26G3yiaqs67Q3CXkkcgk97hQ7RzGFtsZMnqqLBGQHDmHu8kEPozuxLe7)). No tx is ever faked.

## Setup (full)

```bash
cp .env.example .env   # fill in COINGECKO_API_KEY (Pro key; Analyst key until 31 Dec)
```

- **No key:** `agent demo` and `agent memo --demo` work with zero setup — the repo ships a real cached BONK memo + its raw snapshot.
- **CoinGecko Pro key:** required for live `agent memo` / `agent scout` / `agent watch` / `agent backtest`. The key travels only via the Secure Vault surrogate in this workspace; in your own clone, put it in `.env` (`COINGECKO_API_KEY`) — never commit `.env`.
- **Demo key (free tier):** graceful degradation — Analyst-only sections render "unknown" instead of failing the memo. Note the API tier cliff after 31 Dec when the Analyst key expires.
- **Apinex key (OPTIONAL):** only for the LLM narrative layer (`APINEX_API_KEY`). Everything else runs with zero LLM calls.
- **Solana RPC:** public default `https://api.mainnet-beta.solana.com`; override with `SOLANA_RPC_URL` if you run your own node.
- **Jupiter:** no key needed (free read-only Quote API v1).
- **Attestation keypair:** generated free on first use (`agent-keypair.json`, git-ignored); broadcasting an attestation needs explicit operator approval each time (first broadcast 2026-12-12) — see "How Solana is used" above.

## CLI / API

```bash
agent demo                  # one-command judge demo (zero setup) — prints DEMO OK
agent memo --demo           # render the cached BONK memo (~0.4s, zero network)
agent memo <MINT>           # build a live memo: JSON snapshot + HTML (~16s)
agent memo <MINT> --watch   # build a memo + add the token to the watch state
agent scout                 # one megafilter pass + daily brief in briefs/
agent watch                 # re-check watched tokens, print alerts + changes
agent verify <MINT>         # diff each printed figure against its raw JSON (G4)
agent backtest              # one-off Hour-1 evaluation report (G2 cut-down)
agent attest <MINT>         # dry-run SPL Memo attestation (not broadcast)
agent attest --demo         # attest the cached demo memo, zero setup
```

```bash
uvicorn watch_agent.app:app --reload
# GET /                    landing / demo page
# GET /demo                the cached demo memo as HTML
# GET /memo/<MINT>         memo page (or ?format=json)
# GET /briefs/<YYYY-MM-DD> a dated scout brief
# GET /memos/<mint>/<file> a raw JSON snapshot
```

## Project structure / Tests / Contributing

```
watch_agent/
  coingecko.py   CoinGecko Pro client (Secure Vault surrogate auth; cache + snapshots)
  jupiter.py     Jupiter Quote API v1 gate, Exit Trap (buy AND sell, 3 sizes)
  solana_rpc.py  RPC authority / Token-2022 cross-check
  memo.py        Memo builder, verdict-first, figures from JSON only
  risk.py        Published rubric, 0–100 score, verdict bands + Exit Trap override
  attest.py      Agent-signed SPL Memo attestation (dry-run, not broadcast)
  cache.py       Pre-fetch cache + "cached at" badge
  scout.py       Megafilter screening + daily brief
  watch.py       File-state re-check + diff + alerts
  snapshots.py   Raw JSON snapshot store, keys stripped
  verify.py      agent verify — per-figure diff vs raw JSON (G4)
  backtest.py    agent backtest — one-off Hour-1 evaluation (G2 cut-down)
  llm.py         Optional LLM narrative + template fallback (prose only)
  cli.py         Typer CLI: agent memo/scout/watch/attest/demo/verify/backtest
  app.py         FastAPI: landing, demo, memo, brief, snapshot routes
config.json      Curated comparables, screening rules, rubric weights, alert thresholds
templates/       memo.html + landing.html (Jinja; "Terminal editorial, light paper")
memos/           Raw JSON snapshots per memo (ships as demo data)
briefs/          Dated scout briefs (the early public record)
research/        Test reports + dated backtest evaluation reports
```

Tests: live end-to-end runs, not unit-test theatre — [research/memo-test-20261209.md](research/memo-test-20261209.md) (3 live memos: BONK PASS 81, ACR CAUTION 51, Poppy CAUTION 51), [research/scout-watch-test-20261209.md](research/scout-watch-test-20261209.md) (scout 20 pools / 5 flagged; watch 2 clean runs, 0 alerts; attestation dry-run; LLM fallback + live), [research/demo-backtest-20261209.md](research/demo-backtest-20261209.md) (`agent demo` + `agent verify` + backtest). Clean-clone judge simulation re-run 2026-12-12: fresh clone → `pip install -e .` → `agent demo` prints DEMO OK with the 2026-12-11 brief; `agent verify` on BONK diffs 13/13 figures OK.

Contributing: this is a hackathon entry built in 6 days by one builder; issues and PRs are welcome after judging (22 Dec). Design decisions and trade-offs are documented in the dated reports under `research/`.

## Attribution & Licence

Data by [CoinGecko API](https://www.coingecko.com/en/api). On-chain data by GeckoTerminal. On-chain data: Solana RPC. Quotes: Jupiter.

MIT — see [LICENSE](LICENSE). **Not financial advice.** A PASS verdict is a screening note, not a recommendation; every figure is reproducible from the linked snapshot — check it yourself before you buy anything.
