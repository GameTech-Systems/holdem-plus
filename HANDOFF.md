# Hold'em Plus: Session Handoff

Current state only. Stable orientation is in `ORIENTATION.md`; the backlog is in `POLISH_PLAN.md`; the audit
records are `docs/AUDIT_2026-11.md`, `docs/AUDIT_2026-12.md`, `docs/AUDIT_2026-12_A1.md`,
`docs/AUDIT_2026-12_A3.md` and `docs/AUDIT_2026-12_S5.md`. Older session write-ups (the Phase 0.5c reveal-sequence notes, the first
audit pass) are in git history: `git show 555ad94:HANDOFF.md`.

---

## 0. Latest session (2026-12-22): the new table client, first screens (ledger S25, pull request #12)

Second session of the Preact rewrite. **`/app/next/` has setup, lobby, table and actions**, on the same API, with no
build step: `static/next/` (`app.js` session, network and the view `reveal.js` draws through; `views.js` markup;
`vendor/` Preact 11.3.0 and htm 3.1.1, unchanged, with their licences). `/app/` is untouched.

**Not there yet:** the scripted demo, hand history, a create control and switcher for multi-table games, and taking a
seat back after a reload. Joining a multi-table game made through the API does work, and follows the player.

**Differences from the old client, on purpose.** "Could not start" shows in the lobby (the old page writes it to a log
that is hidden there). One WebSocket per page: the old one opens two for whoever presses Start. A typed amount stays
until the betting changes, and the box says "raise to" when it means that.

**Verified.** 367 tests, 17 unit tests, and the 7 browser tests against both clients (`CLIENT_PATH`). Against a live
local server, the table parts of `tools/browser_pass.js` gave the same results on both (a scratch copy with the guide,
demo and history steps cut; the committed script still targets `/app/` only). **No person has clicked through
`/app/next/`**, and the owner's click-through of `/app/` (ledger S2) is still open.

Earlier sessions are in git history (`git show ffdf3a6:HANDOFF.md`) and the audit records in `docs/`.

---

## 1. Do these next, in order

1. The new client, one session each: (b) hand history, scripted demo, multi-table create control and table switcher,
   taking a seat back after a reload; (c) parity: `tools/browser_pass.js` against both (it needs a path argument, and
   its `href="strategy.html"` selector does not match the new page's `../strategy.html`), then the owner's
   click-through; (d) make it `/app/` (the `../` links and the `../reveal.js` import change with it), keep the old one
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

No screen for setting up a multi-table game, no way for a reloaded page to take its seat back (the id and token
live only in page memory), no action clock (one absent player stalls their table), no auth beyond guest tokens, and
no program that models deep-stack play (re-raises and postflop). The engine does not let several short
all-ins that add up to a full raise reopen the betting. Cards are turned face up during an all-in replay only when
every player left is all in. Details and sizing are in `POLISH_PLAN.md`.
