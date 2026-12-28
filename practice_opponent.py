"""
A simple opponent for somebody who is trying the game alone.

It is given what a player in its seat can see and nothing else: its own
cards, the board, the bets. It deals the cards it cannot see at random a few
dozen times, counts how often it would beat one other hand, and compares that
with the price of calling. It is not meant to be hard to beat; it is meant to
bet, call and fold for reasons, so that every part of the game comes up,
Rabbit Runner (which needs a fold) included.
"""

from __future__ import annotations

import random
from typing import List, Optional, Sequence, Tuple

from betting_state_machine import ActionType
from hand_evaluator import evaluate_best_of
from orchestrator import Hand
from poker_types import Card, full_deck

NAME = "Practice player"
DEALS = 40  # about 20 ms of work a decision


def win_chance(hole: Sequence[Card], board: Sequence[Card], rng: random.Random, deals: int = DEALS) -> float:
    """How often these cards beat one other hand, the cards still to come dealt at random. A tie counts half."""
    known = set(hole) | set(board)
    unseen = [card for card in full_deck() if card not in known]
    mine, shared = 3 - len(hole), 5 - len(board)
    won = 0.0
    for _ in range(deals):
        drawn = rng.sample(unseen, mine + shared + 3)
        full_board = [*board, *drawn[mine:mine + shared]]
        me = evaluate_best_of([*hole, *drawn[:mine], *full_board])
        them = evaluate_best_of([*drawn[mine + shared:], *full_board])
        won += 1.0 if me > them else 0.5 if me == them else 0.0
    return won / deals


def decide(
    *, hole: Sequence[Card], board: Sequence[Card], legal: List[ActionType], to_call: int, current_bet: int,
    min_raise: int, pot: int, committed: int, stack: int, rng: random.Random,
) -> Tuple[ActionType, int]:
    """The action and its amount, as Hand.apply_action takes them."""
    chance = win_chance(hole, board, rng)
    to_call = min(to_call, stack)

    def put_in(share_of_pot: float) -> Optional[Tuple[ActionType, int]]:
        """A bet or raise of about that much of the pot, if one is allowed."""
        total = current_bet + max(min_raise, round((pot + to_call) * share_of_pot))
        if total >= committed + stack:
            return (ActionType.ALL_IN, 0) if ActionType.ALL_IN in legal else None
        if ActionType.RAISE in legal:
            return ActionType.RAISE, total
        if ActionType.BET in legal:
            return ActionType.BET, total - committed
        return None

    if ActionType.CHECK in legal:
        # Bets most of its good hands, and now and then nothing much.
        if chance > 0.6 and rng.random() < 0.7 or rng.random() < 0.07:
            return put_in(0.5) or (ActionType.CHECK, 0)
        return ActionType.CHECK, 0

    if chance > 0.78 and rng.random() < 0.6:
        return put_in(0.7) or (ActionType.CALL, 0)
    # Somebody who bets holds more than a random hand, the more so the more of the stack it takes to stay in.
    price = to_call / (pot + to_call)
    if chance >= price + 0.06 + 0.12 * (to_call / stack):
        return ActionType.CALL, 0
    return ActionType.FOLD, 0


def choose(hand: Hand, player_id: str, rng: random.Random) -> Tuple[ActionType, int]:
    """decide() for the player whose turn it is, from what they can see."""
    me = next(p for p in hand.player_states if p.player_id == player_id)
    betting = hand.flow.current_round
    return decide(
        hole=me.hole_cards, board=hand.community_cards, legal=hand.legal_actions(player_id),
        to_call=betting.current_bet - me.committed_this_street, current_bet=betting.current_bet,
        min_raise=betting.min_raise, pot=sum(p.committed_total for p in hand.player_states),
        committed=me.committed_this_street, stack=me.stack, rng=rng,
    )
