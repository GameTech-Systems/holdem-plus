// The seats this browser can take back, so a reload or a new tab does not lose one. No DOM: app.js hands in
// localStorage and sessionStorage.
//
// Two places, because one browser can hold several players (two tabs at one table):
//   local    every seat taken here, newest first. A new tab offers them; nothing is taken without a click.
//   session  the seat this tab is in. A reload takes it straight back.
//
// A seat is { api, tableId, playerId, token, name }. `api` is the server that issued the token, and a seat is only
// ever handed back for that same server: a link with another ?api= must not be sent the token.

export const LOCAL_KEY = "holdemplus.seats";
export const SESSION_KEY = "holdemplus.seat";
export const MAX_SAVED = 10;

const same = (a, b) => a.api === b.api && a.tableId === b.tableId && a.playerId === b.playerId;
const isSeat = (s) => !!s && ["api", "tableId", "playerId", "token"].every((k) => typeof s[k] === "string" && s[k]);

// Storage can be switched off, full or hand-edited: the table must still work, just without remembering.
function read(storage, key) {
  try {
    return JSON.parse(storage.getItem(key));
  } catch (e) {
    return null;
  }
}

function write(storage, key, value) {
  try {
    if (value === null) storage.removeItem(key);
    else storage.setItem(key, JSON.stringify(value));
  } catch (e) { /* nothing to do: the seat is just not remembered */ }
}

export function createSeatMemory({ api, local, session }) {
  const all = () => {
    const seats = read(local, LOCAL_KEY);
    return Array.isArray(seats) ? seats.filter(isSeat) : [];
  };
  const current = () => {
    const seat = read(session, SESSION_KEY);
    return isSeat(seat) && seat.api === api ? seat : null;
  };

  return {
    /** Every saved seat at this server, newest first. */
    saved: () => all().filter((s) => s.api === api),

    /** The seat this tab was in, or null. */
    current,

    /** This tab is in this seat. */
    remember({ tableId, playerId, token, name }) {
      const seat = { api, tableId, playerId, token, name };
      write(session, SESSION_KEY, seat);
      write(local, LOCAL_KEY, [seat, ...all().filter((s) => !same(s, seat))].slice(0, MAX_SAVED));
    },

    /** The seat is gone, or the player does not want it back. */
    forget({ tableId, playerId }) {
      const gone = { api, tableId, playerId };
      write(local, LOCAL_KEY, all().filter((s) => !same(s, gone)));
      const here = current();
      if (here && same(here, gone)) write(session, SESSION_KEY, null);
    },

    /** This tab steps away. The seat stays saved. */
    leave() {
      write(session, SESSION_KEY, null);
    },
  };
}
