# Ledger plan · Hold'em Plus (key `hp`)

Mirrors the public steps in the owner's private GameTech ledger. One Code step is one session and one pull request. Status: `[ ]` to do, `[x]` done, `[~]` ongoing.

## Phase 0 · Verify and harden the live demo
- [~] S5 Outside AI audits and LLM reviews (ongoing) (Sonnet · high)
- [x] S1 Automated browser pass of the live demo and Strategy Guide (Sonnet · medium)
- [ ] S2 Your click-through on a real phone and laptop (owner)
- [x] S3 Fix what the browser passes found, and finish hand history (Sonnet · high)
- [x] S4 Protect the public demo: limits, cleanup and a warm start (Sonnet · high)

## Phase 1 · Strategy Guide for every table size
- [x] S6 Equity simulator for every table size, 2 to 10 players (Opus · high)
- [x] S7 Strategy Guide: table-size selector and short-handed / full-ring charts (Sonnet · high)
- [x] S8 Strategy sections for 3 to 5 handed and 7 to 10 handed play (Sonnet · high)
- [x] S9 Conditional third-card calculator (Sonnet · high)
- [x] S10 Glossary, one name for the third card, and a worked example hand (Haiku · medium)

## Phase 2 · Demo polish
- [x] S11 Analytics screen: is Hold'em Plus producing bigger hands? (Sonnet · high)
- [x] S12 Third showcase hand: side pots (Sonnet · high)
- [x] S13 (not built, per decision D5) Practice bots that fold, so Rabbit Runner shows up in real play (Sonnet · high)

## Phase 3 · Pitch-ready
- [x] S14 Operator page: the game in one screen (Sonnet · high)
- [ ] S15 Pre-pitch audit round and docs sweep (Sonnet · high)

## Phase 4 · Beyond the demo
- [x] S16 Persistence and multiple tables in the public API (Sonnet · high)
- [x] S17 Decide on a mature table client (fork) or keep the vanilla client (owner, with chat)
- [x] S18 Position-aware, fold-equity simulation beside the equity simulator (Opus · high)
- [x] S24 Client rewrite in Preact, session 1: tests that pin the reveal, then extract it (Sonnet · high)
- [x] S25 New table client, session 1: setup, lobby, table and actions at /app/next/ (Sonnet · high)
- [x] S26 New table client, session 2: history, demo, multiple tables and taking a seat back (Sonnet · high)
- [x] S27 New table client, session 3: parity with the old client, then your click-through (Sonnet · medium)
- [x] S28 Make the new client /app/, keep the old one at /app/legacy/ for one release (Sonnet · medium)

## Phase 5 · Audit rounds
- [x] S19 Audit round A1: Claude Code pass over the checklist (Sonnet · high)
- [x] S20 Audit round A2: fix what A1 found (Sonnet · high), landed in PR 5
- [x] S21 Audit round A3: Claude Code pass over the A1 verdicts and A2 fixes (Opus · high)
- [x] S22 Audit round A4: fix what A3 found, the frozen table first (Sonnet · high)
- [ ] S23 Audit round A5: human expert review (owner)

## Phase 6 · New look
- [x] S29 One shared set of colours, sizes and spacing, with no visible change (Opus · high)
- [x] S30 New look: table, Strategy Guide, operator and stats pages (Opus · xhigh)

## Phase 7 · Audit follow-up
- [x] S31 The table when things go wrong: lost server, lost connection, double taps, knocked-out players (Opus)
- [x] S32 Clearer table: dealer button and blinds, Rabbit Runner, the end of the demo, winnings (Opus)
- [x] S33 Invite link, a practice opponent, an action clock, the blind clock and a turn alert (Opus)
- [x] S34 Strategy Guide contents and chart details, stronger outlines, public notes (Opus)
