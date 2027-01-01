"""Many cases at once must not use up the city's limit, and must still be closed in time."""

import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest
from town import NOW

from app.cases.work import CaseWork, Tools

RAW = {"account_id": "NB-1", "bank": "NEON", "type": "PERSONAL", "opened": "2020-01-01", "monthly": [], "balance": 5}


class CountingCity:
    def __init__(self) -> None:
        self.reads = 0

    async def read_account(self, run_id: str, account_id: str) -> dict:
        self.reads += 1
        await asyncio.sleep(0.01)
        return RAW

    async def list_transfers(self, run_id: str, account_id: str, until: str | None = None) -> list:
        return []


class Store:
    event = 1
    changed: set[str] | None = set()

    async def newest_event(self, run_pk: int) -> int:
        return self.event

    async def changed_accounts(self, run_pk: int, after: int) -> set[str] | None:
        return self.changed


@pytest.fixture
def tools() -> Tools:
    return Tools(Store(), CountingCity(), None, None, None, None, "model")


RUN = SimpleNamespace(id=1, run_id="R-1", seconds_per_minute=9)


async def look(tools: Tools) -> None:
    await (await tools.records(RUN)).account("NB-1")


async def test_cases_that_look_together_read_an_account_once(tools):
    await asyncio.gather(*(look(tools) for _ in range(10)))

    assert tools.city.reads == 1


@pytest.mark.parametrize(("changed", "reads"), [({"NB-1"}, 2), (None, 2), ({"NB-2"}, 1), (set(), 1)])
async def test_an_event_refreshes_only_the_accounts_it_is_about(tools, changed, reads):
    await look(tools)
    tools.store.event, tools.store.changed = 2, changed
    await look(tools)

    assert tools.city.reads == reads


async def test_an_account_that_changes_while_we_read_it_is_read_again(tools):
    records = await tools.records(RUN)
    reading = asyncio.create_task(records.account("NB-1"))
    await asyncio.sleep(0.005)
    records.forget(["NB-1"])
    await reading
    await look(tools)

    assert tools.city.reads == 2


@pytest.mark.parametrize(
    ("seconds_per_minute", "minutes_left", "closes"),
    [(9, 5, False), (9, 4, True), (2, 11, False), (2, 10, True), (1, 15, False), (1, 14, True)],
)
def test_a_fast_run_is_closed_earlier_because_our_work_takes_real_time(seconds_per_minute, minutes_left, closes):
    work = CaseWork(SimpleNamespace(store=None), 1)
    work.now = NOW
    ends_at = NOW + timedelta(minutes=minutes_left)
    work.run = SimpleNamespace(
        ends_at=ends_at, starts_at=ends_at - timedelta(minutes=70), seconds_per_minute=seconds_per_minute
    )

    assert work.must_close() is closes
