"""The time in the city, without asking for it on every look."""

import time
from datetime import datetime, timedelta

from app.city import CityClient
from app.models import Run

CHECK_AGAIN_SECONDS = 20.0


class CityClock:
    def __init__(self, city: CityClient) -> None:
        self._city = city
        self._seen: dict[int, tuple[datetime, float]] = {}

    async def now(self, run: Run) -> datetime:
        seen = self._seen.get(run.id)
        passed = time.monotonic() - seen[1] if seen else CHECK_AGAIN_SECONDS
        if seen is None or not run.seconds_per_minute or passed >= CHECK_AGAIN_SECONDS:
            at = datetime.fromisoformat((await self._city.read_run(run.run_id))["at"])
            self._seen[run.id] = (at, time.monotonic())
            return at
        return seen[0] + timedelta(minutes=passed / run.seconds_per_minute)
