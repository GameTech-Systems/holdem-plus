// The screens around the table: taking a seat back, choosing a raise, hand history, the display settings, the scripted
// demo and games over several tables.
// Unlike reveal.browser.test.js these run against a real server, with the other players played through the API.
//
//   node --test tools/client_tests/screens.browser.test.js
//
// Starts its own server (python3 -m uvicorn); set BASE_URL to use one that is already running with
// HOLDEM_PLUS_RATE_LIMITS=off.

const test = require('node:test');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const net = require('node:net');
const path = require('node:path');
const { chromium } = require('playwright');

const ROOT = path.resolve(__dirname, '../..');
let server, base, browser;

function freePort() {
  return new Promise((resolve) => {
    const probe = net.createServer().listen(0, '127.0.0.1', () => {
      const { port } = probe.address();
      probe.close(() => resolve(port));
    });
  });
}

test.before(async () => {
  base = process.env.BASE_URL;
  if (!base) {
    const port = await freePort();
    base = `http://127.0.0.1:${port}`;
    server = spawn('python3', ['-m', 'uvicorn', 'api:app', '--host', '127.0.0.1', '--port', String(port)], {
      cwd: ROOT,
      env: { ...process.env, HOLDEM_PLUS_RATE_LIMITS: 'off', HOLDEM_PLUS_DB: '' },
      stdio: ['ignore', 'ignore', 'inherit'],
    });
    for (let tries = 0; ; tries++) {
      if (await fetch(`${base}/health`).then((r) => r.ok, () => false)) break;
      if (tries > 200 || server.exitCode !== null) throw new Error('the server did not start');
      await new Promise((r) => setTimeout(r, 100));
    }
  }
  browser = await chromium.launch();
});

test.after(async () => {
  if (browser) await browser.close();
  if (server) server.kill();
});

// ---------- the other players, through the API ----------

async function call(route, body, token) {
  const resp = await fetch(base + route, {
    method: body ? 'POST' : 'GET',
    headers: { 'Content-Type': 'application/json', ...(token ? { 'X-Guest-Token': token } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const out = await resp.json();
  assert.ok(resp.ok, `${route}: ${resp.status} ${JSON.stringify(out)}`);
  return out;
}

async function apiPlayer(name, tableId) {
  const guest = await call('/guest', { display_name: name });
  await call(`/tables/${tableId}/join`, { player_id: guest.player_id }, guest.token);
  return guest;
}

const stateOf = (tableId, who) =>
  call(`/tables/${tableId}/state` + (who ? `?player_id=${who.player_id}` : ''), null, who && who.token);

/** The player to act folds, or checks where folding is not offered. */
async function moveFor(tableId, who) {
  const { hand } = await stateOf(tableId, who);
  const action = ['FOLD', 'CHECK', 'CALL'].find((a) => hand.legal_actions.includes(a));
  await call(`/tables/${tableId}/actions`, { player_id: who.player_id, action_type: action }, who.token);
}

// ---------- a browser ----------

async function openPage(t, context) {
  if (!context) {
    context = await browser.newContext();
    t.after(() => context.close());
  }
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => {
    // A seat that is gone answers 404 or 403, which Chromium reports whatever the page does about it.
    if (m.type() === 'error' && !/status of (403|404)/.test(m.text())) errors.push(`console: ${m.text()}`);
  });
  await page.route('**/favicon.ico', (route) => route.fulfill({ status: 204 }));
  await page.goto(`${base}/app/`);
  return { context, page, noErrors: () => assert.deepEqual(errors, []) };
}

const text = (page, selector) => page.locator(selector).textContent();
const until = (page, fn, arg) => page.waitForFunction(fn, arg, { timeout: 10_000 });

async function newTable(page, name) {
  await page.fill('#display-name', name);
  await page.click('#btn-new-table');
  await page.waitForSelector('#lobby-panel', { state: 'visible' });
  return text(page, '#lobby-table-id');
}

/** A started two-player table: the browser is Ann, the API plays Bo. */
async function headsUp(t) {
  const tab = await openPage(t);
  await watchSockets(tab.page);
  const guest = tab.page.waitForResponse((r) => r.url().endsWith('/guest')).then((r) => r.json());
  const tableId = await newTable(tab.page, 'Ann');
  const bo = await apiPlayer('Bo', tableId);
  await tab.page.click('#btn-start-table');
  await tab.page.waitForSelector('#seats .seat.you');
  return { ...tab, tableId, bo, ann: await guest };
}

const seatNames = (page) => page.locator('#seats .seat .name').allTextContents();

// ---------- taking a seat back ----------

test('a reload keeps the seat, and it can still act', async (t) => {
  const { page, tableId, bo, noErrors } = await headsUp(t);
  const before = await seatNames(page);
  await page.reload();
  await page.waitForSelector('#seats .seat.you');
  assert.deepEqual(await seatNames(page), before);
  assert.equal(await page.locator('#setup-panel').isVisible(), false);

  // Ann acts from the reloaded page: play Bo until it is her turn.
  if ((await stateOf(tableId, bo)).hand.current_actor === bo.player_id) await moveFor(tableId, bo);
  await page.waitForSelector('#actions button.danger');
  const hands = (await stateOf(tableId)).hands_completed;
  await page.click('#actions button.danger'); // fold
  await until(page, (n) => latestReceivedState.hands_completed > n, hands);
  noErrors();
});

test('a new tab offers the seat and takes it back on a click; a second player can still sit down', async (t) => {
  const first = await openPage(t);
  const tableId = await newTable(first.page, 'Ann');

  // Another tab of the same browser is not put into Ann's seat: it can join as somebody else.
  const second = await openPage(t, first.context);
  await second.page.waitForSelector('#saved-seats', { state: 'visible' });
  assert.match(await text(second.page, '#saved-seats'), new RegExp(`Table ${tableId} as Ann`));
  assert.equal(await second.page.locator('#lobby-panel').isVisible(), false);
  await second.page.fill('#display-name', 'Bo');
  await second.page.fill('#join-table-id', tableId);
  await second.page.click('#btn-join-table');
  await second.page.waitForSelector('#lobby-panel', { state: 'visible' });
  await until(second.page, () => document.getElementById('lobby-seated').textContent === '2');
  await second.page.click('#btn-start-table');
  await second.page.waitForSelector('#seats .seat.you');

  // Ann's tab is closed; a third one takes her seat back.
  await first.page.close();
  const third = await openPage(t, first.context);
  const annRow = third.page.locator('.saved-seat', { hasText: 'as Ann' });
  await annRow.getByRole('button', { name: 'Take your seat back' }).click();
  await third.page.waitForSelector('#seats .seat.you');
  assert.match(await text(third.page, '#seats .seat.you .name'), /^Ann \(you\)/);

  // Stepping away keeps the seat in the list, and a reload then stays on the start page.
  await third.page.click('#btn-leave-table');
  await third.page.waitForSelector('#saved-seats', { state: 'visible' });
  assert.equal(await third.page.locator('.saved-seat').count(), 2);
  second.noErrors();
  third.noErrors();
});

test('a seat at a table that is gone is dropped, and a forgotten one stays forgotten', async (t) => {
  const tab = await openPage(t);
  const tableId = await newTable(tab.page, 'Ann');
  await tab.page.evaluate(() => {
    const seats = JSON.parse(localStorage.getItem('holdemplus.seats'));
    seats.push({ ...seats[0], tableId: 'nowhere0', name: 'Ghost' });
    localStorage.setItem('holdemplus.seats', JSON.stringify(seats));
  });
  await tab.page.click('#btn-leave-lobby');
  await tab.page.waitForSelector('.saved-seat');
  assert.equal(await tab.page.locator('.saved-seat').count(), 1);
  assert.match(await text(tab.page, '.saved-seat'), new RegExp(tableId));

  await tab.page.click('.saved-seat button:text("Forget")');
  await tab.page.waitForSelector('#saved-seats', { state: 'hidden' });
  await tab.page.reload();
  await tab.page.waitForSelector('#setup-panel', { state: 'visible' });
  assert.equal(await tab.page.evaluate(() => localStorage.getItem('holdemplus.seats')), '[]');
  tab.noErrors();
});

test('a reload of a tab whose table is gone says so and offers a new one', async (t) => {
  const tab = await openPage(t);
  await newTable(tab.page, 'Ann');
  await tab.page.evaluate(() => {
    const seat = JSON.parse(sessionStorage.getItem('holdemplus.seat'));
    sessionStorage.setItem('holdemplus.seat', JSON.stringify({ ...seat, tableId: 'nowhere0' }));
  });
  await tab.page.reload();
  await tab.page.waitForSelector('#setup-panel', { state: 'visible' });
  assert.match(await text(tab.page, '#setup-hint'), /nowhere0 is no longer there/);
  tab.noErrors();
});

// ---------- the connection ----------

test('pressing Start opens one socket, also once the lobby poll has seen the game begin', async (t) => {
  const tab = await openPage(t);
  let sockets = 0;
  tab.page.on('websocket', () => sockets++);
  const tableId = await newTable(tab.page, 'Ann');
  await apiPlayer('Bo', tableId);
  await tab.page.click('#btn-start-table');
  await tab.page.waitForSelector('#seats .seat.you');
  await tab.page.waitForTimeout(2000); // the lobby asks every 1.5 s
  assert.equal(sockets, 1);
  tab.noErrors();
});

/** Wraps the page's WebSocket, so that a test can drop the connection: window.sockets holds all it has opened. */
const watchSockets = (page) => page.evaluate(() => {
  const Real = window.WebSocket;
  window.sockets = [];
  window.WebSocket = class extends Real {
    constructor(...args) {
      super(...args);
      window.sockets.push(this);
    }
  };
});

test('a dropped connection comes back, and the player can act over it', async (t) => {
  const tab = await openPage(t);
  const { page } = tab;
  await watchSockets(page);
  const guest = page.waitForResponse((r) => r.url().endsWith('/guest')).then((r) => r.json());
  const tableId = await newTable(page, 'Ann');
  const bo = await apiPlayer('Bo', tableId);
  await page.click('#btn-start-table');
  await page.waitForSelector('#seats .seat.you');
  await page.evaluate(() => sockets[0].close());
  await until(page, () => sockets.length === 2 && sockets[1].readyState === WebSocket.OPEN);
  const { player_id: ann } = await guest;
  if ((await stateOf(tableId, bo)).hand.current_actor !== ann) await moveFor(tableId, bo);
  await until(page, (id) => latestReceivedState.hand.current_actor === id, ann);
  // From here on only the socket can bring news.
  await page.route('**/state*', (route) => route.abort());
  const { turn } = (await stateOf(tableId)).hand;
  await page.click('#actions button.danger');
  await until(page, (was) => latestReceivedState.hand.turn !== was, turn);
  assert.equal(await page.evaluate(() => sockets.length), 2);
});

test('a table the server has lost says so and offers a new one', async (t) => {
  const { page, noErrors } = await headsUp(t);
  // As after a restart without a saved copy: no socket, and 404 for everything about the table.
  await page.route('**/tables/**', (route) => route.fulfill({ status: 404, contentType: 'application/json', body: '{"detail":"No such table"}' }));
  await page.evaluate(() => sockets[0].close());
  await page.waitForFunction(() => /This table has ended/.test(document.getElementById('turn-hint').textContent), null, { timeout: 15_000 });
  assert.equal(await page.locator('.main-buttons').count(), 0);
  await page.click('#actions button:text("Start a new table")');
  await page.waitForSelector('#setup-panel', { state: 'visible' });
  noErrors();
});

test('a double tap acts once', async (t) => {
  const { page, tableId, bo, ann, noErrors } = await headsUp(t);
  const live = async () => (await stateOf(tableId)).hand;
  // Preflop: the small blind calls and the big blind checks. The big blind acts first on the flop, where the second tap
  // of a double tap on Check would land.
  if ((await live()).current_actor === ann.player_id) {
    await page.locator('.main-buttons button', { hasText: 'Call' }).click();
    await until(page, (id) => latestReceivedState.hand.current_actor !== id, ann.player_id);
    await call(`/tables/${tableId}/actions`, { player_id: bo.player_id, action_type: 'CHECK' }, bo.token);
    // Bo is the big blind of this hand; let Bo fold, so that Ann has it in the next.
    await moveFor(tableId, bo);
  }
  await until(page, (id) => latestReceivedState.hand.current_actor !== id, ann.player_id);
  await call(`/tables/${tableId}/actions`, { player_id: bo.player_id, action_type: 'CALL' }, bo.token);
  await page.waitForTimeout(400); // so that this is not itself the second half of a double tap
  await page.locator('.main-buttons button', { hasText: 'Check' }).dblclick({ delay: 20 });
  await until(page, () => latestReceivedState.hand.community_cards.length === 3);
  await page.waitForTimeout(500);
  assert.equal((await live()).current_actor, ann.player_id, 'the second tap checked the flop');

  // Folding there ends the hand, and Ann acts first in the next one.
  const before = (await stateOf(tableId)).hands_completed;
  await page.locator('.main-buttons button', { hasText: 'Fold' }).dblclick({ delay: 20 });
  await until(page, (n) => latestReceivedState.hands_completed > n, before);
  await page.waitForTimeout(500);
  assert.equal((await stateOf(tableId)).hands_completed, before + 1);
  assert.equal((await live()).current_actor, ann.player_id);
  noErrors();
});

test('a double tap on New table makes one table', async (t) => {
  const { page, noErrors } = await openPage(t);
  let made = 0;
  page.on('request', (r) => { if (r.method() === 'POST' && r.url().endsWith('/tables')) made++; });
  await page.locator('#btn-new-table').dblclick();
  await page.waitForSelector('#lobby-panel', { state: 'visible' });
  await page.waitForTimeout(300);
  assert.equal(made, 1);
  noErrors();
});

test('a player who is knocked out is told their place, and sees who won', async (t) => {
  const tab = await openPage(t);
  const { page } = tab;
  const guest = page.waitForResponse((r) => r.url().endsWith('/guest')).then((r) => r.json());
  const tableId = await newTable(page, 'Ann');
  const others = [await apiPlayer('Bo', tableId), await apiPlayer('Cy', tableId)];
  await page.click('#btn-start-table');
  await page.waitForSelector('#seats .seat.you');
  const ann = await guest;
  const all = [ann, ...others];
  // Ann is all in whenever she can be; the others call her and fold to each other.
  for (let i = 0; i < 300; i++) {
    const { hand, places, status } = await stateOf(tableId);
    if (places[ann.player_id] || status === 'complete') break;
    const who = all.find((p) => p.player_id === hand.current_actor);
    const { legal_actions: legal } = (await stateOf(tableId, who)).hand;
    const push = who === ann || hand.players.some((p) => p.player_id === ann.player_id && p.all_in);
    const want = push ? ['ALL_IN', 'CALL', 'CHECK'] : ['CHECK', 'CALL'];
    await call(`/tables/${tableId}/actions`, { player_id: who.player_id, action_type: want.find((a) => legal.includes(a)) }, who.token);
  }
  const { places, status } = await stateOf(tableId);
  const said = places[ann.player_id] === 1 ? 'You won the game.'
    : `You are out: ${{ 2: '2nd', 3: '3rd' }[places[ann.player_id]]} of 3.${status === 'complete' ? '' : ' You can watch the rest of the game here.'}`;
  for (let i = 0; i < 40 && await text(page, '#table-line') !== said; i++) {
    await page.locator('#actions button:text("Skip")').click({ timeout: 300 }).catch(() => {});
  }
  assert.equal(await text(page, '#table-line'), said);
  assert.equal(await page.locator('#table-line').isVisible(), true);
  tab.noErrors();
});

test('the dealer button and the blinds are marked, and Rabbit Runner shows its price and the card', async (t) => {
  const { page, tableId, bo, ann, noErrors } = await headsUp(t);
  const move = async () => {
    const { hand } = await stateOf(tableId);
    const who = hand.current_actor === ann.player_id ? ann : bo;
    const { legal_actions: legal } = (await stateOf(tableId, who)).hand;
    return (kind) => call(`/tables/${tableId}/actions`, { player_id: who.player_id, action_type: kind || (legal.includes('CHECK') ? 'CHECK' : 'CALL') }, who.token);
  };
  const marks = async () => Object.fromEntries(await page.locator('#seats .seat').evaluateAll((seats) =>
    seats.map((seat) => [seat.dataset.playerId, [...seat.querySelectorAll('.mark')].map((m) => m.textContent)])));
  const { hand } = await stateOf(tableId);
  assert.deepEqual(await marks(), { [hand.button]: ['D', 'SB'], [hand.big_blind_player]: ['BB'] });

  // Ann folds on the turn, if need be in the second hand.
  for (let i = 0; i < 20; i++) {
    const { hand: live } = await stateOf(tableId);
    if (live.community_cards.length === 4 && live.current_actor === ann.player_id) break;
    await (await move())();
  }
  await (await move())('FOLD');
  const button = page.getByRole('button', { name: 'Rabbit Runner: see the river for 1' });
  await button.waitFor({ timeout: 15_000 });
  const answer = page.waitForResponse('**/rabbit-hunt').then((r) => r.json());
  await button.click();
  const [river] = (await answer).river;
  await page.waitForSelector('.rabbit .card.peek');
  const said = { rank: river[0] === 'T' ? '10' : river[0], suit: { c: '♣', d: '♦', h: '♥', s: '♠' }[river[1]] };
  assert.match(await text(page, '.rabbit > span'), new RegExp(`The river would have been ${said.rank}${said.suit}.*You paid 1\\.`));
  await page.reload(); // the server remembers it
  await page.waitForSelector('.rabbit .card.peek');
  noErrors();
});

// ---------- choosing a raise ----------

test('the raise button sends what it says: a size, a typed amount, or everything', async (t) => {
  const { page, tableId, bo, ann, noErrors } = await headsUp(t);
  const raise = page.locator('#actions button.raise');
  const live = async () => (await stateOf(tableId)).hand;
  const stackOf = (hand, who) => hand.players.find((p) => p.player_id === who.player_id);
  if ((await live()).current_actor === bo.player_id) await call(`/tables/${tableId}/actions`, { player_id: bo.player_id, action_type: 'CALL' }, bo.token);
  await raise.waitFor();

  // The smallest raise is offered first; half the pot and the pot are never less than it.
  let hand = await live();
  assert.equal(await raise.textContent(), `Raise to ${hand.current_bet + hand.min_raise}`);
  await page.fill('#actions input', '3');
  assert.equal(await raise.textContent(), 'At least 4');
  assert.equal(await raise.isDisabled(), true);
  await page.fill('#actions input', '9');
  assert.equal(await raise.textContent(), 'Raise to 9');
  await raise.click();
  await until(page, (id) => latestReceivedState.hand.current_actor !== id, ann.player_id);
  hand = await live();
  assert.deepEqual([hand.current_bet, stackOf(hand, ann).stack], [9, 31]);

  // Bo raises as little as he may; Ann answers with everything.
  await call(`/tables/${tableId}/actions`, { player_id: bo.player_id, action_type: 'RAISE', amount: 9 + hand.min_raise }, bo.token);
  await raise.waitFor();
  await page.waitForTimeout(400); // a press sooner after the last one counts as a double tap
  await page.click('.sizes button:text("All in")');
  assert.equal(await raise.textContent(), 'All in 40');
  await raise.click();
  await until(page, (id) => latestReceivedState.hand.current_actor !== id, ann.player_id);
  hand = await live();
  assert.deepEqual([hand.current_bet, stackOf(hand, ann).stack, stackOf(hand, ann).all_in], [40, 0, true]);
  noErrors();
});

// ---------- the display settings ----------

const PAGES = { '': 'felt', 'strategy.html': 'daylight', 'operator.html': 'daylight', 'analytics.html': 'daylight' };
const display = (page) => page.evaluate(() => {
  const { look, table, text, cards } = document.documentElement.dataset;
  return { look, table, text, cards, background: getComputedStyle(document.body).backgroundColor };
});
const BACKGROUND = { felt: 'rgb(13, 42, 32)', daylight: 'rgb(238, 242, 241)', night: 'rgb(8, 9, 11)' };
const START = { table: 'small', text: 'normal', cards: 'two' };

test('each page starts with its own look; a choice holds for all four, in every tab, after a reload and never on paper', async (t) => {
  const tabs = {};
  let context;
  for (const [name, look] of Object.entries(PAGES)) {
    const tab = await openPage(t, context);
    context = tab.context;
    await tab.page.goto(`${base}/app/${name}`);
    assert.deepEqual(await display(tab.page), { look, ...START, background: BACKGROUND[look] }, name);
    tabs[name] = tab;
  }

  // One tab chooses; the others follow without a reload.
  await tabs['strategy.html'].page.click('look-settings button:text("Night")');
  const table = tabs[''].page;
  await table.click('look-settings summary');
  for (const choice of ['Large', 'Largest', 'Four colours']) await table.locator('look-settings .display-panel').getByRole('button', { name: choice, exact: true }).first().click();
  const chosen = { look: 'night', table: 'large', text: 'largest', cards: 'four', background: BACKGROUND.night };
  for (const [name, { page, noErrors }] of Object.entries(tabs)) {
    await until(page, () => document.documentElement.dataset.cards === 'four');
    assert.deepEqual(await display(page), chosen, name);
    await page.reload();
    assert.deepEqual(await display(page), chosen, `${name} after a reload`);
    assert.equal(await page.locator('look-settings button:text("Night")').getAttribute('aria-pressed'), 'true');
    await page.emulateMedia({ media: 'print' });
    assert.equal((await display(page)).background, BACKGROUND.daylight, `${name} on paper`);
    noErrors();
  }
});

test('a damaged or blocked store leaves the settings working for the page', async (t) => {
  const { page, noErrors } = await openPage(t);
  await page.evaluate(() => localStorage.setItem('holdemplus.look', '{"look":"plaid","table":7'));
  await page.reload();
  assert.equal((await display(page)).look, 'felt');
  await page.addInitScript(() => { Object.defineProperty(window, 'localStorage', { get() { throw new Error('blocked'); } }); });
  await page.reload();
  await page.click('look-settings button:text("Daylight")');
  assert.equal((await display(page)).background, BACKGROUND.daylight);
  noErrors();
});

// ---------- hand history ----------

test('hand history lists finished hands and keeps up while open', async (t) => {
  const { page, tableId, bo, ann, noErrors } = await headsUp(t);
  const playHand = async () => {
    const { hands_completed: done, hand } = await stateOf(tableId);
    await moveFor(tableId, hand.current_actor === ann.player_id ? ann : bo);
    await until(page, (n) => latestReceivedState.hands_completed > n, done);
  };

  await playHand();
  assert.equal(await text(page, '#hand-history-count'), '(1)');
  await page.click('#hand-history-panel > summary');
  await page.waitForSelector('#hand-history-list .history-entry');
  assert.equal(await page.locator('#hand-history-list .history-entry').count(), 1);

  await playHand();
  await until(page, () => document.querySelectorAll('#hand-history-list .history-entry').length === 2);
  const first = page.locator('#hand-history-list .history-entry').first();
  assert.match(await first.locator('summary').textContent(), /Hand #2.*(Ann|Bo) wins \d/);
  await first.locator('summary').click();
  assert.match(await first.locator('.history-detail').textContent(), /Folded/);
  noErrors();
});

// ---------- the demo ----------

test('the demo plays, skips, keeps the hands played and can be left', async (t) => {
  const tab = await openPage(t);
  const { page } = tab;
  await page.click('#btn-watch-demo');
  await page.waitForSelector('#demo-panel');
  await page.waitForSelector('#demo-seats .demo-seat');
  assert.equal(await page.locator('#setup-panel').isVisible(), false);
  const script = (await call('/demo/script')).hands;
  assert.equal(await text(page, '#demo-hand-title'), script[0].title);

  await page.click('#btn-skip-demo-hand');
  await until(page, () => document.querySelector('#demo-history-count').textContent === '(1)');
  assert.equal(await page.locator('#demo-log .demo-line').count(), script[0].events.length);
  const below = await page.$eval('#demo-log', (el) => el.scrollHeight - el.clientHeight - el.scrollTop);
  assert.ok(below < 2, `the log did not follow the newest line: ${below} px below`);

  for (let i = 1; i < script.length; i++) {
    await until(page, (title) => document.querySelector('#demo-hand-title').textContent === title, script[i].title);
    await page.click('#btn-skip-demo-hand');
  }
  await page.waitForSelector('.demo-done');
  await page.click('#btn-demo-seat');
  await page.waitForSelector('#setup-panel', { state: 'visible' });
  assert.equal(await page.evaluate(() => document.activeElement.id), 'display-name');

  // The link on the pages for reading starts it at once.
  await page.goto(`${base}/app/operator.html`);
  await page.click('text=Watch the three showcase hands');
  await page.waitForSelector('#demo-seats .demo-seat');
  for (let i = 0; i < script.length; i++) {
    await until(page, (title) => document.querySelector('#demo-hand-title').textContent === title, script[i].title);
    await page.click('#btn-skip-demo-hand');
  }
  await page.waitForSelector('.demo-done');
  await page.click('#demo-history-panel > summary');
  assert.equal(await page.locator('#demo-history-list .history-entry').count(), script.length);

  await page.click('#btn-exit-demo');
  await page.waitForSelector('#setup-panel', { state: 'visible' });
  assert.equal(await page.locator('#demo-panel').isVisible(), false);
  await page.click('#btn-watch-demo'); // again, from the first hand
  await page.waitForSelector('#demo-seats .demo-seat');
  assert.equal(await text(page, '#demo-hand-title'), script[0].title);
  tab.noErrors();
});

// ---------- several tables ----------

test('a game over several tables: create it, look at another table, be brought back for your turn', async (t) => {
  const tab = await openPage(t);
  const { page } = tab;
  await page.fill('#display-name', 'Ann');
  await page.click('#several-tables > summary');
  await page.selectOption('#multi-players', '6');
  await page.selectOption('#multi-size', '3');
  assert.match(await text(page, '#multi-hint'), /2 tables/);
  await page.click('#btn-new-multi');
  await page.waitForSelector('#lobby-panel', { state: 'visible' });
  assert.equal(await text(page, '#lobby-max'), '6');
  assert.match(await text(page, '#lobby-tables'), /Tables of 3/);
  const tableId = await text(page, '#lobby-table-id');

  const others = [];
  for (const name of ['Bo', 'Cy', 'Di', 'Ed', 'Flo']) others.push(await apiPlayer(name, tableId));
  await until(page, () => document.getElementById('lobby-seated').textContent === '6');
  await page.click('#btn-start-table');
  await page.waitForSelector('#table-switcher button');
  assert.equal(await page.locator('#table-switcher button').count(), 2);

  const me = await page.evaluate(() => JSON.parse(sessionStorage.getItem('holdemplus.seat')));
  const start = await stateOf(tableId);
  const mine = start.tables.find((x) => x.players.includes(me.playerId));
  const other = start.tables.find((x) => x !== mine);
  const tablemates = others.filter((o) => mine.players.includes(o.player_id));
  const actor = async () => (await stateOf(tableId, tablemates[0])).hand.current_actor;
  const playTablemate = async () => {
    const current = await actor();
    await moveFor(tableId, tablemates.find((o) => o.player_id === current));
  };
  // Look away while it is somebody else's turn.
  if ((await actor()) === me.playerId) {
    await moveFor(tableId, { player_id: me.playerId, token: me.token });
  }
  await until(page, (id) => latestReceivedState.hand.current_actor !== id, me.playerId);

  await page.click(`#table-switcher button[data-table="${other.table}"]`);
  await until(page, (id) => latestReceivedState.viewing_table === id, other.table);
  assert.match(await text(page, '#table-line'), new RegExp(`Watching table ${other.table.slice(1)}; you are at`));
  assert.equal(await page.locator('#seats .seat.you').count(), 0);
  assert.equal((await seatNames(page)).length, 3);

  // It stays there until Ann's turn comes, then goes back to her table by itself.
  for (let i = 0; i < 12 && (await actor()) !== me.playerId; i++) await playTablemate();
  assert.equal(await actor(), me.playerId);
  await until(page, (id) => latestReceivedState.viewing_table === id, mine.table);
  await page.waitForSelector('#seats .seat.you');
  await page.waitForSelector('#actions button.danger');
  assert.match(await text(page, '#log'), /Your turn: back to your table/);

  // A reload keeps the seat in a game over several tables too.
  await page.reload();
  await page.waitForSelector('#seats .seat.you');
  assert.equal(await page.locator('#table-switcher button').count(), 2);
  tab.noErrors();
});

// ---------- an invite link, playing alone, and the clocks ----------

test('an invite link asks for a name and nothing else, and the lobby says who is there', async (t) => {
  const ann = await openPage(t);
  const tableId = await newTable(ann.page, 'Ann');
  assert.equal(await ann.page.isDisabled('#btn-start-table'), true);
  const link = await ann.page.inputValue('#invite-link');
  assert.equal(link, `${base}/app/?join=${tableId}`);

  const bo = await openPage(t);
  await bo.page.goto(link);
  await until(bo.page, () => document.querySelector('#invite-players').textContent === 'At the table: Ann.');
  assert.equal(await bo.page.locator('#setup-panel').isVisible(), false);
  await bo.page.fill('#invite-name', 'Bo');
  await bo.page.press('#invite-name', 'Enter');
  await bo.page.waitForSelector('#lobby-panel', { state: 'visible' });
  await until(ann.page, () => document.querySelectorAll('#lobby-players li').length === 2);
  assert.deepEqual(await ann.page.locator('#lobby-players li').allTextContents(), ['Ann (you)', 'Bo']);

  // Both have the page open, so the one to act is being waited for. The tab says whose turn it is.
  await ann.page.click('#btn-start-table');
  await Promise.all([ann, bo].map(({ page }) => page.waitForSelector('.time-left')));
  assert.match(await text(ann.page, '.time-left'), /^(1:00|0:5\d)$/);
  assert.match(await text(ann.page, '#pot-line'), /^Blinds 1\/2, 2\/4 in 1[45] min$/);
  const titles = await Promise.all([ann, bo].map(({ page }) => page.title()));
  assert.equal(titles.filter((title) => title.startsWith('Your turn')).length, 1);

  // Too late for anybody else: the link says so and offers a table of their own.
  const cy = await openPage(t);
  await cy.page.goto(link);
  await until(cy.page, () => /already started/.test(document.querySelector('#setup-hint')?.textContent));
  assert.equal(await cy.page.locator('#setup-panel').isVisible(), true);
  for (const tab of [ann, bo, cy]) tab.noErrors();
});

test('somebody alone can play the practice opponent, with no clock on them', async (t) => {
  const { page, noErrors } = await openPage(t);
  await page.fill('#display-name', 'Ann');
  await page.click('#btn-practice');
  await page.waitForSelector('#seats .seat.you');
  assert.deepEqual((await seatNames(page)).map((name) => name.replace(/( D| SB| BB)+$/, '')).sort(), ['Ann (you)', 'Practice player']);
  // Whoever starts, it comes round to Ann, and after she folds the opponent carries on by itself.
  for (let hand = 0; hand < 2; hand++) {
    await page.waitForSelector('#actions button.danger:not([disabled])', { timeout: 20_000 });
    assert.equal(await page.locator('.time-left').count(), 0);
    const turn = await page.evaluate(() => latestReceivedState.hand.turn);
    await page.click('#actions button.danger');
    await until(page, (was) => latestReceivedState.hand.turn !== was, turn);
    await page.waitForTimeout(450); // not a double tap
  }
  noErrors();
});

// ---------- the Strategy Guide on a phone ----------

test('the guide on a phone: a contents list, charts that fit, and a tap for the numbers', async (t) => {
  const { page, noErrors } = await openPage(t);
  await page.setViewportSize({ width: 360, height: 740 });
  await page.goto(`${base}/app/strategy.html`);
  await until(page, () => document.querySelectorAll('#grid .c, #pf-grid .c').length === 338);
  assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll('.contents a')]
    .filter((link) => !document.querySelector(link.getAttribute('href') + ' h2'))), []);
  assert.deepEqual(await page.evaluate(() => [...document.querySelectorAll('.scroll:has(.chart)')]
    .map((box) => box.scrollWidth - box.clientWidth)), [0, 0]);

  await page.click('#grid .c:nth-child(1)');
  assert.match(await text(page, '#grid-told'), /^AA \(heads-up.*Plus 75/);
  await page.selectOption('#view', 'p');
  await page.locator('#np').fill('6');
  assert.match(await text(page, '#grid-told'), /^AA \(6 players/);
  await page.click('#pf-grid .c:nth-child(1)');
  assert.match(await text(page, '#pf-told'), /^AA: all in/);
  noErrors();
});
