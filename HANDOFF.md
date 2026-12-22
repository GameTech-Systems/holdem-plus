# Hold'em Plus: Session Handoff

Current state only. Stable orientation is in `ORIENTATION.md`; the backlog is in `POLISH_PLAN.md`; the audit
records are `docs/AUDIT_2026-11.md`, `docs/AUDIT_2026-12.md` and `docs/AUDIT_2026-12_A3.md`. Older session write-ups (the Phase 0.5c reveal-sequence notes, the first
audit pass) are in git history: `git show 555ad94:HANDOFF.md`.

---

## 0. Latest session (2026-12-22): audit round A4, fix round 2 (ledger S22)

Every finding in `docs/AUDIT_2026-12_A3.md` is fixed (pull request #9); the table there under "Fixed in round A4" says where. Rules as
the engine now plays them are in `docs/RULES.md`; regression tests are in `test_audit_a3.py`. Behaviour that changed:
tournaments use a dead button, the Rabbit Runner is offered after turn folds only, `/start` needs a seated player,
`/docs` is off unless `HOLDEM_PLUS_DOCS=on`, and a visitor has a cap on open tables. Verified by tests, the A1 and A3
scripts, and Chromium against a local server. **Not** verified on the deployed site or a real phone (ledger S2).

## 0.1 Earlier session (2026-12-18): audit rounds A1 and A2 (ledger S19, S20)

Record in `docs/AUDIT_2026-12.md`, A1 verdicts in `docs/AUDIT_2026-12_A1.md`. Fixed: guest tokens, `SystemRandom`,
minimum bet and reopening rules, WebSocket limits, test gaps. A3 found some of these only partly fixed.

## 0a0. Earlier session (2026-12-17, later): ledger step S18, short-stack fold-equity model

`sim/fold_equity.c` solves push-or-fold (everyone moves all in or folds) for Hold'em Plus at every seat of every table
size, at 10 and 20 big blinds, by fictitious play. It reuses the equity simulator's evaluator. In `--holdem` mode it
reproduces published heads-up push/fold charts to within about a point, and `run_checks.sh sim` checks that
(`sim/fold_equity_check.py`). Results are in `static/fold-equity.json` and the Strategy Guide's new "Short stacks"
section. Headline: Plus is far looser than Hold'em short-stacked (heads-up 10bb: move in 71% vs about 58%, call 64%
vs about 37%). A first draft (2.5bb raise, calls only, no re-raises) gave meaningless ranges and was dropped; deep-stack
opening ranges stay provisional. Regenerating the data takes about 45 minutes on 4 cores, so the check does not rerun
it. 270 tests pass.

## 0a. Earlier session (2026-12-17): ledger steps S1, S3, S4, S9 to S14

All on branch `claude/project-thread-nguerz`, one commit per step, in pull request #3. 269 tests pass;
`run_checks.sh sim` passed after S9.

- **S1 browser pass.** Playwright at 390, 820 and 1440 px through every POLISH_PLAN Phase 0 item: report in
  `docs/BROWSER_PASS_2026-12.md`, screenshots in `docs/browser-pass-2026-12/`, script `tools/browser_pass.js`
  (run it against a local server started with `HOLDEM_PLUS_RATE_LIMITS=off`). Fixed seat overlap on phones,
  seats off the felt, ids shown instead of names, the stuck end-of-game hint, and a stale highlight during reveals.
  The container cannot reach the Render host; the live URL was checked in a cloud browser.
- **S3 hand history.** Pots row (main and side pot winners), pages of 50 with "Show more", hands-retained count,
  visible error with Try again. Side-pot test through the API.
- **S4 public demo limits.** `demo_limits.py`: per-IP rate limits (429 + Retry-After), caps on tables, seats,
  stacks and guests, idle cleanup, `/health` reports uptime and open tables. Tests run with the limiter off
  (`conftest.py`). Cold starts remain until hosting is decided.
- **S9** plus card calculator in the guide (`static/plus-card.js`, checked against `sim/plus_card_calc.py`).
- **S10** "plus card" everywhere, a glossary and a worked example in the guide.
- **S11** Table stats page `static/analytics.html` (linked from the table), with Hold'em and Hold'em Plus baselines.
- **S12** third showcase hand "Side Pots". It exposed an engine bug, now fixed: when the first seat in the betting
  order was already all in, the first bettor was asked to act twice (`BettingRound.apply_action`).
- **S13** not built, by the owner's decision to keep the scripted demo as the only showcase.
- **S14** `static/operator.html`, the game on one page for poker rooms: rules, dealing procedure, Rabbit Runner,
  category frequencies from `sim/operator_numbers.py` (1,000,000 hands per game, `--check` compares), links.
  Public-safe content only.
- **Also** the all-in reveal now shows each stack as it stood before the pot was paid (`stacks_before_payout`
  on `last_hand`), instead of the last caller's stack from before the call.

**Not verified.** A person on a real phone and laptop (ledger S2). The dark demo next to the light guide is open.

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

1. Owner's click-through of the deployed site on a real phone and laptop (ledger S2), using
   `docs/BROWSER_PASS_2026-12.md` as the checklist. Then audit round A5, a human expert review (ledger S23).
2. Decide hosting (paid always-on, free with a waking-up screen, or Fly.io); cold starts and lost tables on
   restart stay until then, and persistence (S16) only if partners ask for longer trials.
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

No real frontend fork (Phase 4+), no persistence, no multi-table routing in the public API, no auth beyond guest
tokens, and no program that models deep-stack play (re-raises and postflop). The engine does not let several short
all-ins that add up to a full raise reopen the betting. Cards are turned face up during an all-in replay only when
every player left is all in. Details and sizing are in `POLISH_PLAN.md`.
