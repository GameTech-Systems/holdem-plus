"""Audit round A1 (ledger S19) evidence script. H2: what a viewer sees mid-hand; rabbit-hunt eligibility.

Run from anywhere:  python3 tools/audit_a1/api_hidden_information.py
Writes nothing into the repository. Findings are recorded in docs/AUDIT_2026-12.md.
"""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import sys, json; sys.path.insert(0, ROOT)
import api
from test_api import GuestClient   # sends each guest's token, as the browser does
api.RATE_LIMITER.enabled=False
c=GuestClient(api.app)
ids=[c.post("/guest",json={}).json()["player_id"] for _ in range(3)]
t=c.post("/tables",json={"max_seats":6,"starting_stack":1000}).json()["table_id"]
for i in ids: c.post(f"/tables/{t}/join",json={"player_id":i})
c.post(f"/tables/{t}/start", json={"player_id": ids[0]})
def st(): return c.get(f"/tables/{t}/state").json()
def act(kind):
    s=st(); cur=s["hand"]["current_actor"]; legal=c.get(f"/tables/{t}/state",params={"player_id":cur}).json()["hand"]["legal_actions"]
    a="CHECK" if "CHECK" in legal else "CALL"; return c.post(f"/tables/{t}/actions",json={"player_id":cur,"action_type":a})
seen=[]
for _ in range(14):
    s=st(); h=s["hand"]
    if not h or h["is_complete"]: break
    blob=json.dumps(s)
    seen.append((len(h["community_cards"]), [p["hole_card_count"] for p in h["players"]]))
    act(0)
print("board size / hole-card counts seen mid-hand:", seen)
# the facedown turn/river cards of the CURRENT hand: do any appear anywhere in the anon payload?
hnd=api._current_hand(api.TABLES[t])
if hnd is not None and not hnd.is_complete:
    secret=[str(hnd._fourth_street_card), str(hnd._fifth_street_card)]
    blob=json.dumps(st())
    print("facedown cards in anonymous state payload:", [s_ for s_ in secret if s_ in blob and s_ != 'None'])
# rabbit hunt by a player of a hand that is not completed / a non-folder
r=c.post(f"/tables/{t}/rabbit-hunt",json={"player_id":ids[0]}); print("rabbit hunt before any hand completed:", r.status_code, r.text[:90])
