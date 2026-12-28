"""Provisional opening ranges for any table size, derived from the 2-to-10-player equity tables.

This is a stated rule of thumb, not a solver. The seat you open from is described by how many players are still to
act behind you (blinds included): under the gun at a 10-handed table has 9 behind, the button always has 2.

1. Score every starting hand by the average of two all-in tests, each as a multiple of fair share:
   Hold'em Plus equity against one random hand, and against every player still to act.
   The first stands for the usual heads-up pot after a raise; the second for the field you must get through.
2. Open the best-scoring hands up to a share of all 1,326 starting combinations that depends on players behind.
   With 5, 4, 3 and 2 behind it is what is usual at a 6-handed table (about 7%, 13%, 18%, 24%);
   each extra player behind takes off half a point. A later seat also opens everything an earlier seat opens.

    python sim/opening_ranges.py [static/strategy-data.json]   prints the rows shown on the Strategy Guide
check_published.py requires the page to show exactly these rows, and the 6-handed table to repeat the four of its seats."""
import json, os, sys

R = "AKQJT98765432"
NAMES = [R[i] + R[j] if i == j else (R[i] + R[j] + "s" if i < j else R[j] + R[i] + "o") for i in range(13) for j in range(13)]
SHARE = {9: .050, 8: .055, 7: .060, 6: .065, 5: .071, 4: .133, 3: .183, 2: .237}


def combos(name):
    return 6 if len(name) == 2 else 4 if name[2] == "s" else 12


def compress(hands):
    """Shorthand like 77+, A8s+, KTs+, T9s, AQo+ (runs of pairs, and runs of kickers under one top card)."""
    hands, parts = set(hands), []

    def runs(idx):
        out = []
        for i in idx:
            if out and out[-1][-1] == i - 1:
                out[-1].append(i)
            else:
                out.append([i])
        return out
    for r in runs([i for i in range(13) if R[i] * 2 in hands]):
        a, b = R[r[0]] * 2, R[r[-1]] * 2
        parts.append(b + "+" if r[0] == 0 and len(r) > 1 else a if len(r) == 1 else a + "–" + b)
    for suf in "so":
        for h in range(13):
            for r in runs([k for k in range(h + 1, 13) if R[h] + R[k] + suf in hands]):
                a, b = R[h] + R[r[0]] + suf, R[h] + R[r[-1]] + suf
                parts.append(b + "+" if r[0] == h + 1 and len(r) > 1 else a if len(r) == 1 else a + "–" + b)
    return ", ".join(parts)


def ranges(sizes):
    """{players behind: (hands, share of combos)} for 9 down to 2 players behind."""
    out, picked = {}, []
    for behind, share in SHARE.items():  # 9 behind first; every later seat keeps what an earlier seat opens
        hu, field = sizes["2"]["p"], sizes[str(behind + 1)]["p"]
        score = lambda k: (hu[k] * 2 + field[k] * (behind + 1)) / 2
        picked, total = list(picked), sum(combos(n) for n in picked)
        for k in sorted(range(169), key=lambda k: (-score(k), k)):
            if total >= share * 1326:
                break
            if NAMES[k] not in picked:
                picked.append(NAMES[k])
                total += combos(NAMES[k])
        out[behind] = (picked, total / 1326)
    return out


def rows(sizes):
    return {b: (compress(h), f"{s:.0%}") for b, (h, s) in ranges(sizes).items()}


if __name__ == "__main__":
    here = os.path.dirname(os.path.abspath(__file__))
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(here, "..", "static", "strategy-data.json")
    for b, (txt, pct) in rows(json.load(open(path))["sizes"]).items():
        print(f"{b} behind  {pct:>4}  {txt}")
