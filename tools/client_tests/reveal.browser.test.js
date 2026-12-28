// Plays the recorded fixtures through a table client and checks what appears, in what order and when. The client
// is /app/ unless CLIENT_PATH says otherwise (run_checks.sh runs these against /app/legacy/ too).
//
//   HOLDEM_PLUS_RATE_LIMITS=off node --test tools/client_tests/reveal.browser.test.js
//
// Starts its own server (python3 -m uvicorn); set BASE_URL to use one that is already running. The server serves
// the page and its scripts; the game calls and the WebSocket are answered in the browser from fixtures/*.json, and
// the page's clock is faked, so every pause in the reveal is checked to the millisecond.

const test = require('node:test');
const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const net = require('node:net');
const path = require('node:path');
const { chromium } = require('playwright');

const ROOT = path.resolve(__dirname, '../..');
const CLIENT_PATH = process.env.CLIENT_PATH || '/app/';
const fixture = (name) => require(`./fixtures/${name}.json`);

const currentOnly = { skip: CLIENT_PATH === '/app/legacy/' && 'only the current client has this' };

const STEP = 1400; // between two cards of a replay
const SHOWDOWN = 2400; // how long the hands stay up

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

// ---------- what is on the screen ----------

function snapshot() {
  // Ten is "10♣" with a mark that keeps phones from drawing emoji; "T♣" in the old client.
  const card = (el) => (el.classList.contains('back') ? 'back' : el.textContent.replace('10', 'T').replace('\uFE0E', ''));
  const all = (sel, root = document) => Array.from(root.querySelectorAll(sel));
  const banner = document.getElementById('last-hand-banner');
  return {
    pot: document.getElementById('pot-line').textContent,
    skip: all('#actions button').some((b) => b.textContent === 'Skip'),
    banner: banner.classList.contains('visible') ? banner.querySelector('.winners').parentElement.textContent : null,
    board: all('#community-cards .card').map(card),
    seats: Object.fromEntries(all('#seats .seat').map((seat) => [
      seat.querySelector('.name').firstChild.textContent.replace(' (you)', ''),
      {
        cards: all('.cards .card', seat).map(card),
        stack: seat.querySelector('.stack')?.textContent.replace('Stack: ', '') ?? null,
        says: seat.querySelector('.showdown-desc')?.textContent ?? null,
        wins: !!seat.querySelector('.badge.win'),
        toAct: seat.classList.contains('active'),
        bet: !!seat.querySelector('.bet'),
      },
    ])),
  };
}

const SUITS = { c: '♣', d: '♦', h: '♥', s: '♠' };
const face = (card) => card.slice(0, -1) + SUITS[card.slice(-1)];
const faces = (cards) => cards.map(face);
const backs = (n) => Array(n).fill('back');

// ---------- a browser at a table, fed from a fixture ----------

async function open(t, name, { look, ...options } = {}) {
  const fx = fixture(name);
  const context = await browser.newContext(options);
  t.after(() => context.close());
  if (look) await context.addInitScript((kept) => localStorage.setItem('holdemplus.look', kept), JSON.stringify(look));
  const page = await context.newPage();
  const errors = [];
  page.on('pageerror', (e) => errors.push(`pageerror: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`console: ${m.text()}`); });

  const json = (body) => (route) => route.fulfill({ contentType: 'application/json', body: JSON.stringify(body) });
  await page.route('**/favicon.ico', (route) => route.fulfill({ status: 204 }));
  await page.route('**/guest', json(fx.guest));
  await page.route('**/tables', json(fx.table));
  await page.route('**/tables/*/join', json({}));
  await page.route('**/tables/*/state*', json(fx.states[0]));
  await page.route('**/tables/*/hands*', (route) => {
    const limit = Number(new URL(route.request().url()).searchParams.get('limit'));
    return json({ ...fx.hands, hands: (fx.hands?.hands ?? []).slice(0, limit) })(route);
  });
  let socket;
  await page.routeWebSocket('**/ws/tables/**', (ws) => {
    socket = ws;
    ws.send(JSON.stringify(fx.states[0]));
  });

  await page.clock.install({ time: new Date('2026-01-01T00:00:00Z') });
  await page.goto(`${base}${CLIENT_PATH}`);
  await page.fill('#display-name', 'Ann');
  await page.click('#btn-new-table');
  await page.waitForSelector('#seats .seat');
  await page.clock.pauseAt(new Date('2026-01-01T01:00:00Z'));

  const names = Object.fromEntries(Object.entries(fx.players).map(([n, pid]) => [pid, n]));
  const screen = () => page.evaluate(snapshot);
  return {
    fx,
    page,
    names,
    screen,
    /** Sends state i as the server did and waits until the client has taken it in. */
    async push(i) {
      socket.send(JSON.stringify(fx.states[i]));
      const sent = JSON.stringify(fx.states[i]);
      const end = Date.now() + 5000;
      while (await page.evaluate((s) => JSON.stringify(latestReceivedState) !== s, sent)) {
        assert.ok(Date.now() < end, `state ${i} never arrived`);
      }
      return screen();
    },
    /** Nothing changes for ms - 1; the screen it then changes to is returned. */
    async after(ms) {
      const before = await screen();
      await page.clock.runFor(ms - 1);
      assert.deepEqual(await screen(), before, `changed before ${ms} ms were up`);
      await page.clock.runFor(1);
      const now = await screen();
      assert.notDeepEqual(now, before, `nothing changed after ${ms} ms`);
      return now;
    },
    noErrors() {
      assert.deepEqual(errors, []);
    },
  };
}

/** The screen shows the live hand of a state: its board, and face up only what the server sent face up. */
function assertLive(screen, state, names) {
  const hand = state.hand;
  assert.equal(screen.skip, false);
  assert.deepEqual(screen.board, faces(hand.community_cards));
  const order = hand.players.map((p) => names[p.player_id]);
  const shown = Object.keys(screen.seats);
  const first = order.indexOf(shown[0]); // the players in turn, from whichever seat the client starts with
  assert.deepEqual(shown, [...order.slice(first), ...order.slice(0, first)]);
  for (const p of hand.players) {
    const seat = screen.seats[names[p.player_id]];
    assert.deepEqual(seat.cards, p.hole_cards ? faces(p.hole_cards) : backs(p.hole_card_count));
    assert.equal(seat.stack, String(p.stack));
    assert.equal(seat.says, null);
    assert.equal(seat.wins, false);
  }
}

/** The finished hand's showdown: every revealed hand face up and described, the winners marked. */
function assertShowdown(screen, hand, names) {
  assert.deepEqual(screen.board, faces(hand.community_cards));
  for (const [pid, cards] of Object.entries(hand.revealed_hands)) {
    const seat = screen.seats[names[pid]];
    assert.deepEqual(seat.cards, faces(cards));
    assert.equal(seat.cards.length, 3);
    assert.equal(seat.says, hand.hand_descriptions[pid]);
    assert.equal(seat.wins, (hand.payouts[pid] || 0) > 0, `${names[pid]}'s winner badge`);
  }
}

const bannerFor = (hand, names) =>
  `Hand #${hand.hand_number} (previous): `
  + Object.entries(hand.payouts).map(([pid, amt]) => `${names[pid]} +${amt}`).join(', ')
  + (hand.community_cards.length ? ` — that hand's board: ${hand.community_cards.join(' ')}` : '');

/** An all-in replay: cards up, flop, third card, turn, river, showdown. Ends with the showdown on screen. */
async function assertAllInReplay(table, first, hand) {
  const { names } = table;
  const live = Object.keys(hand.revealed_hands);
  const check = (screen, board, holeCards) => {
    assert.equal(screen.skip, true);
    assert.equal(screen.pot, `Hand #${hand.hand_number} — here's how it played out`);
    assert.deepEqual(screen.board, faces(hand.community_cards.slice(0, board)));
    for (const pid of live) {
      const seat = screen.seats[names[pid]];
      assert.deepEqual(seat.cards, faces(hand.revealed_hands[pid].slice(0, holeCards)), `${names[pid]}'s cards`);
      assert.equal(seat.stack, String(hand.stacks_before_payout[pid]));
      assert.deepEqual([seat.says, seat.wins, seat.toAct, seat.bet], [null, false, false, false]);
    }
    for (const pid of hand.folded_players) {
      assert.ok(screen.seats[names[pid]].cards.every((c) => c === 'back'), 'a folded hand stays face down');
    }
  };

  check(first, 0, 2);
  check(await table.after(STEP), 3, 2); // the flop
  check(await table.after(STEP), 3, 3); // the third card
  check(await table.after(STEP), 4, 3);
  check(await table.after(STEP), 5, 3);
  const showdown = await table.after(STEP);
  assertShowdown(showdown, hand, names);
  assert.equal(showdown.skip, true);
  return showdown;
}

// ---------- the tests ----------

test('a showdown: the third card is dealt live, then the hands turn up, then the winner banner', async (t) => {
  const table = await open(t, 'showdown');
  const { fx, names } = table;
  let screen = await table.screen();
  assertLive(screen, fx.states[0], names);

  const boards = [];
  for (let i = 1; i <= 7; i++) {
    screen = await table.push(i);
    assertLive(screen, fx.states[i], names);
    assert.equal(screen.banner, null);
    boards.push(screen.board.length);
  }
  assert.deepEqual(boards, [0, 3, 3, 4, 4, 5, 5]);
  // The third card arrives with the flop: face up for the viewer, face down for the opponent.
  assert.deepEqual((await table.push(2)).seats.Bo.cards, backs(3));
  assert.equal((await table.screen()).seats.Ann.cards.length, 3);
  await table.push(7);

  const hand = fx.states[8].last_hand;
  screen = await table.push(8);
  assertShowdown(screen, hand, names);
  assert.equal(screen.skip, true);
  assert.equal(screen.banner, null, 'the banner must not give the result away early');
  assert.deepEqual(Object.values(screen.seats).map((s) => s.stack), ['38', '38']);

  screen = await table.after(SHOWDOWN);
  assertLive(screen, fx.states[8], names);
  assert.equal(screen.banner, bannerFor(hand, names));
  table.noErrors();
});

test('an all-in: the replay runs in order, and a state that arrives meanwhile waits for it', async (t) => {
  const table = await open(t, 'all_in');
  const { fx, names } = table;
  const reveal = fx.reveal_at;
  for (let i = 1; i < reveal; i++) assertLive(await table.push(i), fx.states[i], names);

  const hand = fx.states[reveal].last_hand;
  const first = await table.push(reveal);
  assert.equal(first.banner, null);
  assert.deepEqual(await table.push(reveal + 1), first, 'the next state must not cut into the replay');
  await assertAllInReplay(table, first, hand);
  assert.equal((await table.screen()).banner, null);

  const screen = await table.after(SHOWDOWN);
  assertLive(screen, fx.states[reveal + 1], names); // the newest state, not the one that started the replay
  assert.equal(screen.banner, bannerFor(hand, names));
  table.noErrors();
});

test('Skip cuts an all-in replay short', async (t) => {
  const table = await open(t, 'all_in');
  const { fx, names, page } = table;
  const reveal = fx.reveal_at;
  for (let i = 1; i <= reveal; i++) await table.push(i);
  await table.after(STEP);

  await page.click('#actions button:text("Skip")');
  const screen = await table.screen(); // no time has passed
  assertLive(screen, fx.states[reveal], names);
  assert.equal(screen.banner, bannerFor(fx.states[reveal].last_hand, names));
  await page.clock.runFor(60_000);
  assert.deepEqual(await table.screen(), screen, 'a pause left over from the replay must do nothing');
  table.noErrors();
});

test('side pots: three hands turn up and both pot winners are marked', async (t) => {
  const table = await open(t, 'side_pot');
  const { fx, names } = table;
  // Joined after hand 1: its result is a banner, not a replay nobody watched.
  let screen = await table.screen();
  assert.equal(screen.skip, false);
  const earlier = bannerFor(fx.states[0].last_hand, names);
  assert.equal(screen.banner, earlier);
  for (let i = 1; i <= 2; i++) assertLive(await table.push(i), fx.states[i], names);

  const hand = fx.states[3].last_hand;
  const first = await table.push(3);
  assert.equal(first.banner, earlier);
  const showdown = await assertAllInReplay(table, first, hand);
  assert.equal(Object.values(showdown.seats).filter((s) => s.wins).length, 2);
  assert.equal(showdown.banner, earlier);

  screen = await table.after(SHOWDOWN);
  assertLive(screen, fx.states[3], names);
  assert.equal(screen.banner, bannerFor(hand, names));
  table.noErrors();
});

test('a fold: no replay, no card turned up, the banner at once', async (t) => {
  const table = await open(t, 'fold');
  const { fx, names } = table;
  for (let i = 1; i < fx.states.length; i++) {
    const screen = await table.push(i);
    assertLive(screen, fx.states[i], names);
    assert.ok(screen.seats.Bo.cards.every((c) => c === 'back'));
  }
  assert.equal((await table.screen()).banner, bannerFor(fx.states.at(-1).last_hand, names));
  table.noErrors();
});

test('two hands in one push are replayed in order, the second over seats drawn for it', async (t) => {
  const table = await open(t, 'two_hands');
  const { fx, names, page } = table;
  for (let i = 1; i <= 7; i++) await table.push(i);
  const [second, first] = fx.hands.hands; // newest first, as the API lists them

  await table.push(8);
  await page.waitForSelector('#actions button:text("Skip")'); // after the history has loaded
  let screen = await table.screen();
  assert.equal(screen.pot, "Hand #1 — here's how it played out");
  assertShowdown(screen, first, names);
  assert.equal(screen.banner, null);

  screen = await table.after(SHOWDOWN); // hand 2 never reached the felt: flop, turn, river, showdown
  const check = (board) => {
    assert.equal(screen.pot, "Hand #2 — here's how it played out");
    assert.equal(screen.skip, true);
    assert.equal(screen.banner, null);
    assert.deepEqual(screen.board, faces(second.community_cards.slice(0, board)));
    for (const seat of Object.values(screen.seats)) assert.deepEqual([seat.cards, seat.stack], [backs(2), null]);
  };
  check(3);
  screen = await table.after(STEP);
  check(4);
  screen = await table.after(STEP);
  check(5);
  screen = await table.after(STEP);
  assertShowdown(screen, second, names);

  screen = await table.after(SHOWDOWN);
  assertLive(screen, fx.states[8], names);
  assert.equal(screen.banner, bannerFor(fx.states[8].last_hand, names));
  const log = await page.locator('#log div').allTextContents();
  assert.ok(log.some((line) => line.startsWith('Hand #1 complete:')), 'the earlier hand is logged');
  table.noErrors();
});

test('Skip during two replayed hands goes straight to the live table', async (t) => {
  const table = await open(t, 'two_hands');
  const { fx, names, page } = table;
  for (let i = 1; i <= 8; i++) await table.push(i);
  await page.click('#actions button:text("Skip")');
  await page.waitForFunction(() => !document.getElementById('pot-line').textContent.includes('played out'));
  assertLive(await table.screen(), fx.states[8], names);
  table.noErrors();
});

// ---------- the table picture ----------

/** Whom the "action on" light is on ("dealer", or players' names) and whether each picture is in sight. */
function readLight() {
  const seen = (sel) => { const el = document.querySelector(sel); return !!el && el.getClientRects().length > 0; };
  const on = (picture) => Array.from(document.querySelectorAll(`${picture} > .lamp`)).flatMap((lamp) => {
    if (lamp.classList.contains('at-dealer')) return ['dealer'];
    const seat = Array.from(document.querySelectorAll('#seats .seat')).find((s) => s.getAttribute('style') === lamp.getAttribute('style'));
    return seat ? [seat.querySelector('.name span').textContent] : ['nobody'];
  });
  return {
    large: on('.felt'), small: on('.small-picture'),
    seen: { large: seen('.felt > .lamp'), small: seen('.small-picture .lamp') },
    say: document.querySelector('#turn-hint h2').textContent,
  };
}

for (const picture of ['large', 'small', 'off']) {
  test(`the light and the words follow a replay with the table picture ${picture}, and Skip works`, currentOnly, async (t) => {
    const table = await open(t, 'all_in', { look: { table: picture }, viewport: { width: 390, height: 844 } });
    const { fx, names, page } = table;
    const reveal = fx.reveal_at;
    const light = () => page.evaluate(readLight);
    const seen = { large: picture === 'large', small: picture === 'small' };
    const expect = async (on, say) => assert.deepEqual(await light(), { large: on, small: on, seen, say });

    // Before the all-in: on the seat to act, and never moved to the dealer by itself.
    const actor = names[fx.states[0].hand.current_actor];
    await expect([actor], actor === 'Ann' ? 'Your turn' : `Waiting on ${actor}`);

    for (let i = 1; i <= reveal; i++) await table.push(i);
    const hand = fx.states[reveal].last_hand;
    for (const say of ['All in: cards up', 'The flop', 'The plus cards', 'The turn', 'The river']) {
      await expect(['dealer'], say);
      assert.ok(await page.isVisible('#actions button:text("Skip")'));
      await table.after(STEP);
    }
    const [winner] = Object.keys(hand.payouts);
    const won = hand.payouts[winner];
    await expect([names[winner]], names[winner] === 'Ann' ? `You win ${won}` : `${names[winner]} wins ${won}`);

    await page.click('#actions button:text("Skip")');
    assertLive(await table.screen(), fx.states[reveal], names);
    const next = names[fx.states[reveal].hand.current_actor];
    await expect([next], next === 'Ann' ? 'Your turn' : `Waiting on ${next}`);
    table.noErrors();
  });

  test(`the winner badge is whole on a 390 px phone with the table picture ${picture}`, currentOnly, async (t) => {
    const table = await open(t, 'showdown', { look: { table: picture }, viewport: { width: 390, height: 844 } });
    for (let i = 1; i <= 8; i++) await table.push(i);
    const badges = await table.page.$$eval('#seats .badge.win', (all) => all.map((badge) => {
      const box = badge.getBoundingClientRect();
      // What is on top at its corners: the badge itself, so nothing covers it or cuts it off.
      const corners = [[box.left + 3, box.top + 3], [box.right - 3, box.top + 3], [box.left + 3, box.bottom - 3], [box.right - 3, box.bottom - 3]];
      return { text: badge.textContent, whole: badge.scrollWidth <= badge.clientWidth + 1 && corners.every(([x, y]) => document.elementFromPoint(x, y) === badge) };
    }));
    assert.ok(badges.length >= 1);
    for (const badge of badges) assert.deepEqual(badge, { text: 'Wins', whole: true });
    table.noErrors();
  });
}
