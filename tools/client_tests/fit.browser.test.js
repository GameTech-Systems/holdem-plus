// Nothing may leave its box. Goes through every look, table picture and text size at a phone's, a tablet's and a
// computer's width, with few and many players and long numbers, and measures the words: each has to lie inside its
// button, seat, card or cell, no seat may cover another or the board, and the page may not scroll sideways. On a phone
// everything the next move needs has to be in sight. The same goes for the three pages for reading.
//
//   node --test tools/client_tests/fit.browser.test.js
//
// Starts its own server (python3 -m uvicorn); set BASE_URL to use one that is already running. The states of the table
// are made up here and answered in the browser.

const test = require('node:test');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const net = require('node:net');
const path = require('node:path');
const { chromium } = require('playwright');

const ROOT = path.resolve(__dirname, '../..');
const LOOKS = ['felt', 'daylight', 'night'];
const PICTURES = ['small', 'large', 'off'];
const TEXTS = ['normal', 'large', 'largest'];
const SIZES = [[390, 844], [768, 1024], [1100, 800]];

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

// ---------- made-up states ----------

const NAMES = ['Ann', 'Bo', 'Cyrus', 'Di', 'Eduardo', 'Flo', 'Gus', 'Hana', 'Ivo', 'Jacqueline'];
const BOARD = ['9h', 'Tc', '8c', 'Kc', '2c'];
const DESCRIPTIONS = ['Full House, Queens full of Jacks', 'Two Pair, Queens and Jacks', 'Straight, Queen-high', 'Three of a Kind, Tens'];
const idOf = (i) => `player${i}`;

function stateFor(players, { actor, board, stacks, bets, lastHand = null }) {
  const ids = NAMES.slice(0, players).map((_, i) => idOf(i));
  return {
    type: 'state', table_id: 'feedbeef', status: 'in_progress', max_seats: 10, table_size: 10,
    viewing_table: 'T1', your_table: 'T1', tables: [{ table: 'T1', players: ids, hand_in_progress: true }],
    places: {}, seated_players: ids, display_names: Object.fromEntries(ids.map((id, i) => [id, NAMES[i]])),
    hands_completed: lastHand ? 1 : 0, last_hand: lastHand, stacks: {}, away: [idOf(1), idOf(3)],
    server_time: 0, blinds: { level: 9, next_small_blind: 1000, next_big_blind: 2000, next_at: 840 },
    hand: {
      hand_number: lastHand ? 2 : 1, small_blind: 500, big_blind: 1000, community_cards: BOARD.slice(0, board),
      players: ids.map((id, i) => ({
        player_id: id, stack: stacks[i], folded: i === 2 || i === 5, all_in: i === 3, bet_this_street: bets[i],
        hole_card_count: board ? 3 : 2, hole_cards: i === 0 ? ['Qs', 'Ac', 'Td'].slice(0, board ? 3 : 2) : null,
      })),
      current_actor: idOf(actor), button: idOf(players - 1), small_blind_player: idOf(players === 2 ? 1 : 0), big_blind_player: idOf(players === 2 ? 0 : 1), legal_actions: actor === 0 ? ['FOLD', 'CALL', 'RAISE', 'ALL_IN'] : [],
      turn_ends_at: 59, is_complete: false, payouts: null, current_bet: Math.max(...bets), min_raise: 1000, pot_total: 21250,
    },
  };
}

const STACKS = [13825, 10400, 9820, 0, 9640, 4010, 31000, 5502, 18600, 64075];
const BETS = [200, 1250, 0, 725, 1250, 0, 0, 0, 200, 1250];
const deck = [...'AKQJT98765432'].flatMap((rank) => [...'shdc'].map((suit) => rank + suit)).filter((card) => !BOARD.includes(card));

const PHASES = {
  'your turn': (n) => [stateFor(n, { actor: 0, board: 3, stacks: STACKS, bets: BETS })],
  "another's turn": (n) => [stateFor(n, { actor: 1, board: 4, stacks: STACKS, bets: BETS })],
  // Everyone's cards turned up. The hand before it was watched to the river, so it goes straight to the showdown.
  'a showdown': (n) => {
    const all = NAMES.slice(0, n).map((_, i) => i);
    const each = (value) => Object.fromEntries(all.map((i) => [idOf(i), value(i)]));
    const lastHand = {
      hand_number: 1, table: 'T1', is_complete: true, community_cards: BOARD, payouts: { [idOf(1)]: 81250 },
      revealed_hands: each((i) => deck.slice(3 * i, 3 * i + 3)), hand_descriptions: each((i) => DESCRIPTIONS[i % 4]),
      folded_players: [], rabbit_hunt_eligible: n === 2, rabbit_hunt_cost: 1000, rabbit_hunt: n === 6 ? { river: 'Td', cost: 1000 } : null, runout: [], stacks_before_payout: each((i) => STACKS[i]),
    };
    return [stateFor(n, { actor: 0, board: 5, stacks: STACKS, bets: BETS }), stateFor(n, { actor: 1, board: 0, stacks: STACKS, bets: BETS, lastHand })];
  },
};

// ---------- a page to measure ----------

async function openPage(t, [width, height], url, before) {
  const context = await browser.newContext({ viewport: { width, height }, reducedMotion: 'reduce' });
  t.after(() => context.close());
  const page = await context.newPage();
  page.failures = [];
  page.on('pageerror', (e) => page.failures.push(e.message));
  await page.route('**/favicon.ico', (route) => route.fulfill({ status: 204 }));
  if (before) await before(page);
  await page.goto(base + url);
  return page;
}

async function tableIn(t, size, states) {
  const json = (body) => (route) => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
  let socket;
  const page = await openPage(t, size, '/app/', async (p) => {
    await p.route('**/guest', json({ player_id: idOf(0), token: 't', display_name: 'Ann' }));
    await p.route('**/tables', json({ table_id: 'feedbeef', max_seats: 10, table_size: 10 }));
    await p.route('**/tables/*/join', json({}));
    await p.route('**/tables/*/state*', json(states[0]));
    await p.routeWebSocket('**/ws/tables/**', (ws) => { socket = ws; ws.send(JSON.stringify(states[0])); });
  });
  await page.click('#btn-new-table');
  await page.waitForSelector('#seats .seat');
  if (states[1]) {
    socket.send(JSON.stringify(states[1]));
    await page.waitForSelector('.badge.win');
  }
  return page;
}

/** A table with two people waiting at it. Returns its id. */
async function invitingTable() {
  const post = async (route, body, token = '') => (await fetch(base + route, {
    method: 'POST', body: JSON.stringify(body), headers: { 'Content-Type': 'application/json', 'X-Guest-Token': token },
  })).json();
  const { table_id: id } = await post('/tables', { max_seats: 6 });
  for (const name of ['Jacqueline', 'Maximilian of Rotterdam']) {
    const guest = await post('/guest', { display_name: name });
    await post(`/tables/${id}/join`, { player_id: guest.player_id }, guest.token);
  }
  return id;
}

const choose = (page, settings) => page.evaluate(async (chosen) => {
  for (const [name, value] of Object.entries(chosen)) document.querySelector(`look-settings button[data-setting="${name}"][value="${value}"]`).click();
  await document.fonts.ready;
}, settings);

// Runs in the page. Returns what is wrong, in words.
function problems({ yourTurn }) {
  const wrong = new Set();
  const rect = (el) => el.getBoundingClientRect();
  const seen = (el) => { const r = rect(el); return r.width > 1 && r.height > 1 && getComputedStyle(el).visibility !== 'hidden'; };
  const all = (sel, root = document) => [...root.querySelectorAll(sel)].filter(seen);
  const covers = (a, b, slack = 1) => Math.min(a.right, b.right) - Math.max(a.left, b.left) > slack && Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top) > slack;
  const called = (el) => (el.querySelector('.name') || el).textContent.trim().slice(0, 24) + ` (${el.className || el.tagName})`;

  const wide = document.documentElement.scrollWidth - document.documentElement.clientWidth;
  if (wide > 0) wrong.add(`the page scrolls sideways by ${wide}px`);

  const BOXES = 'button, summary, .demo-line, .seat, .card, .slot, .you-spot, .c, .tile, .fact, td, th, .panel, .you-row, main, .topbar';
  const words = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (words.nextNode()) {
    const el = words.currentNode.parentElement;
    if (!words.currentNode.data.trim() || !seen(el) || el.closest('.unseen, script, noscript, details:not([open]) > :not(summary)')) continue;
    const floats = document.documentElement.dataset.table === 'large' && el.closest('.others .shown .state'); // on the seat's edge
    const box = el.closest(BOXES);
    if (!box || floats || (el.closest('.scroll') && !box.closest('.scroll'))) continue;
    if (el.matches('.others .name span')) continue; // a long name ends in dots
    const b = rect(box);
    const size = parseFloat(getComputedStyle(el).fontSize);
    const range = document.createRange();
    range.selectNodeContents(words.currentNode);
    for (const r of range.getClientRects()) {
      // A line's box is a little higher than its letters, so allow for that above and below.
      if (r.width && (r.left < b.left - 1 || r.right > b.right + 1 || r.top < b.top - size / 5 || r.bottom > b.bottom + size / 5)) {
        wrong.add(`"${words.currentNode.data.trim().slice(0, 24)}" leaves its box ${called(box)}`);
      }
    }
    if (size < 14.9 && !el.closest('.card')) wrong.add(`"${words.currentNode.data.trim().slice(0, 24)}" is only ${size.toFixed(1)}px`);
  }

  const things = [...all('.others .seat'), ...all('.community-cards, .pot, .pot-line, .dealer-spot, .you-spot')];
  things.forEach((a, i) => things.slice(i + 1).forEach((b) => { if (covers(rect(a), rect(b))) wrong.add(`${called(a)} and ${called(b)} overlap`); }));
  for (const lamp of all('.felt > .lamp')) {
    const l = rect(lamp);
    const middle = { left: l.left + 4, right: l.right - 4, top: l.top + 4, bottom: l.bottom - 4 };
    for (const el of all('.community-cards .card, .pot, .dealer-spot, .seat .name, .seat .stack, .badge')) if (covers(middle, rect(el), 0)) wrong.add(`the light is over ${called(el)}`);
  }

  if (yourTurn) {
    const own = document.querySelector('.you-row');
    for (const sel of ['.main-buttons', '.sizes', '#turn-hint h2', '.seat.you .cards', '.seat.you .stack', '.community-cards', '.pot']) {
      const el = document.querySelector(sel);
      const end = own.contains(el) ? innerHeight : rect(own).top; // the viewer's row stays on top of the table
      if (rect(el).top < 0 || rect(el).bottom > end + 1) wrong.add(`${sel} is out of sight`);
    }
  }
  return [...wrong];
}

// ---------- the tests ----------

for (const size of SIZES) {
  for (const [phase, states] of Object.entries(PHASES)) {
    test(`the table at ${size[0]}px, ${phase}`, async (t) => {
      const found = {};
      await Promise.all([2, 6, 10].map(async (players) => {
        const page = await tableIn(t, size, states(players));
        for (const look of LOOKS) for (const table of PICTURES) for (const text of TEXTS) {
          await choose(page, { look, table, text });
          const wrong = await page.evaluate(problems, { yourTurn: phase === 'your turn' && size[0] === 390 });
          if (wrong.length) found[`${players} players, ${look}, picture ${table}, text ${text}`] = wrong;
        }
        assert.deepEqual(page.failures, []);
      }));
      assert.deepEqual(found, {});
    });
  }

  test(`the start page, the demo and the pages for reading at ${size[0]}px`, async (t) => {
    const found = {};
    const go = async (name, url, prepare) => {
      const page = await openPage(t, size, url);
      if (prepare) await prepare(page);
      for (const look of LOOKS) for (const text of TEXTS) {
        await choose(page, { look, text });
        const wrong = await page.evaluate(problems, {});
        if (wrong.length) found[`${name}, ${look}, text ${text}`] = wrong;
      }
      assert.deepEqual(page.failures, []);
    };
    const chart = (view) => async (page) => {
      await page.waitForFunction(() => document.querySelectorAll('#grid .c').length === 169);
      await page.selectOption('#view', view);
    };
    await Promise.all([
      go('start page', '/app/', (page) => page.click('look-settings summary')),
      go('lobby', '/app/', async (page) => { await page.click('#btn-new-table'); await page.waitForSelector('#lobby-players li'); await page.click('#btn-copy-invite'); }),
      go('invitation', `/app/?join=${await invitingTable()}`, (page) => page.waitForFunction(() => /^At the table/.test(document.querySelector('#invite-players')?.textContent))),
      go('demo', '/app/', async (page) => { await page.click('#btn-watch-demo'); await page.waitForSelector('#demo-seats .demo-seat'); }),
      go('guide, tiers', '/app/strategy.html', chart('t')),
      go('guide, differences', '/app/strategy.html', chart('d')),
      go('guide, three cards', '/app/strategy.html', (page) => page.click('[data-tab="3"]')),
      go('end of the demo', '/app/#demo', async (page) => { await page.waitForSelector('#demo-seats .demo-seat'); while (!await page.locator('.demo-done').count()) { await page.click('#btn-skip-demo-hand', { timeout: 2500 }).catch(() => {}); } }),
      go('operator page', '/app/operator.html', (page) => page.waitForSelector('tr.total')),
      go('stats, no table', '/app/analytics.html'),
    ]);
    assert.deepEqual(found, {});
  });
}
