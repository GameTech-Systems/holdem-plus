"""
What happens at a table without anybody pressing a button (api.py, "Keeping
time"): the action clock, the practice opponent, and when the blinds go up.
Nothing here waits: the tests say what time it is.
"""

import asyncio
import random
import time

import pytest

import api
import practice_opponent
from betting_state_machine import ActionType
from orchestrator import Hand
from poker_types import Card
from test_api import TOKENS, client, join, make_guest, make_table, start
from test_multitable import state


class Browser:
    """Stands in for a player's open page."""

    def __init__(self):
        self.received = []

    async def send_json(self, message):
        self.received.append(message)


def seated(names, stack=40, open_pages=True):
    game = make_table(6, stack)
    ids = [make_guest(name) for name in names]
    for pid in ids:
        join(game, pid)
    session = api.TABLES[game]
    pages = {pid: Browser() for pid in ids}
    if open_pages:
        session.connections.update({page: pid for pid, page in pages.items()})
    assert start(game).status_code == 200
    return game, session, pages


def tick(session, after=0.0):
    asyncio.run(api._tick(session, time.time() + after))


def act(game, player, action):
    return client.post(f"/tables/{game}/actions", json={"player_id": player, "action_type": action})


def to_act(game):
    return state(game)["hand"]["current_actor"]


def seconds_left(game):
    view = state(game)
    ends = view["hand"]["turn_ends_at"]
    return None if ends is None else ends - view["server_time"]


def act_quietly(game):
    actor = to_act(game)
    legal = state(game, actor)["hand"]["legal_actions"]
    assert act(game, actor, "CHECK" if "CHECK" in legal else "CALL").status_code == 200


# ---------------------------------------------------------------------------
# The action clock
# ---------------------------------------------------------------------------

def test_a_player_out_of_time_folds_and_is_away_until_they_act():
    game, session, pages = seated(["Ann", "Bo", "Cy"])
    late = to_act(game)
    assert 55 < seconds_left(game) <= api.TURN_SECONDS

    tick(session, 50)
    assert to_act(game) == late, "not yet"

    tick(session, 61)
    view = state(game)
    assert view["away"] == [late]
    assert next(p for p in view["hand"]["players"] if p["player_id"] == late)["folded"]
    assert all(page.received[-1]["away"] == [late] for page in pages.values()), "everybody is told"

    # The others finish the hand; next time the absent player gets less time, and acting brings them back.
    while state(game)["hands_completed"] == 0 or to_act(game) != late:
        act_quietly(game)
    session.last_by_table.clear()  # no showdown to watch first
    session.turns.clear()
    tick(session)
    assert seconds_left(game) <= api.AWAY_TURN_SECONDS
    act_quietly(game)
    assert state(game)["away"] == []


def test_a_free_check_is_taken_instead_of_folding():
    game, session, _ = seated(["Ann", "Bo"])
    act_quietly(game)  # the small blind calls: the big blind may check
    late = to_act(game)
    tick(session, 61)
    view = state(game)
    assert view["away"] == [late]
    assert not any(p["folded"] for p in view["hand"]["players"])
    assert view["hand"]["community_cards"], "the flop is out"


def test_nobody_is_hurried_unless_somebody_is_waiting():
    game, session, pages = seated(["Ann", "Bo"], open_pages=False)
    assert seconds_left(game) is None
    first = to_act(game)
    tick(session, 3600)
    assert to_act(game) == first

    # The player to act is there, the other is not: still no hurry. Once the other opens the page there is.
    session.connections[pages[first]] = first
    tick(session)
    assert seconds_left(game) is None
    other = next(pid for pid in pages if pid != first)
    session.connections[pages[other]] = other
    tick(session)
    assert seconds_left(game) > 55
    assert pages[first].received[-1]["hand"]["turn_ends_at"], "and both screens show it"

    del session.connections[pages[other]]
    tick(session)
    assert seconds_left(game) is None


def test_a_game_everybody_has_left_stands_still():
    game, session, _ = seated(["Ann", "Bo", "Cy"], stack=400)
    for n in range(1, 60):
        tick(session, 200 * n)
    view = state(game)
    assert len(view["away"]) == 2, "the last one left has nobody waiting"
    before = view["hand"]["turn"]
    tick(session, 100_000)
    assert state(game)["hand"]["turn"] == before


def test_a_knocked_out_spectator_hurries_nobody():
    game, session, _ = seated(["Ann", "Bo", "Cy"])
    first = to_act(game)
    others = [pid for pid in session.player_ids if pid != first]
    for pid in others:
        session.tournament.state.players[pid].eliminated = True
    api._set_clocks(session)
    assert session.turns["T1"].ends_at is None


def test_after_a_showdown_there_is_time_to_watch_it():
    game, session, _ = seated(["Ann", "Bo"])
    while state(game)["hands_completed"] == 0:
        act_quietly(game)
    assert seconds_left(game) > api.TURN_SECONDS


def test_connecting_starts_the_clock_for_the_player_everyone_waits_for():
    game, session, pages = seated(["Ann", "Bo"], open_pages=False)
    actor = to_act(game)
    waiting = next(pid for pid in pages if pid != actor)
    session.connections[pages[actor]] = actor
    with client.websocket_connect(f"/ws/tables/{game}?player_id={waiting}&token={TOKENS[waiting]}") as socket:
        assert socket.receive_json()["hand"]["turn_ends_at"]
    assert pages[actor].received[-1]["hand"]["turn_ends_at"]


# ---------------------------------------------------------------------------
# The blinds
# ---------------------------------------------------------------------------

def test_the_state_says_when_the_blinds_go_up():
    game, session, _ = seated(["Ann", "Bo"])
    blinds = state(game)["blinds"]
    assert (blinds["level"], blinds["next_small_blind"], blinds["next_big_blind"]) == (1, 2, 4)
    assert abs(blinds["next_at"] - (session.started_at + 900)) < 1

    session.started_at -= 1000  # the first level is over, but this hand was dealt in it
    assert state(game)["blinds"]["next_big_blind"] == 4
    assert state(game)["blinds"]["next_at"] < time.time()
    while state(game)["hands_completed"] == 0:
        act_quietly(game)
    view = state(game)
    assert view["hand"]["big_blind"] == 4
    assert (view["blinds"]["level"], view["blinds"]["next_big_blind"]) == (2, 6)


def test_the_last_level_has_no_next_one():
    game, session, _ = seated(["Ann", "Bo"], stack=100_000)
    session.started_at -= 900 * 50
    while state(game)["hands_completed"] == 0:
        act_quietly(game)
    assert state(game)["blinds"] == {"level": 12, "next_small_blind": None, "next_big_blind": None, "next_at": None}


# ---------------------------------------------------------------------------
# The practice opponent
# ---------------------------------------------------------------------------

def practice_game():
    game, ann = make_table(2), make_guest("Ann")
    join(game, ann)
    answer = client.post(f"/tables/{game}/practice", json={"player_id": ann})
    assert answer.status_code == 200, answer.text
    return game, ann, answer.json()["player_id"]


def test_someone_alone_can_play_the_practice_opponent():
    game, ann, opponent = practice_game()
    assert start(game).status_code == 200
    session = api.TABLES[game]
    session.connections[Browser()] = ann
    assert state(game)["display_names"][opponent] == practice_opponent.NAME

    rng = random.Random(1)
    for _ in range(400):
        view = state(game, ann)
        if view["status"] == "complete" or view["hands_completed"] >= 12:
            break
        assert sum(view["stacks"].values()) == 80
        if view["hand"]["current_actor"] == ann:
            assert view["hand"]["turn_ends_at"] is None, "the practice opponent waits as long as it takes"
            legal = view["hand"]["legal_actions"]
            act(game, ann, "CHECK" if "CHECK" in legal else rng.choice(["CALL", "CALL", "FOLD"]))
        else:
            assert view["hand"]["turn_ends_at"] is None
            before = view["hand"]["turn"]
            tick(session, 0.5)
            assert state(game)["hand"]["turn"] == before, "it takes a moment"
            tick(session, 10)
            assert opponent not in state(game)["away"]
    assert state(game)["hands_completed"] >= 1


def test_there_is_one_practice_opponent_and_only_before_the_start():
    game, ann, opponent = practice_game()
    again = client.post(f"/tables/{game}/practice", json={"player_id": ann})
    assert again.status_code == 400
    assert start(game).status_code == 200
    assert client.post(f"/tables/{game}/practice", json={"player_id": ann}).status_code == 400

    stranger = make_guest("Bo")
    other = make_table(2)
    assert client.post(f"/tables/{other}/practice", json={"player_id": stranger}).status_code == 403


def test_nobody_can_act_as_the_practice_opponent():
    game, ann, opponent = practice_game()
    start(game)
    for token in ("", "x"):
        body = {"player_id": opponent, "action_type": "FOLD"}
        assert client.post(f"/tables/{game}/actions", json=body, headers={"X-Guest-Token": token}).status_code == 403
        assert client.get(
            f"/tables/{game}/state?player_id={opponent}", headers={"X-Guest-Token": token}).status_code == 403


def cards(text):
    return [Card.parse(c) for c in text.split()]


def decide(hole, board, to_call, *, pot=10, stack=40, seed=0):
    legal = [ActionType.FOLD] + ([ActionType.CALL, ActionType.RAISE] if to_call else [ActionType.CHECK, ActionType.BET])
    return practice_opponent.decide(
        hole=cards(hole), board=cards(board), legal=[*legal, ActionType.ALL_IN], to_call=to_call, current_bet=to_call,
        min_raise=2, pot=pot, committed=0, stack=stack, rng=random.Random(seed),
    )[0]


def test_it_plays_for_reasons():
    nuts = ("Ah Kh Qh", "Jh Th 2c 3d")
    nothing = ("4c 3d 2h", "Ks Qs Js 9s")
    assert all(decide(*nuts, 10, seed=n) != ActionType.FOLD for n in range(20))
    assert all(decide(*nothing, 10, seed=n) == ActionType.FOLD for n in range(20))
    assert {decide(*nuts, 0, seed=n) for n in range(20)} == {ActionType.BET, ActionType.CHECK}
    assert [decide(*nothing, 0, seed=n) for n in range(20)].count(ActionType.CHECK) > 15


@pytest.mark.parametrize("seed", range(4))
def test_every_choice_it_makes_is_legal(seed):
    rng = random.Random(seed)
    kinds = set()
    for _ in range(25):
        stacks = [(pid, rng.choice([2, 3, 9, 40, 200])) for pid in ("a", "b", "c")[:rng.choice([2, 3])]]
        hand = Hand(stacks, button_index=0, small_blind=1, big_blind=2, rng=rng)
        while not hand.is_complete:
            actor = hand.current_actor_id
            action, amount = practice_opponent.choose(hand, actor, rng)
            kinds.add(action)
            hand.apply_action(actor, action, amount)
        assert sum(hand.final_stacks().values()) == sum(s for _, s in stacks)
    assert ActionType.FOLD in kinds and ActionType.CALL in kinds
