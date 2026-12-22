# Hold'em Plus: Session Handoff

Current state only. Stable orientation is in `ORIENTATION.md`; the backlog is in `POLISH_PLAN.md`; the audit
records are `docs/AUDIT_2026-11.md`, `docs/AUDIT_2026-12.md`, `docs/AUDIT_2026-12_A1.md`,
`docs/AUDIT_2026-12_A3.md` and `docs/AUDIT_2026-12_S5.md`. Older session write-ups (the Phase 0.5c reveal-sequence notes, the first
audit pass) are in git history: `git show 555ad94:HANDOFF.md`.

---

## 0. Latest session (2026-12-22): the new table client matches the old one in the automated checks (ledger S27, pull request #14)

`tools/browser_pass.js` takes the client's path as a third argument, and `next.browser.test.js` takes `CLIENT_PATH`;
`bash sim/run_checks.sh client` runs the browser tests against both clients. Against `/app/`, the five tests of
screens it does not have (saved seats, several tables) are skipped.

**Found and fixed.** Behavior matched. A comparison of the two stylesheets and of screenshots found styles the new
client had not carried over (hand history's arrow, the demo's line animation and spacing) and two it had added by
accident (a gold border on the demo panel, a gap under "Watch the demo"). The browser pass's Strategy Guide view
check had been passing without looking at a single chart: it still asked for the old table-size menu, not the slider.

**Verified.** 367 tests; `run_checks.sh client` (26 unit tests, 7 replay tests on each client, screen tests 2 of 2 on
the old and 7 of 7 on the new); the browser pass on both clients, no failures and no console errors. All in headless
Chromium against a local server. **S27 is not done: the owner's click-through of `/app/next/` on a real phone and
laptop is open**, with the checklist at the end of `docs/BROWSER_PASS_2026-12.md`.

Earlier sessions are in git history (`git show e6673f2:HANDOFF.md`) and the audit records in `docs/`.

---

## 1. Do these next, in order

1. The new client: the owner's click-through of `/app/next/` (checklist in `docs/BROWSER_PASS_2026-12.md`), then, in
   its own session, make it `/app/` (the `../` links and the `../reveal.js` import change with it), keep the old one
   at `/app/legacy/` for one release, then delete it.
2. Owner's click-through of the deployed site on a real phone and laptop (ledger S2), using
   `docs/BROWSER_PASS_2026-12.md` as the checklist. Then audit round A5, a human expert review (ledger S23).
3. Hosting: the free plan still has cold starts and loses tables on every restart. Keeping them now needs only a
   persistent disk and `HOLDEM_PLUS_DB` (`DEPLOYMENT.md`).
4. A first outside-model round covered phase 4 (`docs/AUDIT_2026-12_S5.md`). S15 still needs
   another vendor over the whole project.
5. Deep-stack opening ranges are still provisional: they need re-raises and postflop play, which no program here
   models yet.
6. Open decisions: the `TRADEMARKS.md` entity-name mismatch, and posting `welcome_message.md` to GitHub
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
missed ones are played from the hand history. Each client's `view` object is all its drawing. Rebuild fixtures with
`record_fixtures.py`, never from memory of the shape. The browser tests check structure and timing, not layout.

**Strategy Guide data.** The guide loads `static/strategy-data.json`: equity tables for 2 to 10 players, written by
`python sim/table_sizes.py run ./equity` (about 2 minutes on 4 cores) and committed. CI regenerates it and fails if the
committed copy differs. `sim/check_published.py` checks that its 2-player table equals a fresh default run, every
figure quoted in the guide's text, and the opening-range rows (`sim/opening_ranges.py`). If you change the simulator
or the guide's numbers, regenerate, then run `bash sim/run_checks.sh sim` and `bash sim/run_checks.sh sizes`.

**Equity numbers are raw strength, not profit.** Keep that wording wherever they appear.

---

## 3. Not built

`/app/` has no screen for a multi-table game and a reload there still loses the seat (`/app/next/` has both). No
action clock (one absent player stalls their table), no auth beyond guest tokens, and
no program that models deep-stack play (re-raises and postflop). The engine does not let several short
all-ins that add up to a full raise reopen the betting. Cards are turned face up during an all-in replay only when
every player left is all in. Details and sizing are in `POLISH_PLAN.md`.
