"""
Tests for api.py.

Uses FastAPI's TestClient (in-process ASGI, no real sockets/ports) for
both REST calls and the WebSocket endpoint.

Run with: pytest -v test_api.py

Note: TABLES/GUESTS are module-level dicts in api.py, so each test
creates its own fresh table/guests via the API itself rather than
relying on isolation between tests -- this mirrors how the real service
behaves (state persists for the life of the process) and avoids needing
a fixture that reaches into api.py's internals to reset it.
"""

import time

import pytest
from fastapi.testclient import TestClient

import api as _api
from api import app

# The server keeps only hashes of guest tokens, so the test client remembers
# each one as POST /guest hands it out, the way a browser does.
TOKENS = {}


class GuestClient(TestClient):
    """A TestClient that sends each guest's secret token the way the browser
    does: X-Guest-Token on REST calls made as a player, ?token= on the
    WebSocket. The token is the one POST /guest returned to this client. Tests of the token check itself use a plain TestClient."""

    def request(self, method, url, **kwargs):
        pid = None
        if isinstance(kwargs.get("json"), dict):
            pid = kwargs["json"].get("player_id")
        if pid is None and isinstance(kwargs.get("params"), dict):
            pid = kwargs["params"].get("player_id")
        token = TOKENS.get(pid) if pid else None
        if token:
            headers = dict(kwargs.get("headers") or {})
            headers.setdefault("X-Guest-Token", token)
            kwargs["headers"] = headers
        response = super().request(method, url, **kwargs)
        if str(url).endswith("/guest") and response.status_code == 200:
            TOKENS[response.json()["player_id"]] = response.json()["token"]
        return response

    def websocket_connect(self, url, *args, **kwargs):
        from urllib.parse import parse_qs, urlsplit
        pid = parse_qs(urlsplit(url).query).get("player_id", [None])[0]
        token = TOKENS.get(pid) if pid else None
        if token and "token=" not in url:
            url += "&token=" + token
        return super().websocket_connect(url, *args, **kwargs)


client = GuestClient(app)


def make_guest(name: str = "") -> str:
    resp = client.post("/guest", json={"display_name": name} if name else {})
    assert resp.status_code == 200
    return resp.json()["player_id"]


def make_table(max_seats: int = 10, starting_stack: int = 40) -> str:
    resp = client.post("/tables", json={"max_seats": max_seats, "starting_stack": starting_stack})
    assert resp.status_code == 200
    return resp.json()["table_id"]


def join(table_id: str, player_id: str) -> None:
    resp = client.post(f"/tables/{table_id}/join", json={"player_id": player_id})
    assert resp.status_code == 200


def start(table_id: str):
    """Start the table as its first seated player, as the lobby's button does."""
    seated = client.get(f"/tables/{table_id}/state").json()["seated_players"]
    return client.post(f"/tables/{table_id}/start", json={"player_id": seated[0]})


# ---------------------------------------------------------------------------
# Basic REST flow
# ---------------------------------------------------------------------------

def test_health_check():
    resp = client.get("/health")
    assert resp.status_code == 200
    body = resp.json()
    assert body["status"] == "ok"
    assert body["uptime_seconds"] >= 0
    assert body["open_tables"] == len(__import__("api").TABLES)


def test_create_guest_returns_player_id_and_display_name():
    resp = client.post("/guest", json={"display_name": "Alice"})
    assert resp.status_code == 200
    body = resp.json()
    assert "player_id" in body
    assert body["display_name"] == "Alice"


def test_create_guest_without_display_name_gets_a_default():
    resp = client.post("/guest", json={})
    assert resp.status_code == 200
    assert resp.json()["display_name"].startswith("Guest-")


def test_create_table_returns_table_id():
    resp = client.post("/tables", json={"max_seats": 6, "starting_stack": 100})
    assert resp.status_code == 200
    body = resp.json()
    assert "table_id" in body
    assert body["max_seats"] == 6


def test_create_table_rejects_too_few_seats():
    resp = client.post("/tables", json={"max_seats": 1})
    assert resp.status_code == 400


def test_join_requires_a_real_guest_id():
    table_id = make_table()
    resp = client.post(f"/tables/{table_id}/join", json={"player_id": "not-a-real-guest"})
    assert resp.status_code == 404


def test_join_unknown_table_returns_404():
    guest = make_guest()
    resp = client.post("/tables/does-not-exist/join", json={"player_id": guest})
    assert resp.status_code == 404


def test_join_full_table_rejected():
    table_id = make_table(max_seats=2)
    join(table_id, make_guest())
    join(table_id, make_guest())
    resp = client.post(f"/tables/{table_id}/join", json={"player_id": make_guest()})
    assert resp.status_code == 400


def test_start_requires_at_least_two_players():
    table_id = make_table()
    join(table_id, make_guest())
    resp = start(table_id)
    assert resp.status_code == 400


def test_start_deals_a_hand_and_state_reflects_blinds():
    table_id = make_table(max_seats=4, starting_stack=40)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)

    resp = start(table_id)
    assert resp.status_code == 200
    assert resp.json()["status"] == "in_progress"

    state = client.get(f"/tables/{table_id}/state").json()
    assert state["hand"] is not None
    assert state["hand"]["small_blind"] == 1  # default schedule level 1
    assert state["hand"]["big_blind"] == 2


def test_join_after_start_is_rejected():
    table_id = make_table()
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    resp = client.post(f"/tables/{table_id}/join", json={"player_id": make_guest()})
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# State redaction: hole cards must not leak to other viewers
# ---------------------------------------------------------------------------

def test_hole_cards_hidden_from_other_players_mid_hand():
    table_id = make_table(max_seats=4, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    state_for_p0 = client.get(f"/tables/{table_id}/state", params={"player_id": p0}).json()
    own_entry = next(p for p in state_for_p0["hand"]["players"] if p["player_id"] == p0)
    other_entry = next(p for p in state_for_p0["hand"]["players"] if p["player_id"] == p1)

    assert own_entry["hole_cards"] is not None
    assert len(own_entry["hole_cards"]) == 2
    assert other_entry["hole_cards"] is None
    assert other_entry["hole_card_count"] == 2  # count visible, contents aren't


def test_spectator_view_shows_no_hole_cards_at_all():
    table_id = make_table(max_seats=4, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    spectator_state = client.get(f"/tables/{table_id}/state").json()  # no player_id param
    assert all(p["hole_cards"] is None for p in spectator_state["hand"]["players"])


def test_only_current_actor_gets_legal_actions_in_their_own_view():
    table_id = make_table(max_seats=4, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    state = client.get(f"/tables/{table_id}/state").json()
    current_actor = state["hand"]["current_actor"]
    non_actor = p1 if current_actor == p0 else p0

    actor_state = client.get(f"/tables/{table_id}/state", params={"player_id": current_actor}).json()
    non_actor_state = client.get(f"/tables/{table_id}/state", params={"player_id": non_actor}).json()

    assert len(actor_state["hand"]["legal_actions"]) > 0
    assert non_actor_state["hand"]["legal_actions"] == []


# ---------------------------------------------------------------------------
# Applying actions over REST, all the way to a new hand starting
# ---------------------------------------------------------------------------

def test_full_hand_via_rest_actions_starts_a_new_hand_after():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    state = client.get(f"/tables/{table_id}/state").json()
    stacks_before = dict(state["stacks"])

    # heads-up: button/SB acts first preflop, then checks around to showdown
    for _ in range(20):
        state = client.get(f"/tables/{table_id}/state").json()
        if state["hand"] is None:
            break
        actor = state["hand"]["current_actor"]
        if actor is None:
            break
        legal = state["hand"]["legal_actions"] if False else None  # (actor's own view needed below)
        actor_state = client.get(f"/tables/{table_id}/state", params={"player_id": actor}).json()
        legal_actions = actor_state["hand"]["legal_actions"]
        action_type = "CHECK" if "CHECK" in legal_actions else "CALL"
        resp = client.post(f"/tables/{table_id}/actions", json={"player_id": actor, "action_type": action_type})
        assert resp.status_code == 200

    final_state = client.get(f"/tables/{table_id}/state").json()
    assert sum(final_state["stacks"].values()) == sum(stacks_before.values())
    # a brand-new hand should already be dealt (or the tournament ended, heads-up
    # elimination is possible depending on RNG -- either is a valid outcome here)
    assert final_state["status"] in ("in_progress", "complete")


def test_action_with_unknown_action_type_returns_400():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    resp = client.post(
        f"/tables/{table_id}/actions",
        json={"player_id": p0, "action_type": "NOT_A_REAL_ACTION"},
    )
    assert resp.status_code == 400


def test_action_out_of_turn_returns_400():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    state = client.get(f"/tables/{table_id}/state").json()
    actor = state["hand"]["current_actor"]
    non_actor = p1 if actor == p0 else p0

    resp = client.post(
        f"/tables/{table_id}/actions",
        json={"player_id": non_actor, "action_type": "CHECK"},
    )
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# WebSocket
# ---------------------------------------------------------------------------

def test_websocket_receives_initial_state_on_connect():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    with client.websocket_connect(f"/ws/tables/{table_id}?player_id={p0}") as ws:
        first_message = ws.receive_json()
        assert first_message["type"] == "state"
        assert first_message["table_id"] == table_id


def test_websocket_action_broadcasts_updated_state_to_both_players():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    state = client.get(f"/tables/{table_id}/state").json()
    actor = state["hand"]["current_actor"]

    with client.websocket_connect(f"/ws/tables/{table_id}?player_id={p0}") as ws0, \
         client.websocket_connect(f"/ws/tables/{table_id}?player_id={p1}") as ws1:
        ws0.receive_json()  # initial state on connect
        ws1.receive_json()

        actor_ws = ws0 if actor == p0 else ws1
        other_ws = ws1 if actor == p0 else ws0

        actor_state = client.get(f"/tables/{table_id}/state", params={"player_id": actor}).json()
        legal = actor_state["hand"]["legal_actions"]
        action_type = "CHECK" if "CHECK" in legal else "CALL"
        actor_ws.send_json({"type": "action", "action_type": action_type})

        actor_update = actor_ws.receive_json()
        other_update = other_ws.receive_json()
        assert actor_update["type"] == "state"
        assert other_update["type"] == "state"


def test_websocket_rejects_action_without_player_id():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    with client.websocket_connect(f"/ws/tables/{table_id}") as ws:  # no ?player_id=
        ws.receive_json()  # initial state
        ws.send_json({"type": "action", "action_type": "CHECK"})
        response = ws.receive_json()
        assert response["type"] == "error"


def test_websocket_unknown_table_sends_error_and_closes():
    with client.websocket_connect("/ws/tables/does-not-exist") as ws:
        msg = ws.receive_json()
        assert msg["type"] == "error"


# ---------------------------------------------------------------------------
# Hand-completion summary (see HANDOFF.md Bug 2)
#
# Regression coverage for the sequencing bug where complete_hand() ran,
# then a brand-new hand was started and overwrote hands_by_table["T1"],
# and only *then* was the state serialized -- so the finished hand's
# payouts/is_complete never reached any client. These tests assert the
# finished hand's summary is actually delivered, both in the direct REST
# response to the action that ended the hand and in the WebSocket
# broadcast that follows it.
# ---------------------------------------------------------------------------

def _play_to_first_hand_completion(table_id: str) -> dict:
    """Checks/calls every actor's turn until a hand finishes (or the
    tournament ends), returning the JSON body of the response to the
    single REST action that completed that hand."""
    for _ in range(40):
        state = client.get(f"/tables/{table_id}/state").json()
        if state["hand"] is None:
            raise AssertionError("tournament ended before any hand completed")
        actor = state["hand"]["current_actor"]
        if actor is None:
            raise AssertionError("no current actor but hand not complete")
        actor_state = client.get(f"/tables/{table_id}/state", params={"player_id": actor}).json()
        legal_actions = actor_state["hand"]["legal_actions"]
        action_type = "CHECK" if "CHECK" in legal_actions else "CALL"
        resp = client.post(f"/tables/{table_id}/actions", json={"player_id": actor, "action_type": action_type})
        assert resp.status_code == 200
        body = resp.json()
        if body.get("last_hand") is not None:
            return body
    raise AssertionError("hand never completed within 40 actions")


def test_hand_completion_response_includes_last_hand_payout():
    """
    The response to the specific action that ends a hand must carry that
    hand's payouts and is_complete flag -- not just the state of the
    already-started next hand. This is the test HANDOFF.md's Bug 2
    write-up calls out as missing.
    """
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    body = _play_to_first_hand_completion(table_id)

    last_hand = body["last_hand"]
    assert last_hand is not None
    assert last_hand["is_complete"] is True
    assert sum(last_hand["payouts"].values()) > 0


def test_last_hand_persists_on_subsequent_polls_until_next_hand_finishes():
    """
    A client that misses the exact completing response (e.g. a fresh GET
    or WS reconnect a moment later) should still be able to see what
    happened in the most recently finished hand, not just clients that
    happened to be watching at the exact instant it completed.
    """
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    _play_to_first_hand_completion(table_id)

    polled = client.get(f"/tables/{table_id}/state").json()
    assert polled["last_hand"] is not None
    assert polled["last_hand"]["is_complete"] is True


def test_websocket_broadcast_after_hand_completion_includes_last_hand():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    with client.websocket_connect(f"/ws/tables/{table_id}?player_id={p0}") as ws0, \
         client.websocket_connect(f"/ws/tables/{table_id}?player_id={p1}") as ws1:
        ws0.receive_json()
        ws1.receive_json()

        seen_last_hand = None
        for _ in range(40):
            state = client.get(f"/tables/{table_id}/state").json()
            if state["hand"] is None:
                break
            actor = state["hand"]["current_actor"]
            if actor is None:
                break
            actor_ws = ws0 if actor == p0 else ws1
            other_ws = ws1 if actor == p0 else ws0
            actor_state = client.get(f"/tables/{table_id}/state", params={"player_id": actor}).json()
            legal = actor_state["hand"]["legal_actions"]
            action_type = "CHECK" if "CHECK" in legal else "CALL"
            actor_ws.send_json({"type": "action", "action_type": action_type})

            actor_update = actor_ws.receive_json()
            other_update = other_ws.receive_json()
            if actor_update.get("last_hand") is not None:
                seen_last_hand = actor_update["last_hand"]
                assert other_update.get("last_hand") is not None
                break

        assert seen_last_hand is not None
        assert seen_last_hand["is_complete"] is True
        assert sum(seen_last_hand["payouts"].values()) > 0


# ---------------------------------------------------------------------------
# /app redirect (see HANDOFF.md Bug 1)
# ---------------------------------------------------------------------------

def test_app_redirect_is_relative_not_host_aware():
    """
    Regression test for the "/app -> localhost:8000" redirect bug:
    requesting the no-trailing-slash form must redirect to a *relative*
    "/app/" (no scheme or host baked in), so it still resolves correctly
    behind a reverse proxy that doesn't forward the original Host (e.g.
    Codespaces' port-forwarding proxy). Using an obviously-non-default
    base_url here means this test would catch a regression to Starlette's
    own host-aware mount redirect, which would bake that host back in.
    """
    proxied_client = TestClient(app, base_url="http://example-public-host.test")
    resp = proxied_client.get("/app", follow_redirects=False)
    assert resp.status_code in (307, 308)
    assert resp.headers["location"] == "/app/"


def test_client_paths_after_the_swap():
    """The client is /app/, and links to its earlier address and to the one it replaced still land."""
    client = TestClient(app)
    for path, to in (("/app/next", "/app/"), ("/app/next/", "/app/"), ("/app/next/index.html", "/app/"),
                     ("/app/next/?api=x", "/app/?api=x"), ("/app/legacy", "/app/"),
                     ("/app/legacy/", "/app/"), ("/app/legacy/index.html", "/app/")):
        resp = client.get(path, follow_redirects=False)
        assert (resp.status_code, resp.headers["location"]) == (307, to), path
    assert 'src="app.js"' in client.get("/app/").text
    for path in ("/app/app.js", "/app/style.css", "/app/vendor/preact.js", "/app/reveal.js"):
        assert client.get(path).status_code == 200, path


# ---------------------------------------------------------------------------
# Rabbit hunt over REST (see also HANDOFF.md Bug 3 and Bug 4)
# ---------------------------------------------------------------------------

def _play_heads_up_to_turn_fold(table_id: str) -> str:
    """
    Drives a fresh heads-up hand from deal through checks/calls to the
    turn betting street, then folds whoever is left to act -- ending the
    hand immediately and making that player rabbit-hunt eligible.
    Returns the folding player's id. Always reads current_actor from
    state rather than assuming a fixed seat order, since Tournament.create
    shuffles seating.
    """
    def act_current(preferred: str = None) -> str:
        state = client.get(f"/tables/{table_id}/state").json()
        actor = state["hand"]["current_actor"]
        actor_view = client.get(f"/tables/{table_id}/state", params={"player_id": actor}).json()
        legal = actor_view["hand"]["legal_actions"]
        action_type = preferred if preferred and preferred in legal else (
            "CHECK" if "CHECK" in legal else "CALL"
        )
        resp = client.post(f"/tables/{table_id}/actions", json={"player_id": actor, "action_type": action_type})
        assert resp.status_code == 200
        return actor

    act_current()  # preflop: first actor calls (can't check, owes the blind)
    act_current()  # preflop: closes
    act_current()  # flop betting: check
    act_current()  # flop betting: closes -> turn

    state = client.get(f"/tables/{table_id}/state").json()
    folder = state["hand"]["current_actor"]
    resp = client.post(f"/tables/{table_id}/actions", json={"player_id": folder, "action_type": "FOLD"})
    assert resp.status_code == 200
    return folder


def test_rabbit_hunt_succeeds_via_api_immediately_after_eligible_fold():
    """
    Regression test for HANDOFF.md Bug 3: the very first rabbit-hunt
    attempt right after a legitimately-eligible turn fold must succeed,
    not 400 -- even though the API has already auto-dealt a brand new
    hand by the time this request arrives, same as every other response.
    Before the fix, the endpoint looked up _current_hand(session) (the
    NEW hand, always incomplete) instead of the hand that actually just
    finished, so this failed unconditionally, on every single hand,
    regardless of timing.
    """
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    folder = _play_heads_up_to_turn_fold(table_id)

    resp = client.post(f"/tables/{table_id}/rabbit-hunt", json={"player_id": folder})
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["river"]) == 1
    assert body["cost"] > 0


def test_rabbit_hunt_fee_is_reflected_in_ongoing_tournament_stack():
    """
    Regression test for HANDOFF.md Bug 4: paying for a rabbit hunt must
    actually leave the player's real, ongoing tournament stack (the one
    future hands are dealt from), not just an orphaned HandResult that
    nothing reads again. Before the fix this fee was silently free.
    """
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    folder = _play_heads_up_to_turn_fold(table_id)
    stack_before = client.get(f"/tables/{table_id}/state").json()["stacks"][folder]

    resp = client.post(f"/tables/{table_id}/rabbit-hunt", json={"player_id": folder})
    cost = resp.json()["cost"]
    assert cost > 0

    stack_after = client.get(f"/tables/{table_id}/state").json()["stacks"][folder]
    assert stack_before - stack_after == cost


def test_last_hand_rabbit_hunt_eligible_is_scoped_to_the_right_player():
    """
    rabbit_hunt_eligible must be computed per-viewer against the hand
    that actually just finished -- the folder sees True, the winner
    (who has nothing to rabbit hunt) sees False. This flag previously
    lived on the *live* hand payload and was checked against whatever
    hand was currently in progress, which -- per Bug 3 -- is never the
    hand this question is actually about, so it was always False for
    everyone regardless of who was asking.
    """
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    folder = _play_heads_up_to_turn_fold(table_id)
    winner = p1 if folder == p0 else p0

    folder_view = client.get(f"/tables/{table_id}/state", params={"player_id": folder}).json()
    winner_view = client.get(f"/tables/{table_id}/state", params={"player_id": winner}).json()

    assert folder_view["last_hand"]["rabbit_hunt_eligible"] is True
    assert winner_view["last_hand"]["rabbit_hunt_eligible"] is False


def test_rabbit_hunt_via_api_still_rejects_second_attempt():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    folder = _play_heads_up_to_turn_fold(table_id)
    first = client.post(f"/tables/{table_id}/rabbit-hunt", json={"player_id": folder})
    assert first.status_code == 200
    second = client.post(f"/tables/{table_id}/rabbit-hunt", json={"player_id": folder})
    assert second.status_code == 400


def test_rabbit_hunt_over_websocket_also_works_and_updates_stacks():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    folder = _play_heads_up_to_turn_fold(table_id)
    stack_before = client.get(f"/tables/{table_id}/state").json()["stacks"][folder]

    with client.websocket_connect(f"/ws/tables/{table_id}?player_id={folder}") as ws:
        ws.receive_json()  # initial state on connect
        ws.send_json({"type": "rabbit_hunt"})
        update = ws.receive_json()
        assert update["type"] == "state"

    stack_after = client.get(f"/tables/{table_id}/state").json()["stacks"][folder]
    assert stack_after < stack_before


def test_rabbit_hunt_rest_endpoint_rejects_ineligible_player():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    # Hand just started -- nobody has folded on the turn/river yet, so
    # rabbit hunt must be rejected regardless of who asks.
    resp = client.post(f"/tables/{table_id}/rabbit-hunt", json={"player_id": p0})
    assert resp.status_code == 400


# ---------------------------------------------------------------------------
# Blind-clock real-time sync (see HANDOFF.md's "blind clock never
# advances" finding from this session's audit pass)
#
# Every module involved here (BlindClock, Tournament.advance_clock) was
# already fully unit-tested and correct in isolation. The bug was that
# nothing in api.py ever called advance_clock() at all, so a table run
# through the live API sat at blind level 1 forever regardless of real
# elapsed time or hands played. These tests exercise the fix
# (_sync_tournament_clock in api.py) without needing to actually sleep,
# by backdating TableSession.started_at -- the same in-memory-dict
# access pattern test_app_redirect_is_relative_not_host_aware already
# uses to reach api.py's internals directly.
# ---------------------------------------------------------------------------

from api import TABLES  # noqa: E402  (see comment above -- deliberate direct access)


def _check_or_call_current_actor(table_id: str) -> dict:
    state = client.get(f"/tables/{table_id}/state").json()
    actor = state["hand"]["current_actor"]
    actor_state = client.get(f"/tables/{table_id}/state", params={"player_id": actor}).json()
    legal = actor_state["hand"]["legal_actions"]
    action_type = "CHECK" if "CHECK" in legal else "CALL"
    resp = client.post(f"/tables/{table_id}/actions", json={"player_id": actor, "action_type": action_type})
    assert resp.status_code == 200
    return resp.json()


def test_blinds_never_escalate_without_the_clock_sync_bug_reproduced():
    """
    Documents the bug this session found and fixed: with no time
    manipulation at all, playing hands back to back keeps blinds pinned
    at level 1 for as long as this test cares to check, confirming the
    fix below is actually necessary and not testing a no-op.
    """
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    for _ in range(10):
        state = client.get(f"/tables/{table_id}/state").json()
        if state["hand"] is None:
            break
        assert (state["hand"]["small_blind"], state["hand"]["big_blind"]) == (1, 2)
        _check_or_call_current_actor(table_id)


def test_backdating_table_start_advances_blinds_on_the_next_hand():
    """
    Regression test for the fix: simulating 20 minutes of real elapsed
    time (by backdating started_at, no actual sleeping) must be reflected
    in the blind level of the next hand dealt -- the default schedule's
    level 1 runs 0-900s and level 2 runs 900-1800s, so 1200s elapsed
    should land on level 2 (2/4).
    """
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    session = TABLES[table_id]
    session.started_at = time.time() - 1200

    # Finish the in-progress hand (dealt before the backdate) so the
    # *next* hand -- the one that actually reads the now-caught-up
    # clock -- gets dealt.
    for _ in range(20):
        resp_body = _check_or_call_current_actor(table_id)
        if resp_body.get("last_hand") is not None:
            break

    final_state = client.get(f"/tables/{table_id}/state").json()
    if final_state["hand"] is not None:  # tournament may have ended heads-up
        assert (final_state["hand"]["small_blind"], final_state["hand"]["big_blind"]) == (2, 4)


# ---------------------------------------------------------------------------
# Analytics endpoint (see analytics.py)
# ---------------------------------------------------------------------------

def test_analytics_endpoint_before_any_hand_completes():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    summary = client.get(f"/tables/{table_id}/analytics").json()
    assert summary["hands_recorded"] == 0
    assert summary["showdown_frequency"] is None
    assert summary["category_distribution"] == {}
    # the standard-Hold'em baseline is process-wide, not table-specific,
    # so it's populated even before this table has played a single hand
    assert sum(summary["standard_holdem_baseline"].values()) == pytest.approx(1.0, abs=1e-6)


def test_analytics_endpoint_reflects_completed_hands():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    _play_to_first_hand_completion(table_id)

    summary = client.get(f"/tables/{table_id}/analytics").json()
    assert summary["hands_recorded"] == 1
    assert summary["average_pot_in_big_blinds"] > 0
    assert summary["showdown_frequency"] in (0.0, 1.0)  # exactly one hand recorded so far


def test_analytics_endpoint_unknown_table_returns_404():
    resp = client.get("/tables/does-not-exist/analytics")
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Feedback endpoint (player-reported excitement)
# ---------------------------------------------------------------------------

def test_feedback_requires_a_real_guest_id():
    table_id = make_table()
    resp = client.post(f"/tables/{table_id}/feedback", json={"player_id": "not-a-guest", "thumbs_up": True})
    assert resp.status_code == 404


def test_feedback_is_reflected_in_analytics_summary():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    resp = client.post(f"/tables/{table_id}/feedback", json={"player_id": p0, "thumbs_up": True})
    assert resp.status_code == 200
    client.post(f"/tables/{table_id}/feedback", json={"player_id": p1, "thumbs_up": False})

    summary = client.get(f"/tables/{table_id}/analytics").json()
    assert summary["player_feedback"] == {"thumbs_up": 1, "thumbs_down": 1}


# ---------------------------------------------------------------------------
# Audit-testing pass: multi-way all-ins through to real showdown, and
# folds at every street -- the specific bug classes HANDOFF.md's
# "fastest path forward" called out for the next audit pass, exercised
# here through the actual API surface (not just Hand/Tournament objects
# directly, which test_orchestrator.py already covers) since that's
# where the clock bug above was actually hiding.
# ---------------------------------------------------------------------------

def _act_with_policy(table_id: str, actor: str) -> dict:
    """Reference policy driven entirely through the API's own legal_actions,
    mirroring orchestrator.default_bot_action but over HTTP: check if
    free, else call, else shove, else fold."""
    actor_state = client.get(f"/tables/{table_id}/state", params={"player_id": actor}).json()
    legal = actor_state["hand"]["legal_actions"]
    if "CHECK" in legal:
        action_type = "CHECK"
    elif "CALL" in legal:
        action_type = "CALL"
    elif "ALL_IN" in legal:
        action_type = "ALL_IN"
    else:
        action_type = "FOLD"
    resp = client.post(f"/tables/{table_id}/actions", json={"player_id": actor, "action_type": action_type})
    assert resp.status_code == 200
    return resp.json()


def test_three_handed_shallow_stacks_reach_multiway_all_ins_via_api_with_chips_conserved():
    """
    Shallow starting stacks (5 big blinds) with a check/call/shove/fold
    policy reliably produces multi-way all-ins and side pots within a
    handful of hands, purely through blind pressure -- no rigged deck
    needed, since this only asserts the chip-conservation invariant and
    that the tournament reaches completion without an unhandled
    exception, not any specific hand outcome. This is the API-level
    analogue of test_orchestrator.py's
    test_multi_hand_bot_simulation_keeps_chips_conserved_and_terminates,
    covering the additional surface (serialization, session bookkeeping,
    analytics recording) that only exists at the api.py layer.
    """
    table_id = make_table(max_seats=3, starting_stack=10)
    guests = [make_guest() for _ in range(3)]
    for g in guests:
        join(table_id, g)
    start(table_id)

    stacks_before = dict(client.get(f"/tables/{table_id}/state").json()["stacks"])
    total_chips = sum(stacks_before.values())

    for _ in range(5000):
        state = client.get(f"/tables/{table_id}/state").json()
        if state["status"] == "complete" or state["hand"] is None:
            break
        actor = state["hand"]["current_actor"]
        if actor is None:
            break
        _act_with_policy(table_id, actor)

    final_state = client.get(f"/tables/{table_id}/state").json()
    assert sum(final_state["stacks"].values()) == total_chips
    assert final_state["status"] == "complete"

    analytics = client.get(f"/tables/{table_id}/analytics").json()
    assert analytics["hands_recorded"] >= 1


def _play_n_clears_then_fold(table_id: str, n_clears: int) -> str:
    """Clears n_clears actions with check/call, then folds whoever acts
    next -- used to force a fold at a specific betting street (0 clears
    = fold preflop immediately, 2 = fold on the flop, 4 = fold on the
    turn, 6 = fold on the river, for a heads-up hand)."""
    for _ in range(n_clears):
        _check_or_call_current_actor(table_id)
    state = client.get(f"/tables/{table_id}/state").json()
    folder = state["hand"]["current_actor"]
    resp = client.post(f"/tables/{table_id}/actions", json={"player_id": folder, "action_type": "FOLD"})
    assert resp.status_code == 200
    return folder


@pytest.mark.parametrize("n_clears", [0, 2, 4, 6])
def test_fold_at_every_street_ends_hand_cleanly_and_conserves_chips(n_clears):
    """
    Folding preflop (0 clears), on the flop (2), on the turn (4), and on
    the river (6) must each end the hand immediately, award the whole
    pot to the remaining player, conserve total chips, and leave the
    table ready for (or having already dealt) a new hand -- one of the
    specific scenario classes flagged for this session's audit pass.
    """
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    stacks_before = dict(client.get(f"/tables/{table_id}/state").json()["stacks"])

    folder = _play_n_clears_then_fold(table_id, n_clears)
    winner = p1 if folder == p0 else p0

    final = client.get(f"/tables/{table_id}/state").json()
    assert sum(final["stacks"].values()) == sum(stacks_before.values())
    assert final["last_hand"]["is_complete"] is True
    assert final["last_hand"]["payouts"].get(winner, 0) > 0
    assert folder not in final["last_hand"]["payouts"]
    assert folder in final["last_hand"]["folded_players"]
    # folding players are never added to revealed_hands (see orchestrator.Hand._finalize)
    assert folder not in final["last_hand"]["revealed_hands"]
    # the table must be ready for more play, not stuck
    assert final["status"] in ("in_progress", "complete")


# ---------------------------------------------------------------------------
# Demo script endpoint (see demo_showcase.py)
#
# This is the fix for the "rabbit runner doesn't seem to show up in the
# live demo" report: the feature was never actually missing from
# static/index.html, it's just gated behind a turn/river fold, which the
# reference bot policy (default_bot_action) essentially never triggers on
# its own -- so a visitor clicking through a bot-filled or organically
# played table could go a long time without ever seeing it. These tests
# cover the endpoint surface; demo_showcase.py's own test file
# (test_demo_showcase.py) covers the scripted poker logic itself.
# ---------------------------------------------------------------------------

def test_demo_script_endpoint_returns_all_showcase_hands_in_order():
    resp = client.get("/demo/script")
    assert resp.status_code == 200
    hands = resp.json()["hands"]
    assert [h["title"] for h in hands] == ["The Plus Card", "Rabbit Runner", "Side Pots"]


def test_demo_script_endpoint_stands_entirely_on_its_own():
    """No /guest, /tables, or /join call anywhere above this test -- the
    demo script must not require any table/session state to exist."""
    resp = client.get("/demo/script")
    assert resp.status_code == 200


def test_demo_script_hands_include_a_rabbit_hunt_reveal():
    resp = client.get("/demo/script")
    hands = resp.json()["hands"]
    rabbit_hand = next(h for h in hands if h["title"] == "Rabbit Runner")
    reveal_events = [e for e in rabbit_hand["events"] if e["kind"] == "rabbit_hunt"]
    assert len(reveal_events) == 1
    assert reveal_events[0]["revealed_card"] is not None


def test_demo_script_is_stable_across_repeated_requests():
    first = client.get("/demo/script").json()
    second = client.get("/demo/script").json()
    assert first == second


# ---------------------------------------------------------------------------
# Hand history (see api.HandHistoryEntry's docstring)
#
# Regression coverage for the specific report this feature answers: a
# table's first hand plays out, then its info "goes away" the moment the
# second hand starts. That's `last_hand` behaving exactly as documented
# (it only ever describes the single most-recently-finished hand) -- the
# fix isn't a change to `last_hand`, it's this separate, persistent log.
# ---------------------------------------------------------------------------

def _play_until_hands_completed(table_id: str, target: int, max_actions: int = 400) -> None:
    """
    Checks/calls every actor's turn until at least `target` hands have
    finished at this table (or the tournament ends first).

    Deliberately keys off state["hands_completed"] rather than watching
    for `last_hand` to change: `last_hand` stays non-None on every single
    poll after the very first hand completes (see
    test_last_hand_persists_on_subsequent_polls_until_next_hand_finishes
    above), so "it's not None" can't distinguish "a new hand just
    finished" from "the same already-finished hand is still being
    reported" -- only the count actually incrementing can.
    """
    for _ in range(max_actions):
        state = client.get(f"/tables/{table_id}/state").json()
        if state["hands_completed"] >= target or state["hand"] is None:
            return
        actor = state["hand"]["current_actor"]
        if actor is None:
            return
        actor_state = client.get(f"/tables/{table_id}/state", params={"player_id": actor}).json()
        legal_actions = actor_state["hand"]["legal_actions"]
        action_type = "CHECK" if "CHECK" in legal_actions else "CALL"
        resp = client.post(f"/tables/{table_id}/actions", json={"player_id": actor, "action_type": action_type})
        assert resp.status_code == 200
    raise AssertionError(f"did not reach {target} completed hands within {max_actions} actions")


def test_hand_history_empty_before_any_hand_completes():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    assert client.get(f"/tables/{table_id}/hands").json() == {"hands": [], "total_hands_played": 0, "hands_retained": 0}


def test_hand_history_available_even_before_table_is_started():
    """A table that exists but hasn't started yet has played zero hands --
    that's a valid, error-free answer, not a 400/404."""
    table_id = make_table()
    resp = client.get(f"/tables/{table_id}/hands")
    assert resp.status_code == 200
    assert resp.json() == {"hands": [], "total_hands_played": 0, "hands_retained": 0}


def test_hand_history_unknown_table_returns_404():
    resp = client.get("/tables/does-not-exist/hands")
    assert resp.status_code == 404


def test_state_reports_hands_completed_count():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    assert client.get(f"/tables/{table_id}/state").json()["hands_completed"] == 0
    _play_to_first_hand_completion(table_id)
    assert client.get(f"/tables/{table_id}/state").json()["hands_completed"] == 1


def test_hand_history_records_every_hand_not_just_the_last_one():
    """
    The specific gap this feature closes: after 3 hands, `last_hand` only
    ever reflects hand 3 -- but /hands must still show all of 1, 2, and 3,
    proving earlier hands' info didn't disappear once later ones finished.
    """
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    _play_until_hands_completed(table_id, 3)

    history = client.get(f"/tables/{table_id}/hands").json()
    assert history["total_hands_played"] == 3
    assert [h["hand_number"] for h in history["hands"]] == [3, 2, 1]  # most recent first


def test_hand_history_entry_has_board_payouts_and_no_rabbit_hunt_by_default():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    _play_to_first_hand_completion(table_id)

    entry = client.get(f"/tables/{table_id}/hands").json()["hands"][0]
    assert entry["hand_number"] == 1
    assert entry["small_blind"] == 1 and entry["big_blind"] == 2
    assert len(entry["community_cards"]) == 5  # checked all the way down
    assert sum(entry["payouts"].values()) > 0
    assert entry["rabbit_hunts"] == []


def test_hand_history_records_a_fold_without_showdown_correctly():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    state = client.get(f"/tables/{table_id}/state").json()
    folder = state["hand"]["current_actor"]
    winner = p1 if folder == p0 else p0
    client.post(f"/tables/{table_id}/actions", json={"player_id": folder, "action_type": "FOLD"})

    entry = client.get(f"/tables/{table_id}/hands").json()["hands"][0]
    assert entry["folded_players"] == [folder]
    assert entry["revealed_hands"] == {}  # nobody went to showdown
    assert entry["payouts"].get(winner, 0) > 0


def test_hand_history_limit_param_restricts_and_keeps_recency_order():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    _play_until_hands_completed(table_id, 4)

    limited = client.get(f"/tables/{table_id}/hands", params={"limit": 2}).json()
    assert [h["hand_number"] for h in limited["hands"]] == [4, 3]
    assert limited["total_hands_played"] == 4  # true count, independent of limit


def test_hand_history_rejects_non_positive_limit():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    resp = client.get(f"/tables/{table_id}/hands", params={"limit": 0})
    assert resp.status_code == 400


def test_hand_history_reflects_rabbit_hunt_once_used_via_rest():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    folder = _play_heads_up_to_turn_fold(table_id)
    rh = client.post(f"/tables/{table_id}/rabbit-hunt", json={"player_id": folder}).json()

    # Everyone sees who paid; only the player who paid sees the card.
    paid = {"player_id": folder, "river": rh["river"], "cost": rh["cost"]}
    entry = client.get(f"/tables/{table_id}/hands", params={"player_id": folder}).json()["hands"][0]
    assert entry["rabbit_hunts"] == [paid]
    other = p1 if folder == p0 else p0
    for viewer in ({}, {"player_id": other}):
        entry = client.get(f"/tables/{table_id}/hands", params=viewer).json()["hands"][0]
        assert entry["rabbit_hunts"] == [{**paid, "river": None}]
    assert client.get(f"/tables/{table_id}/hands", params={"player_id": folder},
                      headers={"X-Guest-Token": "wrong"}).status_code == 403


def test_hand_history_reflects_rabbit_hunt_used_over_websocket():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    folder = _play_heads_up_to_turn_fold(table_id)
    with client.websocket_connect(f"/ws/tables/{table_id}?player_id={folder}") as ws:
        ws.receive_json()  # initial state on connect
        ws.send_json({"type": "rabbit_hunt"})
        ws.receive_json()

    entry = client.get(f"/tables/{table_id}/hands").json()["hands"][0]
    assert [h["player_id"] for h in entry["rabbit_hunts"]] == [folder]


# ---------------------------------------------------------------------------
# Bet visibility (see HANDOFF.md's "opponent can't see the bet size" report)
#
# Previously the live hand payload never exposed how much had actually
# been bet -- an opponent facing a raise saw CALL/RAISE/FOLD buttons with
# no indication of the size of any of them unless they'd watched the
# whole street play out live themselves. These tests cover the fix:
# current_bet and pot_total on the hand payload, and bet_this_street per
# player, visible to every viewer (not just the current actor), since
# chips in front of a player are public information at a real table.
# ---------------------------------------------------------------------------

def test_live_hand_reports_current_bet_and_pot_total_preflop():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    state = client.get(f"/tables/{table_id}/state").json()
    # heads-up: sb=1, bb=2 already posted -- current bet to match preflop
    # is the big blind, and the pot so far is just those two blinds.
    assert state["hand"]["current_bet"] == 2
    assert state["hand"]["pot_total"] == 3


def test_bet_amount_is_visible_to_the_non_acting_player():
    """
    Regression test for the reported bug: a player who is NOT currently
    acting must still be able to see the size of a bet/raise that was
    just made against them -- both the street's current_bet and the
    actor's own bet_this_street -- not just fold/call/raise buttons.
    """
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    state = client.get(f"/tables/{table_id}/state").json()
    actor = state["hand"]["current_actor"]
    non_actor = p1 if actor == p0 else p0

    # heads-up preflop: button/SB acts first and can legally raise.
    resp = client.post(
        f"/tables/{table_id}/actions",
        json={"player_id": actor, "action_type": "RAISE", "amount": 20},
    )
    assert resp.status_code == 200

    non_actor_state = client.get(f"/tables/{table_id}/state", params={"player_id": non_actor}).json()
    assert non_actor_state["hand"]["current_bet"] == 20
    actor_entry = next(p for p in non_actor_state["hand"]["players"] if p["player_id"] == actor)
    assert actor_entry["bet_this_street"] == 20


def test_min_raise_is_visible_and_follows_the_last_raise():
    """What the table client's smallest raise is made of: current_bet plus min_raise is the least one the server takes."""
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    def hand():
        return client.get(f"/tables/{table_id}/state").json()["hand"]

    def raise_to(amount):
        return client.post(
            f"/tables/{table_id}/actions",
            json={"player_id": hand()["current_actor"], "action_type": "RAISE", "amount": amount},
        )

    assert hand()["min_raise"] == 2  # the big blind
    assert raise_to(20).status_code == 200
    assert (hand()["current_bet"], hand()["min_raise"]) == (20, 18)
    assert raise_to(37).status_code == 400
    assert raise_to(38).status_code == 200


def test_bet_this_street_resets_between_streets():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    # close out preflop with calls/checks so we land on flop betting
    _check_or_call_current_actor(table_id)
    _check_or_call_current_actor(table_id)

    state = client.get(f"/tables/{table_id}/state").json()
    if state["hand"] is not None:  # guard against an unlikely heads-up bust
        for p in state["hand"]["players"]:
            assert p["bet_this_street"] == 0
        # but the pot still reflects everything committed on earlier streets
        assert state["hand"]["pot_total"] > 0


# ---------------------------------------------------------------------------
# last_hand hand_number (see _serialize_hand_result's docstring)
#
# Lets the client label the "last hand" banner and any rabbit-hunt offer
# riding along with it unambiguously (e.g. "Hand #6"), cross-referenced
# against the same numbering used in the persistent /tables/{id}/hands
# log -- since that banner can stay visible for the ENTIRE next hand's
# duration by design, it's easy to mistake for describing the hand
# currently on screen without this.
# ---------------------------------------------------------------------------

def test_last_hand_includes_a_stable_hand_number():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    _play_to_first_hand_completion(table_id)
    state = client.get(f"/tables/{table_id}/state").json()
    assert state["last_hand"]["hand_number"] == 1
    assert state["hands_completed"] == 1

    _play_until_hands_completed(table_id, 2)
    state = client.get(f"/tables/{table_id}/state").json()
    if state["last_hand"] is not None:  # heads-up bust could end the tournament
        assert state["last_hand"]["hand_number"] == 2


def test_hand_history_storage_is_capped_but_lifetime_count_is_not(monkeypatch):
    """
    MAX_HAND_HISTORY bounds how many entries are *retained*, but
    hands_completed (and therefore hand_number) is a true lifetime
    counter that keeps incrementing regardless -- hand numbering never
    resets or repeats just because earlier entries aged out of storage.
    """
    import api as api_module
    monkeypatch.setattr(api_module, "MAX_HAND_HISTORY", 2)

    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    _play_until_hands_completed(table_id, 5)

    history = client.get(f"/tables/{table_id}/hands").json()
    assert history["total_hands_played"] == 5
    assert len(history["hands"]) == 2
    assert [h["hand_number"] for h in history["hands"]] == [5, 4]


# ---------------------------------------------------------------------------
# Runout & showdown hand descriptions (see POLISH_PLAN.md Phase 0.5a/0.5b,
# orchestrator.RunoutStep, and hand_evaluator.describe_hand_rank)
#
# The engine-level behavior -- exactly which streets produce a runout
# step, when hole cards get revealed early, the exact wording of each
# description -- is covered in test_orchestrator.py and
# test_hand_evaluator.py instead. These just confirm both actually reach
# the API surface a client would read, on both `last_hand` and the
# persistent /tables/{id}/hands log, the same split test_orchestrator.py
# / test_api.py already use for every other engine-vs-API feature in
# this project (bet visibility, hand history, rabbit hunt, ...).
# ---------------------------------------------------------------------------

def test_hand_history_entry_includes_runout_for_a_checked_down_hand():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    _play_to_first_hand_completion(table_id)

    entry = client.get(f"/tables/{table_id}/hands").json()["hands"][0]
    streets = [step["street"] for step in entry["runout"]]
    assert streets == ["DEAL_FLOP", "DEAL_THIRD_HOLE_CARD", "REVEAL_FOURTH_STREET", "REVEAL_FIFTH_STREET"]
    assert [len(step["community_cards"]) for step in entry["runout"]] == [3, 3, 4, 5]


def test_runout_reveals_both_hole_card_sets_once_both_players_are_all_in():
    table_id = make_table(max_seats=2, starting_stack=10)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    state = client.get(f"/tables/{table_id}/state").json()
    actor = state["hand"]["current_actor"]
    other = p1 if actor == p0 else p0
    client.post(f"/tables/{table_id}/actions", json={"player_id": actor, "action_type": "ALL_IN"})
    resp = client.post(f"/tables/{table_id}/actions", json={"player_id": other, "action_type": "ALL_IN"})
    assert resp.json()["last_hand"] is not None  # confirms the hand actually finished on this action

    entry = client.get(f"/tables/{table_id}/hands").json()["hands"][0]
    assert entry["runout"], "expected at least one runout step for an all-in hand"
    assert set(entry["runout"][0]["revealed_hole_cards"].keys()) == {p0, p1}


def test_runout_is_empty_when_the_hand_ends_by_a_preflop_fold():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    state = client.get(f"/tables/{table_id}/state").json()
    folder = state["hand"]["current_actor"]
    client.post(f"/tables/{table_id}/actions", json={"player_id": folder, "action_type": "FOLD"})

    entry = client.get(f"/tables/{table_id}/hands").json()["hands"][0]
    assert entry["runout"] == []


def test_last_hand_includes_the_same_runout_as_the_history_entry():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    _play_to_first_hand_completion(table_id)

    state = client.get(f"/tables/{table_id}/state").json()
    entry = client.get(f"/tables/{table_id}/hands").json()["hands"][0]
    assert state["last_hand"]["runout"] == entry["runout"]


def test_hand_history_entry_includes_showdown_hand_descriptions():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    _play_to_first_hand_completion(table_id)

    entry = client.get(f"/tables/{table_id}/hands").json()["hands"][0]
    assert set(entry["hand_descriptions"].keys()) == set(entry["revealed_hands"].keys())
    assert entry["hand_descriptions"], "a checked-down hand should reach a real showdown"
    assert all(isinstance(v, str) and v for v in entry["hand_descriptions"].values())


def test_hand_descriptions_empty_when_the_hand_ends_by_fold():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    state = client.get(f"/tables/{table_id}/state").json()
    folder = state["hand"]["current_actor"]
    client.post(f"/tables/{table_id}/actions", json={"player_id": folder, "action_type": "FOLD"})

    entry = client.get(f"/tables/{table_id}/hands").json()["hands"][0]
    assert entry["hand_descriptions"] == {}


def test_last_hand_hand_descriptions_match_the_history_entry():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)

    _play_to_first_hand_completion(table_id)

    state = client.get(f"/tables/{table_id}/state").json()
    entry = client.get(f"/tables/{table_id}/hands").json()["hands"][0]
    assert state["last_hand"]["hand_descriptions"] == entry["hand_descriptions"]


def test_state_carries_display_names_for_seated_players():
    table_id = make_table(max_seats=2)
    p0, p1 = make_guest("Ann"), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    names = client.get(f"/tables/{table_id}/state").json()["display_names"]
    assert names[p0] == "Ann"
    assert names[p1].startswith("Guest-")


def test_guest_display_name_is_trimmed_and_capped():
    resp = client.post("/guest", json={"display_name": "  A  very\n long name that keeps going and going  "})
    name = resp.json()["display_name"]
    assert "\n" not in name and not name.startswith(" ")
    assert len(name) <= 24
    blank = client.post("/guest", json={"display_name": "   "}).json()["display_name"]
    assert blank.startswith("Guest-")


def _three_way_all_in_side_pot_table(monkeypatch, seed: int):
    """
    3 seats through the real API: one short stack (10) and two 40s, all
    in preflop. The short stack can only win the main pot (30); the side
    pot (60) is between the two big stacks. `seed` fixes the shuffle.
    """
    import random as _random
    import api as api_module

    real_create = api_module.Tournament.create.__func__

    def create(cls, *args, **kwargs):
        kwargs["rng"] = _random.Random(seed)
        t = real_create(cls, *args, **kwargs)
        short = kwargs.get("player_ids", args[0] if args else None)[0]
        t.stacks[short] = 10
        return t

    monkeypatch.setattr(api_module.Tournament, "create", classmethod(create))
    table_id = make_table(max_seats=3, starting_stack=40)
    players = [make_guest(n) for n in ("Short", "Big1", "Big2")]
    for p in players:
        join(table_id, p)
    assert start(table_id).status_code == 200
    for _ in range(6):
        state = client.get(f"/tables/{table_id}/state").json()
        if state["hands_completed"] >= 1:
            break
        actor = state["hand"]["current_actor"]
        resp = client.post(f"/tables/{table_id}/actions",
                           json={"player_id": actor, "action_type": "ALL_IN", "amount": 0})
        assert resp.status_code == 200, resp.text
    history = client.get(f"/tables/{table_id}/hands").json()
    return players, history["hands"][0]


def test_side_pot_with_different_winners_through_api_and_history(monkeypatch):
    """
    POLISH_PLAN Phase 1: a forced short-stack all-in producing a main and
    a side pot won by different players, checked end to end through the
    API and the hand-history entry (not just side_pots.py in isolation).
    Seeds are searched deterministically for a deal where the short
    stack wins the main pot, so the test does not depend on luck.
    """
    for seed in range(200):
        monkeypatch.undo()
        players, hand = _three_way_all_in_side_pot_table(monkeypatch, seed)
        short, big1, big2 = players
        pots = hand["pots"]
        if len(pots) == 2 and pots[0]["winners"] == [short]:
            break
    else:
        pytest.fail("no seed in range gave the short stack the main pot")

    main, side = pots
    assert main["amount"] == 30 and sorted(main["eligible"]) == sorted(players)
    assert side["amount"] == 60 and sorted(side["eligible"]) == sorted([big1, big2])
    assert short not in side["winners"]
    # Payouts agree with the per-pot winners.
    expected = {}
    for pot in pots:
        share = pot["amount"] // len(pot["winners"])
        for w in pot["winners"]:
            expected[w] = expected.get(w, 0) + share
    assert sum(hand["payouts"].values()) == 90
    for pid, amt in expected.items():
        assert abs(hand["payouts"][pid] - amt) <= 1  # odd chip on a split
    assert set(hand["revealed_hands"]) == set(players)


def test_hand_history_reports_how_many_hands_are_retained():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)
    _play_to_first_hand_completion(table_id)
    data = client.get(f"/tables/{table_id}/hands?limit=1").json()
    assert data["hands_retained"] == 1 and data["total_hands_played"] == 1
    assert len(data["hands"][0]["pots"]) == 1


# ---------------------------------------------------------------------------
# Demo protection (ledger step S4): rate limits, caps, idle cleanup
# ---------------------------------------------------------------------------

def test_rate_limit_refuses_a_burst_of_new_tables_with_429():
    import api as api_module
    api_module.RATE_LIMITER.enabled = True
    allowed, _window = api_module.demo_limits.RATE_LIMITS["table"]
    codes = [
        client.post("/tables", json={"max_seats": 2}, headers={"X-Forwarded-For": "203.0.113.7"}).status_code
        for _ in range(allowed + 1)
    ]
    assert codes[:allowed] == [200] * allowed
    assert codes[-1] == 429
    # A different client is unaffected.
    other = client.post("/tables", json={"max_seats": 2}, headers={"X-Forwarded-For": "203.0.113.8"})
    assert other.status_code == 200


def test_rate_limiter_window_resets():
    from demo_limits import RateLimiter
    now = [0.0]
    rl = RateLimiter({"x": (2, 10)}, clock=lambda: now[0])
    assert rl.check("a", "x") is None and rl.check("a", "x") is None
    assert rl.check("a", "x") is not None
    now[0] = 10.5
    assert rl.check("a", "x") is None


def test_static_app_and_health_are_never_rate_limited():
    from demo_limits import bucket_for
    assert bucket_for("GET", "/app/") is None
    assert bucket_for("GET", "/health") is None
    assert bucket_for("POST", "/tables/abc/actions") == "action"
    assert bucket_for("GET", "/tables/abc/state") == "read"


def test_table_size_and_stack_are_capped():
    assert client.post("/tables", json={"max_seats": 11}).status_code == 400
    assert client.post("/tables", json={"max_seats": 2, "starting_stack": 5}).status_code == 400
    assert client.post("/tables", json={"max_seats": 2, "starting_stack": 10_000_000}).status_code == 400


def test_open_table_cap_returns_503(monkeypatch):
    import api as api_module
    monkeypatch.setattr(api_module.demo_limits, "MAX_OPEN_TABLES", len(api_module.TABLES))
    resp = client.post("/tables", json={"max_seats": 2})
    assert resp.status_code == 503


def test_idle_tables_and_unseated_guests_are_cleaned_up():
    import api as api_module
    table_id = make_table(max_seats=2)
    seated, loose = make_guest(), make_guest()
    join(table_id, seated)
    later = time.time() + api_module.demo_limits.TABLE_IDLE_SECONDS + api_module.demo_limits.GUEST_IDLE_SECONDS + 1
    # Touching the table keeps it; an untouched one goes.
    api_module.TABLES[table_id].last_activity = later - 5
    stale_id = make_table(max_seats=2)
    api_module._cleanup_idle(now=later)
    assert table_id in api_module.TABLES
    assert stale_id not in api_module.TABLES
    assert seated in api_module.GUESTS
    assert loose not in api_module.GUESTS


def test_analytics_includes_both_reference_baselines_and_showdown_count():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)
    _play_to_first_hand_completion(table_id)
    data = client.get(f"/tables/{table_id}/analytics").json()
    for key in ("standard_holdem_baseline", "holdem_plus_baseline"):
        assert abs(sum(data[key].values()) - 1) < 1e-9
    # Best 5 of 8 makes high card rarer and flushes commoner than best 5 of 7.
    assert data["holdem_plus_baseline"]["HIGH_CARD"] < data["standard_holdem_baseline"]["HIGH_CARD"]
    assert data["holdem_plus_baseline"]["FLUSH"] > data["standard_holdem_baseline"]["FLUSH"]
    assert data["showdown_hands_recorded"] in (0, 2)  # checked down to showdown (2 hands) or won by a fold (0)


def test_analytics_page_is_served():
    resp = client.get("/app/analytics.html")
    assert resp.status_code == 200 and "Table stats" in resp.text


def test_operator_page_and_its_numbers_are_served():
    page = client.get("/app/operator.html")
    assert page.status_code == 200 and "dealing procedure" in page.text
    assert "operator-numbers.json" in page.text
    data = client.get("/app/operator-numbers.json").json()
    assert [r["category"] for r in data["rows"]][0] == "HIGH_CARD"
    assert abs(sum(r["holdem_pct"] for r in data["rows"]) - 100) < 0.1
    assert abs(sum(r["plus_pct"] for r in data["rows"]) - 100) < 0.1
    # The Hold'em estimate must land on the exact best-5-of-7 frequencies, or the simulation is off.
    for r in data["rows"]:
        assert abs(r["holdem_pct"] - r["holdem_exact_pct"]) < 0.15, r
    # Card budget: 3 per player + 5 board + 4 burns, never more than a deck.
    assert data["cards_used"]["10"] == 39 <= 52


def test_operator_page_stays_public_safe():
    # The operator page is public: rules, dealing, math and links only.
    text = client.get("/app/operator.html").text.lower()
    for word in ("dealer assist", "pricing", "partner", "contact us", "license fee"):
        assert word not in text


def test_last_hand_reports_stacks_before_the_pot_is_paid():
    # Both all in for 10: once the betting is over both stacks are 0, whatever the result.
    table_id = make_table(max_seats=2, starting_stack=10)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)
    actor = client.get(f"/tables/{table_id}/state").json()["hand"]["current_actor"]
    other = p1 if actor == p0 else p0
    client.post(f"/tables/{table_id}/actions", json={"player_id": actor, "action_type": "ALL_IN"})
    last = client.post(
        f"/tables/{table_id}/actions", json={"player_id": other, "action_type": "ALL_IN"}
    ).json()["last_hand"]
    assert last["stacks_before_payout"] == {p0: 0, p1: 0}
    assert sum(last["payouts"].values()) == 20


def test_stacks_before_payout_after_a_preflop_fold():
    table_id = make_table(max_seats=2, starting_stack=1000)
    p0, p1 = make_guest(), make_guest()
    join(table_id, p0)
    join(table_id, p1)
    start(table_id)
    hand = client.get(f"/tables/{table_id}/state").json()["hand"]
    folder = hand["current_actor"]
    folder_bet = next(p["bet_this_street"] for p in hand["players"] if p["player_id"] == folder)
    last = client.post(
        f"/tables/{table_id}/actions", json={"player_id": folder, "action_type": "FOLD"}
    ).json()["last_hand"]
    assert last["stacks_before_payout"][folder] == 1000 - folder_bet


def test_rate_limits_can_be_switched_off_for_local_runs(monkeypatch):
    from demo_limits import RateLimiter

    monkeypatch.setenv("HOLDEM_PLUS_RATE_LIMITS", "off")
    assert RateLimiter().enabled is False
    monkeypatch.delenv("HOLDEM_PLUS_RATE_LIMITS")
    assert RateLimiter().enabled is True


def test_strategy_guide_has_the_short_stack_section_and_its_data():
    page = client.get("/app/strategy.html").text
    assert 'id="pushfold"' in page and "fold-equity.json" in page
    data = client.get("/app/fold-equity.json").json()
    assert data["meta"]["model"] == "push-or-fold" and data["meta"]["game"] == "holdem_plus"
    for stack in data["stacks"].values():
        assert sorted(int(p) for p in stack) == list(range(2, 11))


# ---------------------------------------------------------------------------
# Guest tokens (audit 2026-12, H2/H4): a player_id is public, so it is not
# enough to see that player's hole cards or act for them.
# ---------------------------------------------------------------------------

def _started_heads_up_table():
    p0, p1 = make_guest(), make_guest()
    tid = make_table(max_seats=2)
    join(tid, p0)
    join(tid, p1)
    assert start(tid).status_code == 200
    return tid, p0, p1


def test_guest_creation_returns_a_secret_token():
    body = client.post("/guest", json={}).json()
    assert len(body["token"]) >= 24
    assert body["token"] != body["player_id"]


def test_spectator_cannot_read_a_seated_players_hole_cards_by_passing_their_id():
    tid, p0, p1 = _started_heads_up_table()
    bare = TestClient(app)
    public = bare.get(f"/tables/{tid}/state").json()
    assert p0 in public["seated_players"]  # the id is public ...
    resp = bare.get(f"/tables/{tid}/state", params={"player_id": p0})
    assert resp.status_code == 403  # ... but not a credential
    wrong = bare.get(f"/tables/{tid}/state", params={"player_id": p0},
                     headers={"X-Guest-Token": TOKENS[p1]})
    assert wrong.status_code == 403
    own = bare.get(f"/tables/{tid}/state", params={"player_id": p0},
                   headers={"X-Guest-Token": TOKENS[p0]}).json()
    me = next(p for p in own["hand"]["players"] if p["player_id"] == p0)
    assert me["hole_cards"] is not None


def test_nobody_can_act_join_rabbit_hunt_or_vote_as_another_player():
    tid, p0, p1 = _started_heads_up_table()
    bare = TestClient(app)
    actor = bare.get(f"/tables/{tid}/state").json()["hand"]["current_actor"]
    other = p1 if actor == p0 else p0
    for headers in ({}, {"X-Guest-Token": TOKENS[other]}):
        resp = bare.post(f"/tables/{tid}/actions", json={"player_id": actor, "action_type": "FOLD"}, headers=headers)
        assert resp.status_code == 403
        assert bare.post(f"/tables/{tid}/rabbit-hunt", json={"player_id": actor}, headers=headers).status_code == 403
        assert bare.post(f"/tables/{tid}/feedback", json={"player_id": actor, "thumbs_up": True},
                         headers=headers).status_code == 403
    fresh = make_guest()
    t2 = make_table()
    assert bare.post(f"/tables/{t2}/join", json={"player_id": fresh}).status_code == 403
    # the hand is untouched
    assert bare.get(f"/tables/{tid}/state").json()["hand"]["current_actor"] == actor


def test_websocket_as_a_player_needs_that_players_token():
    tid, p0, p1 = _started_heads_up_table()
    bare = TestClient(app)
    for url in (f"/ws/tables/{tid}?player_id={p0}", f"/ws/tables/{tid}?player_id={p0}&token={TOKENS[p1]}"):
        with bare.websocket_connect(url) as ws:
            msg = ws.receive_json()
            assert msg["type"] == "error" and "token" in msg["message"]
    with bare.websocket_connect(f"/ws/tables/{tid}?player_id={p0}&token={TOKENS[p0]}") as ws:
        msg = ws.receive_json()
        me = next(p for p in msg["hand"]["players"] if p["player_id"] == p0)
        assert me["hole_cards"] is not None


def test_websocket_rejects_non_object_and_bad_amount_messages_without_dropping():
    tid, p0, p1 = _started_heads_up_table()
    with client.websocket_connect(f"/ws/tables/{tid}?player_id={p0}") as ws:
        ws.receive_json()
        ws.send_json([1, 2, 3])
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "action", "action_type": "BET", "amount": "lots"})
        assert ws.receive_json()["type"] == "error"
        ws.send_json({"type": "nonsense"})
        assert ws.receive_json()["type"] == "error"  # still connected


def test_live_hands_shuffle_with_the_system_csprng():
    import random as _random
    from orchestrator import Hand, Tournament
    hand = Hand([("a", 100), ("b", 100)], 0, 1, 2)
    assert isinstance(hand.rng, _random.SystemRandom)
    assert isinstance(Tournament.create(["a", "b"], 100, 2).rng, _random.SystemRandom)


def test_a_guest_token_in_a_websocket_url_is_not_written_to_the_server_log():
    """A real uvicorn, because it is uvicorn that logs the URL."""
    import json
    import os
    import socket
    import subprocess
    import sys
    import urllib.request

    from websockets.sync.client import connect

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    server = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "api:app", "--host", "127.0.0.1", "--port", str(port)],
        cwd=os.path.dirname(os.path.abspath(__file__)), env={**os.environ, "HOLDEM_PLUS_DB": ""},
        stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    base = f"http://127.0.0.1:{port}"

    def post(path, body):
        request = urllib.request.Request(base + path, json.dumps(body).encode(), {"Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=5) as response:
            return json.load(response)

    try:
        for _ in range(100):
            try:
                urllib.request.urlopen(base + "/health", timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)
        guest = post("/guest", {})
        table = post("/tables", {"max_seats": 2, "starting_stack": 40})
        url = f"ws://127.0.0.1:{port}/ws/tables/{table['table_id']}?player_id={guest['player_id']}"
        with connect(f"{url}&token={guest['token']}") as ws:
            assert json.loads(ws.recv(timeout=5))["type"] == "state"
    finally:
        server.terminate()
        output = server.communicate(timeout=10)[0]
    assert "token=hidden" in output, output
    assert guest["token"] not in output
