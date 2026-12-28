# Hold'em Plus: Session Handoff

Current state only. Stable orientation is in `ORIENTATION.md`; the backlog is in `POLISH_PLAN.md`; the audit
records are `docs/AUDIT_2026-11.md`, `docs/AUDIT_2026-12.md`, `docs/AUDIT_2026-12_A1.md`,
`docs/AUDIT_2026-12_A3.md` and `docs/AUDIT_2026-12_S5.md`. Older session write-ups (the Phase 0.5c reveal-sequence notes, the first
audit pass) are in git history: `git show 555ad94:HANDOFF.md`.

---

## 0. Latest session (2026-12-28): the new look (ledger S30, pull request #18)

The table, Strategy Guide, operator page and stats page have the approved look, in three versions the visitor can pick:
**Felt** (the table starts with it), **Daylight** (the other pages do) and **Night**. How it is put together:

- `static/tokens.css`: all values. Daylight is the base; Felt and Night replace its colours, fonts and corners inside
  `@media screen`, so every page prints in Daylight. Text scales with `--k`, and text in seats, buttons and charts is
  sized from the box it sits in (`cqi`; a long figure also by its number of characters, `.fit`), so it cannot leave it.
- `static/shared.css`: what the four pages share (top bar, panels, buttons, tables). `static/look.js`: the settings,
  as attributes on `<html>` and in `localStorage["holdemplus.look"]`, shared by the pages and by open tabs: look, text
  size (normal, large, largest) and, at the table, table picture (large, small, off) and two- or four-colour cards.
- `static/fonts/`: Barlow, Figtree and Archivo, served from here, each with its licence.
- **The table** is one set of markup for all three pictures; the stylesheet arranges it by `data-table`, so a change
  never disturbs a replay. `felt.light` (`app.js`) says where the "action on" light is: a seat, the dealer or the
  winners. `felt.say` gives the same in words. `reveal.js` is unchanged.
- **Raising** is now a size (Min, Half pot, Pot, All in, or a typed amount) and one button that says what it will do
  (`static/sizes.js`). `/state` has a new public field for it, `hand.min_raise`.
- **Charts.** Nothing depends on colour alone: tiers are numbered, percentages carry their sign, folds are hollow, bars
  are labelled. On a phone, tables of words in the guide become lists.

**Verified.** 385 tests; `run_checks.sh client` and `sim`; the browser pass at 390, 768 and 1100 pixels, no failures.
`tools/client_tests/fit.browser.test.js` is new: it measures every look, picture and text size at those widths for words
that leave their box, overlaps, text under 15 pixels and, on a phone, anything the next move needs that is out of sight.
Before and after: `docs/new-look-2026-12/`. All in headless Chromium against a local server; **nobody has clicked
through it.**

**Not drawn:** the dealer button. `/state` does not say who has it.

Two sessions before (S28, pull request #16) made the Preact client `/app/` and kept the old one at `/app/legacy/`
**for one release; delete it after that** (with its half of `run_checks.sh client`, the `/app/legacy` route and the
`currentOnly` skips). Outside review of that client covered only `app.js`, `seats.js` and `demo.js`.

Earlier sessions are in git history (`git show d6ea2e2:HANDOFF.md`) and the audit records in `docs/`.

---

## 1. Do these next, in order

1. After one release with the new client at `/app/`, delete the old one (section 0).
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

No action clock (one absent player stalls their table), no auth beyond guest tokens, and
no program that models deep-stack play (re-raises and postflop). The engine does not let several short
all-ins that add up to a full raise reopen the betting. Cards are turned face up during an all-in replay only when
every player left is all in. Details and sizing are in `POLISH_PLAN.md`.
