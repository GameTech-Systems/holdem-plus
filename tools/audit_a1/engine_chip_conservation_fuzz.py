"""Audit round A1 (ledger S19) evidence script. X3: card usage per table size and a chip-conservation fuzz with side pots.

Run from anywhere:  python3 tools/audit_a1/engine_chip_conservation_fuzz.py
Writes nothing into the repository. Findings are recorded in docs/AUDIT_2026-12.md.
"""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import sys, random; sys.path.insert(0, ROOT)
from orchestrator import Hand
from betting_state_machine import ActionType
def play(h, rnd):
    guard=0
    while not h.is_complete and guard<2000:
        guard+=1
        pid = h.current_actor_id; legal = h.legal_actions(pid)
        at = rnd.choice(legal) if rnd.random()<0.8 else (ActionType.ALL_IN if ActionType.ALL_IN in legal else legal[0])
        amt = 0
        if at == ActionType.BET: amt = rnd.randint(1, max(1,h.player_state(pid).stack if hasattr(h,'player_state') else 50))
        if at == ActionType.RAISE:
            bet = h.flow.current_round.current_bet; mr = h.flow.current_round.min_raise
            ps = [p for p in h.player_states if p.player_id==pid][0]
            hi = ps.committed_this_street + ps.stack
            lo = min(bet+mr, hi); amt = rnd.randint(lo, hi)
        h.apply_action(pid, at, amt)
    assert h.is_complete, "hand did not terminate"
# card usage
for n in (2, 10):
    h = Hand([(f"p{i}",1000) for i in range(n)], 0, 5, 10, rng=random.Random(1))
    # everyone checks/calls
    while not h.is_complete:
        pid=h.current_actor_id; l=h.legal_actions(pid)
        h.apply_action(pid, ActionType.CHECK if ActionType.CHECK in l else ActionType.CALL, 0)
    print(f"{n} players checked down: cards used {52-len(h.deck)}, burned {len(h.burned_cards)}, board {len(h.community_cards)}")
# fuzz
rnd = random.Random(2026); bad=0; sidepot_hands=0; multi_allin3=0; hands=0; failures=[]
for i in range(6000):
    n = rnd.randint(2,9); stacks=[rnd.choice([1,3,7,20,50,100,250,1000]) + rnd.randint(0,40) for _ in range(n)]
    total = sum(stacks)
    h = Hand([(f"p{k}",s) for k,s in enumerate(stacks)], rnd.randrange(n), 1, 2, rng=random.Random(i))
    try: play(h, rnd)
    except Exception as e:
        failures.append((i, repr(e)[:120])); continue
    hands+=1
    res = h.result
    final = sum(res.final_stacks.values()) if hasattr(res,'final_stacks') else None
    pay = sum(res.payouts.values())
    if final != total: bad+=1; failures.append((i,"stacks %s != %s"%(final,total)))
    if len(res.pots)>1: sidepot_hands+=1
    nall = sum(1 for p in h.player_states if p.all_in and not p.folded)
    if nall>=3 and len(res.pots)>=3: multi_allin3+=1
print("fuzz hands",hands,"conservation failures",bad,"hands with side pots",sidepot_hands,"hands with 3+ all-ins and 3+ pots",multi_allin3)
from collections import Counter
print("failure kinds:", Counter(("below minimum raise" if "below minimum raise" in f[1] else f[1]) for f in failures))
