# Screenshots — TODO 13 Dec (recorded from the LIVE pages, committed to the repo)

No screenshots yet. All three are captured on 13 Dec from the live product
— never mockups, never hotlinked (repo files only, so the images cannot
break).

## 1. `demo.gif` (hero — referenced first in README.md)

- Terminal 1280x720, large font (18pt+), clean prompt.
- Run `agent demo` end to end (~1s, zero network) and capture the run
  until the `DEMO OK` line. Loop the ~20s clip.
- Tool: any screen recorder (e.g. `peek` on Linux, QuickTime on macOS);
  export GIF, keep it under ~5 MB.

## 2. `memo-bonk.png` (README "A real memo" section)

- Start the API: `uvicorn watch_agent.app:app --reload`, open
  `http://127.0.0.1:8000/memo/DezXAZ8z7PnrnRJjz3wXBoRgixCa6xjnB7YaB1pPB263`
  (the BONK memo — PASS 81, gauge + verdict pill + KPI strip).
- Screenshot the hero (gauge + verdict + KPI strip) at desktop width
  (~1280px). The memo must be the LIVE page, not a mockup.

## 3. `track-record.png` (TODO — landing §3, referenced from the README track-record section once taken)

- Open `http://127.0.0.1:8000/` (landing page) and screenshot the
  track-record table (dated briefs 11–13 Dec) once at least 2 briefs
  exist. If only the 8 Dec brief exists, label the shot "day 1 of the
  seed run" — do not claim 3 days.

File list (all committed to the repo, referenced by relative path):
`demo.gif`, `memo-bonk.png`, `track-record.png`.
