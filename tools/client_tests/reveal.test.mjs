// Unit tests for static/reveal.js: a fake view and a fake timer, hands taken from the recorded fixtures.
//
//   node --test tools/client_tests/reveal.test.mjs

import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";

import {
  createReveal, unseenRunoutSteps, winnerIds, STEP_MS, SHOWDOWN_MS, MAX_REPLAYED_HANDS,
} from "../../static/reveal.js";

const fixture = (name) => JSON.parse(readFileSync(new URL(`./fixtures/${name}.json`, import.meta.url)));
const flush = () => new Promise((resolve) => setImmediate(resolve)); // let the replay run to its next pause

/** A controller whose view and clock write down what happens. */
function harness({ seats = true, hands = [], loadHands, view = {} } = {}) {
  const calls = [];
  const timers = [];
  const settled = [];
  const loads = [];
  let hasSeats = seats;
  const record = (name) => (...args) => calls.push([name, ...args]);
  const reveal = createReveal({
    view: {
      hasSeats: () => hasSeats,
      seatedPlayers: (state) => state.seated_players,
      drawSeats: record("drawSeats"),
      begin: record("begin"),
      showHoleCards: record("holeCards"),
      showBoard: record("board"),
      showShowdown: record("showdown"),
      earlierHand: record("earlierHand"),
      error: record("error"),
      ...view,
    },
    loadHands: loadHands || (async (table, limit) => { loads.push([table, limit]); return hands.slice(0, limit); }),
    settle: (state) => settled.push(state),
    setTimer: (fn, ms) => timers.push({ fn, ms }),
  });
  return {
    reveal, calls, timers, settled, loads,
    names: () => calls.map((c) => c[0]),
    /** Ends the pause in progress and returns how long it was. */
    async tick() {
      const { fn, ms } = timers.shift();
      fn();
      await flush();
      return ms;
    },
    async runOut() {
      const paused = [];
      await flush();
      while (timers.length) paused.push(await this.tick());
      return paused;
    },
    setSeats(value) { hasSeats = value; },
  };
}

/** The felt has shown the live hand of this state. */
function seen(h, state) {
  h.reveal.liveHandShown({
    handNumber: state.hand.hand_number,
    table: state.viewing_table,
    communityCount: state.hand.community_cards.length,
  });
}

/** Offers the state before the finished hand (live on the felt), then the state that finishes it. */
function finishOnFelt(h, fx, index) {
  const before = fx.states[index - 1];
  h.reveal.offer(before);
  seen(h, before);
  return h.reveal.offer(fx.states[index]);
}

test("unseenRunoutSteps starts at the first step the felt has not shown", () => {
  const { runout } = fixture("showdown").states.at(-1).last_hand;
  assert.deepEqual(unseenRunoutSteps(runout, 0), runout);
  assert.deepEqual(unseenRunoutSteps(runout, 3).map((s) => s.street), ["REVEAL_FOURTH_STREET", "REVEAL_FIFTH_STREET"]);
  assert.deepEqual(unseenRunoutSteps(runout, 5), []);
});

test("unseenRunoutSteps keeps a card turn-up even when the board did not grow", () => {
  const fx = fixture("all_in");
  const { runout } = fx.states[fx.reveal_at].last_hand;
  const third = runout.findIndex((s) => s.street === "DEAL_THIRD_HOLE_CARD");
  assert.equal(runout[third].community_cards.length, 3);
  assert.deepEqual(unseenRunoutSteps(runout.slice(third), 3), runout.slice(third));
});

test("winnerIds lists who was paid", () => {
  assert.deepEqual(winnerIds({ payouts: { a: 10, b: 0, c: 2 } }), ["a", "c"]);
  assert.deepEqual(winnerIds({}), []);
});

test("an all-in plays cards, flop, third card, turn, river, showdown at the set pace", async () => {
  const fx = fixture("all_in");
  const hand = fx.states[fx.reveal_at].last_hand;
  const h = harness();
  assert.equal(finishOnFelt(h, fx, fx.reveal_at), true);

  assert.deepEqual(await h.runOut(), [STEP_MS, STEP_MS, STEP_MS, STEP_MS, STEP_MS, SHOWDOWN_MS]);
  assert.deepEqual(h.names(), ["begin", "holeCards", "board", "holeCards", "board", "board", "showdown"]);
  const sizes = h.calls.slice(1, -1).map(([name, cards]) =>
    name === "board" ? cards.length : Object.values(cards).map((c) => c.length));
  assert.deepEqual(sizes, [[2, 2], 3, [3, 3], 4, 5]);
  assert.deepEqual(h.calls.at(-1), ["showdown", hand, winnerIds(hand)]);
  assert.deepEqual(h.settled, [fx.states[fx.reveal_at]]);
  assert.equal(h.reveal.active, false);
});

test("a showdown watched live has only the showdown to show, and is shown once", async () => {
  const fx = fixture("showdown");
  const last = fx.states.length - 1;
  const h = harness();
  assert.equal(finishOnFelt(h, fx, last), true);
  assert.deepEqual(await h.runOut(), [SHOWDOWN_MS]);
  assert.deepEqual(h.names(), ["begin", "showdown"]);
  assert.equal(h.reveal.offer(fx.states[last]), false, "the same hand must not play again");
});

test("states offered during a replay are held, and the newest one is drawn after it", async () => {
  const fx = fixture("all_in");
  const h = harness();
  finishOnFelt(h, fx, fx.reveal_at);
  assert.equal(h.reveal.active, true);
  assert.equal(h.reveal.offer(fx.states[fx.reveal_at + 1]), true);
  assert.equal(h.settled.length, 0);
  await h.runOut();
  assert.deepEqual(h.settled, [fx.states[fx.reveal_at + 1]]);
});

test("skip ends the pause in progress and every later one", async () => {
  const fx = fixture("all_in");
  const h = harness();
  finishOnFelt(h, fx, fx.reveal_at);
  await flush();
  h.reveal.skip();
  await flush();
  assert.equal(h.settled.length, 1);
  assert.equal(h.names().at(-1), "showdown", "what was left is put up at once");
  assert.equal(h.timers.length, 1, "no pause was started after the skip");
  await h.tick(); // the abandoned pause running out later does nothing
  assert.equal(h.settled.length, 1);
});

test("skip does not carry over to the next replay", async () => {
  const fx = fixture("all_in");
  const h = harness();
  finishOnFelt(h, fx, fx.reveal_at);
  h.reveal.skip();
  await flush();
  h.timers.length = 0;

  const next = structuredClone(fx.states[fx.reveal_at]);
  next.last_hand = { ...next.last_hand, hand_number: 2, previous_hand_number: 1 };
  seen(h, fx.states[fx.reveal_at]);
  h.reveal.liveHandShown({ handNumber: 2, table: next.viewing_table, communityCount: 0 });
  h.reveal.offer(next);
  await flush();
  assert.equal(h.timers.length, 1);
});

test("a fold ending has nothing to replay", () => {
  const fx = fixture("fold");
  const h = harness();
  assert.equal(finishOnFelt(h, fx, fx.states.length - 1), false);
  assert.deepEqual(h.calls, []);
});

test("with no seats on the felt, a hand already finished is not replayed, then or later", () => {
  const fx = fixture("side_pot");
  const h = harness({ seats: false });
  assert.equal(h.reveal.offer(fx.states[0]), false);
  h.setSeats(true);
  seen(h, fx.states[0]);
  assert.equal(h.reveal.offer(fx.states[1]), false);
  assert.deepEqual(h.calls, []);
});

test("a hand from a table whose seats are not on screen is not replayed over them", () => {
  const fx = fixture("all_in");
  const h = harness();
  const before = fx.states[fx.reveal_at - 1];
  h.reveal.offer(before);
  h.reveal.liveHandShown({ handNumber: 1, table: "T2", communityCount: 0 });
  assert.equal(h.reveal.offer(fx.states[fx.reveal_at]), false);
  assert.deepEqual(h.calls, []);
});

test("after the felt is cleared nothing on it counts as seen", async () => {
  const fx = fixture("showdown");
  const last = fx.states.length - 1;
  const h = harness();
  h.reveal.offer(fx.states[last - 1]);
  seen(h, fx.states[last - 1]);
  h.reveal.feltCleared();
  h.reveal.offer(fx.states[last]); // loads the history, as for a hand that never reached the felt
  await h.runOut();
  assert.equal(h.loads.length, 1);
});

test("two hands finished at once play oldest first, the second over seats drawn for it", async () => {
  const fx = fixture("two_hands");
  const [second, first] = fx.hands.hands;
  const h = harness({ hands: fx.hands.hands });
  assert.equal(finishOnFelt(h, fx, fx.states.length - 1), true);

  const paused = await h.runOut();
  assert.deepEqual(paused, [SHOWDOWN_MS, STEP_MS, STEP_MS, STEP_MS, SHOWDOWN_MS]);
  assert.deepEqual(h.loads, [[second.table, 2]]);
  assert.deepEqual(h.names(),
    ["earlierHand", "begin", "showdown", "drawSeats", "begin", "board", "board", "board", "showdown"]);
  assert.equal(h.calls[2][1].hand_number, first.hand_number);
  assert.equal(h.calls.at(-1)[1].hand_number, second.hand_number);
  assert.deepEqual(h.calls[3][1].map((p) => p.hole_card_count), [2, 2]);
  assert.deepEqual(h.settled, [fx.states.at(-1)]);
});

test("a hand that never reached the felt draws only those dealt into it, folded ones marked", async () => {
  const hand = {
    hand_number: 2, previous_hand_number: 1, table: "T1", folded_players: ["c"], payouts: { a: 4 },
    revealed_hands: { a: [], b: [] }, community_cards: [], runout: [],
  };
  const h = harness({ hands: [hand] });
  h.reveal.liveHandShown({ handNumber: 7, table: "T1", communityCount: 0 });
  h.reveal.offer({ last_hand: hand, seated_players: ["d", "c", "b", "a"] });
  await h.runOut();
  const [, players] = h.calls.find((c) => c[0] === "drawSeats");
  assert.deepEqual(players.map((p) => [p.player_id, p.folded]), [["c", true], ["b", false], ["a", false]]);
});

test("at most five finished hands are asked for", async () => {
  const fx = fixture("two_hands");
  const h = harness();
  const state = structuredClone(fx.states.at(-1));
  state.last_hand.hand_number = 40;
  state.last_hand.previous_hand_number = 39;
  h.reveal.liveHandShown({ handNumber: 1, table: state.last_hand.table, communityCount: 0 });
  h.reveal.offer(state);
  await h.runOut();
  assert.deepEqual(h.loads, [[state.last_hand.table, MAX_REPLAYED_HANDS]]);
});

test("if the history cannot be loaded the live table comes back", async () => {
  const fx = fixture("two_hands");
  const h = harness({ loadHands: async () => { throw new Error("offline"); } });
  finishOnFelt(h, fx, fx.states.length - 1);
  await flush();
  assert.deepEqual(h.calls, [["error", "couldn't load the finished hands: offline"]]);
  assert.equal(h.settled.length, 1);
  assert.equal(h.reveal.active, false);
});

test("a view that throws does not leave the felt held for good", async (t) => {
  const fx = fixture("all_in");
  const logged = t.mock.method(console, "error", () => {});

  const h = harness({ view: { showHoleCards: () => { throw new Error("no seat"); } } });
  finishOnFelt(h, fx, fx.reveal_at);
  await flush();
  assert.equal(h.reveal.active, false);
  assert.equal(h.settled.length, 1);
  assert.equal(logged.mock.calls[0].arguments[0].message, "no seat");
});
