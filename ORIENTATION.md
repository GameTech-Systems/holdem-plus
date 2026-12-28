# Hold'em Plus: orientation (read this first)

This file changes rarely. For what happened most recently read `HANDOFF.md`; for what to do next read
`POLISH_PLAN.md`. Last reviewed 2026-12-22.

## What this project is

A play-money demo of **Hold'em Plus** (Texas Hold'em plus a third hole card dealt after the flop; showdown is
best 5 of 8), built so poker rooms and casinos can try it. Three parts:

1. **Game engine + API** (Python, FastAPI): plays real hands, tournaments, side pots, Rabbit Runner.
2. **Demo client** (`static/index.html`, `static/app.js` and friends; Preact, no build step): the table at `/app/`,
   a scripted demo, hand history. The previous vanilla-JS client is at `/app/legacy/` for one release.
3. **Equity simulation + Strategy Guide** (`sim/`, C and Python; `static/strategy.html`): every number on the
   guide comes from `sim/holdem_plus_equity.c`.

Live: https://holdem-plus-demo.onrender.com/app/ (Render auto-deploys on every push to `main`).
Repo: https://github.com/GameTech-Systems/holdem-plus

## Repo map

| Path | What it is |
|---|---|
| `poker_types.py`, `hand_evaluator.py`, `betting_state_machine.py`, `side_pots.py` | Engine primitives. Dependency-free, heavily tested. |
| `tournament_structure.py`, `tournament_balancing.py`, `orchestrator.py` | Blinds clock, multi-table balancing; `Hand` and `Tournament` wire everything together. |
| `analytics.py`, `demo_showcase.py` | Instrumentation; two scripted showcase hands. |
| `api.py` | REST + WebSocket layer. State in memory, single process; one game can span several tables. |
| `persistence.py` | Optional SQLite copy of the games, on when `HOLDEM_PLUS_DB` is set. |
| `demo_limits.py` | Per-IP rate limits, table and seat caps, idle cleanup for the public demo (used by `api.py`). |
| `test_*.py` | 385 tests (`pytest -q`). |
| `static/tokens.css`, `shared.css`, `look.js`, `fonts/` | The look of the table client, stats page, Strategy Guide and operator page. `tokens.css` has every colour, font, text size, spacing step and touch size by name, for the three looks (Felt, Daylight, Night); change the look here. `shared.css` has the top bar, buttons, panels and tables. `look.js` has the visitor's settings. `test_styles.py` fails if a page brings a colour or text size of its own, or a look is hard to read. The zip upload does not take `fonts/`. |
| `static/reveal.js` | When a finished hand is replayed on the felt, in what order and how fast. No DOM; both clients import it. |
| `static/index.html`, `app.js`, `views.js`, `panels.js`, `seats.js`, `sizes.js`, `demo.js`, `style.css`, `vendor/` | The table client (Preact + htm, vendored, no build step), served at `/app/`. Table, demo, hand history, several tables, seats kept across reloads. `/app/next/`, its earlier address, redirects here. The zip upload does not take `vendor/` or `legacy/`: change those by git. |
| `static/legacy/index.html` | The previous client, served at `/app/legacy/` for one release, then deleted. |
| `tools/client_tests/` | States recorded from the API (`record_fixtures.py`) and the client tests, run against both clients: `bash sim/run_checks.sh client`. |
| `static/*.html` | `static/strategy.html` is the Strategy Guide; its numbers load from `static/strategy-data.json` (2 to 10 players). `static/operator.html` is the one-page summary for poker rooms; its numbers are `static/operator-numbers.json`, written by `sim/operator_numbers.py` (deterministic; `--check` compares). The guide's "Short stacks" section reads `static/fold-equity.json`, written by `sim/fold_equity.c` (push-or-fold model; see `sim/README.md`). |
| `sim/` | C simulator, evaluator validation scripts, `run_checks.sh`, `README.md` (replication notes). |
| `.github/workflows/` | `equity-sim.yml` (simulation), `tests.yml` (pytest, client tests), `unpack-zip.yml` (zip updates). |
| `HANDOFF.md`, `POLISH_PLAN.md`, `docs/` | Current state, backlog, audit records. `docs/RULES.md`: the rules as the engine plays them. |
| `Dockerfile`, `render.yaml`, `fly.toml`, `Procfile`, `DEPLOYMENT.md` | Deployment. |
| `LICENSE`, `NOTICE`, `TRADEMARKS.md`, `CODE_OF_CONDUCT.md` | Legal. Edit by hand only. |

## First five minutes in a new session

1. `git clone https://github.com/GameTech-Systems/holdem-plus.git` (network access has varied between sessions;
   try it before assuming either way). If it works, the clone is the source of truth, not any pasted copy.
2. `bash sim/run_checks.sh py` should end `378 passed`. `bash sim/run_checks.sh sim` (2 to 4 minutes on 4 cores) runs every
   simulator and evaluator check and confirms `static/strategy.html` still matches a fresh simulation exactly.
3. Read `HANDOFF.md` section 0 and 1.

## How changes reach the repo

Sessions usually cannot push (no credentials, or a read-only GitHub connector). The standard path is a zip:

- Upload one `.zip` to the **repository root** (GitHub: Add file, Upload files). It may contain the files with
  their repo-relative paths, or one wrapper folder around them.
- `unpack-zip.yml` unpacks it, runs the validation that fits what changed, and only then commits to `main` and
  deletes the zip. If anything is wrong **nothing is committed and the zip stays**; read the failed run's summary,
  delete the old zip, upload a corrected one.
- Accepted: root `*.py`, `requirements.txt`, `.gitignore`, root `*.md`, `docs/*.md`, `sim/*.{c,py,md,sh}`,
  `static/*.{html,css,js,svg}`. Refused: legal and deployment files, anything outside those, unsafe paths.
- It can only add or replace. Deleting a file is done in the GitHub UI.
- Workflow files (`.github/workflows/*.yml`) are skipped unless the repo secret `WORKFLOW_PAT` (a personal access
  token with `workflow` scope) exists. Without it, upload those by hand.

## Rules of the project

- **"Done" means a person clicked through the deployed URL in a real browser.** Passing tests and jsdom runs are
  necessary, never sufficient. Say plainly which of the two a piece of work has reached.
- **Raw equity is not profit.** Every simulator number is all-in equity against random hands that never fold. The
  Strategy Guide's tiers and opening ranges are judgment informed by it, labelled provisional.
- Sign off every commit (`git commit -s`, see `CONTRIBUTING.md`): the pull request's DCO check fails without it.
- Keep everything above `api.py` dependency-free. Keep the equity simulator simple and auditable; build any
  strategic simulation separately beside it.
- When a doc and the code disagree, believe the code, then fix the doc.
- Every session: run the checks first, append to `HANDOFF.md` section 0 last, and do not let it grow without
  bound (move old session notes to git history, as the 2026-11-25 rewrite did).

## What belongs in the Claude project's "context box"

Keep only the three small, stable documents: `ORIENTATION.md`, `HANDOFF.md`, `POLISH_PLAN.md`. Do **not** keep
code, tests, or the HTML pages there: the repo is authoritative, copies in the box go stale silently (this has
already caused one drift incident), and they spend context on files a session can clone in seconds. Refresh the
three documents from the repo at the start of each session.
