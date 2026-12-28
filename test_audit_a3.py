"""
Regression tests for audit round A3 (docs/AUDIT_2026-12_A3.md), fixed in round A4. The numbers in the
section headings are that record's findings.
"""

import random

import pytest
from fastapi.testclient import TestClient

import api
import demo_limits
import tournament_balancing as tb
from betting_state_machine import Action, ActionType as A, BettingRound, PlayerState, Street
from orchestrator import Hand, OrchestratorError, Tournament, default_bot_action
from test_api import client, join, make_guest, make_table, start


def state(table_id, player_id=None):
    return client.get(f"/tables/{table_id}/state", params={"player_id": player_id} if player_id else {}).json()


def act(table_id, kind, amount=0):
    actor = state(table_id)["hand"]["current_actor"]
    resp = client.post(f"/tables/{table_id}/actions",
                       json={"player_id": actor, "action_type": kind, "amount": amount})
    assert resp.status_code == 200, resp.text
    return actor


def seated(players=2, seats=6, stack=100, started=True):
    table_id = make_table(max_seats=seats, starting_stack=stack)
    guests = [make_guest() for _ in range(players)]
    for g in guests:
        join(table_id, g)
    if started:
        assert start(table_id).status_code == 200
    return table_id, guests


def passive(table_id):
    actor = state(table_id)["hand"]["current_actor"]
    legal = state(table_id, actor)["hand"]["legal_actions"]
    act(table_id, "CHECK" if "CHECK" in legal else "CALL")


def to_board(table_id, cards):
    while len(state(table_id)["hand"]["community_cards"]) < cards:
        passive(table_id)


# ---------------------------------------------------------------------------
# 1 and 2: a hand that is over as it is dealt
# ---------------------------------------------------------------------------

def _late_heads_up_spot():
    """b has 1 chip behind its big blind. a calls and b folds, so b posts that chip as the next small blind,
    which puts b all in with nobody left to decide anything."""
    table_id, guests = seated(seats=2, stack=40)
    a = state(table_id)["hand"]["current_actor"]
    b = next(g for g in guests if g != a)
    hand = api._current_hand(api.TABLES[table_id])
    hand._player(a).stack, hand._player(b).stack = 76, 1
    act(table_id, "CALL")
    return table_id, a, b


def _assert_not_frozen(table_id):
    s = state(table_id)
    assert s["hands_completed"] >= 2
    assert s["status"] == "complete" or s["hand"]["current_actor"] is not None
    assert sum(s["stacks"].values()) == 80
    numbers = [h["hand_number"] for h in client.get(f"/tables/{table_id}/hands").json()["hands"]]
    assert numbers == list(range(s["hands_completed"], 0, -1))


def test_a_blind_all_in_is_settled_and_the_next_hand_dealt_over_rest():
    table_id, _a, _b = _late_heads_up_spot()
    act(table_id, "FOLD")
    _assert_not_frozen(table_id)


def test_a_blind_all_in_is_settled_and_the_next_hand_dealt_over_websocket():
    table_id, _a, b = _late_heads_up_spot()
    with client.websocket_connect(f"/ws/tables/{table_id}?player_id={b}") as ws:
        ws.receive_json()
        ws.send_json({"type": "action", "action_type": "FOLD"})
        assert ws.receive_json()["type"] == "state"
    _assert_not_frozen(table_id)


@pytest.mark.parametrize("stack", [10, 40])
def test_short_stacked_three_handed_tables_never_freeze(stack):
    for _ in range(25):
        s = api.TableSession("x", 3, stack, ["a", "b", "c"], "in_progress")
        s.tournament = Tournament.create(s.player_ids, stack, 3, rng=random.Random(stack))
        api._advance_table(s)
        for _ in range(3000):
            if s.status == "complete":
                break
            hand = api._current_hand(s)
            assert hand.current_actor_id is not None
            move = default_bot_action(hand, hand.current_actor_id)
            hand.apply_action(move.player_id, move.action_type, move.amount)
            api._advance_table(s)
        assert sum(s.tournament.stacks.values()) == 3 * stack


# ---------------------------------------------------------------------------
# 3: the Rabbit Runner fee stays paid
# ---------------------------------------------------------------------------

def _turn_fold(stack=100):
    table_id, guests = seated(3, stack=stack)
    to_board(table_id, 4)
    act(table_id, "BET", 2)
    folder = act(table_id, "FOLD")
    act(table_id, "FOLD")
    return table_id, folder


def _buy(table_id, player_id):
    return client.post(f"/tables/{table_id}/rabbit-hunt", json={"player_id": player_id})


def test_rabbit_runner_fee_is_still_paid_after_the_next_hand():
    table_id, folder = _turn_fold()
    assert _buy(table_id, folder).json()["cost"] == 1
    done = state(table_id)["hands_completed"]
    while state(table_id)["hands_completed"] == done:
        act(table_id, "FOLD")
    assert sum(state(table_id)["stacks"].values()) == 299


def test_rabbit_runner_never_takes_the_last_chip_from_a_hand_in_progress():
    table_id, folder = _turn_fold()
    hand = api._current_hand(api.TABLES[table_id])
    hand._player(folder).stack = 1
    resp = _buy(table_id, folder)
    assert resp.status_code == 400 and "last chip" in resp.json()["detail"]
    assert hand._player(folder).stack == 1
    assert state(table_id)["last_hand"]["hand_number"] == 1


# ---------------------------------------------------------------------------
# 4: nobody is moved off a table that is mid-hand
# ---------------------------------------------------------------------------

def test_independent_tables_neither_create_nor_lose_chips():
    for seed in range(40):
        rnd = random.Random(seed)
        t = Tournament.create([f"p{i}" for i in range(8)], 100, 4, rng=random.Random(seed))
        for _ in range(3000):
            if t.is_complete():
                break
            for tid in t.active_table_ids():
                if tid not in t.hands_by_table:
                    t.start_hand(tid)
            playing = [p.player_id for h in t.hands_by_table.values() for p in h.player_states]
            assert len(playing) == len(set(playing)), f"seed {seed}: someone is dealt in twice"
            tid = rnd.choice(list(t.hands_by_table))
            hand = t.hands_by_table[tid]
            while not hand.is_complete:
                pid, legal = hand.current_actor_id, hand.legal_actions(hand.current_actor_id)
                hand.apply_action(pid, A.ALL_IN if A.ALL_IN in legal and rnd.random() < .4 else
                                  A.CHECK if A.CHECK in legal else A.CALL if A.CALL in legal else A.FOLD)
                if rnd.random() < .5:
                    break   # the other table gets a turn
            if hand.is_complete:
                t.complete_hand(tid)
        assert t.is_complete(), f"seed {seed}: the tournament never finished"
        assert sum(t.stacks.values()) == 800, f"seed {seed}"


def test_rebalance_waits_for_a_busy_table():
    t = tb.create_tournament([f"p{i}" for i in range(8)], 4, rng=random.Random(0))
    for pid in [p for p, info in t.players.items() if info.table_id == "T2"][:3]:
        tb.eliminate_player(t, pid, rebalance_after=False)
    before = t.tables["T1"].occupied_seats()
    tb.rebalance(t, rng=random.Random(0), busy={"T1"})
    assert t.tables["T1"].occupied_seats() == before
    tb.rebalance(t, rng=random.Random(0))
    assert sorted(table.player_count() for table in t.tables.values()) == [2, 3]


# ---------------------------------------------------------------------------
# 5, 6, 17 and the betting rules that had no test (18)
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("kind", [A.ALL_IN, A.BET])
def test_a_short_opening_all_in_does_not_reopen_the_betting_however_it_is_sent(kind):
    players = [PlayerState("p0", 1000), PlayerState("p1", 1000), PlayerState("p2", 5)]
    r = BettingRound(Street.FLOP_BETTING, players, ["p0", "p1", "p2"], big_blind=10)
    r.apply_action(Action("p0", A.CHECK))
    r.apply_action(Action("p1", A.CHECK))
    r.apply_action(Action("p2", kind, 5))
    assert r.legal_actions("p0") == [A.FOLD, A.CALL]


def test_a_short_big_blind_does_not_lower_the_price():
    hand = Hand([("btn", 1000), ("sb", 1000), ("bb", 3), ("utg", 1000)], 0, 5, 10, rng=random.Random(1))
    assert hand.flow.current_round.current_bet == 10
    with pytest.raises(Exception):
        hand.apply_action("utg", A.RAISE, 15)
    hand.apply_action("utg", A.CALL)
    assert hand._player("utg").committed_total == 10
    hand.apply_action("btn", A.FOLD)
    hand.apply_action("sb", A.CALL)
    assert hand._player("sb").committed_total == 10


def test_heads_up_nobody_is_asked_to_match_more_than_a_short_big_blind_put_in():
    hand = Hand([("btn", 1000), ("bb", 3)], 0, 5, 10, rng=random.Random(1))
    assert hand.is_complete and hand.result.refund == ("btn", 2)


def test_a_raise_beyond_the_stack_counts_only_the_chips_that_went_in():
    players = [PlayerState("p0", 1000), PlayerState("p1", 1000), PlayerState("p2", 130)]
    r = BettingRound(Street.FLOP_BETTING, players, ["p0", "p1", "p2"], big_blind=10)
    r.apply_action(Action("p0", A.BET, 100))
    r.apply_action(Action("p1", A.CALL))
    r.apply_action(Action("p2", A.RAISE, 10**9))
    assert (r.current_bet, r.min_raise) == (130, 100)
    assert r.legal_actions("p0") == [A.FOLD, A.CALL]


def test_folded_players_get_no_plus_card_and_their_cards_stay_hidden():
    table_id, _ = seated(3)
    folder = act(table_id, "FOLD")
    to_board(table_id, 3)
    hand = api._current_hand(api.TABLES[table_id])
    assert len(hand._player(folder).hole_cards) == 2
    for viewer in [None, *[p.player_id for p in hand.player_states if p.player_id != folder]]:
        view = next(p for p in state(table_id, viewer)["hand"]["players"] if p["player_id"] == folder)
        assert view["hole_cards"] is None


# ---------------------------------------------------------------------------
# 13 and 14: dead button, and places for players busting together
# ---------------------------------------------------------------------------

def _blinds(tournament, table_id="T1"):
    hand = tournament.start_hand(table_id)
    names = [p.player_id for p in hand.player_states]
    return hand, names, None if hand._sb_idx is None else names[hand._sb_idx], names[hand._bb_idx]


def _fold_round(tournament, hand, busts=()):
    while not hand.is_complete:
        hand.apply_action(hand.current_actor_id, A.FOLD)
    for pid in busts:
        hand.result.final_stacks[pid] = 0   # stands in for losing an all in
    tournament.complete_hand("T1")


def _table_order(players, seed=0):
    """A tournament and its players in seat order, starting from the first hand's button."""
    t = Tournament.create([f"p{i}" for i in range(players)], 100, players, rng=random.Random(seed))
    seats = t.state.tables["T1"].occupied_seats()
    return t, [seats[s] for s in sorted(seats)]


def test_the_big_blind_is_never_paid_twice_running_when_three_become_two():
    t, (button, sb, bb) = _table_order(3)
    hand, *_ = _blinds(t)
    _fold_round(t, hand, busts=[button])
    _hand, names, sb2, bb2 = _blinds(t)
    assert (sb2, bb2) == (bb, sb)


def test_dead_small_blind_when_that_player_busts():
    t, (button, sb, bb, fourth, fifth) = _table_order(5)
    hand, *_ = _blinds(t)
    _fold_round(t, hand, busts=[bb])          # last hand's big blind would be this hand's small blind
    hand, names, sb2, bb2 = _blinds(t)
    assert sb2 is None and bb2 == fourth      # nobody skips the big blind
    assert names[hand.button_index] == sb     # the button still moves one seat
    assert sum(p.committed_total for p in hand.player_states) == hand.big_blind


def test_dead_button_keeps_the_action_order():
    t, (button, sb, bb, fourth, fifth) = _table_order(5)
    hand, *_ = _blinds(t)
    _fold_round(t, hand, busts=[sb])          # last hand's small blind would get the button
    hand, names, sb2, bb2 = _blinds(t)
    assert (sb2, bb2) == (bb, fourth)
    # The button is the empty seat, so the first to act after the flop is the small blind.
    assert names[(hand.button_index + 1) % len(names)] == bb
    _fold_round(t, hand)
    hand, names, sb3, bb3 = _blinds(t)
    assert (sb3, bb3) == (fourth, fifth) and names[hand.button_index] == bb


def test_the_bigger_starting_stack_places_higher_when_two_bust_together():
    t, _ = _table_order(4)
    t.stacks.update({"p0": 90, "p1": 10, "p2": 200, "p3": 100})
    hand = t.start_hand("T1")
    while not hand.is_complete:
        hand.apply_action(hand.current_actor_id, A.FOLD)
    hand.result.final_stacks.update({"p0": 0, "p1": 0})
    t.complete_hand("T1")
    assert t.state.players["p0"].finish_position < t.state.players["p1"].finish_position


# ---------------------------------------------------------------------------
# 15: Rabbit Runner only after a turn fold
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("board", [3, 5])
def test_rabbit_runner_is_not_offered_after_a_flop_or_river_fold(board):
    table_id, _ = seated(3)
    to_board(table_id, board)
    act(table_id, "BET", 2)
    folder = act(table_id, "FOLD")
    act(table_id, "FOLD")
    assert state(table_id, folder)["last_hand"]["rabbit_hunt_eligible"] is False
    assert _buy(table_id, folder).status_code == 400
    with pytest.raises(OrchestratorError):
        api.TABLES[table_id].last_completed_hand.rabbit_hunt(folder)


# ---------------------------------------------------------------------------
# 7: one visitor cannot hold every table
# ---------------------------------------------------------------------------

def test_a_visitor_at_their_table_cap_replaces_their_own_oldest_table(monkeypatch):
    monkeypatch.setattr(api.RATE_LIMITER, "enabled", True)
    api.RATE_LIMITER.reset()
    mine = {"CF-Connecting-IP": "203.0.113.50"}
    other = client.post("/tables", json={}, headers={"CF-Connecting-IP": "203.0.113.51"}).json()["table_id"]
    made = [client.post("/tables", json={}, headers=mine).json()["table_id"]
            for _ in range(demo_limits.MAX_TABLES_PER_CLIENT + 1)]
    assert made[0] not in api.TABLES and set(made[1:]) <= set(api.TABLES) and other in api.TABLES
    # Tables somebody is connected to are never replaced.
    for tid in made[1:]:
        api.TABLES[tid].connections[object()] = None
    try:
        assert client.post("/tables", json={}, headers=mine).status_code == 429
    finally:
        for tid in made[1:]:
            del api.TABLES[tid]


def test_the_real_client_address_beats_a_header_the_caller_can_set():
    headers = {"cf-connecting-ip": "198.51.100.1", "x-forwarded-for": "203.0.113.9"}
    assert demo_limits.client_key(headers, "10.0.0.1") == "198.51.100.1"


# ---------------------------------------------------------------------------
# 9 and 12: WebSocket messages and seats
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("send", [
    lambda ws: ws.send_text("hello"),
    lambda ws: ws.send_bytes(b"\x00\x01"),
    lambda ws: ws.send_json({"type": "action", "action_type": []}),
    lambda ws: ws.send_text('{"type":"action","action_type":"CALL","amount":Infinity}'),
    lambda ws: ws.send_text('{"type":"action","action_type":"CALL","amount":1e999}'),
    lambda ws: ws.send_text("[" * 4000),
    lambda ws: ws.send_text(" " * 100_000),
], ids=["not json", "binary", "list action", "Infinity", "1e999", "deeply nested", "too long"])
def test_a_bad_websocket_message_gets_an_error_and_the_socket_stays_open(send):
    table_id, _ = seated()
    actor = state(table_id)["hand"]["current_actor"]
    with client.websocket_connect(f"/ws/tables/{table_id}?player_id={actor}") as ws:
        ws.receive_json()
        send(ws)
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "action", "action_type": "CALL"})
        assert ws.receive_json()["type"] == "state"


def test_spectators_cannot_lock_out_players_and_errors_go_only_to_the_sender():
    table_id, guests = seated()
    url = f"/ws/tables/{table_id}"
    watchers = [client.websocket_connect(url) for _ in range(demo_limits.MAX_SPECTATOR_SOCKETS)]
    opened = [w.__enter__() for w in watchers]
    try:
        for ws in opened:
            ws.receive_json()
        with client.websocket_connect(url) as one_too_many:
            assert "viewers" in one_too_many.receive_json()["message"]
        with client.websocket_connect(f"{url}?player_id={guests[0]}") as player:
            assert player.receive_json()["type"] == "state"

        def error_for(ws):
            """The next error. A state may come first: a player who connects can start the clock of another."""
            message = ws.receive_json()
            return message if message["type"] == "error" else ws.receive_json()

        opened[0].send_json({"type": "junk"})
        assert error_for(opened[0])["type"] == "error"
        opened[1].send_json({"type": "junk"})
        assert error_for(opened[1])["type"] == "error"
        # opened[0] got nothing from opened[1]'s mistake: its next message answers its own.
        opened[0].send_text("x")
        assert "JSON" in opened[0].receive_json()["message"]
    finally:
        for w in watchers:
            w.__exit__(None, None, None)


def test_websocket_messages_are_rate_limited(monkeypatch):
    table_id, _ = seated()
    monkeypatch.setattr(api.RATE_LIMITER, "enabled", True)
    api.RATE_LIMITER.reset()
    allowed, _window = demo_limits.RATE_LIMITS["action"]
    with client.websocket_connect(f"/ws/tables/{table_id}") as ws:
        ws.receive_json()
        replies = []
        for _ in range(allowed + 1):
            ws.send_json({"type": "junk"})
            replies.append(ws.receive_json()["message"])
    assert "Too many" not in replies[-2] and "Too many" in replies[-1]
    api.RATE_LIMITER.reset()


# ---------------------------------------------------------------------------
# 10: starting and voting need a seat
# ---------------------------------------------------------------------------

def test_only_a_seated_player_can_start_the_table():
    table_id, guests = seated(started=False)
    stranger = make_guest()
    url = f"/tables/{table_id}/start"
    assert client.post(url).status_code == 422
    assert client.post(url, json={"player_id": stranger}).status_code == 403
    assert TestClient(api.app).post(url, json={"player_id": guests[0]}).status_code == 403
    assert client.post(url, json={"player_id": guests[0]}).status_code == 200


def test_one_vote_per_seated_player():
    table_id, guests = seated()
    url = f"/tables/{table_id}/feedback"
    assert client.post(url, json={"player_id": make_guest(), "thumbs_up": True}).status_code == 403
    for up in (True, True, True):
        client.post(url, json={"player_id": guests[0], "thumbs_up": up})
    assert client.post(url, json={"player_id": guests[0], "thumbs_up": False}).json() == {
        "thumbs_up": 0, "thumbs_down": 1}


# ---------------------------------------------------------------------------
# 11: request size, and the cost of reading the hand history
# ---------------------------------------------------------------------------

def test_oversized_bodies_are_refused_with_or_without_a_declared_length():
    big = b'{"display_name":"' + b"a" * demo_limits.MAX_BODY_BYTES + b'"}'
    headers = {"content-type": "application/json"}
    assert client.post("/guest", content=big, headers=headers).status_code == 413
    chunks = (big[i:i + 1000] for i in range(0, len(big), 1000))
    assert client.post("/guest", content=chunks, headers=headers).status_code == 413
    assert client.post("/guest", json={"display_name": "Ann"}).json()["display_name"] == "Ann"


def test_reading_the_hand_history_evaluates_no_cards(monkeypatch):
    table_id, _ = seated()
    while state(table_id)["hands_completed"] < 2:
        passive(table_id)
    first = client.get(f"/tables/{table_id}/hands").json()

    def boom(*_args):
        raise AssertionError("evaluated on read")

    monkeypatch.setattr(api, "evaluate_best_of", boom)
    assert client.get(f"/tables/{table_id}/hands").json() == first
    assert first["hands"][0]["hand_descriptions"]


# ---------------------------------------------------------------------------
# 20: response headers and the API docs
# ---------------------------------------------------------------------------

def test_security_headers_are_sent_and_api_docs_are_off():
    for path in ("/app/", "/app/strategy.html", "/health", "/tables/none/state"):
        headers = client.get(path).headers
        for name in demo_limits.SECURITY_HEADERS:
            assert name in headers, (path, name)
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_a_full_raise_still_reopens_the_betting_when_a_short_all_in_follows_it():
    """The bettor has not answered the full raise yet, so a later short all-in must not take their re-raise away."""
    players = [PlayerState("p0", 1000), PlayerState("p1", 1000), PlayerState("p2", 35)]
    r = BettingRound(Street.FLOP_BETTING, players, ["p0", "p1", "p2"], big_blind=10)
    r.apply_action(Action("p0", A.BET, 10))
    r.apply_action(Action("p1", A.RAISE, 30))
    r.apply_action(Action("p2", A.ALL_IN))
    assert A.RAISE in r.legal_actions("p0")
    r.apply_action(Action("p0", A.CALL))
    assert r.legal_actions("p1") == [A.FOLD, A.CALL]   # p1 made the raise; 5 more reopens nothing
