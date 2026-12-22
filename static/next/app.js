// The new table client, served at /app/next/: setup, lobby, table and actions, on the same API as ../index.html.
// Preact and htm, vendored as plain ES modules; no build step.
//
// Everything on screen comes from `store`, redrawn after each change. The redraw is synchronous on purpose:
// ../reveal.js asks what is on the felt right after telling the view to draw it.

import { h, render } from "./vendor/preact.js";
import { createReveal } from "../reveal.js";
import { App, nameOf, winnersText } from "./views.js";

const params = new URLSearchParams(window.location.search);
const API_BASE = params.get("api") || window.location.origin;

const store = {
  screen: "setup", // "setup", "lobby" or "game"
  setupHint: "",
  lobbyHint: "",
  playerId: null,
  tableId: null,
  maxSeats: null,
  seated: 0,
  names: {}, // player id -> the name each guest typed
  lastHand: null, // the finished hand the banner describes
  tableLine: "", // which table of how many, for a game spread over several
  log: [], // newest first
  felt: {
    seats: [], // see seatFrom()
    board: [],
    boardReveal: false,
    potLine: "",
    controls: { kind: "none" }, // or "turn", "skip", "again"
    hint: "",
  },
};
const felt = store.felt;

// Secret token from POST /guest. The player id is public (every viewer sees it); the token is what proves a
// request comes from this player. Both are held only in page memory.
let guestToken = null;
let socket = null;
let pollTimer = null;
let lastLoggedHand = null;

const root = document.getElementById("app");
root.replaceChildren();

function draw() {
  render(h(App, { store, on }), root);
}

function log(message) {
  store.log.unshift(message);
  draw();
}

async function api(path, opts = {}) {
  const resp = await fetch(API_BASE + path, {
    headers: guestToken
      ? { "Content-Type": "application/json", "X-Guest-Token": guestToken }
      : { "Content-Type": "application/json" },
    ...opts,
  });
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) throw new Error(body.detail || `Request failed: ${path}`);
  return body;
}

const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body) });

// ---------- setup and lobby ----------

async function takeGuest(name) {
  const guest = await post("/guest", { display_name: name || undefined });
  store.playerId = guest.player_id;
  guestToken = guest.token;
}

async function newTable(name) {
  store.setupHint = "Setting up your table\u2026";
  draw();
  try {
    await takeGuest(name);
    const table = await post("/tables", { max_seats: 6, starting_stack: 40 });
    store.tableId = table.table_id;
    store.maxSeats = table.max_seats;
    await post(`/tables/${store.tableId}/join`, { player_id: store.playerId });
    enterLobby();
  } catch (e) {
    store.setupHint = e.message;
    draw();
  }
}

async function joinTable(name, tableId) {
  try {
    if (!tableId) throw new Error("Enter a table id to join");
    await takeGuest(name);
    store.tableId = tableId;
    await post(`/tables/${tableId}/join`, { player_id: store.playerId });
    store.maxSeats = (await api(`/tables/${tableId}/state`)).max_seats;
    enterLobby();
  } catch (e) {
    store.setupHint = e.message;
    draw();
  }
}

async function startTable() {
  try {
    await post(`/tables/${store.tableId}/start`, { player_id: store.playerId });
    enterGame();
  } catch (e) {
    store.lobbyHint = "Could not start: " + e.message;
    draw();
  }
}

function enterLobby() {
  store.screen = "lobby";
  draw();
  refreshLobby();
}

async function refreshLobby() {
  if (store.screen !== "lobby") return; // Start was pressed here
  let state;
  try {
    state = await api(`/tables/${store.tableId}/state`);
  } catch (e) {
    setTimeout(refreshLobby, 1500); // the server may be restarting
    return;
  }
  store.seated = state.seated_players.length;
  draw();
  if (state.status === "in_progress") {
    enterGame();
    return;
  }
  setTimeout(refreshLobby, 1500);
}

function enterGame() {
  if (store.screen === "game") return; // Start and the lobby poll can both get here: one socket only
  store.screen = "game";
  draw();
  connectSocket();
}

// ---------- the server ----------

function connectSocket() {
  const wsBase = API_BASE.replace(/^http/, "ws");
  socket = new WebSocket(`${wsBase}/ws/tables/${store.tableId}`
    + `?player_id=${encodeURIComponent(store.playerId)}&token=${encodeURIComponent(guestToken)}`);
  socket.onmessage = (evt) => {
    const msg = JSON.parse(evt.data);
    if (msg.type === "state") receive(msg);
    else if (msg.type === "error") log("Error: " + msg.message);
  };
  socket.onclose = () => {
    // fall back to polling if the socket drops
    if (!pollTimer) pollTimer = setInterval(pollState, 2000);
  };
}

async function pollState() {
  try {
    receive(await api(`/tables/${store.tableId}/state?player_id=${store.playerId}`));
  } catch (e) { /* the table may be gone for a moment while the server restarts */ }
}

function act(actionType, amount) {
  const action = { action_type: actionType, amount: amount || 0 };
  if (socket && socket.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify({ type: "action", ...action }));
  } else {
    post(`/tables/${store.tableId}/actions`, { player_id: store.playerId, ...action })
      .then(receive)
      .catch((e) => log("Error: " + e.message));
  }
}

async function rabbitHunt() {
  try {
    const result = await post(`/tables/${store.tableId}/rabbit-hunt`, { player_id: store.playerId });
    log(`Rabbit hunt: the river would have been ${result.river.join(", ")} (cost ${result.cost})`);
    pollState();
  } catch (e) {
    log("Error: " + e.message);
  }
}

// ---------- drawing a state ----------

/** Every state from the server comes through here. */
function receive(state) {
  if (state.display_names) Object.assign(store.names, state.display_names);
  window.latestReceivedState = state; // read by tools/browser_pass.js and the client tests
  if (reveal.offer(state)) return; // a replay has the felt; it draws the newest state when it ends

  showLastHand(state.last_hand);
  showLive(state);
  draw();
}

function showLastHand(lastHand) {
  store.lastHand = lastHand || null;
  if (!lastHand) return;
  // last_hand stays on every state until the next hand finishes: log each one once.
  const key = JSON.stringify([lastHand.hand_number, lastHand.payouts, lastHand.community_cards]);
  if (key === lastLoggedHand) return;
  lastLoggedHand = key;
  const number = lastHand.hand_number ? "#" + lastHand.hand_number + " " : "";
  log(`Hand ${number}complete: ${winnersText(lastHand, store.names) || "no payout"}`);
}

// A seat as drawn. `p` is an entry of /state's hand.players; a past hand redrawn for a replay has only the id,
// the card count and whether they folded.
function seatFrom(p, hand = {}) {
  return {
    id: p.player_id,
    you: p.player_id === store.playerId,
    active: p.player_id === hand.current_actor,
    folded: !!p.folded,
    allIn: !!p.all_in,
    wins: !!(hand.is_complete && hand.payouts && hand.payouts[p.player_id]),
    stack: p.stack,
    bet: p.bet_this_street || 0, // chips in front of them on this street, public for every seat
    cards: p.hole_cards || Array(p.hole_card_count).fill(null),
    reveal: false,
    description: null, // the showdown's "Two Pair, ..." line
    winner: false,
  };
}

function ordinal(n) {
  const tail = n % 100 >= 11 && n % 100 <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th");
  return `${n}${tail}`;
}

const tableName = (id) => `table ${String(id || "").slice(1)}`;

function tableLine(state) {
  const several = state.table_size < state.max_seats && state.seated_players.length > state.table_size;
  if (!several || !state.viewing_table) return "";
  const left = state.tables.reduce((n, t) => n + t.players.length, 0);
  const place = (state.places || {})[store.playerId];
  if (state.status === "complete") {
    return place ? `You finished ${ordinal(place)} of ${state.seated_players.length}.` : "";
  }
  const here = place
    ? `You finished ${ordinal(place)}. Watching ${tableName(state.viewing_table)}`
    : `You are at ${tableName(state.viewing_table)}`;
  return `${here} · ${state.tables.length} ${state.tables.length === 1 ? "table" : "tables"}, `
    + `${left} of ${state.seated_players.length} players left.`;
}

function showLive(state) {
  const hand = state.hand;
  store.tableLine = tableLine(state);
  felt.boardReveal = false;

  if (!hand) {
    felt.board = [];
    felt.seats = [];
    reveal.feltCleared();
    if (state.status === "complete") {
      const champions = Object.entries(state.places || {})
        .filter(([, place]) => place === 1).map(([pid]) => nameOf(store.names, pid));
      felt.potLine = "Tournament complete.";
      felt.hint = "Tournament complete" + (champions.length === 1 ? `: ${champions[0]} has all the chips.` : ".");
      felt.controls = { kind: "again" };
    } else {
      felt.potLine = felt.hint = "Waiting for the next hand...";
      felt.controls = { kind: "none" };
    }
    return;
  }

  felt.board = hand.community_cards || [];
  felt.seats = hand.players.map((p) => seatFrom(p, hand));
  felt.potLine = hand.is_complete
    ? `Hand complete. Pot: ${hand.pot_total}`
    : `Blinds ${hand.small_blind}/${hand.big_blind} · Pot: ${hand.pot_total}`;
  reveal.liveHandShown({ handNumber: hand.hand_number, table: state.viewing_table, communityCount: felt.board.length });
  showTurn(hand);
}

function showTurn(hand) {
  felt.controls = { kind: "none" };
  // The server deals the next hand in the same request that ends one, so a live hand is not normally complete;
  // the finished hand is the banner's business.
  if (hand.is_complete) {
    felt.hint = "Waiting for the next hand to be dealt...";
    return;
  }

  const me = (hand.players || []).find((p) => p.player_id === store.playerId);
  const toCall = Math.max(0, (hand.current_bet || 0) - (me ? me.bet_this_street : 0));
  const betNote = hand.current_bet
    ? ` Current bet: ${hand.current_bet}${toCall ? ` (${toCall} to call)` : ""}.`
    : "";

  if (hand.current_actor !== store.playerId) {
    felt.hint = (hand.current_actor
      ? `Waiting on ${nameOf(store.names, hand.current_actor)}...`
      : "Waiting...") + betNote;
    return;
  }

  felt.hint = "Your turn." + betNote;
  felt.controls = {
    kind: "turn",
    legal: hand.legal_actions || [],
    toCall,
    situation: `${hand.hand_number} ${felt.board.length} ${hand.current_bet}`,
  };
}

// ---------- hand reveal ----------
// Plays back, on the felt, whatever this client did not watch happen live in a hand that just finished.
// reveal.js decides when, in what order and how fast; these functions draw.

const seatOf = (playerId) => felt.seats.find((s) => s.id === playerId);

function dealTo(seat, cards) {
  seat.cards = cards;
  seat.reveal = true;
}

function dealBoard(cards) {
  felt.board = cards;
  felt.boardReveal = true;
}

const reveal = createReveal({
  loadHands: async (table, limit) =>
    (await api(`/tables/${store.tableId}/hands?limit=${limit}&table=${encodeURIComponent(table)}`)).hands,
  settle: receive,
  view: {
    hasSeats: () => felt.seats.length > 0,
    seatedPlayers: (state) => state.seated_players || [],

    drawSeats(players) {
      felt.board = [];
      felt.seats = players.map((p) => seatFrom(p));
      draw();
    },

    begin(hand) {
      felt.controls = { kind: "skip" };
      felt.hint = "Showing how that hand played out\u2026";
      felt.potLine = `Hand #${hand.hand_number || ""} \u2014 here's how it played out`;

      // The felt still shows the last live moment before the final action: clear who was to act and the bets,
      // and show each stack as it stood once the betting was over, before the pots are paid.
      const stacksBefore = hand.stacks_before_payout || {};
      for (const seat of felt.seats) {
        seat.active = false;
        seat.bet = 0;
        if (seat.stack === undefined) continue; // a redrawn past hand has none to correct
        const before = stacksBefore[seat.id];
        if (before !== undefined) seat.stack = before;
        else if (!hand.stacks_before_payout) seat.stack = undefined; // a history entry: don't show a stale stack
      }
      draw();
    },

    showHoleCards(cardsByPlayer) {
      for (const [pid, cards] of Object.entries(cardsByPlayer)) {
        const seat = seatOf(pid);
        if (seat) dealTo(seat, cards);
      }
      draw();
    },

    showBoard(cards) {
      dealBoard(cards);
      draw();
    },

    showShowdown(hand, winnerIds) {
      dealBoard(hand.community_cards);
      for (const [pid, cards] of Object.entries(hand.revealed_hands || {})) {
        const seat = seatOf(pid);
        if (!seat) continue;
        dealTo(seat, cards);
        seat.description = (hand.hand_descriptions || {})[pid] || "";
        seat.winner = winnerIds.includes(pid);
        seat.wins = seat.wins || seat.winner;
      }
      draw();
    },

    earlierHand(entry) {
      log(`Hand #${entry.hand_number} complete: ${winnersText(entry, store.names) || "no payout"}`);
    },

    error(message) {
      log("Error: " + message);
    },
  },
});

const on = {
  newTable,
  joinTable,
  startTable,
  act,
  rabbitHunt,
  skip: () => reveal.skip(),
  newGame: () => { window.location.href = window.location.pathname; },
};

draw();
