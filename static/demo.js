// The scripted demo's pacing: the hands of GET /demo/script, one event at a time. No DOM; the view draws.
//
//   view.startHand(hand)    a hand begins
//   view.showEvent(event)   the next event of it
//   view.finishHand(hand)   it is over (for the list of hands played so far)
//   view.done()             every hand has been shown

export const EVENT_MS = 1350; // after an ordinary event
export const HIGHLIGHT_MS = 2400; // after one worth reading
export const BETWEEN_HANDS_MS = 1800;

/** The pot at each event. The script gives only the stacks, so it is the chips that are missing from them; once the
 *  winners have been paid it is what they were paid. */
export function demoPots(hand) {
  const result = hand.events.find((e) => e.kind === "hand_result");
  const inFront = (event) => event.players.reduce((sum, p) => sum + p.stack, 0);
  const paid = Object.values(result.payouts).reduce((sum, amount) => sum + amount, 0);
  let over = false;
  let pot = 0;
  return hand.events.map((event) => {
    over = over || event === result;
    if (over) return paid;
    pot = inFront(result) - inFront(event) || pot; // the last action's stacks already hold the winnings
    return pot;
  });
}

const DOES = { FOLD: "folds", CHECK: "checks", CALL: "calls", BET: "bets", RAISE: "raises to", ALL_IN: "goes all in" };

/** An event in a few words, and where the "action on" light is: a player, the winners, or the dealer. */
export function demoSays(event) {
  if (!event) return { say: "", light: [] };
  if (event.kind === "action") {
    return { say: [event.actor, DOES[event.action], event.amount].filter(Boolean).join(" "), light: [event.actor] };
  }
  if (event.kind === "hand_result") {
    const won = Object.entries(event.payouts);
    return { say: won.map(([who, amount]) => `${who} wins ${amount}`).join(", "), light: won.map(([who]) => who) };
  }
  if (event.kind === "rabbit_hunt") return { say: "Rabbit Runner", light: "dealer" };
  if (event.kind === "deal") return { say: "The deal", light: "dealer" };
  const street = /^(Flop|Turn|River):/.exec(event.narration);
  return { say: street ? `The ${street[1].toLowerCase()}` : "The pots", light: "dealer" };
}

export function createDemo({ view, setTimer = (fn, ms) => setTimeout(fn, ms) }) {
  let run = 0; // a newer play() or stop() makes the older loop give up
  let skipping = false;
  let endPause = null;

  function pause(ms) {
    if (skipping) return Promise.resolve();
    return new Promise((resolve) => {
      endPause = resolve;
      setTimer(() => {
        if (endPause === resolve) endPause = null;
        resolve();
      }, ms);
    });
  }

  function cutPause() {
    const resolve = endPause;
    endPause = null;
    if (resolve) resolve();
  }

  return {
    async play(hands) {
      cutPause();
      const mine = ++run;
      for (const hand of hands) {
        if (mine !== run) return;
        skipping = false;
        view.startHand(hand);
        for (const event of hand.events) {
          if (mine !== run) return;
          view.showEvent(event);
          await pause(event.highlight ? HIGHLIGHT_MS : EVENT_MS);
        }
        if (mine !== run) return;
        view.finishHand(hand);
        skipping = false; // skipping a hand still leaves a moment to read how it ended
        await pause(BETWEEN_HANDS_MS);
      }
      if (mine === run) view.done();
    },

    /** Shows the rest of the current hand at once. */
    skip() {
      skipping = true;
      cutPause();
    },

    stop() {
      run++;
      cutPause();
    },
  };
}
