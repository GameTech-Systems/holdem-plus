"""Audit round A1 (ledger S19) evidence script. H7: tournament table balancing after random eliminations.

Run from anywhere:  python3 tools/audit_a1/balancing_fuzz.py
Writes nothing into the repository. Findings are recorded in docs/AUDIT_2026-12.md.
"""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import sys, random; sys.path.insert(0, ROOT)
import tournament_balancing as tb
rnd=random.Random(7); viol=0; runs=0; nofit=0; extra_tables=0; seen_break_last=0
for run in range(3000):
    n=rnd.randint(2,120); size=rnd.randint(2,10); pids=[f"p{i}" for i in range(n)]
    st=tb.create_tournament(pids,size,rng=random.Random(run))
    alive=list(pids)
    while len(alive)>1:
        k=rnd.randint(1,max(1,min(3,len(alive)-1)))
        for pid in rnd.sample(alive,k):
            tb.eliminate_player(st,pid,rng=random.Random(run)); alive.remove(pid)
        tb.rebalance(st,rng=random.Random(run))
        counts=[t.player_count() for t in st.tables.values() if t.player_count()>0] if hasattr(st,'tables') else []
        if counts and max(counts)-min(counts)>1: viol+=1; break
        need=-(-len(alive)//size)
        if len(counts)>need: extra_tables+=1
    runs+=1
print("runs",runs,"balance violations (>1 apart after rebalance)",viol,"states with more tables than minimum",extra_tables)
