#!/usr/bin/env python3
"""
The headline numbers on the operator page (static/operator.html), written to static/operator-numbers.json.

For every hand category it estimates how often a hand dealt all the way to the river makes it:
  - Texas Hold'em: best 5 of 7 (2 hole cards + 5 board)
  - Hold'em Plus:  best 5 of 8 (3 hole cards + 5 board)
Both go through the same evaluator (hand_evaluator.py, via analytics.py), so the comparison is like for like.
Standard Hold'em also has exact published frequencies; they are listed beside the estimate so a reader can see
how close the simulation lands.

Deterministic: the same --hands and --seed always give the same file. Run from the repo root:

    python3 sim/operator_numbers.py                 # 1,000,000 hands per game, about 3 minutes on 4 cores
    python3 sim/operator_numbers.py --check         # recompute and fail if the committed file differs
"""
import argparse
import json
import os
import random
import sys
from concurrent.futures import ProcessPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import analytics  # noqa: E402

OUT = os.path.join(ROOT, "static", "operator-numbers.json")
CHUNKS = 20
ORDER = ["HIGH_CARD", "PAIR", "TWO_PAIR", "TRIPS", "STRAIGHT", "FLUSH", "FULL_HOUSE", "QUADS", "STRAIGHT_FLUSH"]
LABELS = {
    "HIGH_CARD": "High card", "PAIR": "One pair", "TWO_PAIR": "Two pair", "TRIPS": "Three of a kind",
    "STRAIGHT": "Straight", "FLUSH": "Flush", "FULL_HOUSE": "Full house", "QUADS": "Four of a kind",
    "STRAIGHT_FLUSH": "Straight flush",
}
# Exact best-5-of-7 frequencies out of C(52,7) = 133,784,560 seven-card sets (straight flush includes royal).
EXACT_HOLDEM_7 = {
    "HIGH_CARD": 23294460, "PAIR": 58627800, "TWO_PAIR": 31433400, "TRIPS": 6461620, "STRAIGHT": 6180020,
    "FLUSH": 4047644, "FULL_HOUSE": 3473184, "QUADS": 224848, "STRAIGHT_FLUSH": 41584,
}
TOTAL_7 = 133784560


def _chunk(args):
    game, n, seed = args
    rng = random.Random(seed)
    fn = analytics.simulate_holdem_plus_baseline if game == "plus" else analytics.simulate_standard_holdem_baseline
    fractions = fn(n, rng)
    return {k: round(v * n) for k, v in fractions.items()}


def _run(game, hands, seed, workers):
    per = [hands // CHUNKS + (1 if i < hands % CHUNKS else 0) for i in range(CHUNKS)]
    base = 1000 * seed + (0 if game == "holdem" else 500)
    jobs = [(game, n, base + i) for i, n in enumerate(per) if n]
    counts = {k: 0 for k in ORDER}
    with ProcessPoolExecutor(max_workers=workers) as pool:
        for part in pool.map(_chunk, jobs):
            for k, v in part.items():
                counts[k] += v
    return counts


def build(hands, seed, workers):
    holdem = _run("holdem", hands, seed, workers)
    plus = _run("plus", hands, seed, workers)
    rows = []
    for k in ORDER:
        rows.append({
            "category": k,
            "label": LABELS[k],
            "holdem_pct": round(100 * holdem[k] / hands, 2),
            "holdem_exact_pct": round(100 * EXACT_HOLDEM_7[k] / TOTAL_7, 2),
            "plus_pct": round(100 * plus[k] / hands, 2),
        })
    strong = ["STRAIGHT", "FLUSH", "FULL_HOUSE", "QUADS", "STRAIGHT_FLUSH"]
    return {
        "generated_by": "sim/operator_numbers.py",
        "hands_per_game": hands,
        "seed": seed,
        "rows": rows,
        "straight_or_better": {
            "holdem_pct": round(100 * sum(holdem[k] for k in strong) / hands, 2),
            "holdem_exact_pct": round(100 * sum(EXACT_HOLDEM_7[k] for k in strong) / TOTAL_7, 2),
            "plus_pct": round(100 * sum(plus[k] for k in strong) / hands, 2),
        },
        "cards_used": {str(n): 3 * n + 5 + 4 for n in range(2, 11)},
    }


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hands", type=int, default=1_000_000)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--workers", type=int, default=os.cpu_count() or 1)
    ap.add_argument("--check", action="store_true", help="fail if the committed file differs from a fresh run")
    a = ap.parse_args()
    if a.hands < CHUNKS or a.seed < 0:
        ap.error("--hands must be at least %d and --seed non-negative" % CHUNKS)
    data = build(a.hands, a.seed, a.workers)
    text = json.dumps(data, indent=1) + "\n"
    if a.check:
        with open(OUT) as f:
            if f.read() != text:
                print("static/operator-numbers.json does not match a fresh run; rerun sim/operator_numbers.py")
                return 1
        print("static/operator-numbers.json matches a fresh run")
        return 0
    with open(OUT, "w") as f:
        f.write(text)
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
