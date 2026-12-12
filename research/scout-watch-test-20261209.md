# Scout + watch + attestation + LLM narrative test — Phase 3 (2026-12-09)

**Run:** 2026-12-09 ~03:54–04:05 WIB (API timestamps 2026-12-08 20:54–21:00 UTC)
**Code under test:** `solana-longtail-watch-agent/watch_agent/{scout,watch,attest,llm}.py`,
`watch_agent/memo.py` (LLM hook), `watch_agent/cli.py`
(`agent scout` / `agent watch` / `agent attest` / `agent memo --watch`)
**Commands:** `.venv/bin/agent scout`, `.venv/bin/agent watch` (x2),
`.venv/bin/agent attest --demo`, `.venv/bin/agent attest <BONK>`,
`.venv/bin/agent memo --demo` (timing), `.venv/bin/agent memo <BONK> --watch`
**No key material in this report, the code, or the briefs** (grep §6).
The agent keypair file (`agent-keypair.json`) is git-ignored and its
secret is never printed; only its public key appears below.

## 1. Scout — live dry-run (2 runs, same day)

`agent scout` (megafilter `networks=solana&checks=good_gt_score`,
`reserve_in_usd_min=10000`, `sort=pool_created_at_desc`; screening rules
from `config.json`: min GT 60, min liquidity $10k, min 24h volume $5k,
pool age 1–72h). Each run ~66s (megafilter + 5 full memos).

| Run | Screened | Flagged | Screened out | Deferred (cap 5) | Brief |
|---|---|---|---|---|---|
| 1 (20:55 UTC) | 20 | 5 | 3 | 12 | `briefs/2026-12-08.json` / `.md` |
| 2 (20:58 UTC, re-run) | 20 | 5 | 3 | 12 | same files, overwritten |

**Flagged (run 2 — final brief):**

| Token | Mint | Verdict | Score | GT | One-line reason |
|---|---|---|---|---|---|
| ACR (American Crypto Reserve) | `CgG4AYjCMAtuvUxzN43qeuwk9LC3onhQDwcg2iTuzUQ` | CAUTION | 51 | 80.3 | top-10 holders 97.79% |
| ANTS (Antseed) | `BrX94XC9jhptyZZJquKMjF8p2pDZeDn1NoQvUf5CFRtV` | CAUTION | 46 | 77.7 | top-10 holders 91.39% |
| CLAUDIA | `2j5SaS7xy776qCBpyPQbZjyQSAtKiFgrwjfErthnW2ZM` | PASS | 80 | 93.2 | weakest factor volatility 60 (max drawdown 37.8%) |
| QRL (Quantum Resistant Ledger) | `6itiiRbJ2tDdDjSdFeu1pM3wdBX4se7YSrTc7gVBskug` | CAUTION | 54 | 79.0 | top-10 holders 88.52% |
| 梁杰财 | `GeLmsRLpL9acAJWoX26dHdd5gUwZVjPQ1T8Agq7Efhat` | CAUTION | 46 | 77.8 | liquidity factor 10 — memo reserve $0 (see §5) |

**Screened out (both runs):** STONK, ACR (different mint `13qfa3…`),
Poppy — all "pool age 0.7–0.9h < min 1h (too fresh to judge)".
**Deferred:** 12 pools passed screening but got no full memo
(cap 5/run), listed with the reason — not silently dropped.
Note the tickers repeat across different mints (two ACRs, two L2Ps,
three UBFs): the brief always shows the mint, tickers are not unique.

**Live-data movement between the two runs, 3 minutes apart:** ANTS
51 → 46 (holder figures moved); the other four verdicts/scores were
unchanged. The brief is live data, not a frozen fixture.

**Idempotency verified:** the re-run overwrote the same
`briefs/2026-12-08.json` / `.md` (md5 changed because live figures
moved; no second file, no appended duplicate).

**Memo-stage GT check:** megafilter returns no per-pool GT score and
no symbol (`included` is empty; mint comes from
`relationships.base_token.data.id` as `solana_<mint>`), so the
config's min-GT-60 rule is enforced from the memo's
`security.gt_score` after the memo builds. No pool hit that branch
in these runs (all five memo GTs were 77–93); the branch is
unit-covered by construction (GT < 60 → screened out with reason),
not live-triggered. A run where a memo GT < 60 would exercise it live.

## 2. Watch — `agent memo --watch` + `agent watch` x2

- `agent memo DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263 --watch`:
  BONK memo rebuilt live (PASS 81/100, same as Phase 2b) and added to
  `state/state.json` (git-ignored): verdict PASS, score 81, GT 56.6,
  mint + freeze revoked, top-10 40.74%, top-1 10.40%, reserve
  $1,308,298.
- `agent watch` run 1 (~18s): "Bonk: no alerts / no changes since
  last check", alerts total 0.
- `agent watch` run 2 (~16s): identical — "no alerts / no changes
  since last check", alerts total 0. The diff is clean across runs,
  not just on first sight.
- No webhook URL is configured (`WATCH_WEBHOOK_URL` unset), so no
  webhook was attempted; the runs printed nothing about webhooks and
  did not fail. Webhook delivery is best-effort by design (a failed
  POST never fails the run).
- Alert logic is unit-verified in-run (not live-triggered): a
  synthetic previous→current diff fired all four alert types
  (score_band_change, authority_flip, top_holder_dump,
  liquidity_drop) and an identical snapshot fired none. No live
  alert fired during this test because BONK did not move beyond the
  noise tolerances between checks — the overnight seeded runs are
  where a real alert is expected to appear.

## 3. Attestation — dry-run only (no funding, no broadcast)

- Agent keypair generated free by `attest()` on first use and stored
  at `agent-keypair.json` (mode `0600`, git-ignored):
  public key `GpVV1sNtVsGiuZay81vnz4FXRFyKVjF478bZMceWgMap`.
  The secret was never printed or logged.
- `agent attest --demo` (BONK demo memo): dry-run, label
  "pending funding — not broadcast", memo hash
  `fba6ed92be0a798c2134ed8dbdd8fa696c7b327dfe39f61a6933bf6965aad36a`,
  memo text
  `solana-longtail-watch-agent memo fba6ed92… 2026-12-08T20:54:17Z`,
  signer = agent pubkey, **signature: None**.
- `agent attest <BONK>` (live memo build, ~17s): dry-run, memo hash
  `753bdd9fdc4fe15953f013f70bddd0be241e2168aff87491378cc294aab0ec9d`,
  same label, signature None.
- Nothing was built, signed, or broadcast; no fake tx signature is
  claimed anywhere. Funding (~0.05 SOL) still needs Riandi's explicit
  approval (design.md Risks §9). The live broadcast path (fetch
  blockhash → sign → send) is intentionally not implemented until
  that approval exists.

## 4. LLM narrative — fallback (no key) + live (with key)

- **Without key** (`APINEX_API_KEY` unset): `narrative_summary`
  returns the template text with `used_llm=False`, labelled
  "template summary — LLM unavailable". `agent memo --demo` prints
  `summary: template summary — LLM unavailable`. The memo builds
  fully with zero LLM calls.
- **With key** (`APINEX_API_KEY=present` in the test shell only —
  the real credential is injected by the Secure Vault surrogate,
  never pasted): one call to `free/deepseek-v4-pro-0813`, **26.9s**,
  `used_llm=True`. Output paragraph (BONK figures) contains no digit,
  no verdict word, no score — the prose-only validator accepted it:
  > "Bonk trades with modest liquidity depth relative to its fully
  > diluted size, with pool reserves and recent turnover both small
  > beside the valuation, so sizeable orders would likely move the
  > price. Supply is concentrated, with a meaningful share sitting in
  > the largest wallets, which weighs on how orderly any distribution
  > would be. The picture on mint and authority controls is incomplete
  > in these figures, so that dimension cannot be characterized here.
  > Drawdown history shows meaningful downside swings, and while the
  > structure does not present an exit trap, holders remain exposed
  > mainly to thin depth and holder concentration rather than to
  > blocked exits."
- That third sentence exposed a figures gap: the first version of
  the LLM figures did not include `mint_revoked` / `freeze_revoked`,
  so the model hedged on authorities. **Fixed in-run:** both fields
  are now passed to the LLM figures (memo.py), so the narrative can
  characterise authorities from the memo's own data.
- Fallback model `free/glm-5.3` is wired as second try if DeepSeek
  fails; free Sonnet/Gemini are never attempted (paywalled 402).
  Any failure, timeout, or validator rejection falls back to the
  template — the LLM can never break a memo build.
- Note the cost: the live LLM call took ~27s, so a memo built with
  the LLM on is materially slower. Scout and watch builds pass
  `use_llm=False` explicitly (fast, deterministic); the LLM is for
  on-demand `agent memo` only.
- `agent memo --demo` timing: **0.37s warm** (1.28s cold first run,
  interpreter startup), still <1s on the warm path as before.

## 5. Live-data quirks found (not bugs in this phase)

1. **梁杰财 reserve mismatch:** megafilter pool reserve $4,120,264
   but the memo's token `total_reserve_in_usd` is $0 (a ~4×10¹¹
   volume/reserve ratio, capped at liquidity 50 with the
   wash-volume note). Pool-level reserve and token-level reserve
   disagree for this token — the memo reports the token-level figure
   faithfully with its citation; the mismatch itself is visible in
   the brief (pool reserve) vs the memo (token reserve). Worth a
   Day-4 look, not a silent fix.
2. **ANTS score moved 51 → 46 in 3 minutes** between scout runs —
   holder figures moved live. Scores are snapshots; the brief's
   `run_at` timestamp is what makes that reproducible.

## 6. Key-material check

`grep -rE "(api[_-]?key|x-cg-pro-api-key).{0,20}[A-Za-z0-9]{20,}"`
over `watch_agent/` (source), `briefs/`, and this report: **no
matches** — the header name appears only as a string literal in
code, `APINEX_API_KEY` only as an env-var name. The CoinGecko key
travels only via the Secure Vault surrogate; the Apinex key likewise;
the agent keypair secret lives only in git-ignored
`agent-keypair.json` (mode 0600) and is never printed.
`py_compile` passes on all touched modules.

## 7. Comparables factor — judgment (Day-4 note, rubric UNCHANGED)

**Decision: keep as-is for now. No weight or formula change in this
phase.** The memo-test flag stands: `comparables_factor` scores a
fresh low-FDV token at 25 (reserve/FDV 82× the peer median) even
when its authorities are revoked and its GT score is high — the
factor measures "in line with peers", which punishes a token for
being small, not for being unsafe. ACR and Poppy both show it live
(score 25 on comparables inside an otherwise defensible CAUTION 51).

Why not fix it now:
- The factor carries weight 10, so the worst-case distortion is
  bounded: 25 vs the "in line" 80 is worth 5.5 points on the total
  score. It cannot flip a verdict on its own, and in both live cases
  the binding constraint is holder concentration (5/100), not
  comparables — fixing it would not change either verdict.
- The rubric is a published, printed contract (memo §8). Changing
  the formula mid-build, on two tokens' evidence, risks a worse
  rubric by demo day. The Day-4 sanity check (3-token end-to-end +
  brief history) is the right place to judge it with more data.

**Proposed one-line fix, recorded for Day 4:** score comparables
on reserve/liquidity bands, not on the FDV ratio — e.g. compare the
token's reserve against the peer median reserve (absolute depth),
or cap the FDV-ratio penalty so a token is never scored below 50 on
this factor for smallness alone when its authorities are revoked and
its GT score clears 60. Either variant keeps the factor's intent
("is this token's depth in line with its peers?") while stopping it
from punishing smallness. Do NOT change `risk.py` weights without
documenting why — this note is that documentation for the future
change, not the change itself.
