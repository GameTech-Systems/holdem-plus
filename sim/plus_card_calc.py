"""Reference for the Strategy Guide's plus-card calculator (static/plus-card.js).

For your two hole cards and the flop, counts what each of the 47 unseen cards would do as your plus card. The
made-hand category comes from the engine's own evaluator (hand_evaluator.evaluate_best_of), so the JavaScript
calculator is checked against independent code. Draw definitions match plus-card.js:

  improves         the plus card raises your best hand's category (pair -> two pair, etc.)
  pairsHoleCard    the plus card has the rank of one of your two hole cards
  newFlushDraw     no flush draw or better before; exactly four of a suit after, and no flush made
  newStraightDraw  no straight or 4-in-5-ranks draw before; four distinct ranks in some 5-rank window after
                   (ace high or low), and no straight or better made

Run: python sim/plus_card_calc.py Ah Kh 7h 2c 9d
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from hand_evaluator import evaluate_best_of  # noqa: E402
from poker_types import Card, full_deck  # noqa: E402


def _ranks(cards):
    return {c.rank for c in cards}  # 2..14


def _has_straight_draw(cards):
    rs = _ranks(cards)
    if 14 in rs:
        rs = rs | {1}
    return any(sum((lo + k) in rs for k in range(5)) >= 4 for lo in range(1, 11))


def _max_suit(cards):
    counts = {}
    for c in cards:
        counts[c.suit] = counts.get(c.suit, 0) + 1
    return max(counts.values())


def plus_card_odds(hole, flop):
    hole = [Card.parse(c) for c in hole]
    flop = [Card.parse(c) for c in flop]
    now = hole + flop
    if len(set(now)) != 5:
        raise ValueError("a card is used twice")
    before = int(evaluate_best_of(now).category)
    had_flush_draw = _max_suit(now) >= 4
    had_straight_draw = _has_straight_draw(now)
    out = {"unseen": 0, "before": before, "improves": 0, "pairsHoleCard": 0, "newFlushDraw": 0,
           "newStraightDraw": 0, "byCategory": [0] * 9}
    for c in full_deck():
        if c in now:
            continue
        after = now + [c]
        cat = int(evaluate_best_of(after).category)
        out["unseen"] += 1
        out["byCategory"][cat] += 1
        if cat > before:
            out["improves"] += 1
        if any(h.rank == c.rank for h in hole):
            out["pairsHoleCard"] += 1
        if cat < 5 and not had_flush_draw and _max_suit(after) == 4:
            out["newFlushDraw"] += 1
        if cat < 4 and before < 4 and not had_straight_draw and _has_straight_draw(after):
            out["newStraightDraw"] += 1
    return out


if __name__ == "__main__":
    cards = sys.argv[1:] or ["Ah", "Kh", "7h", "2c", "9d"]
    print(json.dumps(plus_card_odds(cards[:2], cards[2:5]), indent=1))
