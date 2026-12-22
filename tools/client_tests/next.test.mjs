// Unit tests for the parts of static/next/ that have no DOM: the saved seats and the demo's pacing.
//
//   node --test tools/client_tests/next.test.mjs

import test from "node:test";
import assert from "node:assert/strict";

import { createSeatMemory, LOCAL_KEY, SESSION_KEY, MAX_SAVED } from "../../static/next/seats.js";
import { createDemo, EVENT_MS, HIGHLIGHT_MS, BETWEEN_HANDS_MS } from "../../static/next/demo.js";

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

// ---------- demo ----------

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
