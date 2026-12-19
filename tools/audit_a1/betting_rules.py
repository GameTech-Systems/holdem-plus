"""Audit round A1 (ledger S19) evidence script. H3: short all-in reopening, raise or bet larger than the stack, bet below the big blind.

Run from anywhere:  python3 tools/audit_a1/betting_rules.py
Writes nothing into the repository. Findings are recorded in docs/AUDIT_2026-12.md.
"""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import sys; sys.path.insert(0, ROOT)
from betting_state_machine import *
def mk(stacks, bb=10):
    ps=[PlayerState(player_id=f"p{i}", stack=s) for i,s in enumerate(stacks)]
    return ps, BettingRound(street=Street.FLOP_BETTING, players=ps, action_order=[p.player_id for p in ps], big_blind=bb)
# A: short all-in must not reopen raising for players who already acted
ps,r = mk([1000,1000,130])
r.apply_action(Action("p0",ActionType.BET,100)); r.apply_action(Action("p1",ActionType.CALL))
r.apply_action(Action("p2",ActionType.ALL_IN))   # 130 total = raise of 30 < min raise 100
print("A: current_bet",r.current_bet,"min_raise",r.min_raise,"actor",r.current_actor_id,"legal for p0:",[a.name for a in r.legal_actions("p0")])
try:
    r.apply_action(Action("p0",ActionType.RAISE,500)); print("A: p0 RAISE accepted after a short all-in (reopened)")
except IllegalActionError as e: print("A: refused", e)
# B: raise larger than stack
ps,r = mk([1000,50,1000])
r.apply_action(Action("p0",ActionType.BET,10))
r.apply_action(Action("p1",ActionType.RAISE,10**9))
print("B: p1 committed",ps[1].committed_this_street,"current_bet",r.current_bet,"min_raise",r.min_raise)
print("B: p2 legal",[a.name for a in r.legal_actions("p2")])
try: r.apply_action(Action("p2",ActionType.RAISE,500)); print("B: p2 re-raise 500 accepted")
except IllegalActionError as e: print("B: p2 re-raise 500 refused:", e)
# C: bet below big blind
ps,r = mk([1000,1000]); 
try: r.apply_action(Action("p0",ActionType.BET,1)); print("C: BET 1 with BB 10 accepted, min_raise",r.min_raise)
except IllegalActionError as e: print("C: refused", e)
# D: bet bigger than stack
ps,r = mk([100,1000])
r.apply_action(Action("p0",ActionType.BET,5000)); print("D: BET 5000 w/ stack 100 -> committed",ps[0].committed_this_street,"all_in",ps[0].all_in,"current_bet",r.current_bet,"min_raise",r.min_raise)
# E: full raise all-in reopens (control)
ps,r = mk([1000,1000,300]); r.apply_action(Action("p0",ActionType.BET,100)); r.apply_action(Action("p1",ActionType.CALL)); r.apply_action(Action("p2",ActionType.ALL_IN))
print("E: full all-in raise to 300; actor",r.current_actor_id,"min_raise",r.min_raise)
# F: partial bet all-in below min bet then others raise: min raise
ps,r = mk([1000,1000,5], bb=10); r.apply_action(Action("p0",ActionType.CHECK)); r.apply_action(Action("p1",ActionType.CHECK)); 
