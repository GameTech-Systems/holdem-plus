#!/usr/bin/env python3
"""
Records the fixtures the table client's reveal tests play back.

Every payload comes from the real API (FastAPI's TestClient): what the viewer's WebSocket was pushed, in order,
plus the REST answers the client needs on the way to the table. Nothing is typed by hand. Only the randomness is
pinned (deck, seats, ids), so the same seeds give the same files.

    python3 tools/client_tests/record_fixtures.py            # write fixtures/*.json
    python3 tools/client_tests/record_fixtures.py --check    # fail if the committed files differ from a new run

test_reveal_fixtures.py runs --check, so a change to the shape of /state cannot leave stale fixtures behind.
"""

import argparse
import contextlib
import hashlib
import itertools
import json
import os
import random
import sys
import time
import uuid
from pathlib import Path

HERE = Path(__file__).resolve().parent
FIXTURES = HERE / "fixtures"
sys.path.insert(0, str(HERE.parent.parent))

os.environ["HOLDEM_PLUS_RATE_LIMITS"] = "off"
os.environ.pop("HOLDEM_PLUS_DB", None)

import secrets  # noqa: E402

from fastapi.testclient import TestClient  # noqa: E402

import api  # noqa: E402
from hand_evaluator import evaluate_best_of  # noqa: E402
from poker_types import full_deck  # noqa: E402

NAMES = ["Ann", "Bo", "Cy"]  # Ann is the viewer: the browser the fixtures are played to
CARDS = {str(c): c for c in full_deck()}


class Table:
    """One game through the API, keeping every state the viewer's socket was pushed."""

    def __init__(self, client, players):
        self.client = client
        self.ids, self.tokens, self.guests = {}, {}, {}
        for name in NAMES[:players]:
            guest = self._post("/guest", {"display_name": name})
            self.ids[name] = guest["player_id"]
            self.tokens[guest["player_id"]] = guest["token"]
            self.guests[name] = guest
        self.names = {pid: name for name, pid in self.ids.items()}
        self.viewer = self.ids["Ann"]
        self.table = self._post("/tables", {"max_seats": 6, "starting_stack": 40})
        self.table_id = self.table["table_id"]
        for pid in self.ids.values():
            self._post(f"/tables/{self.table_id}/join", {"player_id": pid}, pid)
        self.states = []
        self.socket = None

    def _post(self, url, body, pid=None):
        headers = {"X-Guest-Token": self.tokens[pid]} if pid else {}
        response = self.client.post(url, json=body, headers=headers)
        assert response.status_code == 200, f"{url}: {response.status_code} {response.text}"
        return response.json()

    def state(self, pid=None):
        pid = pid or self.viewer
        response = self.client.get(
            f"/tables/{self.table_id}/state?player_id={pid}", headers={"X-Guest-Token": self.tokens[pid]}
        )
        assert response.status_code == 200, response.text
        return response.json()

    def start(self):
        self._post(f"/tables/{self.table_id}/start", {"player_id": self.viewer}, self.viewer)

    @contextlib.contextmanager
    def watching(self):
        url = f"/ws/tables/{self.table_id}?player_id={self.viewer}&token={self.tokens[self.viewer]}"
        with self.client.websocket_connect(url) as socket:
            self.socket = socket
            self.states.append(socket.receive_json())
            try:
                yield
            finally:
                self.socket = None

    def act(self, choose):
        """One decision by whoever is to act. choose(name, legal_actions) returns (action, amount)."""
        actor = self.state()["hand"]["current_actor"]
        legal = self.state(actor)["hand"]["legal_actions"]
        action, amount = choose(self.names[actor], legal)
        self._post(
            f"/tables/{self.table_id}/actions", {"player_id": actor, "action_type": action, "amount": amount}, actor
        )
        # The server pushes a socket its view only when that view changed.
        if self.socket is not None:
            now = {"type": "state", **self.state()}
            if now != self.states[-1]:  # the clock is stopped (pinned), so server_time is always the same
                self.states.append(self.socket.receive_json())

    def finish_hand(self, choose):
        done = self.state()["hands_completed"]
        while self.state()["hands_completed"] == done:
            self.act(choose)

    def hands(self):
        return self.client.get(f"/tables/{self.table_id}/hands?limit=5&table=T1").json()


def passive(_name, legal):
    return ("CHECK", 0) if "CHECK" in legal else ("CALL", 0)


def shove(_name, legal):
    if "ALL_IN" in legal:
        return ("ALL_IN", 0)
    return passive(_name, legal)


def shove_but_cy_folds(name, legal):
    return ("FOLD", 0) if name == "Cy" else shove(name, legal)


def raise_to(amount):
    """Raises to `amount` if nobody has raised yet, otherwise calls or checks."""
    raised = []

    def choose(name, legal):
        if not raised and "RAISE" in legal:
            raised.append(name)
            return ("RAISE", amount)
        return passive(name, legal)

    return choose


def winners(last_hand):
    return sorted(pid for pid, amount in last_hand["payouts"].items() if amount > 0)


def plus_card_wins(last_hand):
    """True if the only winner's hand is stronger for holding the third card than without it."""
    won = winners(last_hand)
    if len(won) != 1:
        return False
    hole = [CARDS[c] for c in last_hand["revealed_hands"][won[0]]]
    board = [CARDS[c] for c in last_hand["community_cards"]]
    return evaluate_best_of(hole + board) > evaluate_best_of(hole[:2] + board)


# ---------------------------------------------------------------------------
# The scenarios. Each returns the fixture's extra fields after checking that the seed still produces the situation
# it is named for; a change to the engine's dealing order fails here rather than quietly testing something else.
# ---------------------------------------------------------------------------

def showdown(t):
    """Heads-up, checked down to a showdown that the third card decides."""
    t.start()
    with t.watching():
        t.finish_hand(passive)
    last = t.states[-1]["last_hand"]
    assert len(last["revealed_hands"]) == 2 and plus_card_wins(last)


def all_in(t):
    """Three players: two all in before the flop, one folds. Then one more action in the next hand."""
    t.start()
    with t.watching():
        t.finish_hand(shove_but_cy_folds)
        reveal_at = len(t.states) - 1
        t.act(passive)
    last = t.states[reveal_at]["last_hand"]
    assert set(last["revealed_hands"]) == {t.ids["Ann"], t.ids["Bo"]} and len(winners(last)) == 1
    assert [s["street"] for s in last["runout"]] == [
        "DEAL_FLOP", "DEAL_THIRD_HOLE_CARD", "REVEAL_FOURTH_STREET", "REVEAL_FIFTH_STREET"
    ]
    assert t.states[reveal_at]["hand"] and t.states[-1]["last_hand"]["hand_number"] == last["hand_number"]
    return {"reveal_at": reveal_at}


def side_pot(t):
    """One hand to make the stacks unequal, then all three all in with two different pot winners."""
    t.start()
    t.finish_hand(raise_to(10))
    with t.watching():  # joins after hand 1, so that hand is only a banner
        t.finish_hand(shove)
    last = t.states[-1]["last_hand"]
    assert len(last["revealed_hands"]) == 3 and len(winners(last)) == 2 and t.states[-1]["hand"]
    assert t.hands()["hands"][0]["pots"][1:], "no side pot"


def fold(t):
    """A bet on the flop and a fold: nothing to reveal."""
    t.start()
    with t.watching():
        t.act(passive)
        t.act(passive)
        t.act(lambda _name, _legal: ("BET", 4))
        t.act(lambda _name, _legal: ("FOLD", 0))
    last = t.states[-1]["last_hand"]
    assert not last["revealed_hands"] and last["folded_players"] and len(last["community_cards"]) == 3


def two_hands(t):
    """Hand 1 leaves a player with one chip; hand 2 is all in as it is dealt, so one push covers both hands."""
    t.start()
    with t.watching():
        t.finish_hand(raise_to(39))
    last = t.states[-1]["last_hand"]
    assert last["hand_number"] == 2 and last["previous_hand_number"] == 1 and t.states[-1]["hand"]
    hands = t.hands()
    assert [h["hand_number"] for h in hands["hands"]] == [2, 1]
    assert all(h["revealed_hands"] for h in hands["hands"])
    return {"hands": hands}


SCENARIOS = {
    "showdown": (2, showdown, 1),
    "all_in": (3, all_in, 0),
    "side_pot": (3, side_pot, 163),
    "fold": (2, fold, 0),
    "two_hands": (2, two_hands, 1),
}


@contextlib.contextmanager
def pinned(name, seed):
    """Seeds the game's RNG and numbers its ids and tokens, then puts everything back."""
    count = itertools.count(1)
    originals = (uuid.uuid4, secrets.token_urlsafe, api.Tournament.__dict__["create"], time.time)
    create = api.Tournament.create
    uuid.uuid4 = lambda: uuid.UUID(hex=hashlib.sha256(f"{name}-{next(count)}".encode()).hexdigest()[:32])
    secrets.token_urlsafe = lambda _n=None: f"fixture-token-{next(count)}"
    time.time = lambda: 1_000_000_000.0  # nobody's time to act runs out while a scenario plays
    api.Tournament.create = lambda **kwargs: create(**kwargs, rng=random.Random(seed))
    try:
        yield
    finally:
        uuid.uuid4, secrets.token_urlsafe, api.Tournament.create, time.time = originals


def record(name, seed=None):
    players, scenario, default_seed = SCENARIOS[name]
    seed = default_seed if seed is None else seed
    with pinned(name, seed), TestClient(api.app) as client:
        table = Table(client, players)
        extra = scenario(table) or {}
    return {
        "about": scenario.__doc__,
        "seed": seed,
        "players": table.ids,
        "guest": table.guests["Ann"],
        "table": table.table,
        "states": table.states,
        **extra,
    }


def dumps(fixture):
    """One state to a line, so a diff shows which push changed."""
    states = ",\n".join("  " + json.dumps(s, separators=(",", ":")) for s in fixture["states"])
    head = json.dumps({k: v for k, v in fixture.items() if k != "states"}, indent=1)
    return head[:-2] + ',\n "states": [\n' + states + "\n ]\n}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__.strip().splitlines()[0])
    parser.add_argument("--check", action="store_true", help="compare with the committed fixtures instead of writing")
    args = parser.parse_args()
    stale = []
    for name in SCENARIOS:
        text = dumps(record(name))
        path = FIXTURES / f"{name}.json"
        if args.check:
            if not path.exists() or json.loads(path.read_text()) != json.loads(text):
                stale.append(path.name)
        else:
            FIXTURES.mkdir(exist_ok=True)
            path.write_text(text)
            print(f"wrote {path.relative_to(HERE.parent.parent)}")
    if stale:
        print("stale fixtures (run python3 tools/client_tests/record_fixtures.py): " + ", ".join(stale))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
