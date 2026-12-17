End the ledger session.

1. Run the checks (`bash sim/run_checks.sh py`) and push the branch; open or update the pull request.
2. Rewrite the current-state section of `HANDOFF.md` (keep it short) and tick the step in `docs/LEDGER-PLAN.md`.
3. Name the next step with model and effort, then print one fenced block tagged ledger-sync, in this shape:

```ledger-sync
{"project": "hp", "session": "S<n>", "date": "YYYY-MM-DD", "model": "sonnet", "effort": "high", "outcome": "done | partial | blocked", "pr": 0, "merged": false,
 "steps": {"S<n>": "done"}, "resolved": ["I<n>"], "newIssues": [{"title": "", "detail": "", "severity": "med", "links": ["S<n>"]}],
 "questions": [{"title": "", "detail": "", "options": [{"label": "", "detail": ""}], "default": 0, "neededBy": "S<n>"}],
 "next": {"step": "S<n>", "model": "sonnet", "effort": "medium", "why": ""}, "handoff": "two or three sentences", "note": ""}
```
