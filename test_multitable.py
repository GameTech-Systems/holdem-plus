"""
Several tables in one game, through the public API (ledger step S16).
"""

import random

import pytest

import api
from orchestrator import OrchestratorError, Tournament
from test_api import TOKENS, client, join, make_guest, make_table, start


def make_multi_game(players: int, table_size: int, starting_stack: int = 40):
    """A started game of `players` guests at tables of `table_size`."""
    resp = client.post("/tables", json={
        "max_seats": players, "table_size": table_size, "starting_stack": starting_stack,
    })
    assert resp.status_code == 200, resp.text
    game = resp.json()["table_id"]
    ids = [make_guest(f"p{i}") for i in range(players)]
    for pid in ids:
        join(game, pid)
    assert start(game).status_code == 200
    return game, ids


def state(game: str, player=None, table=None) -> dict:
    params = {}
    if player:
        params["player_id"] = player
    if table:
        params["table"] = table
    resp = client.get(f"/tables/{game}/state", params=params)
    assert resp.status_code == 200, resp.text
    return resp.json()


def play_one_action(game: str, rng: random.Random, table=None) -> str:
    """One legal action by whoever is to act at a table (a random one if not
    named), chosen and sent the way a client would. Returns the table."""
    tables = [t for t in state(game)["tables"] if t["hand_in_progress"]]
    table = table or rng.choice(tables)["table"]
    actor = state(game, table=table)["hand"]["current_actor"]
    view = state(game, actor)
    assert view["your_table"] == view["viewing_table"] == table
    assert view["hand"]["current_actor"] == actor
    legal = view["hand"]["legal_actions"]
    kind = rng.choices(legal, [{"ALL_IN": 2, "FOLD": 2}.get(a, 4) for a in legal])[0]
    amount = 0
    if kind in ("BET", "RAISE"):
        amount = view["hand"]["current_bet"] + rng.randint(1, 3) * view["hand"]["big_blind"]
    resp = client.post(f"/tables/{game}/actions",
                       json={"player_id": actor, "action_type": kind, "amount": amount})
    if resp.status_code == 400:  # a bet or raise below the minimum, or above the stack
        fallback = "CHECK" if "CHECK" in legal else "CALL"
        resp = client.post(f"/tables/{game}/actions", json={"player_id": actor, "action_type": fallback})
    assert resp.status_code == 200, resp.text
    return table


def check_invariants(game: str, players: int, starting_stack: int) -> None:
    session = api.TABLES[game]
    t = session.tournament
    assert sum(t.stacks.values()) == players * starting_stack - fees(session)
    view = state(game)
    seated = [p for table in view["tables"] for p in table["players"]]
    out = [pid for pid, p in t.state.players.items() if p.eliminated]
    assert sorted(seated + out) == sorted(session.player_ids)
    for table in view["tables"]:
        assert len(table["players"]) <= session.table_size
    in_hands = [p.player_id for h in t.hands_by_table.values() for p in h.player_states]
    assert len(in_hands) == len(set(in_hands)), "a player is in two hands at once"
    for pid, stack in t.stacks.items():
        assert stack >= 0
        assert t.state.players[pid].eliminated or stack > 0 or pid in in_hands


def fees(session) -> int:
    """Chips paid for Rabbit Runner, which leave play."""
    return sum(h["cost"] for e in session.hand_history for h in e.rabbit_hunts)


def maybe_rabbit_hunt(game: str, rng: random.Random) -> int:
    bought = 0
    for pid in api.TABLES[game].player_ids:
        last = state(game, pid)["last_hand"]
        if last and last["rabbit_hunt_eligible"] and rng.random() < 0.5:
            resp = client.post(f"/tables/{game}/rabbit-hunt", json={"player_id": pid})
            assert resp.status_code in (200, 400), resp.text
            bought += resp.status_code == 200
    return bought


def play_to_the_end(game: str, players: int, starting_stack: int, rng: random.Random) -> int:
    moves = 0
    hunts = 0
    while state(game)["status"] != "complete":
        play_one_action(game, rng)
        moves += 1
        if moves % 5 == 0:
            hunts += maybe_rabbit_hunt(game, rng)
        if moves % 10 == 0:
            check_invariants(game, players, starting_stack)
        assert moves < 4000, "the tournament is not finishing"
    check_invariants(game, players, starting_stack)
    return hunts


# ---------------------------------------------------------------------------
# Creating
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("body,fragment", [
    ({"max_seats": 11}, "set table_size"),
    ({"max_seats": 31, "table_size": 10}, "at most 30"),
    ({"max_seats": 12, "table_size": 11}, "between 2 and 10"),
    ({"max_seats": 12, "table_size": 1}, "between 2 and 10"),
    ({"max_seats": 3, "table_size": 2}, "at least 3"),
])
def test_create_refuses_impossible_table_sizes(body, fragment):
    resp = client.post("/tables", json=body)
    assert resp.status_code == 400
    assert fragment in resp.json()["detail"]


def test_one_table_is_still_the_default():
    resp = client.post("/tables", json={"max_seats": 6})
    assert resp.json()["table_size"] == 6
    game, ids = make_multi_game(2, 2)
    view = state(game, ids[0])
    assert [t["table"] for t in view["tables"]] == ["T1"]
    assert view["viewing_table"] == view["your_table"] == "T1"


def test_players_are_spread_over_as_few_tables_as_possible():
    game, ids = make_multi_game(7, 3)
    view = state(game)
    assert sorted(len(t["players"]) for t in view["tables"]) == [2, 2, 3]
    assert all(t["hand_in_progress"] for t in view["tables"])
    numbers = [state(game, table=t["table"])["hand"]["hand_number"] for t in view["tables"]]
    assert sorted(numbers) == [1, 2, 3]


# ---------------------------------------------------------------------------
# Who sees what, and who can act where
# ---------------------------------------------------------------------------

def test_each_player_is_shown_their_own_table_and_nobody_elses_cards():
    game, ids = make_multi_game(6, 3)
    for pid in ids:
        view = state(game, pid)
        here = {p["player_id"] for p in view["hand"]["players"]}
        assert pid in here and len(here) == 3
        assert view["viewing_table"] == view["your_table"]
        for p in view["hand"]["players"]:
            assert (p["hole_cards"] is not None) == (p["player_id"] == pid)
        # Looking at the other table shows no cards at all, and no actions.
        other = next(t["table"] for t in view["tables"] if t["table"] != view["your_table"])
        away = state(game, pid, table=other)
        assert away["viewing_table"] == other and away["your_table"] == view["your_table"]
        assert all(p["hole_cards"] is None for p in away["hand"]["players"])
        assert away["hand"]["legal_actions"] == []


def test_spectator_can_choose_a_table_and_a_wrong_name_falls_back():
    game, _ = make_multi_game(6, 3)
    assert state(game)["viewing_table"] == "T1"
    assert state(game, table="T2")["viewing_table"] == "T2"
    assert state(game, table="T9")["viewing_table"] == "T1"


def test_action_goes_to_the_actors_table_only():
    game, _ = make_multi_game(6, 3)
    before = state(game, table="T2")["hand"]
    play_one_action(game, random.Random(1), table="T1")
    assert state(game, table="T2")["hand"] == before
    # A player at T1 cannot act in T2's turn order: their own hand refuses them.
    waiting = next(p["player_id"] for p in state(game, table="T1")["hand"]["players"]
                   if p["player_id"] != state(game, table="T1")["hand"]["current_actor"])
    resp = client.post(f"/tables/{game}/actions", json={"player_id": waiting, "action_type": "FOLD"})
    assert resp.status_code == 400
    assert state(game, table="T2")["hand"] == before


def test_hand_history_can_be_narrowed_to_one_table():
    game, _ = make_multi_game(6, 3)
    rng = random.Random(3)
    while len({h["table"] for h in client.get(f"/tables/{game}/hands").json()["hands"]}) < 2:
        play_one_action(game, rng)
    everything = client.get(f"/tables/{game}/hands?limit=500").json()
    t2 = client.get(f"/tables/{game}/hands?limit=500&table=T2").json()
    assert t2["hands"] == [h for h in everything["hands"] if h["table"] == "T2"]
    assert t2["hands_retained"] == len(t2["hands"]) < everything["hands_retained"]
    numbers = [h["hand_number"] for h in everything["hands"]]
    assert len(numbers) == len(set(numbers))


def test_socket_is_not_redrawn_by_play_at_another_table():
    game, ids = make_multi_game(6, 3)
    mine = state(game, table="T2")["hand"]["players"][0]["player_id"]
    with client.websocket_connect(f"/ws/tables/{game}?player_id={mine}") as ws:
        first = ws.receive_json()
        assert first["viewing_table"] == "T2"
        play_one_action(game, random.Random(1), table="T1")  # does not end T1's hand
        play_one_action(game, random.Random(1), table="T2")
        pushed = ws.receive_json()
        # The first push after connecting is for T2's action, not T1's.
        assert pushed["hand"] != first["hand"]


# ---------------------------------------------------------------------------
# Whole tournaments
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("players,table_size,stack,seed", [
    (4, 3, 20, 1), (7, 3, 20, 2), (8, 4, 40, 3), (10, 3, 10, 4), (11, 5, 20, 5), (13, 4, 12, 6),
])
def test_a_multi_table_tournament_plays_to_one_winner(players, table_size, stack, seed):
    api_clock = api.time.time
    now = [api_clock()]

    def fast_clock():  # minutes pass between requests, so the blinds go up
        now[0] += 2
        return now[0]

    api.time.time = fast_clock
    try:
        rng = random.Random(seed)
        game, ids = make_multi_game(players, table_size, stack)
        api.TABLES[game].tournament.rng = random.Random(seed)
        play_to_the_end(game, players, stack, rng)
    finally:
        api.time.time = api_clock
    view = state(game)
    assert view["status"] == "complete"
    assert len(view["tables"]) == 1
    assert sorted(view["places"].values()) == list(range(1, players + 1))
    winner = next(pid for pid, place in view["places"].items() if place == 1)
    # Everyone, wherever they finished, is shown the deciding hand.
    finals = {state(game, pid)["last_hand"]["hand_number"] for pid in ids}
    assert finals == {view["last_hand"]["hand_number"]}
    assert view["last_hand"]["payouts"].get(winner, 0) > 0


def test_a_moved_player_keeps_their_own_last_hand_until_a_newer_one():
    rng = random.Random(11)
    checked = 0
    for attempt in range(40):
        game, ids = make_multi_game(5, 3, 10)
        api.TABLES[game].tournament.rng = random.Random(attempt)
        while state(game)["status"] != "complete":
            before = {pid: p.table_id for pid, p in api.TABLES[game].tournament.state.players.items()}
            done = api.TABLES[game].hands_completed
            play_one_action(game, rng)
            session = api.TABLES[game]
            if session.hands_completed == done or session.status == "complete":
                continue
            for pid, seat in session.tournament.state.players.items():
                if seat.eliminated or seat.table_id == before[pid]:
                    continue
                view = state(game, pid)
                assert view["viewing_table"] == view["your_table"] == seat.table_id
                own = session.last_by_player[pid]
                here = session.last_by_table.get(seat.table_id)
                newer = own if here is None or own.seq > here.seq else here
                assert view["last_hand"]["hand_number"] == newer.number
                checked += 1
        if checked >= 5:
            return
    pytest.fail(f"only {checked} moves seen")


def test_hands_per_hour_is_the_speed_of_one_table():
    from analytics import AnalyticsLog, HandRecord

    def record(table, at):
        return HandRecord(1, 2, at, 3, 2, 5, False, (), table)

    one = AnalyticsLog(records=[record("T1", 0), record("T1", 60)])
    two = AnalyticsLog(records=[record("T1", 0), record("T2", 0), record("T1", 60), record("T2", 60)])
    assert one.hands_per_hour() == two.hands_per_hour() == 60


def test_rabbit_runner_cannot_take_a_waiting_players_last_chip():
    """Between hands (or waiting at a second table) a fee must leave a chip."""
    rng = random.Random(0)
    t = Tournament.create(["a", "b", "c"], 40, 3, rng=rng)
    hand = t.start_hand("T1")
    from betting_state_machine import ActionType, Street
    folder = None
    while not hand.is_complete:
        actor = hand.current_actor_id
        if hand.flow.street == Street.TURN_BETTING:
            if ActionType.CHECK in hand.legal_actions(actor):
                hand.apply_action(actor, ActionType.BET, 2)
                continue
            folder = folder or actor
            hand.apply_action(actor, ActionType.FOLD)  # everyone, so that the river stays face down
            continue
        legal = hand.legal_actions(actor)
        hand.apply_action(actor, ActionType.CHECK if ActionType.CHECK in legal else ActionType.CALL)
    t.complete_hand("T1")
    t.stacks[folder] = 1
    with pytest.raises(OrchestratorError, match="last chip"):
        t.rabbit_hunt(hand, folder)
    assert t.stacks[folder] == 1 and folder not in hand.rabbit_hunts
