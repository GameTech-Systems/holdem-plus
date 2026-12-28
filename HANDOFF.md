# Hold'em Plus: Session Handoff

Current state only. Stable orientation is in `ORIENTATION.md`; the backlog is in `POLISH_PLAN.md`; the audit
records are `docs/AUDIT_2026-11.md`, `docs/AUDIT_2026-12.md`, `docs/AUDIT_2026-12_A1.md`,
`docs/AUDIT_2026-12_A3.md` and `docs/AUDIT_2026-12_S5.md`. Older session write-ups (the Phase 0.5c reveal-sequence notes, the first
audit pass) are in git history: `git show 555ad94:HANDOFF.md`.

---

## 0. Latest session (2026-12-28): the table when things go wrong

- **A lost table says so.** When the server answers 404 for the table, the page shows "This table has ended" and offers
  a new one (`tableGone` in `app.js`). Keeping tables across restarts still needs `HOLDEM_PLUS_DB` on a disk that lasts.
- **A lost connection comes back.** A new WebSocket after 1, 2, 5, then every 15 seconds, polling until it brings a state.
- **One press, one action.** The buttons wait for the answer, a second press within 400 ms is ignored, and an action
  carries `hand.turn`, so the server refuses it for any later decision.
- **Knocked-out players** are told their place at a single table too.
- **No raise when nobody can answer it**: everyone else in the hand is all in.
- **Rabbit Runner** is offered only if the river was never turned up; every buyer is recorded (`rabbit_hunts`, a list), and
  only the buyer is shown the card.
- **The old client is deleted.** `/app/legacy/` redirects to `/app/`.

**Clearer table.** Seats are marked D, SB and BB (`hand.button`, `small_blind_player`, `big_blind_player`; null when
dead). The offer is "Rabbit Runner: see the river for 1", and the card bought appears in the same place and stays
(`last_hand.rabbit_hunt`). Results read "Bo wins 82", which is the pot, not the gain. The demo ends with "Get seated";
`/app/#demo` starts it. On a wide screen the pot is beside the board.

**Company and clocks.** An invite link (`?join=`), a lobby that lists names, and a practice opponent for one person alone.
`api.py`, "Keeping time": one background task looks at every table twice a second. It makes the practice opponent's
move, and checks or folds for a player whose 60 seconds are up, but only while another player still in the game is
connected and not away. Tests call `_tick()` with the time they want, and the task itself runs only when the app is
started (not under a plain `TestClient(app)`). The table shows the time left to act and the time to the next blinds,
and the browser tab says "Your turn".

**Strategy Guide.** A contents list; both 13 by 13 charts fit a phone (whole percentages there); a tap on a hand shows its
numbers under the chart. The 6-handed opening table now repeats four rows of the any-size table, and
`check_published.py` checks that it does. **Outlines.** Buttons and fields use `--edge` (3 to 1 against every
background, tested); `--line` only divides. **Notes.** The development plan is rewritten to match what was built.

A game saved by older code cannot be read by this version (its fields changed) and is dropped at the first start.

**Verified.** `run_checks.sh py` and `client`, in headless Chromium against a local server. Nobody has clicked through it.

The session before (S30, pull request #18) gave the four pages the new look: `git show 504e305:HANDOFF.md`.

---

## 1. Do these next, in order

1. Owner's click-through of the deployed site on a real phone and laptop (ledger S2), using
   `docs/BROWSER_PASS_2026-12.md` as the checklist. Then audit round A5, a human expert review (ledger S23).
2. Hosting: the free plan still has cold starts and loses tables on every restart. Keeping them now needs only a
   persistent disk and `HOLDEM_PLUS_DB` (`DEPLOYMENT.md`).
3. A first outside-model round covered phase 4 (`docs/AUDIT_2026-12_S5.md`). S15 still needs
   another vendor over the whole project.
4. Deep-stack opening ranges are still provisional: they need re-raises and postflop play, which no program here
   models yet.
5. Open decisions: the `TRADEMARKS.md` entity-name mismatch, and posting `welcome_message.md` to GitHub
   Discussions.

---

## 2. Facts that save time

**Engine.** Dealing is front-loaded: `STREET_ORDER` is DEAL_HOLE_CARDS, PREFLOP_BETTING, DEAL_FLOP,
DEAL_THIRD_HOLE_CARD, DEAL_FOURTH_STREET_FACEDOWN, DEAL_FIFTH_STREET_FACEDOWN, FLOP_BETTING, REVEAL_FOURTH_STREET,
TURN_BETTING, REVEAL_FIFTH_STREET, RIVER_BETTING, SHOWDOWN, HAND_COMPLETE. The flop, the third hole card and both
facedown cards are all dealt before flop betting opens. `orchestrator.RUNOUT_STREETS` says *which* streets get a
runout step, not *when* they happen; trust `STREET_ORDER` for timing. A new dealing step gets no runout coverage
unless added to `RUNOUT_STREETS`.

**Reveal sequence (`static/reveal.js`).** A client passes every state to `offer()` and draws it only if that returns
false. After drawing a live hand it must call `liveHandShown()`, and `feltCleared()` when there is none, or a later
replay will repeat or skip cards. `revealedHandNumber` stops a hand replaying on every state; every pause goes through
`pause()` or Skip cannot cut it short. Several hands can finish in one request (a blind puts a player all in), so the
missed ones are played from the hand history. The client's `view` object is all its drawing. Rebuild fixtures with
`record_fixtures.py`, never from memory of the shape. The browser tests check structure and timing, not layout.

**Strategy Guide data.** The guide loads `static/strategy-data.json`: equity tables for 2 to 10 players, written by
`python sim/table_sizes.py run ./equity` (about 2 minutes on 4 cores) and committed. CI regenerates it and fails if the
committed copy differs. `sim/check_published.py` checks that its 2-player table equals a fresh default run, every
figure quoted in the guide's text, and the opening-range rows (`sim/opening_ranges.py`). If you change the simulator
or the guide's numbers, regenerate, then run `bash sim/run_checks.sh sim` and `bash sim/run_checks.sh sizes`.

**Equity numbers are raw strength, not profit.** Keep that wording wherever they appear.

---

## 3. Not built

No auth beyond guest tokens, and no program that models deep-stack play (re-raises and postflop). The engine does not let several short
all-ins that add up to a full raise reopen the betting. Cards are turned face up during an all-in replay only when
every player left is all in. Details and sizing are in `POLISH_PLAN.md`.
