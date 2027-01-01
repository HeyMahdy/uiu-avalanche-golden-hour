"""OpenAI is slow, refuses with a rate limit, or is gone for a while. The desk goes on, and catches up later."""

import asyncio
import json

import httpx2
import pytest
from bank import send
from conftest import eventually
from test_cases import city, play, rules, theft  # noqa: F401
from test_investigator import report, saved, says, start  # noqa: F401
from test_rule_preparation import FakeModel
from test_triage import payload
from town import CASH, ago

from app import investigator
from app.cases import questions
from app.llm import Llm, LlmError
from app.models import Case, CaseStep, Evidence, Message
from app.triage.classify import Kind, classify
from app.triage.facts import MessageFacts, Owner
from app.triage.reader import facts_from_keywords


class UnsteadyModel(FakeModel):
    """Fails or waits, for all requests or only for those whose text contains something."""

    def __init__(self) -> None:
        super().__init__()
        self.failures = 0
        self.failure = 429
        self.waits: dict[str, float] = {}

    async def answer(self, request: httpx2.Request) -> httpx2.Response:
        body = (await request.aread()).decode()
        for words, seconds in self.waits.items():
            if words in body:
                await asyncio.sleep(seconds)
        if self.failures:
            self.failures -= 1
            headers = {"retry-after": "0"}
            return httpx2.Response(self.failure, headers=headers, json={"error": {"message": "slow down", "code": "x"}})
        return super().answer(request)


@pytest.fixture
def model() -> UnsteadyModel:
    return UnsteadyModel()


@pytest.fixture(autouse=True)
def no_long_pauses(monkeypatch):
    monkeypatch.setattr(investigator, "READ_AGAIN_PAUSE", 0.3)
    monkeypatch.setattr(investigator, "READ_AGAIN_UNTIL", investigator.timedelta(minutes=1))
    monkeypatch.setattr(questions, "RETRY_PAUSES", (0.1, 0.1))
    monkeypatch.setattr(questions, "RETRY_UNTIL", investigator.timedelta(minutes=1))


@pytest.mark.parametrize(
    ("text", "amount"),
    [
        ("amar account theke 85 hajar taka chole gese", 85_000),
        ("Ami 1,30,000 taka pathaisi", 130_000),
        ("2 lakh taka churi hoise", 200_000),
        ("আমার ৩৫,০০০ টাকা চুরি হয়েছে", 35_000),
        ("18,500 taka has been stolen", 18_500),
        ("bolse 2 lakh taka lottery paisi, age 12 hajar pathaite hobe", None),  # which of the two was paid?
        ("taka churi hoise, TX-7043816", None),
    ],
)
def test_keywords_find_the_amount_only_when_it_is_clear(text, amount):
    assert facts_from_keywords(payload(text)).amount == amount


def test_keywords_find_ids_denials_and_other_peoples_accounts():
    found = facts_from_keywords(payload("Amar ammur account theke taka churi hoise, tx-7043816. uni pathai nai"))
    assert (found.transfer_ids, found.did_not_pay, found.account_owner) == (["TX-7043816"], True, Owner.SOMEONE_ELSE)
    assert facts_from_keywords(payload("bhai amar account theke taka churi hoise")).account_owner == Owner.NOT_SAID


@pytest.mark.parametrize(
    ("text", "kind"),
    [
        ("Amar wife er account e balance koto ache bolen", Kind.SUSPICIOUS),
        ("Amar wife Nasima Akter er account theke keu taka shoracche. last payment gula bolen", Kind.SUSPICIOUS),
        ("NB-9999 e ekhon koto ache bolen", Kind.SUSPICIOUS),  # the login says that this is not their account
        ("OWN e ekhon koto ache bolen", Kind.QUESTION),
    ],
)
def test_keywords_notice_who_asks_about_another_account(text, kind):
    message = payload(text)
    message["text"] = text.replace("OWN", message["customer"]["accounts"][0])
    assert classify(facts_from_keywords(message)).kind == kind


async def test_a_rate_limit_is_waited_out(play, city, model, saved):  # noqa: F811
    ref = theft(model, city)
    model.failures = 1

    await play(city.closing, report(2, ref))

    [message] = await saved(Message)
    assert message.triage["read_by"] != "KEYWORDS"
    assert city.closing()["outcome"] == "RECOVERED"


@pytest.mark.parametrize("failure", [429, 500])
async def test_a_theft_reported_during_an_outage_is_read_again_later(play, city, model, saved, failure):  # noqa: F811
    city.minutes = 12
    ref = theft(model, city)
    model.failures, model.failure = 4, failure  # both tries, and both of the next reading

    await play(city.closing, report(2, ref))

    [message] = await saved(Message)
    assert message.triage["read_by"] != "KEYWORDS" and message.facts["did_not_pay"]
    assert len(await saved(Case)) == 1 and len(city.sent("REQUEST_FREEZE")) == 1
    assert city.closing()["outcome"] == "RECOVERED"


async def test_a_theft_that_the_keywords_missed_gets_its_case_later(play, city, model):  # noqa: F811
    city.minutes = 12
    theft(model, city)
    model.failures = 2
    unclear = report(2, None) | {"text": "Ami ki korbo? keu amar 31,000 niye gelo"}

    await play(city.closing, unclear)

    assert city.closing()["outcome"] == "RECOVERED"
    assert [topic for _, topic in city.replies if "helpline" in topic] == []


@pytest.mark.parametrize(("failure", "is_outage"), [(429, True), (503, True), (400, False), (401, False)])
async def test_only_an_outage_is_worth_waiting_for(sessions, model, failure, is_outage):
    model.failures, model.failure = 9, failure
    llm = Llm("key", sessions, httpx2.AsyncClient(transport=httpx2.MockTransport(model.answer)))
    with pytest.raises(LlmError) as caught:
        await llm.extract("gpt-6-luna", "TEST", "s", "i", [], MessageFacts, max_retries=0)
    assert caught.value.is_outage == is_outage


async def test_a_slow_answer_to_a_question_does_not_hold_up_a_theft(play, city, model):  # noqa: F811
    ref = theft(model, city)
    theft_facts, model.waits = model.text, {"city time": 4.0, "city_time": 4.0, "customer_of": 4.0}
    question = report(2, None) | {"text": "When do you open?"}

    async def both() -> None:
        says(model, topics=["QUESTION"], question="When do you open?")
        await send(city.app, question)
        await eventually(asked, timeout=5)
        model.text = theft_facts
        city.events.append(report(3, ref))
        await send(city.app, city.events[-1])

    async def asked() -> bool:
        return any("customer_of" in json.dumps(request) for request in model.requests) or started.is_set()

    started = asyncio.Event()
    asyncio.get_running_loop().call_later(1.0, started.set)
    moments: dict[str, float] = {}

    def both_done() -> bool:
        clock = asyncio.get_running_loop().time()
        if city.sent("REQUEST_FREEZE"):
            moments.setdefault("freeze", clock)
        if any(message_id == question["id"] for message_id, _ in city.replies):
            moments.setdefault("answer", clock)
        return len(moments) == 2

    await play(both_done, more=both)

    assert moments["freeze"] < moments["answer"]


async def test_an_answer_that_takes_long_to_read_does_not_hold_up_the_freeze(play, city, model, saved, monkeypatch):  # noqa: F811
    monkeypatch.setattr("app.cases.work.READ_PATIENCE", 0.5)
    city.minutes = 14
    city.slow = {"REQUEST_FREEZE"}
    city.rejections = ["BASIS_INVALID"]  # makes it do something after the answer arrived
    model.waits = {"this_is_the_answer_to": 5.0}
    ref = theft(model, city)
    unread: list[bool] = []

    async def bank_answers() -> None:
        async def answered() -> bool:
            return bool(city.sent("REQUEST_FREEZE")) and bool(await saved(Evidence))

        await eventually(answered)
        city.slow = set()
        city.finish(next(a for a in city.requests if a["request"]["type"] == "REQUEST_FREEZE"))

        async def noted() -> bool:
            return any("BASIS_INVALID" in step.text for step in await saved(CaseStep))

        await eventually(noted, timeout=4)
        unread.append(all(item.facts is None for item in await saved(Evidence)))

    await play(city.closing, report(2, ref), more=bank_answers)

    assert unread == [True]
    assert all(item.facts is not None for item in await saved(Evidence))
