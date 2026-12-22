"""Audit round A1 (ledger S19) evidence script. H2/H4/H6: can a public player id be used to read cards or act for a seat; bad input on every POST body.

Run from anywhere:  python3 tools/audit_a1/api_identity_and_validation.py
Writes nothing into the repository. Findings are recorded in docs/AUDIT_2026-12.md.
"""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import sys, json
sys.path.insert(0, ROOT)
import api
from fastapi.testclient import TestClient
from test_api import GuestClient
api.RATE_LIMITER.enabled = False
c = TestClient(api.app, raise_server_exceptions=False)         # an outsider: knows public ids, holds no token
own = GuestClient(api.app, raise_server_exceptions=False)      # the players themselves: sends their tokens

def setup(n=2):
    ids = [own.post("/guest", json={"display_name": f"P{i}"}).json()["player_id"] for i in range(n)]
    t = c.post("/tables", json={"max_seats": 6, "starting_stack": 100}).json()["table_id"]
    for i in ids: own.post(f"/tables/{t}/join", json={"player_id": i})
    own.post(f"/tables/{t}/start", json={"player_id": ids[0]})
    return t, ids

t, (a, b) = setup()
# --- H2/H4: can an anonymous viewer learn a seated player's id and then read their cards?
anon = c.get(f"/tables/{t}/state").json()
print("H2 anon sees seated_players ids:", anon["seated_players"] == [a, b])
print("H2 anon sees hole cards:", [p["hole_cards"] for p in anon["hand"]["players"]])
spy = c.get(f"/tables/{t}/state", params={"player_id": b}).json()   # b's id taken from public state
print("H2/H4 spy using victim's public id sees victim cards:",
      [p["hole_cards"] for p in spy["hand"]["players"] if p["player_id"] == b] if "hand" in spy else "refused: " + str(spy))
# act for another seat
actor = anon["hand"]["current_actor"]
r = c.post(f"/tables/{t}/actions", json={"player_id": actor, "action_type": "FOLD"})
print("H4 action with only public id of actor accepted:", r.status_code)

# --- H4: unknown player_id acting / not seated
t2, (x, y) = setup()
r = c.post(f"/tables/{t2}/actions", json={"player_id": "nobody", "action_type": "FOLD"})
print("H4 unknown id action:", r.status_code, r.text[:80])
# start someone else's table, anyone can
t3 = c.post("/tables", json={"max_seats": 4, "starting_stack": 100}).json()["table_id"]
g1 = own.post("/guest", json={}).json()["player_id"]; g2 = own.post("/guest", json={}).json()["player_id"]
own.post(f"/tables/{t3}/join", json={"player_id": g1}); own.post(f"/tables/{t3}/join", json={"player_id": g2})
print("H4 /start needs no identity:", c.post(f"/tables/{t3}/start").status_code)
# join full table
t4 = c.post("/tables", json={"max_seats": 2, "starting_stack": 100}).json()["table_id"]
gs = [own.post("/guest", json={}).json()["player_id"] for _ in range(3)]
codes = [own.post(f"/tables/{t4}/join", json={"player_id": g}).status_code for g in gs]
print("H4 join full table codes:", codes)
# list tables? 
print("H4 table listing endpoint:", c.get("/tables").status_code)

# --- H6 input validation
t5, (p, q) = setup()
st = c.get(f"/tables/{t5}/state").json(); cur = st["hand"]["current_actor"]
def act(body): 
    r = own.post(f"/tables/{t5}/actions", json=body); return r.status_code
for body in [
    {"player_id": cur, "action_type": "RAISE", "amount": -5},
    {"player_id": cur, "action_type": "RAISE", "amount": 2.5},
    {"player_id": cur, "action_type": "RAISE", "amount": "abc"},
    {"player_id": cur, "action_type": "RAISE", "amount": 10**30},
    {"player_id": cur, "action_type": "NOPE", "amount": 1},
    {"player_id": cur, "action_type": "RAISE", "amount": None},
    {"player_id": cur, "action_type": None},
    {"player_id": 5, "action_type": "FOLD"},
    {},
]:
    print("H6", body, "->", act(body))
print("H6 state unchanged after bad input:", c.get(f"/tables/{t5}/state").json()["hand"]["pot_total"])
print("H6 raw non-json:", own.post(f"/tables/{t5}/actions", content=b"not json", headers={"content-type":"application/json"}).status_code)
for path in ["/tables/%s/hands?limit=-1", "/tables/%s/hands?limit=abc", "/tables/%s/hands?limit=999999999999"]:
    print("H6", path, c.get(path % t5).status_code)
print("H6 guest name 10MB:", c.post("/guest", json={"display_name": "x"*10_000_000}).status_code)
print("H6 create table bad:", [c.post("/tables", json=j).status_code for j in [{"max_seats":"a"},{"starting_stack":-1},{"max_seats":1.5},{"starting_stack":10**30}]])
print("H6 join bad:", c.post(f"/tables/{t5}/join", json={"player_id": None}).status_code)
print("H6 rabbit bad:", c.post(f"/tables/{t5}/rabbit-hunt", json={"player_id": "zz"}).status_code)
print("H6 feedback bad:", own.post(f"/tables/{t5}/feedback", json={"player_id": p, "thumbs_up": "maybe"}).status_code)
# WS
t6, (m, n) = setup()
with own.websocket_connect(f"/ws/tables/{t6}?player_id={m}") as ws:
    ws.receive_json()
    for payload in [{"type":"action","action_type":"RAISE","amount":"abc"}, {"type":"action","action_type":"RAISE","amount":None}, {"type":"action","action_type":"RAISE","amount":2.5}, [1,2], "str", {"type":"action"}]:
        try:
            ws.send_json(payload); r = ws.receive_json(); print("H6 ws", payload, "->", r.get("type"), str(r.get("message"))[:60])
        except Exception as e:
            print("H6 ws", payload, "-> CONNECTION DIED", type(e).__name__); break
