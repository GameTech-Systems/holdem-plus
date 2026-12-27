# Hold'em Plus: Session Handoff

Current state only. Stable orientation is in `ORIENTATION.md`; the backlog is in `POLISH_PLAN.md`; the audit
records are `docs/AUDIT_2026-11.md`, `docs/AUDIT_2026-12.md`, `docs/AUDIT_2026-12_A1.md`,
`docs/AUDIT_2026-12_A3.md` and `docs/AUDIT_2026-12_S5.md`. Older session write-ups (the Phase 0.5c reveal-sequence notes, the first
audit pass) are in git history: `git show 555ad94:HANDOFF.md`.

---

## 0. Latest session (2026-12-27): one file for the look, `static/tokens.css` (ledger S29, pull request #17)

Colours, text sizes, spacing steps and touch sizes of the table client, stats page, Strategy Guide and operator page
now have names in `static/tokens.css`, which each page loads first. **Nothing looks different; that was the point.**
The new look (S30) changes values there and waits for its approval. How the file works:

- Names mean the same on every page. A page's own values sit in its block at the end, picked by
  `<html data-page="guide | operator | stats">`; the table uses the defaults.
- `--touch-min` is `auto` (no minimum), already applied to every button, field and menu.
- Nearly equal sizes (0.87rem, 0.88rem) were kept apart on purpose. Merge them when the look changes.
- One-off nudges (0.15rem, 0.35rem) and the sizes of the playing cards are still written in the rules.
- `test_styles.py` fails on a colour or text size written anywhere else, and on a name that is missing or unused.
- The guide's `data-theme` override went: nothing set it. Light or dark follows the device, as before.
- `static/legacy/` keeps its own styles.

**Verified.** 378 tests; `run_checks.sh client` and `sim`; the browser pass, no failures. Every CSS rule of the four pages, with the names replaced by
their values, equals the old one in light and dark. 291 screenshots at 390, 768 and 1100 pixels match the old
version's, apart from capture noise (checked by repeating those shots on both versions). Before and after:
`docs/shared-styles-2026-12/`. All in headless Chromium against a local server; **nobody has clicked through it.**

**Seen, not changed.** Printing the operator page from a device in dark mode, with background printing on, gives
black text on dark green. It did so before.

The session before (S28, pull request #16) made the Preact client `/app/` and kept the old one at `/app/legacy/`
**for one release; delete it after that** (with its half of `run_checks.sh client`, the `/app/legacy` route and the
`currentOnly` skips). Outside review of that client covered only `app.js`, `seats.js` and `demo.js`.

Earlier sessions are in git history (`git show f21e318:HANDOFF.md`) and the audit records in `docs/`.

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
