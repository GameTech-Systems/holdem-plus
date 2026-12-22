"""Audit round A1 (ledger S19) evidence script. H5/H6: malformed WebSocket messages, WebSocket connection count, oversized bodies.

Run from anywhere:  python3 tools/audit_a1/api_websocket_and_size_limits.py
Writes nothing into the repository. Findings are recorded in docs/AUDIT_2026-12.md.
"""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import sys
sys.path.insert(0, ROOT)
import api
from fastapi.testclient import TestClient
from test_api import GuestClient
api.RATE_LIMITER.enabled = False
c = TestClient(api.app, raise_server_exceptions=False)         # an outsider: holds no token
own = GuestClient(api.app, raise_server_exceptions=False)      # the players themselves
def setup():
    ids = [own.post("/guest", json={}).json()["player_id"] for _ in range(2)]
    t = c.post("/tables", json={"max_seats": 6, "starting_stack": 100}).json()["table_id"]
    for i in ids: own.post(f"/tables/{t}/join", json={"player_id": i})
    own.post(f"/tables/{t}/start", json={"player_id": ids[0]}); return t, ids
# huge raise
t, ids = setup(); st = c.get(f"/tables/{t}/state").json(); cur = st["hand"]["current_actor"]
before = st["hand"]["pot_total"]
r = own.post(f"/tables/{t}/actions", json={"player_id": cur, "action_type": "RAISE", "amount": 10**30})
s2 = c.get(f"/tables/{t}/state").json()
print("raise 1e30:", r.status_code, "pot", before, "->", s2["hand"]["pot_total"], [ (p["stack"], p["all_in"]) for p in s2["hand"]["players"]])
# negative with several action types
for at in ["FOLD","CHECK","CALL","BET","RAISE","ALL_IN"]:
    t, ids = setup(); cur = c.get(f"/tables/{t}/state").json()["hand"]["current_actor"]
    r = own.post(f"/tables/{t}/actions", json={"player_id": cur, "action_type": at, "amount": -50})
    print("neg amount", at, r.status_code, r.text[:70])
# WS cases, one connection each
for payload in [{"type":"action","action_type":"RAISE","amount":"abc"}, {"type":"action","action_type":"RAISE","amount":None}, {"type":"action","action_type":"RAISE","amount":2.5}, [1,2], "str", {"type":"action"}, {"type":"action","action_type":"NOPE"}]:
    t, (m, n) = setup()
    try:
        with own.websocket_connect(f"/ws/tables/{t}?player_id={m}") as ws:
            ws.receive_json(); ws.send_json(payload)
            try:
                r = ws.receive_json(); print("ws", payload, "->", r.get("type"), str(r.get("message"))[:50])
            except Exception as e:
                print("ws", payload, "-> connection died:", type(e).__name__)
    except Exception as e:
        print("ws", payload, "-> server error escaped:", type(e).__name__, str(e)[:60])
# WS: spy by player_id param, and unauthenticated action via someone else's id
t, (m, n) = setup()
with c.websocket_connect(f"/ws/tables/{t}?player_id={n}") as ws:
    s = ws.receive_json()
    print("ws spy sees victim cards:", [p["hole_cards"] for p in s["hand"]["players"] if p["player_id"]==n] if "hand" in s else "refused: " + s["message"])
# WS flood: connections per table unbounded?
t, (m, n) = setup()
conns = []
ok = 0
for i in range(300):
    cm = c.websocket_connect(f"/ws/tables/{t}"); ws = cm.__enter__(); ok += ws.receive_json()["type"] == "state"; conns.append(cm)
print("ws spectator connections accepted on one table, of 300:", ok, "server holds", len(api.TABLES[t].connections))
for cm in conns: cm.__exit__(None,None,None)
# big WS message
with c.websocket_connect(f"/ws/tables/{t}") as ws:
    ws.receive_json(); ws.send_json({"type":"x","pad":"a"*5_000_000}); r = ws.receive_json(); print("ws 5MB message handled:", r.get("type"))
# HTTP body size
r = c.post("/guest", content=b'{"display_name":"' + b"a"*20_000_000 + b'"}', headers={"content-type":"application/json"}); print("20MB POST /guest:", r.status_code)
# guest names with control/markup?
print(c.post("/guest", json={"display_name": "<img src=x onerror=alert(1)>"}).json())
