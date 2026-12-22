"""Audit round A3 (ledger S21) evidence script: a table freezes for good when the blinds alone end a hand's betting.

If posting a blind puts a player all in and nobody else has a decision, Hand() is already complete when it is dealt.
api.py settles a hand only inside the action handlers, and no action is possible, so the table never moves again.

Run from anywhere:  python3 tools/audit_a3/frozen_table.py [tournaments per stack size]
Set HP_ROOT to test another checkout. Writes nothing into the repository.
"""
import multiprocessing, os, sys
sys.path.insert(0, os.environ.get("HP_ROOT") or os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")))
import api
from fastapi.testclient import TestClient
from orchestrator import default_bot_action


def one_case():
    api.RATE_LIMITER.enabled = False
    c = TestClient(api.app)
    gs = [c.post("/guest", json={}).json() for _ in range(2)]
    head = lambda g: {"X-Guest-Token": g.get("token", "")}
    t = c.post("/tables", json={"max_seats": 2, "starting_stack": 40}).json()["table_id"]
    for g in gs:
        c.post(f"/tables/{t}/join", json={"player_id": g["player_id"]}, headers=head(g))
    c.post(f"/tables/{t}/start", json={"player_id": gs[0]["player_id"]}, headers=head(gs[0]))
    s = api.TABLES[t]
    a = c.get(f"/tables/{t}/state").json()["hand"]["current_actor"]          # button and small blind; big blind next hand
    b = next(g["player_id"] for g in gs if g["player_id"] != a)
    # Shortcut to a late heads-up spot: b has 1 chip behind its big blind, a has the rest. a calls, b folds, so b
    # keeps 1 chip and posts it as the small blind of the next hand, which puts b all in with nothing left to decide.
    hand = api._current_hand(s)
    hand._player(a).stack, hand._player(b).stack = 76, 1
    for pid, kind in ((a, "CALL"), (b, "FOLD")):
        g = next(g for g in gs if g["player_id"] == pid)
        r = c.post(f"/tables/{t}/actions", json={"player_id": pid, "action_type": kind}, headers=head(g))
        assert r.status_code == 200, r.text
    st = c.get(f"/tables/{t}/state").json()
    return c, t, gs, head, st


def play(stack):
    """A three-player table played through api.py's own hand-over steps, check or call every time. True if it froze."""
    s = api.TableSession("x", 3, stack, ["a", "b", "c"], "in_progress")
    s.tournament = api.Tournament.create(s.player_ids, stack, 3, blind_schedule=api.generate_default_schedule())
    api._advance_table(s)
    for _ in range(20000):
        if s.status == "complete":
            return False
        h = api._current_hand(s)
        if h.current_actor_id is None:
            return True
        a = default_bot_action(h, h.current_actor_id)
        h.apply_action(a.player_id, a.action_type, a.amount)
        api._advance_table(s)                    # exactly what the REST and WebSocket handlers do
    return None


if __name__ == "__main__":
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 100
    c, t, gs, head, st = one_case()
    h = st.get("hand")
    actor = h["current_actor"] if h else None
    print("one case over HTTP: status", st["status"], "| hand complete:", h and h["is_complete"], "| to act:", actor,
          "| stacks:", h and [p["stack"] for p in h["players"]])
    if actor:                                    # the short blind was settled and the next hand is waiting for this player
        g = next(g for g in gs if g["player_id"] == actor)
        r = c.post(f"/tables/{t}/actions", json={"player_id": actor, "action_type": "CALL"}, headers=head(g))
        print("  that player calls:", r.status_code)
    else:
        print("  nobody left to act: the tournament finished" if st["status"] == "complete" else "  FROZEN")
    with multiprocessing.Pool(4) as pool:
        for stack in (10, 40):
            r = pool.map(play, [stack] * n, chunksize=5)
            print(f"three players, {stack} chips each: {r.count(True)} of {n} tables froze, {r.count(False)} finished, {r.count(None)} still playing")
