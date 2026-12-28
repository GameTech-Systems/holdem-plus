// Unit tests for the parts of static/ that have no DOM: the saved seats, the sizes of a raise, where the seats go in the
// table picture, and the demo's pacing.
//
//   node --test tools/client_tests/client.test.mjs

import test from "node:test";
import assert from "node:assert/strict";

import { createSeatMemory, LOCAL_KEY, SESSION_KEY, MAX_SAVED } from "../../static/seats.js";
import { createDemo, demoPots, demoSays, EVENT_MS, HIGHLIGHT_MS, BETWEEN_HANDS_MS } from "../../static/demo.js";
import { betSizes, raiseAction } from "../../static/sizes.js";
import { spots } from "../../static/views.js";

// ---------- saved seats ----------

function fakeStorage() {
  const values = new Map();
  return {
    getItem: (key) => (values.has(key) ? values.get(key) : null),
    setItem: (key, value) => values.set(key, String(value)),
    removeItem: (key) => values.delete(key),
  };
}

const seat = (n) => ({ tableId: `t${n}`, playerId: `p${n}`, token: `secret${n}`, name: `N${n}` });
const memoryFor = (api, local, session = fakeStorage()) => createSeatMemory({ api, local, session });

test("a reload gets the tab's own seat; a new tab gets none but sees it saved", () => {
  const local = fakeStorage();
  const session = fakeStorage();
  memoryFor("http://a", local, session).remember(seat(1));
  assert.equal(memoryFor("http://a", local, session).current().playerId, "p1");
  const newTab = memoryFor("http://a", local);
  assert.equal(newTab.current(), null);
  assert.deepEqual(newTab.saved().map((s) => s.tableId), ["t1"]);
});

test("a token is only handed back for the server that issued it", () => {
  const local = fakeStorage();
  const session = fakeStorage();
  memoryFor("http://a", local, session).remember(seat(1));
  const other = memoryFor("http://elsewhere", local, session);
  assert.equal(other.current(), null);
  assert.deepEqual(other.saved(), []);
});

test("two players in one browser are both kept, newest first, up to the cap", () => {
  const local = fakeStorage();
  const memory = memoryFor("http://a", local);
  for (let i = 1; i <= MAX_SAVED + 2; i++) memory.remember(seat(i));
  memory.remember(seat(5)); // taken again: moves to the front, not doubled
  const ids = memory.saved().map((s) => s.playerId);
  assert.equal(ids.length, MAX_SAVED);
  assert.equal(ids[0], "p5");
  assert.equal(new Set(ids).size, ids.length);
});

test("forget removes the seat from both places; leave only from this tab", () => {
  const local = fakeStorage();
  const session = fakeStorage();
  const memory = memoryFor("http://a", local, session);
  memory.remember(seat(1));
  memory.leave();
  assert.equal(memory.current(), null);
  assert.equal(memory.saved().length, 1);
  memory.remember(seat(1));
  memory.forget(seat(1));
  assert.equal(memory.current(), null);
  assert.deepEqual(memory.saved(), []);
});

test("forgetting another seat leaves this tab's alone", () => {
  const memory = memoryFor("http://a", fakeStorage());
  memory.remember(seat(1));
  memory.remember(seat(2));
  memory.forget(seat(1));
  assert.equal(memory.current().playerId, "p2");
});

test("blocked or damaged storage does not break the table", () => {
  const broken = { getItem() { throw new Error("no"); }, setItem() { throw new Error("no"); }, removeItem() { throw new Error("no"); } };
  for (const storage of [broken, null]) {
    const memory = createSeatMemory({ api: "http://a", local: storage, session: storage });
    memory.remember(seat(1));
    memory.forget(seat(1));
    assert.deepEqual([memory.current(), memory.saved()], [null, []]);
  }
  const local = fakeStorage();
  const session = fakeStorage();
  local.setItem(LOCAL_KEY, "{not json");
  session.setItem(SESSION_KEY, '{"tableId": 3}');
  const memory = memoryFor("http://a", local, session);
  assert.deepEqual([memory.current(), memory.saved()], [null, []]);
});

// ---------- how much to raise ----------

test("raise sizes are totals for the street: the least the server takes, half the pot, the pot, everything", () => {
  // Preflop at 1/2, the small blind to act: a pot-size raise is to 6, the usual three times the big blind.
  assert.deepEqual(betSizes({ currentBet: 2, minRaise: 2, pot: 3, toCall: 1, mine: 1, stack: 39 }),
    { min: 4, half: 4, pot: 6, all: 40 });
  // Facing 20 after a raise by 18, with 23 in the middle and 2 already in.
  assert.deepEqual(betSizes({ currentBet: 20, minRaise: 18, pot: 23, toCall: 18, mine: 2, stack: 200 }),
    { min: 38, half: 41, pot: 61, all: 202 });
  // Nothing bet yet.
  assert.deepEqual(betSizes({ currentBet: 0, minRaise: 2, pot: 41, toCall: 0, mine: 0, stack: 100 }),
    { min: 2, half: 21, pot: 41, all: 100 });
});

test("no size is more than the player has", () => {
  assert.deepEqual(betSizes({ currentBet: 20, minRaise: 18, pot: 60, toCall: 18, mine: 2, stack: 25 }),
    { min: 27, half: 27, pot: 27, all: 27 });
});

test("a raise is sent as a total, a bet as the chips put in now, and every chip as an all in", () => {
  const turn = { mine: 2, sizes: { all: 40 }, legal: ["FOLD", "CALL", "RAISE", "ALL_IN"] };
  assert.deepEqual(raiseAction("RAISE", 12, turn), ["RAISE", 12]);
  assert.deepEqual(raiseAction("BET", 12, turn), ["BET", 10]);
  assert.deepEqual(raiseAction("RAISE", 40, turn), ["ALL_IN", 0]);
  assert.deepEqual(raiseAction("BET", 40, { ...turn, mine: 0, legal: ["CHECK", "BET"] }), ["BET", 40]);
});

// ---------- the table picture ----------

test("the first seat is at the bottom, and the order of play goes clockwise", () => {
  for (let n = 2; n <= 10; n++) {
    const all = spots(n);
    assert.equal(all.length, n);
    assert.ok(Math.abs(all[0].c) < 1e-9 && all[0].s === 1 && all[0].y === 1, "at the bottom, in the middle");
    for (let i = 1; i < n; i++) {
      const turn = all[i - 1].c * all[i].s - all[i - 1].s * all[i].c; // positive: clockwise, as y points down
      assert.ok(n === 2 ? Math.abs(turn) < 1e-9 : turn > 0, `seat ${i} of ${n}`);
    }
    // In columns: up the left side, one on top if there is one over, and down the right side.
    const rest = all.slice(1);
    const [left, top, right] = [-1, 0, 1].map((col) => rest.filter((p) => p.col === col));
    assert.deepEqual([left.length, top.length], [right.length, (n - 1) % 2]);
    assert.deepEqual(rest.map((p) => p.col), [...left, ...top, ...right].map((p) => p.col));
    assert.deepEqual(left.map((p) => p.row), right.map((p) => p.row).reverse());
    assert.equal(new Set(all.map((p) => `${p.col} ${p.row}`)).size, n, "no two in one place");
  }
});

// ---------- demo ----------

// A hand of the script, with only what the pot and the words need: 40 chips each, blinds of 1 and 2.
const at = (kind, stacks, more = {}) => ({ kind, narration: "", players: stacks.map((stack) => ({ stack })), ...more });
const SCRIPT_HAND = { events: [
  at("deal", [39, 38]),
  at("action", [38, 38], { actor: "Kai", action: "CALL", amount: null }),
  at("reveal", [38, 38], { narration: "Flop: 9♣ 8♦ 7♠" }),
  at("action", [38, 30], { actor: "Ada", action: "RAISE", amount: 8 }),
  at("action", [38, 42], { actor: "Kai", action: "FOLD", amount: null }), // the winnings are already back
  at("hand_result", [38, 42], { payouts: { Ada: 12 } }),
  at("rabbit_hunt", [37, 42]),
] };

test("the demo's pot is the chips missing from the stacks, then what the winner was paid", () => {
  assert.deepEqual(demoPots(SCRIPT_HAND), [3, 4, 4, 12, 12, 12, 12]);
});

test("the demo says each event in a few words and puts the light where the action is", () => {
  assert.deepEqual(SCRIPT_HAND.events.map(demoSays), [
    { say: "The deal", light: "dealer" },
    { say: "Kai calls", light: ["Kai"] },
    { say: "The flop", light: "dealer" },
    { say: "Ada raises to 8", light: ["Ada"] },
    { say: "Kai folds", light: ["Kai"] },
    { say: "Ada wins 12", light: ["Ada"] },
    { say: "Rabbit Runner", light: "dealer" },
  ]);
  assert.deepEqual(demoSays(null), { say: "", light: [] });
});

const flush = () => new Promise((resolve) => setImmediate(resolve));

const HANDS = [
  { title: "one", events: [{ narration: "a" }, { narration: "b", highlight: true }] },
  { title: "two", events: [{ narration: "c" }, { narration: "d" }] },
];

function demoHarness() {
  const calls = [];
  const timers = [];
  const demo = createDemo({
    view: {
      startHand: (h) => calls.push(`start ${h.title}`),
      showEvent: (e) => calls.push(e.narration),
      finishHand: (h) => calls.push(`finish ${h.title}`),
      done: () => calls.push("done"),
    },
    setTimer: (fn, ms) => timers.push({ fn, ms }),
  });
  const tick = async () => { timers.shift().fn(); await flush(); };
  return { demo, calls, timers, tick };
}

test("the demo shows one event per pause, longer after a highlight", async () => {
  const { demo, calls, timers, tick } = demoHarness();
  demo.play(HANDS);
  const waits = [];
  while (timers.length) {
    waits.push(timers[0].ms);
    await tick();
  }
  assert.deepEqual(calls, ["start one", "a", "b", "finish one", "start two", "c", "d", "finish two", "done"]);
  assert.deepEqual(waits, [EVENT_MS, HIGHLIGHT_MS, BETWEEN_HANDS_MS, EVENT_MS, EVENT_MS, BETWEEN_HANDS_MS]);
});

test("Skip shows the rest of the hand at once, then still pauses before the next", async () => {
  const { demo, calls } = demoHarness();
  demo.play(HANDS);
  demo.skip();
  await flush();
  assert.deepEqual(calls, ["start one", "a", "b", "finish one"]);
});

test("stop ends it, and a timer left over does nothing", async () => {
  const { demo, calls, timers, tick } = demoHarness();
  demo.play(HANDS);
  demo.stop();
  await flush();
  while (timers.length) await tick();
  assert.deepEqual(calls, ["start one", "a"]);
});
