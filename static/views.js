// The table client's markup. It draws from the store app.js keeps: nothing here talks to the server or holds
// state of its own, so a redraw is always safe. The client tests and tools/browser_pass.js find things by their ids and
// classes.

import { h, createRef } from "./vendor/preact.js";
import htm from "./vendor/htm.js";
import { Demo, DemoTeaser, History } from "./panels.js";

const html = htm.bind(h);

export function nameOf(names, playerId) {
  return playerId ? (names[playerId] || playerId.slice(0, 6)) : playerId;
}

export function winnersText(hand, names) {
  return Object.entries(hand.payouts || {}).map(([pid, amt]) => `${nameOf(names, pid)} wins ${chips(amt)}`).join(", ");
}

export const tableName = (id) => `table ${String(id || "").slice(1)}`;

const chips = (n) => n.toLocaleString("en-US");

// A figure that is as large as its box allows: the stylesheet needs to know how long it is.
const Figure = ({ n }) => html`<b class="fit" style=${`--chars:${chips(n).length}`}>${chips(n)}</b>`;

// ---------- cards ----------

// The suits carry U+FE0E, which keeps phones from drawing them as emoji.
const SUITS = {
  c: ["♣\uFE0E", "clubs"], d: ["♦\uFE0E", "diamonds"], h: ["♥\uFE0E", "hearts"], s: ["♠\uFE0E", "spades"],
};
const RANKS = { T: "10", J: "Jack", Q: "Queen", K: "King", A: "Ace" };

// card is a server card string like "Ah", or null for a face-down card. reveal animates it onto the felt; plus marks
// a player's plus card; peek marks a card bought with Rabbit Runner, which must not read as part of the board.
export function Card({ card, reveal, peek, plus }) {
  if (card === null) return html`<div class="card back" role="img" aria-label="Face-down card"></div>`;
  const rank = card.slice(0, -1);
  const [symbol, suit] = SUITS[card.slice(-1)] || ["?", "?"];
  const cls = `card ${suit}` + (reveal ? " reveal-in" : "") + (plus ? " plus" : "") + (peek ? " peek" : "");
  return html`
    <div class=${cls} role="img" aria-label=${`${RANKS[rank] || rank} of ${suit}${plus ? ", the plus card" : ""}`}>
      <span>${rank === "T" ? "10" : rank}</span><span class="pip">${symbol}</span></div>`;
}

/** "Ah" as "A♥", for a line of words. */
export const cardName = (card) => (card.startsWith("T") ? "10" : card[0]) + SUITS[card.slice(-1)][0];

export const cardList = (cards, reveal) =>
  cards.map((card, i) => html`<${Card} key=${`${i}${card}`} card=${card} reveal=${reveal} />`);

/** A player's own cards: the third is the plus card. */
export const holeCards = (cards, reveal) =>
  cards.map((card, i) => html`<${Card} key=${`${i}${card}`} card=${card} reveal=${reveal} plus=${i === 2} />`);

// ---------- the table ----------
// One set of markup for all three table pictures (large, small, off). The stylesheet arranges it by
// <html data-table>, so changing the picture never disturbs a hand or a replay.

/** Where n seats sit in the pictures: the first at the bottom, then clockwise, which is the order of play.
 *  c and s place a seat on an oval. col (-1 left, 0 middle, 1 right) and row (-1 top to 1 bottom) are for a screen too
 *  narrow for that: two columns of seats, and one between them at the top when the number is odd. */
export function spots(n) {
  const side = Math.floor((n - 1) / 2);
  const reach = side > 2 ? 1 : 0.6; // two to a side sit away from the corners
  const row = (i) => (side < 2 ? 0 : reach * (1 - (2 * i) / (side - 1)));
  return Array.from({ length: n }, (_, i) => {
    const angle = Math.PI * (0.5 + (2 * i) / n);
    let col = 0;
    let at = i === 0 ? 1 : -1;
    if (i >= 1 && i <= side) [col, at] = [-1, row(i - 1)];
    else if (i >= n - side) [col, at] = [1, row(n - 1 - i)];
    const [c, s] = [Math.cos(angle), Math.sin(angle)];
    // Seats are wider than high: the ones at the two ends move apart, so that neighbours never touch.
    return { c, s, y: Math.sign(s) * Math.abs(s) ** 0.7, col, row: at };
  });
}

const DEALER = "dealer"; // in felt.light: the cards are coming

// The light of the large picture sits on the inner edge of its seat: beside the seats at the ends, below the ones at the
// top, above the ones at the bottom and nearer the middle, and at the lower corner of a seat in the middle of the top,
// which has the dealer under it. In columns it sits on the seat's inner top corner, or the lower one for a seat that is level with the board,
// and under the seat at the top.
function spotStyle({ c, s, y, col, row }) {
  const top = Math.abs(c) < 0.1 && s < 0;
  const end = Math.abs(c) > 0.8;
  const beside = top ? 1 : end ? -Math.sign(c) : s > 0 ? -0.5 * Math.sign(c) : 0;
  const under = top ? 0.6 : end ? 0 : s < 0 ? 1 : -1;
  const below = col === 0 ? row < 0 : row === 0;
  return `--c:${c.toFixed(3)};--s:${s.toFixed(3)};--oval-y:${y.toFixed(3)};--in-x:${beside};--in-y:${under};`
    + `--col:${col};--row:${row.toFixed(3)};--in-col:${-col};--in-row:${below ? 1 : -1}`;
}

// The "action on" light: on the seat to act, on the dealer when cards are due, on the winners at the end. The words
// beside the buttons and on the seats always say the same.
function Lights({ light, places }) {
  if (light === DEALER) return html`<span key="0" class="lamp at-dealer"></span>`;
  return light.filter((id) => places[id]).map((id, i) =>
    html`<span key=${i} class=${"lamp" + (places[id].mine ? " at-you" : "")} style=${spotStyle(places[id])}></span>`);
}

function SmallPicture({ seats, light, places }) {
  if (!seats.length) return null;
  return html`
    <span class="small-picture" aria-hidden="true">
      <span class="rail"></span><span class="deck"></span>
      ${seats.map((seat) => html`<span key=${seat.id} class=${"dot" + (seat.folded ? " folded" : "")}
                                       style=${spotStyle(places[seat.id])}></span>`)}
      <${Lights} light=${light} places=${places} />
    </span>`;
}

// "Two Pair, Queens and Jacks": a small box in the large picture has room for the first part only. The winning hand is
// also given in full beside the picture, and every hand in the history.
function HandName({ text }) {
  const [kind, ...rest] = text.split(/(?=, )/);
  return html`<div class="showdown-desc">${kind}<span class="ranks">${rest.join("")}</span></div>`;
}

function Seat({ seat, label, place, cls }) {
  const shown = seat.cards.some((card) => card !== null);
  const lit = seat.active || seat.winner;
  const classes = "seat" + (cls ? ` ${cls}` : "")
    + (seat.you ? " you" : "")
    + (seat.active ? " active" : "")
    + (seat.folded ? " folded" : "")
    + (seat.winner ? " showdown-winner" : "")
    + (lit ? " lit" : "")
    + (shown ? " shown" : "");
  // Beside the name, or for the viewer, whose own name needs the room on a phone, with what they have done.
  const marks = (seat.marks || []).map(([short, full]) => html`
    ${" "}<abbr key=${short} class="mark" title=${full}>${short}</abbr>`);
  return html`
    <div class=${classes} data-player-id=${seat.id} style=${spotStyle(place)}>
      <div class="seat-in">
        <div class="name"><span>${label}</span>${seat.you && " (you)"}${!seat.you && marks}</div>
        ${seat.stack !== undefined && html`<div class="stack"><span class="unseen">Stack: </span><${Figure} n=${seat.stack} /></div>`}
        <div class="state">
          ${seat.you && marks}
          ${seat.away && !seat.you && !seat.wins ? html`<span>Away</span>` : seat.active && !seat.you && html`<span>To act</span>`}
          ${seat.bet > 0 && html`<span class="bet">Bet ${chips(seat.bet)}</span>`}
          ${seat.folded && html`<span>Folded</span>`}
          ${seat.allIn && html`<span class="badge allin">All in</span>`}
          ${seat.wins && html`<span class="badge win">Wins</span>`}
        </div>
        <div class="cards">
          ${seat.you ? holeCards(seat.cards, seat.reveal) : shown ? holeCards(seat.cards, seat.reveal) : cardList(seat.cards)}
          ${seat.you && seat.cards.length === 2 && html`<div class="slot">Plus card</div>`}
        </div>
        ${seat.description !== null && html`<${HandName} text=${seat.description} />`}
      </div>
    </div>`;
}

function Board({ id, cards, reveal, peek, pot, line, empty }) {
  const missing = empty ? 0 : Math.max(0, 5 - cards.length - (peek ? 1 : 0));
  return html`
    <div class="board">
      <div class="community-cards" id=${id}>
        ${cardList(cards, reveal)}
        ${peek && html`<${Card} key="peek" card=${peek} peek=${true} />`}
        ${Array.from({ length: missing }, (_, i) => html`<div key=${`slot${i}`} class="slot"></div>`)}
      </div>
      ${pot !== null && html`<div class="pot"><span class="pot-label">Pot</span> <${Figure} n=${pot} /></div>`}
      ${line}
    </div>`;
}

/** The table and, below it, the viewer's own cards beside `children` (whose turn it is, and the buttons).
 *  `light` is felt.light; `label` names a seat. */
export function Table({ id, boardId, seats, light, label, board, seatClass, children }) {
  // Everyone else in the order they act after the viewer.
  const mine = seats.findIndex((seat) => seat.you);
  const around = mine < 0 ? seats : [...seats.slice(mine), ...seats.slice(0, mine)];
  const others = mine < 0 ? around : around.slice(1);
  const at = spots(around.length);
  const places = Object.fromEntries(around.map((seat, i) => [seat.id, { ...at[i], mine: seat.you }]));
  const draw = (seat) =>
    html`<${Seat} key=${seat.id} seat=${seat} label=${label(seat.id)} place=${places[seat.id]} cls=${seatClass} />`;
  return html`
    <div class="play" id=${id}>
      <div class="felt" style=${`--others:${others.length};--rows:${Math.max(2, Math.floor((around.length - 1) / 2))}`}>
        ${seats.length > 0 && html`<span class="rail"></span>`}
        <div class="others" hidden=${!others.length}>${others.map(draw)}</div>
        <${Board} id=${boardId} empty=${!seats.length} ...${board} />
        ${seats.length > 0 && html`<span class="dealer-spot" aria-hidden="true">Dealer</span>`}
        ${mine >= 0 && html`<span class="you-spot" aria-hidden="true">You</span>`}
        <${Lights} light=${light} places=${places} />
      </div>
      <div class="you-row">
        ${mine >= 0 && draw(around[0])}
        <div class="move">
          ${children(html`<${SmallPicture} seats=${around} light=${light} places=${places} />`)}
        </div>
      </div>
    </div>`;
}

function LiveTable({ store, on }) {
  const { felt, names } = store;
  return html`
    <${Table} id="seats" boardId="community-cards" seats=${felt.seats} light=${felt.light}
              label=${(id) => nameOf(names, id)}
              board=${{
                cards: felt.board, reveal: felt.boardReveal, pot: felt.pot,
                line: html`<div class="pot-line" id="pot-line">${felt.potLine}</div>`,
              }}>
      ${(picture) => html`
        <div class="say">
          ${picture}
          <div id="turn-hint" role="status">
            <h2>${felt.say}</h2>
            ${" "}<p>${felt.figure > 0 && html`<b class="number">${chips(felt.figure)}</b> `}${felt.detail}</p>
          </div>
          ${felt.left && html`<b class="time-left" role="timer" aria-label=${`Time to act: ${felt.left}`}>${felt.left}</b>`}
        </div>
        <div class="actions" id="actions"><${Controls} controls=${felt.controls} on=${on} /></div>`}
    </${Table}>`;
}

// The finished hand before this one. The Rabbit Runner offer sits here, not with the live actions: the next hand is
// dealt in the same request that ends this one.
function Banner({ hand, names, on }) {
  if (!hand) return html`<div id="last-hand-banner"></div>`;
  const title = hand.hand_number ? `Hand #${hand.hand_number} (previous)` : "Previous hand";
  const board = hand.community_cards && hand.community_cards.length
    ? ` — that hand's board: ${hand.community_cards.map(cardName).join(" ")}` : "";
  const seen = hand.rabbit_hunt;
  return html`
    <div id="last-hand-banner" class="visible">
      ${title + ": "}<span class="winners">${winnersText(hand, names) || "no payout"}</span><span class="banner-board">${board}</span>
      ${hand.rabbit_hunt_eligible && html`
        <div class="rabbit" key=${`rabbit${hand.hand_number}`}>
          <button class="secondary" onClick=${on.rabbitHunt}>Rabbit Runner: see the river for ${chips(hand.rabbit_hunt_cost)}</button>
          <span class="hint">You folded on the turn. Pay to see the card that was coming; it changes nothing.</span>
        </div>`}
      ${seen && html`
        <div class="rabbit" role="status">
          <${Card} card=${seen.river} peek=${true} />
          <span>The river would have been ${cardName(seen.river)}. You paid ${chips(seen.cost)}.</span>
        </div>`}
    </div>`;
}

// ---------- the buttons ----------

const SIZE_NAMES = { min: "Min", half: "Half pot", pot: "Pot", all: "All in" };

// A main button: what it does, and the chips it takes in the larger figure.
function Main({ label, amount, note, cls, disabled, onClick }) {
  const words = amount === undefined ? label : `${label} ${chips(amount)}`;
  return html`
    <button class=${cls} disabled=${disabled} onClick=${onClick}><span class="main-in fit" style=${`--chars:${words.length}`}>
      <span>${label}</span>${amount !== undefined && html` <${Figure} n=${amount} />`}${note && html` <small>${note}</small>`}
    </span></button>`;
}

// The buttons for this player's turn. The keys of Fold, Check and Call carry their label, so one whose meaning changes
// under a finger is replaced rather than relabelled, and the tap is lost instead of doing something else. The raise
// button only changes when the player picks another size.
function TurnButtons({ turn, on }) {
  const { legal, toCall, short, raise, sent } = turn;
  const plain = legal.filter((action) => ["FOLD", "CHECK", "CALL"].includes(action));
  return html`
    <div class="main-buttons">
      ${plain.map((action) => (action === "CALL"
        ? html`<${Main} key=${`CALL ${toCall}`} label="Call" amount=${toCall} note=${short && "all in"} disabled=${sent} onClick=${() => on.act(action)} />`
        : html`<${Main} key=${action} cls=${action === "FOLD" ? "secondary danger" : undefined}
                        label=${action === "FOLD" ? "Fold" : "Check"} disabled=${sent} onClick=${() => on.act(action)} />`))}
      ${raise && html`
        <${Main} key=${raise.kind} cls="secondary raise" label=${raise.label} amount=${raise.amount} disabled=${sent || !raise.ok}
                 onClick=${on.raise} />`}
    </div>
    ${raise && html`
      <div class="sizes" role="group" aria-label="How much">
        ${Object.entries(SIZE_NAMES).map(([size, name]) => html`
          <button key=${size} type="button" class="secondary" aria-pressed=${turn.size === size ? "true" : "false"}
                  onClick=${() => on.pickSize(size)}>${name}</button>`)}
        <input key="amount" type="number" inputmode="numeric" min=${raise.least} aria-label="Another amount"
               placeholder="Amount" value=${turn.typed} onInput=${(e) => on.typeAmount(e.currentTarget.value)} />
      </div>`}`;
}

function Controls({ controls, on }) {
  if (controls.kind === "skip") {
    return html`<button key="skip" class="secondary" onClick=${on.skip}>Skip</button>`;
  }
  if (controls.kind === "again") {
    return html`<button key="again" onClick=${on.newGame}>Start a new table</button>`;
  }
  if (controls.kind === "turn") {
    // Keyed by the betting situation, so an amount typed for one decision is not left in the box for the next.
    return html`<${TurnButtons} key=${controls.situation} turn=${controls} on=${on} />`;
  }
  return null;
}

// ---------- before the game ----------

// Seats this browser took and can take back: after closing the tab, or from a second one.
function SavedSeats({ hidden, seats, on }) {
  return html`
    <section class="panel" id="saved-seats" hidden=${hidden || !seats.length}>
      <h2>Your seats</h2>
      ${seats.map((seat) => html`
        <div class="saved-seat" key=${`${seat.tableId} ${seat.playerId}`}>
          <span>Table <b>${seat.tableId}</b> as <b>${seat.name}</b></span>
          <button onClick=${() => on.takeBack(seat)}>Take your seat back</button>
          <button class="secondary" onClick=${() => on.forgetSeat(seat)}>Forget</button>
        </div>`)}
    </section>`;
}

const range = (from, to) => Array.from({ length: to - from + 1 }, (_, i) => from + i);

// The limits are demo_limits.py's: 30 players, 3 to 10 seats at a table of several.
function SeveralTables({ multi, busy, on, name }) {
  const tables = Math.ceil(multi.players / multi.size);
  return html`
    <details class="join-row" id="several-tables">
      <summary>A game over several tables</summary>
      <div class="row join-row">
        <div>
          <label for="multi-players">Players</label>
          <select id="multi-players" value=${multi.players}
                  onChange=${(e) => on.setMulti({ players: Number(e.currentTarget.value) })}>
            ${range(4, 30).map((n) => html`<option key=${n} value=${n}>${n}</option>`)}
          </select>
        </div>
        <div>
          <label for="multi-size">Seats at each table</label>
          <select id="multi-size" value=${multi.size}
                  onChange=${(e) => on.setMulti({ size: Number(e.currentTarget.value) })}>
            ${range(3, 10).map((n) => html`<option key=${n} value=${n}>${n}</option>`)}
          </select>
        </div>
        <div>
          <button id="btn-new-multi" disabled=${busy} onClick=${() => on.newTable(name.current.value, multi)}>New game</button>
        </div>
      </div>
      <p class="hint" id="multi-hint">${tables > 1
        ? `${multi.players} players at tables of ${multi.size}: ${tables} tables once everyone has joined.`
        : `${multi.players} players fit at one table of ${multi.size}.`}</p>
    </details>`;
}

const listed = (names) => (names.length < 2 ? names.join("") : `${names.slice(0, -1).join(", ")} and ${names.at(-1)}`);

// The start page of somebody who opened an invite link: a name, and they are in.
function Invited({ hidden, hint, invite, busy, on }) {
  const name = createRef();
  const join = (e) => {
    e.preventDefault();
    on.joinTable(name.current.value, invite.tableId);
  };
  return html`
    <section class="panel" id="invite-panel" hidden=${hidden}>
      <h2>You are invited to a table</h2>
      <p id="invite-players">${invite.players.length ? `At the table: ${listed(invite.players)}.` : `Table ${invite.tableId}.`}</p>
      <form class="row" onSubmit=${join}>
        <div>
          <label for="invite-name">Your name</label>
          <input type="text" id="invite-name" ref=${name} placeholder="Guest" />
        </div>
        <div><button id="btn-join-invite" disabled=${busy}>Join the table</button></div>
      </form>
      <p class="hint" id="invite-hint">${hint}</p>
      <button class="secondary" id="btn-decline-invite" onClick=${on.declineInvite}>Start a table of my own instead</button>
    </section>`;
}

function Setup({ hidden, hint, multi, busy, on }) {
  const name = createRef();
  const joinId = createRef();
  return html`
    <section class="panel" id="setup-panel" hidden=${hidden}>
      <h2>Get seated</h2>
      <div class="row">
        <div>
          <label for="display-name">Your name</label>
          <input type="text" id="display-name" ref=${name} placeholder="Guest" />
        </div>
        <div>
          <button id="btn-new-table" disabled=${busy} onClick=${() => on.newTable(name.current.value)}>New table</button>
        </div>
        <div>
          <button class="secondary" id="btn-practice" disabled=${busy} onClick=${() => on.practice(name.current.value)}>Play a practice opponent</button>
        </div>
      </div>
      <p class="hint">A new table is for you and the people you send its link to. The practice opponent is for playing alone.</p>
      <div class="row join-row">
        <div>
          <label for="join-table-id">Or join an existing table id</label>
          <input type="text" id="join-table-id" ref=${joinId} placeholder="table id" />
        </div>
        <div>
          <button class="secondary" id="btn-join-table" disabled=${busy}
                  onClick=${() => on.joinTable(name.current.value, joinId.current.value.trim())}>Join</button>
        </div>
      </div>
      <${SeveralTables} multi=${multi} busy=${busy} on=${on} name=${name} />
      <p class="hint" id="setup-hint">${hint}</p>
    </section>`;
}

function Lobby({ hidden, store, on }) {
  const { seated, names, playerId } = store;
  return html`
    <section class="panel" id="lobby-panel" hidden=${hidden}>
      <h2>Table <span id="lobby-table-id">${store.tableId}</span></h2>
      <label for="invite-link">Send this link to the people you want to play with</label>
      <div class="row">
        <div><input type="text" id="invite-link" readonly value=${hidden ? "" : on.inviteLink()} onFocus=${(e) => e.currentTarget.select()} /></div>
        <div><button class="secondary" id="btn-copy-invite" onClick=${on.copyInvite}>Copy the link</button></div>
        ${on.shareInvite && html`<div><button class="secondary" id="btn-share-invite" onClick=${on.shareInvite}>Share</button></div>`}
      </div>
      <p class="hint" id="lobby-hint" role="status">${store.lobbyHint}</p>
      <p class="seated">Seated: <b class="number"><span id="lobby-seated">${seated.length}</span> / <span id="lobby-max">${store.maxSeats}</span></b></p>
      <ol id="lobby-players">
        ${seated.map((id) => html`<li key=${id}>${nameOf(names, id)}${id === playerId && " (you)"}</li>`)}
      </ol>
      <p class="hint" id="lobby-tables" hidden=${!(store.tableSize < store.maxSeats)}>Tables of ${store.tableSize}: a
        second table needs more than ${store.tableSize} players to have joined before the start.</p>
      <button id="btn-start-table" disabled=${store.busy || seated.length < 2} onClick=${on.startTable}>Start table</button>
      <p class="hint">${seated.length < 2 ? "The game can start once somebody else has joined." : "Nobody can join after the start."}</p>
      <button class="secondary" id="btn-leave-lobby" onClick=${on.leave}>Back to the start page</button>
    </section>`;
}

// One button per table of a game spread over several. While a replay has the felt, switching waits.
function Switcher({ tables, busy, on }) {
  return html`
    <div class="switcher" id="table-switcher" hidden=${!tables.length}>
      ${tables.map((t) => html`
        <button key=${t.id} data-table=${t.id} class=${t.current ? "current" : "secondary"} disabled=${busy}
                aria-pressed=${t.current ? "true" : "false"} onClick=${() => on.watch(t.id)}>${
          `Table ${t.id.slice(1)}${t.yours ? " (yours)" : ""} · ${t.players} players`}</button>`)}
    </div>`;
}

export function App({ store, on }) {
  const stats = "analytics.html" + (store.tableId ? `?table=${encodeURIComponent(store.tableId)}` : "");
  const atStart = store.screen === "setup" && !store.resuming;
  const choosing = atStart && !store.demo;
  return html`
    <${DemoTeaser} hidden=${!choosing || !!store.invite} hint=${store.demoHint} on=${on} />
    <${Demo} demo=${atStart ? store.demo : null} on=${on} />
    <${SavedSeats} hidden=${!choosing} seats=${store.saved} on=${on} />
    ${store.invite && html`
      <${Invited} hidden=${!choosing} hint=${store.setupHint} invite=${store.invite} busy=${store.busy} on=${on} />`}
    <${Setup} hidden=${!choosing || !!store.invite} hint=${store.setupHint} multi=${store.multi} busy=${store.busy} on=${on} />
    <p class="hint" id="resuming" hidden=${!store.resuming}>Taking your seat back…</p>
    <${Lobby} hidden=${store.screen !== "lobby"} store=${store} on=${on} />
    <section id="game-section" hidden=${store.screen !== "game"}>
      <${Banner} hand=${store.lastHand} names=${store.names} on=${on} />
      <p class="hint" id="table-line" hidden=${!store.tableLine}>${store.tableLine}</p>
      <${Switcher} tables=${store.tables} busy=${store.felt.controls.kind === "skip"} on=${on} />
      <${LiveTable} store=${store} on=${on} />
      <div class="panel" id="activity">
        <h2>Table activity <a id="stats-link" class="stats-link" target="_blank" rel="noopener" href=${stats}>Table stats ↗</a></h2>
        <div id="log">${store.log.map((line, i) => html`<div key=${store.log.length - i}>${line}</div>`)}</div>
      </div>
      <${History} store=${store} on=${on} />
      <p class="after-table">
        <button class="secondary" id="btn-leave-table" onClick=${on.leave}
                title="This browser keeps your seat: you can take it back from the start page.">Back to the start page</button>
        <a href="strategy.html" target="_blank" rel="noopener">Strategy Guide ↗</a>
      </p>
    </section>`;
}
