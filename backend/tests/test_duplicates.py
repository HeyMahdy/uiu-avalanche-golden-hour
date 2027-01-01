"""Build step 2: bank connection, and events that arrive more than once."""

import asyncio

import httpx
from conftest import bank_joined, eventually, message, run_started


async def test_bank_is_connected_with_its_token_which_is_then_forgotten(backend, db, city):
    async with backend() as client:
        await client.post("/events", json=bank_joined(1, token="token-1"))
        await eventually(lambda: db.all_processed(1))
    assert city.connects == [("BCB", '{"token":"token-1"}')]
    assert [bank.status for bank in await db.banks()] == ["CONNECTED"]
    assert "token" not in (await db.events())[0].payload


async def test_repeated_event_is_confirmed_but_handled_once(backend, db, city):
    async with backend() as client:
        for _ in range(3):
            assert (await client.post("/events", json=bank_joined(1))).status_code == 200
            await eventually(lambda: db.all_processed(1))
        await client.post("/events", json=run_started(2))
        await client.post("/events", json=bank_joined(1))
        await eventually(lambda: db.all_processed(2))
    assert len(city.connects) == 1
    assert [run.status for run in await db.runs()] == ["RUNNING"]


async def test_simultaneous_copies_create_one_run_and_one_event(backend, db, city):
    async with backend() as client:
        answers = await asyncio.gather(*(client.post("/events", json=bank_joined(1)) for _ in range(10)))
        assert {answer.status_code for answer in answers} == {200}
        await eventually(lambda: db.all_processed(1))
    assert len(await db.runs()) == 1
    assert len(city.connects) == 1


async def test_duplicate_after_restart_is_still_a_duplicate(backend, db, city):
    city.events = [bank_joined(1), run_started(2)]
    async with backend() as client:
        for event in city.events:
            await client.post("/events", json=event)
        await eventually(lambda: db.all_processed(2))
    async with backend() as client:
        for event in city.events:
            assert (await client.post("/events", json=event)).status_code == 200
        await eventually(lambda: db.all_processed(2))
    assert len(await db.runs()) == 1
    assert len(city.connects) == 1


async def test_reused_run_id_with_new_tokens_is_a_new_run(backend, db, city):
    async with backend() as client:
        for event in (bank_joined(1, token="old"), run_started(2), message(3)):
            await client.post("/events", json=event)
        await eventually(lambda: db.all_processed(3))
        for event in (bank_joined(1, token="new"), run_started(2)):
            await client.post("/events", json=event)
        await eventually(lambda: db.all_processed(5))
    runs = await db.runs()
    assert [(run.run_id, run.instance) for run in runs] == [("R-1", 1), ("R-1", 2)]
    assert [event.run_pk for event in await db.events()] == [runs[0].id] * 3 + [runs[1].id] * 2


async def test_reused_run_id_is_noticed_when_another_bank_joins_first(backend, db, city):
    async with backend() as client:
        await client.post("/events", json=bank_joined(1, bank="BCB", token="old"))
        await client.post("/events", json=run_started(2))
        await eventually(lambda: db.all_processed(2))
        await client.post("/events", json=bank_joined(1, bank="NEON", token="new"))
        await eventually(lambda: db.all_processed(3))
    assert [run.instance for run in await db.runs()] == [1, 2]


async def test_connecting_is_retried_until_the_city_answers(backend, db, city):
    city.failures = [
        httpx.ConnectError("no connection"),
        httpx.Response(503, json={"error": "BANK_UNAVAILABLE", "message": ""}),
        httpx.Response(429, json={"error": "SLOW_DOWN", "message": ""}),
    ]
    async with backend() as client:
        await client.post("/events", json=bank_joined(1))
        await eventually(lambda: db.all_processed(1))
    assert len(city.connects) == 1
    assert (await db.banks())[0].status == "CONNECTED"


async def test_refused_bank_is_recorded_and_does_not_block_the_others(backend, db, city):
    city.failures = [httpx.Response(403, json={"error": "TOKEN_INVALID", "message": ""})]
    async with backend() as client:
        await client.post("/events", json=bank_joined(1, bank="BCB"))
        await client.post("/events", json=bank_joined(2, bank="NEON"))
        await eventually(lambda: db.all_processed(2))
    assert [(bank.bank, bank.status, bank.error) for bank in await db.banks()] == [
        ("BCB", "FAILED", "TOKEN_INVALID"),
        ("NEON", "CONNECTED", None),
    ]
