# Hold'em Plus: Session Handoff

Current state only. Stable orientation is in `ORIENTATION.md`; the backlog is in `POLISH_PLAN.md`; the audit
record is in `docs/AUDIT_2026-11.md`. Older session write-ups (the Phase 0.5c reveal-sequence notes, the first
audit pass) are in git history: `git show 555ad94:HANDOFF.md`.

---

## 0. Latest session (2026-12-17): automated browser pass (ledger step S1)

**Ran.** Playwright at 390, 820 and 1440 px through every POLISH_PLAN Phase 0 item: report in
`docs/BROWSER_PASS_2026-12.md`, screenshots in `docs/browser-pass-2026-12/`, re-runnable script
`tools/browser_pass.js`. The container could not reach the Render host, so the scripted pass ran on `main` served
locally; the live URL was opened separately in a cloud browser and matches. Changes now arrive by branch and pull
request; the zip workflow stays as the fallback.

**Fixed.** Seats overlapping on phones at 4 and 6 seats (felt becomes a board-on-top, two-column panel below
640 px); side and bottom seats hanging off the felt on wider screens; ids shown instead of typed names (`/state`
now has `display_names`, names capped at 24 characters and escaped in the banner); the hint stuck on "Showing how
that hand played out…" when an all-in ended the game (now names the winner and offers a new table); the stale "to
act" highlight and bet during a reveal. 246 tests pass.

**Not verified.** A person on a real phone and laptop (the next step, S2, uses the report as its checklist). Open
from the report: the cold start (about 26 s), and the dark demo next to the light guide.

---

## 0b. Previous session (2026-11-26): confirm the update landed, cross-link the pages

**The update zip worked, on real GitHub.** Fresh clone of `main`: `unpack-zip.yml` and `tests.yml` are the delivered
versions byte for byte, the stray root `unpack-zip.yml` is gone, and commit `dba8e71` by `github-actions[bot]`
("Unpack holdem-plus-update-2026-11-25.zip") installed all 7 files, each identical to what was built, and deleted
the zip. So the zip mechanism has now succeeded once end to end outside the local rehearsal. (A person also renamed
the guide's heading to "Hold'em Plus Poker Strategy Guide" in `8d72c2c`; the data block is untouched.)

**Added this session.**
- `static/index.html`: a header link "Strategy Guide" that opens in a **new tab** on purpose. Navigating away
  mid-hand would drop the WebSocket and lose the seat (the player id lives only in page memory).
- `static/strategy.html`: a "Play Hold'em Plus" link above the heading and a call to action after the last section.
- `README.md`: the Strategy Guide now has its own section (what is in it, where the numbers come from, links to the
  source, `sim/README.md` and the audit record), plus links near the top and in the file map.
- Links are relative (`strategy.html`, `index.html`), so they work at `/app/`, behind Render's proxy, and from disk.

**Verified.** The real app was served in-process; both pages were parsed, every internal link was resolved the way a
browser resolves it from `/app/`, and each returned 200 (also `/app` redirecting to `/app/`). `strategy.html`'s
embedded data block still matches `check_published.py`'s extraction. Full `bash sim/run_checks.sh all` and 244 tests
pass on the edited tree.

**Not verified.** How the new links *look*: no real browser or modern renderer was available, so spacing, wrapping
at phone width and dark/light contrast are unseen. Whether the "Equity simulation" and "Tests" workflows are green
on GitHub is also unknown from here (the connector can read files but not Actions runs).


For older sessions see git history.

---

## 1. Do these next, in order

1. Merge the S1 pull request; Render deploys `main`. Then the owner's click-through on a real phone and laptop
   (ledger S2), using `docs/BROWSER_PASS_2026-12.md` as the checklist.
2. S3: fix anything S2 finds, then hand-history pagination, a visible fetch-failure state, and a rigged 3+ player
   side-pot test (POLISH_PLAN Phase 1).
3. S4: rate limits, table caps, idle cleanup and a "waking up" state for the public demo.
4. Open decisions: the `TRADEMARKS.md` entity-name mismatch, and posting `welcome_message.md` to GitHub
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
`runRevealSequence()` re-enters via `render(latestReceivedState)`. Rebuild jsdom fixtures from real `TestClient`
output, never from memory of the shape. jsdom checks structure, not layout: seat crowding at 4+ and 6+ seats is
still unseen.

**Strategy Guide data.** `sim/holdem_plus_equity.c` produces `results.json`; the same JSON is embedded in
`static/strategy.html` as `const D=...`; `sim/check_published.py` fails if they differ (default seed and trial
counts only). If you change the simulator or the guide's numbers, regenerate and re-embed together, and run
`bash sim/run_checks.sh sim`.

**Equity numbers are raw strength, not profit.** Keep that wording wherever they appear.

---

## 3. Not built

No real frontend fork (Phase 4+), no persistence, no multi-table routing in the public API, no rate limiting or
auth beyond guest ids, no third (side-pot) showcase hand, no hand-history pagination, no analytics screen, no
conditional third-card calculator, no position-aware or fold-equity simulation. Details and sizing are in
`POLISH_PLAN.md`.
