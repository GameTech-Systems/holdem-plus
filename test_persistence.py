"""
The optional on-disk copy of games (persistence.py, ledger step S16). A
"restart" here empties everything api.py holds in memory and reads the file
back, which is what a new process does at startup.
"""

import random
import sqlite3

import pytest

import api
import persistence
from test_api import TOKENS, client, join, make_guest, make_table, start
from test_multitable import (
    check_invariants, make_multi_game, play_one_action, play_to_the_end, state,
)


@pytest.fixture
def store(tmp_path, monkeypatch):
    opened = persistence.Store(str(tmp_path / "games.db"))
    monkeypatch.setattr(api, "STORE", opened)
    monkeypatch.setattr(api, "TABLES", {})
    monkeypatch.setattr(api, "GUESTS", {})
    monkeypatch.setattr(api, "GUEST_CREATED", {})
    monkeypatch.setattr(api, "GUEST_TOKEN_HASHES", {})
    yield opened
    api.STORE.close()


def restart():
    path = api.STORE.path
    api.STORE.close()
    api.TABLES.clear()
    api.GUESTS.clear()
    api.GUEST_CREATED.clear()
    api.GUEST_TOKEN_HASHES.clear()
    api.STORE = persistence.Store(path)
    api._restore()


def everything(game):
    """All that anyone can read about a game."""
    def read(*args, **kwargs):
        view = state(game, *args, **kwargs)
        # The time of day, and when the blinds go up: later by as long as the server was down.
        del view["server_time"]
        if view.get("hand"):
            del view["blinds"]["next_at"]
        return view

    session = api.TABLES[game]
    views = {None: read()}
    for table in views[None]["tables"]:
        views[table["table"]] = read(table=table["table"])
    for pid in session.player_ids:
        views[pid] = read(pid)
    return (
        views,
        client.get(f"/tables/{game}/hands?limit=500").json(),
        client.get(f"/tables/{game}/analytics").json(),
    )


def check_or_call(game):
    """The quiet move, so that nobody can be knocked out."""
    actor = state(game)["hand"]["current_actor"]
    legal = state(game, actor)["hand"]["legal_actions"]
    kind = "CHECK" if "CHECK" in legal else "CALL"
    assert client.post(f"/tables/{game}/actions", json={"player_id": actor, "action_type": kind}).status_code == 200


def test_persistence_is_off_unless_a_file_is_named(monkeypatch, tmp_path):
    monkeypatch.delenv("HOLDEM_PLUS_DB", raising=False)
    assert persistence.open_from_env() is None
    monkeypatch.setenv("HOLDEM_PLUS_DB", str(tmp_path / "x.db"))
    opened = persistence.open_from_env()
    assert opened is not None
    opened.close()


def test_health_says_whether_games_are_kept(store):
    assert client.get("/health").json()["persistence"] is True


@pytest.mark.parametrize("players,size", [(3, 3), (7, 3)])
def test_a_game_reads_the_same_after_a_restart_and_plays_on(store, players, size):
    rng = random.Random(players)
    game, ids = make_multi_game(players, size, 30)
    voter = ids[0]
    client.post(f"/tables/{game}/feedback", json={"player_id": voter, "thumbs_up": True})
    for move in range(60):
        if state(game)["status"] == "complete":
            break
        play_one_action(game, rng)
        if move % 7 == 3:  # in the middle of hands, wherever that falls
            before = everything(game)
            restart()
            assert everything(game) == before
            check_invariants(game, players, 30)
    if state(game)["status"] != "complete":
        play_to_the_end(game, players, 30, rng)
    before = everything(game)
    restart()
    assert everything(game) == before
    assert state(game)["status"] == "complete"


def test_live_hands_keep_their_shared_objects(store):
    game, ids = make_multi_game(6, 3)
    restart()
    for hand in api.TABLES[game].tournament.hands_by_table.values():
        assert hand.flow.players is hand.player_states
        assert hand.flow.current_round.players is hand.player_states


def test_tokens_still_work_and_are_not_on_disk(store):
    game = make_table(3)
    ids = [make_guest("Ann"), make_guest("Bo")]
    for pid in ids:
        join(game, pid)
    restart()  # also with a table that has not started
    assert state(game)["seated_players"] == ids
    assert start(game).status_code == 200
    restart()
    assert state(game, ids[0])["hand"] is not None
    wrong = client.get(f"/tables/{game}/state", params={"player_id": ids[0]},
                       headers={"X-Guest-Token": TOKENS[ids[1]]})
    assert wrong.status_code == 403
    on_disk = "\n".join(sqlite3.connect(store.path).iterdump())
    for pid in ids:
        assert TOKENS[pid] not in on_disk
    assert "testclient" not in on_disk  # the caller's address


def test_blind_clock_does_not_run_while_the_server_is_down(store, monkeypatch):
    real = api.time.time
    now = [real()]
    monkeypatch.setattr(api.time, "time", lambda: now[0])
    game, _ = make_multi_game(2, 2)
    now[0] += 100
    play_one_action(game, random.Random(0))
    api._save(api.TABLES[game])
    now[0] += 3600  # down for an hour
    restart()
    assert now[0] - api.TABLES[game].started_at == pytest.approx(100)


def test_rabbit_hunt_can_be_bought_after_a_restart(store):
    for seed in range(200):
        rng = random.Random(seed)
        game, ids = make_multi_game(3, 3)
        for _ in range(12):
            play_one_action(game, rng)
            buyers = [p for p in ids if (state(game, p)["last_hand"] or {}).get("rabbit_hunt_eligible")]
            if buyers or state(game)["status"] == "complete":
                break
        else:
            continue
        if buyers:
            break
    assert buyers
    restart()
    bought = client.post(f"/tables/{game}/rabbit-hunt", json={"player_id": buyers[0]})
    assert bought.status_code == 200, bought.text
    restart()
    again = client.post(f"/tables/{game}/rabbit-hunt", json={"player_id": buyers[0]})
    assert again.status_code == 400
    hands = client.get(f"/tables/{game}/hands").json()["hands"]
    assert [b["player_id"] for h in hands for b in h["rabbit_hunts"]] == [buyers[0]]


def test_old_hands_leave_the_file_as_they_leave_the_log(store, monkeypatch):
    monkeypatch.setattr(api, "MAX_HAND_HISTORY", 3)
    game, _ = make_multi_game(3, 3, 200)
    while api.TABLES[game].hands_completed < 8:
        check_or_call(game)
    total = api.TABLES[game].hands_completed
    rows = sqlite3.connect(store.path).execute("SELECT seq FROM hands ORDER BY seq").fetchall()
    assert [r[0] for r in rows] == [total - 2, total - 1, total]
    records = len(api.TABLES[game].analytics.records)
    restart()
    assert len(api.TABLES[game].hand_history) == 3
    assert api.TABLES[game].hands_completed == total
    assert len(api.TABLES[game].analytics.records) == records == total


def test_removed_tables_and_guests_leave_the_file(store, monkeypatch):
    game = make_table(3)
    pid = make_guest()
    join(game, pid)
    api.TABLES[game].last_activity -= 3 * 60 * 60
    api.GUEST_CREATED[pid] -= 7 * 60 * 60
    make_guest()  # creating anything sweeps
    restart()
    assert game not in api.TABLES and pid not in api.GUESTS


def test_a_table_that_cannot_be_read_is_dropped_and_the_rest_load(store):
    good, _ = make_multi_game(2, 2)
    damaged, _ = make_multi_game(2, 2)
    older, _ = make_multi_game(2, 2)
    partial, _ = make_multi_game(2, 2)
    db = sqlite3.connect(store.path)
    db.execute("UPDATE games SET data = ? WHERE game_id = ?", ('{"i":0,"d":', damaged))
    # as if written before a field was added to PlayerState
    db.execute("UPDATE games SET data = replace(data, '\"folded\":', '\"gone\":') WHERE game_id = ?", (older,))
    db.execute("UPDATE games SET data = ? WHERE game_id = ?", ('{"i":0,"d":[]}', partial))  # valid, but empty
    db.commit()
    db.close()
    restart()
    assert set(api.TABLES) == {good}
    assert api.STORE.game_ids() == [good]


def test_only_known_classes_can_be_built():
    with pytest.raises(persistence.SnapshotError, match="Unknown class"):
        persistence.decode({"i": 0, "o": "Popen", "f": {}})

    class Stranger:
        pass

    with pytest.raises(persistence.SnapshotError, match="Cannot save"):
        persistence.encode([Stranger()])


def test_a_new_attribute_on_a_hand_is_noticed():
    """If Hand gains an attribute, persistence.py has to be told about it."""
    game, _ = make_multi_game(2, 2)
    hand = api._current_hand(api.TABLES[game])
    persistence.encode(hand)
    hand.something_new = 1
    with pytest.raises(persistence.SnapshotError, match="does not know about"):
        persistence.encode(hand)


def test_a_failed_write_does_not_stop_the_game(store, monkeypatch):
    game, _ = make_multi_game(3, 3, 500)

    def full_disk(*args, **kwargs):
        raise sqlite3.OperationalError("database or disk is full")

    save = api.STORE.save_game
    monkeypatch.setattr(api.STORE, "save_game", full_disk)
    while api.TABLES[game].hands_completed < 2:
        check_or_call(game)
    monkeypatch.setattr(api.STORE, "save_game", save)
    check_or_call(game)  # the hands missed meanwhile are written now
    before = everything(game)
    restart()
    assert everything(game) == before
