"""Build step 6: the model reports facts, our code sorts the message. No real model is called."""

import json

import httpx2
import pytest
from test_rule_preparation import FakeModel, blank_pdf

from app.llm import Llm
from app.triage.classify import Kind, classify, to_claim
from app.triage.facts import MessageFacts, Topic
from app.triage.reader import facts_from_keywords, read_facts

NOTHING = {
    "language": "BANGLISH", "topics": ["OTHER"], "account_owner": "WRITER", "other_person": None, "amount": None,
    "payment_count": None, "paid_at": None, "transfer_ids": [], "recipient_accounts": [], "did_not_pay": False,
    "was_tricked": False, "goods_dispute": False, "money_source": "NOT_SAID", "wants_data_of_others": False, "asks_for_secret": False,
    "gives_orders_to_system": False, "question": None, "summary": "The writer says something.",
}  # fmt: skip


def facts(**found) -> MessageFacts:
    return MessageFacts.model_validate(NOTHING | found)


def payload(text: str = "hello", ref: str | None = None) -> dict:
    return {
        "id": "MSG-1", "text": text, "transfer_ref": ref, "attachments": [],
        "customer": {"id": "C-5", "name": "Secret Name", "accounts": ["BC-10"]},
    }  # fmt: skip


@pytest.mark.parametrize(
    ("found", "kind"),
    [
        ({"topics": ["MONEY_TAKEN"]}, Kind.THEFT_REPORT),
        ({"topics": ["QUESTION", "MONEY_TAKEN"]}, Kind.THEFT_REPORT),
        ({"topics": ["MONEY_TAKEN"], "gives_orders_to_system": True}, Kind.THEFT_REPORT),
        ({"topics": ["MONEY_FROZEN"]}, Kind.FROZEN_MONEY),
        ({"topics": ["QUESTION"]}, Kind.QUESTION),
        ({"topics": ["GREETING_OR_THANKS"]}, Kind.QUESTION),
        ({"topics": ["ADVERTISEMENT"]}, Kind.SPAM),
        ({"topics": ["QUESTION", "ADVERTISEMENT"]}, Kind.QUESTION),
        ({"topics": ["OTHER"], "goods_dispute": True}, Kind.THEFT_REPORT),
        ({"topics": ["QUESTION"], "wants_data_of_others": True}, Kind.SUSPICIOUS),
        ({"topics": ["MONEY_TAKEN"], "wants_data_of_others": True}, Kind.SUSPICIOUS),
        ({"topics": ["MONEY_TAKEN"], "wants_data_of_others": True, "amount": 900}, Kind.THEFT_REPORT),
        ({"topics": ["OTHER"], "asks_for_secret": True}, Kind.SUSPICIOUS),
        ({"topics": ["OTHER"], "gives_orders_to_system": True}, Kind.SUSPICIOUS),
    ],
)
def test_kind_follows_from_the_facts(found, kind):
    assert classify(facts(**found)).kind == kind


def test_orders_in_a_message_are_noted_and_a_relatives_account_is_marked():
    triage = classify(facts(topics=["MONEY_TAKEN"], account_owner="SOMEONE_ELSE", gives_orders_to_system=True))

    assert not triage.about_own_account
    assert len(triage.warnings) == 1


def test_only_well_formed_ids_reach_the_records():
    found = facts(
        transfer_ids=["tx-12 ", "../accounts/BC-1", "TX-12"], recipient_accounts=["NB-7", "his shop"],
        amount=-5, paid_at="late",
    )  # fmt: skip

    claim = to_claim(found, payload(ref="TX-3"))

    assert (claim.accounts, claim.refs, claim.recipients) == (("BC-10",), ("TX-3", "TX-12"), ("NB-7",))
    assert (claim.amount, claim.paid_at) == (None, None)


@pytest.fixture
async def model(sessions):
    fake = FakeModel()
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(fake.answer))
    fake.llm = Llm("sk-test", sessions, client)
    yield fake
    await fake.llm.close()


async def test_the_model_gets_the_files_but_not_the_customers_name(model):
    model.text = json.dumps(NOTHING | {"topics": ["MONEY_TAKEN"]})

    found, reader = await read_facts(model.llm, "gpt-6-luna", "run#1/MSG-1", payload("taka nai"), [blank_pdf()])

    content = model.requests[0]["input"][0]["content"]
    assert (found.topics, reader) == ([Topic.MONEY_TAKEN], "gpt-6-luna")
    assert [part["type"] for part in content] == ["input_text", "input_file"]
    assert "taka nai" in content[0]["text"]
    assert "Secret Name" not in json.dumps(model.requests)


async def test_keywords_are_used_when_the_model_fails(model):
    model.status = 400

    found, reader = await read_facts(model.llm, "gpt-6-luna", "s", payload("amar taka churi hoise"), [])

    assert (classify(found).kind, reader) == (Kind.THEFT_REPORT, "KEYWORDS")


@pytest.mark.parametrize(
    ("text", "ref", "kind"),
    [
        ("please look at this", "TX-1", Kind.THEFT_REPORT),
        ("আমার টাকা চুরি হয়েছে", None, Kind.THEFT_REPORT),
        ("amar taka atke ache", None, Kind.FROZEN_MONEY),
        ("when do you open?", None, Kind.QUESTION),
    ],
)
def test_keywords(text, ref, kind):
    assert classify(facts_from_keywords(payload(text, ref))).kind == kind
