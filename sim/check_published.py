"""Checks that the Strategy Guide shows exactly what the simulator produces.

The guide loads its numbers from static/strategy-data.json (written by `sim/table_sizes.py run`), so the charts,
hover detail, data table, three-card shapes and the table-size comparison all come straight from the simulator.
This script checks the parts that could still drift:

  1. The page loads strategy-data.json and embeds no numbers of its own.
  2. With the default seed and trials, the 2-player table in strategy-data.json equals the heads-up arrays of a
     fresh default run (results.json) exactly. Runs with another seed or trial count are reported and skipped.
  3. Every number quoted in the guide's prose is what the data says (CLAIMS below), and the opening-range table
     shows exactly the rows that sim/opening_ranges.py derives from the data.

Run from anywhere: python sim/check_published.py results.json [path/to/strategy.html]
(table_sizes.py check validates strategy-data.json itself: conservation, published values, monotonic, buckets.)"""
import html as htmllib, json, os, re, sys

here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, here)
from opening_ranges import rows as opening_rows

results = json.load(open(sys.argv[1]))
page = sys.argv[2] if len(sys.argv) > 2 else os.path.join(here, "..", "static", "strategy.html")
html = open(page, encoding="utf-8").read()
data_path = os.path.join(os.path.dirname(os.path.abspath(page)), "strategy-data.json")
sizes = json.load(open(data_path))["sizes"]
text = re.sub(r"\s+", " ", htmllib.unescape(re.sub(r"<[^>]+>", "", html)))
fails = []

# 1. data comes from the file
if 'fetch("strategy-data.json")' not in html:
    fails.append("the page does not load strategy-data.json")
if re.search(r"const D\s*=", html):
    fails.append("the page still embeds its own data block (const D=...)")

# 2. 2-player table = heads-up part of the default run
meta = json.load(open(data_path))["meta"]
if (results["meta"]["seed"], results["meta"]["hu_trials"]) != (meta["seed"], meta["trials"]["2"]):
    print("results.json uses a different seed or heads-up trial count than the published data; skipping step 2")
else:
    two = sizes["2"]
    for key in ("h", "p", "pr", "su", "mi"):
        if two[key] != results["hu"][key]:
            fails.append(f"published 2-player '{key}' differs from this run's heads-up '{key}'")
    for key in ("h", "p", "d"):
        if two["se"][key] != results["se"]["hu"][key]:
            fails.append(f"published 2-player se.{key} differs from this run")
    if not fails:
        print("published heads-up data matches the simulation output exactly")

# 3. numbers quoted in the prose
R = "AKQJT98765432"
NAMES = [R[i] + R[j] if i == j else (R[i] + R[j] + "s" if i < j else R[j] + R[i] + "o") for i in range(13) for j in range(13)]
ix = {n: k for k, n in enumerate(NAMES)}
P = lambda n, h: sizes[str(n)]["p"][ix[h]]
H = lambda n, h: sizes[str(n)]["h"][ix[h]]
D = lambda n, h: round(P(n, h) - H(n, h), 1)
X = lambda n, h: round(P(n, h) * n / 100, 2)
rank = lambda n, h: sorted(range(169), key=lambda k: -sizes[str(n)]["p"][k]).index(ix[h]) + 1
pairs = [r * 2 for r in R]
CLAIMS = [  # (text that must appear on the page, check against the data)
    ("AA falls from 85% to 75%", lambda: round(H(2, "AA")) == 85 and round(P(2, "AA")) == 75),
    ("AA 49% to 35%", lambda: round(H(6, "AA")) == 49 and round(P(6, "AA")) == 35),
    ("AA gives up 15.8 points to Hold’em at 4 players, against 10.1 heads-up and 8.4 at 10 players",
     lambda: (D(4, "AA"), D(2, "AA"), D(10, "AA")) == (-15.8, -10.1, -8.4)
     and min(range(2, 11), key=lambda n: D(n, "AA")) == 4),
    ("It is still the best starting hand at every size", lambda: all(rank(n, "AA") == 1 for n in range(2, 11))),
    ("At 9 and 10 players every pair from 22 to 99 does better in Plus than in Hold’em",
     lambda: all(D(n, h) > 0 for n in (9, 10) for h in pairs[5:])),
    ("22 gains more than any other hand at 5 players (+3.4)",
     lambda: D(5, "22") == 3.4 and max(NAMES, key=lambda h: D(5, h)) == "22"),
    ("AKo is 7.2 points worse in Plus at 6 players and 5.0 worse at 10", lambda: (D(6, "AKo"), D(10, "AKo")) == (-7.2, -5.0)),
    ("AKo stays between 1.21 and 1.24 times fair share from 3 players to 10",
     lambda: min(X(n, "AKo") for n in range(3, 11)) == 1.21 and max(X(n, "AKo") for n in range(3, 11)) == 1.24),
    ("54s is 7.7 points better than in Hold’em heads-up, 2.1 at 6 players and level at 10 (−0.3)",
     lambda: (D(2, "54s"), D(6, "54s"), D(10, "54s")) == (7.7, 2.1, -0.3)),
    ("JTs grows from 1.15 times fair share heads-up to 1.53 at 10 players", lambda: (X(2, "JTs"), X(10, "JTs")) == (1.15, 1.53)),
    ("three-handed, AA is 58.8% in Plus against 73.6% in Hold’em", lambda: (P(3, "AA"), H(3, "AA")) == (58.8, 73.6)),
    ("(44: 52.5%, 22: 47.4% heads-up)", lambda: (P(2, "44"), P(2, "22")) == (52.5, 47.4)),
    ("in Plus it falls outside the top 45 hands at 9 and 10 players", lambda: rank(9, "AKo") > 45 and rank(10, "AKo") > 45),
    ("AJo and KQo are outside the top 60", lambda: all(rank(n, h) > 60 for n in (9, 10) for h in ("AJo", "KQo"))),
    ("biggest gainers are the weakest hands (54s +7.7 points heads-up, 52o +7.3)", lambda: (D(2, "54s"), D(2, "52o")) == (7.7, 7.3)),
    ("A9o: 61% to 54%", lambda: (round(H(2, "A9o")), round(P(2, "A9o"))) == (61, 54)),
    ("AA is a 75% favorite heads-up here, against 85% in Hold’em", lambda: (round(P(2, "AA")), round(H(2, "AA"))) == (75, 85)),
    ("72o rises from 35% to 40%", lambda: (round(H(2, "72o")), round(P(2, "72o"))) == (35, 40)),
]
for snippet, ok in CLAIMS:
    if snippet not in text:
        fails.append(f"quoted text not found on the page: {snippet!r}")
    elif not ok():
        fails.append(f"the data no longer supports: {snippet!r}")
for behind, (hands, share) in opening_rows(sizes).items():
    if not re.search(rf"<tr><td>{behind}</td><td>[^<]*</td><td>{re.escape(hands)}</td><td>{share}</td></tr>", html):
        fails.append(f"opening-range row for {behind} players behind is not '{hands}' ({share})")
for behind, seat in ((5, "Early (under the gun)"), (4, "Middle (hijack)"), (3, "Cutoff"), (2, "Button")):
    if f"<tr><td>{seat}</td><td>{opening_rows(sizes)[behind][0]}</td></tr>" not in html:
        fails.append(f"the 6-handed table does not show the row for {behind} players behind at '{seat}'")
print(f"{len(CLAIMS)} quoted figures and {len(opening_rows(sizes))} opening-range rows checked")

for f in fails:
    print("FAIL:", f)
print("strategy page matches the published data" if not fails else f"{len(fails)} problem(s)")
sys.exit(1 if fails else 0)
