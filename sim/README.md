# Hold'em Plus equity simulation: technical replication

Every equity number on the [Strategy Guide](https://holdem-plus-demo.onrender.com/app/strategy.html) comes from `holdem_plus_equity.c`. This page explains exactly what it computes and how to reproduce it.

## Reproduce it

**On GitHub:** Actions, then "Equity simulation", then "Run workflow". The run builds the simulator, runs every validation layer listed under **Validation** below, runs the simulation, checks that the numbers on the Strategy Guide still match it, and uploads `results.json` as an artifact. The job summary shows a sanity table with standard errors.

**Locally:**
```bash
gcc -O2 -Wall -Wextra -o equity sim/holdem_plus_equity.c -lm
./equity --selftest                         # exact evaluator counts, about 20 seconds
python sim/exhaustive_check.py ./equity     # needs the repo's Python files, no packages
python sim/edge_cases.py ./equity
python sim/cross_check.py ./equity
python sim/third_card_odds.py               # exact third-card odds quoted on the page
./equity > results.json                     # about a minute
python sim/check_published.py results.json  # does static/strategy.html still match?
python sim/table_sizes.py check static/strategy-data.json --results results.json
bash sim/run_checks.sh sizes                # regenerate 2 to 10 players, compare with the committed file
```
With the default seed and trial counts, the heads-up part of `results.json` should match the page's data exactly (same RNG sequence; floating-point summing is deterministic on x86-64), and `check_published.py` verifies that. Use `--hu-trials`, `--six-trials` and `--seed` to rerun with other settings. Arguments are validated: the seed must be a nonzero integer (xorshift never leaves state 0, so a zero seed used to make every deal identical and still print plausible-looking JSON), trial counts must be integers of at least 2, and anything unrecognized is an error. The seed and trial counts used are recorded in `results.json` under `meta`.

## What is computed

- **Equity** is your expected share of the pot if every player is all-in before the flop and the hand is dealt out: a win counts 1, a tie counts 1 divided by the number of tied players. All-in EV per chip staked is `players × equity − 1`.
- **Opponents** hold random hands and never fold. This measures raw hand strength, not profit against real opponents, who fold weak hands.
- **Heads-up** is 1 opponent (300,000 deals per starting hand); **6-handed** is 5 opponents (150,000 deals). Each estimate has a standard error (SE) that is reported per hand in `results.json`: at most 0.09 points heads-up and 0.13 six-handed (the worst case is a pot share near 50%; most hands are lower). A 95% margin is about twice the SE. Do not read "±0.1" as a universal accuracy figure.
- **Starting hands** use one fixed suit assignment per class (169 classes). Suits are symmetric, so this loses nothing.

### Any table size, 2 to 10 players

`./equity --players P [--trials N] [--seed S]` runs one table size: P players, so P−1 random opponents, every starting hand (Hold'em and Plus on the same deals, with SEs and the paired difference), the three third-card buckets, and the 14 three-card shapes. Trials default to 300,000 deals per hand for 2 players and 150,000 for every other size. The deal uses 3×(P−1)+6 of the 50 unseen cards (33 at 10 players), so every size fits in one deck.

`python sim/table_sizes.py run ./equity` runs all nine sizes in parallel (about 5 CPU-minutes, 2 minutes on 4 cores) and writes [`static/strategy-data.json`](../static/strategy-data.json). That file is committed, so pages and later work read it instead of rerunning; the Equity simulation workflow regenerates it on every simulator change and fails if the committed copy differs.

Every size starts from the same seed. With the default seed and trials, the 2-player table is exactly the heads-up part of the default run (same random stream), and `table_sizes.py check` requires that. The 6-player table is an independent run, so it agrees with the published six-handed numbers only within sampling error.

`table_sizes.py check` validates the committed file without rerunning it:
- **Conservation.** Every two-card starting hand is equally likely and the pot is always shared out in full, so the combo-weighted average equity over the chart (pairs 6 combos, suited 4, offsuit 12) must equal 100/P, for Hold'em and for Plus, at every size. A dealing bug, a duplicated card or wrong tie-splitting between several players breaks it. All 18 averages land within 3.4 standard errors; the two largest (5 and 8 players) are sampling fluctuation, since three other seeds at 5 players land within 2.
- **Published values.** Texas Hold'em AA and KK against 1 to 9 random hands must match [published tables](https://poker.stephan-brumme.com/AA.html) within 0.5 points (this covers the 3- and 9-player references). They all match within 0.2.
- **Monotonic.** Adding an opponent can only lower your share of a given deal, so every hand's equity must fall as the table grows (2,704 steps checked).
- **Third-card buckets.** The third card pairs a hole card with probability 2/50 (pairs) or 6/50, suits a suited hand with 11/50, and misses otherwise. Those weights applied to the bucket equities must give back the overall Plus equity.

The evaluator layers below (self-test, exhaustive ordering, edge cases, cross-check) are independent of table size: the same `ev()` scores every player, and `share()` splits the pot among any number of tied players, which conservation checks at every size.

### Texas Hold'em vs Hold'em Plus on the same deals

Each simulated deal draws, from the unseen cards: every opponent's two hole cards, five board cards, your third card, and each opponent's third card. Hold'em scores 2 hole cards + 5 board (best 5 of 7). Plus scores 3 hole cards + 5 board (best 5 of 8). Because both games use the same draw, the difference between them is a paired comparison. It still has sampling error (reported as `se.*.d`, about 0.09 points heads-up), but that is roughly 30% smaller than the error of two independent runs. Differences under about 0.2 points heads-up (0.3 six-handed) are within noise; 166 of 169 heads-up hands clear that bar by more than two SE.

In the real game the third card is dealt after the flop, from a deck with the flop and a burn removed. Drawing it uniformly from the unseen cards is statistically identical. Folded players receive no third card; this simulation assumes nobody folds.

### Third-card views

For heads-up Plus, each deal is bucketed by your third card: **pairs you** (its rank matches a hole card, so trips for a pair), **suits you** (suited hands only, same suit as your hole cards), or **misses** (neither). The page shows average equity within each bucket. These are conditional on the third card only, averaged over all flops. Because the third card is dealt after the flop, the chance that it is an out is outs/50 averaged over flops and (outs still unseen)/47 once the flop is known; `third_card_odds.py` enumerates both exactly and is the source of the odds quoted in the guide.

### Three-card shapes

14 fixed example holdings (for example `As9s4s`, `JsTh9d`). Each is simulated all-in before the flop against random opponents who also hold three cards, so it measures the raw strength of the shape, not a real decision point.

## Validation

There are three separate layers, because a correct evaluator says nothing about whether the simulator deals and scores correctly.

**1. Hand evaluation**
- `./equity --selftest` enumerates every 5-card and every 7-card hand and checks the category counts against the classical exact values (2,598,960 and 133,784,560 hands). It also checks that for 1,000,000 random hands each of 6, 7 and 8 cards, the evaluator returns exactly the best of all 5-card subsets.
- `exhaustive_check.py` ranks one representative of every one of the 7,462 distinct 5-card hands with `hand_evaluator.py` and requires the C evaluator's codes to be strictly increasing in that order: every kicker and tie-break agrees.
- `edge_cases.py` runs 24 hand-derived showdowns (competing kickers on quads, two sets, three pairs, six suited cards, wheels, board plays, ties) through both evaluators.
- `cross_check.py` compares the C evaluator with `hand_evaluator.evaluate_best_of` on 20,000 random showdown pairs each for 7 and 8 cards. Random sampling reaches rare hands slowly, so it is a backstop, not the main proof.
- Not covered exhaustively: all 752 million 8-card hands. The 8-card case rests on the 5-card exhaustive ordering plus the 1,000,000-hand subset-consistency test. Planting bugs in the evaluator (a wrong quads kicker, a missing second-trips pair, a wheel scored ace-high, a lost third pair kicker, ...) showed that no single layer catches everything: the self-test missed a quads-kicker bug that the exhaustive ordering check caught, and the reverse, which is why all four run.

**2. The simulator program**
- Invalid arguments (zero or non-numeric seed or trials, unknown options) exit with an error. CI asserts this.
- Cards are drawn with a partial Fisher-Yates shuffle of a deck that starts with 50 (or 49) distinct cards, so a duplicate card cannot occur by construction. The shuffle index uses `rnd() % n`; with a 64-bit generator and n at most 50 the modulo bias is about 1e-18, far below sampling error, so rejection sampling was deliberately not added (it would change nothing visible).
- The heads-up third-card buckets (`hu.pr`, `hu.su`, `hu.mi`) used to be overwritten by the 6-handed pass, so the Strategy Guide's three "Plus: third card ..." views showed 6-handed numbers under a heads-up label (AA "pairs you" read 72.0%, below AA's 75.1% overall). Fixed in December 2026; nothing else in the default output changed. The bucket identity in `table_sizes.py check` now catches this.
- The two shape equities in each `sh` entry are now computed in an explicit order. They used to be two calls inside one `printf`, whose argument evaluation order C does not define, so the published numbers depended on the compiler. The order that gcc used is kept, so published numbers did not change.

**3. The published numbers**
- The workflow asserts Texas Hold'em heads-up equities against well-known values (AA 85.2%, KK 82.4%, AKs 67.1%, AKo 65.2%, 72o 34.6%) within 0.5 points.
- The Strategy Guide loads every number from `static/strategy-data.json`. `check_published.py` requires its 2-player table to equal the heads-up part of `results.json` for the default seed and trials, checks every figure quoted in the guide's text against the data (18 of them), and requires the opening-range table to match `sim/opening_ranges.py`.
- Still missing: an exact-enumeration benchmark of full preflop equity (an AA-versus-random enumeration is about 2 billion boards). The all-in equities are therefore validated by the known Hold'em values above, not by an exact Hold'em Plus reference.

## Opening ranges

`sim/opening_ranges.py` derives the guide's opening ranges for any table size from the equity tables, by a stated rule (see its docstring): score each hand by the average of its Plus equity, as a multiple of fair share, against one hand and against every player still to act, then open the best hands up to a share of combinations that tightens with more players behind. It is a rule of thumb, not a solver.

## Fold-equity model (push or fold)

`sim/fold_equity.c` sits beside the equity simulator and reuses its evaluator unchanged (it includes
`holdem_plus_equity.c` with that file's `main` renamed). It solves the short-stack game where every player moves all
in or folds: blinds 0.5 and 1, equal stacks (10 and 20 big blinds by default), everyone before the opener has folded,
the opener moves in or folds, each player behind calls or folds, then the cards come out. Because every hand that is
played is all in before the flop, position and fold equity are modelled exactly and nothing after the flop is needed.

- **Method.** Fictitious play with linearly weighted averages: each round every player behind best-responds to the
  opener's average range and the later players' average calls, and the opener best-responds to the average calls.
  60 rounds of 4,000 deals per hand. A hand is in a final range when its weight is at least one half. Each random
  stream is seeded from (seed, stack, table size, seat, hand, round), so thread count does not change the output.
- **Simplifications.** Each player behind the opener has one calling range, a best response computed as if every
  player before them had folded; players still to act after them are counted, at their average calling ranges. The
  same range is used when someone has already called, where a real player should be tighter (the opener's result
  counts every caller). Cards held by players who have already folded (before the opener, or between it and the caller) are not removed. Chip EV only: no ICM, no antes.
- **Check.** `--holdem` runs the same model on plain Hold'em. Heads-up it lands within about a point of published
  equilibrium charts (10bb: small blind 57.5% vs 58.7%, big blind calls 37.3% vs 37.6%; 20bb: 40.0% vs 40%).
  `fold_equity_check.py` reruns that and checks `static/fold-equity.json`; `run_checks.sh sim` calls it.
- **Regenerate.** `gcc -O2 -fopenmp -o fold_equity sim/fold_equity.c -lm && ./fold_equity > static/fold-equity.json`
  (about 45 minutes on 4 cores). The Strategy Guide's "Short stacks" section reads that file.

An earlier draft modelled a 2.5 big blind raise answered only by calls. With no re-raises allowed, calling with almost
anything was right and the opening ranges came out near 40% from every seat, so that model was dropped: deep-stack
opening ranges need re-raises and postflop play, which this program does not attempt.

## Limits

- Equity against random hands is not EV against real opponents, who fold weak hands. Use it to rank hands, not to size bets. All-in EV per chip staked, `players × equity − 1`, assumes equal stacks, no rake and nobody folding.
- Preflop all-in equity ignores position, stack depth, and postflop play, which is where most of the real strategy lives. The push-or-fold model above adds position and fold equity, but only for short stacks.
- The tiers and opening ranges on the Strategy Guide are judgment informed by these numbers, not solver output.

## Output format (`results.json`)

`hu.h`, `hu.p`: heads-up equity, Hold'em and Plus. `six.h`, `six.p`: 6-handed. `hu.pr`, `hu.su`, `hu.mi`: Plus heads-up by third-card bucket (`null` where impossible). Each array has 169 values in chart order: row = first rank, column = second rank (A to 2), pairs on the diagonal, suited above it, offsuit below. `sh`: `[name, cards, heads-up, 6-handed, heads-up SE, 6-handed SE]` for each three-card shape. `se.hu` and `se.six` each hold `h`, `p` and `d` (Plus minus Hold'em, paired): the standard error in percentage points of the matching equity, in the same chart order. The three-card-bucket arrays (`pr`, `su`, `mi`) have no SE. `meta`: the seed (as a string, since it exceeds 2^53) and trial counts used.

`--players P` prints one table: `players`, then `h`, `p`, `pr`, `su`, `mi` as above, `sh` as `[name, cards, equity, SE]`, `se` with `h`, `p`, `d`, and `meta` with the seed, players and trials. `static/strategy-data.json` holds `meta` (seed and trials per size) and `sizes`, keyed `"2"` to `"10"`, each one such table without its own `meta`.
