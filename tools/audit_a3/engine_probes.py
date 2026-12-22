"""Audit round A3 (ledger S21) evidence script: betting, blinds, button, payout and multi-table probes.

Run from anywhere:  python3 tools/audit_a3/engine_probes.py
Writes nothing into the repository. Findings are recorded in docs/AUDIT_2026-12_A3.md.
"""
import collections, itertools, os, random, sys
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
sys.path.insert(0, ROOT)
from betting_state_machine import Action, ActionType as A, BettingRound, IllegalActionError, PlayerState, Street
from orchestrator import Hand, Tournament, play_out_with_bots
from poker_types import full_deck

print("== 1. The same short opening all-in, sent as ALL_IN or as BET")
for kind in (A.ALL_IN, A.BET):
    ps = [PlayerState("p0", 1000), PlayerState("p1", 1000), PlayerState("p2", 5)]
    r = BettingRound(Street.FLOP_BETTING, ps, ["p0", "p1", "p2"], big_blind=10)
    r.apply_action(Action("p0", A.CHECK)); r.apply_action(Action("p1", A.CHECK))
    r.apply_action(Action("p2", kind, 5))
    print(f"  p2 is all in for 5 (big blind 10) via {kind.name}: p0 may {[a.name for a in r.legal_actions('p0')]}")

print("== 2. Big blind posts short: what must the others call?")
h = Hand([("btn", 1000), ("sb", 1000), ("bb", 3), ("utg", 1000)], 0, 5, 10, rng=random.Random(1))
r = h.flow.current_round
print(f"  blinds 5/10, big blind has 3 chips: under the gun faces a bet of {r.current_bet} (should be 10)")
h.apply_action("utg", A.CALL)
print("  under the gun called for", h._player("utg").committed_total)
h = Hand([("btn", 1000), ("sb", 1000), ("bb", 3), ("utg", 1000)], 0, 5, 10, rng=random.Random(1))
try:
    h.apply_action("utg", A.RAISE, 15)
    print("  a raise to 15 is accepted (the minimum with a full big blind is 20)")
except IllegalActionError as e:
    print("  a raise to 15 is refused:", e)

print("== 3. Button and blinds after a player busts")
def seats_after_bust(n, buster_offset):
    """Play one all-fold hand, remove one player, return (sb, bb) before and after."""
    t = Tournament.create([f"p{i}" for i in range(n)], 100, n, rng=random.Random(0))
    h = t.start_hand("T1")
    names = [p.player_id for p in h.player_states]
    sb, bb = names[h._sb_idx], names[h._bb_idx]
    order = names
    bust = order[buster_offset]
    while not h.is_complete:
        h.apply_action(h.current_actor_id, A.FOLD)
    h.result.final_stacks[bust] = 0          # stand-in for losing an all in
    t.complete_hand("T1")
    h2 = t.start_hand("T1")
    names2 = [p.player_id for p in h2.player_states]
    return order, bust, bb, names2[h2._sb_idx], names2[h2._bb_idx], sb
o, bust, bb, sb2, bb2, sb = seats_after_bust(3, 0)
print(f"  3 players, button {o[0]} busts: big blind was {bb}, next hand big blind is {bb2}", "(same player twice running)" if bb == bb2 else "")
o, bust, bb, sb2, bb2, sb = seats_after_bust(5, 1)
print(f"  5 players in order {o}, small blind {bust} busts: big blind was {bb}; next hand small blind {sb2}, big blind {bb2}",
      f"({bb} skips its small blind, {sb2} skips its big blind)" if sb2 != bb else "")

print("== 4. Two players bust on one hand: who finishes higher?")
wrong = both = 0
for seed in range(200):
    rnd = random.Random(seed)
    t = Tournament.create(["a", "b", "c", "d"], 100, 4, rng=random.Random(seed))
    t.stacks.update({"a": 90, "b": 10, "c": 200, "d": 100})
    h = t.start_hand("T1")
    while not h.is_complete:
        pid = h.current_actor_id
        h.apply_action(pid, A.FOLD if pid == "d" else (A.ALL_IN if A.ALL_IN in h.legal_actions(pid) else A.CALL))
    t.complete_hand("T1")
    pa, pb = t.state.players["a"], t.state.players["b"]
    if pa.eliminated and pb.eliminated:
        wrong += pa.finish_position > pb.finish_position
        both += 1
print(f"  a started the hand with 90 and b with 10; both bust in {both} hands; a (bigger stack) is placed below b in {wrong}")

print("== 5. Two tables: chips after a player is moved while the other table is mid-hand")
def two_tables(overlap):
    """150 tournaments of 8 on tables of 4. overlap: tables deal independently, as a live event does.
    Without it (the control) no table deals until every table has finished its hand."""
    bad, example = 0, None
    for seed in range(150):
        rnd = random.Random(seed)
        t = Tournament.create([f"p{i}" for i in range(8)], 100, 4, rng=random.Random(seed))
        err = None
        try:
            while not t.is_complete():
                if overlap or not t.hands_by_table:
                    for tid in t.active_table_ids():
                        if tid not in t.hands_by_table:
                            t.start_hand(tid)
                tid = rnd.choice(list(t.hands_by_table))
                h = t.hands_by_table[tid]
                while not h.is_complete:
                    pid, legal = h.current_actor_id, h.legal_actions(h.current_actor_id)
                    h.apply_action(pid, A.ALL_IN if A.ALL_IN in legal and rnd.random() < .4 else A.CHECK if A.CHECK in legal else A.CALL if A.CALL in legal else A.FOLD)
                    if overlap and rnd.random() < .5:
                        break                            # the other table gets a turn
                if h.is_complete:
                    t.complete_hand(tid)
        except Exception as e:
            err = f"{type(e).__name__}: {e}"
        chips = sum(t.stacks.values())
        if chips != 800 or err:
            bad += 1
            example = example or f"seed {seed}: {chips} chips of 800, error {err}"
    return bad, example
print("  control, tables wait for each other:", two_tables(False))
print("  tables deal independently:          ", two_tables(True))

print("== 6. Payouts against an independent showdown (own evaluator, chip by chip)")
R = "23456789TJQKA"
def score5(cards):
    ranks = sorted((R.index(str(c)[0]) for c in cards), reverse=True)
    cnt = sorted(collections.Counter(ranks).items(), key=lambda x: (-x[1], -x[0]))
    shape = [n for _, n in cnt]
    flush = len({str(c)[1] for c in cards}) == 1
    st = ranks[0] if len(set(ranks)) == 5 and ranks[0] - ranks[4] == 4 else 3 if ranks == [12, 3, 2, 1, 0] else -1
    kind = 8 if flush and st >= 0 else 7 if shape[0] == 4 else 6 if shape == [3, 2] else 5 if flush else 4 if st >= 0 else 3 if shape[0] == 3 else 2 if shape[:2] == [2, 2] else 1 if shape[0] == 2 else 0
    return (kind, st) if st >= 0 and kind in (4, 8) else (kind, *[r for r, _ in cnt])
rnd, showdowns, multi, mismatch = random.Random(21), 0, 0, 0
for i in range(2500):
    n = rnd.randint(2, 7)
    start = {f"p{k}": rnd.choice([3, 8, 20, 60, 200]) + rnd.randint(0, 9) for k in range(n)}
    h = Hand(list(start.items()), rnd.randrange(n), 1, 2, rng=random.Random(i))
    while not h.is_complete:
        pid = h.current_actor_id
        legal = h.legal_actions(pid)
        k = rnd.random()
        h.apply_action(pid, A.ALL_IN if A.ALL_IN in legal and k < .3 else A.FOLD if k < .4 else A.CHECK if A.CHECK in legal else A.CALL)
    live = [p for p in h.player_states if not p.folded]
    if len(live) < 2:
        continue
    showdowns += 1
    best = {p.player_id: max(score5(c) for c in itertools.combinations(p.hole_cards + h.community_cards, 5)) for p in live}
    put = {p.player_id: p.committed_total for p in h.player_states}
    exp = {pid: start[pid] - put[pid] for pid in start}
    order = [h.player_states[(h.button_index + 1 + k) % n].player_id for k in range(n)]
    pots = []                                            # [eligible, chips], one chip level at a time
    for level in range(1, max(put.values()) + 1):
        inn = [pid for pid in put if put[pid] >= level]
        elig = [pid for pid in inn if pid in best]
        if len(inn) == 1:
            exp[inn[0]] += 1; continue                   # uncalled chip goes back
        if not elig or (pots and pots[-1][0] == elig):
            pots[-1][1] += len(inn)
        else:
            pots.append([elig, len(inn)])
    for elig, chips in pots:
        top = max(best[pid] for pid in elig)
        win = [pid for pid in order if pid in elig and best[pid] == top]
        for k in range(chips):
            exp[win[k % len(win)]] += 1
    multi += len(pots) > 1
    mismatch += exp != h.result.final_stacks
print(f"  {showdowns} showdowns, {multi} with side pots, {mismatch} differ from the independent result")

print("== 7. Winner's payout when everyone folds to a bet")
h = Hand([("a", 1000), ("b", 1000)], 0, 5, 10, rng=random.Random(1))
h.apply_action("a", A.ALL_IN); h.apply_action("b", A.FOLD)
print("  a moves in for 1000, b folds a 10 blind: payouts", h.result.payouts, "refund", h.result.refund, "(20 was contested, 990 was uncalled)")
