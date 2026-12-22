// The hand reveal: when a finished hand is played back on the felt, in what order and at what pace.
//
// No DOM and no framework. A client hands createReveal() a `view` that draws, passes every state from the server
// to offer(), and draws that state only when offer() returns false. Card and hand shapes are those of /state's
// `last_hand` and /tables/{id}/hands.
//
// Two things can be new about a finished hand:
//
//   1. Runout steps this client fast-forwarded past. The common case is an early all-in: the engine races through
//      every remaining street inside one action, so the very next state can already have a full board.
//      `runout` is the server's step-by-step record; unseenRunoutSteps() finds the steps the felt has not shown.
//   2. The showdown: each revealed hand's description and the winners. This is new on every hand that reaches a
//      real showdown, because opponents' cards are not sent to a client before then.
//
// A hand that ends by fold has neither (no steps past the fold, no revealed hands), so nothing is played back.
//
// The view:
//   hasSeats()                 are there seats on the felt to animate over?
//   seatedPlayers(state)       the player ids seated in that state (for hands that never reached the felt)
//   drawSeats(players)         draw seats for such a hand, with an empty board
//   begin(hand)                a replay starts: offer Skip (call skip()), clear bets and "to act"
//   showHoleCards(byPlayerId)  turn these players' cards up
//   showBoard(cards)           show these community cards
//   showShowdown(hand, winnerIds)
//   earlierHand(entry)         a hand before the latest one is being caught up on (for the log)
//   error(message)

export const STEP_MS = 1400; // between two cards
export const SHOWDOWN_MS = 2400; // how long the revealed hands stay up
export const MAX_REPLAYED_HANDS = 5;

// The first runout step this client has not effectively seen live. Board length alone is not enough:
// DEAL_FLOP and DEAL_THIRD_HOLE_CARD leave the board the same length (the third card is a hole card), so an
// all-in's card turn-up can land on a step whose board did not grow. Both fields only ever grow across the
// sequence, so everything from the first matching step onward is unseen.
export function unseenRunoutSteps(runout, seenCommunityCount) {
  const idx = runout.findIndex((step) =>
    step.community_cards.length > seenCommunityCount ||
    Object.keys(step.revealed_hole_cards || {}).length > 0
  );
  return idx === -1 ? [] : runout.slice(idx);
}

export function winnerIds(hand) {
  return Object.entries(hand.payouts || {}).filter(([, amount]) => amount > 0).map(([pid]) => pid);
}

function hasShowdown(hand) {
  return Object.keys(hand.revealed_hands || {}).length > 0;
}

/**
 * view        see above
 * loadHands   (table, limit) => promise of the history entries of that table, newest first
 * settle      (state) => draw the newest state received, once a replay is over
 */
export function createReveal({ view, loadHands, settle, setTimer = (fn, ms) => setTimeout(fn, ms) }) {
  let liveCommunityCount = 0;    // community cards seen landing on the felt, for the live hand
  let feltHandNumber = null;     // which hand (the server's hand_number) the seats on the felt belong to
  let feltTable = null;          // which table of the game they are (a game can have several)
  // The last_hand already dealt with (played back, or nothing to play). last_hand stays on every later state, so
  // without this the same hand would be replayed on each one.
  let revealedHandNumber = null;
  let revealedTable = null;
  let active = false;            // a replay is running
  let skipRequested = false;
  let endPause = null;           // ends the pause in progress, for Skip
  let latestState = null;        // newest state offered, drawn when the replay ends

  function pause(ms) {
    if (skipRequested) return Promise.resolve();
    return new Promise((resolve) => {
      endPause = resolve;
      setTimer(() => {
        if (endPause === resolve) endPause = null;
        resolve();
      }, ms);
    });
  }

  async function play(hand, steps, seenCommunityCount) {
    view.begin(hand);
    let shownCommunityCount = seenCommunityCount;
    const shownHoleCardCounts = {};
    for (const step of steps) {
      const revealedHere = step.revealed_hole_cards || {};
      const holeCardsChanged = Object.entries(revealedHere).some(
        ([pid, cards]) => (shownHoleCardCounts[pid] || 0) !== cards.length
      );
      if (holeCardsChanged) {
        view.showHoleCards(revealedHere);
        for (const [pid, cards] of Object.entries(revealedHere)) shownHoleCardCounts[pid] = cards.length;
        await pause(STEP_MS);
      }
      if (step.community_cards.length > shownCommunityCount) {
        view.showBoard(step.community_cards);
        shownCommunityCount = step.community_cards.length;
        await pause(STEP_MS);
      }
    }
    if (hasShowdown(hand)) {
      view.showShowdown(hand, winnerIds(hand));
      await pause(SHOWDOWN_MS);
    }
  }

  // Runs one replay. However it ends, the felt goes back to the newest state: it may have moved on again
  // (blinds forcing all-ins back to back), and offer() will then start the next replay.
  async function replay(body) {
    active = true;
    skipRequested = false;
    try {
      await body();
    } catch (e) {
      console.error(e); // a drawing bug must not leave the table frozen mid-replay
    } finally {
      active = false;
      settle(latestState);
    }
  }

  // A hand can be over as it is dealt (a blind puts a player all in), so one state can arrive with two or more
  // hands finished since the last one. Play them in order from the hand history: the one on the felt over its
  // own seats, any that never reached the felt over seats drawn for it.
  async function replayMissedHands(lastHand, firstNumber) {
    let hands = [];
    try {
      const count = Math.min(MAX_REPLAYED_HANDS, lastHand.hand_number - firstNumber + 1);
      hands = (await loadHands(lastHand.table, count))
        .filter((h) => h.hand_number >= firstNumber && h.hand_number <= lastHand.hand_number)
        .reverse();
    } catch (e) {
      view.error("couldn't load the finished hands: " + e.message);
    }

    for (const entry of hands) {
      const isLatest = entry.hand_number === lastHand.hand_number;
      const finished = isLatest ? lastHand : entry; // only last_hand carries stacks_before_payout
      const onFelt = entry.hand_number === feltHandNumber;
      const seen = onFelt ? liveCommunityCount : 0;
      const steps = unseenRunoutSteps(finished.runout || [], seen);
      if (!isLatest) view.earlierHand(entry);
      if (steps.length === 0 && !hasShowdown(finished)) continue; // ended by a fold
      if (!onFelt) drawPastHand(finished, entry.hand_number);
      await play({ ...finished, hand_number: entry.hand_number }, steps, seen);
    }
  }

  function drawPastHand(finished, handNumber) {
    const folded = new Set(finished.folded_players || []);
    const dealt = new Set([...Object.keys(finished.revealed_hands || {}), ...folded]);
    view.drawSeats(view.seatedPlayers(latestState)
      .filter((pid) => dealt.has(pid))
      .map((pid) => ({ player_id: pid, hole_card_count: 2, folded: folded.has(pid) })));
    feltHandNumber = handNumber;
    feltTable = finished.table;
  }

  // Starts a replay if this state has a finished hand to show. True if it did.
  function startReplay(lastHand) {
    // Hand numbers at one table go up but are not consecutive when there are several tables, so the server says
    // which hand came before this one.
    const sameTable = revealedHandNumber === null || revealedTable === lastHand.table;
    const seen = revealedHandNumber || 0;
    const missed = sameTable && (lastHand.previous_hand_number || 0) > seen;
    const firstNew = missed ? seen + 1 : lastHand.hand_number;
    revealedHandNumber = lastHand.hand_number;
    revealedTable = lastHand.table;

    // With no seats on the felt (first state after loading or reconnecting) there is no live picture to animate
    // over. Nor is a hand from another table (this player has just been moved) replayed over these seats.
    if (!view.hasSeats() || (feltTable !== null && lastHand.table !== feltTable)) return false;

    if (lastHand.hand_number !== feltHandNumber || missed) {
      replay(() => replayMissedHands(lastHand, firstNew));
      return true;
    }
    const steps = unseenRunoutSteps(lastHand.runout || [], liveCommunityCount);
    if (steps.length === 0 && !hasShowdown(lastHand)) return false; // ended by a fold
    replay(() => play(lastHand, steps, liveCommunityCount));
    return true;
  }

  return {
    /** Takes a state from the server. True means: do not draw it now, a replay has the felt. */
    offer(state) {
      latestState = state;
      if (active) return true;
      const lastHand = state.last_hand;
      if (!lastHand || lastHand.hand_number === revealedHandNumber) return false;
      return startReplay(lastHand);
    },

    /** Ends the pause in progress and every later one of this replay. */
    skip() {
      skipRequested = true;
      if (endPause) {
        const resolve = endPause;
        endPause = null;
        resolve();
      }
    },

    /** Call after drawing a live hand, so a later replay knows what has already been seen. */
    liveHandShown({ handNumber, table, communityCount }) {
      feltHandNumber = handNumber;
      feltTable = table;
      liveCommunityCount = communityCount;
    },

    /** Call after clearing the felt (no hand in progress). */
    feltCleared() {
      feltHandNumber = null;
      feltTable = null;
      liveCommunityCount = 0;
    },

    get active() {
      return active;
    },
  };
}
