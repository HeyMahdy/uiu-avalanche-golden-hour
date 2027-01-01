"""Build step 9: what customers read. The model's words are checked before they are sent."""

import json
from datetime import date

import httpx
import httpx2
import pytest
from test_rule_checks import EMPTY
from test_rule_preparation import FakeModel
from test_triage import NOTHING
from town import NOW

from app.cases.letters import TEXTS, Letter, Topic, find_problem, write
from app.cases.questions import Answerer
from app.city import CityClient
from app.llm import Llm
from app.models import Bank, Document, Message, Notice, Rule, Run
from app.triage.facts import Language


@pytest.fixture
async def model(sessions):
    fake = FakeModel()
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(fake.answer))
    fake.llm = Llm("sk-test", sessions, client)
    yield fake
    await fake.llm.close()


LETTER = Letter(Topic.PARTIAL, Language.ENGLISH, {"total": 50_000, "saved": 30_000, "gone": 20_000})


def test_every_message_exists_in_every_language():
    amounts = {"total": 1_000, "saved": 1_000, "gone": 1_000, "amount": 1_000}
    for topic in Topic:
        assert set(TEXTS[topic]) == set(Language)
        for language in Language:
            assert "{" not in Letter(topic, language, amounts).fixed_text()


@pytest.mark.parametrize(
    ("text", "is_fine"),
    [
        ("We froze 30,000 Tk of your 50,000 Tk.", True),
        ("আমরা ৩০,০০০ টাকা আটকেছি", True),
        ("We froze 45,000 Tk.", False),
        ("The money is in NB-4471.", False),
        ("Call 01712345678.", False),
        ("কল করুন ০১৭১২৩৪৫৬৭৮", False),
    ],
)
def test_invented_amounts_ids_and_phone_numbers_are_found(text, is_fine):
    assert (find_problem(text, "50,000 Tk, 30,000 Tk") is None) == is_fine


@pytest.mark.parametrize(
    ("answer", "is_used"),
    [
        ("We saved 30,000 Tk of 50,000 Tk.", True),
        ("We saved 50,000 Tk and 99,000 Tk more.", False),
        ("আমরা টাকা আটকেছি।", False),  # the customer writes English
    ],
)
async def test_a_letter_is_used_only_when_it_is_right(model, answer, is_used):
    model.text = json.dumps({"text": answer})

    assert await write(model.llm, "gpt-6-luna", "s", LETTER) == (answer if is_used else LETTER.fixed_text())


async def test_the_fixed_text_is_sent_when_the_model_fails(model):
    model.status = 400

    assert await write(model.llm, "gpt-6-luna", "s", LETTER) == LETTER.fixed_text()


def library_row(identifier: str, sets_freeze_rules: bool) -> tuple[Document, Rule]:
    day = date(2026, 1, 1)
    document = Document(
        id=identifier, issuer="NEON", title="Opening hours", issued=day, effective=day, replaces=None,
        text="Open 10:00 to 16:00.", content_hash="h",
    )  # fmt: skip
    rules = EMPTY | {"sets_freeze_rules": sets_freeze_rules}
    return document, Rule(document_id=identifier, content_hash="h", extractor="e", rules=rules, flags=[])


async def ask(model, sessions, answers: list[dict]) -> str:
    """One question, with what the model says to each call."""
    async with sessions.begin() as session:
        for identifier, secret in (("N-HOURS", False), ("N-FREEZE", True)):
            document, rule = library_row(identifier, secret)
            session.add(document)
            await session.flush()
            session.add(rule)
    given, plain = iter(answers), model.answer

    def answer(request):
        model.text = json.dumps(next(given))
        return plain(request)

    model.answer = answer
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(answer))
    city = CityClient("http://city.test", "k", httpx.MockTransport(lambda _: httpx.Response(404, json={"error": "X"})))
    payload = {"text": "When do you open?", "bank": "NEON", "customer": {"accounts": []}}
    message = Message(message_id="MSG-1", payload=payload, facts=NOTHING | {"language": "ENGLISH"})
    llm = Llm("sk-test", sessions, client)
    return await Answerer(sessions, city, llm, "gpt-6-luna").answer(Run(id=1, run_id="R-1"), message, NOW, "s")


async def test_a_question_is_answered_from_the_chosen_document_and_freeze_rules_are_never_offered(model, sessions):
    choice = {"document_ids": ["N-HOURS", "N-FREEZE", "N-NONE"], "needs_own_records": False}

    text = await ask(model, sessions, [choice, {"answered": True, "text": "We open at 10:00."}])

    offered, used = (json.dumps(request["input"]) for request in model.requests)
    assert text == "We open at 10:00."
    assert "N-HOURS" in offered and "N-FREEZE" not in offered
    assert "Open 10:00 to 16:00." in used


async def test_the_customers_bank_answers_with_its_own_notices_until_it_removes_them(model, sessions):
    async with sessions.begin() as session:
        session.add_all([Bank(id="NEON"), Bank(id="BCB")])
        await session.flush()
        for bank, text, removed in (("NEON", "Close at 14:00", None), ("NEON", "Old hours", NOW), ("BCB", "Of BCB", None)):
            session.add(Notice(bank_id=bank, title="Hours", text=text, written_by="Officer", removed_at=removed))
    choice = {"document_ids": [], "needs_own_records": False}

    text = await ask(model, sessions, [choice, {"answered": True, "text": "We close at 14:00."}])

    used = json.dumps(model.requests[-1]["input"])
    assert text == "We close at 14:00."
    assert "Close at 14:00" in used and "Old hours" not in used and "Of BCB" not in used


async def test_an_unknown_answer_is_admitted(model, sessions):
    choice = {"document_ids": [], "needs_own_records": False}

    text = await ask(model, sessions, [choice, {"answered": False, "text": "Perhaps at 9."}])

    assert text == Letter(Topic.NO_ANSWER, Language.ENGLISH).fixed_text()
