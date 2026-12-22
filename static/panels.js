// Markup for the parts around the table: the scripted demo and the hand history. Like views.js it only draws from
// the store. Element ids and classes match legacy/index.html's.

import { h } from "./vendor/preact.js";
import htm from "./vendor/htm.js";
import { Card, cardList, nameOf, winnersText, tableName } from "./views.js";

const html = htm.bind(h);

// Keeps the newest line in view. Preact calls a ref again only when it is a different function, so make one a draw.
const followNewest = () => (el) => { if (el) el.scrollTop = el.scrollHeight; };

const Lines = ({ events }) => events.map((event, i) => html`
  <div key=${i} class=${"demo-line" + (event.highlight ? " highlight" : "")}>${event.narration}</div>`);

function HistoryRow({ label, win, children }) {
  return html`
    <div class=${"history-row" + (win ? " history-winner-row" : "")}>
      <span class="history-label">${label}</span>${children}
    </div>`;
}

const HistoryCards = ({ cards }) => html`<span class="history-cards">${cardList(cards)}</span>`;

// ---------- demo ----------

export function DemoTeaser({ hidden, hint, on }) {
  return html`
    <section class="panel" id="demo-teaser" hidden=${hidden}>
      <h2>New here?</h2>
      <p>Watch three hands play out on their own: what the plus card actually does to a hand; the Rabbit Runner
         option (pay to reveal the river when a fold ends the hand before it's shown); and side pots, when a short
         stack goes all in.</p>
      <button class="secondary" id="btn-watch-demo" onClick=${on.watchDemo}>▶ Watch the demo</button>
      <p class="hint" id="demo-hint">${hint}</p>
    </section>`;
}

function DemoSeat({ player, actor }) {
  const cls = "demo-seat" + (player.folded ? " folded" : "") + (player.player_id === actor ? " acting" : "");
  return html`
    <div class=${cls}>
      <div class="name">${player.player_id + (player.all_in ? " (all-in)" : "")}</div>
      <div class="stack">Stack: ${player.stack}</div>
      <div class="cards">${cardList(player.hole_cards || [])}</div>
    </div>`;
}

// A finished showcase hand, kept so its story does not vanish when the next one starts.
function DemoPast({ hand, number }) {
  const result = hand.events.find((e) => e.kind === "hand_result");
  const rabbit = hand.events.find((e) => e.kind === "rabbit_hunt");
  return html`
    <details class="history-entry">
      <summary>
        <span class="history-hand-num">Hand ${number}</span>
        <span class="history-board">${hand.title}</span>
        ${result && html`<span class="history-winners">${
          Object.entries(result.payouts || {}).map(([who, amt]) => `${who} +${amt}`).join(", ") || "no payout"}</span>`}
      </summary>
      <div class="history-detail">
        ${result && result.community_cards.length > 0 && html`
          <${HistoryRow} label="Board"><${HistoryCards} cards=${result.community_cards} /></${HistoryRow}>`}
        ${(result ? result.players : []).filter((p) => p.hole_cards && p.hole_cards.length).map((p) => html`
          <${HistoryRow} key=${p.player_id} label=${p.player_id}><${HistoryCards} cards=${p.hole_cards} /></${HistoryRow}>`)}
        ${rabbit && html`<${HistoryRow} label="Rabbit hunt"><span>${rabbit.narration}</span></${HistoryRow}>`}
        <div class="history-row"><span class="history-label">Play-by-play</span></div>
        <div class="demo-log short"><${Lines} events=${hand.events} /></div>
      </div>
    </details>`;
}

export function Demo({ demo, on }) {
  if (!demo) return null;
  const event = demo.event || {};
  return html`
    <section class="panel" id="demo-panel">
      <div class="demo-head">
        <h2 id="demo-hand-title">${demo.hand ? demo.hand.title : "Demo"}</h2>
        <div class="demo-head-buttons">
          <button class="secondary" id="btn-skip-demo-hand" onClick=${on.skipDemoHand}>Skip ahead</button>
          <button class="secondary" id="btn-exit-demo" onClick=${on.exitDemo}>Exit demo</button>
        </div>
      </div>
      <p class="demo-summary" id="demo-hand-summary">${demo.hand ? demo.hand.summary : ""}</p>
      <div class="community-cards" id="demo-community">
        ${cardList(event.community_cards || [])}
        ${event.revealed_card && html`<${Card} key="peek" card=${event.revealed_card} peek=${true} />`}
      </div>
      <div class="demo-seats" id="demo-seats">
        ${(event.players || []).map((p) => html`<${DemoSeat} key=${p.player_id} player=${p} actor=${event.actor} />`)}
      </div>
      <div class="demo-log" id="demo-log" ref=${followNewest()}>
        <${Lines} events=${demo.shown} />
        ${demo.done && html`<p class="demo-done">That's the demo — pull up a seat below to play a real hand.</p>`}
      </div>
      <details class="history-panel" id="demo-history-panel">
        <summary>Hands played so far <span id="demo-history-count">${
          demo.past.length ? `(${demo.past.length})` : ""}</span></summary>
        <div id="demo-history-list">
          ${demo.past.length === 0
            ? html`<p class="history-empty">Finished showcase hands will show up here as they play.</p>`
            : demo.past.map((hand, i) => html`<${DemoPast} key=${hand.title} hand=${hand} number=${i + 1} />`)}
        </div>
      </details>
    </section>`;
}

// ---------- hand history ----------

function HistoryEntry({ hand, names, several }) {
  const board = hand.community_cards || [];
  const folded = hand.folded_players || [];
  const pots = hand.pots || [];
  return html`
    <details class="history-entry">
      <summary>
        <span class="history-hand-num">${`Hand #${hand.hand_number}` + (several ? ` · ${tableName(hand.table)}` : "")}</span>
        ${board.length > 0 && html`<span class="history-board">${board.join(" ")}</span>`}
        <span class="history-winners">${winnersText(hand, names) || "no payout"}</span>
      </summary>
      <div class="history-detail">
        ${board.length > 0 && html`<${HistoryRow} label="Board"><${HistoryCards} cards=${board} /></${HistoryRow}>`}
        ${Object.entries(hand.revealed_hands || {}).map(([pid, cards]) => html`
          <${HistoryRow} key=${pid} label=${nameOf(names, pid)} win=${(hand.payouts || {})[pid] > 0}>
            <span class="history-shown">
              <${HistoryCards} cards=${cards} />
              <span class="history-hand-desc">${(hand.hand_descriptions || {})[pid]}</span>
            </span>
          </${HistoryRow}>`)}
        ${folded.length > 0 && html`
          <${HistoryRow} label="Folded"><span>${folded.map((pid) => nameOf(names, pid)).join(", ")}</span></${HistoryRow}>`}
        ${hand.rabbit_hunt && html`
          <${HistoryRow} label="Rabbit hunt"><span>${nameOf(names, hand.rabbit_hunt.player_id)} paid ${
            hand.rabbit_hunt.cost} to see ${hand.rabbit_hunt.river.join(", ")}</span></${HistoryRow}>`}
        ${pots.length > 1 && html`
          <${HistoryRow} label="Pots"><span>${pots.map((pot, i) => `${i === 0 ? "Main" : "Side"} pot ${pot.amount}: ${
            pot.winners.map((pid) => nameOf(names, pid)).join(" and ")}`).join(" · ")}</span></${HistoryRow}>`}
      </div>
    </details>`;
}

function HistoryList({ history, names, several, on }) {
  if (history.error) {
    return html`
      <p class="history-empty">Couldn't load hand history (${history.error}).
        <button class="secondary" onClick=${on.retryHistory}>Try again</button></p>`;
  }
  const data = history.data;
  if (!data || !data.hands.length) {
    return html`<p class="history-empty">Hands will show up here as they're played.</p>`;
  }
  const retained = data.hands_retained ?? data.hands.length;
  return html`
    ${data.hands.map((hand) => html`
      <${HistoryEntry} key=${hand.hand_number} hand=${hand} names=${names} several=${several} />`)}
    <p class="history-empty">
      ${`Showing the latest ${data.hands.length} of ${data.total_hands_played} hands played`
        + (retained < data.total_hands_played ? ` (the table keeps the last ${retained}).` : ".")}
      ${data.hands.length < retained && html`
        <button class="secondary" onClick=${on.moreHistory}>Show ${Math.min(history.page, retained - data.hands.length)} more</button>`}
    </p>`;
}

export function History({ store, on }) {
  const history = store.history;
  return html`
    <details class="panel history-panel spaced" id="hand-history-panel"
             onToggle=${(e) => on.toggleHistory(e.currentTarget.open)}>
      <summary>Hand history <span id="hand-history-count">(${history.count})</span></summary>
      <div id="hand-history-list">
        <${HistoryList} history=${history} names=${store.names} several=${store.several} on=${on} />
      </div>
    </details>`;
}
