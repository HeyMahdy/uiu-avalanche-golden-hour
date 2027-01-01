"""Build step 2: missed events come from the inbox."""

import httpx
from conftest import bank_joined, eventually, message, run_started

from app.handlers import HANDLERS


async def test_gap_is_filled_and_events_are_processed_in_order(backend, db, city):
    city.events = [bank_joined(1), run_started(2), message(3), message(4)]
    async with backend() as client:
        await client.post("/events", json=city.events[0])
        await eventually(lambda: db.all_processed(1))
        await client.post("/events", json=city.events[3])
        await eventually(lambda: db.all_processed(4))
        await client.post("/events", json=city.events[2])  # the late original is a duplicate now
        await eventually(lambda: db.all_processed(4))
    assert city.inbox_reads == [1]
    assert await db.processing_order() == [1, 2, 3, 4]
    assert [event.source for event in await db.events()] == ["PUSH", "INBOX", "INBOX", "PUSH"]


async def test_no_gap_means_no_inbox_request(backend, db, city):
    async with backend() as client:
        for event in (bank_joined(1), run_started(2), message(3)):
            await client.post("/events", json=event)
        await eventually(lambda: db.all_processed(3))
    assert city.inbox_reads == []


async def test_number_that_the_inbox_does_not_have_either_is_skipped(backend, db, city):
    city.events = [bank_joined(1), message(3)]
    async with backend() as client:
        for event in city.events:
            await client.post("/events", json=event)
        await eventually(lambda: db.all_processed(2))
    assert city.inbox_reads == [1]


async def test_restart_catches_up_without_any_new_event(backend, db, city):
    city.events = [bank_joined(1), run_started(2)]
    async with backend() as client:
        for event in city.events:
            await client.post("/events", json=event)
        await eventually(lambda: db.all_processed(2))

    city.events += [message(3), message(4)]  # happened while we were down
    async with backend():
        await eventually(lambda: db.all_processed(4))
    assert await db.processing_order() == [1, 2, 3, 4]
    assert len(city.connects) == 1


async def test_event_stored_but_not_processed_before_a_crash_is_finished(backend, db, city):
    city.events = [bank_joined(1)]
    city.delay = 30
    async with backend() as client:
        await client.post("/events", json=city.events[0])
    assert not await db.all_processed(1)

    city.delay = 0
    async with backend():
        await eventually(lambda: db.all_processed(1))
    assert len(city.connects) == 1


async def test_catch_up_waits_for_a_city_that_is_down(backend, db, city):
    city.events = [bank_joined(1)]
    async with backend() as client:
        await client.post("/events", json=city.events[0])
        await eventually(lambda: db.all_processed(1))

    city.events.append(run_started(2))
    city.failures = [httpx.ConnectError("down")] * 3
    async with backend():
        await eventually(lambda: db.all_processed(2))


async def test_ended_run_is_not_resumed(backend, db, city):
    end = {"run_id": "R-1", "n": 2, "kind": "RUN_ENDED", "at": "2027-01-01T23:55:00+06:00"}
    city.events = [bank_joined(1), end]
    async with backend() as client:
        for event in city.events:
            await client.post("/events", json=event)
        await eventually(lambda: db.all_processed(2))
    async with backend():
        pass
    assert city.inbox_reads == []
    assert (await db.runs())[0].status == "ENDED"


async def test_run_that_the_city_forgot_is_abandoned_but_kept(backend, db, city):
    async with backend() as client:
        await client.post("/events", json=bank_joined(1))
        await eventually(lambda: db.all_processed(1))
    city.run_exists = False

    async def abandoned():
        return [run.status for run in await db.runs()] == ["ABANDONED"]

    async with backend():
        await eventually(abandoned)
    assert len(await db.events()) == 1


async def test_restart_after_the_test_runner_was_replaced_starts_a_new_run(backend, db, city):
    async with backend() as client:
        for event in (bank_joined(1, token="old"), run_started(2)):
            await client.post("/events", json=event)
        await eventually(lambda: db.all_processed(2))

    city.events = [bank_joined(1, token="new")]
    async with backend():
        await eventually(lambda: db.all_processed(3))
    assert [(run.instance, run.status) for run in await db.runs()] == [(1, "ABANDONED"), (2, "JOINING")]


async def test_handler_that_always_crashes_does_not_block_the_run(backend, db, city, monkeypatch):
    async def crash(*_):
        raise ValueError("bug")

    monkeypatch.setitem(HANDLERS, "MESSAGE", crash)
    async with backend() as client:
        for event in (bank_joined(1), message(2), run_started(3)):
            await client.post("/events", json=event)
        await eventually(lambda: db.all_processed(3))
    assert [event.error for event in await db.events()] == [None, "ValueError", None]
