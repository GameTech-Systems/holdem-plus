"""
Abuse limits for the public, unauthenticated demo API (ledger step S4).

Dependency-free on purpose (see ORIENTATION.md: nothing above api.py
pulls in new packages). Everything here is in memory and per process,
which matches the rest of the demo: one Render instance, no database.

- RateLimiter: a fixed-window counter per (client, bucket). Cheap, easy
  to reason about, and good enough to stop a script hammering one route.
- security_headers(): the response headers every page and API reply gets.
- client_key(): the caller's address. Render sits behind Cloudflare, which
  sets CF-Connecting-IP / True-Client-IP to the real client and cannot be
  overridden from outside; failing those, the first X-Forwarded-For entry
  (spoofable, but only by someone trying to get past a demo's limits);
  locally, the socket peer.
"""

from __future__ import annotations

import os
import time
from typing import Callable, Dict, Optional, Tuple

# (bucket name, requests allowed per window, window in seconds)
RATE_LIMITS: Dict[str, Tuple[int, int]] = {
    "guest": (30, 60),     # POST /guest
    "table": (10, 60),     # POST /tables
    "join": (30, 60),      # POST /tables/{id}/join, /practice and /start
    "action": (240, 60),   # POST /tables/{id}/actions, rabbit-hunt, feedback
    "read": (600, 60),     # GET state, hands, analytics (clients poll every 2 s)
}

MAX_OPEN_TABLES = 200
MAX_SEATS = 10                      # seats at one table
MAX_PLAYERS = 30                    # players in one game spread over several tables
MIN_MULTI_TABLE_SIZE = 3            # with 2-seat tables a third player could wait for ever
MIN_STARTING_STACK = 10
MAX_STARTING_STACK = 100_000
MAX_GUESTS = 5_000
MAX_TABLES_PER_CLIENT = 5           # open tables one visitor can hold; a further one replaces their oldest
MAX_SPECTATOR_SOCKETS = 30          # WebSockets on one table that are not a seated player's
MAX_SOCKETS_PER_PLAYER = 3          # tabs or reconnects per seated player; spectators cannot use these
MAX_BODY_BYTES = 16 * 1024          # no request the demo accepts is anywhere near this
MAX_WS_MESSAGE_CHARS = 4 * 1024
TABLE_IDLE_SECONDS = 2 * 60 * 60     # a table nobody has touched for 2 hours is removed
GUEST_IDLE_SECONDS = 6 * 60 * 60     # an unseated guest id expires after 6 hours


# The pages use inline scripts and styles and load nothing from another origin.
SECURITY_HEADERS: Dict[str, str] = {
    "Content-Security-Policy": (
        "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; "
        "img-src 'self' data:; connect-src 'self'; object-src 'none'; base-uri 'self'; "
        "form-action 'self'; frame-ancestors 'self'"
    ),
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "SAMEORIGIN",
    "Referrer-Policy": "no-referrer",
    "Strict-Transport-Security": "max-age=31536000",
}


def docs_enabled() -> bool:
    """The interactive API docs are off unless HOLDEM_PLUS_DOCS=on (local development)."""
    return os.environ.get("HOLDEM_PLUS_DOCS", "off").lower() == "on"


def bucket_for(method: str, path: str) -> Optional[str]:
    """Which rate-limit bucket a request falls in, or None for unlimited paths."""
    if path.startswith("/app") or path in ("/", "/health", "/docs", "/openapi.json"):
        return None
    if method == "POST":
        if path == "/guest":
            return "guest"
        if path == "/tables":
            return "table"
        if path.startswith("/tables/"):
            if path.endswith(("/join", "/practice", "/start")):
                return "join"
            return "action"
        return "action"
    if method == "GET":
        return "read"
    return None


def client_key(headers, peer_host: Optional[str]) -> str:
    if headers is not None:
        for name in ("cf-connecting-ip", "true-client-ip"):
            value = (headers.get(name) or "").strip()
            if value:
                return value
    forwarded = headers.get("x-forwarded-for") if headers is not None else None
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    return peer_host or "unknown"


class RateLimiter:
    def __init__(self, limits: Dict[str, Tuple[int, int]] = None, clock: Callable[[], float] = time.monotonic):
        self.limits = dict(limits or RATE_LIMITS)
        self.clock = clock
        # HOLDEM_PLUS_RATE_LIMITS=off turns limits off for local test runs (tools/browser_pass.js
        # creates more guests a minute than a real visitor would). Never set it on the public host.
        self.enabled = os.environ.get("HOLDEM_PLUS_RATE_LIMITS", "on").lower() != "off"
        self._windows: Dict[Tuple[str, str], Tuple[float, int]] = {}

    def check(self, client: str, bucket: str) -> Optional[int]:
        """
        Count one request. Returns None if it is allowed, otherwise the
        number of seconds until the client's window resets.
        """
        if not self.enabled or bucket not in self.limits:
            return None
        allowed, window = self.limits[bucket]
        now = self.clock()
        key = (client, bucket)
        start, count = self._windows.get(key, (now, 0))
        if now - start >= window:
            start, count = now, 0
        count += 1
        self._windows[key] = (start, count)
        if count > allowed:
            return max(1, int(window - (now - start)) + 1)
        # keep memory bounded: drop expired windows now and then
        if len(self._windows) > 20_000:
            self._windows = {k: v for k, v in self._windows.items() if now - v[0] < self.limits[k[1]][1]}
        return None

    def reset(self) -> None:
        self._windows.clear()
