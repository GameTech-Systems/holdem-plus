"""Equity tables for every table size from 2 to 10 players, and the checks that keep them honest.

    python sim/table_sizes.py run   ./equity [--out sim/results/table_sizes.json] [--seed S] [--jobs N]
    python sim/table_sizes.py check sim/results/table_sizes.json [--results results.json]

`run` calls `./equity --players P` once per size (in parallel, one process per size) with the default trial counts
below and merges the nine outputs into one file. The full run takes about 5 CPU-minutes, so the merged file is
committed (sim/results/table_sizes.json) and rerun only when the simulator changes; the "Equity simulation"
workflow regenerates it on demand and on every simulator change, and fails if the committed file differs.

`check` validates a table-sizes file without rerunning it:
  1. Shape: sizes 2 to 10, 169 hands each, matching meta, SEs present, third-card buckets null exactly where
     impossible (suited-only bucket on pairs and offsuit hands).
  2. Conservation: every one of the 1,326 two-card starting hands is equally likely, and the pot is always shared
     out completely, so the combo-weighted average equity over the chart (pairs 6 combos, suited 4, offsuit 12)
     must equal 100/P for Hold'em and for Plus. A dealing bug, a duplicated card, or wrong tie-splitting between
     several players breaks this. Tolerance: 4 standard errors of the weighted mean plus rounding.
  3. Published Texas Hold'em equities against 1 to 9 random hands for AA and KK, within 0.5 points (includes
     the 3- and 9-player tables).
  4. Monotonic: in a fixed deal, adding an opponent can only lower your share, so every hand's Hold'em and Plus
     equity must fall as the table grows.
  5. Third-card buckets: the third card pairs a hole card with probability 2/50 (pairs) or 6/50, matches a suited
     hand's suit with 11/50, and misses otherwise, so those weights applied to the pr/su/mi buckets must give back
     the overall Plus equity. This caught a real bug: the published heads-up buckets had been overwritten by the
     6-handed pass. With --results the same identity is checked on the default run's heads-up buckets.
  6. With --results (the default run's results.json, default seed and trials): the 2-player table must equal the
     heads-up arrays there exactly, because both runs walk the same random stream.
"""
import argparse, json, math, os, subprocess, sys
from concurrent.futures import ThreadPoolExecutor

SIZES = range(2, 11)
DEFAULT_SEED = "88172645463325252"
# Deals per starting hand. 2 players matches the published heads-up run; every other size matches 6-handed.
TRIALS = {p: (300000 if p == 2 else 150000) for p in SIZES}
R = "AKQJT98765432"
# Texas Hold'em all-in equity against 1..9 random hands (index = opponents - 1), from
# https://poker.stephan-brumme.com/AA.html and /KK.html. Their 1-opponent values equal the long-published
# heads-up figures that equity-sim.yml already asserts (AA 85.2, KK 82.4).
KNOWN = {
    "AA": [85.2, 73.5, 63.9, 55.9, 49.2, 43.6, 38.8, 34.7, 31.1],
    "KK": [82.4, 68.9, 58.3, 49.9, 43.0, 37.5, 33.0, 29.2, 26.2],
}


def idx(name):
    """Chart index of a hand name like AA, AKs, 72o (row = first rank; suited above the diagonal)."""
    i, j = R.index(name[0]), R.index(name[1])
    return i * 13 + j if name[0] == name[1] or name.endswith("s") else j * 13 + i


def combos(k):
    i, j = divmod(k, 13)
    return 6 if i == j else 4 if i < j else 12


def bucket_identity(t, label, need):
    """Max |weighted bucket average - Plus equity| over the chart; records a failure above 0.2 points."""
    worst = 0.0
    for k in range(169):
        i, j = divmod(k, 13)
        if i == j:
            mix = (2 * t["pr"][k] + 48 * t["mi"][k]) / 50
        elif i < j:
            mix = (6 * t["pr"][k] + 11 * t["su"][k] + 33 * t["mi"][k]) / 50
        else:
            mix = (6 * t["pr"][k] + 44 * t["mi"][k]) / 50
        worst = max(worst, abs(mix - t["p"][k]))
        need(abs(mix - t["p"][k]) <= 0.2, f"{label}: cell {k} buckets average to {mix:.2f}, Plus equity is {t['p'][k]}")
    return worst


def run(args):
    def one(p):
        out = subprocess.run([args.exe, "--players", str(p), "--trials", str(TRIALS[p]), "--seed", args.seed],
                             capture_output=True, text=True, check=True).stdout
        print(f"  {p} players done", file=sys.stderr, flush=True)
        return p, json.loads(out)
    with ThreadPoolExecutor(args.jobs) as pool:
        tables = dict(pool.map(one, SIZES))
    doc = {"meta": {"seed": args.seed, "trials": {str(p): TRIALS[p] for p in SIZES},
                    "se_units": "percentage points (1 standard error)",
                    "made_by": "python sim/table_sizes.py run ./equity"},
           "sizes": {str(p): {k: v for k, v in tables[p].items() if k not in ("meta", "players")} for p in SIZES}}
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w") as f:
        json.dump(doc, f, separators=(",", ":"))
        f.write("\n")
    print(f"wrote {args.out}")


def check(args):
    doc = json.load(open(args.file))
    fails = []
    def need(ok, msg):
        if not ok:
            fails.append(msg)
        return ok
    sizes = doc["sizes"]
    need(sorted(map(int, sizes)) == list(SIZES), "sizes must be exactly 2..10")
    for p in SIZES:
        t = sizes[str(p)]
        for key in ("h", "p", "pr", "su", "mi"):
            need(len(t[key]) == 169, f"{p}p: {key} has {len(t[key])} entries")
        for key in ("h", "p", "d"):
            need(len(t["se"][key]) == 169 and all(x > 0 for x in t["se"][key]), f"{p}p: se.{key} missing or zero")
        need(len(t["sh"]) == 14, f"{p}p: expected 14 three-card shapes")
        for k in range(169):
            i, j = divmod(k, 13)
            need((t["su"][k] is None) == (i >= j), f"{p}p: suited bucket null pattern wrong at cell {k}")
            need(t["pr"][k] is not None and t["mi"][k] is not None, f"{p}p: pair/miss bucket missing at cell {k}")
    if fails:
        return report(fails)

    print("Conservation: combo-weighted mean equity vs 100/P (points; tolerance = 4 SE + 0.02)")
    print(" P   target   Hold'em   (dev/SE)   Plus     (dev/SE)")
    for p in SIZES:
        t, target, line = sizes[str(p)], 100 / p, f"{p:2d}  {100 / p:7.3f}"
        for key in ("h", "p"):
            w = [combos(k) for k in range(169)]
            mean = sum(wk * x for wk, x in zip(w, t[key])) / 1326
            se = math.sqrt(sum((wk * s) ** 2 for wk, s in zip(w, t["se"][key]))) / 1326
            dev = mean - target
            line += f"   {mean:7.3f}   ({dev / se:+5.2f})"
            need(abs(dev) <= 4 * se + 0.02, f"{p}p {key}: weighted mean {mean:.3f} vs {target:.3f} (SE {se:.4f})")
        print(line)

    print("Published Hold'em equities (AA, KK) against 1 to 9 random hands, within 0.5 points")
    for hand, vals in KNOWN.items():
        sims = [sizes[str(p)]["h"][idx(hand)] for p in SIZES]
        print(f"  {hand}  sim   " + " ".join(f"{x:5.1f}" for x in sims))
        print(f"  {hand}  known " + " ".join(f"{x:5.1f}" for x in vals))
        for p, s, k in zip(SIZES, sims, vals):
            need(abs(s - k) < 0.5, f"{hand} at {p} players: simulated {s}, published {k}")

    drops = 0
    for key in ("h", "p"):
        for k in range(169):
            seq = [sizes[str(p)][key][k] for p in SIZES]
            for a, b in zip(seq, seq[1:]):
                drops += 1
                need(b < a, f"{key} cell {k}: equity did not fall from {a} to {b} as a player was added")
    print(f"Monotonic: {drops} size steps checked")

    worst = max(bucket_identity(sizes[str(p)], f"{p}p buckets", need) for p in SIZES)
    print(f"Third-card buckets reproduce Plus equity at every size (largest gap {worst:.3f} points)")

    if args.results:
        res = json.load(open(args.results))
        worst = bucket_identity(res["hu"], "results.json heads-up buckets", need)
        print(f"results.json heads-up buckets reproduce heads-up Plus equity (largest gap {worst:.3f} points)")
        if res["meta"]["seed"] != doc["meta"]["seed"] or res["meta"]["hu_trials"] != doc["meta"]["trials"]["2"]:
            print("results.json uses a different seed or heads-up trial count; skipping the 2-player comparison")
        else:
            two = sizes["2"]
            for key in ("h", "p", "pr", "su", "mi"):
                need(two[key] == res["hu"][key], f"2-player '{key}' differs from the heads-up run")
            for key in ("h", "p", "d"):
                need(two["se"][key] == res["se"]["hu"][key], f"2-player se.{key} differs from the heads-up run")
            print("2-player table equals the default run's heads-up arrays exactly")
    return report(fails)


def report(fails):
    for f in fails[:40]:
        print("FAIL:", f)
    print(f"table sizes check: {len(fails)} failure(s)" if fails else "table sizes check passed")
    return 1 if fails else 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("exe")
    r.add_argument("--out", default=os.path.join(os.path.dirname(os.path.abspath(__file__)), "results", "table_sizes.json"))
    r.add_argument("--seed", default=DEFAULT_SEED)
    r.add_argument("--jobs", type=int, default=os.cpu_count() or 2)
    c = sub.add_parser("check")
    c.add_argument("file")
    c.add_argument("--results")
    a = ap.parse_args()
    sys.exit(run(a) if a.cmd == "run" else check(a))


if __name__ == "__main__":
    main()
