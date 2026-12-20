"""
Tests for the Hold'em Plus dealing/betting-round state machine.

Run with: pytest -v test_betting_state_machine.py
"""

import pytest

from betting_state_machine import (
    Action,
    ActionType,
    BettingRound,
    HandFlow,
    IllegalActionError,
    PlayerState,
    Street,
    STREET_ORDER,
)


def make_players(n=3, stack=1000):
    return [PlayerState(player_id=f"p{i}", stack=stack) for i in range(n)]


# ---------------------------------------------------------------------------
# BettingRound: legality and turn order
# ---------------------------------------------------------------------------

def test_out_of_turn_action_is_rejected():
    players = make_players(3)
    round_ = BettingRound(
        street=Street.FLOP_BETTING,
        players=players,
        action_order=["p0", "p1", "p2"],
        big_blind=10,
    )
    with pytest.raises(IllegalActionError):
        round_.apply_action(Action("p1", ActionType.CHECK))  # p0 acts first


def test_check_then_check_then_check_closes_the_street():
    players = make_players(3)
    round_ = BettingRound(
        street=Street.FLOP_BETTING,
        players=players,
        action_order=["p0", "p1", "p2"],
        big_blind=10,
    )
    assert not round_.is_complete()
    round_.apply_action(Action("p0", ActionType.CHECK))
    round_.apply_action(Action("p1", ActionType.CHECK))
    assert not round_.is_complete()
    round_.apply_action(Action("p2", ActionType.CHECK))
    assert round_.is_complete()


def test_bet_reopens_action_for_players_who_already_acted():
    players = make_players(3)
    round_ = BettingRound(
        street=Street.FLOP_BETTING,
        players=players,
        action_order=["p0", "p1", "p2"],
        big_blind=10,
    )
    round_.apply_action(Action("p0", ActionType.CHECK))
    round_.apply_action(Action("p1", ActionType.BET, amount=20))
    # p0 already acted this street, but p1's bet must reopen action for p0
    assert not round_.is_complete()
    round_.apply_action(Action("p2", ActionType.CALL))
    assert not round_.is_complete()  # p0 still owes a call/fold/raise decision
    round_.apply_action(Action("p0", ActionType.CALL))
    assert round_.is_complete()


def test_raise_below_minimum_is_illegal():
    players = make_players(2, stack=1000)
    round_ = BettingRound(
        street=Street.FLOP_BETTING,
        players=players,
        action_order=["p0", "p1"],
        big_blind=10,
    )
    round_.apply_action(Action("p0", ActionType.BET, amount=20))
    with pytest.raises(IllegalActionError):
        # min raise increment is 20 (matches the bet); raising to 30 is only
        # a 10-chip increment, below the minimum
        round_.apply_action(Action("p1", ActionType.RAISE, amount=30))


def test_valid_raise_reopens_action():
    players = make_players(2, stack=1000)
    round_ = BettingRound(
        street=Street.FLOP_BETTING,
        players=players,
        action_order=["p0", "p1"],
        big_blind=10,
    )
    round_.apply_action(Action("p0", ActionType.BET, amount=20))
    round_.apply_action(Action("p1", ActionType.RAISE, amount=50))  # +30 raise, legal
    assert not round_.is_complete()
    round_.apply_action(Action("p0", ActionType.CALL))
    assert round_.is_complete()
    assert players[0].committed_this_street == 50
    assert players[1].committed_this_street == 50


def test_fold_down_to_one_player_completes_round_immediately():
    players = make_players(3)
    round_ = BettingRound(
        street=Street.FLOP_BETTING,
        players=players,
        action_order=["p0", "p1", "p2"],
        big_blind=10,
    )
    round_.apply_action(Action("p0", ActionType.BET, amount=20))
    round_.apply_action(Action("p1", ActionType.FOLD))
    round_.apply_action(Action("p2", ActionType.FOLD))
    assert round_.is_complete()
    assert round_.active_players() == [players[0]]


def test_all_in_for_less_still_lets_others_close_action():
    players = make_players(3, stack=1000)
    players[2].stack = 15  # short stack
    round_ = BettingRound(
        street=Street.FLOP_BETTING,
        players=players,
        action_order=["p0", "p1", "p2"],
        big_blind=10,
    )
    round_.apply_action(Action("p0", ActionType.BET, amount=50))
    round_.apply_action(Action("p1", ActionType.CALL))
    round_.apply_action(Action("p2", ActionType.ALL_IN))  # only 15, short of the 50 call
    assert players[2].all_in
    assert round_.is_complete()  # no one left who can still act owes more


def test_illegal_action_type_for_player_is_rejected():
    players = make_players(2)
    round_ = BettingRound(
        street=Street.FLOP_BETTING,
        players=players,
        action_order=["p0", "p1"],
        big_blind=10,
    )
    with pytest.raises(IllegalActionError):
        # can't call when nothing has been bet yet (current_bet == 0)
        round_.apply_action(Action("p0", ActionType.CALL))


# ---------------------------------------------------------------------------
# HandFlow: full street sequencing, matching the Hold'em Plus spec exactly
# ---------------------------------------------------------------------------

def test_street_order_matches_spec():
    """
    Locks in the exact sequence from the rules doc: hole cards, preflop
    betting, flop, 3rd hole card, 4th street face-down, 5th street
    face-down, flop betting, reveal 4th, turn betting, reveal 5th,
    river betting, showdown.
    """
    assert STREET_ORDER == [
        Street.DEAL_HOLE_CARDS,
        Street.PREFLOP_BETTING,
        Street.DEAL_FLOP,
        Street.DEAL_THIRD_HOLE_CARD,
        Street.DEAL_FOURTH_STREET_FACEDOWN,
        Street.DEAL_FIFTH_STREET_FACEDOWN,
        Street.FLOP_BETTING,
        Street.REVEAL_FOURTH_STREET,
        Street.TURN_BETTING,
        Street.REVEAL_FIFTH_STREET,
        Street.RIVER_BETTING,
        Street.SHOWDOWN,
        Street.HAND_COMPLETE,
    ]


def test_deck_is_fully_set_before_any_flop_betting_occurs():
    """
    The whole point of the front-loaded dealing procedure: by the time
    FLOP_BETTING starts, both face-down streets have already been dealt
    (as far as the state machine's flow is concerned -- this test checks
    the *ordering guarantee*, not literal card dealing, since card dealing
    itself is the caller's responsibility at each dealing hook).
    """
    order = STREET_ORDER
    flop_betting_idx = order.index(Street.FLOP_BETTING)
    fourth_facedown_idx = order.index(Street.DEAL_FOURTH_STREET_FACEDOWN)
    fifth_facedown_idx = order.index(Street.DEAL_FIFTH_STREET_FACEDOWN)
    assert fourth_facedown_idx < flop_betting_idx
    assert fifth_facedown_idx < flop_betting_idx


def test_cannot_advance_out_of_betting_street_while_incomplete():
    players = make_players(2)
    flow = HandFlow(players=players, button_index=0, big_blind=10)
    flow.street = Street.PREFLOP_BETTING
    flow.start_betting_round(Street.PREFLOP_BETTING)
    with pytest.raises(IllegalActionError):
        flow.advance()


def test_full_hand_runs_to_showdown_with_only_checks():
    """
    End-to-end simulation: 3 players, no chips ever bet, every betting
    street resolved by unanimous check, hand proceeds all the way to
    SHOWDOWN without the state machine getting stuck or skipping a step.
    """
    players = make_players(3, stack=1000)
    flow = HandFlow(players=players, button_index=0, big_blind=10)

    # DEAL_HOLE_CARDS -- dealing hook, no betting decision
    assert flow.street == Street.DEAL_HOLE_CARDS
    flow.street = STREET_ORDER[STREET_ORDER.index(Street.DEAL_HOLE_CARDS) + 1]
    flow.start_betting_round(Street.PREFLOP_BETTING)

    def check_around(round_: BettingRound):
        while not round_.is_complete():
            actor = round_.current_actor_id
            round_.apply_action(Action(actor, ActionType.CHECK))

    check_around(flow.current_round)
    assert flow.street == Street.PREFLOP_BETTING
    flow.advance()
    assert flow.street == Street.DEAL_FLOP

    for expected in [
        Street.DEAL_THIRD_HOLE_CARD,
        Street.DEAL_FOURTH_STREET_FACEDOWN,
        Street.DEAL_FIFTH_STREET_FACEDOWN,
    ]:
        flow.advance()
        assert flow.street == expected

    flow.advance()
    assert flow.street == Street.FLOP_BETTING
    check_around(flow.current_round)
    flow.advance()
    assert flow.street == Street.REVEAL_FOURTH_STREET

    flow.advance()
    assert flow.street == Street.TURN_BETTING
    check_around(flow.current_round)
    flow.advance()
    assert flow.street == Street.REVEAL_FIFTH_STREET

    flow.advance()
    assert flow.street == Street.RIVER_BETTING
    check_around(flow.current_round)
    flow.advance()
    assert flow.street == Street.SHOWDOWN

    flow.advance()
    assert flow.street == Street.HAND_COMPLETE
    assert flow.is_hand_over()


def test_hand_ends_early_when_folds_leave_one_player():
    """
    If a bet folds everyone else out on, say, the flop betting street, the
    hand should jump straight to HAND_COMPLETE rather than continuing
    through reveal/turn/river/showdown.
    """
    players = make_players(3, stack=1000)
    flow = HandFlow(players=players, button_index=0, big_blind=10)
    flow.street = Street.PREFLOP_BETTING
    flow.start_betting_round(Street.PREFLOP_BETTING)

    round_ = flow.current_round
    actor = round_.current_actor_id
    round_.apply_action(Action(actor, ActionType.BET, amount=20))
    for _ in range(2):
        actor = round_.current_actor_id
        round_.apply_action(Action(actor, ActionType.FOLD))

    assert round_.is_complete()
    flow.advance()
    assert flow.street == Street.HAND_COMPLETE
    assert flow.is_hand_over()
    assert len(round_.active_players()) == 1


def test_turn_passes_on_when_first_seat_is_already_all_in():
    """
    Regression (found by the side-pot showcase, 2026-12-17): with the
    first seat in the action order already all in, the first live player
    bet and was then asked to act again instead of the next player.
    """
    players = make_players(3)
    players[0].all_in = True
    players[0].stack = 0
    round_ = BettingRound(
        street=Street.FLOP_BETTING,
        players=players,
        action_order=["p0", "p1", "p2"],
        big_blind=10,
    )
    assert round_.current_actor_id == "p1"
    round_.apply_action(Action("p1", ActionType.BET, 50))
    assert round_.current_actor_id == "p2"
    round_.apply_action(Action("p2", ActionType.CALL))
    assert round_.is_complete()


def test_turn_order_wraps_past_an_all_in_seat_mid_order():
    players = make_players(4)
    players[1].all_in = True
    players[1].stack = 0
    round_ = BettingRound(
        street=Street.FLOP_BETTING,
        players=players,
        action_order=["p0", "p1", "p2", "p3"],
        big_blind=10,
    )
    seen = []
    for _ in range(3):
        actor = round_.current_actor_id
        seen.append(actor)
        round_.apply_action(Action(actor, ActionType.CHECK))
    assert seen == ["p0", "p2", "p3"]
    assert round_.is_complete()


# ---------------------------------------------------------------------------
# Audit 2026-12 (H3): minimum bet, incomplete raises, and short all-ins.
# ---------------------------------------------------------------------------

def _flop_round(stacks, big_blind=10, current_bet=0):
    players = [PlayerState(player_id=f"p{i}", stack=s) for i, s in enumerate(stacks)]
    return BettingRound(
        street=Street.FLOP_BETTING, players=players,
        action_order=[p.player_id for p in players], big_blind=big_blind, current_bet=current_bet,
    ), players


def test_bet_below_the_big_blind_is_rejected_unless_it_is_all_in():
    round_, _ = _flop_round([1000, 1000])
    with pytest.raises(IllegalActionError):
        round_.apply_action(Action("p0", ActionType.BET, 5))
    short, players = _flop_round([5, 1000])
    short.apply_action(Action("p0", ActionType.BET, 5))  # all of p0's chips
    assert players[0].all_in and short.current_bet == 5


def test_big_blind_cannot_bet_less_than_a_full_raise_on_its_preflop_option():
    players = [PlayerState(player_id=f"p{i}", stack=1000) for i in range(2)]
    round_ = BettingRound(street=Street.PREFLOP_BETTING, players=players,
                          action_order=["p0", "p1"], big_blind=10, current_bet=10)
    players[0].committed_this_street = 10
    players[1].committed_this_street = 10
    round_.apply_action(Action("p0", ActionType.CHECK))  # small blind already completed
    with pytest.raises(IllegalActionError):
        round_.apply_action(Action("p1", ActionType.BET, 1))  # would be a raise of 1
    round_.apply_action(Action("p1", ActionType.BET, 10))     # a full raise is fine  # would be a raise of 1


def test_short_all_in_does_not_reopen_raising_for_players_who_already_acted():
    round_, _ = _flop_round([1000, 14, 1000])
    round_.apply_action(Action("p0", ActionType.BET, 10))
    round_.apply_action(Action("p1", ActionType.ALL_IN))   # raise of 4, less than a full 10
    # p2 had not acted yet, so it may still raise
    assert ActionType.RAISE in round_.legal_actions("p2")
    round_.apply_action(Action("p2", ActionType.CALL))
    legal = round_.legal_actions("p0")
    assert ActionType.CALL in legal and ActionType.FOLD in legal
    assert ActionType.RAISE not in legal and ActionType.ALL_IN not in legal
    with pytest.raises(IllegalActionError):
        round_.apply_action(Action("p0", ActionType.RAISE, 40))
    round_.apply_action(Action("p0", ActionType.CALL))
    assert round_.is_complete()


def test_full_all_in_raise_reopens_raising():
    round_, _ = _flop_round([1000, 25, 1000])
    round_.apply_action(Action("p0", ActionType.BET, 10))
    round_.apply_action(Action("p1", ActionType.ALL_IN))   # raise of 15, a full raise
    round_.apply_action(Action("p2", ActionType.CALL))
    assert ActionType.RAISE in round_.legal_actions("p0")


def test_player_who_may_not_raise_can_still_call_all_in_for_less():
    round_, _ = _flop_round([12, 14, 1000])
    round_.apply_action(Action("p0", ActionType.BET, 10))
    round_.apply_action(Action("p1", ActionType.ALL_IN))   # to 14, short
    round_.apply_action(Action("p2", ActionType.CALL))
    assert ActionType.ALL_IN in round_.legal_actions("p0")  # 2 chips left, less than the 4 to call


def test_street_is_not_complete_while_a_live_player_is_short_of_the_bet():
    round_, players = _flop_round([1000, 1000])
    round_.current_bet = 20
    for p in players:
        p.has_acted_this_street = True
    players[0].committed_this_street = 20
    players[1].committed_this_street = 19  # one chip short and not all in
    assert not round_.is_complete()


def test_random_legal_play_conserves_chips_and_always_finishes():
    """Fuzz: thousands of hands of random legal actions at random sizes,
    through the real Hand orchestrator. Chips are never made or lost, every
    hand ends, and nobody's stack goes negative."""
    import random
    from orchestrator import Hand
    rng = random.Random(20261218)
    for hand_no in range(1500):
        n = rng.randint(2, 9)
        stacks = [rng.choice([3, 7, 20, 55, 200, 1000]) for _ in range(n)]
        seats = [(f"s{i}", s) for i, s in enumerate(stacks)]
        hand = Hand(seats, rng.randrange(n), 1, 2, rng=random.Random(hand_no))
        steps = 0
        while not hand.is_complete:
            steps += 1
            assert steps < 500, "hand did not finish"
            actor = hand.current_actor_id
            legal = hand.legal_actions(actor)
            assert legal
            action = rng.choice(legal)
            me = next(p for p in hand.player_states if p.player_id == actor)
            amount = 0
            if action == ActionType.BET:
                amount = rng.choice([2, 3, 5, 10, me.stack])
            elif action == ActionType.RAISE:
                rnd = hand.flow.current_round
                amount = rnd.current_bet + rng.choice([rnd.min_raise, rnd.min_raise * 2, me.stack])
            try:
                hand.apply_action(actor, action, amount)
            except IllegalActionError:
                hand.apply_action(actor, ActionType.FOLD)
        final = hand.final_stacks()
        assert sum(final.values()) == sum(stacks)
        assert min(final.values()) >= 0


# ---------------------------------------------------------------------------
# BettingRound: one player with chips left against all-in players (Dec 2026 audit)
# ---------------------------------------------------------------------------

def test_lone_player_with_chips_owing_nothing_is_not_asked_to_act():
    """Everyone else is all-in from an earlier street: nobody can call a bet,
    so the street is over without asking the one player who still has chips."""
    players = make_players(2)
    players[1].all_in = True
    players[1].stack = 0
    round_ = BettingRound(
        street=Street.TURN_BETTING,
        players=players,
        action_order=["p1", "p0"],
        big_blind=20,
    )
    assert round_.is_complete()


def test_lone_player_facing_an_all_in_bet_must_still_call_or_fold():
    """The all-in raised this street, so the one player with chips owes the
    difference and still has a decision to make."""
    players = make_players(2)
    players[0].stack = 2000
    round_ = BettingRound(
        street=Street.TURN_BETTING,
        players=players,
        action_order=["p1", "p0"],
        big_blind=20,
    )
    round_.apply_action(Action("p1", ActionType.ALL_IN))
    assert not round_.is_complete()
    assert {ActionType.FOLD, ActionType.CALL} <= set(round_.legal_actions("p0"))
    round_.apply_action(Action("p0", ActionType.CALL))
    assert round_.is_complete()


def test_two_players_with_chips_beside_an_all_in_still_bet():
    """Two players can still bet into a side pot, so the street stays open."""
    players = make_players(3)
    players[2].all_in = True
    players[2].stack = 0
    round_ = BettingRound(
        street=Street.TURN_BETTING,
        players=players,
        action_order=["p0", "p1", "p2"],
        big_blind=20,
    )
    assert not round_.is_complete()
