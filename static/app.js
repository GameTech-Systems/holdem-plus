// The table client, served at /app/: setup, lobby, table and actions,
// hand history, the scripted demo, games over several tables, and taking a seat back after a reload.
// Preact and htm, vendored as plain ES modules; no build step.
//
// Everything on screen comes from `store`, redrawn after each change. The redraw is synchronous on purpose:
// ./reveal.js asks what is on the felt right after telling the view to draw it.

import { h, render } from "./vendor/preact.js";
import { createReveal } from "./reveal.js";
import { App, cardName, nameOf, winnersText, tableName } from "./views.js";
import { createSeatMemory } from "./seats.js";
import { createDemo } from "./demo.js";
import { betSizes, raiseAction } from "./sizes.js";

const params = new URLSearchParams(window.location.search);
const API_BASE = params.get("api") || window.location.origin;
const HISTORY_PAGE = 50;
const DOUBLE_TAP_MS = 400; // a second press this soon after the first is the same press
const NO_ANSWER_MS = 5000;
const RECONNECT_MS = [1000, 2000, 5000, 15000]; // how long to wait before each new try, then the last one again

// Reading window.localStorage can itself throw, when the browser blocks site data.
function storage(name) {
  try {
    return window[name];
  } catch (e) {
    return null; // seats.js then remembers nothing
  }
}

const memory = createSeatMemory({
  api: API_BASE, local: storage("localStorage"), session: storage("sessionStorage"),
});

const TITLE = document.title;
const clockAhead = new WeakMap(); // each state -> how far the server's clock was ahead of this browser's when it came, in ms

const store = {
  screen: "setup", // "setup", "lobby" or "game"
  resuming: false, // a reload is taking this tab's seat back
  saved: [], // seats this browser can take back (seats.js)
  demo: null, // the scripted demo while it is up
  demoHint: "",
  multi: { players: 12, size: 6 }, // the choices for a game over several tables
  busy: false, // a guest, a table or a seat is being asked for: the buttons for it wait
  gone: false, // the server no longer has this table
  invite: params.get("join") ? { tableId: params.get("join"), players: [] } : null, // this page was opened with an invite link
  setupHint: "",
  lobbyHint: "",
  playerId: null,
  tableId: null,
  maxSeats: null,
  tableSize: null,
  seated: [], // the ids of everyone at the table, in the order they joined
  away: [], // players whose time to act ran out, until they act again
  names: {}, // player id -> the name each guest typed
  lastHand: null, // the finished hand the banner describes
  tableLine: "", // which table of how many, for a game spread over several
  tables: [], // the table switcher's buttons, when there are several
  several: false,
  yourTable: null, // where this player sits; null once knocked out
  watching: null, // another table the player chose to look at
  history: { open: false, count: 0, limit: HISTORY_PAGE, page: HISTORY_PAGE, data: null, error: "", seen: null },
  log: [], // newest first
  felt: {
    seats: [], // see seatFrom()
    board: [],
    boardReveal: false,
    pot: null, // chips in the middle; null shows none
    potLine: "", // the small line under it
    light: [], // the seats the "action on" light is on, or "dealer" while cards are coming
    say: "", // whose turn it is, or what is being shown
    figure: 0, // the amount to call, when there is one, and
    detail: "", // the words after it
    clock: null, // what runs out and when, by this browser's clock: see runClock()
    left: "", // of the time to act, when somebody is waiting for it
    controls: { kind: "none" }, // or "turn", "skip", "again"
  },
};
const felt = store.felt;

// Secret token from POST /guest. The player id is public (every viewer sees it); the token is what proves a
// request comes from this player. Both are kept in the browser's storage, so a reload keeps the seat (seats.js).
let guestToken = null;
let socket = null;
let pollTimer = null;
let retryTimer = null;
let retries = 0; // since the last state that came over a socket
let pressedAt = -Infinity; // when a button that acts on the hand was last pressed
let lastLoggedHand = null;

const root = document.getElementById("app");
root.replaceChildren();

function draw() {
  document.documentElement.dataset.screen = store.screen; // the stylesheet clears the top of the page for a game
  document.title = felt.controls.kind === "turn" ? "Your turn \u2013 Hold'em Plus" : TITLE; // seen from another tab
  render(h(App, { store, on }), root);
}

function log(message) {
  store.log.unshift(message);
  draw();
}

async function api(path, opts = {}, token = guestToken) {
  const resp = await fetch(API_BASE + path, {
    headers: token
      ? { "Content-Type": "application/json", "X-Guest-Token": token }
      : { "Content-Type": "application/json" },
    ...opts,
  });
  const body = await resp.json().catch(() => ({}));
  if (!resp.ok) {
    // A body the server cannot read (422) comes back as a list of problems rather than a sentence.
    const detail = Array.isArray(body.detail) ? body.detail.map((d) => d.msg).join("; ") : body.detail;
    throw Object.assign(new Error(detail || `Request failed: ${path}`), { status: resp.status });
  }
  return body;
}

const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body) });

// ---------- setup and lobby ----------

let guestName = "";

async function takeGuest(name) {
  const guest = await post("/guest", { display_name: name || undefined });
  store.playerId = guest.player_id;
  guestToken = guest.token;
  guestName = guest.display_name;
}

const rememberSeat = () =>
  memory.remember({ tableId: store.tableId, playerId: store.playerId, token: guestToken, name: guestName });

/** One at a time: a second press of the same button, or of another one, while the server is asked does nothing. */
const oneAtATime = (ask) => async (...args) => {
  if (store.busy) return;
  store.busy = true;
  draw();
  try {
    await ask(...args);
  } finally {
    store.busy = false;
    draw();
  }
};

// `several` is { players, size } for a game over several tables; without it, one table of six.
async function newTable(name, several) {
  store.setupHint = "Setting up your table\u2026";
  draw();
  try {
    await takeGuest(name);
    const table = await post("/tables", several
      ? { max_seats: several.players, table_size: several.size, starting_stack: 40 }
      : { max_seats: 6, starting_stack: 40 });
    store.tableId = table.table_id;
    store.maxSeats = table.max_seats;
    store.tableSize = table.table_size;
    await post(`/tables/${store.tableId}/join`, { player_id: store.playerId });
    rememberSeat();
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
    rememberSeat();
    const state = await api(`/tables/${tableId}/state`);
    store.maxSeats = state.max_seats;
    store.tableSize = state.table_size;
    enterLobby();
  } catch (e) {
    store.setupHint = e.message;
    draw();
  }
}

/** A table for one: the server plays the other seat. */
async function practice(name) {
  store.setupHint = "Setting up your table\u2026";
  draw();
  try {
    await takeGuest(name);
    const table = await post("/tables", { max_seats: 2, starting_stack: 40 });
    store.tableId = table.table_id;
    store.maxSeats = table.max_seats;
    store.tableSize = table.table_size;
    const me = { player_id: store.playerId };
    for (const step of ["join", "practice", "start"]) await post(`/tables/${store.tableId}/${step}`, me);
    rememberSeat();
    enterGame();
  } catch (e) {
    store.setupHint = e.message;
    draw();
  }
}

/** The address that opens this page at a table's door, or without one just this page. */
function pageAddress(tableId) {
  const query = new URLSearchParams(params); // keeps ?api=
  query.delete("join");
  if (tableId) query.set("join", tableId);
  const { origin, pathname } = window.location;
  return `${origin}${pathname}${query.size ? `?${query}` : ""}`;
}

async function copyInvite() {
  try {
    await navigator.clipboard.writeText(pageAddress(store.tableId));
    store.lobbyHint = "Link copied. Send it to the people you want to play with.";
  } catch (e) {
    const field = document.getElementById("invite-link");
    field.focus();
    field.select();
    store.lobbyHint = "Copy the link from the box above.";
  }
  draw();
}

function shareInvite() {
  navigator.share({ title: "Hold'em Plus", text: "Join my table", url: pageAddress(store.tableId) }).catch(() => {}); // closed without choosing
}

/** Who is at the table of an invite link, or why it can no longer be joined. */
async function readInvite() {
  const { invite } = store;
  let problem = "";
  try {
    const state = await api(`/tables/${encodeURIComponent(invite.tableId)}/state`);
    invite.players = state.seated_players.map((pid) => state.display_names[pid]);
    if (state.status !== "waiting") problem = "The game you were invited to has already started.";
    else if (invite.players.length >= state.max_seats) problem = "The table you were invited to is full.";
  } catch (e) {
    if (isGone(e)) problem = "The table you were invited to is no longer there.";
  }
  if (store.invite !== invite || store.screen !== "setup" || store.busy) return;
  if (problem) {
    store.invite = null;
    store.setupHint = `${problem} You can start one of your own.`;
  }
  draw();
}

function declineInvite() {
  store.invite = null;
  store.setupHint = "";
  draw();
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

function showSeated(state) {
  store.seated = state.seated_players;
  Object.assign(store.names, state.display_names);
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
    if (isGone(e)) {
      memory.forget({ tableId: store.tableId, playerId: store.playerId });
      store.screen = "setup";
      store.setupHint = `Table ${store.tableId} is no longer there. Start a new one below.`;
      showSavedSeats();
      return;
    }
    setTimeout(refreshLobby, 1500); // the server may be restarting
    return;
  }
  showSeated(state);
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
  setInterval(checkMyTurn, 2000);
  setInterval(() => { if (runClock()) draw(); }, 1000);
  // Back in sight or back online: do not wait for the next try.
  for (const [where, what] of [[document, "visibilitychange"], [window, "online"]]) {
    where.addEventListener(what, () => {
      if (!document.hidden && retryTimer) connectSocket();
    });
  }
}

// ---------- taking a seat back ----------

/** The state as the holder of a saved seat sees it, or null if the server no longer has that seat. Throws if
 *  the server cannot be asked. */
async function readSeat(seat) {
  try {
    const state = await api(
      `/tables/${encodeURIComponent(seat.tableId)}/state?player_id=${encodeURIComponent(seat.playerId)}`,
      {}, seat.token);
    return state.seated_players.includes(seat.playerId) ? state : null;
  } catch (e) {
    if (e.status === 403 || e.status === 404) return null;
    throw e;
  }
}

async function takeBack(seat) {
  demo.stop();
  store.demo = null;
  store.resuming = true;
  store.setupHint = "";
  draw();
  let state;
  try {
    state = await readSeat(seat);
  } catch (e) {
    store.resuming = false;
    store.setupHint = `Could not take your seat back: ${e.message}. Reload to try again.`;
    showSavedSeats();
    return;
  }
  store.resuming = false;
  if (!state) {
    memory.forget(seat);
    store.setupHint = `Table ${seat.tableId} is no longer there.`;
    showSavedSeats();
    return;
  }
  store.tableId = seat.tableId;
  store.playerId = seat.playerId;
  guestToken = seat.token;
  guestName = seat.name;
  store.maxSeats = state.max_seats;
  store.tableSize = state.table_size;
  showSeated(state);
  rememberSeat();
  if (state.status === "waiting") enterLobby();
  else enterGame();
}

// The list on the start page, without seats whose game is over or gone.
async function showSavedSeats() {
  draw();
  const seats = await Promise.all(memory.saved().map(async (seat) => {
    let state;
    try {
      state = await readSeat(seat);
    } catch (e) {
      return seat; // cannot tell: keep it
    }
    if (state && state.status !== "complete") return seat;
    memory.forget(seat);
    return null;
  }));
  store.saved = seats.filter(Boolean);
  draw();
}

function forgetSeat(seat) {
  memory.forget(seat);
  store.saved = store.saved.filter((s) => s !== seat);
  draw();
}

const reload = () => { window.location.href = pageAddress(); };

function leave() {
  memory.leave();
  reload();
}

function newGame() {
  memory.forget({ tableId: store.tableId, playerId: store.playerId }); // that game is over
  reload();
}

// ---------- the server ----------

// "&table=T2" while the player is looking at a table other than their own.
const watchQuery = () => (store.watching ? `&table=${encodeURIComponent(store.watching)}` : "");

const isGone = (error) => error.status === 404; // every address a client asks for names its table

/** The server has no such table: it restarted without a saved copy, or nobody used the table for hours. */
function tableGone() {
  if (store.gone) return;
  store.gone = true;
  stopPolling();
  clearTimeout(retryTimer);
  retryTimer = null;
  if (socket) {
    socket.onmessage = socket.onclose = null;
    socket.close();
  }
  if (reveal.active) reveal.skip(); // ends in receive()
  else showGone();
}

function showGone() {
  felt.light = [];
  felt.left = "";
  for (const seat of felt.seats) seat.active = false;
  says("This table has ended", "The server restarted, or nobody had used it for a while. The chips were play money, so nothing is lost.");
  felt.controls = { kind: "again" };
  draw();
}

function startPolling() {
  if (!pollTimer) pollTimer = setInterval(pollState, 2000);
}

function stopPolling() {
  clearInterval(pollTimer);
  pollTimer = null;
}

function connectSocket() {
  if (socket) {
    socket.onmessage = socket.onclose = null; // replaced on purpose: nothing from it counts any more
    socket.close();
  }
  clearTimeout(retryTimer);
  retryTimer = null;
  const wsBase = API_BASE.replace(/^http/, "ws");
  socket = new WebSocket(`${wsBase}/ws/tables/${store.tableId}`
    + `?player_id=${encodeURIComponent(store.playerId)}&token=${encodeURIComponent(guestToken)}${watchQuery()}`);
  socket.onmessage = (evt) => {
    const msg = JSON.parse(evt.data);
    if (msg.type === "state") {
      retries = 0;
      stopPolling();
      receive(msg);
    } else if (msg.type === "error") {
      if (!retries) log("Error: " + msg.message); // a refused retry says the same each time
      if (felt.controls.sent) pollState(); // the action was refused: draw what is really open
    }
  };
  socket.onclose = () => {
    // Ask every two seconds until a new socket brings a state.
    startPolling();
    pollState();
    retryTimer = setTimeout(connectSocket, RECONNECT_MS[Math.min(retries, RECONNECT_MS.length - 1)]);
    retries++;
  };
}

async function pollState() {
  const asked = store.watching;
  try {
    const state = await api(`/tables/${store.tableId}/state?player_id=${store.playerId}${watchQuery()}`);
    if (asked === store.watching) receive(state);
  } catch (e) {
    if (isGone(e)) tableGone(); // anything else may pass: the server is out of reach for a moment
  }
}

function watch(table) {
  const next = table === store.yourTable ? null : table;
  if (next === store.watching || reveal.active) return;
  store.watching = next;
  // Start the other table from a bare felt: a hand that finished there earlier is not replayed.
  felt.seats = [];
  felt.board = [];
  felt.controls = { kind: "none" };
  felt.pot = null;
  felt.potLine = "";
  felt.clock = null;
  felt.left = "";
  says(`Going to ${tableName(table)}\u2026`);
  reveal.feltCleared();
  draw();
  connectSocket();
}

// While another table is up, the updates say nothing about this player's own: ask, and go back when their
// turn comes.
async function checkMyTurn() {
  if (!store.watching || !store.yourTable) return;
  let mine;
  try {
    mine = await api(`/tables/${store.tableId}/state?player_id=${store.playerId}`);
  } catch (e) {
    return;
  }
  if (store.watching && !reveal.active && mine.hand && mine.hand.current_actor === store.playerId) {
    log("Your turn: back to your table.");
    watch(store.yourTable);
  }
}

/** True if this press is the second half of a double tap: the buttons may be for another decision by now. */
function doubleTap() {
  const now = performance.now();
  const again = now - pressedAt < DOUBLE_TAP_MS;
  pressedAt = now;
  return again;
}

function act(actionType, amount) {
  const { controls } = felt;
  if (doubleTap() || controls.sent) return;
  // `turn` names the decision this answers: the server refuses it for any other.
  const action = { action_type: actionType, amount: amount || 0, turn: controls.turn };
  controls.sent = true; // the buttons wait for the state that follows
  draw();
  if (socket && socket.readyState === WebSocket.OPEN) {
    socket.send(JSON.stringify({ type: "action", ...action }));
    // A connection can be dead without the browser having noticed: with no answer, open another.
    setTimeout(() => { if (felt.controls === controls && !store.gone) connectSocket(); }, NO_ANSWER_MS);
  } else {
    post(`/tables/${store.tableId}/actions`, { player_id: store.playerId, ...action })
      .then(receive) // buttons only show for this player's own table, which is what this answers with
      .catch((e) => {
        if (isGone(e)) return tableGone();
        log("Error: " + e.message);
        controls.sent = false;
        draw();
        return pollState();
      });
  }
}

async function rabbitHunt() {
  if (doubleTap()) return;
  try {
    const result = await post(`/tables/${store.tableId}/rabbit-hunt`, { player_id: store.playerId });
    // The banner shows the card; every later state has it too.
    if (store.lastHand && store.lastHand.rabbit_hunt_eligible) {
      Object.assign(store.lastHand, { rabbit_hunt_eligible: false, rabbit_hunt: { river: result.river[0], cost: result.cost } });
    }
    log(`Rabbit Runner: the river would have been ${cardName(result.river[0])} (you paid ${result.cost})`);
    pollState();
    if (store.history.open) loadHistory();
  } catch (e) {
    log("Error: " + e.message);
  }
}

// ---------- hand history ----------
// Fetched only while the panel is open; the count rides along on every state.

async function loadHistory() {
  const history = store.history;
  try {
    // Asked as this player, whose own Rabbit Runner cards only they are shown.
    history.data = await api(`/tables/${store.tableId}/hands?limit=${history.limit}&player_id=${store.playerId}`);
    history.error = "";
  } catch (e) {
    history.error = e.message || "network error";
  }
  draw();
}

function toggleHistory(open) {
  store.history.open = open;
  if (open) loadHistory();
}

function moreHistory() {
  store.history.limit += HISTORY_PAGE;
  loadHistory();
}

// ---------- the scripted demo ----------
// Read-only against one endpoint: no guest, no table.

const demo = createDemo({
  view: {
    startHand(hand) {
      Object.assign(store.demo, { hand, event: null, shown: [] });
      draw();
    },
    showEvent(event) {
      store.demo.event = event;
      store.demo.shown.push(event);
      draw();
    },
    finishHand(hand) {
      store.demo.past.push(hand);
      draw();
    },
    done() {
      store.demo.done = true;
      draw();
    },
  },
});

let demoScript = null;

async function watchDemo() {
  const mine = store.demo = { hand: null, event: null, shown: [], past: [], done: false };
  store.demoHint = "";
  draw();
  try {
    if (!demoScript) demoScript = (await api("/demo/script")).hands;
  } catch (e) {
    if (store.demo === mine) store.demo = null;
    store.demoHint = "Could not load the demo: " + e.message;
    draw();
    return;
  }
  if (store.demo === mine) demo.play(demoScript); // not if it was closed while loading
}

function exitDemo() {
  demo.stop();
  store.demo = null;
  draw();
}

/** From the end of the demo to a seat. */
function demoToSeat() {
  exitDemo();
  const name = document.getElementById("display-name");
  name.scrollIntoView({ block: "center" });
  name.focus({ preventScroll: true });
}

// ---------- drawing a state ----------

function says(say, detail = "", figure = 0) {
  Object.assign(felt, { say, detail, figure });
}

/** Every state from the server comes through here. */
function receive(state) {
  if (state.display_names) Object.assign(store.names, state.display_names);
  // Once: a state that waits for a replay to end comes through here again, later.
  if (!clockAhead.has(state)) clockAhead.set(state, state.server_time * 1000 - Date.now());
  window.latestReceivedState = state; // read by tools/browser_pass.js and the client tests
  store.history.count = state.hands_completed || 0;
  if (reveal.offer(state)) return; // a replay has the felt; it draws the newest state when it ends
  if (store.gone) {
    showGone();
    return;
  }

  showLastHand(state.last_hand);
  showAway(state.away || []);
  showLive(state);
  draw();
}

function showAway(away) {
  for (const pid of away.filter((id) => !store.away.includes(id))) {
    log(pid === store.playerId ? "You ran out of time to act." : `${nameOf(store.names, pid)} ran out of time to act.`);
  }
  store.away = away;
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
    marks: marksOf(p.player_id, hand),
    folded: !!p.folded,
    away: store.away.includes(p.player_id),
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

/** The dealer button and the blinds, as [short, in full]. Heads-up the button also has the small blind. */
function marksOf(playerId, hand) {
  return [["button", "D", "dealer button"], ["small_blind_player", "SB", "small blind"], ["big_blind_player", "BB", "big blind"]]
    .filter(([field]) => hand[field] === playerId).map(([, short, full]) => [short, full]);
}

function ordinal(n) {
  const tail = n % 100 >= 11 && n % 100 <= 13 ? "th" : ({ 1: "st", 2: "nd", 3: "rd" }[n % 10] || "th");
  return `${n}${tail}`;
}

// Which table of how many, and the switcher, for a game spread over several.
function showTables(state) {
  const place = (state.places || {})[store.playerId];
  store.several = state.table_size < state.max_seats && state.seated_players.length > state.table_size;
  store.yourTable = place ? null : state.your_table || null;

  // The watched table has broken up, or the player has been moved to it: follow their own seat again.
  if (store.watching && (state.viewing_table !== store.watching || store.yourTable === store.watching)) {
    store.watching = null;
    connectSocket();
  }

  const tables = state.tables || [];
  store.tables = tables.length < 2 || state.status === "complete" ? [] : tables.map((t) => ({
    id: t.table,
    players: t.players.length,
    yours: t.table === store.yourTable,
    current: t.table === state.viewing_table,
  }));
  store.tableLine = tableLine(state, place);
}

function tableLine(state, place) {
  if (store.away.includes(store.playerId) && !place) {
    return "You ran out of time, so the server checked or folded for you. Press a button at your next turn to play on.";
  }
  if (!store.several) {
    if (!place) return "";
    if (place === 1) return "You won the game.";
    return `You are out: ${ordinal(place)} of ${state.seated_players.length}.`
      + (state.status === "complete" ? "" : " You can watch the rest of the game here.");
  }
  if (!state.viewing_table) return "";
  const left = state.tables.reduce((n, t) => n + t.players.length, 0);
  if (state.status === "complete") {
    return place ? `You finished ${ordinal(place)} of ${state.seated_players.length}.` : "";
  }
  let here = `You are at ${tableName(state.viewing_table)}`;
  if (place) here = `You finished ${ordinal(place)}. Watching ${tableName(state.viewing_table)}`;
  else if (store.watching) here = `Watching ${tableName(state.viewing_table)}; you are at ${tableName(store.yourTable)}`;
  return `${here} · ${state.tables.length} ${state.tables.length === 1 ? "table" : "tables"}, `
    + `${left} of ${state.seated_players.length} players left.`;
}

function showLive(state) {
  const hand = state.hand;
  showTables(state);
  felt.boardReveal = false;

  // Only here, after any replay, so the history does not give a result away early.
  if (store.history.open && store.history.seen !== state.hands_completed) loadHistory();
  store.history.seen = state.hands_completed;

  if (!hand) {
    felt.board = [];
    felt.seats = [];
    felt.light = [];
    felt.pot = null;
    felt.potLine = "";
    felt.clock = null;
    felt.left = "";
    reveal.feltCleared();
    if (state.status === "complete") {
      const champions = Object.entries(state.places || {})
        .filter(([, place]) => place === 1).map(([pid]) => nameOf(store.names, pid));
      says("Tournament complete", champions.length === 1 ? `${champions[0]} has all the chips.` : "");
      felt.controls = { kind: "again" };
    } else {
      says("Waiting for the next hand\u2026");
      felt.controls = { kind: "none" };
    }
    return;
  }

  felt.board = hand.community_cards || [];
  felt.seats = hand.players.map((p) => seatFrom(p, hand));
  felt.pot = hand.pot_total;
  startClock(state, hand);
  reveal.liveHandShown({ handNumber: hand.hand_number, table: state.viewing_table, communityCount: felt.board.length });
  showTurn(hand);
}

/** Notes when the time to act and this level of blinds run out, and puts what is left of them on screen. */
function startClock(state, hand) {
  const here = (seconds) => (seconds ? seconds * 1000 - clockAhead.get(state) : null);
  const { next_small_blind: small, next_big_blind: big, next_at: at } = state.blinds || {};
  felt.clock = {
    turnEnds: here(hand.turn_ends_at),
    blinds: `Blinds ${hand.small_blind}/${hand.big_blind}`,
    next: small ? `${small}/${big}` : "",
    nextAt: here(at),
  };
  runClock();
}

/** True if a second passing changed anything on screen. */
function runClock() {
  const { clock, left, potLine } = felt;
  if (!clock || store.gone) return false;
  const seconds = (until) => Math.max(0, Math.ceil((until - Date.now()) / 1000));
  if (clock.turnEnds) {
    const s = seconds(clock.turnEnds);
    felt.left = `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  } else {
    felt.left = "";
  }
  felt.potLine = clock.blinds;
  if (clock.next) {
    const s = seconds(clock.nextAt);
    felt.potLine += s === 0 ? ", up next hand" : `, ${clock.next} in ${s > 60 ? `${Math.ceil(s / 60)} min` : `${s} s`}`;
  }
  return felt.left !== left || felt.potLine !== potLine;
}

function showTurn(hand) {
  const before = felt.controls;
  felt.controls = { kind: "none" };
  felt.light = hand.current_actor ? [hand.current_actor] : felt.seats.filter((s) => s.wins).map((s) => s.id);
  // The server deals the next hand in the same request that ends one, so a live hand is not normally complete;
  // the finished hand is the banner's business.
  if (hand.is_complete) {
    says("Waiting for the next hand to be dealt\u2026");
    return;
  }

  const me = (hand.players || []).find((p) => p.player_id === store.playerId);
  const owed = me && !me.folded ? Math.max(0, hand.current_bet - me.bet_this_street) : 0;
  const toCall = me ? Math.min(owed, me.stack) : 0;

  if (hand.current_actor !== store.playerId) {
    const bet = hand.current_bet ? `Current bet ${hand.current_bet}${toCall ? `, ${toCall} to call` : ""}` : "";
    says(hand.current_actor ? `Waiting on ${nameOf(store.names, hand.current_actor)}` : "Waiting\u2026", bet);
    return;
  }

  says("Your turn", toCall ? "to call" : "Nothing to call", toCall);
  const legal = hand.legal_actions || [];
  const situation = `${hand.hand_number} ${felt.board.length} ${hand.current_bet}`;
  const kept = before.kind === "turn" && before.situation === situation; // the same decision, sent again
  felt.controls = {
    kind: "turn",
    turn: hand.turn,
    sent: false,
    legal,
    toCall,
    short: owed >= me.stack, // calling takes every chip
    situation,
    mine: me.bet_this_street,
    kindOfRaise: ["RAISE", "BET"].find((action) => legal.includes(action)),
    verb: hand.current_bet ? "Raise to" : "Bet",
    sizes: betSizes({
      currentBet: hand.current_bet,
      minRaise: hand.min_raise || hand.big_blind,
      pot: hand.pot_total,
      toCall,
      mine: me.bet_this_street,
      stack: me.stack,
    }),
    size: kept ? before.size : "min", // one of sizes, or null when an amount has been typed
    typed: kept ? before.typed : "",
  };
  sizeRaise();
}

/** The raise button for the size chosen. */
function sizeRaise() {
  const turn = felt.controls;
  turn.raise = null;
  if (!turn.kindOfRaise) return;
  const { sizes } = turn;
  const to = Math.min(sizes.all, turn.size ? sizes[turn.size] : parseInt(turn.typed, 10) || 0);
  const ok = to >= sizes.min;
  turn.raise = {
    kind: turn.kindOfRaise,
    least: sizes.min,
    ok,
    to,
    label: !ok ? "At least" : to >= sizes.all ? "All in" : turn.verb,
    amount: ok ? to : sizes.min,
  };
}

function pickSize(size) {
  if (felt.controls.kind !== "turn") return;
  Object.assign(felt.controls, { size, typed: "" });
  sizeRaise();
  draw();
}

function typeAmount(typed) {
  if (felt.controls.kind !== "turn") return;
  Object.assign(felt.controls, { size: typed ? null : "min", typed });
  sizeRaise();
  draw();
}

function raise() {
  const turn = felt.controls;
  if (turn.kind === "turn" && turn.raise && turn.raise.ok) act(...raiseAction(turn.raise.kind, turn.raise.to, turn));
}

// ---------- hand reveal ----------
// Plays back, on the felt, whatever this client did not watch happen live in a hand that just finished.
// reveal.js decides when, in what order and how fast; these functions draw.

/** The end of a hand in words: who won, and with what. */
function wonBy(hand, winnerIds) {
  const [first] = winnerIds;
  if (winnerIds.length !== 1) {
    return [`${winnerIds.map((pid) => nameOf(store.names, pid)).join(" and ")} win`, winnersText(hand, store.names)];
  }
  const won = hand.payouts[first];
  return [first === store.playerId ? `You win ${won}` : `${nameOf(store.names, first)} wins ${won}`,
    (hand.hand_descriptions || {})[first] || ""];
}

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
      felt.light = "dealer";
      felt.clock = null; // the hand going on meanwhile is not on screen
      felt.left = "";
      says("The replay");
      felt.pot = Object.values(hand.payouts || {}).reduce((sum, amount) => sum + amount, 0);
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
      felt.light = "dealer";
      says(Object.values(cardsByPlayer).some((cards) => cards.length > 2) ? "The plus cards" : "All in: cards up");
      draw();
    },

    showBoard(cards) {
      dealBoard(cards);
      felt.light = "dealer";
      says({ 3: "The flop", 4: "The turn", 5: "The river" }[cards.length] || "The board");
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
      felt.light = winnerIds;
      says(...wonBy(hand, winnerIds));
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
  newTable: oneAtATime(newTable),
  joinTable: oneAtATime(joinTable),
  practice: oneAtATime(practice),
  startTable: oneAtATime(startTable),
  declineInvite,
  copyInvite,
  shareInvite: navigator.share ? shareInvite : null,
  inviteLink: () => pageAddress(store.tableId),
  act,
  pickSize,
  typeAmount,
  raise,
  rabbitHunt,
  skip: () => reveal.skip(),
  newGame,
  leave,
  takeBack,
  forgetSeat,
  watch,
  setMulti(choice) {
    Object.assign(store.multi, choice);
    draw();
  },
  watchDemo,
  skipDemoHand: () => demo.skip(),
  exitDemo,
  demoToSeat,
  toggleHistory,
  retryHistory: loadHistory,
  moreHistory,
};

const seat = memory.current();
if (seat && !(store.invite && store.invite.tableId !== seat.tableId)) takeBack(seat);
else {
  showSavedSeats();
  if (store.invite) readInvite();
  if (window.location.hash === "#demo") watchDemo(); // the link on the pages for reading
}
