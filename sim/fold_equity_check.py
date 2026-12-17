#!/usr/bin/env python3
"""Checks for the push-or-fold model (sim/fold_equity.c) and its published data (static/fold-equity.json).

1. Run the model in plain Hold'em mode heads-up and compare it with published heads-up push/fold equilibrium
   shares (chip EV, no antes): at 10 big blinds the small blind moves in with 58.7% of hands and the big blind
   calls with 37.6%; at 20 big blinds the small blind moves in with 40%. Reference: the heads-up Nash chart at
   https://www.pokrshark.com/tools/ranges/push-fold/ (read 2026-12-17). The model must land within 2.5 points.
2. Check the structure of static/fold-equity.json: every table size from 2 to 10, every seat, 169-hand masks,
   shares that match the masks, and an all-in range that never gets tighter as fewer players are left behind
   by more than noise allows.

    python3 sim/fold_equity_check.py ./fold_equity [static/fold-equity.json]
"""
import json, os, subprocess, sys

R = "AKQJT98765432"
NAMES = [R[i] + R[j] if i == j else (R[i] + R[j] + "s" if i < j else R[j] + R[i] + "o") for i in range(13) for j in range(13)]
COMBOS = [6 if len(n) == 2 else 4 if n[2] == "s" else 12 for n in NAMES]
REFERENCE = {"10": {"open": 58.7, "call": 37.6}, "20": {"open": 40.0}}
TOLERANCE = 2.5


def share(mask):
    return 100.0 * sum(c for c, m in zip(COMBOS, mask) if m) / 1326


def fail(msg):
    print("FAIL:", msg)
    sys.exit(1)


def check_holdem(binary):
    out = subprocess.run([binary, "--holdem", "--players", "2", "--stacks", "10,20", "--trials", "20000", "--rounds", "60"],
                         check=True, capture_output=True, text=True).stdout
    d = json.loads(out)
    for stack, ref in REFERENCE.items():
        row = d["stacks"][stack]["2"][0]
        got = {"open": row["open_share"], "call": row["defenders"][0]["call_share"]}
        for k, v in ref.items():
            if abs(got[k] - v) > TOLERANCE:
                fail(f"Hold'em heads-up {stack}bb {k} share {got[k]} is more than {TOLERANCE} from the published {v}")
            print(f"ok  Hold'em heads-up {stack}bb {k}: {got[k]} (published {v})")


def check_data(path):
    d = json.load(open(path))
    if d["meta"].get("game") != "holdem_plus":
        fail("published data is not the Hold'em Plus run")
    for stack, sizes in d["stacks"].items():
        if sorted(int(p) for p in sizes) != list(range(2, 11)):
            fail(f"{stack}bb: table sizes are not 2 to 10")
        for p, rows in sizes.items():
            if [r["behind"] for r in rows] != list(range(int(p) - 1, 0, -1)):
                fail(f"{stack}bb, {p} players: seats are not every seat from under the gun to the small blind")
            for r in rows:
                if len(r["open"]) != 169 or abs(share(r["open"]) - r["open_share"]) > 0.05:
                    fail(f"{stack}bb, {p} players, {r['behind']} behind: open mask and share disagree")
                if len(r["defenders"]) != r["behind"]:
                    fail(f"{stack}bb, {p} players, {r['behind']} behind: wrong number of defenders")
                for df in r["defenders"]:
                    if abs(share(df["call"]) - df["call_share"]) > 0.05:
                        fail(f"{stack}bb, {p} players: call mask and share disagree")
                if not r["open"][0]:
                    fail(f"{stack}bb, {p} players, {r['behind']} behind: AA is not an all in")
            shares = [r["open_share"] for r in rows]   # under the gun first
            for a, b in zip(shares, shares[1:]):
                if b < a - 4:
                    fail(f"{stack}bb, {p} players: a later seat moves in with far fewer hands ({shares})")
    print(f"ok  {path}: every stack, table size and seat present and consistent")


if __name__ == "__main__":
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(2)
    here = os.path.dirname(os.path.abspath(__file__))
    check_holdem(sys.argv[1])
    check_data(sys.argv[2] if len(sys.argv) > 2 else os.path.join(here, "..", "static", "fold-equity.json"))
