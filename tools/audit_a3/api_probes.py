"""Audit round A3 (ledger S21) evidence script: API, WebSocket and rate-limit probes against the app in-process.

Run from anywhere:  python3 tools/audit_a3/api_probes.py
Writes nothing into the repository. Findings are recorded in docs/AUDIT_2026-12_A3.md.
"""
import json, os, random, sys, time
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, ROOT)
import api, demo_limits
from fastapi.testclient import TestClient

api.RATE_LIMITER.enabled = False
c = TestClient(api.app, raise_server_exceptions=False)


def guest():
    g = c.post("/guest", json={}).json()
    return g["player_id"], {"X-Guest-Token": g["token"]}, g["token"]


def table(n=2, seats=6, stack=100, start=True):
    gs = [guest() for _ in range(n)]
    t = c.post("/tables", json={"max_seats": seats, "starting_stack": stack}).json()["table_id"]
    for pid, h, _ in gs:
        assert c.post(f"/tables/{t}/join", json={"player_id": pid}, headers=h).status_code == 200
    if start:
        assert c.post(f"/tables/{t}/start", json={"player_id": gs[0][0]}, headers=gs[0][1]).status_code == 200
    return t, {pid: (h, tok) for pid, h, tok in gs}


def state(t, pid=None, g=None):
    return c.get(f"/tables/{t}/state", params={"player_id": pid} if pid else {}, headers=g[pid][0] if pid else {}).json()


def act(t, g, kind, amount=0):
    pid = state(t)["hand"]["current_actor"]
    r = c.post(f"/tables/{t}/actions", json={"player_id": pid, "action_type": kind, "amount": amount}, headers=g[pid][0])
    assert r.status_code == 200, r.text
    return pid


def passive(t, g):
    pid = state(t)["hand"]["current_actor"]
    act(t, g, "CHECK" if "CHECK" in state(t, pid, g)["hand"]["legal_actions"] else "CALL")


def to_street(t, g, board):
    while len(state(t)["hand"]["community_cards"]) < board:
        passive(t, g)


print("== 1. Rabbit Runner fee: does it stay paid once the next hand ends?")
t, g = table(3)
to_street(t, g, 4)
act(t, g, "BET", 2)
folder = act(t, g, "FOLD")
act(t, g, "FOLD")
total = lambda: sum(api.TABLES[t].tournament.stacks.values())
print("chips before the fee:", total())
print("rabbit hunt:", c.post(f"/tables/{t}/rabbit-hunt", json={"player_id": folder}, headers=g[folder][0]).json(), " chips after the fee:", total())
n = api.TABLES[t].hands_completed
while api.TABLES[t].hands_completed == n:
    act(t, g, "FOLD")
print("chips after the next hand ends:", total(), "(the fee came back)" if total() == 300 else "")

print("== 2. Rabbit Runner after a river fold: is the card sold already public?")
t, g = table(3)
to_street(t, g, 5)
act(t, g, "BET", 2)
folder = act(t, g, "FOLD")
seen = state(t)["hand"]["community_cards"]
act(t, g, "FOLD")
r = c.post(f"/tables/{t}/rabbit-hunt", json={"player_id": folder}, headers=g[folder][0]).json()
if "river" in r:
    print("board the folder already saw:", seen, " sold for", r["cost"], ":", r["river"], " already public:", r["river"][0] in seen)
else:
    print("refused after a river fold:", r["detail"])

print("== 3. WebSocket: malformed messages that end the connection instead of returning an error")
for label, send in [
    ("text that is not JSON", lambda ws: ws.send_text("hello")),
    ("binary frame", lambda ws: ws.send_bytes(b"\x00\x01")),
    ("action_type is a list", lambda ws: ws.send_json({"type": "action", "action_type": []})),
    ("amount is Infinity", lambda ws: ws.send_text('{"type":"action","action_type":"CALL","amount":Infinity}')),
    ("amount is 1e999", lambda ws: ws.send_text('{"type":"action","action_type":"CALL","amount":1e999}')),
    ("control: amount is text", lambda ws: ws.send_json({"type": "action", "action_type": "CALL", "amount": "abc"})),
]:
    t, g = table()
    pid = state(t)["hand"]["current_actor"]
    try:
        with c.websocket_connect(f"/ws/tables/{t}?player_id={pid}&token={g[pid][1]}") as ws:
            ws.receive_json()
            send(ws)
            print(f"  {label}: answered with {ws.receive_json()['type']}")
    except Exception as e:
        print(f"  {label}: connection ended, {type(e).__name__}")

print("== 4. WebSocket: one spectator's error goes to other spectators")
t, g = table()
with c.websocket_connect(f"/ws/tables/{t}") as a, c.websocket_connect(f"/ws/tables/{t}") as b:
    a.receive_json(), b.receive_json()
    a.send_json({"type": "junk"})
    a.receive_json()
    b.send_text("x")   # b's next message is its own error unless a's was sent to it too
    print("  the other spectator received first:", b.receive_json())

print("== 5. WebSocket seats: spectators can use up the sockets the players need")
t, g = table()
opened = []
for _ in range(demo_limits.MAX_SPECTATOR_SOCKETS):
    cm = c.websocket_connect(f"/ws/tables/{t}")
    cm.__enter__().receive_json()
    opened.append(cm)
pid = next(iter(g))
with c.websocket_connect(f"/ws/tables/{t}?player_id={pid}&token={g[pid][1]}") as ws:
    msg = ws.receive_json()
    print(f"  seated player connecting after {len(opened)} spectators:", msg.get("message", msg["type"]))
for cm in opened:
    cm.__exit__(None, None, None)

print("== 6. Actions that need no identity or no seat")
t, g = table(start=False)
stranger, h, _ = guest()
print("  /start by a stranger:", c.post(f"/tables/{t}/start", json={"player_id": stranger}, headers=h).status_code)
codes = {c.post(f"/tables/{t}/feedback", json={"player_id": stranger, "thumbs_up": True}, headers=h).status_code for _ in range(25)}
print("  25 votes from one guest who is not seated:", codes, "thumbs_up =", api.TABLES[t].analytics.thumbs_up)

print("== 7. Size limits on request bodies")
t0 = time.time()
r = c.post("/guest", content=b'{"display_name":"' + b"a" * 20_000_000 + b'"}', headers={"content-type": "application/json"})
print(f"  20 MB POST /guest: {r.status_code} in {time.time() - t0:.1f}s")

print("== 8. Can one client hold every table slot? (limits on, as deployed)")
api.TABLES.clear()
now = [0.0]
api.RATE_LIMITER = demo_limits.RateLimiter(clock=lambda: now[0])
api.RATE_LIMITER.enabled = True
made = 0
while made < demo_limits.MAX_OPEN_TABLES + 10:
    r = c.post("/tables", json={})
    if r.status_code == 200:
        made += 1
    elif r.status_code == 429:
        now[0] += 60
    else:
        break
print(f"  one address asked for {made} tables in {now[0] / 60:.0f} minutes and holds {len(api.TABLES)}; last answer {r.status_code}")
api.TABLES.clear()
api.RATE_LIMITER.enabled = False

print("== 9. Cost of GET /hands (every hand is re-evaluated on every read)")
t, g = table(10, 10, 100_000)
s = api.TABLES[t]
while s.hands_completed < 25:
    passive(t, g)
t0 = time.time()
size = len(c.get(f"/tables/{t}/hands", params={"limit": 25}).content)
dt = time.time() - t0
print(f"  25 ten-handed showdowns: {dt:.3f}s, {size / 1024:.0f} KB; at the 500-hand cap about {dt * 500 / 25:.1f}s per request")

print("== 10. Hidden cards: random play, every viewer, every step of the first hand at 60 tables")
rnd, leaks, looks = random.Random(3), 0, 0
for _ in range(60):
    t, g = table(rnd.randint(2, 6), 6, rnd.choice([10, 40, 300]))
    s = api.TABLES[t]
    hand = api._current_hand(s)
    while s.hands_completed == 0:
        for viewer in [None, *g]:
            text = json.dumps(state(t, viewer, g))
            public = {str(x) for x in hand.community_cards}
            own = {str(x) for p in hand.player_states if p.player_id == viewer for x in p.hole_cards}
            hidden = {str(x) for x in hand.deck + hand.burned_cards + [hand._fourth_street_card, hand._fifth_street_card] if x} | \
                     {str(x) for p in hand.player_states for x in p.hole_cards}
            hidden -= public | own
            looks += 1
            leaks += any(f'"{x}"' in text for x in hidden)
        pid = hand.current_actor_id
        kind = rnd.choice([a.name for a in hand.legal_actions(pid) if a.name not in ("BET", "RAISE")])
        act(t, g, kind)
print(f"  {looks} payloads read, {leaks} showed a card the viewer should not see")

print("== 11. Response headers and public docs")
r = c.get("/app/")
print("  security headers present:", [h for h in ("content-security-policy", "x-frame-options", "x-content-type-options", "strict-transport-security", "referrer-policy") if h in r.headers], " /docs:", c.get("/docs").status_code)
