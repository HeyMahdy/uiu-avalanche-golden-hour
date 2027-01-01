"""Build step 1: the event endpoint."""

import logging
import time

import pytest
from conftest import KEY, bank_joined, eventually
from sqlalchemy.exc import OperationalError

CHECK = {"run_id": "R-0", "n": 0, "kind": "CONNECTION_CHECK", "at": "2027-01-01T18:00:00+06:00"}


async def test_connection_check_is_answered_and_not_stored(backend, db):
    async with backend() as client:
        assert (await client.post("/events", json=CHECK)).status_code == 200
    assert await db.runs() == []


@pytest.mark.parametrize("header", ["", "Bearer wrong", KEY, "Bearer "])
async def test_wrong_key_is_refused_and_nothing_is_stored(backend, db, header):
    async with backend() as client:
        for event in (CHECK, bank_joined(1)):
            response = await client.post("/events", json=event, headers={"Authorization": header})
            assert response.status_code == 401
    assert await db.events() == []


async def test_body_that_is_not_an_event_is_refused(backend):
    async with backend() as client:
        assert (await client.post("/events", content=b"not json")).status_code == 422
        assert (await client.post("/events", json={"kind": "MESSAGE"})).status_code == 422


async def test_a_slow_city_does_not_delay_the_answer(backend, db, city):
    city.delay = 1.0
    async with backend() as client:
        started = time.monotonic()
        assert (await client.post("/events", json=bank_joined(1))).status_code == 200
        assert time.monotonic() - started < 0.5
        await eventually(lambda: db.all_processed(1))


async def test_an_event_that_cannot_be_stored_is_not_confirmed(backend, monkeypatch):
    async def broken(*_):
        raise OperationalError("insert", {}, Exception("database is down"))

    async with backend() as client:
        monkeypatch.setattr("app.main.store_event", broken)
        assert (await client.post("/events", json=bank_joined(1))).status_code == 503


async def test_key_and_token_are_never_logged(backend, db, city, caplog):
    caplog.set_level(logging.DEBUG, logger="app")
    async with backend() as client:
        await client.post("/events", json=bank_joined(1, token="very-secret-token"))
        await eventually(lambda: db.all_processed(1))
    assert "bank BCB connected" in caplog.text
    assert "very-secret-token" not in caplog.text
    assert KEY not in caplog.text
