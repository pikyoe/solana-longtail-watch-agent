# Solana Long-Tail Watch Agent

> It watches new Solana pools while you sleep, writes you a citable diligence memo for each one worth a look, and alerts you when a flagged token changes. For a Solana trader about to buy a long-tail token.

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python 3.11](https://img.shields.io/badge/python-3.11-blue.svg)](pyproject.toml)
[![Data by CoinGecko API](https://img.shields.io/badge/data-CoinGecko%20API-4CC38A.svg)](https://www.coingecko.com/en/api)
[![Solana Mainnet](https://img.shields.io/badge/Solana-Mainnet-9945FF.svg)](https://solana.com)

![Demo GIF — `agent demo` running in a terminal (TODO, recorded 13 Dec — see below)](docs/screenshots/demo.gif)

> **TODO (13 Dec):** the GIF above is a placeholder path. Record it on 13 Dec: terminal 1280×720, run `agent demo`, ~20s loop. Capture instructions: `docs/screenshots/README.md`.

[Live demo memo](memos/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263/1796764060.json) · Demo video ≤3 min — TODO, recorded 14 Dec · [Briefs](briefs/) · [Snapshots](memos/)

## Try it in 60 seconds (no key, no wallet)

```bash
git clone https://github.com/pikyoe/solana-longtail-watch-agent.git
cd solana-longtail-watch-agent
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
agent demo            # renders the real cached BONK memo + latest brief + last alert + verifies one figure
```

Expected output (excerpted from the real run on 2026-12-09 ~04:12 WIB — your `built_at` and memo hash will differ as newer memos land; the verdicts below are from that run):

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
brief: 2026-12-08 (run 2026-12-08T20:58:35.577251Z)
screened: 20 pools — 5 flagged, 3 screened out, 12 deferred (memo cap)
  FLAGGED ACR CAUTION 51/100 — Risk score 51/100 (our computation): weakest factor is holder concentration at 5.0/100 — top-10 holders hold 97.79%; top-40 hold 99.88%.
  FLAGGED ANTS CAUTION 46/100 — Risk score 46/100 (our computation): weakest factor is holder concentration at 5.0/100 — top-10 holders hold 91.39%; top-40 hold 99.96%.
  FLAGGED CLAUDIA PASS 80/100 — Risk score 80/100 (our computation): weakest factor is volatility at 60.0/100 — max drawdown 37.8% over 30 daily rows; daily-return std 26.3%.
  FLAGGED QRL CAUTION 54/100 — Risk score 54/100 (our computation): weakest factor is holder concentration at 20.0/100 — top-10 holders hold 88.52%; top-40 hold 99.30%.
  FLAGGED 梁杰财 CAUTION 46/100 — Risk score 46/100 (our computation): weakest factor is liquidity at 10.0/100 — total reserve $0; 24h volume/reserve 401102335261.1x — capped at 50 (volume/reserve > 20x, wash-volume suspicion).

--- (c) last alert ---
no alerts yet — no alert has fired in any recorded watch run (2026-12-08/09: 0 alerts; watch re-checks reported "no alerts / no changes since last check").
watch state: 1 token(s) watched, last checked 2026-12-08T20:57:06.719279Z

--- (d) verify one figure against its raw JSON ---
verify: price_usd memo=1.8969273e-06 raw=1.8969273e-06 [OK] (/onchain/networks/solana/tokens/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263?include=top_pools)

--- (e) attestation status ---
attestation: dry-run — pending funding — not broadcast
memo hash: dde3e4540d455ec9f8d63241ab1303426b718637b8796236522c7bd078535973
signer: GpVV1sNtVsGiuZay81vnz4FXRFyKVjF478bZMceWgMap
signature: None (none — not broadcast)

DEMO OK
```

## What it does (the loop)

```mermaid
flowchart LR
    A[Discover\nmegafilter, every 6h] --> B[Diligence\ncitable memo]
    B --> C[Watch\nre-check saved tokens]
    C --> D[Alert\nbrief + webhook]
    D --> A
```

- **Discover** — `agent scout` screens new Solana pools via megafilter against the published rules (`config.json`: GT ≥ 60, reserve ≥ $10k, 24h volume ≥ $5k, pool age 1–72h) and writes a dated brief to `briefs/<YYYY-MM-DD>.json` / `.md`.
- **Diligence** — each passing pool gets a full memo: verdict first (PASS / CAUTION / BLOCK), one cited sentence per reason, risk score 0–100 with the rubric printed in the memo, and a raw JSON snapshot per memo so every figure is reproducible.
- **Watch** — `agent watch` re-checks saved tokens against their snapshots and alerts on score-band change, mint/freeze authority flip, top-holder dump > 10pp, or liquidity drop > 30%.
- **Alert** — alerts print to the console and (optionally) POST to a webhook. No email, no daemon, no database — state is one JSON file.

## Track record (dated briefs — the proof)

| Date | Screened | Flagged | Rejected (top reason) | Alert |
|---|---|---|---|---|
| [2026-12-08](briefs/2026-12-08.md) | 20 | 5 (1 PASS, 4 CAUTION) | 3 (pool age < 1h, too fresh to judge) | none yet |

This is the seed run — day 1 of the brief history. Seeded runs continue 11–13 Dec so the demo shows a real 2–3 day history, including any overnight score move. The brief files ARE the track record: every flagged pool links to its memo snapshot, every screened-out pool names its rule and its number.

Calibration — does the rubric mean anything? On 17 tokens launched 48–72h ago (systematic megafilter sample, run 2026-12-09), Hour-1 screening would have **flagged 14 of 14 RUGGED/SLOW_BLEED and passed 2 of 3 RUNNER/STABLE**. Read it with the caveats: all 14 bad tokens were RUGGED by the staleness rule (last trade 35–69h ago — pumped, then no trades at all, no exit), and they were caught mostly by GT < 60 + current 24h volume $0, not by the score alone — one of them (G0TF) scored PASS 72/100 and was caught by the GT screen only. The one miss was the stablecoin USDD, flagged on the token-level reserve quirk (pool $2M, token-level reserve $14). Small sample (n=17), Hour-1 figures are current-value proxies — full report: `research/backtest-20261209.md`. Final re-run 13 Dec.

## A real memo (sample — BONK, built live 2026-12-08T21:07:40Z)

![Memo page — gauge, verdict, KPI strip (TODO, screenshot 13 Dec — see below)](docs/screenshots/memo-bonk.png)

> **TODO (13 Dec):** screenshot the live memo page (`GET /memo/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263`) — gauge + verdict pill + KPI strip. Capture instructions: `docs/screenshots/README.md`.

- **Verdict: PASS 81/100** — weakest factor holder concentration 60/100 (top-10 hold 40.74%); authorities revoked, GT 56.6, reserve $1,308,298, worst sell impact 0.001% (no Exit Trap).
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

Every figure carries a citation (`endpoint` + `field` + `fetched_at` + `source`: `coingecko` | `solana_rpc` | `jupiter`) and every memo links its raw fetch JSON snapshot (`memos/<mint>/<timestamp>.json`, keys stripped). `agent verify <mint>` re-reads the snapshot and diffs each printed figure against the raw JSON — 13/13 OK on BONK (run 2026-12-09).

## How Solana is used

- **Solana RPC** (`SOLANA_RPC_URL`, public default): `getAccountInfo` cross-checks mint/freeze authority and SPL vs Token-2022 against CoinGecko's answer. Token-2022 extensions (`transferFeeConfig`, `permanentDelegate`, `transferHook`, `nonTransferable`) are **NOT checked** — the memo renders them "unknown — not checked", never "safe". `getTokenLargestAccounts` is deliberately NOT called: the public RPC 429s it after ~2 calls and takes ~23–35s to fail (verified 2026-12-09); CoinGecko `top_holders` is the primary holder source.
- **Jupiter Quote API v1** (`lite-api.jup.ag/swap/v1/quote`, free, read-only): the execution gate (memo §7) — buy AND sell quotes at $100 / $500 / $2,000. If sell slippage is far worse than buy slippage at the same size, the memo flags **Exit Trap Detected**, which caps the verdict at CAUTION and forces BLOCK at the $100 size or ≥ 5% worst sell impact — regardless of the 0–100 score. (v6 `quote-api.jup.ag/v6/quote` returns empty replies from this VM, verified 2026-12-09; v1 has the same response shape and works.)
- **Agent-signed SPL Memo attestation**: the agent's own keypair notarizes each memo/brief SHA-256 onchain; the Explorer link goes in the memo header. The keypair is generated free on first use (`agent-keypair.json`, git-ignored, mode 0600). **Until it is funded (~0.05 SOL), attestation is a clearly-labelled dry-run ("pending funding — not broadcast"): no transaction is built, signed, or broadcast, and no fake tx signature is ever produced.** Funding needs explicit approval (see `../design.md` Risks §9).

## What the model writes vs what the rules decide

1. **The agent architecture is the AI answer.** It PERCEIVES (CoinGecko onchain + Solana RPC + Jupiter, on a schedule with no prompt), REASONS (published rubric → verdict, screening rules → flagged pools, diff → alerts), and ACTS (writes memos/briefs, notarizes them onchain with its own keypair).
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

Calibration: see the track-record section above — the one-off backtest (`research/backtest-20261209.md`) measures what these weights would have done on tokens launched 48–72h ago.

## Why not Yan's agent?

[Yan Chen's `coingecko-longtail-agent`](https://github.com/xgbtxy/coingecko-longtail-agent) (v0.5.0) is the strongest public entry in this track: an on-demand due-diligence agent with a live Judge Terminal, a 44-second demo video, MCP server, Blinks, and an x402 paywall for its premium dossier. It answers when asked — and answers well.

Ours is a different shape, not a better version of the same shape: it runs on a schedule with no prompt, stores what it finds, and shows its work over days. The honest comparison:

| | Yan's agent | This agent |
|---|---|---|
| Trigger | On-demand (you ask) | Scheduled scout (every 6h) + watch loop |
| History | None stored — each answer is fresh | Dated briefs in `briefs/` + snapshots in `memos/` |
| Screened-out pools | Not published | Listed with rule + number in every brief |
| Watch / alerts | None | Re-check + diff + alerts over days |
| Citations | End-table, no stored file | Numbered `[N]` markers + raw JSON snapshot per memo + `agent verify` |
| Exit check | Sell-side only | Buy AND sell at $100/$500/$2,000 + Exit Trap flag |
| Attestation | SPL Memo (user-signed flow) | SPL Memo, agent-signed with its own keypair (dry-run until funded) |
| Rubric | Score, weights not published | Weights + bands + formula printed in the memo; calibrated by the backtest |
| Paywall / MCP / Blinks | x402 premium dossier, MCP server, Blinks | None, by design — the agent runs on a schedule, it does not wait to be called |

## What it refuses

- **An Exit Trap token.** Sell impact far worse than buy impact at the same size → verdict capped at CAUTION, forced BLOCK at $100 or ≥ 5% — whatever the score says.
- **A BLOCK-band token.** Score < 45 is BLOCK, no matter how good the story is.
- **A pool that fails screening.** Reserve < $10k, 24h volume < $5k, GT < 60, or pool age outside 1–72h — screened out, listed with the rule and the number, not silently passed.
- **A figure it cannot source.** Missing data renders "unknown" with the reason (memo §9) — never invented, never a silent zero. `is_honeypot` is "unknown" even for BONK; Token-2022 extensions are "unknown — not checked".
- **A fake transaction.** Attestation without funding is labelled "pending funding — not broadcast". No tx is ever faked.

## Setup (full)

```bash
cp .env.example .env   # fill in COINGECKO_API_KEY (Pro key; Analyst key until 31 Dec)
```

- **No key:** `agent demo` and `agent memo --demo` work with zero setup — the repo ships a real cached BONK memo + its raw snapshot.
- **CoinGecko Pro key:** required for live `agent memo` / `agent scout` / `agent watch` / `agent backtest`. The key travels only via the Secure Vault surrogate in this workspace; in your own clone, put it in `.env` (`COINGECKO_API_KEY`) — never commit `.env`.
- **Demo key (free tier):** graceful degradation — Analyst-only sections render "unknown" instead of failing the memo. API tier cliff after 31 Dec is documented in `../design.md` Risks §7.
- **Apinex key (OPTIONAL):** only for the LLM narrative layer (`APINEX_API_KEY`). Everything else runs with zero LLM calls.
- **Solana RPC:** public default `https://api.mainnet-beta.solana.com`; override with `SOLANA_RPC_URL` if you run your own node.
- **Jupiter:** no key needed (free read-only Quote API v1).
- **Attestation keypair:** generated free on first use; funding (~0.05 SOL) needs explicit approval — see "How Solana is used" above.

## CLI / API

```bash
agent demo                  # one-command judge demo (zero setup) — prints DEMO OK
agent memo --demo           # render the cached BONK memo (~0.4s, zero network)
agent memo <MINT>           # build a live memo: JSON snapshot + HTML (~16s)
agent memo <MINT> --watch   # build a memo + add the token to the watch state
agent scout                 # one megafilter pass + daily brief in briefs/
agent watch                 # re-check watched tokens, print alerts + changes
agent verify <MINT>         # diff each printed figure against its raw JSON (G4)
agent backtest              # one-off Hour-1 calibration report (G2 cut-down)
agent attest <MINT>         # dry-run SPL Memo attestation (pending funding)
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
  attest.py      Agent-signed SPL Memo attestation (dry-run until funded)
  cache.py       Pre-fetch cache + "cached at" badge
  scout.py       Megafilter screening + daily brief
  watch.py       File-state re-check + diff + alerts
  snapshots.py   Raw JSON snapshot store, keys stripped
  verify.py      agent verify — per-figure diff vs raw JSON (G4)
  backtest.py    agent backtest — one-off Hour-1 calibration (G2 cut-down)
  llm.py         Optional LLM narrative + template fallback (prose only)
  cli.py         Typer CLI: agent memo/scout/watch/attest/demo/verify/backtest
  app.py         FastAPI: landing, demo, memo, brief, snapshot routes
config.json      Curated comparables, screening rules, rubric weights, alert thresholds
templates/       memo.html + landing.html (Jinja; "Terminal editorial, light paper")
memos/           Raw JSON snapshots per memo (ships as demo data)
briefs/          Dated scout briefs (the public track record)
research/        Test reports + the backtest calibration report (../research/)
```

Tests: live end-to-end runs, not unit-test theatre — `research/memo-test-20261209.md` (3 live memos: BONK PASS 81, ACR CAUTION 51, Poppy CAUTION 51), `research/scout-watch-test-20261209.md` (scout 20 pools / 5 flagged; watch 2 clean runs, 0 alerts; attestation dry-run; LLM fallback + live), `research/demo-backtest-20261209.md` (`agent demo` + `agent verify` + backtest). A clean-clone test (judge simulation, single command with live assertions) lands 13 Dec.

Contributing: this is a hackathon entry built in 6 days by one builder; issues and PRs are welcome after judging (22 Dec). Design decisions and trade-offs live in `../design.md`.

## Attribution & Licence

Data by [CoinGecko API](https://www.coingecko.com/en/api). On-chain data by GeckoTerminal. On-chain data: Solana RPC. Quotes: Jupiter.

MIT — see [LICENSE](LICENSE). **Not financial advice.** A PASS verdict is a diligence note, not a recommendation; every figure is reproducible from the linked snapshot — check it yourself before you buy anything.
