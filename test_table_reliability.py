"""What a table promises a player when things go wrong: a press meant for an earlier decision does nothing, a raise is
offered only when somebody can answer it, and Rabbit Runner sells only a card that is still hidden."""

import random

import pytest

import api
from betting_state_machine import ActionType as A
from orchestrator import Hand, OrchestratorError, Tournament
from test_api import client, join, make_guest, make_table, start


def seated(players, stack=40):
    table_id = make_table(max_seats=6, starting_stack=stack)
    guests = [make_guest() for _ in range(players)]
    for guest in guests:
        join(table_id, guest)
    assert start(table_id).status_code == 200
    return table_id, guests


def hand_of(table_id, player_id=None):
    params = {"player_id": player_id} if player_id else {}
    return client.get(f"/tables/{table_id}/state", params=params).json()["hand"]


def act(table_id, player_id, kind, amount=0, **more):
    return client.post(f"/tables/{table_id}/actions",
                       json={"player_id": player_id, "action_type": kind, "amount": amount, **more})


def passive(table_id):
    actor = hand_of(table_id)["current_actor"]
    legal = hand_of(table_id, actor)["legal_actions"]
    assert act(table_id, actor, "CHECK" if "CHECK" in legal else "CALL").status_code == 200


# ---------- an action names the decision it answers ----------

def test_the_second_half_of_a_double_tap_is_refused():
    table_id, _ = seated(2)
    passive(table_id)
    hand = hand_of(table_id)  # the big blind may check; it also acts first on the flop
    big_blind, turn = hand["current_actor"], hand["turn"]
    assert act(table_id, big_blind, "CHECK", turn=turn).status_code == 200
    after = hand_of(table_id)
    assert (after["current_actor"], len(after["community_cards"])) == (big_blind, 3)
    assert after["turn"] != turn
    again = act(table_id, big_blind, "CHECK", turn=turn)
    assert again.status_code == 400 and "moved on" in again.json()["detail"]
    assert hand_of(table_id) == after


def test_a_fold_does_not_carry_over_to_the_next_hand():
    table_id, _ = seated(2)
    passive(table_id)
    passive(table_id)
    hand = hand_of(table_id)
    folder, turn = hand["current_actor"], hand["turn"]
    assert act(table_id, folder, "FOLD", turn=turn).status_code == 200
    assert hand_of(table_id)["current_actor"] == folder  # first to act in the hand after it
    assert act(table_id, folder, "FOLD", turn=turn).status_code == 400
    assert client.get(f"/tables/{table_id}/state").json()["hands_completed"] == 1


def test_the_same_over_a_websocket_and_without_a_turn_an_action_counts():
    table_id, _ = seated(2)
    hand = hand_of(table_id)
    with client.websocket_connect(f"/ws/tables/{table_id}?player_id={hand['current_actor']}") as ws:
        ws.receive_json()
        ws.send_json({"type": "action", "action_type": "CALL", "turn": "0-0"})
        assert "moved on" in ws.receive_json()["message"]
        ws.send_json({"type": "action", "action_type": "CALL"})
        assert ws.receive_json()["hand"]["turn"] != hand["turn"]


# ---------- nobody left to answer a raise ----------

def test_no_raise_against_a_player_who_is_all_in():
    hand = Hand([("short", 10), ("deep", 50)], 0, 1, 2, rng=random.Random(1))
    hand.apply_action("short", A.ALL_IN)
    assert hand.legal_actions("deep") == [A.FOLD, A.CALL]
    hand.apply_action("deep", A.CALL)
    assert hand.is_complete and sum(hand.final_stacks().values()) == 60


def test_a_third_player_with_chips_keeps_the_raise_open():
    hand = Hand([("a", 10), ("b", 50), ("c", 50)], 0, 1, 2, rng=random.Random(1))
    hand.apply_action("a", A.ALL_IN)
    assert A.RAISE in hand.legal_actions("b")
    hand.apply_action("b", A.FOLD)
    assert hand.legal_actions("c") == [A.FOLD, A.CALL]


def test_a_call_that_takes_every_chip_is_still_an_all_in():
    hand = Hand([("deep", 50), ("short", 10)], 0, 1, 2, rng=random.Random(1))
    hand.apply_action("deep", A.ALL_IN)
    assert hand.legal_actions("short") == [A.FOLD, A.CALL, A.ALL_IN]


# ---------- Rabbit Runner ----------

def to_the_turn(table_id):
    while len(hand_of(table_id)["community_cards"]) < 4:
        passive(table_id)


def fold(table_id):
    folder = hand_of(table_id)["current_actor"]
    assert act(table_id, folder, "FOLD").status_code == 200
    return folder


def last_hand(table_id, player_id):
    return client.get(f"/tables/{table_id}/state", params={"player_id": player_id}).json()["last_hand"]


def test_the_river_is_not_sold_once_the_others_have_turned_it_up():
    table_id, _ = seated(3)
    to_the_turn(table_id)
    folder = fold(table_id)
    while client.get(f"/tables/{table_id}/state").json()["hands_completed"] == 0:
        passive(table_id)
    last = last_hand(table_id, folder)
    assert len(last["community_cards"]) == 5 and folder in last["folded_players"]
    assert last["rabbit_hunt_eligible"] is False
    refused = client.post(f"/tables/{table_id}/rabbit-hunt", json={"player_id": folder})
    assert refused.status_code == 400
    with pytest.raises(OrchestratorError, match="not eligible"):
        api.TABLES[table_id].last_completed_hand.rabbit_hunt(folder)


def test_every_buyer_is_recorded_and_only_they_see_the_card():
    table_id, guests = seated(3)
    to_the_turn(table_id)
    folders = [fold(table_id), fold(table_id)]
    [winner] = set(guests) - set(folders)
    assert last_hand(table_id, folders[0])["rabbit_hunt_cost"] == 1
    river = {}
    for folder in folders:
        bought = client.post(f"/tables/{table_id}/rabbit-hunt", json={"player_id": folder})
        assert bought.status_code == 200
        river[folder] = bought.json()["river"]
        assert last_hand(table_id, folder)["rabbit_hunt"] == {"river": river[folder][0], "cost": 1}
    assert last_hand(table_id, winner)["rabbit_hunt"] is None
    for viewer in guests:
        hand = client.get(f"/tables/{table_id}/hands", params={"player_id": viewer}).json()["hands"][0]
        assert {b["player_id"]: b["river"] for b in hand["rabbit_hunts"]} == {
            f: river[f] if f == viewer else None for f in folders}


# ---------- the button and the blinds ----------

def test_the_state_says_who_has_the_button_and_the_blinds():
    table_id, guests = seated(3)
    hand = hand_of(table_id)
    order = [p["player_id"] for p in hand["players"]]
    assert [hand["button"], hand["small_blind_player"], hand["big_blind_player"]] == order
    two, _ = seated(2)
    hand = hand_of(two)
    assert hand["button"] == hand["small_blind_player"] != hand["big_blind_player"]


def test_a_dead_button_and_a_dead_small_blind_belong_to_nobody():
    hand = Hand([("a", 40), ("b", 40), ("c", 40)], 2, 1, 2, rng=random.Random(1), blinds=(None, 0), dead_button=True)
    assert (hand.button_id, hand.small_blind_id, hand.big_blind_id) == (None, None, "a")


def test_the_big_blind_moves_one_seat_a_hand_and_the_marks_agree_with_the_chips():
    rng = random.Random(3)
    dead = 0
    for _ in range(12):
        t = Tournament.create(["a", "b", "c", "d", "e"], 12, 5, rng=rng)
        while not t.is_complete():
            hand = t.start_hand("T1")
            posted = {p.player_id: hand.starting_stacks[p.player_id] - p.stack for p in hand.player_states}
            if not hand.is_complete:
                assert posted.pop(hand.big_blind_id) in (2, hand.starting_stacks[hand.big_blind_id])
                if hand.small_blind_id is not None:
                    assert posted.pop(hand.small_blind_id) == 1
                assert set(posted.values()) <= {0}
            dead += hand.button_id is None
            while not hand.is_complete:
                actor = hand.current_actor_id
                legal = hand.legal_actions(actor)
                hand.apply_action(actor, A.ALL_IN if A.ALL_IN in legal and rng.random() < 0.4 else
                                  A.CHECK if A.CHECK in legal else rng.choice([A.CALL, A.FOLD]))
            t.complete_hand("T1")
    assert dead, "no dead button in twelve games"
