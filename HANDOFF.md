# Hold'em Plus: Session Handoff

Current state only. Stable orientation is in `ORIENTATION.md`; the backlog is in `POLISH_PLAN.md`; the audit
records are `docs/AUDIT_2026-11.md`, `docs/AUDIT_2026-12.md` and `docs/AUDIT_2026-12_A3.md`. Older session write-ups (the Phase 0.5c reveal-sequence notes, the first
audit pass) are in git history: `git show 555ad94:HANDOFF.md`.

---

## 0. Latest session (2026-12-22): persistence and multiple tables (ledger S16, pull request #10)

**Several tables.** `POST /tables` takes an optional `table_size`. With `max_seats` above it (up to 30, tables of 3
to 10), one game is a multi-table tournament. URLs are unchanged: `{table_id}` names the game, a seated player is
shown and acts at their own table, and `?table=T2` looks at another. `/state` gained `viewing_table`, `your_table`,
`tables` and `places`; `last_hand` and history entries gained `table`. Hand numbers are now given at the deal. The
table page shows which table you are at; it has **no control for creating** a multi-table game or switching the
table you watch.

**Persistence.** `persistence.py`, standard library only, **off unless `HOLDEM_PLUS_DB` names a file**. SQLite,
written after every change and read back at startup. JSON with a class whitelist, no pickle; guest tokens are stored
as hashes and client addresses not at all; a game written by older code is dropped, not half-loaded. **The public
demo does not use it:** Render's free plan starts each instance on a fresh disk (`DEPLOYMENT.md`, "Keeping games").

**Also fixed.** A Rabbit Runner fee can no longer take the last chip of a player who is waiting between hands.

**Verified.** 365 tests pass. Against a local server in Chromium: a one-table game read the same before and after
`kill -9` and the same two tabs played on; six browsers played a two-table game through a restart and a table move
to a winner, with no page errors. **Not** verified on the deployed site, a real phone, or a host with a persistent
disk. `run_checks.sh sim` was not rerun (no simulator or guide change).

Earlier sessions are in git history (`git show 3475d89:HANDOFF.md`) and the audit records in `docs/`.

---

## 1. Do these next, in order

1. Owner's click-through of the deployed site on a real phone and laptop (ledger S2), using
   `docs/BROWSER_PASS_2026-12.md` as the checklist. Then audit round A5, a human expert review (ledger S23).
2. Hosting: the free plan still has cold starts and loses tables on every restart. Keeping them now needs only a
   persistent disk and `HOLDEM_PLUS_DB` (`DEPLOYMENT.md`).
3. The outside-model audit round (S5, then S15 before any pitch) needs the owner to run or provide access to the
   outside reviewers.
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

**Reveal sequence (`static/index.html`).** `render()` is a dispatcher. `revealChainActive` is the only mutual-
exclusion guard; `revealedHandNumber` stops a hand's reveal re-running on every poll (set it before deciding
whether there is anything to animate); every pause must go through `revealSleep()` or Skip cannot cut it short;
`runRevealSequence()` re-enters via `render(latestReceivedState)`. Several hands can finish in one request (a blind
puts a player all in), so `replayMissedHands()` plays them from the hand history; `feltHandNumber` says which hand
the seats on screen belong to. Rebuild jsdom fixtures from real `TestClient`
output, never from memory of the shape. jsdom checks structure, not layout: seat crowding at 4+ and 6+ seats is
still unseen.

**Strategy Guide data.** The guide loads `static/strategy-data.json`: equity tables for 2 to 10 players, written by
`python sim/table_sizes.py run ./equity` (about 2 minutes on 4 cores) and committed. CI regenerates it and fails if the
committed copy differs. `sim/check_published.py` checks that its 2-player table equals a fresh default run, every
figure quoted in the guide's text, and the opening-range rows (`sim/opening_ranges.py`). If you change the simulator
or the guide's numbers, regenerate, then run `bash sim/run_checks.sh sim` and `bash sim/run_checks.sh sizes`.

**Equity numbers are raw strength, not profit.** Keep that wording wherever they appear.

---

## 3. Not built

No screen for setting up a multi-table game, no way for a reloaded page to take its seat back (the id and token
live only in page memory), no action clock (one absent player stalls their table), no auth beyond guest tokens, and
no program that models deep-stack play (re-raises and postflop). The engine does not let several short
all-ins that add up to a full raise reopen the betting. Cards are turned face up during an all-in replay only when
every player left is all in. Details and sizing are in `POLISH_PLAN.md`.
