// The scripted demo's pacing: the hands of GET /demo/script, one event at a time. No DOM; the view draws.
//
//   view.startHand(hand)    a hand begins
//   view.showEvent(event)   the next event of it
//   view.finishHand(hand)   it is over (for the list of hands played so far)
//   view.done()             every hand has been shown

export const EVENT_MS = 1350; // after an ordinary event
export const HIGHLIGHT_MS = 2400; // after one worth reading
export const BETWEEN_HANDS_MS = 1800;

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
