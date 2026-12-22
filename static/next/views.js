// The new table client's markup. It draws from the store app.js keeps: nothing here talks to the server or holds
// state of its own, so a redraw is always safe. Element ids and classes match ../index.html's, which the client
// tests and tools/browser_pass.js read.

import { h, createRef } from "./vendor/preact.js";
import htm from "./vendor/htm.js";

const html = htm.bind(h);

export function nameOf(names, playerId) {
  return playerId ? (names[playerId] || playerId.slice(0, 6)) : playerId;
}

export function winnersText(hand, names) {
  return Object.entries(hand.payouts || {}).map(([pid, amt]) => `${nameOf(names, pid)} +${amt}`).join(", ");
}

const SUITS = { c: ["♣", false], d: ["♦", true], h: ["♥", true], s: ["♠", false] };

// card is a server card string like "Ah", or null for a face-down card. reveal animates it onto the felt.
function Card({ card, reveal }) {
  if (card === null) return html`<div class="card back"></div>`;
  const [symbol, red] = SUITS[card.slice(-1)] || ["?", false];
  const cls = "card" + (red ? " red" : "") + (reveal ? " reveal-in" : "");
  return html`<div class=${cls}>${card.slice(0, -1) + symbol}</div>`;
}

const cardList = (cards, reveal) =>
  cards.map((card, i) => html`<${Card} key=${`${i}${card}`} card=${card} reveal=${reveal} />`);

// Seat i of n around the oval. Clamped so the 3 and 9 o'clock seats stay on the felt. (Below 640px the
// stylesheet ignores this and lays the seats out in a grid.)
function seatPosition(i, n) {
  const angle = (i / n) * 2 * Math.PI - Math.PI / 2;
  const left = 50 + 46 * Math.cos(angle);
  const top = 50 + 42 * Math.sin(angle);
  return `left: clamp(0px, calc(${left}% - 65px), calc(100% - 150px)); top: calc(${top}% - 30px)`;
}

function Seat({ seat, label, style }) {
  const cls = "seat"
    + (seat.you ? " you" : "")
    + (seat.active ? " active" : "")
    + (seat.folded ? " folded" : "")
    + (seat.winner ? " showdown-winner" : "");
  return html`
    <div class=${cls} data-player-id=${seat.id} style=${style}>
      <div class="name">${label + (seat.you ? " (you)" : "")}${
        seat.allIn && html`<span class="badge allin">all-in</span>`}${
        seat.wins && html`<span class="badge win">wins</span>`}</div>
      ${seat.stack !== undefined && html`<div class="stack">Stack: ${seat.stack}</div>`}
      ${seat.bet > 0 && html`<div class="bet">Bet: ${seat.bet}</div>`}
      <div class="cards">${cardList(seat.cards, seat.reveal)}</div>
      ${seat.description !== null && html`<div class="showdown-desc">${seat.description}</div>`}
    </div>`;
}

function Felt({ felt, names }) {
  return html`
    <div class="table-wrap">
      <div class="felt">
        <div class="seats" id="seats">
          ${felt.seats.map((seat, i) => html`
            <${Seat} key=${seat.id} seat=${seat} label=${nameOf(names, seat.id)}
                     style=${seatPosition(i, felt.seats.length)} />`)}
        </div>
        <div class="board">
          <div class="community-cards" id="community-cards">${cardList(felt.board, felt.boardReveal)}</div>
          <div class="pot-line" id="pot-line">${felt.potLine}</div>
        </div>
      </div>
    </div>`;
}

// The finished hand before this one. The rabbit hunt offer sits here, not with the live actions: the next hand is
// dealt in the same request that ends this one.
function Banner({ hand, names, on }) {
  if (!hand) return html`<div id="last-hand-banner"></div>`;
  const title = hand.hand_number ? `Hand #${hand.hand_number} (previous)` : "Previous hand";
  const board = hand.community_cards && hand.community_cards.length
    ? ` — that hand's board: ${hand.community_cards.join(" ")}` : "";
  return html`
    <div id="last-hand-banner" class="visible">
      ${title + ": "}<span class="winners">${winnersText(hand, names) || "no payout"}</span>${board}
      ${hand.rabbit_hunt_eligible && html`
        <button key=${`rabbit${hand.hand_number}`} class="secondary" onClick=${on.rabbitHunt}
                title="Reveals the river from the previous hand -- not the hand in progress below.">Rabbit hunt that fold</button>`}
      ${hand.rabbit_hunt_eligible && html`
        <div class="hint">This is the hand that just finished -- not the one in progress below.</div>`}
    </div>`;
}

// The buttons for this player's turn. Each button's key carries its label, so one whose meaning changes under a
// finger is replaced rather than relabelled, and the tap is lost instead of doing something else.
function TurnButtons({ legal, toCall, on }) {
  const amount = createRef();
  const sized = legal.includes("BET") || legal.includes("RAISE");
  return html`
    ${legal.map((action) => {
      const label = action === "CALL" && toCall ? `call ${toCall}` : action.replace("_", " ").toLowerCase();
      const click = action === "BET" || action === "RAISE"
        ? () => on.act(action, parseInt(amount.current.value || "0", 10))
        : () => on.act(action);
      return html`<button key=${`${action} ${label}`} class=${action === "FOLD" ? "danger" : undefined}
                          onClick=${click}>${label}</button>`;
    })}
    ${sized && html`<input key="amount" ref=${amount} type="number" min="0"
                           placeholder=${legal.includes("RAISE") ? "raise to" : "amount"} />`}`;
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
    return html`<${TurnButtons} key=${controls.situation} legal=${controls.legal} toCall=${controls.toCall}
                                on=${on} />`;
  }
  return null;
}

function Setup({ hidden, hint, on }) {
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
          <button id="btn-new-table" onClick=${() => on.newTable(name.current.value)}>New table</button>
        </div>
      </div>
      <div class="row join-row">
        <div>
          <label for="join-table-id">Or join an existing table id</label>
          <input type="text" id="join-table-id" ref=${joinId} placeholder="table id" />
        </div>
        <div>
          <button class="secondary" id="btn-join-table"
                  onClick=${() => on.joinTable(name.current.value, joinId.current.value.trim())}>Join</button>
        </div>
      </div>
      <p class="hint" id="setup-hint">${hint}</p>
    </section>`;
}

function Lobby({ hidden, store, on }) {
  return html`
    <section class="panel" id="lobby-panel" hidden=${hidden}>
      <h2>Table <span id="lobby-table-id">${store.tableId}</span></h2>
      <p>Share this table's id with another browser tab or player so they can join before you start.</p>
      <p>Seated: <span id="lobby-seated">${store.seated}</span> / <span id="lobby-max">${store.maxSeats}</span></p>
      <button id="btn-start-table" onClick=${on.startTable}>Start table</button>
      <p class="hint" id="lobby-hint">${store.lobbyHint}</p>
    </section>`;
}

export function App({ store, on }) {
  const stats = "../analytics.html" + (store.tableId ? `?table=${encodeURIComponent(store.tableId)}` : "");
  return html`
    <${Setup} hidden=${store.screen !== "setup"} hint=${store.setupHint} on=${on} />
    <${Lobby} hidden=${store.screen !== "lobby"} store=${store} on=${on} />
    <section id="game-section" hidden=${store.screen !== "game"}>
      <${Banner} hand=${store.lastHand} names=${store.names} on=${on} />
      <p class="hint" id="table-line" hidden=${!store.tableLine}>${store.tableLine}</p>
      <${Felt} felt=${store.felt} names=${store.names} />
      <div class="panel">
        <h2>Your move</h2>
        <div class="actions" id="actions"><${Controls} controls=${store.felt.controls} on=${on} /></div>
        <p class="hint" id="turn-hint">${store.felt.hint}</p>
      </div>
      <div class="panel spaced">
        <h2>Table activity <a id="stats-link" class="stats-link" target="_blank" rel="noopener" href=${stats}>Table stats ↗</a></h2>
        <div id="log">${store.log.map((line, i) => html`<div key=${store.log.length - i}>${line}</div>`)}</div>
      </div>
    </section>`;
}
