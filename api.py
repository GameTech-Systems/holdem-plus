"""
Thin REST + WebSocket API layer over the Hold'em Plus orchestrator
(Hand + Tournament) -- this is the "next seam" from the tech plan: it
puts the game engine on the network so a browser client (e.g. a forked
PokerTH web client) or a bot can play without importing any Python.

Scope, deliberately, for a fake-money v1 demo:

  - Single-table games only. A "table" here maps 1:1 onto a Tournament
    created with max_table_size == the table's seat count, which always
    produces exactly one internal table ("T1"). Tournament already
    supports multi-table balancing for later; this API just doesn't
    route across tables yet -- see the handoff doc for that seam.
  - Fully in-memory. No database, no persistence across restarts, no
    auth beyond an opaque guest player_id the client holds onto. Fine
    for a public demo; NOT fine for anything with real stakes.
  - Must run as a single process / single worker: state lives in
    module-level dicts, not a shared store. A real deployment needs
    something like Redis or a DB behind TableSession before running more
    than one worker or more than one machine.
  - No reconnect/session-resume story beyond REST polling: a dropped
    WebSocket loses the live push channel, but GET /tables/{id}/state
    still works, and the player's seat/stack/hand aren't affected by a
    lost socket -- their next action (via REST or a fresh WS connection)
    picks up wherever the hand actually is.
  - Guest play only, matching the "no login to try it" requirement --
    POST /guest just mints an id, no password/verification of any kind.

Run locally with:  uvicorn api:app --reload
"""

from __future__ import annotations

import json
import random
import secrets
import time
import uuid
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from fastapi import FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

import demo_limits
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

INTERNAL_TABLE_ID = "T1"  # Tournament's internal table id when max_table_size == seat count

# Per-table cap on retained hand-history entries -- a memory bound for a
# demo table left running a long time, not a meaningful limit in
# practice (500 hands is a lot of play-money poker in one sitting).
# Oldest entries are dropped first; hands_completed keeps counting past
# this regardless, so "hand #612" stays a truthful label even once
# earlier entries have aged out of hand_history itself.
MAX_HAND_HISTORY = 500

_DOCS = demo_limits.docs_enabled()
app = FastAPI(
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
    # None until/unless a rabbit hunt is actually used on this hand --
    # see _record_rabbit_hunt_in_history(). Once set, it's permanent:
    # unlike last_completed_hand (which moves on the instant a further
    # hand completes, closing the live rabbit-hunt window per that
    # field's own docstring), this dict is a read-only historical record
    # that doesn't expire.
    rabbit_hunt: Optional[dict] = None


@dataclass
class TableSession:
    table_id: str
    max_seats: int
    starting_stack: int
    player_ids: List[str] = field(default_factory=list)
    status: str = "waiting"  # waiting | in_progress | complete
    tournament: Optional[Tournament] = None
    connections: Dict[WebSocket, Optional[str]] = field(default_factory=dict)
    owner: str = ""                      # client address that created it (per-visitor table cap)
    votes: Dict[str, bool] = field(default_factory=dict)  # one thumbs vote per seated player
    # The most recently finished hand at this table, kept around so a
    # client can see what happened even after the next hand has already
    # been dealt (see HANDOFF.md Bug 2 -- complete_hand() used to run,
    # then the next deal would immediately overwrite
    # hands_by_table["T1"] with a new Hand before anything was ever sent
    # to a client, so the finished hand's payouts/showdown were computed
    # correctly but never actually reached anyone). Persisted here
    # (rather than sent as a one-off message only) so it survives a
    # missed broadcast, a fresh GET /state, or a WS reconnect a moment
    # later, not just the exact instant the hand completed.
    last_hand_result: Optional[HandResult] = None
    # The actual just-finished Hand object (not just its HandResult),
    # kept alive for exactly as long as last_hand_result above so
    # /rabbit-hunt has something to call .rabbit_hunt() on (see
    # HANDOFF.md Bug 3 -- Tournament.complete_hand() deletes the Hand
    # from hands_by_table and only ever returns/keeps its HandResult, so
    # rabbit_hunt() -- a method on the live Hand, needing its mutable
    # PlayerState/rabbit_hunts bookkeeping -- had no object left to run
    # against by the time any client could ever call the endpoint; a
    # replacement hand is dealt synchronously in the same request that
    # completed the old one, so there is no timing window in which
    # _current_hand() could still return it). Same "most recent only"
    # lifetime/limitation as last_hand_result: once a further hand
    # completes, this reference moves on and the previous rabbit-hunt
    # window is gone, matching how last_hand_result already behaves.
    last_completed_hand: Optional[Hand] = None
    # Wall-clock time.time() the table was started, used to keep the
    # Tournament's blind clock in sync with real elapsed time -- see
    # _sync_tournament_clock() below and HANDOFF.md's "blind clock never
    # advances" finding. None until /start actually runs.
    started_at: Optional[float] = None
    # Per-table instrumentation log (hands/hour, pot-vs-blinds, showdown
    # frequency, hand-strength distribution, player-reported excitement)
    # -- see analytics.py. Populated one HandRecord at a time, right
    # after each hand completes, from both the REST action handler and
    # the WebSocket handler (the two places a hand can finish).
    analytics: AnalyticsLog = field(default_factory=AnalyticsLog)
    # Persistent, human-readable hand log -- see HandHistoryEntry above
    # for how this differs from last_hand_result/last_completed_hand and
    # from analytics. Bounded at MAX_HAND_HISTORY entries (oldest
    # dropped first); hands_completed is the true lifetime count and
    # keeps incrementing even past that bound, so hand numbering never
    # resets or repeats even once older entries have aged out.
    hand_history: List[HandHistoryEntry] = field(default_factory=list)
    hands_completed: int = 0
    # Last time anyone read or changed this table (REST or WebSocket);
    # tables idle longer than demo_limits.TABLE_IDLE_SECONDS are removed.
    last_activity: float = field(default_factory=time.time)


GUESTS: Dict[str, str] = {}          # player_id -> display_name
GUEST_CREATED: Dict[str, float] = {}  # player_id -> time.time() at creation
# player_id -> secret guest token. A player_id is public (every viewer sees
# the seated ids in /state), so it cannot double as the credential: the
# token, returned only to the browser that created the guest, is what
# proves "this request is that player" for hole cards and actions.
GUEST_TOKENS: Dict[str, str] = {}
TABLES: Dict[str, TableSession] = {}  # table_id -> TableSession
STARTED_AT = time.time()
RATE_LIMITER = demo_limits.RateLimiter()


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
        del TABLES[tid]
    seated = {pid for t in TABLES.values() for pid in t.player_ids}
    for pid in [pid for pid, created in GUEST_CREATED.items()
                if pid not in seated and now - created > demo_limits.GUEST_IDLE_SECONDS]:
        GUEST_CREATED.pop(pid, None)
        GUESTS.pop(pid, None)
        GUEST_TOKENS.pop(pid, None)


def _token_from(request) -> Optional[str]:
    """The guest token from the X-Guest-Token header, or the `token` query
    parameter (browsers cannot set headers on a WebSocket)."""
    return request.headers.get("x-guest-token") or request.query_params.get("token")


def _token_ok(player_id: Optional[str], token: Optional[str]) -> bool:
    expected = GUEST_TOKENS.get(player_id or "")
    return bool(expected and token and secrets.compare_digest(expected, token))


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


def _current_hand(session: TableSession) -> Optional[Hand]:
    if session.tournament is None:
        return None
    return session.tournament.hands_by_table.get(INTERNAL_TABLE_ID)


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


def _record_analytics_for_completed_hand(session: TableSession, hand: Hand, result: HandResult) -> None:
    """
    Builds and stores a HandRecord for a just-completed hand -- called
    from both the REST action handler and the WebSocket handler (the
    two places a hand can actually finish), right after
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
    )
    session.analytics.record_hand(record)


def _record_hand_history_entry(session: TableSession, hand: Hand, result: HandResult) -> None:
    """
    Appends one HandHistoryEntry for a just-completed hand -- called from
    both the REST action handler and the WebSocket handler, at exactly
    the same two call sites as _record_analytics_for_completed_hand()
    above, for the same reason: those are the only two places a hand can
    actually finish. See HandHistoryEntry's own docstring for what this
    is for and how it differs from last_hand_result/analytics.
    """
    session.hands_completed += 1
    entry = HandHistoryEntry(
        hand_number=session.hands_completed,
        small_blind=hand.small_blind,
        big_blind=hand.big_blind,
        result=result,
    )
    entry.view = _serialize_hand_history_entry(entry)
    session.hand_history.append(entry)
    if len(session.hand_history) > MAX_HAND_HISTORY:
        session.hand_history.pop(0)


def _advance_table(session: TableSession) -> None:
    """
    Records every finished hand and deals the next one, until somebody has a
    decision or the tournament is over. A hand can be over as it is dealt (a
    blind puts a player all in and nobody is left to act): no request would
    ever arrive to settle it, so it has to be settled here.
    """
    t = session.tournament
    assert t is not None
    while True:
        hand = _current_hand(session)
        if hand is not None:
            if not hand.is_complete:
                return
            # Keep the result AND the finished Hand itself: the next deal
            # replaces hands_by_table["T1"], and /rabbit-hunt and last_hand
            # still need this one (see TableSession).
            result = t.complete_hand(INTERNAL_TABLE_ID)
            session.last_hand_result = result
            session.last_completed_hand = hand
            _record_analytics_for_completed_hand(session, hand, result)
            _record_hand_history_entry(session, hand, result)
        if t.is_complete():
            session.status = "complete"
            return
        _sync_tournament_clock(session)
        t.start_hand(INTERNAL_TABLE_ID)


def _record_rabbit_hunt_in_history(
    session: TableSession, player_id: str, river: List[Card], cost: int
) -> None:
    """
    Mirrors a successful rabbit hunt into the matching hand_history entry
    so it's visible in the log later too, not just in the immediate
    response to the /rabbit-hunt call itself. Always targets
    hand_history[-1]: rabbit_hunt() only ever operates on
    last_completed_hand (see that field's docstring on TableSession), so
    the entry _record_hand_history_entry() appended for that same hand is
    always the last one in hand_history by the time a rabbit hunt for it
    can possibly be requested -- the two are set from the same handful of
    call sites and can't drift apart.
    """
    if session.hand_history:
        session.hand_history[-1].rabbit_hunt = {
            "player_id": player_id,
            "river": [str(c) for c in river],
            "cost": cost,
        }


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
    max_seats: int = 10
    starting_stack: int = 40  # matches the source spec's Simple Format Option


class JoinTableRequest(BaseModel):
    player_id: str


class ActionRequest(BaseModel):
    player_id: str
    action_type: str  # matches betting_state_machine.ActionType member names
    amount: int = 0


class RabbitHuntRequest(BaseModel):
    player_id: str


class StartRequest(BaseModel):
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


def _serialize_hand_result(
    result: HandResult,
    hand: Optional[Hand],
    viewer_player_id: Optional[str],
    hand_number: Optional[int] = None,
) -> dict:
    """Serializes a *finished* hand's outcome for the 'last_hand' field --
    same card-stringification convention as the live 'hand' payload
    below, but there's no viewer-based redaction to do here: every card
    in revealed_hands already went to showdown and is public, and a
    folded player's hole cards were never added to revealed_hands in the
    first place (see orchestrator.Hand._finalize).

    `hand`, if given, is the actual Hand object this result came from
    (see TableSession.last_completed_hand) -- used only to compute
    rabbit_hunt_eligible for the requesting viewer. This is the correct
    home for that flag: it was previously computed against whatever hand
    happened to be *currently* in progress, which (per HANDOFF.md Bug 3)
    is never the hand this eligibility question is actually about.

    `hand_number` (session.hands_completed at the moment this result was
    recorded -- see _record_hand_history_entry, which increments the
    same counter this value is read from at exactly the point
    last_hand_result is set) lets the client unambiguously label which
    hand this is, e.g. "Hand #6 (previous)". This matters because
    last_hand_result -- and any rabbit-hunt offer riding along with it --
    stays visible for the ENTIRE next hand's duration, by design (see
    TableSession.last_completed_hand's docstring): a viewer can otherwise
    easily mistake a still-live rabbit-hunt offer for the hand currently
    on their screen, especially once that live hand's own board has
    filled up to 5 cards. Cross-referencing against the same hand_number
    shown in the persistent /tables/{id}/hands log removes that
    ambiguity instead of changing the underlying eligibility window.

    `hand_descriptions` and `runout` are the two POLISH_PLAN.md Phase 0.5
    additions -- see _showdown_hand_descriptions and _serialize_runout
    above for what each holds and why they're computed the way they are.
    """
    rabbit_hunt_eligible = (
        hand is not None
        and viewer_player_id is not None
        and hand.is_eligible_for_rabbit_hunt(viewer_player_id)
        and viewer_player_id not in hand.rabbit_hunts
    )
    return {
        "hand_number": hand_number,
        "is_complete": True,
        "payouts": dict(result.payouts),
        "community_cards": [str(c) for c in result.community_cards],
        "revealed_hands": {
            pid: [str(c) for c in cards] for pid, cards in result.revealed_hands.items()
        },
        "hand_descriptions": _showdown_hand_descriptions(result),
        "folded_players": list(result.folded_players),
        "rabbit_hunt_eligible": rabbit_hunt_eligible,
        "runout": _serialize_runout(result.runout),
        # Each stack once the betting is over and before any pot is paid
        # (uncalled bets already returned). The client shows these during
        # the all-in reveal so nobody's stack looks as if they never called.
        "stacks_before_payout": {
            pid: stack - result.payouts.get(pid, 0)
            + (hand.rabbit_hunts.get(pid, 0) if hand is not None else 0)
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
    at all. If a rabbit hunt *was* used while this hand still was the
    most recent one, its permanent record lives in entry.rabbit_hunt.

    `hand_descriptions` and `runout` are the two POLISH_PLAN.md Phase 0.5
    additions, computed the same way as on _serialize_hand_result above.
    """
    result = entry.result
    return {
        "hand_number": entry.hand_number,
        "small_blind": entry.small_blind,
        "big_blind": entry.big_blind,
        "payouts": dict(result.payouts),
        "community_cards": [str(c) for c in result.community_cards],
        "revealed_hands": {
            pid: [str(c) for c in cards] for pid, cards in result.revealed_hands.items()
        },
        "hand_descriptions": _showdown_hand_descriptions(result),
        "folded_players": list(result.folded_players),
        "rabbit_hunt": entry.rabbit_hunt,
        "runout": _serialize_runout(result.runout),
        "pots": _serialize_pots(result),
    }


def _serialize_state(session: TableSession, viewer_player_id: Optional[str]) -> dict:
    payload: dict = {
        "table_id": session.table_id,
        "status": session.status,
        "max_seats": session.max_seats,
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
        "last_hand": (
            _serialize_hand_result(
                session.last_hand_result,
                session.last_completed_hand,
                viewer_player_id,
                session.hands_completed,
            )
            if session.last_hand_result is not None
            else None
        ),
    }

    t = session.tournament
    if t is None:
        return payload

    payload["stacks"] = dict(t.stacks)
    hand = _current_hand(session)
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

    legal_actions: List[str] = []
    if viewer_player_id and not hand.is_complete and viewer_player_id == hand.current_actor_id:
        legal_actions = [a.name for a in hand.legal_actions(viewer_player_id)]

    # current_bet mirrors the same street/round gating Hand.current_actor_id
    # already uses -- 0 once the hand is complete or between streets,
    # otherwise the amount every player on this street needs to match.
    round_ = hand.flow.current_round
    current_bet = (
        round_.current_bet
        if round_ is not None and hand.flow.street in BETTING_STREETS
        else 0
    )
    # Running total of everything committed to the pot so far this hand
    # (every street, not just the current one) -- the number a player
    # actually wants to see next to "current bet," since "what do I need
    # to call" and "what am I playing for" are different questions.
    pot_total = sum(p.committed_total for p in hand.player_states)

    payload["hand"] = {
        "small_blind": hand.small_blind,
        "big_blind": hand.big_blind,
        "community_cards": [str(c) for c in hand.community_cards],
        "players": players_view,
        "current_actor": hand.current_actor_id,
        "legal_actions": legal_actions,
        "is_complete": hand.is_complete,
        "payouts": hand.result.payouts if hand.is_complete else None,
        "current_bet": current_bet,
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
    }


@app.post("/guest")
def create_guest(payload: GuestCreateRequest) -> dict:
    _cleanup_idle()
    if len(GUESTS) >= demo_limits.MAX_GUESTS:
        raise HTTPException(503, "The demo has too many guests right now. Please try again later.")
    player_id = uuid.uuid4().hex[:12]
    display_name = _clean_display_name(payload.display_name) or f"Guest-{player_id[:4]}"
    GUESTS[player_id] = display_name
    GUEST_CREATED[player_id] = time.time()
    token = secrets.token_urlsafe(24)
    GUEST_TOKENS[player_id] = token
    # The token is shown once, here; send it back as X-Guest-Token (or
    # ?token= on the WebSocket) with every request made as this player.
    return {"player_id": player_id, "display_name": display_name, "token": token}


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
        del TABLES[idle.pop(0).table_id]


@app.post("/tables")
def create_table(payload: CreateTableRequest, request: Request) -> dict:
    if payload.max_seats < 2:
        raise HTTPException(400, "max_seats must be at least 2")
    if payload.max_seats > demo_limits.MAX_SEATS:
        raise HTTPException(400, f"max_seats can be at most {demo_limits.MAX_SEATS}")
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
        owner=client,
    )
    return {"table_id": table_id, "max_seats": payload.max_seats, "starting_stack": payload.starting_stack}


@app.post("/tables/{table_id}/join")
def join_table(table_id: str, payload: JoinTableRequest, request: Request) -> dict:
    session = _get_table(table_id)
    _require_guest(payload.player_id, request)
    if session.status != "waiting":
        raise HTTPException(400, "Table is no longer accepting new players")
    if payload.player_id in session.player_ids:
        raise HTTPException(400, "Already joined this table")
    if len(session.player_ids) >= session.max_seats:
        raise HTTPException(400, "Table is full")

    session.player_ids.append(payload.player_id)
    return {"table_id": table_id, "seated_players": len(session.player_ids), "max_seats": session.max_seats}


@app.post("/tables/{table_id}/start")
def start_table(table_id: str, payload: StartRequest, request: Request) -> dict:
    session = _get_table(table_id)
    _require_seated(session, payload.player_id, request)
    if session.status != "waiting":
        raise HTTPException(400, f"Table is already {session.status}")
    if len(session.player_ids) < 2:
        raise HTTPException(400, "Need at least 2 seated players to start")

    session.tournament = Tournament.create(
        player_ids=list(session.player_ids),
        starting_stack=session.starting_stack,
        max_table_size=session.max_seats,
        blind_schedule=generate_default_schedule(),
    )
    session.started_at = time.time()
    session.status = "in_progress"
    _advance_table(session)
    return {"table_id": table_id, "status": session.status}


@app.get("/tables/{table_id}/state")
def get_state(table_id: str, request: Request, player_id: Optional[str] = None) -> dict:
    session = _get_table(table_id)
    if player_id is not None and not _token_ok(player_id, _token_from(request)):
        raise HTTPException(403, "Missing or wrong guest token for this player_id")
    return _serialize_state(session, player_id)


@app.get("/tables/{table_id}/hands")
def get_hand_history(table_id: str, limit: int = 50) -> dict:
    """
    The persistent per-hand log -- every hand played at this table (up to
    MAX_HAND_HISTORY, oldest dropped first), most recent first, each with
    the board, payouts, any revealed hands, and any rabbit-hunt outcome.
    See HandHistoryEntry's docstring for how this differs from
    `last_hand` on /state (which only ever describes the single most-
    recent hand and disappears the moment the next one finishes -- this
    endpoint is the fix for that) and from /analytics (aggregate numbers
    only, no player identities or cards).

    No player_id / viewer-based redaction here, deliberately: every card
    this endpoint can possibly return already went to a real public
    showdown (see _serialize_hand_history_entry's docstring), so there's
    nothing to hide from any viewer, spectators included.
    """
    session = _get_table(table_id)
    if limit <= 0:
        raise HTTPException(400, "limit must be positive")
    recent = session.hand_history[-limit:]
    return {
        "hands": [{**e.view, "rabbit_hunt": e.rabbit_hunt} for e in reversed(recent)],
        "total_hands_played": session.hands_completed,
        # How many entries are kept (at most MAX_HAND_HISTORY), so a client
        # knows whether asking for a bigger `limit` can return anything more.
        "hands_retained": len(session.hand_history),
    }


@app.post("/tables/{table_id}/actions")
async def apply_action(table_id: str, payload: ActionRequest, request: Request) -> dict:
    session = _get_table(table_id)
    _require_guest(payload.player_id, request)
    hand = _current_hand(session)
    if hand is None or hand.is_complete:
        raise HTTPException(400, "No betting decision is currently open at this table")

    try:
        action_type = ActionType[payload.action_type]
    except KeyError:
        raise HTTPException(400, f"Unknown action_type: {payload.action_type!r}")

    try:
        hand.apply_action(payload.player_id, action_type, payload.amount)
    except (OrchestratorError, IllegalActionError, KeyError) as exc:
        raise HTTPException(400, str(exc))

    _advance_table(session)

    await _broadcast_state(session)
    return _serialize_state(session, payload.player_id)


@app.post("/tables/{table_id}/rabbit-hunt")
async def rabbit_hunt(table_id: str, payload: RabbitHuntRequest, request: Request) -> dict:
    session = _get_table(table_id)
    _require_guest(payload.player_id, request)
    # Deliberately NOT _current_hand(session): a rabbit hunt is always
    # about the hand that just finished, never whatever's currently in
    # progress (a new hand is dealt synchronously the moment the old one
    # completes, so _current_hand() would never be the right hand to ask
    # -- see HANDOFF.md Bug 3).
    hand = session.last_completed_hand
    if hand is None:
        raise HTTPException(400, "No hand to rabbit hunt on")

    assert session.tournament is not None
    try:
        # Takes the fee from the chips the player has now, which may already
        # be in the next hand.
        river = session.tournament.rabbit_hunt(hand, payload.player_id)
    except OrchestratorError as exc:
        raise HTTPException(400, str(exc))

    _record_rabbit_hunt_in_history(session, payload.player_id, river, hand.rabbit_hunts[payload.player_id])

    await _broadcast_state(session)
    return {"river": [str(c) for c in river], "cost": hand.rabbit_hunts[payload.player_id]}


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
def submit_feedback(table_id: str, payload: FeedbackRequest, request: Request) -> dict:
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
async def table_websocket(websocket: WebSocket, table_id: str, player_id: Optional[str] = None) -> None:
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
    session.last_activity = time.time()
    await websocket.send_json({"type": "state", **_serialize_state(session, player_id)})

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
        session.connections.pop(websocket, None)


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
    hand = _current_hand(session)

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
            hand.apply_action(player_id, action_type, amount)
            _advance_table(session)
        elif msg_type == "rabbit_hunt":
            if player_id is None:
                raise OrchestratorError("Connect with ?player_id=... to rabbit hunt")
            completed_hand = session.last_completed_hand
            if completed_hand is None:
                raise OrchestratorError("No hand to rabbit hunt on")
            assert session.tournament is not None
            river = session.tournament.rabbit_hunt(completed_hand, player_id)
            _record_rabbit_hunt_in_history(
                session, player_id, river, completed_hand.rabbit_hunts[player_id]
            )
        else:
            raise OrchestratorError(f"Unknown message type: {msg_type!r}")
    except (OrchestratorError, IllegalActionError, KeyError) as exc:
        # Only to the connection that sent it: every spectator shares viewer None.
        await websocket.send_json({"type": "error", "message": str(exc)})
        return

    await _broadcast_state(session)


async def _broadcast_state(session: TableSession) -> None:
    dead: List[WebSocket] = []
    for ws, viewer in list(session.connections.items()):
        try:
            await ws.send_json({"type": "state", **_serialize_state(session, viewer)})
        except Exception:
            dead.append(ws)
    for ws in dead:
        session.connections.pop(ws, None)


# ---------------------------------------------------------------------------
# Static demo client -- served at /app so it doesn't collide with the API
# routes above. This is a minimal placeholder client to prove the API and
# get *something* clickable live; forking a real poker client (e.g. the
# PokerTH web client per the tech plan) remains the recommended path for a
# polished v1 -- see HANDOFF.md.
# ---------------------------------------------------------------------------

from pathlib import Path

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


_static_dir = Path(__file__).parent / "static"
if _static_dir.is_dir():
    app.mount("/app", StaticFiles(directory=str(_static_dir), html=True), name="static")
