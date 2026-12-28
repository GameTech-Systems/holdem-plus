#!/usr/bin/env bash
# One command that runs every validation layer. The unpack-zip workflow runs this before committing anything,
# and you can run it yourself:   bash sim/run_checks.sh [all|py|sim|sizes|client]
#
#   py   the pytest suite (engine, API, orchestrator, ...)                                   ~10 seconds
#   sim  build the C simulator, run every evaluator/simulator check, rerun the default-seed
#        simulation and require static/strategy.html to match it exactly, then check the
#        push-or-fold model against published heads-up answers                               ~3 minutes
#   sizes regenerate the 2-to-10-player tables (about 5 CPU-minutes, parallel) and require
#        static/strategy-data.json to match them exactly                                    ~2 minutes on 4 cores
#   client the table clients' tests: node --test on static/reveal.js, the recorded states played through /app/ and
#        /app/legacy/ in Chromium, and the screens around the table (history, demo; in the
#        current client also saved seats, raising, display settings and several tables) against a server; and a
#        measurement of every look, table picture and text size, so that no words leave their boxes. Needs Node 22
#        and the playwright package with its Chromium                                       ~2 minutes
#   all  py and sim (default; sizes and client are not included, CI runs them)
#
# Build products go to a temp directory, so the working tree stays clean. Exits non-zero on the first failure.
set -euo pipefail
cd "$(dirname "$0")/.."
mode="${1:-all}"
case "$mode" in all|py|sim|sizes|client) ;; *) echo "usage: bash sim/run_checks.sh [all|py|sim|sizes|client]" >&2; exit 2 ;; esac

step() { printf '\n=== %s ===\n' "$*"; }

run_py() {
  step "pytest"
  python3 -m pip install -q -r requirements.txt
  python3 -m pytest -q
}

run_sim() {
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  step "build simulator"
  gcc -O2 -Wall -Wextra -o "$tmp/equity" sim/holdem_plus_equity.c -lm
  step "evaluator self-test (exact 5- and 7-card counts, 6/7/8-card subset consistency)"
  "$tmp/equity" --selftest
  step "evaluator ordering over all 7,462 distinct 5-card hands"
  python3 sim/exhaustive_check.py "$tmp/equity"
  step "evaluator edge cases"
  python3 sim/edge_cases.py "$tmp/equity"
  step "evaluator random cross-check against hand_evaluator.py"
  python3 sim/cross_check.py "$tmp/equity" 20000
  step "invalid arguments are rejected"
  for args in "--seed 0" "--seed abc" "--seed -1" "--hu-trials 0" "--six-trials x" "--bogus" \
              "--players 1" "--players 11" "--players x" "--trials 100" "--players 3 --trials 1" "--players 3 --six-trials 100"; do
    # shellcheck disable=SC2086
    if "$tmp/equity" $args >/dev/null 2>&1; then echo "accepted invalid arguments: $args"; exit 1; fi
  done
  echo "all twelve invalid invocations rejected"
  step "exact third-card odds"
  python3 sim/third_card_odds.py >/dev/null && echo "assertions passed"
  step "default-seed simulation, then compare with static/strategy.html"
  "$tmp/equity" > "$tmp/results.json"
  python3 sim/check_published.py "$tmp/results.json" static/strategy.html
  step "committed 2-to-10-player tables: conservation, published values, monotonic, buckets, 2-player = heads-up"
  python3 sim/table_sizes.py check static/strategy-data.json --results "$tmp/results.json"
  step "push-or-fold model: Hold'em mode matches the published heads-up answers; static/fold-equity.json is consistent"
  gcc -O2 -Wall -Wextra -fopenmp -o "$tmp/fold_equity" sim/fold_equity.c -lm 2>/dev/null \
    || gcc -O2 -Wall -Wextra -o "$tmp/fold_equity" sim/fold_equity.c -lm
  python3 sim/fold_equity_check.py "$tmp/fold_equity" static/fold-equity.json
}

run_sizes() {
  tmp="$(mktemp -d)"
  trap 'rm -rf "$tmp"' EXIT
  step "build simulator"
  gcc -O2 -Wall -Wextra -o "$tmp/equity" sim/holdem_plus_equity.c -lm
  step "regenerate every table size from 2 to 10 players"
  python3 sim/table_sizes.py run "$tmp/equity" --out "$tmp/table_sizes.json"
  step "committed static/strategy-data.json matches the regeneration"
  cmp static/strategy-data.json "$tmp/table_sizes.json" && echo "identical"
}

run_client() {
  step "reveal, saved-seat, raise, seat-place and demo unit tests"
  node --test tools/client_tests/reveal.test.mjs tools/client_tests/client.test.mjs
  python3 -m pip install -q -r requirements.txt
  for client in /app/ /app/legacy/; do
    step "table client at $client in a browser, played from recorded states"
    CLIENT_PATH="$client" HOLDEM_PLUS_RATE_LIMITS=off node --test tools/client_tests/reveal.browser.test.js
  done
  for client in /app/ /app/legacy/; do
    step "the screens of $client around the table, against a running server"
    CLIENT_PATH="$client" node --test tools/client_tests/screens.browser.test.js
  done
  step "every look, table picture and text size of the four pages: nothing leaves its box"
  node --test tools/client_tests/fit.browser.test.js
}

if [ "$mode" = client ]; then run_client; printf '\nALL CHECKS PASSED (client)\n'; exit 0; fi
if [ "$mode" = sizes ]; then run_sizes; printf '\nALL CHECKS PASSED (sizes)\n'; exit 0; fi
[ "$mode" = sim ] || run_py
[ "$mode" = py ]  || run_sim
printf '\nALL CHECKS PASSED (%s)\n' "$mode"
