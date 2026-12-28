# Browser pass, December 2026

An automated pass through the demo table and the Strategy Guide with Playwright (Chromium), at phone (390 px),
tablet (820 px) and desktop (1440 px) widths. Screenshots are in `docs/browser-pass-2026-12/` (`before-*` from the
unfixed code, `after-*` with the fixes in this change); the raw check output is `results.json` there. The script is
`tools/browser_pass.js` and can be re-run:

```
python3 -m uvicorn api:app --port 8000 &
node tools/browser_pass.js http://localhost:8000 /tmp/browser-pass            # /app/
node tools/browser_pass.js http://localhost:8000 /tmp/browser-pass /app/legacy/  # the previous client
```

Start the server with `HOLDEM_PLUS_RATE_LIMITS=off`. Since ledger S30 the widths are 390, 768 and 1100 px, and a last
argument such as `1,2` runs only those parts, so that parts can run side by side. The findings below are from the first pass, on the old client. (Since ledger S28 the then new client is `/app/`
and the old one `/app/legacy/`.)

**Where it ran.** The session's container could not reach `holdem-plus-demo.onrender.com` (network policy), so the
full scripted pass ran against the same `main` code served locally (`a82c7a2`, which is what Render deploys). The
live URL was then opened in a separate cloud browser at phone and desktop width: the demo page and the guide load
and match the repo. The first visit after idle showed Render's "waking up" page for about 26 seconds before the
demo appeared (the free-plan cold start already tracked for the hosting decision).

**What this is not.** It is an automated browser pass, not the person-at-a-real-phone click-through the project
rule asks for. That is the next step (the owner's click-through), using this report as its checklist.

## POLISH_PLAN Phase 0 checklist

| Item | Result | Screenshot |
|---|---|---|
| "Tests" and "Equity simulation" workflows green | OK: both green on `main` (2026-11-26 runs) | |
| Seat two players, play a hand to completion | OK at phone and desktop | `after-08-hu-facing-raise-phone.jpg` |
| Hand history opens and lists hands, winner highlighted | OK (2 entries, winner rows highlighted) | `after-12-hu-history-desktop.jpg` |
| Rabbit Runner after a fold on the turn; shows in the log and in hand history | OK at phone and desktop | `after-10-hu-rabbit-hunt-phone.jpg` |
| Scripted demo end to end, "Hands played so far" | OK: 2 of 2 showcase hands listed | `after-06-demo-history-phone.jpg` |
| Facing a raise, its size is legible | OK: hint reads "Current bet: 4 (2 to call)" and the felt shows each seat's bet | `after-08-hu-facing-raise-phone.jpg` |
| Fold, play the next hand deep, banner still reads clearly | OK | |
| Preflop all-in: hole cards, flop, 3rd hole card, turn, river each with a pause, then a showdown beat | OK: about 1.3 s per step; hand names shown, winner marked | `after-13-allin-reveal-phone-2.jpg`, `-6.jpg` |
| Normally paced showdown also gets the beat | OK | `after-15-normal-showdown-beat-desktop.jpg` |
| Skip mid-reveal gives a clean end state | **Was broken** when the all-in ended the game: the hint stayed on "Showing how that hand played out…" with an empty felt. Fixed | `before-tournament-end-desktop.jpg`, `after-14-allin-after-skip-desktop.jpg` |
| Seat layout at 4 seats | **Was broken**: side seats hung off the felt and the bottom seat sat on the panel below; on a phone the board was covered. Fixed | `before-seats4-desktop.jpg`, `after-16-seats4-desktop.jpg`, `after-16-seats4-phone.jpg` |
| Seat layout at 6 seats | **Was broken on phones**: seats overlapped each other, the pot line and the action panel, worst at showdown. Fixed. Tablet and desktop were fine | `before-seats6-phone.jpg`, `before-seats6-showdown-phone.jpg`, `after-16-seats6-phone.jpg`, `after-17-seats6-showdown-phone.jpg` |
| Strategy Guide, every chart view, heads-up and 6-handed | OK: 7 views, each draws all 169 cells at both sizes, at all three widths | `after-02-guide-desktop-t-opp1.jpg` |
| "Show the chart data as a table" | OK: 169 hands plus header | `after-03-guide-datatable-phone.jpg` |
| 3-card tab odds cells at phone width | OK: no clipped cells, no sideways page scroll | `after-04-guide-3card-phone.jpg` |
| "Strategy Guide" link under the demo heading on a narrow phone | OK: the line wraps (three lines at 390 px) but the link itself stays on one line | `after-01-landing-phone.jpg` |
| Guide's "Play Hold'em Plus" links (top and closing line) | OK: both point to `index.html` | |
| Console errors | None on any page or width | |

## Other findings

- **Seats showed 6-character ids, not the names people typed** (on the felt, in "Waiting on …", the last-hand
  banner and hand history). Fixed: `/state` now returns `display_names`, and the client uses them everywhere.
  Names are trimmed to one line and capped at 24 characters, and the banner now escapes them before inserting HTML.
- **During the reveal, the last player to act kept the "to act" highlight and their pre-call bet.** Fixed: both are
  cleared when the reveal starts. The stack figure on that seat still shows the moment before the final call; low
  impact, left for the hand-history work.
- **Cold start**: about 26 seconds on Render's branded loading page after idle. Not fixed here; it belongs with the
  demo-protection and hosting work.
- **Style mismatch**: the demo is dark and the guide is light (it follows the system theme). Not a bug; worth a
  decision before the demo is shared widely.

## Changes in this pass

- `static/index.html`: below 640 px the felt becomes a rounded panel with the board on top and seats in a
  two-column grid; on wider screens the side seats are clamped onto the felt and the table has room underneath;
  display names everywhere; an end-of-game message naming the winner with a "Start a new table" button; reveal
  clears the stale highlight and bet.
- `api.py`: `display_names` on the table state; display names trimmed and capped.
- `test_api.py`: two tests for the above (246 pass).

## Owner's click-through of the new client

**Passed: the owner reported it on 2026-12-22.** The per-row results were not recorded.

On a real phone and a real laptop, at https://holdem-plus-demo.onrender.com/app/ (at the time of the click-through: `/app/next/`). The first visit after idle
takes about half a minute. Two players can be two tabs, or the phone and the laptop (join with the table id).

| Check | Phone | Laptop |
|---|---|---|
| Watch the demo to the end; Skip ahead; open "Hands played so far"; Exit demo | | |
| Make a table, join it as a second player, start | | |
| Raise; the other player sees the size of the bet and how much it is to call; the amount box is easy to type in | | |
| Play a hand to showdown; the hands turn up one step at a time and the winner is clear | | |
| Both all in; the replay is readable; Skip cuts it short | | |
| Fold on the turn, then "Rabbit hunt that fold" | | |
| Open Hand history and one hand in it | | |
| Reload: you are back in your seat | | |
| Close the tab, open the page again, "Take your seat back" | | |
| 6 players: no seat covers another or the board | | |
| Several tables: 6 players at tables of 3; look at the other table; you are brought back for your turn | | |
| Strategy Guide and "For poker rooms" links open | | |
| Nothing scrolls sideways; buttons are big enough to tap | | |
