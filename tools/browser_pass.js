// Automated browser pass of the Hold'em Plus demo (ledger step S1).
// Usage: node tools/browser_pass.js <baseUrl> <outDir> [clientPath] [parts]
//   clientPath: /app/, the default, or /app/legacy/
//   parts: which of the seven numbered parts below to run, such as 1,2,3. They do not depend on each other, so they can
//          run at the same time, each with its own outDir. Default: all.
const { chromium } = require('playwright');
const fs = require('fs');
const path = require('path');

// Run against a local server started with HOLDEM_PLUS_RATE_LIMITS=off (this pass creates many guests a minute):
//   HOLDEM_PLUS_RATE_LIMITS=off uvicorn api:app --port 8000 && node tools/browser_pass.js
const BASE = process.argv[2] || 'http://localhost:8000';
const OUT = process.argv[3] || '/tmp/s1-out';
const CLIENT = process.argv[4] || '/app/';
const PARTS = (process.argv[5] || '1,2,3,4,5,6,7').split(',');
const legacy = CLIENT.includes('legacy');
fs.mkdirSync(OUT, { recursive: true });

const VIEWPORTS = {
  phone: { width: 390, height: 844 },
  tablet: { width: 768, height: 1024 },
  desktop: { width: 1100, height: 800 },
};
const results = [];
const errors = [];
function note(id, status, detail, shot) { results.push({ id, status, detail, shot }); console.log(`[${status}] ${id}: ${detail}${shot ? ' (' + shot + ')' : ''}`); }

let browser;
async function newPage(vpName) {
  const ctx = await browser.newContext({ viewport: VIEWPORTS[vpName], deviceScaleFactor: 2, hasTouch: vpName === 'phone', isMobile: vpName === 'phone' });
  const page = await ctx.newPage();
  page.on('pageerror', (e) => errors.push(`${vpName} pageerror: ${e.message}`));
  page.on('console', (m) => { if (m.type() === 'error') errors.push(`${vpName} console: ${m.text()}`); });
  return page;
}
async function shot(page, name, opts = {}) {
  const file = name + '.jpg';
  await page.screenshot({ path: path.join(OUT, file), type: 'jpeg', quality: 70, ...opts });
  return file;
}
async function overflowX(page) {
  return page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
}

// ---- table helpers ----
async function seatPlayers(vpName, n, name0 = 'Ann') {
  const host = await newPage(vpName);
  await host.goto(BASE + CLIENT);
  await host.fill('#display-name', name0);
  await host.click('#btn-new-table');
  await host.waitForSelector('#lobby-panel', { state: 'visible' });
  const tableId = (await host.textContent('#lobby-table-id')).trim();
  const pages = [host];
  for (let i = 1; i < n; i++) {
    const p = await newPage(vpName);
    await p.goto(BASE + CLIENT);
    await p.fill('#display-name', ['Ann', 'Bo', 'Cy', 'Di', 'Ed', 'Flo'][i]);
    await p.fill('#join-table-id', tableId);
    await p.click('#btn-join-table');
    await p.waitForSelector('#lobby-panel', { state: 'visible' });
    pages.push(p);
  }
  await host.waitForFunction((n) => document.getElementById('lobby-seated').textContent === String(n), n, { timeout: 5000 });
  return { pages, tableId, host };
}
async function startTable(t) {
  await t.host.click('#btn-start-table');
  for (const p of t.pages) await p.waitForSelector('#game-section', { state: 'visible', timeout: 8000 });
  await t.host.waitForTimeout(800);
}
async function whoseTurn(pages, timeout = 8000) {
  const end = Date.now() + timeout;
  while (Date.now() < end) {
    for (const p of pages) {
      const hint = await p.textContent('#turn-hint');
      if (hint && hint.startsWith('Your turn')) return p;
    }
    await pages[0].waitForTimeout(150);
  }
  return null;
}
// "all in" is one button in the old client. In the current one it is a size: choose it, then press the raise button.
async function act(p, label) {
  const btns = p.locator('#actions button');
  const n = await btns.count();
  const labels = [];
  for (let i = 0; i < n; i++) labels.push((await btns.nth(i).textContent()).trim());
  for (const want of [].concat(label)) {
    const i = labels.findIndex((l) => l.toLowerCase().startsWith(want));
    if (i < 0) continue;
    await btns.nth(i).click();
    if (want === 'all in' && !legacy) await p.click('#actions button.raise');
    await p.waitForTimeout(350);
    return labels[i];
  }
  throw new Error(`none of ${label} in [${labels}]`);
}
async function handNumber(p) {
  return p.evaluate(() => (latestReceivedState && latestReceivedState.hand_number) || (latestReceivedState && latestReceivedState.hands_completed) || null).catch(() => null);
}
async function historyCount(p) { return p.evaluate(() => latestReceivedState ? latestReceivedState.hands_completed ?? null : null).catch(() => null); }

// Play passively (check/call) until a hand completes.
async function playPassiveHand(pages, onEachTurn) {
  const startCount = await pages[0].evaluate(() => (latestReceivedState || {}).hands_completed || 0);
  for (let guard = 0; guard < 40; guard++) {
    const done = await pages[0].evaluate((s) => ((latestReceivedState || {}).hands_completed || 0) > s, startCount);
    if (done) return true;
    const p = await whoseTurn(pages, 4000);
    if (!p) continue;
    if (onEachTurn) await onEachTurn(p);
    await act(p, ['check', 'call']);
  }
  return false;
}

async function main() {
  browser = await chromium.launch();

  // ---- 1. Landing page and cross-link at each width ----
  if (PARTS.includes('1')) for (const vp of Object.keys(VIEWPORTS)) {
    const p = await newPage(vp);
    await p.goto(BASE + CLIENT);
    const f = await shot(p, `01-landing-${vp}`, { fullPage: true });
    const ov = await overflowX(p);
    const nav = await p.locator('header .topnav').boundingBox();
    const linkBox = await p.locator('header .topnav a[href$="strategy.html"]').boundingBox();
    note(`landing-${vp}`, ov > 0 ? 'BROKEN' : 'OK', `horizontal overflow ${ov}px; cross-link nav height ${Math.round(nav.height)}px, link ${Math.round(linkBox.width)}x${Math.round(linkBox.height)}`, f);
    await p.context().close();
  }

  // ---- 2. Strategy Guide: every view, both table sizes, data table, 3-card tab ----
  if (PARTS.includes('2')) for (const vp of Object.keys(VIEWPORTS)) {
    const p = await newPage(vp);
    await p.goto(BASE + '/app/strategy.html');
    const views = await p.$$eval('#view option', (o) => o.map((x) => x.value));
    const sizes = ['2', '6'];
    let bad = [];
    await p.waitForFunction(() => document.querySelectorAll('#grid .c').length === 169);
    for (const v of views) {
      await p.selectOption('#view', v);
      for (const n of sizes) {
        // Some views compare two-player numbers only and switch the player slider off.
        const fixed = await p.$eval('#np', (s) => s.disabled);
        if (fixed && n !== sizes[0]) continue;
        if (!fixed) await p.fill('#np', n);
        await p.waitForTimeout(80);
        const cells = await p.$$eval('#grid .c', (c) => c.length);
        const label = await p.textContent('#npout');
        if (cells !== 169 || (!fixed && !label.startsWith(n))) bad.push(`${v}/${n}: ${cells} cells, "${label}"`);
        if ((vp !== 'tablet') && ['t', 'd'].includes(v)) {
          await p.locator('#grid').scrollIntoViewIfNeeded();
          await shot(p, `02-guide-${vp}-${v}-np${n}`);
        }
      }
    }
    note(`guide-views-${vp}`, bad.length ? 'BROKEN' : 'OK', bad.length ? bad.join('; ') : `${views.length} views each draw 169 cells, heads-up and 6-handed where the view has a choice`);
    const gridBox = await p.locator('#grid').boundingBox();
    const ov = await overflowX(p);
    note(`guide-layout-${vp}`, ov > 0 ? 'BROKEN' : 'OK', `page overflow ${ov}px; chart ${Math.round(gridBox.width)}px wide (scrolls inside its box on narrow screens)`);
    await p.click('#dt summary');
    await p.waitForTimeout(150);
    const rows = await p.$$eval('#datatab tr', (r) => r.length);
    await p.locator('#dt').scrollIntoViewIfNeeded();
    const f = await shot(p, `03-guide-datatable-${vp}`);
    note(`guide-datatable-${vp}`, rows > 100 ? 'OK' : 'BROKEN', `${rows} rows in the data table`, f);
    await p.click('button[data-tab="3"]');
    await p.waitForTimeout(150);
    await p.locator('#p3').scrollIntoViewIfNeeded();
    const f3 = await shot(p, `04-guide-3card-${vp}`, { fullPage: vp === 'phone' });
    const ov3 = await overflowX(p);
    // check the long odds cells are not clipped
    const clipped = await p.$$eval('#p3 td', (tds) => tds.filter((t) => t.scrollWidth > t.clientWidth + 1).length);
    note(`guide-3card-${vp}`, ov3 > 0 || clipped ? 'BROKEN' : 'OK', `page overflow ${ov3}px, clipped cells ${clipped}`, f3);
    // cross-links on the guide
    const top = await p.$eval('.topnav a', (a) => a.getAttribute('href'));
    const cta = await p.$$eval('a', (as) => as.filter((a) => /Play/i.test(a.textContent)).map((a) => a.getAttribute('href')));
    note(`guide-links-${vp}`, top === 'index.html' ? 'OK' : 'BROKEN', `top link -> ${top}; play links: ${cta.join(', ')}`);
    await p.context().close();
  }

  // ---- 3. Scripted demo ----
  if (PARTS.includes('3')) for (const vp of ['phone', 'desktop']) {
    const p = await newPage(vp);
    await p.goto(BASE + CLIENT);
    await p.click('#btn-watch-demo');
    await p.waitForSelector('#demo-panel', { state: 'visible' });
    await p.waitForTimeout(4000);
    const f1 = await shot(p, `05-demo-midhand-${vp}`);
    // let it play; skip ahead to speed up
    for (let i = 0; i < 6; i++) { await p.waitForTimeout(1500); if (await p.isVisible('#btn-skip-demo-hand')) await p.click('#btn-skip-demo-hand').catch(() => {}); }
    await p.waitForTimeout(3000);
    await p.click('#demo-history-panel summary');
    await p.waitForTimeout(300);
    const cnt = (await p.textContent('#demo-history-count')).trim();
    const entries = await p.$$eval('#demo-history-list > *', (e) => e.length);
    await p.locator('#demo-history-panel').scrollIntoViewIfNeeded();
    const f2 = await shot(p, `06-demo-history-${vp}`, { fullPage: true });
    note(`demo-${vp}`, entries >= 1 ? 'OK' : 'BROKEN', `"Hands played so far" ${cnt}, ${entries} entries`, f2);
    note(`demo-mid-${vp}`, 'SEEN', 'mid-hand screenshot for review', f1);
    await p.context().close();
  }

  // ---- 4. Heads-up play, bet sizing, fold + rabbit hunt, history ----
  if (PARTS.includes('4')) for (const vp of ['phone', 'desktop']) {
    const t = await seatPlayers(vp, 2);
    await startTable(t);
    const f0 = await shot(t.host, `07-hu-start-${vp}`);
    note(`hu-start-${vp}`, 'SEEN', 'heads-up table after start', f0);
    // preflop: actor raises, other sees bet size
    let p = await whoseTurn(t.pages);
    await p.fill('#actions input', '4');
    await act(p, ['raise', 'bet']);
    const other = t.pages.find((x) => x !== p);
    await other.waitForTimeout(600);
    const hint = await other.textContent('#turn-hint');
    const betShown = await other.$$eval('#seats .bet', (b) => b.map((x) => x.textContent));
    const f1 = await shot(other, `08-hu-facing-raise-${vp}`);
    note(`hu-facing-bet-${vp}`, /to call/.test(hint) && betShown.length ? 'OK' : 'BROKEN', `hint "${hint.trim()}", felt shows ${JSON.stringify(betShown)}`, f1);
    // seat names: does the felt show display names or ids?
    const names = await other.$$eval('#seats .seat .name', (n) => n.map((x) => x.textContent));
    note(`hu-names-${vp}`, names.some((n) => /Ann|Bo/.test(n)) ? 'OK' : 'ISSUE', `seat labels: ${JSON.stringify(names)} (players typed names Ann and Bo)`);
    await act(other, ['call']);
    // flop: check through to the turn, then bet on turn and fold -> rabbit hunt eligibility
    let folded = false;
    for (let guard = 0; guard < 20 && !folded; guard++) {
      const a = await whoseTurn(t.pages, 4000);
      if (!a) break;
      const board = await a.$$eval('#community-cards .card', (c) => c.length);
      const labels = await a.$$eval('#actions button', (b) => b.map((x) => x.textContent));
      if (board >= 4 && labels.some((l) => /^bet/i.test(l))) {
        await a.fill('#actions input', '2');
        await act(a, ['bet']);
        const b = await whoseTurn(t.pages, 4000);
        await act(b, ['fold']);
        folded = b;
      } else await act(a, ['check', 'call']);
    }
    if (folded) {
      await folded.waitForTimeout(800);
      const rhBtn = folded.locator('#last-hand-banner button');
      const has = await rhBtn.count();
      const f2 = await shot(folded, `09-hu-after-fold-${vp}`);
      if (has) {
        await rhBtn.click();
        await folded.waitForTimeout(800);
        const logText = await folded.textContent('#log');
        const f3 = await shot(folded, `10-hu-rabbit-hunt-${vp}`, { fullPage: true });
        note(`rabbit-hunt-${vp}`, /Rabbit hunt: the river would have been/.test(logText) ? 'OK' : 'BROKEN', 'clicked "Rabbit hunt that fold" after folding on the turn', f3);
      } else note(`rabbit-hunt-${vp}`, 'BROKEN', 'no rabbit-hunt button after folding on the turn', f2);
      // play a deep hand next, then check banner
      await playPassiveHand(t.pages);
      const f4 = await shot(folded, `11-hu-banner-after-next-hand-${vp}`);
      note(`banner-after-deep-hand-${vp}`, 'SEEN', 'last-hand banner after the next hand played to the river', f4);
      // hand history
      await folded.click('#hand-history-panel summary');
      await folded.waitForTimeout(800);
      const hentries = await folded.$$eval('#hand-history-list .history-entry', (e) => e.length);
      const hasRabbit = await folded.$eval('#hand-history-list', (e) => /rabbit/i.test(e.textContent));
      await folded.locator('#hand-history-list .history-entry summary').first().click().catch(() => {});
      await folded.locator('#hand-history-panel').scrollIntoViewIfNeeded();
      const f5 = await shot(folded, `12-hu-history-${vp}`, { fullPage: true });
      const winRows = await folded.$$eval('.history-winner-row', (e) => e.length);
      note(`history-${vp}`, hentries >= 2 && hasRabbit ? 'OK' : 'BROKEN', `${hentries} entries, rabbit hunt logged: ${hasRabbit}, winner rows highlighted: ${winRows}`, f5);
    } else note(`rabbit-hunt-${vp}`, 'BROKEN', 'could not reach a turn bet to fold to');
    // overflow on phone during play
    note(`hu-overflow-${vp}`, (await overflowX(t.host)) > 0 ? 'BROKEN' : 'OK', `page horizontal overflow during play: ${await overflowX(t.host)}px`);
    await browser.contexts().forEach(() => {});
    for (const pg of t.pages) await pg.context().close();
  }

  // ---- 5. Preflop all-in: reveal sequence + showdown beat; Skip mid-reveal ----
  if (PARTS.includes('5')) for (const vp of ['phone', 'desktop']) {
    const t = await seatPlayers(vp, 2);
    await startTable(t);
    const a = await whoseTurn(t.pages);
    await act(a, ['all in']);
    const b = await whoseTurn(t.pages);
    await act(b, ['call', 'all in']);
    const frames = [];
    const stamps = [];
    const t0 = Date.now();
    for (let i = 0; i < 7; i++) {
      await a.waitForTimeout(1200);
      const board = await a.$$eval('#community-cards .card', (c) => c.length);
      const holes = await a.$$eval('#seats .seat .cards', (cs) => cs.map((c) => c.querySelectorAll('.card:not(.back)').length));
      const desc = await a.$$eval('#seats .showdown-desc', (d) => d.map((x) => x.textContent));
      const stacks = await a.$$eval('#seats .seat .stack', (d) => d.map((x) => x.textContent.replace('Stack: ', '')));
      stamps.push(`${((Date.now() - t0) / 1000).toFixed(1)}s board=${board} faceup=${holes.join('/')} stacks=${stacks.join('/')}${desc.length ? ' desc=' + JSON.stringify(desc) : ''}`);
      if ([0, 2, 4, 6].includes(i)) frames.push(await shot(a, `13-allin-reveal-${vp}-${i}`));
    }
    const sawBeat = stamps.some((s) => /desc=/.test(s));
    const sawThird = stamps.some((s) => /faceup=3\/3/.test(s));
    note(`allin-reveal-${vp}`, sawBeat && sawThird ? 'OK' : 'CHECK', stamps.join(' | '), frames.join(', '));
    // Next all-in, skip mid-reveal (stacks may be gone; check tournament state)
    const status = await a.evaluate(() => latestReceivedState && latestReceivedState.status);
    if (status === 'complete' || !(await whoseTurn(t.pages, 3000))) {
      note(`allin-skip-${vp}`, 'CHECK', `tournament status after the all-in: ${status}; ran the skip test on a fresh table`);
      for (const pg of t.pages) await pg.context().close();
      const t2 = await seatPlayers(vp, 2);
      await startTable(t2);
      t.pages = t2.pages;
    }
    {
      const a2 = await whoseTurn(t.pages);
      await act(a2, ['all in']);
      const b2 = await whoseTurn(t.pages);
      await act(b2, ['call', 'all in']);
      await a2.waitForTimeout(1500);
      const skip = a2.locator('#actions button', { hasText: 'Skip' });
      const hadSkip = await skip.count();
      if (hadSkip) await skip.click();
      await a2.waitForTimeout(700);
      const after = await a2.textContent('#turn-hint');
      const f = await shot(a2, `14-allin-after-skip-${vp}`);
      const stillSkip = await a2.locator('#actions button', { hasText: 'Skip' }).count();
      note(`allin-skip-${vp}`, hadSkip && !stillSkip ? 'OK' : 'BROKEN', `Skip shown: ${!!hadSkip}; after click hint "${after.trim()}"`, f);
    }
    for (const pg of t.pages) await pg.context().close();
  }

  // ---- 6. Normal-paced showdown gets the beat ----
  if (PARTS.includes('6')) for (const vp of ['desktop']) {
    const t = await seatPlayers(vp, 2);
    await startTable(t);
    let seen = false;
    for (let h = 0; h < 4 && !seen; h++) {
      await playPassiveHand(t.pages);
      for (let i = 0; i < 8 && !seen; i++) {
        await t.host.waitForTimeout(400);
        seen = (await t.host.$$eval('#seats .showdown-desc', (d) => d.filter((x) => x.textContent).length)) > 0;
      }
    }
    const f = await shot(t.host, `15-normal-showdown-beat-${vp}`);
    note(`normal-showdown-${vp}`, seen ? 'OK' : 'BROKEN', seen ? 'showdown beat appeared after a checked-down hand' : 'no showdown description appeared after checked-down hands', f);
    for (const pg of t.pages) await pg.context().close();
  }

  // ---- 7. 4 and 6 seats ----
  if (PARTS.includes('7')) for (const n of [4, 6]) for (const vp of Object.keys(VIEWPORTS)) {
    const t = await seatPlayers(vp, n);
    await startTable(t);
    const measure = () => t.host.evaluate(() => {
      const r = Array.from(document.querySelectorAll('#seats .seat')).map((s) => s.getBoundingClientRect());
      let c = 0;
      for (let i = 0; i < r.length; i++) for (let j = i + 1; j < r.length; j++) {
        const a = r[i], b = r[j];
        const ox = Math.min(a.right, b.right) - Math.max(a.left, b.left), oy = Math.min(a.bottom, b.bottom) - Math.max(a.top, b.top);
        if (ox > 4 && oy > 4) c++;
      }
      // The current client has the viewer's own seat below the table, beside the buttons.
      const felt = (document.querySelector('.play') || document.querySelector('.felt')).getBoundingClientRect();
      const out = r.filter((s) => s.left < felt.left - 2 || s.right > felt.right + 2).length;
      const board = document.querySelector('#community-cards').getBoundingClientRect();
      const onBoard = r.filter((s) => Math.min(s.right, board.right) - Math.max(s.left, board.left) > 4 && Math.min(s.bottom, board.bottom) - Math.max(s.top, board.top) > 4).length;
      return { pairs: c, outsideFelt: out, overBoard: onBoard, vw: innerWidth };
    });
    for (const picture of legacy ? [''] : ['large', 'off', 'small']) {
      const name = `seats${n}-${vp}${picture && '-' + picture}`;
      if (picture) {
        await t.host.click('look-settings summary');
        await t.host.click(`look-settings button[data-setting="table"][value="${picture}"]`);
        await t.host.click('look-settings summary');
        await t.host.waitForTimeout(400);
      }
      const f = await shot(t.host, `16-${name}`);
      const overlap = await measure();
      const ov = await overflowX(t.host);
      note(name, overlap.pairs || overlap.outsideFelt || overlap.overBoard || ov > 0 ? 'BROKEN' : 'OK', `overlapping seat pairs ${overlap.pairs}, seats outside the felt ${overlap.outsideFelt}, seats over the board ${overlap.overBoard}, page overflow ${ov}px`, f);
    }
    // all-in showdown at this size to look at description crowding
    if (vp !== 'tablet') {
      const a = await whoseTurn(t.pages);
      await act(a, ['all in']);
      for (let k = 0; k < n - 1; k++) { const b = await whoseTurn(t.pages, 3000); if (!b) break; await act(b, ['call', 'all in']); }
      let got = false;
      for (let i = 0; i < 30 && !got; i++) { await t.host.waitForTimeout(400); got = (await t.host.$$eval('#seats .showdown-desc', (d) => d.filter((x) => x.textContent).length)) > 0; }
      const f2 = await shot(t.host, `17-seats${n}-showdown-${vp}`);
      note(`seats${n}-showdown-${vp}`, got ? 'SEEN' : 'CHECK', got ? 'showdown descriptions on the felt' : 'no showdown beat captured', f2);
    }
    for (const pg of t.pages) await pg.context().close();
  }

  fs.writeFileSync(path.join(OUT, 'results.json'), JSON.stringify({ base: BASE, results, errors }, null, 2));
  console.log('ERRORS:', errors.length ? errors.join('\n') : 'none');
  await browser.close();
}
main().catch(async (e) => { console.error('FATAL', e); fs.writeFileSync(path.join(OUT, 'results.json'), JSON.stringify({ base: BASE, results, errors, fatal: String(e.stack) }, null, 2)); if (browser) await browser.close(); process.exit(1); });
