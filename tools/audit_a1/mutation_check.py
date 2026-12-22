"""Audit round A1 (ledger S19) evidence script. X7: plant bugs in a scratch copy and see whether the suite catches them.

Run from anywhere:  python3 tools/audit_a1/mutation_check.py
Writes nothing into the repository. Findings are recorded in docs/AUDIT_2026-12.md.
"""
import os, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
import shutil, subprocess, sys, os, tempfile
SRC=ROOT; DST=os.path.join(tempfile.mkdtemp(prefix="hp-mutation-"), "repo")
M=[
("hand_evaluator.py","return HandRank(HandCategory.TWO_PAIR, (high_pair, low_pair, kicker))","return HandRank(HandCategory.TWO_PAIR, (high_pair, low_pair))","two pair drops its kicker"),
("hand_evaluator.py","return HandRank(HandCategory.FLUSH, tuple(ranks))","return HandRank(HandCategory.FLUSH, tuple(ranks[:1]))","flush compares only the top card"),
("hand_evaluator.py","return HandRank(HandCategory.FULL_HOUSE, (trips_rank, pair_rank))","return HandRank(HandCategory.FULL_HOUSE, (pair_rank, trips_rank))","full house compares pair before trips"),
("hand_evaluator.py","return max(evaluate_5(combo) for combo in combinations(cards, 5))","return min(evaluate_5(combo) for combo in combinations(cards, 5))","best-of picks the worst five"),
("side_pots.py","for i in range(remainder):","for i in range(0):","odd chip is never paid out"),
("side_pots.py","ordered_winners = [pid for pid in seat_order if pid in winners]","ordered_winners = [pid for pid in reversed(seat_order) if pid in winners]","odd chip goes to the wrong seat"),
("side_pots.py","if pid not in folded_player_ids:","if True:","folded players stay eligible for pots"),
("side_pots.py","min_amt = min(remaining.values())","min_amt = max(remaining.values())","side-pot layers cut at the largest stack"),
("betting_state_machine.py","if increment < self.min_raise:","if increment < 0:","minimum raise not enforced"),
("betting_state_machine.py","amount = min(amount, player.stack)","pass","more chips can go in than the stack holds"),
("betting_state_machine.py","self._close_raising_for_those_who_acted(player.player_id)\n            self.current_bet = player.committed_this_street\n            self._reset_others_acted_flag(except_player=player.player_id)","self._close_raising_for_those_who_acted(player.player_id)\n            self.current_bet = player.committed_this_street","a raise does not reopen the betting"),
("orchestrator.py","self.burned_cards.append(self.deck.pop())","self.burned_cards.append(self.deck[-1])","burn does not remove the card from the deck"),
("tournament_balancing.py","BALANCE_THRESHOLD = 2","BALANCE_THRESHOLD = 3","tables may differ by two players"),
]
# A planted bug and its restore can land in the same second with the same file size; cached bytecode would then keep
# running the previous bug and every later mutation would look caught.
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
def run(*extra):
    try:
        return subprocess.run([sys.executable,"-m","pytest","-q","-p","no:cacheprovider",*extra],cwd=DST,capture_output=True,text=True,timeout=300)
    except subprocess.TimeoutExpired:
        return None                      # the suite hung: the bug shows, but no test reports it
shutil.rmtree(DST, ignore_errors=True)
shutil.copytree(SRC, DST, ignore=shutil.ignore_patterns(".git","__pycache__","docs","tools",".claude"))
base=run()
print("CONTROL (unmutated):", base.stdout.strip().splitlines()[-1]); assert base.returncode==0, "baseline must pass"
caught=0
for fn, old, new, desc in M:
    p=f"{DST}/{fn}"; orig=open(p).read(); assert orig.count(old)==1, (fn, old[:40], orig.count(old))
    open(p,"w").write(orig.replace(old,new))
    r=run("-x")
    open(p,"w").write(orig)
    if r is None:
        print(f"HUNG      {fn:28} {desc}", flush=True); continue
    tail=[l for l in r.stdout.splitlines() if l.startswith("FAILED")]
    status=("CAUGHT" if (r.returncode==1 and " failed" in r.stdout) else ("SURVIVED" if r.returncode==0 else "ERROR"))
    caught += status=="CAUGHT"
    print(f"{status:9} {fn:28} {desc:48} {tail[0][:90] if tail else ''}", flush=True)
print(f"{caught} of {len(M)} planted bugs caught")
