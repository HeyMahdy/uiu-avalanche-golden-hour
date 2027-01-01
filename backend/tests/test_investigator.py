"""Build steps 6 and 7 together: a message event becomes a saved decision."""

import json

import httpx
import httpx2
import pytest
from bank import Bank, send
from conftest import DB_URL, KEY, eventually, message
from sqlalchemy import select
from test_rule_preparation import FakeModel
from test_triage import NOTHING
from town import ago

from app.config import Settings
from app.main import create_app
from app.models import Assessment, Message


@pytest.fixture
def city() -> Bank:
    city = Bank()
    city.town.account("BC-1", start=90_000)
    city.town.account("BC-2", start=90_000)
    city.town.account("NB-20", usual=70_000, start=0)
    return city


@pytest.fixture
def model() -> FakeModel:
    return FakeModel()


@pytest.fixture
def start(sessions, city, model):
    """Starts the backend with a fake model. Using it twice is a restart."""

    def app():
        settings = Settings(
            _env_file=None, city_url="http://city.test", city_key=KEY, database_url=DB_URL, openai_api_key="sk-test",
            retry_base_seconds=0.01, retry_max_seconds=0.05,
        )  # fmt: skip
        client = httpx2.AsyncClient(transport=httpx2.MockTransport(model.answer))
        city.app = create_app(settings, httpx.MockTransport(city.answer), client)
        return city.app

    return app


def report(n: int, ref: str | None, account: str = "BC-1") -> dict:
    event = message(n)
    return event | {"transfer_ref": ref, "customer": event["customer"] | {"accounts": [account]}}


@pytest.fixture
def saved(sessions):
    async def read(table) -> list:
        async with sessions() as session:
            return list((await session.scalars(select(table).order_by(table.id))).all())

    return read


def says(model: FakeModel, **found) -> None:
    model.text = json.dumps(NOTHING | found)


async def test_a_theft_report_is_read_sorted_traced_and_saved(start, city, model, saved):
    city.town.account("NB-30", "STUDENT", usual=3_000, start=0)
    ref = city.town.pay("BC-1", "NB-30", 31_000, ago(minutes=10))
    says(model, topics=["MONEY_TAKEN"], amount=31_000, did_not_pay=True, account_owner="SOMEONE_ELSE")
    app = start()
    async with app.router.lifespan_context(app):
        await send(app, city.started())
        await send(app, report(2, ref))
        await eventually(lambda: decided(saved))

    [row], [assessment] = await saved(Message), await saved(Assessment)
    assert (row.kind, row.triage["read_by"], row.triage["about_own_account"]) == ("THEFT_REPORT", "gpt-6-luna", True)
    assert assessment.verdict == "THEFT"
    [account] = assessment.details["accounts"]
    assert (account["advice"], account["amount_to_freeze"], account["evidence"]) == ("FREEZE", 31_000, [ref])
    assert account["reasons_for"] and assessment.details["assumptions"]


async def test_a_question_is_sorted_and_not_assessed(start, model, saved):
    says(model, topics=["QUESTION"], question="When do you open?")
    app = start()
    async with app.router.lifespan_context(app):
        await send(app, report(1, None))
        await eventually(lambda: done(saved, 1))

    assert [(row.kind) for row in await saved(Message)] == ["QUESTION"]
    assert await saved(Assessment) == []


async def test_a_second_victim_clears_up_the_first_unclear_report(start, city, model, saved):
    city.minutes = 60
    first = city.town.pay("BC-1", "NB-20", 1_500, ago(minutes=30))
    second = city.town.pay("BC-2", "NB-20", 110_000, ago(minutes=20))
    says(model, topics=["MONEY_TAKEN"], did_not_pay=True)
    app = start()
    async with app.router.lifespan_context(app):
        await send(app, city.started())
        # The first report alone must be unclear, so the big payment is hidden until later.
        big = city.town._transfers.pop()
        await send(app, report(2, first))
        await eventually(lambda: decided(saved))
        city.town._transfers.append(big)
        await send(app, report(3, second, account="BC-2"))

        async def linked() -> bool:
            return (await saved(Assessment))[-1].details["linked_reports"] == {"NB-20": [first]}

        await eventually(linked, timeout=12)

    first_pk = (await saved(Message))[0].id
    verdicts = [decision.verdict for decision in await saved(Assessment) if decision.message_pk == first_pk]
    assert verdicts == ["UNSURE", "THEFT"]


async def test_someone_elses_payment_is_marked_whatever_the_model_says(start, city, model, saved):
    ref = city.town.pay("BC-2", "NB-20", 20_000, ago(minutes=10))
    says(model, topics=["MONEY_TAKEN"], did_not_pay=True)
    app = start()
    async with app.router.lifespan_context(app):
        await send(app, city.started())
        await send(app, report(2, ref, account="BC-1"))
        await eventually(lambda: decided(saved))

    [row], [assessment] = await saved(Message), await saved(Assessment)
    assert not row.triage["about_own_account"]
    assert assessment.details["claim"]["match"] == "SOMEONE_ELSES"
    assert not any("20,000" in text for _, text in city.replies)  # the amount is not for the writer to know


async def test_messages_of_an_ended_run_cost_nothing(start, city, model, saved):
    city.status = "ENDED"
    app = start()
    async with app.router.lifespan_context(app):
        await send(app, report(1, None))

        async def skipped() -> bool:
            return [row.status for row in await saved(Message)] == ["SKIPPED"]

        await eventually(skipped)
    assert model.requests == []


async def test_a_restart_finishes_the_report_without_asking_the_model_again(start, city, model, saved):
    ref = city.town.pay("BC-1", "NB-20", 20_000, ago(minutes=10))
    says(model, topics=["MONEY_TAKEN"], amount=20_000)
    event = report(2, ref)
    city.events = [city.started(), event]
    city.down = True
    app = start()
    async with app.router.lifespan_context(app):
        await send(app, city.started())
        await send(app, event)

        async def read() -> bool:
            return [row.status for row in await saved(Message)] == ["READ"]

        await eventually(read)
    city.down = False
    app = start()
    async with app.router.lifespan_context(app):
        await eventually(lambda: decided(saved))

    assert len(model.requests) == 1
    assert len(await saved(Assessment)) == 1


async def done(saved, count: int) -> bool:
    return [row.status for row in await saved(Message)] == ["DONE"] * count


async def decided(saved) -> bool:
    return bool(await saved(Assessment))
