# Hold'em Plus: development plan

*Rewritten 2026-12-28 to match what was built. The first version is in git history.*

## Objective

Show, with a free play-money demo, whether **Hold'em Plus** (Texas Hold'em with a third hole card dealt after the flop)
makes bigger hands and livelier pots than Texas Hold'em, and give poker rooms a working reference they can try and test.
The demo has no real money, no rake and no accounts.

## The game

The rules as the engine plays them, dealing order included, are in [`docs/RULES.md`](docs/RULES.md).

## What was planned, and what stands

| Step | State |
|---|---|
| Rules written down and checked | Done: `docs/RULES.md`, audited (`docs/AUDIT_2026-12.md`) |
| Engine: dealing, betting, best 5 of 8, side pots, tournaments with rising blinds | Done, standard-library Python |
| Table client | Done: a small client of our own (`static/`) |
| Several tables, invite links, a practice opponent, an action clock | Done |
| Numbers behind the game: equity simulation, Strategy Guide, push-or-fold model | Done: `sim/`, `/app/strategy.html` |
| Measuring play: hands an hour, pot sizes, showdowns, hand strength, a thumbs vote | Done: `/app/analytics.html` |
| A public address | Done, on a free plan: tables do not outlive a restart (`DEPLOYMENT.md`) |
| Playtests with real players, comparing Hold'em Plus with Texas Hold'em | Not started |

**The client is our own, not a fork.** The first version of this plan recommended forking an open-source poker client.
The ones looked at do not know a third hole card, bring their own server protocol, and carry licences that do not fit
this repository's. A small client on this repository's API was less work, and is finished.

## Next

1. A person clicks through the deployed demo on a phone and a laptop (`docs/BROWSER_PASS_2026-12.md`).
2. Playtests, with the statistics page as the record.
3. For a room that wants to run the game on its own platform: the engine and `docs/RULES.md` are the reference to
   implement and test against.

## Before any real money

This is a technology plan, not legal advice. Real-money play and new casino table games need approval in each
jurisdiction, and the shuffling and hand evaluation of a real-money product need certification by an approved testing
laboratory. The demo has neither.

Names, trademarks and licences: `TRADEMARKS.md`, `NOTICE` and `LICENSE`.
