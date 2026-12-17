"""The Strategy Guide's plus-card calculator (static/plus-card.js) must agree with the Python reference
(sim/plus_card_calc.py, which uses the engine's evaluator) on every spot checked. Needs Node.js, which GitHub's
runners have; skipped where it is missing."""

import json
import random
import shutil
import subprocess
from pathlib import Path

import pytest

from poker_types import full_deck
from sim.plus_card_calc import plus_card_odds

ROOT = Path(__file__).parent
NODE = shutil.which("node")

FIXED_SPOTS = [
    (["7c", "7d"], ["Kh", "2s", "9d"]),   # pocket pair, dry flop
    (["Ah", "Kh"], ["7h", "2c", "9d"]),   # suited, one of the suit on the flop
    (["9h", "8h"], ["7c", "6d", "Ks"]),   # open-ended already (no new straight draw possible)
    (["5c", "4c"], ["Ac", "2c", "Kd"]),   # flush draw and wheel draw already
    (["Qs", "Qd"], ["Qh", "Qc", "2s"]),   # quads already
    (["Td", "9d"], ["8d", "7d", "6d"]),   # straight flush already
    (["As", "2d"], ["3h", "9c", "Kh"]),   # wheel draw from the plus card
]


def _random_spots(n, seed=20261217):
    rng = random.Random(seed)
    deck = [str(c) for c in full_deck()]
    spots = []
    for _ in range(n):
        cards = rng.sample(deck, 5)
        spots.append((cards[:2], cards[2:]))
    return spots


@pytest.mark.skipif(NODE is None, reason="Node.js is not installed")
def test_js_calculator_matches_python_reference():
    spots = FIXED_SPOTS + _random_spots(300)
    script = (
        "const pc = require(process.argv[1]);"
        "const spots = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
        "process.stdout.write(JSON.stringify(spots.map(([h, f]) => pc.plusCardOdds(h, f))));"
    )
    proc = subprocess.run(
        [NODE, "-e", script, str(ROOT / "static" / "plus-card.js")],
        input=json.dumps(spots), capture_output=True, text=True, check=True,
    )
    js = json.loads(proc.stdout)
    for (hole, flop), got in zip(spots, js):
        assert got == plus_card_odds(hole, flop), (hole, flop)


def test_reference_counts_on_known_spots():
    pair = plus_card_odds(["7c", "7d"], ["Kh", "2s", "9d"])
    assert pair["unseen"] == 47
    assert pair["byCategory"][3] == 2          # the two remaining sevens make a set
    assert pair["pairsHoleCard"] == 2
    suited = plus_card_odds(["Ah", "Kh"], ["7h", "2c", "9d"])
    assert suited["newFlushDraw"] == 10        # 13 hearts minus the 3 in view
    wheel = plus_card_odds(["As", "2d"], ["3h", "9c", "Kh"])
    assert wheel["newStraightDraw"] == 8       # any 4 or 5 gives A-2-3 plus one: four in the A-5 window
