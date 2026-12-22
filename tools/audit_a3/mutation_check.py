"""Audit round A3 (ledger S21) evidence script. Plants bugs in scratch copies and sees whether the test suite notices.

Run from anywhere:  python3 tools/audit_a3/mutation_check.py [workers]     (default 4; about a minute and a half)
Different bugs from tools/audit_a1/mutation_check.py, aimed at what round A2 changed. Writes nothing into the repository.
"""
import os, queue, shutil, subprocess, sys, tempfile, threading
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
B, O, API, L, H, S = "betting_state_machine.py", "orchestrator.py", "api.py", "demo_limits.py", "hand_evaluator.py", "side_pots.py"
M = [
    (API, "return bool(expected and token and secrets.compare_digest(expected, token))", "return bool(expected)", "any token is accepted"),
    (API, "if player_id is not None and not _token_ok(player_id, _token_from(request)):", "if False:", "GET /state skips the token check"),
    (API, "if player_id is not None and not _token_ok(player_id, _token_from(websocket)):", "if False:", "WebSocket skips the token check"),
    (API, "show_cards = is_viewer or revealed_at_showdown", "show_cards = is_viewer or revealed_at_showdown or p.folded", "folded hands are shown to everyone"),
    (API, "if not _has_socket_room(session, player_id):", "if False:", "no cap on sockets per table"),
    (API, 'if RATE_LIMITER.check(client, "action") is not None:', "if False:", "WebSocket messages are not rate limited"),
    (L, 'for name in ("cf-connecting-ip", "true-client-ip"):', "for name in ():", "client address taken from a spoofable header"),
    (B, "if action.amount < self.min_raise and action.amount < player.stack:", "if False:", "no minimum bet"),
    (B, "increment = player.committed_this_street - self.current_bet\n            if increment", "pass\n            if increment", "a raise above the stack counts as asked"),
    (B, "self.raise_closed.add(p.player_id)", "pass", "short all-ins reopen raising"),
    (B, "            else:\n                # An all in below the minimum", "            elif before > 0:\n                # An all in below the minimum", "a short opening BET all-in reopens raising"),
    (B, "if len(contenders) == 1 and contenders[0].committed_this_street >= max(", "if False and contenders[0].committed_this_street >= max(", "a lone player with chips is asked to bet"),
    (O, "self.rng = rng or random.SystemRandom()", "self.rng = rng or random.Random()", "Hand shuffles with Mersenne Twister"),
    (O, "        rng = rng or random.SystemRandom()\n        state", "        rng = rng or random.Random()\n        state", "Tournament shuffles with Mersenne Twister"),
    (O, "                if not p.folded:\n                    p.hole_cards", "                if True:\n                    p.hole_cards", "folded players are dealt a plus card"),
    (O, "return self._fold_street.get(player_id) == Street.TURN_BETTING", "return self._fold_street.get(player_id) in (Street.FLOP_BETTING, Street.TURN_BETTING)", "Rabbit Runner offered after a flop fold"),
    (O, "order = self.flow.active_ids_in_seat_order(self._bb_idx)", "order = self.flow.active_ids_in_seat_order(self.button_index)", "preflop action starts left of the button"),
    (O, "key=lambda p: (hand.starting_stacks[p], p)):", "key=lambda p: (-hand.starting_stacks[p], p)):", "order of players busting on one hand flipped"),
    (O, "current_bet = max(self.big_blind, *(p.committed_this_street for p in self.player_states))", "current_bet = max(p.committed_this_street for p in self.player_states)", "a short big blind lowers the price for everyone"),
    (S, "adjusted[pid] -= refund_amount", "adjusted[pid] -= 0", "uncalled bet refunded and left in the pot"),
    (H, "return True, 5  # wheel", "return True, 14  # wheel", "A-2-3-4-5 ranks as ace-high"),
]


def worker(jobs, out, base):
    dst = tempfile.mkdtemp(prefix="hp-a3-", dir=base)
    repo = os.path.join(dst, "repo")
    shutil.copytree(ROOT, repo, ignore=shutil.ignore_patterns(".git", "__pycache__", "docs", "tools", ".claude", ".pytest_cache"))
    def run():
        try:
            return subprocess.run([sys.executable, "-m", "pytest", "-q", "-x", "-p", "no:cacheprovider"], cwd=repo,
                                  capture_output=True, text=True, timeout=300)
        except subprocess.TimeoutExpired:
            return None                  # the suite hung: the bug shows, but no test reports it
    while True:
        try:
            i, m = jobs.get_nowait()
        except queue.Empty:
            return
        if m is None:
            r = run()
            out[i] = "control (no bug planted): " + r.stdout.strip().splitlines()[-1]
            continue
        path = os.path.join(repo, m[0])
        orig = open(path).read()
        if orig.count(m[1]) != 1:
            out[i] = f"STALE     {m[0]:26} {m[3]}"
            continue
        open(path, "w").write(orig.replace(m[1], m[2]))
        r = run()
        open(path, "w").write(orig)
        if r is None:
            out[i] = f"HUNG      {m[0]:26} {m[3]}"
            continue
        failed = next((l[7:90] for l in r.stdout.splitlines() if l.startswith("FAILED")), "")
        out[i] = f"{'CAUGHT' if failed else 'SURVIVED' if r.returncode == 0 else 'ERROR':9} {m[0]:26} {m[3]:58} {failed.split(' - ')[0]}"


# Cached bytecode can outlive a restored file (same second, same size) and make a later mutation look caught.
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
jobs, out = queue.Queue(), {}
for job in enumerate([None, *M]):
    jobs.put(job)
with tempfile.TemporaryDirectory(prefix="hp-a3-mutation-") as base:
    ts = [threading.Thread(target=worker, args=(jobs, out, base)) for _ in range(int(sys.argv[1]) if len(sys.argv) > 1 else 4)]
    [t.start() for t in ts]
    [t.join() for t in ts]
print("\n".join(out[i] for i in sorted(out)))
print(sum(v.startswith("CAUGHT") for v in out.values()), "of", len(M), "planted bugs caught")
