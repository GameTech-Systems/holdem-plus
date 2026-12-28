"""
Thin REST + WebSocket API layer over the Hold'em Plus orchestrator
(Hand + Tournament) -- this is the "next seam" from the tech plan: it
puts the game engine on the network so a browser client or a bot can
play without importing any Python.

Scope, deliberately, for a fake-money v1 demo:

  - The `table_id` in a URL names one game: a Tournament. By default it
    is a single table. Created with `table_size` smaller than
    `max_seats`, it is spread over several tables ("T1", "T2", ...) that
    are balanced and broken as players bust out. The URLs do not change:
    a seated player is always shown, and acts at, the table they are on,
    and anyone can look at another one with `?table=T2`.
  - State lives in memory. Set HOLDEM_PLUS_DB to a file to also keep a
    copy on disk that is read back after a restart (persistence.py).
    No auth beyond an opaque guest player_id and its token. Fine for a
    public demo; NOT fine for anything with real stakes.
  - Must run as a single process / single worker: state lives in
    module-level dicts, and the file is a backup of them, not a shared
    store. Running more than one worker or machine needs a real one.
  - A dropped WebSocket loses only the live push channel: the player's
    seat, stack and hand are untouched, GET /tables/{id}/state still
    works, and the next action (via REST or a fresh WebSocket) picks up
    wherever the hand actually is.
  - One thing happens without a request: twice a second _keep_time() lets
    the practice opponent act and moves on from a player whose time to act
    has run out ("Keeping time", below).
  - Guest play only, matching the "no login to try it" requirement --
    POST /guest just mints an id, no password/verification of any kind.

Run locally with:  uvicorn api:app --reload
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import random
import re
import secrets
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import demo_limits
import persistence
import practice_opponent
from analytics import (
    AnalyticsLog,
    build_hand_record,
    simulate_holdem_plus_baseline,
    simulate_standard_holdem_baseline,
)
from betting_state_machine import ActionType, BETTING_STREETS, IllegalActionError
from demo_showcase import build_demo_script, serialize_demo_script
from hand_evaluator import describe_hand_rank, evaluate_best_of
from orchestrator import Hand, HandResult, OrchestratorError, RunoutStep, Tournament
from poker_types import Card
from tournament_structure import generate_default_schedule

FIRST_TABLE = "T1"  # the only table of a single-table game
log = logging.getLogger("holdem_plus")

_TOKEN_IN_URL = re.compile(r"([?&]token=)[^&\s\"]+")


class _HideTokens(logging.Filter):
    """A browser cannot set headers on a WebSocket, so its guest token travels in the URL, and uvicorn logs the
    URL of every one it accepts. Blank the token before the line is written."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple):
            record.args = tuple(
                _TOKEN_IN_URL.sub(r"\1hidden", a) if isinstance(a, str) else a for a in record.args
            )
        return True


for _name in ("uvicorn.error", "uvicorn.access"):
    logging.getLogger(_name).addFilter(_HideTokens())

# Per-table cap on retained hand-history entries -- a memory bound for a
# demo table left running a long time, not a meaningful limit in
# practice (500 hands is a lot of play-money poker in one sitting).
# Oldest entries are dropped first; hands_completed keeps counting past
# this regardless, so "hand #612" stays a truthful label even once
# earlier entries have aged out of hand_history itself.
MAX_HAND_HISTORY = 500

_DOCS = demo_limits.docs_enabled()


@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI):
    ticker = asyncio.create_task(_keep_time())
    yield
    ticker.cancel()


app = FastAPI(
    lifespan=_lifespan,
    title="Hold'em Plus Demo API", version="0.1.0",
    docs_url="/docs" if _DOCS else None, redoc_url=None,
    openapi_url="/openapi.json" if _DOCS else None,
)

# Permissive for demo purposes only -- lock this down to the actual
# frontend origin(s) before this touches anything but a local/dev demo.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _rate_limit(request: Request, call_next):
    bucket = demo_limits.bucket_for(request.method, request.url.path)
    if bucket is not None:
        client = demo_limits.client_key(request.headers, request.client.host if request.client else None)
        retry_after = RATE_LIMITER.check(client, bucket)
        if retry_after is not None:
            return JSONResponse(
                {"detail": "Too many requests to the demo. Please wait a moment and try again."},
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
    return await call_next(request)


class _LimitBody:
    """Refuses a request body over MAX_BODY_BYTES before anything parses it,
    whether or not the client said how long it is."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        too_large = JSONResponse({"detail": "Request body is too large"}, status_code=413)
        declared = dict(scope["headers"]).get(b"content-length", b"0")
        if declared.isdigit() and int(declared) > demo_limits.MAX_BODY_BYTES:
            return await too_large(scope, receive, send)
        body, more = bytearray(), True
        while more:
            message = await receive()
            if message["type"] == "http.disconnect":
                return
            body += message.get("body", b"")
            more = message.get("more_body", False)
            if len(body) > demo_limits.MAX_BODY_BYTES:
                return await too_large(scope, receive, send)
        replayed = False

        async def replay():
            nonlocal replayed
            if replayed:
                return await receive()
            replayed = True
            return {"type": "http.request", "body": bytes(body), "more_body": False}

        await self.app(scope, replay, send)


app.add_middleware(_LimitBody)


# Declared last, so it wraps everything above and also marks refusals.
@app.middleware("http")
async def _security_headers(request: Request, call_next):
    response = await call_next(request)
    for name, value in demo_limits.SECURITY_HEADERS.items():
        # The Swagger page (local development only) loads its code from a CDN.
        if name == "Content-Security-Policy" and request.url.path == "/docs":
            continue
        response.headers.setdefault(name, value)
    return response


# ---------------------------------------------------------------------------
# In-memory state
# ---------------------------------------------------------------------------

@dataclass
class HandHistoryEntry:
    """
    One row in a table's persistent hand log.

    This is deliberately a third, different thing from the two other
    "what just happened" concepts already in this file:

      - last_hand_result / last_completed_hand (on TableSession, below)
        only ever describe the single most-recently-finished hand, and
        get overwritten completely the instant the *next* hand finishes.
        That's the exact "the demo works, but the first hand's info goes
        away as soon as the 2nd hand starts" gap this entry answers --
        hand_history keeps every hand, not just the last one.
      - analytics.HandRecord (see analytics.py) is aggregate-only by
        design: no player identities, no actual cards, nothing a person
        could read back as "what happened." It answers "is this game
        fast/exciting on average," not "what happened in hand #12."

    `result` is the engine's own HandResult (payouts, revealed hands,
    community cards, folded players) -- this entry just adds the table-
    log-specific framing (a stable hand_number, the blinds it was played
    at, and a slot for a rabbit-hunt outcome if one gets used) rather
    than duplicating any of HandResult's fields by hand.
    """
    hand_number: int
    small_blind: int
    big_blind: int
    result: HandResult
    # What GET /hands returns for this hand, built once when it is recorded
    # (a finished hand never changes), so reading the log evaluates no cards.
    # The rabbit hunt below is added on each read.
    view: dict = field(default_factory=dict)
    seq: int = 0          # order of completion within the game
    table: str = FIRST_TABLE
    # Every rabbit hunt bought on this hand, one per buyer. Who paid is
    # public; the card is shown only to the player who paid for it
    # (_rabbit_hunts_for).
    rabbit_hunts: List[dict] = field(default_factory=list)


@dataclass
class FinishedHand:
    """
    A finished hand kept alive while it is the latest one for a table or for
    a player: `hand` is the engine's Hand object itself, which /rabbit-hunt
    needs (Tournament.complete_hand() only keeps the result), and
    `hand.result` is what `last_hand` on /state describes.
    """
    hand: Hand
    number: int                      # the hand's label, given when it was dealt
    seq: int                         # order of completion within the game
    table: str
    previous_number: Optional[int]   # the hand finished before it at the same table
    descriptions: Dict[str, str] = field(default_factory=dict)


@dataclass
class OpenTurn:
    turn: str                        # _turn_id of the decision
    ends_at: Optional[float] = None  # when it is made for the player, in time.time() seconds; None: no hurry


@dataclass
class TableSession:
    """One game as the API knows it: a single table, or several (see Tournament)."""
    table_id: str
    max_seats: int                   # players the game holds
    starting_stack: int
    player_ids: List[str] = field(default_factory=list)
    status: str = "waiting"  # waiting | in_progress | complete
    tournament: Optional[Tournament] = None
    connections: Dict[WebSocket, Optional[str]] = field(default_factory=dict)
    watching: Dict[WebSocket, str] = field(default_factory=dict)  # sockets that asked for one table
    sent: Dict[WebSocket, dict] = field(default_factory=dict)     # what each socket was last sent
    owner: str = ""                      # client address that created it (per-visitor table cap)
    votes: Dict[str, bool] = field(default_factory=dict)  # one thumbs vote per seated player
    # The latest finished hand of each table, and of each player who was
    # dealt into one. A player moved to another table still sees (and can
    # rabbit hunt) their own last hand until a newer one finishes there.
    last_by_table: Dict[str, FinishedHand] = field(default_factory=dict)
    last_by_player: Dict[str, FinishedHand] = field(default_factory=dict)
    live_numbers: Dict[str, int] = field(default_factory=dict)    # table -> number of the hand in progress
    hands_dealt: int = 0
    # Wall-clock time.time() the table was started, used to keep the
    # Tournament's blind clock in sync with real elapsed time -- see
    # _sync_tournament_clock() below and HANDOFF.md's "blind clock never
    # advances" finding. None until /start actually runs.
    started_at: Optional[float] = None
    # Per-game instrumentation log (hands/hour, pot-vs-blinds, showdown
    # frequency, hand-strength distribution, player-reported excitement)
    # -- see analytics.py. One HandRecord per finished hand.
    analytics: AnalyticsLog = field(default_factory=AnalyticsLog)
    # Persistent, human-readable hand log -- see HandHistoryEntry above
    # for how this differs from the last-hand records and from analytics.
    # Bounded at MAX_HAND_HISTORY entries (oldest finished dropped first);
    # hands_completed is the true lifetime count.
    hand_history: List[HandHistoryEntry] = field(default_factory=list)
    hands_completed: int = 0
    # Last time anyone read or changed this table (REST or WebSocket);
    # tables idle longer than demo_limits.TABLE_IDLE_SECONDS are removed.
    last_activity: float = field(default_factory=time.time)
    # What has changed in the history since the last write to disk.
    unsaved_hands: set = field(default_factory=set)
    dropped_hands: set = field(default_factory=set)
    saved_records: int = 0
    practice: List[str] = field(default_factory=list)       # seats the server plays (practice_opponent.py)
    # Not saved: "Keeping time" works both out again after a restart.
    turns: Dict[str, "OpenTurn"] = field(default_factory=dict)  # table -> the decision open there
    away: set = field(default_factory=set)                  # players whose time ran out, until they act
    table_size: int = 0              # seats at each table; 0 means max_seats (one table)

    def __post_init__(self) -> None:
        self.table_size = self.table_size or self.max_seats

    def _latest(self) -> Optional[FinishedHand]:
        return max(self.last_by_table.values(), key=lambda f: f.seq, default=None)

    @property
    def last_completed_hand(self) -> Optional[Hand]:
        latest = self._latest()
        return latest.hand if latest else None

    @property
    def last_hand_result(self) -> Optional[HandResult]:
        latest = self._latest()
        return latest.hand.result if latest else None


GUESTS: Dict[str, str] = {}          # player_id -> display_name
GUEST_CREATED: Dict[str, float] = {}  # player_id -> time.time() at creation
# player_id -> SHA-256 of the secret guest token. A player_id is public (every
# viewer sees the seated ids in /state), so it cannot double as the credential:
# the token, returned only to the browser that created the guest, is what
# proves "this request is that player" for hole cards and actions.
GUEST_TOKEN_HASHES: Dict[str, str] = {}
TABLES: Dict[str, TableSession] = {}  # table_id -> TableSession
STARTED_AT = time.time()
RATE_LIMITER = demo_limits.RateLimiter()
STORE: Optional[persistence.Store] = persistence.open_from_env()

# What of a TableSession goes to disk. Connections are live sockets, `owner` is
# a client address, and the history and analytics have rows of their own.
_SAVED_FIELDS = (
    "table_id", "max_seats", "starting_stack", "table_size", "player_ids", "status", "tournament", "votes",
    "last_by_table", "last_by_player", "live_numbers", "hands_dealt", "hands_completed", "practice",
)
persistence.register(HandHistoryEntry, FinishedHand)


def _save(session: "TableSession") -> None:
    """
    Writes a game to disk, if there is a disk to write to. A failed write is
    logged and the game goes on in memory; what was not written is tried
    again after the next change.
    """
    if STORE is None:
        session.unsaved_hands.clear()
        session.dropped_hands.clear()
        return
    core = {name: getattr(session, name) for name in _SAVED_FIELDS}
    core["thumbs"] = (session.analytics.thumbs_up, session.analytics.thumbs_down)
    # The blind clock must not run while the server is down.
    core["played_seconds"] = None if session.started_at is None else time.time() - session.started_at
    records = session.analytics.records
    try:
        STORE.save_game(
            session.table_id,
            core,
            hands={e.seq: e for e in session.hand_history if e.seq in session.unsaved_hands},
            dropped_hands=session.dropped_hands,
            records=dict(enumerate(records[session.saved_records:], session.saved_records)),
        )
    except Exception:
        log.exception("Could not save table %s", session.table_id)
        return
    session.unsaved_hands.clear()
    session.dropped_hands.clear()
    session.saved_records = len(records)


def _delete_table(table_id: str) -> None:
    TABLES.pop(table_id, None)
    if STORE is not None:
        try:
            STORE.delete_game(table_id)
        except Exception:
            log.exception("Could not delete saved table %s", table_id)


def _load_table(table_id: str) -> "TableSession":
    core, entries, records = STORE.load_game(table_id)
    if not isinstance(core, dict) or set(core) != {*_SAVED_FIELDS, "thumbs", "played_seconds"}:
        raise persistence.SnapshotError("The saved table does not match this version of the code")
    thumbs_up, thumbs_down = core.pop("thumbs")
    played = core.pop("played_seconds")
    session = TableSession(**core)
    session.started_at = None if played is None else time.time() - played
    session.hand_history = entries[-MAX_HAND_HISTORY:]
    session.analytics = AnalyticsLog(records=records, thumbs_up=thumbs_up, thumbs_down=thumbs_down)
    session.saved_records = len(records)
    return session


def _restore() -> None:
    """
    Reads every saved guest and game back. A game that cannot be read (written
    by older code, or damaged) is left out and removed; the rest still load.
    Idle timers start again, so nothing expires just for the time spent down.
    """
    if STORE is None:
        return
    for player_id, name, created, token_hash in STORE.guests():
        GUESTS[player_id] = name
        GUEST_CREATED[player_id] = created
        GUEST_TOKEN_HASHES[player_id] = token_hash
    for table_id in STORE.game_ids():
        try:
            TABLES[table_id] = _load_table(table_id)
        except persistence.SnapshotError as exc:
            log.warning("Dropping saved table %s: %s", table_id, exc)
            _delete_table(table_id)




def _cleanup_idle(now: Optional[float] = None) -> None:
    """
    Removes tables nobody has touched for TABLE_IDLE_SECONDS (and that
    have no open WebSocket), then guest ids older than GUEST_IDLE_SECONDS
    that are not seated at any remaining table. Called when a guest or a
    table is created, so the demo needs no background thread.
    """
    now = time.time() if now is None else now
    for tid in [tid for tid, t in TABLES.items()
                if not t.connections and now - t.last_activity > demo_limits.TABLE_IDLE_SECONDS]:
        _delete_table(tid)
    seated = {pid for t in TABLES.values() for pid in t.player_ids}
    expired = [pid for pid, created in GUEST_CREATED.items()
               if pid not in seated and now - created > demo_limits.GUEST_IDLE_SECONDS]
    for pid in expired:
        GUEST_CREATED.pop(pid, None)
        GUESTS.pop(pid, None)
        GUEST_TOKEN_HASHES.pop(pid, None)
    if STORE is not None and expired:
        try:
            STORE.delete_guests(expired)
        except Exception:
            log.exception("Could not delete expired guests")


def _token_from(request) -> Optional[str]:
    """The guest token from the X-Guest-Token header, or the `token` query
    parameter (browsers cannot set headers on a WebSocket)."""
    return request.headers.get("x-guest-token") or request.query_params.get("token")


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8", "surrogateescape")).hexdigest()


def _token_ok(player_id: Optional[str], token: Optional[str]) -> bool:
    expected = GUEST_TOKEN_HASHES.get(player_id or "")
    return bool(expected and token and secrets.compare_digest(expected, _hash_token(token)))


def _require_guest(player_id: str, request: Request) -> None:
    """404 for an unknown guest, 403 when the token does not match."""
    if player_id not in GUESTS:
        raise HTTPException(404, "Unknown player_id -- create a guest session first via POST /guest")
    if not _token_ok(player_id, _token_from(request)):
        raise HTTPException(403, "Missing or wrong guest token for this player_id")

def _require_seated(session: "TableSession", player_id: str, request: Request) -> None:
    _require_guest(player_id, request)
    if player_id not in session.player_ids:
        raise HTTPException(403, "Only a player seated at this table can do that")


# Cached once per process: an empirical standard-Hold'em (best-5-of-7)
# hand-category baseline, computed via this same codebase's evaluator
# (see analytics.simulate_standard_holdem_baseline). Seeded for
# reproducibility across requests within a process; recomputing per
# request would be wasteful (a few thousand hand evaluations) for a
# number that doesn't depend on any table's actual play.
_BASELINE_CACHE: Optional[Dict[str, float]] = None
_PLUS_BASELINE_CACHE: Optional[Dict[str, float]] = None


def _holdem_plus_baseline() -> Dict[str, float]:
    global _PLUS_BASELINE_CACHE
    if _PLUS_BASELINE_CACHE is None:
        _PLUS_BASELINE_CACHE = simulate_holdem_plus_baseline(5000, rng=random.Random(0))
    return _PLUS_BASELINE_CACHE


def _standard_holdem_baseline() -> Dict[str, float]:
    global _BASELINE_CACHE
    if _BASELINE_CACHE is None:
        _BASELINE_CACHE = simulate_standard_holdem_baseline(5000, rng=random.Random(0))
    return _BASELINE_CACHE


# Cached once per process, same reasoning as _BASELINE_CACHE above: the
# showcase script is a fixed, deterministic sequence of scripted hands (see
# demo_showcase.py's module docstring for why it's scripted rather than
# bot-driven), so it never changes between requests and there's no reason
# to rebuild it every call.
_DEMO_SCRIPT_CACHE: Optional[List[dict]] = None


def _demo_script() -> List[dict]:
    global _DEMO_SCRIPT_CACHE
    if _DEMO_SCRIPT_CACHE is None:
        _DEMO_SCRIPT_CACHE = serialize_demo_script(build_demo_script())
    return _DEMO_SCRIPT_CACHE


def _get_table(table_id: str) -> TableSession:
    session = TABLES.get(table_id)
    if session is None:
        raise HTTPException(404, f"No such table: {table_id}")
    session.last_activity = time.time()
    return session


def _current_hand(session: TableSession, table: str = FIRST_TABLE) -> Optional[Hand]:
    if session.tournament is None:
        return None
    return session.tournament.hands_by_table.get(table)


def _table_number(table: str) -> int:
    return int(table[1:])


def _hand_to_act(session: TableSession, player_id: str) -> Optional[Hand]:
    """The hand in progress that this player was dealt into, if any. Nobody is
    moved away from a table in mid-hand, so there is at most one."""
    if session.tournament is None:
        return None
    return next((h for h in session.tournament.hands_by_table.values() if h.has_player(player_id)), None)


def _viewed_table(session: TableSession, viewer: Optional[str], asked: Optional[str]) -> Optional[str]:
    """
    Which table a viewer is shown: the one they asked for if it exists, else
    the one they sit at, else (knocked out) the one they last played at, else
    the first one still going. None before the start.
    """
    t = session.tournament
    if t is None:
        return None
    tables = t.state.tables
    if asked in tables:
        return asked
    seat = t.state.players.get(viewer) if viewer else None
    if seat is not None and seat.table_id in tables:
        return seat.table_id
    own = session.last_by_player.get(viewer) if viewer else None
    if own is not None and own.table in tables:
        return own.table
    return min((tid for tid, table in tables.items() if table.player_count()), key=_table_number, default=None)


def _last_hand_for(session: TableSession, viewer: Optional[str], table: Optional[str]) -> Optional[FinishedHand]:
    """
    The finished hand that `last_hand` describes for this viewer: the newer of
    their own last one and the last one at the table they are looking at. With
    one table that is simply the last hand. It is also the only hand they can
    rabbit hunt on.
    """
    if session.status == "complete":
        return session._latest()
    found = [f for f in (session.last_by_table.get(table), session.last_by_player.get(viewer)) if f is not None]
    return max(found, key=lambda f: f.seq, default=None)


def _sync_tournament_clock(session: TableSession) -> None:
    """
    Advances the tournament's blind clock to match real elapsed
    wall-clock time since the table started.

    `Tournament.elapsed_seconds` (and therefore which BlindLevel a new
    hand deals at) only moves when something calls `advance_clock()` --
    by design, so it's trivial to unit-test and to drive from a
    fast-forwarded simulation instead of a live clock (see
    `tournament_structure.BlindClock`'s own docstring, and
    `example_usage.py`, which does exactly that for its offline demo).
    This API is supposed to be that "live clock" caller for the actual
    running service -- but until this fix, nothing in api.py ever called
    `advance_clock()` at all. That meant every table run through this
    API sat at blind level 1 (1/2) forever, no matter how long it had
    been running or how many hands were played -- the entire escalating-
    blind mechanic the tournament format depends on was silently inert
    in the live demo. See HANDOFF.md for how this was found (every
    module involved -- BlindClock, Tournament.advance_clock -- already
    had passing unit tests; the gap was that nothing in this file
    called the method, not that the method itself was wrong).

    Catching the tournament's clock up to real time right before a new
    hand is dealt (the only moment `elapsed_seconds` is actually read)
    fixes that without needing a background task or thread.
    """
    if session.tournament is None or session.started_at is None:
        return
    real_elapsed = int(time.time() - session.started_at)
    delta = real_elapsed - session.tournament.elapsed_seconds
    if delta > 0:
        session.tournament.advance_clock(delta)


def _record_analytics_for_completed_hand(session: TableSession, hand: Hand, result: HandResult, table: str) -> None:
    """
    Builds and stores a HandRecord for a just-completed hand, right after
    `Tournament.complete_hand()` returns and while `hand` (small_blind/
    big_blind/seat count) and `session.tournament.elapsed_seconds` are
    both still on hand. See analytics.py for what this feeds into.
    """
    assert session.tournament is not None
    record = build_hand_record(
        result,
        small_blind=hand.small_blind,
        big_blind=hand.big_blind,
        elapsed_seconds=session.tournament.elapsed_seconds,
        num_dealt_in=len(hand.player_states),
        table_id=table,
    )
    session.analytics.record_hand(record)


def _record_hand_history_entry(
    session: TableSession, hand: Hand, result: HandResult, number: int, table: str
) -> HandHistoryEntry:
    """Appends one HandHistoryEntry for a just-completed hand (see that class)."""
    session.hands_completed += 1
    entry = HandHistoryEntry(
        hand_number=number,
        small_blind=hand.small_blind,
        big_blind=hand.big_blind,
        result=result,
        seq=session.hands_completed,
        table=table,
    )
    entry.view = _serialize_hand_history_entry(entry)
    session.hand_history.append(entry)
    session.unsaved_hands.add(entry.seq)
    if len(session.hand_history) > MAX_HAND_HISTORY:
        session.dropped_hands.add(session.hand_history.pop(0).seq)
    return entry


def _settle_hand(session: TableSession, table: str) -> None:
    """Books a finished hand: stacks, eliminations and table balancing, then the logs."""
    t = session.tournament
    assert t is not None
    hand = t.hands_by_table[table]
    number = session.live_numbers.pop(table)
    result = t.complete_hand(table)
    t.hand_history.clear()  # the API keeps its own, bounded log
    _record_analytics_for_completed_hand(session, hand, result, table)
    entry = _record_hand_history_entry(session, hand, result, number, table)
    previous = session.last_by_table.get(table)
    finished = FinishedHand(
        hand=hand,
        number=number,
        seq=entry.seq,
        table=table,
        previous_number=previous.number if previous else None,
        descriptions=entry.view["hand_descriptions"],
    )
    session.last_by_table[table] = finished
    for p in hand.player_states:
        session.last_by_player[p.player_id] = finished
    for gone in [tid for tid in session.last_by_table if tid not in t.state.tables]:
        del session.last_by_table[gone]


def _advance_table(session: TableSession) -> None:
    """
    Records every finished hand and deals on every table that can play, until
    each has a decision open or is waiting for players, or the tournament is
    over. A hand can be over as it is dealt (a blind puts a player all in and
    nobody is left to act): no request would ever arrive to settle it, so it
    has to be settled here.
    """
    t = session.tournament
    assert t is not None
    _deal_on(session, t)
    _set_clocks(session)


def _deal_on(session: TableSession, t: Tournament) -> None:
    progressed = True
    while progressed:
        progressed = False
        for table in sorted(t.state.tables, key=_table_number):
            hand = _current_hand(session, table)
            if hand is not None and hand.is_complete:
                _settle_hand(session, table)
                progressed = True
            elif hand is None and not t.is_complete() and t.state.tables[table].player_count() >= 2:
                _sync_tournament_clock(session)
                t.start_hand(table)
                session.hands_dealt += 1
                session.live_numbers[table] = session.hands_dealt
                progressed = True
            if progressed:
                break  # settling can move players and break tables: look again
        if t.is_complete():
            session.status = "complete"
            return


def _rabbit_hunt(session: TableSession, player_id: str) -> Tuple[List[Card], int]:
    """Sells Rabbit Runner on the hand this player sees as `last_hand`."""
    table = _viewed_table(session, player_id, None)
    finished = _last_hand_for(session, player_id, table)
    if finished is None:
        raise OrchestratorError("No hand to rabbit hunt on")
    assert session.tournament is not None
    # Takes the fee from the chips the player has now, which may already be
    # in the next hand.
    river = session.tournament.rabbit_hunt(finished.hand, player_id)
    cost = finished.hand.rabbit_hunts[player_id]
    for entry in session.hand_history:
        if entry.seq == finished.seq:
            entry.rabbit_hunts.append({"player_id": player_id, "river": [str(c) for c in river], "cost": cost})
            session.unsaved_hands.add(entry.seq)
    return river, cost


# ---------------------------------------------------------------------------
# Keeping time: the action clock and the practice opponent
# ---------------------------------------------------------------------------

TURN_SECONDS = 60       # to act, when somebody is waiting for it
AWAY_TURN_SECONDS = 10  # the same for a player who let their last turn run out
PRACTICE_SECONDS = 1.2  # the practice opponent only looks as if it thinks
# After a showdown the next hand is dealt while the players still watch the last one.
SHOWDOWN_SECONDS = 10
PRACTICE_SHOWDOWN_SECONDS = 4
TICK_SECONDS = 0.5
PRACTICE_RNG: random.Random = random.SystemRandom()


def _somebody_waits(session: TableSession, player_id: str) -> bool:
    """
    True if another player is still in the game, connected, and not away. Only
    then is there a hurry: somebody alone with the practice opponent, or left
    alone by everyone else, has all the time they want, and a game everybody
    has left stands still instead of playing itself out.
    """
    players = session.tournament.state.players
    return any(
        viewer != player_id and viewer in players and not players[viewer].eliminated and viewer not in session.away
        for viewer in session.connections.values()
    )


def _set_clocks(session: TableSession, now: Optional[float] = None) -> bool:
    """Gives every open decision its time limit. True if anything a client is shown changed."""
    now = time.time() if now is None else now
    before = {table: (t.turn, t.ends_at) for table, t in session.turns.items()}
    turns: Dict[str, OpenTurn] = {}
    hands = session.tournament.hands_by_table if session.tournament else {}
    for table, hand in hands.items():
        actor = hand.current_actor_id
        if actor is None:
            continue
        open_turn = session.turns.get(table)
        if open_turn is None or open_turn.turn != _turn_id(session, hand):
            open_turn = OpenTurn(_turn_id(session, hand))
        practice = actor in session.practice
        if not practice and not _somebody_waits(session, actor):
            open_turn.ends_at = None
        elif open_turn.ends_at is None:
            last = session.last_by_table.get(table)
            showdown = hand.actions_taken == 0 and last is not None and bool(last.hand.result.revealed_hands)
            if practice:
                limit = PRACTICE_SECONDS + (PRACTICE_SHOWDOWN_SECONDS if showdown else 0)
            else:
                limit = AWAY_TURN_SECONDS if actor in session.away else TURN_SECONDS
                limit += SHOWDOWN_SECONDS if showdown else 0
            open_turn.ends_at = now + limit
        turns[table] = open_turn
    session.turns = turns
    return before != {table: (t.turn, t.ends_at) for table, t in turns.items()}


def _act_for(session: TableSession, hand: Hand) -> None:
    """The practice opponent's decision, or, for a player out of time, a check if that is free and otherwise a fold."""
    actor = hand.current_actor_id
    if actor in session.practice:
        hand.apply_action(actor, *practice_opponent.choose(hand, actor, PRACTICE_RNG))
        return
    session.away.add(actor)
    free = ActionType.CHECK in hand.legal_actions(actor)
    hand.apply_action(actor, ActionType.CHECK if free else ActionType.FOLD)


async def _tick(session: TableSession, now: Optional[float] = None) -> None:
    now = time.time() if now is None else now
    if session.status != "in_progress":
        return
    changed = _set_clocks(session, now)
    due = next((table for table, t in session.turns.items() if t.ends_at is not None and t.ends_at <= now), None)
    if due is not None:
        _act_for(session, _current_hand(session, due))
        _advance_table(session)
        _save(session)
    if changed or due is not None:
        await _broadcast_state(session)


async def _keep_time() -> None:
    while True:
        await asyncio.sleep(TICK_SECONDS)
        for session in list(TABLES.values()):
            try:
                await _tick(session)
            except Exception:  # one game's trouble must not stop the clock of the others
                log.exception("Could not keep time at table %s", session.table_id)


# ---------------------------------------------------------------------------
# Request bodies
# ---------------------------------------------------------------------------

class GuestCreateRequest(BaseModel):
    display_name: Optional[str] = None


# Display names are shown on the felt, so keep them short and single-line.
MAX_DISPLAY_NAME_LENGTH = 24


def _clean_display_name(raw: Optional[str]) -> Optional[str]:
    if raw is None:
        return None
    name = " ".join(raw.split())[:MAX_DISPLAY_NAME_LENGTH].strip()
    return name or None


class CreateTableRequest(BaseModel):
    max_seats: int = 10       # players the game holds
    starting_stack: int = 40  # matches the source spec's Simple Format Option
    table_size: Optional[int] = None  # seats per table; leave out for one table


class JoinTableRequest(BaseModel):
    player_id: str


class ActionRequest(BaseModel):
    player_id: str
    action_type: str  # matches betting_state_machine.ActionType member names
    amount: int = 0
    turn: Optional[str] = None  # hand.turn from /state: the decision this answers


class RabbitHuntRequest(BaseModel):
    player_id: str


class StartRequest(BaseModel):
    player_id: str


class PracticeRequest(BaseModel):
    player_id: str


class FeedbackRequest(BaseModel):
    player_id: str
    thumbs_up: bool


# ---------------------------------------------------------------------------
# State serialization -- redacts hole cards the viewer isn't allowed to see
# ---------------------------------------------------------------------------

def _serialize_runout(runout: List[RunoutStep]) -> List[dict]:
    """
    Serializes Hand.runout / HandResult.runout for both `last_hand` and
    each /tables/{id}/hands entry -- see RunoutStep's own docstring in
    orchestrator.py for what a step represents and exactly which Street
    values ever produce one (orchestrator.RUNOUT_STREETS). Empty for a
    hand that ended by fold before reaching any of those streets -- see
    Hand._record_runout_step's docstring for why that's automatic rather
    than something this layer needs to special-case.

    This is the backend half of POLISH_PLAN.md's Phase 0.5 (0.5a): costs
    nothing for a normally-paced hand (a client watching live already
    saw each of these happen, one state push at a time) but is exactly
    the missing information for a hand that fast-forwarded through some
    or all of them inside a single request -- most commonly an early
    all-in. The frontend piece that actually replays this (0.5c) is not
    built as of this change -- see HANDOFF.md.
    """
    return [
        {
            "street": step.street.name,
            "community_cards": [str(c) for c in step.community_cards],
            "revealed_hole_cards": {
                pid: [str(c) for c in cards]
                for pid, cards in step.revealed_hole_cards.items()
            },
        }
        for step in runout
    ]


def _showdown_hand_descriptions(result: HandResult) -> Dict[str, str]:
    """
    Player-facing hand-strength description for every revealed hand in a
    finished hand's showdown -- e.g. "Two Pair, Jacks and Fours" -- the
    other half of POLISH_PLAN.md's Phase 0.5 (0.5b). Recomputed here from
    HandResult.revealed_hands + community_cards the same way
    analytics.build_hand_record already recomputes each showdown hand's
    HandCategory (see that function's own docstring for why recomputing
    -- a handful of cheap best-5-of-8 comparisons, done once per finished
    hand, nowhere near a hot path -- is preferable to threading full hand
    ranks through HandResult itself). Empty for a hand that ended by fold
    before any showdown, matching revealed_hands being empty in that
    case too -- there's nothing to describe.

    Which revealed hand(s) actually won is deliberately not duplicated
    here as a separate flag: the same information is already in
    `payouts` (a pid with payouts.get(pid, 0) > 0 won at least one pot),
    which every caller of this already has sitting right next to it.
    """
    return {
        pid: describe_hand_rank(evaluate_best_of(list(hole_cards) + list(result.community_cards)))
        for pid, hole_cards in result.revealed_hands.items()
    }


def _serialize_hand_result(finished: FinishedHand, viewer_player_id: Optional[str]) -> dict:
    """Serializes a *finished* hand's outcome for the 'last_hand' field --
    same card-stringification convention as the live 'hand' payload
    below, but there's no viewer-based redaction to do here: every card
    in revealed_hands already went to showdown and is public, and a
    folded player's hole cards were never added to revealed_hands in the
    first place (see orchestrator.Hand._finalize).

    `finished.hand` is the actual Hand object, used to say whether this
    viewer may still rabbit hunt it.

    `hand_number` lets the client label which hand this is, e.g. "Hand #6
    (previous)": this payload, and any rabbit-hunt offer on it, stays
    visible for the whole of the next hand, by design. `table` and
    `previous_hand_number` tell a client following one table of several
    whether it missed a hand (numbers there are not consecutive).

    `hand_descriptions` and `runout` are the two POLISH_PLAN.md Phase 0.5
    additions -- see _showdown_hand_descriptions and _serialize_runout.
    """
    hand = finished.hand
    result = hand.result
    bought = hand.rabbit_hunts.get(viewer_player_id) if viewer_player_id is not None else None
    rabbit_hunt_eligible = (
        viewer_player_id is not None
        and hand.is_eligible_for_rabbit_hunt(viewer_player_id)
        and viewer_player_id not in hand.rabbit_hunts
    )
    return {
        "hand_number": finished.number,
        "previous_hand_number": finished.previous_number,
        "table": finished.table,
        "is_complete": True,
        "payouts": dict(result.payouts),
        "community_cards": [str(c) for c in result.community_cards],
        "revealed_hands": {
            pid: [str(c) for c in cards] for pid, cards in result.revealed_hands.items()
        },
        "hand_descriptions": finished.descriptions,
        "folded_players": list(result.folded_players),
        "rabbit_hunt_eligible": rabbit_hunt_eligible,
        # What Rabbit Runner costs on this hand, and what this viewer bought.
        "rabbit_hunt_cost": hand.small_blind,
        "rabbit_hunt": None if bought is None else {"river": str(hand.river_card), "cost": bought},
        "runout": _serialize_runout(result.runout),
        # Each stack once the betting is over and before any pot is paid
        # (uncalled bets already returned). The client shows these during
        # the all-in reveal so nobody's stack looks as if they never called.
        "stacks_before_payout": {
            pid: stack - result.payouts.get(pid, 0) + hand.rabbit_hunts.get(pid, 0)
            for pid, stack in result.final_stacks.items()
        },
    }


def _serialize_pots(result: HandResult) -> List[dict]:
    """
    Each pot with its size, who could win it and who did. Winners are
    worked out the same way side_pots.award_pots does (best hand among the
    eligible players, ties split), from the hands revealed at showdown. A
    pot with a single eligible player (everyone else folded) goes to them.
    """
    ranks = {
        pid: evaluate_best_of(list(cards) + list(result.community_cards))
        for pid, cards in result.revealed_hands.items()
    }
    out = []
    for pot in result.pots:
        eligible = list(pot.eligible_player_ids)
        ranked = [pid for pid in eligible if pid in ranks]
        if ranked:
            best = max(ranks[pid] for pid in ranked)
            winners = [pid for pid in ranked if ranks[pid] == best]
        else:
            winners = eligible[:1]
        out.append({"amount": pot.amount, "eligible": eligible, "winners": winners})
    return out


def _serialize_hand_history_entry(entry: HandHistoryEntry) -> dict:
    """
    Same card-stringification convention as _serialize_hand_result above,
    and for the same reason there's no viewer-based redaction to apply:
    every card in result.revealed_hands already went to a real showdown
    and is public, and a folded player's hole cards were never added to
    revealed_hands in the first place (orchestrator.Hand._finalize).
    Unlike _serialize_hand_result, there's no rabbit_hunt_eligible flag
    to compute here -- rabbit hunt is only ever available on the single
    most-recently-finished hand (last_completed_hand), never retroactively
    from the history log, so that question doesn't apply to entries here
    at all. Those that were bought while this hand still was the most
    recent one are added on each read (_rabbit_hunts_for).

    `hand_descriptions` and `runout` are the two POLISH_PLAN.md Phase 0.5
    additions, computed the same way as on _serialize_hand_result above.
    """
    result = entry.result
    return {
        "hand_number": entry.hand_number,
        "table": entry.table,
        "small_blind": entry.small_blind,
        "big_blind": entry.big_blind,
        "payouts": dict(result.payouts),
        "community_cards": [str(c) for c in result.community_cards],
        "revealed_hands": {
            pid: [str(c) for c in cards] for pid, cards in result.revealed_hands.items()
        },
        "hand_descriptions": _showdown_hand_descriptions(result),
        "folded_players": list(result.folded_players),
        "runout": _serialize_runout(result.runout),
        "pots": _serialize_pots(result),
    }


def _rabbit_hunts_for(entry: HandHistoryEntry, viewer: Optional[str]) -> List[dict]:
    """Who bought the river of this hand. The card itself only for its buyer."""
    return [h if h["player_id"] == viewer else {**h, "river": None} for h in entry.rabbit_hunts]


def _turn_id(session: TableSession, hand: Hand) -> Optional[str]:
    """Names the decision now open: "12-3" is hand 12 after three decisions. An
    action sent with an older one was meant for something else."""
    for table, live in session.tournament.hands_by_table.items():
        if live is hand:
            return f"{session.live_numbers.get(table)}-{hand.actions_taken}"
    return None


def _check_turn(session: TableSession, hand: Hand, turn) -> None:
    if turn is not None and turn != _turn_id(session, hand):
        raise OrchestratorError("The hand had moved on before that button was pressed, so nothing was done")


def _places(session: TableSession) -> Dict[str, int]:
    """player_id -> finishing place, for everyone who is out (and the winner)."""
    t = session.tournament
    if t is None:
        return {}
    places = {pid: p.finish_position for pid, p in t.state.players.items() if p.eliminated}
    if t.is_complete():
        places.update({pid: 1 for pid in t.state.active_player_ids()})
    return places


def _serialize_blinds(session: TableSession, hand: Hand) -> dict:
    """The level this hand is played at, and what comes next and when. A new level starts with the next hand dealt."""
    schedule = session.tournament.blind_clock.schedule
    at = next(i for i, level in enumerate(schedule) if level.big_blind == hand.big_blind)
    after = schedule[at + 1] if at + 1 < len(schedule) else None
    played = sum(level.duration_seconds for level in schedule[:at + 1])
    return {
        "level": schedule[at].level_number,
        "next_small_blind": after.small_blind if after else None,
        "next_big_blind": after.big_blind if after else None,
        "next_at": session.started_at + played if after else None,
    }


def _now_with(state: dict) -> dict:
    """A state as it is sent. The time is added last: it is not a change worth sending a state for."""
    return {"server_time": time.time(), **state}


def _serialize_state(
    session: TableSession, viewer_player_id: Optional[str], asked_table: Optional[str] = None
) -> dict:
    table = _viewed_table(session, viewer_player_id, asked_table)
    last = _last_hand_for(session, viewer_player_id, table)
    t = session.tournament
    seat = t.state.players.get(viewer_player_id) if t is not None and viewer_player_id else None
    payload: dict = {
        "table_id": session.table_id,
        "status": session.status,
        "max_seats": session.max_seats,
        "table_size": session.table_size,
        # The table this payload's `hand` and `stacks` view is about, the one
        # the viewer sits at, and every table with who is at it.
        "viewing_table": table,
        "your_table": seat.table_id if seat is not None else None,
        "tables": [] if t is None else [
            {
                "table": tid,
                "players": [pid for _, pid in sorted(t.state.tables[tid].occupied_seats().items())],
                "hand_in_progress": tid in t.hands_by_table,
            }
            for tid in sorted(t.state.tables, key=_table_number)
            if t.state.tables[tid].player_count()
        ],
        "places": _places(session),
        "seated_players": list(session.player_ids),
        # player_id -> the name the guest typed, so the client can label
        # seats, turn hints, the last-hand banner and hand history with
        # names instead of raw ids. Public at a real table too.
        "display_names": {pid: GUESTS.get(pid, pid[:6]) for pid in session.player_ids},
        # Cheap to include unconditionally (an int) so the client can show
        # a "Hand History (N)" label without a separate round trip just
        # to learn N -- the full log itself is still a separate fetch
        # (GET /tables/{id}/hands), since it can grow arbitrarily long.
        "hands_completed": session.hands_completed,
        # Players whose time ran out and who have not acted since.
        "away": sorted(session.away),
        "last_hand": _serialize_hand_result(last, viewer_player_id) if last else None,
    }

    if t is None:
        return payload

    payload["stacks"] = dict(t.stacks)
    hand = _current_hand(session, table)
    if hand is None:
        payload["hand"] = None
        return payload

    players_view = []
    for p in hand.player_states:
        is_viewer = viewer_player_id is not None and p.player_id == viewer_player_id
        revealed_at_showdown = hand.is_complete and p.player_id in hand.result.revealed_hands
        show_cards = is_viewer or revealed_at_showdown
        players_view.append({
            "player_id": p.player_id,
            "stack": p.stack,
            "folded": p.folded,
            "all_in": p.all_in,
            "hole_card_count": len(p.hole_cards),
            "hole_cards": [str(c) for c in p.hole_cards] if show_cards else None,
            # How much this player has put in on the CURRENT street --
            # public information at a real table (chips are visibly in
            # front of each player), so it's shown to every viewer, not
            # just the player themselves. Previously omitted entirely:
            # an opponent facing a bet only ever saw CALL/RAISE/FOLD
            # buttons with no indication of what they'd actually be
            # calling, which is only usable if you already know the size
            # from having watched the whole street play out live.
            "bet_this_street": p.committed_this_street,
        })

    payload["blinds"] = _serialize_blinds(session, hand)

    legal_actions: List[str] = []
    if viewer_player_id and not hand.is_complete and viewer_player_id == hand.current_actor_id:
        legal_actions = [a.name for a in hand.legal_actions(viewer_player_id)]

    # current_bet mirrors the same street/round gating Hand.current_actor_id
    # already uses -- 0 once the hand is complete or between streets,
    # otherwise the amount every player on this street needs to match.
    # min_raise is the least a bet or raise may add to it, so that a client
    # can offer the smallest legal raise instead of leaving it to be guessed.
    round_ = hand.flow.current_round
    if hand.flow.street not in BETTING_STREETS:
        round_ = None
    current_bet = round_.current_bet if round_ is not None else 0
    min_raise = round_.min_raise if round_ is not None else 0
    # Running total of everything committed to the pot so far this hand
    # (every street, not just the current one) -- the number a player
    # actually wants to see next to "current bet," since "what do I need
    # to call" and "what am I playing for" are different questions.
    pot_total = sum(p.committed_total for p in hand.player_states)

    payload["hand"] = {
        "hand_number": session.live_numbers.get(table),
        "small_blind": hand.small_blind,
        "big_blind": hand.big_blind,
        # Player ids. The button or the small blind is null when it is dead
        # (docs/RULES.md, "Dead button").
        "button": hand.button_id,
        "small_blind_player": hand.small_blind_id,
        "big_blind_player": hand.big_blind_id,
        "community_cards": [str(c) for c in hand.community_cards],
        "players": players_view,
        "current_actor": hand.current_actor_id,
        # Send it back with an action, so that one meant for this decision
        # cannot be taken for the next.
        "turn": _turn_id(session, hand),
        # When the server acts for them, in seconds since 1970 by its own
        # clock (`server_time`); null while nobody is kept waiting, and for
        # the practice opponent, who is never late.
        "turn_ends_at": session.turns[table].ends_at
        if table in session.turns and hand.current_actor_id not in session.practice else None,
        "legal_actions": legal_actions,
        "is_complete": hand.is_complete,
        "payouts": hand.result.payouts if hand.is_complete else None,
        "current_bet": current_bet,
        "min_raise": min_raise,
        "pot_total": pot_total,
    }
    return payload


# ---------------------------------------------------------------------------
# REST endpoints
# ---------------------------------------------------------------------------

@app.get("/health")
def health() -> dict:
    return {
        "status": "ok",
        "uptime_seconds": int(time.time() - STARTED_AT),
        "open_tables": len(TABLES),
        "max_open_tables": demo_limits.MAX_OPEN_TABLES,
        "persistence": STORE is not None,
    }


# Everything that changes a game, or reads across its tables, is `async def`:
# it then runs on the one event loop, so no request sees another half done.


@app.post("/guest")
async def create_guest(payload: GuestCreateRequest) -> dict:
    _cleanup_idle()
    token = secrets.token_urlsafe(24)
    player_id = _add_guest(_clean_display_name(payload.display_name), _hash_token(token))
    # The token is shown once, here; send it back as X-Guest-Token (or
    # ?token= on the WebSocket) with every request made as this player.
    return {"player_id": player_id, "display_name": GUESTS[player_id], "token": token}


def _add_guest(name: Optional[str], token_hash: str) -> str:
    if len(GUESTS) >= demo_limits.MAX_GUESTS:
        raise HTTPException(503, "The demo has too many guests right now. Please try again later.")
    player_id = uuid.uuid4().hex[:12]
    GUESTS[player_id] = name or f"Guest-{player_id[:4]}"
    GUEST_CREATED[player_id] = time.time()
    GUEST_TOKEN_HASHES[player_id] = token_hash
    if STORE is not None:
        try:
            STORE.save_guest(player_id, GUESTS[player_id], GUEST_CREATED[player_id], token_hash)
        except Exception:
            log.exception("Could not save a guest")
    return player_id


def _client_of(request) -> str:
    return demo_limits.client_key(request.headers, request.client.host if request.client else None)


def _make_room_for(client: str) -> None:
    """Keeps one visitor from holding every table: at their cap, their least
    recently used table with nobody connected makes way for the new one."""
    mine = sorted((t for t in TABLES.values() if t.owner == client), key=lambda t: t.last_activity)
    idle = [t for t in mine if not t.connections]
    for _ in range(len(mine) - demo_limits.MAX_TABLES_PER_CLIENT + 1):
        if not idle:
            raise HTTPException(429, "You have as many tables open as the demo allows. Close one and try again.")
        _delete_table(idle.pop(0).table_id)


@app.post("/tables")
async def create_table(payload: CreateTableRequest, request: Request) -> dict:
    if payload.max_seats < 2:
        raise HTTPException(400, "max_seats must be at least 2")
    size = payload.table_size
    if size is None:
        if payload.max_seats > demo_limits.MAX_SEATS:
            raise HTTPException(
                400, f"max_seats can be at most {demo_limits.MAX_SEATS} at one table; set table_size for several"
            )
        size = payload.max_seats
    elif not 2 <= size <= demo_limits.MAX_SEATS:
        raise HTTPException(400, f"table_size must be between 2 and {demo_limits.MAX_SEATS}")
    elif payload.max_seats > demo_limits.MAX_PLAYERS:
        raise HTTPException(400, f"max_seats can be at most {demo_limits.MAX_PLAYERS}")
    elif size < payload.max_seats and size < demo_limits.MIN_MULTI_TABLE_SIZE:
        raise HTTPException(400, f"table_size must be at least {demo_limits.MIN_MULTI_TABLE_SIZE} for several tables")
    if not demo_limits.MIN_STARTING_STACK <= payload.starting_stack <= demo_limits.MAX_STARTING_STACK:
        raise HTTPException(
            400,
            f"starting_stack must be between {demo_limits.MIN_STARTING_STACK} and {demo_limits.MAX_STARTING_STACK}",
        )
    _cleanup_idle()
    client = _client_of(request)
    if RATE_LIMITER.enabled:  # off for local test runs, like the other limits
        _make_room_for(client)
    if len(TABLES) >= demo_limits.MAX_OPEN_TABLES:
        raise HTTPException(503, "The demo has as many tables open as it can hold. Please try again later.")
    table_id = uuid.uuid4().hex[:8]
    TABLES[table_id] = TableSession(
        table_id=table_id,
        max_seats=payload.max_seats,
        starting_stack=payload.starting_stack,
        table_size=size,
        owner=client,
    )
    _save(TABLES[table_id])
    return {
        "table_id": table_id, "max_seats": payload.max_seats, "starting_stack": payload.starting_stack,
        "table_size": size,
    }


@app.post("/tables/{table_id}/join")
async def join_table(table_id: str, payload: JoinTableRequest, request: Request) -> dict:
    session = _get_table(table_id)
    _require_guest(payload.player_id, request)
    if session.status != "waiting":
        raise HTTPException(400, "Table is no longer accepting new players")
    if payload.player_id in session.player_ids:
        raise HTTPException(400, "Already joined this table")
    if len(session.player_ids) >= session.max_seats:
        raise HTTPException(400, "Table is full")

    session.player_ids.append(payload.player_id)
    _save(session)
    return {"table_id": table_id, "seated_players": len(session.player_ids), "max_seats": session.max_seats}


@app.post("/tables/{table_id}/practice")
async def add_practice_opponent(table_id: str, payload: PracticeRequest, request: Request) -> dict:
    """Seats an opponent the server plays, for somebody who is alone. One to a game."""
    session = _get_table(table_id)
    _require_seated(session, payload.player_id, request)
    if session.status != "waiting":
        raise HTTPException(400, "The game has already started")
    if session.practice:
        raise HTTPException(400, "The practice opponent is already at this table")
    if len(session.player_ids) >= session.max_seats:
        raise HTTPException(400, "Table is full")
    # A guest without a token, so no request can be made as this player.
    player_id = _add_guest(practice_opponent.NAME, "")
    session.player_ids.append(player_id)
    session.practice.append(player_id)
    _save(session)
    return {"table_id": table_id, "player_id": player_id, "seated_players": len(session.player_ids)}


@app.post("/tables/{table_id}/start")
async def start_table(table_id: str, payload: StartRequest, request: Request) -> dict:
    session = _get_table(table_id)
    _require_seated(session, payload.player_id, request)
    if session.status != "waiting":
        raise HTTPException(400, f"Table is already {session.status}")
    if len(session.player_ids) < 2:
        raise HTTPException(400, "Need at least 2 seated players to start")

    session.tournament = Tournament.create(
        player_ids=list(session.player_ids),
        starting_stack=session.starting_stack,
        max_table_size=session.table_size,
        blind_schedule=generate_default_schedule(),
    )
    session.started_at = time.time()
    session.status = "in_progress"
    _advance_table(session)
    _save(session)
    await _broadcast_state(session)
    return {"table_id": table_id, "status": session.status}


@app.get("/tables/{table_id}/state")
async def get_state(
    table_id: str, request: Request, player_id: Optional[str] = None, table: Optional[str] = None
) -> dict:
    session = _get_table(table_id)
    if player_id is not None and not _token_ok(player_id, _token_from(request)):
        raise HTTPException(403, "Missing or wrong guest token for this player_id")
    return _now_with(_serialize_state(session, player_id, table))


@app.get("/tables/{table_id}/hands")
async def get_hand_history(
    table_id: str, request: Request, limit: int = 50, table: Optional[str] = None, player_id: Optional[str] = None
) -> dict:
    """
    The persistent per-hand log -- every hand played in this game (up to
    MAX_HAND_HISTORY, oldest dropped first), most recently finished first,
    narrowed to one table with `table=T2`, each with
    the board, payouts, any revealed hands, and any rabbit-hunt outcome.
    See HandHistoryEntry's docstring for how this differs from
    `last_hand` on /state (which only ever describes the single most-
    recent hand and disappears the moment the next one finishes -- this
    endpoint is the fix for that) and from /analytics (aggregate numbers
    only, no player identities or cards).

    Every card here already went to a real public showdown (see
    _serialize_hand_history_entry's docstring), with one exception: the
    river of a rabbit hunt, which is given only to the player who paid
    for it, asking with their `player_id` and token.
    """
    session = _get_table(table_id)
    if player_id is not None and not _token_ok(player_id, _token_from(request)):
        raise HTTPException(403, "Missing or wrong guest token for this player_id")
    if limit <= 0:
        raise HTTPException(400, "limit must be positive")
    entries = session.hand_history
    if table is not None:
        entries = [e for e in entries if e.table == table]
    recent = entries[-limit:]
    return {
        "hands": [{**e.view, "rabbit_hunts": _rabbit_hunts_for(e, player_id)} for e in reversed(recent)],
        "total_hands_played": session.hands_completed,
        # How many entries are kept (at most MAX_HAND_HISTORY), so a client
        # knows whether asking for a bigger `limit` can return anything more.
        "hands_retained": len(entries),
    }


@app.post("/tables/{table_id}/actions")
async def apply_action(table_id: str, payload: ActionRequest, request: Request) -> dict:
    session = _get_table(table_id)
    _require_guest(payload.player_id, request)
    hand = _hand_to_act(session, payload.player_id)
    if hand is None and payload.player_id in session.player_ids:
        raise HTTPException(400, "No betting decision is currently open for you")
    if hand is None:
        hand = _current_hand(session)  # not seated: let the engine refuse them
    if hand is None or hand.is_complete:
        raise HTTPException(400, "No betting decision is currently open at this table")

    try:
        action_type = ActionType[payload.action_type]
    except KeyError:
        raise HTTPException(400, f"Unknown action_type: {payload.action_type!r}")

    try:
        _check_turn(session, hand, payload.turn)
        hand.apply_action(payload.player_id, action_type, payload.amount)
    except (OrchestratorError, IllegalActionError, KeyError) as exc:
        raise HTTPException(400, str(exc))
    session.away.discard(payload.player_id)

    _advance_table(session)
    _save(session)

    await _broadcast_state(session)
    return _now_with(_serialize_state(session, payload.player_id))


@app.post("/tables/{table_id}/rabbit-hunt")
async def rabbit_hunt(table_id: str, payload: RabbitHuntRequest, request: Request) -> dict:
    session = _get_table(table_id)
    _require_guest(payload.player_id, request)
    # Deliberately not the hand in progress: a rabbit hunt is always about a
    # finished hand, and the next one is dealt in the same request.
    try:
        river, cost = _rabbit_hunt(session, payload.player_id)
    except OrchestratorError as exc:
        raise HTTPException(400, str(exc))
    _save(session)

    await _broadcast_state(session)
    return {"river": [str(c) for c in river], "cost": cost}


@app.get("/tables/{table_id}/analytics")
def get_analytics(table_id: str) -> dict:
    """
    Read-only instrumentation summary for this table -- see
    analytics.py's module docstring for what each field means and why
    it's the specific set of numbers the tech plan's hypothesis-testing
    calls for. `standard_holdem_baseline` is a process-wide (not
    per-table) empirical reference distribution for comparison, cached
    lazily on first call to any table's analytics endpoint.
    """
    session = _get_table(table_id)
    summary = session.analytics.summary()
    summary["standard_holdem_baseline"] = _standard_holdem_baseline()
    summary["holdem_plus_baseline"] = _holdem_plus_baseline()
    summary["showdown_hands_recorded"] = sum(len(r.showdown_categories) for r in session.analytics.records)
    return summary


@app.post("/tables/{table_id}/feedback")
async def submit_feedback(table_id: str, payload: FeedbackRequest, request: Request) -> dict:
    """
    Records a lightweight player-reported excitement signal (thumbs
    up/down) for this table -- the "simple player-reported excitement"
    bullet from the tech plan's instrumentation list. Deliberately not
    tied to a specific hand: a person forms an opinion about the table
    over a session, not necessarily about the exact hand that just
    finished, so this is a per-table tally rather than a per-hand one.
    """
    session = _get_table(table_id)
    _require_seated(session, payload.player_id, request)
    # One vote per seated player: voting again changes it.
    session.analytics.record_feedback(payload.thumbs_up, replaces=session.votes.get(payload.player_id))
    session.votes[payload.player_id] = payload.thumbs_up
    _save(session)
    return {"thumbs_up": session.analytics.thumbs_up, "thumbs_down": session.analytics.thumbs_down}


@app.get("/demo/script")
def get_demo_script() -> dict:
    """
    A fully precomputed, deterministic script of a couple of showcase
    hands for the public demo landing page -- creates no table, no
    guest, and no Tournament, and never touches TABLES/GUESTS. See
    demo_showcase.py's module docstring for why this is scripted rather
    than bot-driven: Rabbit Runner in particular only ever shows up
    after a turn/river fold, which the reference bot policy
    (orchestrator.default_bot_action) essentially never does on its
    own, so an organically-played or bot-filled table can go a very
    long time without ever surfacing it.
    """
    return {"hands": _demo_script()}


# ---------------------------------------------------------------------------
# WebSocket: live push channel, same state shape as GET /state
# ---------------------------------------------------------------------------

@app.websocket("/ws/tables/{table_id}")
async def table_websocket(
    websocket: WebSocket, table_id: str, player_id: Optional[str] = None, table: Optional[str] = None
) -> None:
    await websocket.accept()
    session = TABLES.get(table_id)
    if session is None:
        await websocket.send_json({"type": "error", "message": f"No such table: {table_id}"})
        await websocket.close()
        return

    if player_id is not None and not _token_ok(player_id, _token_from(websocket)):
        await websocket.send_json({"type": "error", "message": "Missing or wrong guest token for this player_id"})
        await websocket.close(code=4403)
        return
    if not _has_socket_room(session, player_id):
        await websocket.send_json({"type": "error", "message": "This table has as many viewers as it can hold."})
        await websocket.close(code=4429)
        return

    session.connections[websocket] = player_id
    if table is not None:
        session.watching[websocket] = table
    session.last_activity = time.time()
    # Somebody who connects may be who the others' clocks were waiting for.
    clocks_changed = _set_clocks(session)
    state = _serialize_state(session, player_id, table)
    session.sent[websocket] = state
    await websocket.send_json({"type": "state", **_now_with(state)})
    if clocks_changed:
        await _broadcast_state(session)

    client = _client_of(websocket)
    try:
        while True:
            frame = await websocket.receive()
            if frame["type"] == "websocket.disconnect":
                break
            session.last_activity = time.time()
            # WebSocket messages skip the HTTP middleware, so they share the
            # REST action bucket here: a script cannot flood a table this way.
            if RATE_LIMITER.check(client, "action") is not None:
                await websocket.send_json({"type": "error", "message": "Too many messages. Please wait a moment."})
                continue
            msg = _parse_ws_message(frame.get("text"))
            if msg is None:
                await websocket.send_json({"type": "error", "message": "Messages must be JSON objects"})
                continue
            await _handle_ws_message(session, websocket, player_id, msg)
    except WebSocketDisconnect:
        pass
    finally:
        _forget_socket(session, websocket)


def _has_socket_room(session: TableSession, player_id: Optional[str]) -> bool:
    """Seated players have their own allowance, so spectators cannot lock them out."""
    viewers = list(session.connections.values())
    if player_id in session.player_ids:
        return viewers.count(player_id) < demo_limits.MAX_SOCKETS_PER_PLAYER
    spectators = sum(1 for v in viewers if v not in session.player_ids)
    return spectators < demo_limits.MAX_SPECTATOR_SOCKETS


def _parse_ws_message(text: Optional[str]) -> Optional[dict]:
    """The message as a JSON object, or None for anything else: a binary frame,
    text that is not JSON, another JSON type, or one that is too long."""
    if text is None or len(text) > demo_limits.MAX_WS_MESSAGE_CHARS:
        return None
    try:
        msg = json.loads(text)
    except (ValueError, RecursionError):
        return None
    return msg if isinstance(msg, dict) else None


async def _handle_ws_message(
    session: TableSession, websocket: WebSocket, player_id: Optional[str], msg: dict
) -> None:
    msg_type = msg.get("type")
    hand = None
    if player_id is not None:
        hand = _hand_to_act(session, player_id)
        if hand is None and player_id not in session.player_ids:
            hand = _current_hand(session)  # not seated: let the engine refuse them

    try:
        if msg_type == "action":
            if player_id is None:
                raise OrchestratorError("Connect with ?player_id=... to take actions")
            if hand is None or hand.is_complete:
                raise OrchestratorError("No betting decision is currently open")
            name = msg.get("action_type")
            if not isinstance(name, str) or name not in ActionType.__members__:
                raise OrchestratorError(f"Unknown action_type: {name!r}")
            action_type = ActionType[name]
            try:
                amount = int(msg.get("amount", 0))
            except (TypeError, ValueError, OverflowError):
                raise OrchestratorError("amount must be a whole number")
            _check_turn(session, hand, msg.get("turn"))
            hand.apply_action(player_id, action_type, amount)
            session.away.discard(player_id)
            _advance_table(session)
        elif msg_type == "rabbit_hunt":
            if player_id is None:
                raise OrchestratorError("Connect with ?player_id=... to rabbit hunt")
            _rabbit_hunt(session, player_id)
        else:
            raise OrchestratorError(f"Unknown message type: {msg_type!r}")
    except (OrchestratorError, IllegalActionError, KeyError) as exc:
        # Only to the connection that sent it: every spectator shares viewer None.
        await websocket.send_json({"type": "error", "message": str(exc)})
        return

    _save(session)
    await _broadcast_state(session)


def _forget_socket(session: TableSession, websocket: WebSocket) -> None:
    session.connections.pop(websocket, None)
    session.watching.pop(websocket, None)
    session.sent.pop(websocket, None)


async def _broadcast_state(session: TableSession) -> None:
    """Sends each socket its view, if that changed: play at one table does not
    redraw the screens of another."""
    dead: List[WebSocket] = []
    for ws, viewer in list(session.connections.items()):
        state = _serialize_state(session, viewer, session.watching.get(ws))
        if state == session.sent.get(ws):
            continue
        session.sent[ws] = state
        try:
            await ws.send_json({"type": "state", **_now_with(state)})
        except Exception:
            dead.append(ws)
    for ws in dead:
        _forget_socket(session, ws)


_restore()


# ---------------------------------------------------------------------------
# The table client, the Strategy Guide and the other pages -- served at /app
# so they don't collide with the API routes above.
# ---------------------------------------------------------------------------

from pathlib import Path

from fastapi import Request
from fastapi.responses import RedirectResponse
from fastapi.staticfiles import StaticFiles


@app.get("/app", include_in_schema=False)
async def _redirect_app_to_index() -> RedirectResponse:
    """
    Explicit, relative redirect for the no-trailing-slash form of the
    demo client's URL (see HANDOFF.md Bug 1).

    Without this route, Starlette's StaticFiles mount handles the
    trailing-slash redirect itself, and builds that redirect from the
    server's own view of its scheme/host. Behind a reverse proxy that
    doesn't forward the original Host (e.g. Codespaces' port-forwarding
    proxy), that resolves to `localhost`, and the browser -- correctly,
    since it isn't inside the container -- refuses to follow it.

    Registering this route ahead of the mount below makes it take
    priority for the exact "/app" path. Returning a path-only Location
    header ("/app/", no scheme or host) sidesteps the host-detection
    problem entirely: the browser resolves a relative redirect against
    whatever origin it's actually talking to, regardless of what the
    server behind the proxy thinks its own address is.
    """
    return RedirectResponse(url="/app/")


# Earlier addresses: the current client was at /app/next/ before it took over /app/, and the one it replaced was kept at
# /app/legacy/ for one release. Keep links to both working.
@app.get("/app/legacy", include_in_schema=False)
@app.get("/app/legacy/", include_in_schema=False)
@app.get("/app/legacy/index.html", include_in_schema=False)
@app.get("/app/next", include_in_schema=False)
@app.get("/app/next/", include_in_schema=False)
@app.get("/app/next/index.html", include_in_schema=False)
async def _redirect_next(request: Request) -> RedirectResponse:
    query = request.url.query  # "?api=..." picks the server the page talks to
    return RedirectResponse(url="/app/" + (f"?{query}" if query else ""))


_static_dir = Path(__file__).parent / "static"
if _static_dir.is_dir():
    app.mount("/app", StaticFiles(directory=str(_static_dir), html=True), name="static")
