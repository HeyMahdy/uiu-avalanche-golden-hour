"""Build step 11: a stop in the middle of a run, events that arrive more than once, and a bank that does not answer."""

import asyncio
from contextlib import asynccontextmanager

import pytest
from bank import send
from conftest import eventually
from sqlalchemy import select
from test_cases import city, rules, theft  # noqa: F401
from test_investigator import model, report, saved, start  # noqa: F401

from app.models import Action, Case, CaseStep, Event, Message


@pytest.fixture
def running(start, city, rules):  # noqa: F811
    """The backend while it runs. Leaving the block stops it, whatever it was doing."""

    @asynccontextmanager
    async def run():
        app = start()
        async with app.router.lifespan_context(app):
            yield app
            city.app = None

    return run


async def until(check, timeout: float = 15) -> None:
    async def reached() -> bool:
        return bool(check())

    await eventually(reached, timeout=timeout)


def assert_one_of_each(city, messages, cases, steps) -> None:  # noqa: F811
    assert len(city.sent("REQUEST_FREEZE")) == 1
    assert [request["info"] for request in city.sent("ASK_CALLER")].count("HOW_IT_HAPPENED") == 1
    assert (len(messages), len(cases), len(city.cases), len(city.replies)) == (1, 1, 1, 1)
    decisions = [step.text for step in steps if step.kind == "DECISION"]
    assert len(decisions) == len(set(decisions))
    assert city.closing()["outcome"] == "RECOVERED"


async def test_a_stop_between_a_freeze_request_and_its_answer(running, city, model, saved):  # noqa: F811
    city.minutes, city.slow = 14, {"REQUEST_FREEZE"}
    events = [city.started(), report(2, theft(model, city))]
    async with running() as app:
        for event in events:
            city.events.append(event)
            await send(app, event)
        await until(lambda: city.sent("REQUEST_FREEZE") and city.sent("ASK_CALLER"))

        async def noted() -> bool:
            return all(action.status != "SENDING" for action in await saved(Action))

        await eventually(noted)

    [request] = [action for action in city.requests if action["request"]["type"] == "REQUEST_FREEZE"]
    city.finish(request)  # the bank answers while nobody listens

    async with running() as app:
        for event in [*events, *city.events]:  # and the city repeats what we never confirmed
            await send(app, event)
        await until(city.closing)
        await asyncio.sleep(0.3)

    assert_one_of_each(city, await saved(Message), await saved(Case), await saved(CaseStep))


async def test_a_stop_while_a_bank_does_not_answer(running, city, model, saved):  # noqa: F811
    """The bank has the request, but we never heard so. Asking again could be refused, or freeze twice."""
    city.minutes, city.silences = 14, 1
    async with running() as app:
        for event in (city.started(), report(2, theft(model, city))):
            city.events.append(event)
            await send(app, event)
        await until(lambda: city.sent("REQUEST_FREEZE"))

    async with running():
        await until(city.closing)
        await asyncio.sleep(0.3)

    assert_one_of_each(city, await saved(Message), await saved(Case), await saved(CaseStep))


async def test_every_event_three_times_at_once(running, city, model, saved, sessions):  # noqa: F811
    city.copies = 3
    events = [city.started(), report(2, theft(model, city))]
    async with running() as app:
        for event in events:
            city.events.append(event)
            await asyncio.gather(*(send(app, event) for _ in range(3)))
        await until(lambda: city.closing() and city.replies)
        await asyncio.sleep(0.3)

    assert_one_of_each(city, await saved(Message), await saved(Case), await saved(CaseStep))
    async with sessions() as session:
        numbers = list(await session.scalars(select(Event.n)))
    assert len(numbers) == len(set(numbers))
