# Screenshots

Terminal captures rendered 2026-12-12 from real command output (no mockups,
no secrets visible — public mints and the attestation signer pubkey only):

- `demo-terminal.png` — `agent demo` full output (BONK memo, 2026-12-11
  brief, verify, attestation dry-run, DEMO OK). Embedded at the top of
  README.md.
- `brief-2026-12-11.png` — `cat briefs/2026-12-11.md` (20 screened,
  5 flagged PASS 82/100, 6 screened out, 9 deferred). Embedded in the
  README track-record section.
- `verify-bonk.png` — `agent verify <BONK mint>`: 13 OK / 0 MISMATCH
  against the raw JSON snapshot. Embedded in the README memo section.

Still TODO with the 14 Dec demo video session (needs a screen recorder /
browser, not available in the build VM):

- `demo.gif` — terminal 1280x720, run `agent demo` end to end, ~20s loop,
  under ~5 MB.
- Live memo page shot — `uvicorn watch_agent.app:app`, open
  `http://127.0.0.1:8000/memo/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263`,
  screenshot gauge + verdict pill + KPI strip at desktop width.
