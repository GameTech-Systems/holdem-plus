# Hold'em Plus: Demo Backend, Client and Strategy Guide

A play-money Hold'em Plus engine, API, demo table and equity simulation, built to be tried and evaluated by
online poker rooms and casinos. Hold'em Plus is Texas Hold'em with a third hole card dealt after the flop;
showdown is the best 5 of 8 cards.

- **Live demo:** https://holdem-plus-demo.onrender.com/app/
- **For poker rooms:** https://holdem-plus-demo.onrender.com/app/operator.html (the game on one page; numbers from
  [`sim/operator_numbers.py`](sim/operator_numbers.py)).
- **Strategy Guide:** https://holdem-plus-demo.onrender.com/app/strategy.html (source:
  [`static/strategy.html`](static/strategy.html); every number comes from the [equity simulation](sim/README.md)).
  The demo and the guide link to each other.
- New to the repo or picking up where a session left off: read `ORIENTATION.md`, then `HANDOFF.md`
  (current state) and `POLISH_PLAN.md` (backlog). The development plan is
  `Hold_em_Plus___Technology_Development_Plan.md`.

## What's here

```
poker_types.py              Card/HandCategory/HandRank primitives
hand_evaluator.py           best-5-of-8 evaluator, plus describe_hand_rank()
betting_state_machine.py    per-street betting + the full Hold'em Plus dealing sequence
side_pots.py                uncalled-bet refund + multi-way side pots
tournament_structure.py     blind schedule/clock, payouts
tournament_balancing.py     multi-table seating, elimination, table breaks
orchestrator.py             Hand + Tournament, Rabbit Runner, per-hand runout log
analytics.py                hands/hour, pot vs blinds, showdown frequency, hand-strength distribution
demo_showcase.py            three scripted, deterministic showcase hands (GET /demo/script)
api.py                      REST + WebSocket layer
persistence.py              optional SQLite copy of the games, so a restart keeps them
practice_opponent.py        the opponent the server plays for somebody who is alone
example_usage.py            runnable orchestrator example
test_*.py                   413 tests (pytest)
static/index.html, app.js   the demo table client (Preact, no build step), served at /app/; links to the Strategy Guide
static/tokens.css           every colour, font, text size and spacing step of the four pages, in three looks
static/look.js              the display settings: look, text size, table picture, four-colour cards
static/fonts/               the fonts, served from here, with their licences
static/reveal.js            when and in what order the client replays a finished hand (no DOM)
tools/client_tests/         recorded game states, and the tests that play them through the client
static/strategy.html        the Strategy Guide, served at /app/strategy.html; links back to the demo
static/operator.html        the game on one page for poker rooms (rules, dealing, Rabbit Runner, math, links)
sim/                        C equity simulator, evaluator validation, run_checks.sh, replication notes
.github/workflows/          equity-sim.yml, tests.yml, unpack-zip.yml
docs/                       audit records
Dockerfile, render.yaml, fly.toml, Procfile, DEPLOYMENT.md   deployment (Render auto-deploys on push to main)
```

Everything above the API layer is dependency-free standard-library Python.

## Running it

```bash
pip install -r requirements.txt
bash sim/run_checks.sh py        # pytest: 413 passed
bash sim/run_checks.sh client    # the table client's tests, and that no words leave their boxes (needs Node 22 and
                                 # Playwright with Chromium)
bash sim/run_checks.sh sim       # simulator + evaluator validation + strategy-page match, 2 to 4 minutes on 4 cores
python3 example_usage.py         # orchestrator demo, no network
uvicorn api:app --reload         # server on http://127.0.0.1:8000
                                 # HOLDEM_PLUS_DOCS=on adds Swagger UI at /docs
```

## Updating the repo with a zip

Upload one `.zip` to the repository root (GitHub: Add file, Upload files). The "Unpack uploaded zip" workflow
unpacks it into the right folders, runs the validation that fits what changed, and only then commits to `main`
and deletes the zip; on any problem nothing is committed and the zip stays. Accepted: root `*.py`,
`requirements.txt`, `.gitignore`, root `*.md`, `docs/*.md`, `sim/*`, `static/*.{html,css,js,svg}`. Legal and
deployment files are never accepted; workflow files are skipped unless a `WORKFLOW_PAT` secret exists.
Details: `ORIENTATION.md`.

## Quick manual walkthrough

```bash
# each /guest reply has a public player_id and a secret token; send the token as X-Guest-Token
curl -s -X POST localhost:8000/guest  -d '{"display_name":"Alice"}' -H 'Content-Type: application/json'
curl -s -X POST localhost:8000/guest  -d '{"display_name":"Bob"}'   -H 'Content-Type: application/json'
curl -s -X POST localhost:8000/tables -d '{"max_seats":6,"starting_stack":40}' -H 'Content-Type: application/json'
curl -s -X POST localhost:8000/tables/<table_id>/join -d '{"player_id":"<alice_id>"}' -H 'Content-Type: application/json' -H 'X-Guest-Token: <alice_token>'
curl -s -X POST localhost:8000/tables/<table_id>/join -d '{"player_id":"<bob_id>"}'   -H 'Content-Type: application/json' -H 'X-Guest-Token: <bob_token>'
curl -s -X POST localhost:8000/tables/<table_id>/start -d '{"player_id":"<alice_id>"}' -H 'Content-Type: application/json' -H 'X-Guest-Token: <alice_token>'
curl -s "localhost:8000/tables/<table_id>/state?player_id=<alice_id>" -H 'X-Guest-Token: <alice_token>'
curl -s -X POST localhost:8000/tables/<table_id>/actions -H 'X-Guest-Token: <alice_token>' \
  -d '{"player_id":"<alice_id>","action_type":"CALL"}' -H 'Content-Type: application/json'
```

Or connect a WebSocket to `ws://localhost:8000/ws/tables/<table_id>?player_id=<id>&token=<token>` for live pushes.
Without `player_id`, `/state` and the WebSocket give the public spectator view (no hole cards).

## Features worth knowing about

**Several tables.** `POST /tables` with `{"max_seats":12,"table_size":6}` makes one tournament spread over several
tables (up to 30 players, 3 to 10 seats a table), balanced and broken as players bust out. The URLs stay the same:
a seated player is shown, and acts at, their own table; `?table=T2` on `/state` or the WebSocket looks at another,
and on `/hands` narrows the log to it. `/state` lists the `tables`, the `viewing_table`, `your_table` and each
finished player's `places`. The start page makes one under
"A game over several tables".

**Inviting people, or playing alone.** The lobby gives a link (`/app/?join=<table_id>`) that asks for a name and nothing
else. "Play a practice opponent" seats one the server plays (`POST /tables/<id>/practice`, before the start, one to a
game); it sees only its own cards and the board (`practice_opponent.py`).

**Clocks.** A player has 60 seconds to act while another player is connected and waiting; then the server checks for
them if that is free, and otherwise folds. They are `away` on `/state`, with 10 seconds a turn, until they act. Nobody
is hurried when nobody waits, so a game everyone has left stands still. `hand.turn_ends_at` and `blinds.next_at` say when
time is up, on the server's clock (`server_time`).

**Keeping games across restarts.** Set `HOLDEM_PLUS_DB` to a file path and every change is written to it; see
"Keeping games" in `DEPLOYMENT.md`. Off by default.

**Watch the demo.** `GET /demo/script` returns three scripted, deterministic hands played through the real engine
with a rigged deck: "The Plus Card" (the plus card, a 3rd hole card, completes a straight not reachable with two), "Rabbit
Runner" (a turn fold, then a paid peek at the river) and "Side Pots" (a short stack all in; main and side pot won by
different players). The landing page animates them and keeps a collapsible
"Hands played so far" log. They are scripted because Rabbit Runner only appears after a turn fold, which
the reference bot essentially never does.

**Hand history.** `GET /tables/<id>/hands` returns every hand at a table (most recent first, up to 500 retained),
with board, payouts, revealed hands, folds, and who bought Rabbit Runner (the card only for its buyer, asking
with `player_id` and token). Unlike `last_hand` on `/state`, which
describes only the latest hand, and `/analytics`, which is aggregate only, this is the per-hand log. `last_hand`
carries a `hand_number` matching it, because its banner (and any rabbit-hunt offer) stays visible for the whole
next hand.

**Runout and showdown descriptions.** `last_hand` and each history entry carry `runout` (a step per flop, 3rd hole
card, turn and river, with the board at that point and, once no more betting is possible, every remaining
player's hole cards) and `hand_descriptions` (`"Two Pair, Jacks and Fours"`, keyed like `revealed_hands`; the
winner is read from `payouts`). Both are empty for a hand that ends by fold. The table client replays them on
the felt with a Skip button, in the order and at the pace set by `static/reveal.js`. The replay is tested in
headless Chromium (`tools/client_tests/`); **no person has watched it on the deployed site**.

**Button and blinds.** The live `hand` names who has the button and who posted each blind (`button`,
`small_blind_player`, `big_blind_player`), or null when it is dead.

**Live bet visibility.** The live `hand` payload carries `current_bet`, `min_raise` (the least a bet or raise may
add to it), `pot_total` and each player's `bet_this_street`, public to every viewer.

**One press, one action.** `hand.turn` names the decision now open. An action sent with it is refused once the hand has
moved on, so the second half of a double tap cannot fold the next hand. Without it an action is taken as before.

**Losing the connection.** The table page opens a new WebSocket by itself and polls until that brings a state. If the
server no longer has the table (a restart without `HOLDEM_PLUS_DB`), the page says that it has ended.

**Analytics.** `GET /tables/<id>/analytics` returns hands/hour, average pot in big blinds, showdown frequency, the
showdown category distribution and a same-evaluator standard-Hold'em baseline; `POST /tables/<id>/feedback`
records thumbs up/down. No screen displays these yet.

## Strategy Guide

Live at https://holdem-plus-demo.onrender.com/app/strategy.html, linked from the header of the demo table (it
opens in a new tab so a hand in progress is not lost) and linking back to it. It teaches how the third hole card
changes the game:

- **Starting-hand chart** for all 169 hands in seven views (strategy tiers, Hold'em equity, Hold'em Plus equity,
  the difference, and the three third-card outcomes), heads-up or six-handed, with details on a tap and a collapsible
  data table for screen readers.
- **After-the-plus-card tab:** exact odds that the third card pairs you, makes trips or suits you (averaged over
  flops, and conditional on what the flop already used), equity of 14 common three-card shapes, and hand tiers.
- **Core principles, opening ranges by seat, ring-game versus tournament advice.**

**Where the numbers come from.** Every number on the guide comes from
[`sim/holdem_plus_equity.c`](sim/holdem_plus_equity.c): all-in equity for all 169 starting hands, Hold'em against
Hold'em Plus on the same deals, at every table size from 2 to 10 players (300,000 deals each heads-up, 150,000 at
3 to 10 players), with standard errors. The guide loads them from `static/strategy-data.json`. This is
raw strength against random hands that never fold, **not profit**; the tiers and opening ranges are labelled
provisional rule-of-thumb guidance. The evaluator is validated in layers (exact 5- and 7-card counts, all 7,462
distinct five-card hands, 24 hand-derived edge cases, a 40,000-showdown cross-check against `hand_evaluator.py`), and
`sim/check_published.py` fails if the published data drifts from a fresh simulation or a number quoted in the
guide's text no longer matches it.

Replication steps and limits: [`sim/README.md`](sim/README.md). Audit record: [`docs/AUDIT_2026-11.md`](docs/AUDIT_2026-11.md).
To re-run everything: `bash sim/run_checks.sh sim`.

## Known scope limits

Single-process: games live in memory (with an optional copy on disk), there is and there is no auth beyond guest
tokens. The table client at `/app/` (Preact, no build step, no fork) keeps the seat
across reloads.
