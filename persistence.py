"""
Optional on-disk copy of the demo's games, so a restart does not lose them
(ledger step S16). Standard library only.

Off unless HOLDEM_PLUS_DB names a file; then api.py writes a snapshot after
every change and reads it back at startup. The disk has to outlive the
process for that to help: a host that hands out a fresh disk on every start
keeps nothing.

Two parts:

- encode() / decode(): turns a graph of engine objects into plain JSON and
  back. Objects shared inside one snapshot stay shared (the same PlayerState
  list is held by a Hand, its HandFlow and its BettingRound). Only the classes
  registered here can be built, so loading a file never runs code from it, and
  a snapshot whose fields no longer match the code is refused, not half-loaded.
- Store: SQLite. One row per guest, per game, per finished hand.

The file holds hidden cards (the deck of every hand in progress), so it needs
the same care as the server's memory. Guest tokens are stored only as hashes,
and no client addresses are stored.
"""

from __future__ import annotations

import dataclasses
import json
import os
import random
import sqlite3
import threading
from enum import Enum
from typing import Any, Dict, Iterable, List, Optional, Tuple

import orchestrator
import tournament_balancing as tb
import tournament_structure as ts
from analytics import AnalyticsLog, HandRecord
from betting_state_machine import ActionType, BettingRound, HandFlow, PlayerState, Street
from poker_types import Card, HandCategory
from side_pots import Pot

# Bump when the meaning of stored data changes without a field being added,
# removed or renamed (those are detected by themselves).
FORMAT_VERSION = 1


class SnapshotError(Exception):
    pass


# ---------------------------------------------------------------------------
# Object graph <-> JSON
# ---------------------------------------------------------------------------

_CLASSES: Dict[str, type] = {}
_ENUMS: Dict[str, type] = {}
# Field names a class must have, for classes that are not dataclasses.
_PLAIN_FIELDS: Dict[type, frozenset] = {}
# Attributes never written, and what to put back.
_REBUILT: Dict[str, Any] = {"rng": random.SystemRandom}


def register(*classes: type) -> None:
    for cls in classes:
        _CLASSES[cls.__name__] = cls


register(
    Card, PlayerState, BettingRound, HandFlow, Pot, orchestrator.RunoutStep, orchestrator.HandResult,
    orchestrator.Hand, orchestrator.Tournament, orchestrator._Positions, tb.TournamentState, tb.Table,
    tb.PlayerInfo, ts.BlindClock, ts.BlindLevel, AnalyticsLog, HandRecord,
)
_ENUMS.update({e.__name__: e for e in (Street, ActionType, HandCategory)})
_PLAIN_FIELDS[orchestrator.Hand] = frozenset({
    "rng", "player_states", "button_index", "small_blind", "big_blind", "starting_stacks", "_blinds", "dead_button",
    "deck",
    "burned_cards", "community_cards", "_fourth_street_card", "_fifth_street_card", "_fold_street",
    "rabbit_hunts", "actions_taken", "runout", "result", "flow", "_sb_idx", "_bb_idx",
})


def _fields_of(cls: type) -> frozenset:
    if cls in _PLAIN_FIELDS:
        return _PLAIN_FIELDS[cls]
    return frozenset(f.name for f in dataclasses.fields(cls))


def encode(value: Any) -> Any:
    seen: Dict[int, int] = {}

    def walk(v: Any) -> Any:
        if v is None or isinstance(v, (bool, str)):
            return v
        if isinstance(v, Enum):
            return {"e": type(v).__name__, "n": v.name}
        if isinstance(v, (int, float)):
            return v
        if isinstance(v, Card):  # immutable and very common: written inline
            return {"c": repr(v)}
        if id(v) in seen:
            return {"r": seen[id(v)]}
        ref = seen[id(v)] = len(seen)
        if isinstance(v, list):
            return {"i": ref, "l": [walk(x) for x in v]}
        if isinstance(v, tuple):
            return {"i": ref, "t": [walk(x) for x in v]}
        if isinstance(v, (set, frozenset)):
            return {"i": ref, "s": [walk(x) for x in v]}
        if isinstance(v, dict):
            return {"i": ref, "d": [[walk(k), walk(x)] for k, x in v.items()]}
        name = type(v).__name__
        if _CLASSES.get(name) is not type(v):
            raise SnapshotError(f"Cannot save a {name}")
        if set(vars(v)) != _fields_of(type(v)):
            raise SnapshotError(f"{name} has attributes persistence.py does not know about")
        return {"i": ref, "o": name, "f": {k: walk(x) for k, x in vars(v).items() if k not in _REBUILT}}

    return walk(value)


def decode(data: Any) -> Any:
    made: Dict[int, Any] = {}

    def walk(d: Any) -> Any:
        if not isinstance(d, dict):
            return d
        if "e" in d:
            return _ENUMS[d["e"]][d["n"]]
        if "c" in d:
            return Card.parse(d["c"])
        if "r" in d:
            return made[d["r"]]
        ref = d["i"]
        if "l" in d:
            out = made[ref] = []
            out.extend(walk(x) for x in d["l"])
        elif "t" in d:
            out = made[ref] = tuple(walk(x) for x in d["t"])
        elif "s" in d:
            out = made[ref] = set()
            out.update(walk(x) for x in d["s"])
        elif "d" in d:
            out = made[ref] = {}
            for k, v in d["d"]:
                key = walk(k)
                out[key] = walk(v)
        else:
            cls = _CLASSES.get(d["o"])
            if cls is None:
                raise SnapshotError(f"Unknown class in snapshot: {d['o']!r}")
            stored = d["f"]
            expected = _fields_of(cls)
            if set(stored) != expected - set(_REBUILT):
                raise SnapshotError(f"{d['o']} in the snapshot does not match this version of the code")
            out = made[ref] = object.__new__(cls)  # no __init__: a Hand's would deal a new one
            for name, value in stored.items():
                object.__setattr__(out, name, walk(value))
            for name, build in _REBUILT.items():
                if name in expected:
                    object.__setattr__(out, name, build())
        return out

    try:
        return walk(data)
    except (KeyError, TypeError, ValueError) as exc:
        raise SnapshotError(f"Damaged snapshot: {exc!r}") from exc


# ---------------------------------------------------------------------------
# SQLite
# ---------------------------------------------------------------------------

_SCHEMA = """
CREATE TABLE IF NOT EXISTS guests (player_id TEXT PRIMARY KEY, name TEXT, created REAL, token_hash TEXT);
CREATE TABLE IF NOT EXISTS games (game_id TEXT PRIMARY KEY, version INTEGER, data TEXT);
CREATE TABLE IF NOT EXISTS hands (game_id TEXT, seq INTEGER, data TEXT, PRIMARY KEY (game_id, seq));
CREATE TABLE IF NOT EXISTS records (game_id TEXT, seq INTEGER, data TEXT, PRIMARY KEY (game_id, seq));
"""


def _dumps(value: Any) -> str:
    return json.dumps(encode(value), separators=(",", ":"))


class Store:
    def __init__(self, path: str) -> None:
        self.path = path
        self._lock = threading.Lock()
        # Created readable by the server's user only: it holds hidden cards.
        os.close(os.open(path, os.O_CREAT | os.O_RDWR, 0o600))
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.execute("PRAGMA journal_mode=WAL")
        # Safe against the process dying; a power cut can lose the last writes.
        self._db.execute("PRAGMA synchronous=NORMAL")
        self._db.executescript(_SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def save_guest(self, player_id: str, name: str, created: float, token_hash: str) -> None:
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO guests VALUES (?, ?, ?, ?)", (player_id, name, created, token_hash))

    def delete_guests(self, player_ids: Iterable[str]) -> None:
        with self._lock, self._db:
            self._db.executemany("DELETE FROM guests WHERE player_id = ?", [(p,) for p in player_ids])

    def guests(self) -> List[Tuple[str, str, float, str]]:
        with self._lock:
            return self._db.execute("SELECT player_id, name, created, token_hash FROM guests").fetchall()

    def save_game(
        self,
        game_id: str,
        core: Any,
        hands: Dict[int, Any],
        dropped_hands: Iterable[int],
        records: Dict[int, Any],
    ) -> None:
        """One transaction: a game on disk is always as it was after some whole request."""
        core_text = _dumps(core)
        hand_rows = [(game_id, seq, _dumps(entry)) for seq, entry in hands.items()]
        record_rows = [(game_id, seq, _dumps(record)) for seq, record in records.items()]
        with self._lock, self._db:
            self._db.execute("INSERT OR REPLACE INTO games VALUES (?, ?, ?)", (game_id, FORMAT_VERSION, core_text))
            self._db.executemany("INSERT OR REPLACE INTO hands VALUES (?, ?, ?)", hand_rows)
            self._db.executemany("DELETE FROM hands WHERE game_id = ? AND seq = ?", [(game_id, s) for s in dropped_hands])
            self._db.executemany("INSERT OR REPLACE INTO records VALUES (?, ?, ?)", record_rows)

    def delete_game(self, game_id: str) -> None:
        with self._lock, self._db:
            for table in ("games", "hands", "records"):
                self._db.execute(f"DELETE FROM {table} WHERE game_id = ?", (game_id,))

    def game_ids(self) -> List[str]:
        with self._lock:
            return [row[0] for row in self._db.execute("SELECT game_id FROM games")]

    def load_game(self, game_id: str) -> Tuple[Any, List[Any], List[Any]]:
        """(core, hand entries oldest first, analytics records oldest first). Raises SnapshotError."""
        with self._lock:
            row = self._db.execute("SELECT version, data FROM games WHERE game_id = ?", (game_id,)).fetchone()
            hands = self._db.execute("SELECT data FROM hands WHERE game_id = ? ORDER BY seq", (game_id,)).fetchall()
            records = self._db.execute("SELECT data FROM records WHERE game_id = ? ORDER BY seq", (game_id,)).fetchall()
        if row is None:
            raise SnapshotError("No such game")
        if row[0] != FORMAT_VERSION:
            raise SnapshotError(f"Snapshot format {row[0]}, this code reads {FORMAT_VERSION}")

        def load(text: str) -> Any:
            try:
                return decode(json.loads(text))
            except (ValueError, RecursionError) as exc:
                raise SnapshotError(f"Damaged snapshot: {exc!r}") from exc

        return load(row[1]), [load(h[0]) for h in hands], [load(r[0]) for r in records]


def open_from_env() -> Optional[Store]:
    """The store named by HOLDEM_PLUS_DB, or None (the default: nothing is written)."""
    path = os.environ.get("HOLDEM_PLUS_DB", "").strip()
    return Store(path) if path else None
