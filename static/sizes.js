// How much a bet or raise may be, for the buttons that offer it. No DOM.
//
// Every amount here is the player's total for this street, the way a raise is announced ("raise to 8"). The server
// takes a bet as the chips put in now instead: raiseAction() turns one into the other.

/** `mine` is what the player already has in on this street, `pot` everything in the middle, theirs included. */
export function betSizes({ currentBet, minRaise, pot, toCall, mine, stack }) {
  const most = mine + stack;
  const raiseBy = (chips) => Math.min(most, currentBet + Math.max(minRaise, Math.round(chips)));
  return { min: raiseBy(0), half: raiseBy((pot + toCall) / 2), pot: raiseBy(pot + toCall), all: most };
}

/** What to send for a total of `to`: every chip is an all in, whichever button it came from. */
export function raiseAction(kind, to, { mine, sizes, legal }) {
  if (to >= sizes.all && legal.includes("ALL_IN")) return ["ALL_IN", 0];
  return [kind, kind === "BET" ? to - mine : to];
}
