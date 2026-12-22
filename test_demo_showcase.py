"""
Tests for demo_showcase.py.

Run with: pytest -v test_demo_showcase.py
"""

from demo_showcase import (
    _build_extra_card_showcase,
    _build_rabbit_hunt_showcase,
    build_demo_script,
    serialize_demo_script,
)


# ---------------------------------------------------------------------------
# Showcase hand 1: "The Plus Card"
# ---------------------------------------------------------------------------

def test_extra_card_showcase_kai_wins_with_a_straight():
    demo = _build_extra_card_showcase()
    result = [e for e in demo.events if e.kind == "hand_result"][0]
    assert result.payouts == {"Kai": 6}


def test_extra_card_showcase_deals_two_then_three_hole_cards():
    demo = _build_extra_card_showcase()
    deal_event = demo.events[0]
    assert deal_event.kind == "deal"
    assert all(len(p["hole_cards"]) == 2 for p in deal_event.players)

    result = [e for e in demo.events if e.kind == "hand_result"][0]
    assert all(len(p["hole_cards"]) == 3 for p in result.players)


def test_extra_card_showcase_conserves_chips():
    demo = _build_extra_card_showcase()
    result = [e for e in demo.events if e.kind == "hand_result"][0]
    assert sum(p["stack"] for p in result.players) == 600  # 3 * 200 starting stacks


def test_extra_card_showcase_reaches_a_real_showdown_not_a_fold():
    demo = _build_extra_card_showcase()
    assert not any(e.action == "FOLD" for e in demo.events)
    result = [e for e in demo.events if e.kind == "hand_result"][0]
    assert not any(p["folded"] for p in result.players)


def test_extra_card_showcase_highlights_the_third_card_moment_and_the_payoff():
    demo = _build_extra_card_showcase()
    highlighted = [e for e in demo.events if e.highlight]
    assert len(highlighted) == 2
    assert any("3rd hole card" in e.narration for e in highlighted)
    assert any(e.kind == "hand_result" for e in highlighted)


def test_extra_card_showcase_board_is_revealed_in_three_stages():
    demo = _build_extra_card_showcase()
    reveal_lengths = [len(e.community_cards) for e in demo.events if e.kind == "reveal"]
    assert reveal_lengths == [3, 4, 5]


# ---------------------------------------------------------------------------
# Showcase hand 2: "Rabbit Runner"
# ---------------------------------------------------------------------------

def test_rabbit_hunt_showcase_sam_folds_on_the_turn():
    demo = _build_rabbit_hunt_showcase()
    fold_events = [e for e in demo.events if e.action == "FOLD"]
    assert len(fold_events) == 1
    assert fold_events[0].actor == "Sam"
    # the fold happens right after the turn reveal (4 community cards), not
    # after a 5th (river) has been shown -- confirms this is genuinely a
    # turn fold, the exact scenario Rabbit Runner eligibility requires
    assert len(fold_events[0].community_cards) == 4


def test_rabbit_hunt_showcase_rio_wins_uncontested():
    demo = _build_rabbit_hunt_showcase()
    result = [e for e in demo.events if e.kind == "hand_result"][0]
    # 2 chips each were called; Rio's uncalled 6 goes back, it is not "won"
    assert result.payouts == {"Rio": 4}


def test_rabbit_hunt_showcase_reveals_a_river_card():
    demo = _build_rabbit_hunt_showcase()
    reveals = [e for e in demo.events if e.kind == "rabbit_hunt"]
    assert len(reveals) == 1
    assert reveals[0].revealed_card is not None
    assert "river" in reveals[0].narration.lower()
    # the real board (not the peeked river) still only shows 4 cards --
    # rabbit-hunting doesn't retroactively make the fold-ended hand's
    # public board 5 cards
    assert len(reveals[0].community_cards) == 4


def test_rabbit_hunt_showcase_fee_is_the_only_chip_discrepancy():
    demo = _build_rabbit_hunt_showcase()
    result = [e for e in demo.events if e.kind == "hand_result"][0]
    assert sum(p["stack"] for p in result.players) == 400  # 2 * 200, before the fee

    reveal = [e for e in demo.events if e.kind == "rabbit_hunt"][0]
    # exactly one small blind "disappears" here -- see
    # orchestrator.Hand.rabbit_hunt's own docstring: the fee isn't
    # modeled as going anywhere in this fake-money demo, so this is
    # expected, not a bug in the showcase script.
    assert sum(p["stack"] for p in reveal.players) == 399


# ---------------------------------------------------------------------------
# Showcase hand 3: "Side Pots"
# ---------------------------------------------------------------------------

def _side_pot_hand():
    return build_demo_script()[2]


def test_side_pot_showcase_builds_two_pots_with_different_winners():
    demo = _side_pot_hand()
    result = demo.events[-1]
    assert result.kind == "hand_result"
    assert result.payouts == {"Pat": 120, "Lee": 100}


def test_side_pot_showcase_conserves_chips_and_ends_with_the_right_stacks():
    demo = _side_pot_hand()
    final = {p["player_id"]: p["stack"] for p in demo.events[-1].players}
    assert final == {"Lee": 210, "Pat": 120, "Vic": 110}  # 200-40-50+100, 40-40+120, 200-40-50
    for event in demo.events:
        # chips on the table plus chips in stacks never change mid-hand;
        # stacks alone sum to 440 only before blinds and after payout
        assert sum(p["stack"] for p in event.players) <= 440
    assert sum(final.values()) == 440


def test_side_pot_showcase_names_both_pots_before_showdown():
    demo = _side_pot_hand()
    texts = [e.narration for e in demo.events]
    pots_line = [t for t in texts if "Main pot 120" in t and "side pot 100" in t]
    assert pots_line, "the narration should spell out both pots before the showdown"
    assert any(e.highlight for e in demo.events if "Main pot 120" in e.narration)


def test_side_pot_showcase_short_stack_is_all_in_preflop_and_never_acts_again():
    demo = _side_pot_hand()
    actors_after_shove = []
    shoved = False
    for e in demo.events:
        if e.actor == "Pat" and e.action == "ALL_IN":
            shoved = True
            continue
        if shoved and e.actor:
            actors_after_shove.append(e.actor)
    assert shoved and "Pat" not in actors_after_shove


# ---------------------------------------------------------------------------
# build_demo_script / serialize_demo_script
# ---------------------------------------------------------------------------

def test_build_demo_script_returns_all_showcase_hands_in_order():
    hands = build_demo_script()
    assert [h.title for h in hands] == ["The Plus Card", "Rabbit Runner", "Side Pots"]


def test_every_hand_ends_with_a_hand_result_event():
    for hand in build_demo_script():
        assert any(e.kind == "hand_result" for e in hand.events)


def test_build_demo_script_is_deterministic_across_calls():
    """No RNG anywhere in this module -- the whole point is that it's the
    same every time the demo endpoint is hit."""
    first = serialize_demo_script(build_demo_script())
    second = serialize_demo_script(build_demo_script())
    assert first == second


def test_serialize_demo_script_is_json_safe_shape():
    hands = build_demo_script()
    serialized = serialize_demo_script(hands)
    assert len(serialized) == 3
    for hand in serialized:
        assert set(hand.keys()) == {"title", "summary", "events"}
        for event in hand["events"]:
            assert isinstance(event["narration"], str)
            assert isinstance(event["community_cards"], list)
            assert isinstance(event["players"], list)
            for p in event["players"]:
                assert isinstance(p["hole_cards"], list)
                assert all(isinstance(c, str) for c in p["hole_cards"])
