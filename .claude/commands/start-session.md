Start a ledger session for step $ARGUMENTS.

1. Read `ORIENTATION.md`, then `HANDOFF.md` and `docs/LEDGER-PLAN.md`. The brief pasted above names the step, its decisions and the issues it should resolve; if a private step only points to the ledger, read it there with the claude-artifacts tools.
2. Run the checks before changing anything: `bash sim/run_checks.sh py`. Report any failure before you start.
3. Work on one step only. Branch `claude/hp-<step>-<slug>` from main, small commits, one pull request into main.
4. This repository is public. Nothing from any private repo, private ledger item, partner, pitch or business plan goes into files, commit messages, branch names or PR text.
5. "Done" means the checks pass and the change was seen working; say plainly which of the two it has reached.
