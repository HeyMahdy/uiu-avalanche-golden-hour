"""Keeps our requests under the city's limit: 10 a second for each run."""

import asyncio
import heapq
import itertools
import logging
import time
from collections import defaultdict, deque

log = logging.getLogger(__name__)

# Below 10, because requests can bunch up on their way to the city.
REQUESTS_PER_WINDOW = 8
WINDOW_SECONDS = 1.0
LONG_WAIT_SECONDS = 3.0  # then we ask for more than we may, and somebody should know


class RateLimiter:
    """At most `limit` starts in any `window`, counted separately for each scope.

    Urgent requests go first, so that a freeze never waits behind lookups. Otherwise first come, first served.
    """

    def __init__(self, limit: int = REQUESTS_PER_WINDOW, window: float = WINDOW_SECONDS) -> None:
        self._limit = limit
        self._window = window
        self._starts: defaultdict[str, deque[float]] = defaultdict(deque)
        self._lines: defaultdict[str, list[tuple[bool, int]]] = defaultdict(list)
        self._numbers = itertools.count()

    async def wait(self, scope: str, urgent: bool = False) -> None:
        starts, line = self._starts[scope], self._lines[scope]
        ticket = (not urgent, next(self._numbers))
        heapq.heappush(line, ticket)
        arrived = time.monotonic()
        try:
            while True:
                now = time.monotonic()
                while starts and starts[0] + self._window <= now:
                    starts.popleft()
                if len(starts) < self._limit and line[0] == ticket:
                    starts.append(now)
                    break
                is_full = len(starts) >= self._limit
                await asyncio.sleep(max(starts[0] + self._window - now, 0.001) if is_full else 0.01)
        finally:
            line.remove(ticket)
            heapq.heapify(line)
        if now - arrived > LONG_WAIT_SECONDS:
            log.warning("%s: a request waited %.1f s for its turn", scope, now - arrived)
