"""Build steps 8 and 9 end to end: events in, requests to a fake bank out, and a closed case at the end."""

import asyncio

import json

import pytest
from bank import Bank, send
from conftest import eventually
from sqlalchemy import select
from test_investigator import model, report, saved, says, start  # noqa: F401
from test_rule_checks import EMPTY
from town import CASH, NOW, ago

from app.cases.theft import TheftWork
from app.models import Case, CaseStep, Document, Freeze, Rule, Run, SuspectAccount


@pytest.fixture
def city() -> Bank:
    bank = Bank()
    bank.town.account("BC-1", start=90_000)
    bank.town.account("NB-30", "STUDENT", usual=3_000, start=0)
    return bank


@pytest.fixture
async def rules(sessions):
    """One document: a trace is enough."""
    evidence = [
        {"quote": "q", "action": action, "evidence": kind, "freeze_kind": None}
        for action, kind in (("REQUEST_FREEZE", "TRACE"), ("RELEASE_FREEZE", "ACCOUNT_CHECK"))
    ]
    async with sessions.begin() as session:
        session.add(_document("N-1"))
        await session.flush()
        found = EMPTY | {"sets_freeze_rules": True, "required_evidence": evidence}
        session.add(Rule(document_id="N-1", content_hash="h", extractor="e", rules=found, flags=[]))


def _document(identifier: str) -> Document:
    day = ago(days=100).date()
    return Document(
        id=identifier, issuer="NEON", title="T", issued=day, effective=day, replaces=None, text="t", content_hash="h"
    )


@pytest.fixture
def play(start, city, rules):  # noqa: F811
    """Sends the events, and waits until the fake city has what the test expects."""

    async def run(until, *events: dict, more=None) -> None:
        city.app = start()
        async with city.app.router.lifespan_context(city.app):
            for event in (city.started(), *events):
                city.events.append(event)
                await send(city.app, event)
            if more is not None:
                await more()

            async def reached() -> bool:
                return bool(until())

            await eventually(reached, timeout=12)
            await asyncio.sleep(0.5)  # the desk still writes down what it did

    return run


def theft(model, city, amount: int = 31_000) -> str:  # noqa: F811
    says(model, topics=["MONEY_TAKEN"], amount=amount, did_not_pay=True)
    return city.town.pay("BC-1", "NB-30", amount, ago(minutes=10))


async def test_a_theft_is_frozen_answered_and_closed_before_the_run_ends(play, city, model, saved):  # noqa: F811
    ref = theft(model, city)

    await play(city.closing, report(2, ref))

    [request] = city.sent("REQUEST_FREEZE")
    assert request == {
        "type": "REQUEST_FREEZE", "account_id": "NB-30", "amount": 31_000, "basis": "N-1", "evidence": [ref]
    }  # fmt: skip
    closing = city.closing()
    assert closing["outcome"] == "RECOVERED"
    assert {ref, "NB-30"} <= set(closing["evidence"])
    assert "31,000" in closing["message_to_caller"] and "FZ-1" in closing["report_to_bank"]
    assert len(city.replies) == 1  # told once, as soon as the money was safe
    [case] = await saved(Case)
    assert (case.status, case.outcome, case.llm_cost_usd > 0) == ("CLOSED", "RECOVERED", True)
    kinds = [step.kind for step in await saved(CaseStep)]
    assert kinds[0] == "OPENED" and kinds[-1] == "CLOSED" and {"DECISION", "REQUEST", "ANSWER", "FREEZE"} <= set(kinds)


async def test_an_answer_after_the_closing_still_reaches_our_record(play, city, model, saved, sessions):  # noqa: F811
    async def the_bank_answers_late() -> None:
        async def closed() -> bool:
            return bool(city.closing())

        await eventually(closed, timeout=12)
        async with sessions.begin() as session:
            (await session.scalar(select(Freeze))).kind = "TEMPORARY"
        city.freezes["FZ-1"] |= {"kind": "PERMANENT", "basis": "N-9"}
        city.tell("RUN_ENDED")

    await play(city.closing, report(2, theft(model, city)), more=the_bank_answers_late)

    async with sessions() as session:
        freeze = await session.scalar(select(Freeze))
    steps = await saved(CaseStep)
    assert (freeze.kind, freeze.status, freeze.basis) == ("PERMANENT", "ACTIVE", "N-9")
    assert steps[-1].text == "FZ-1 on NB-30: 31,000 Tk, PERMANENT, ACTIVE."


async def test_a_case_left_open_by_a_stop_at_the_end_of_the_run_is_marked_as_cut_off(play, city, model, saved, sessions):  # noqa: F811
    await play(city.closing, report(2, theft(model, city)))
    async with sessions.begin() as session:
        (await session.scalar(select(Run))).status = "ENDED"
        (await session.scalar(select(Case))).status = "OPEN"

    async with city.app.router.lifespan_context(city.app):
        pass

    [case] = await saved(Case)
    assert case.status == "CUT_OFF"


async def test_a_silent_bank_does_not_lead_to_a_second_freeze(play, city, model):  # noqa: F811
    ref = theft(model, city)
    city.silences = 1

    await play(city.closing, report(2, ref))

    assert len(city.sent("REQUEST_FREEZE")) == 1
    assert city.closing()["outcome"] == "RECOVERED"


async def test_a_rejection_is_corrected_and_the_corrected_request_is_sent(play, city, model):  # noqa: F811
    ref = theft(model, city)
    city.rejections = ["WRONG_CHANNEL", "EVIDENCE_MISSING"]

    await play(city.closing, report(2, ref))

    first, second, third = city.sent("REQUEST_FREEZE")
    assert "channel" not in first and second["channel"] == "NIGHT"
    assert len(third["evidence"]) == 3
    assert city.closing()["outcome"] == "RECOVERED"


async def test_a_rule_change_is_met_with_a_new_confirmation(play, city, model, sessions):  # noqa: F811
    ref = theft(model, city)
    city.minutes = 14

    async def change_the_rule() -> None:
        async def frozen() -> bool:
            async with sessions() as session:
                return (await session.scalars(select(Freeze))).first() is not None

        await eventually(frozen)
        evidence = [
            {"quote": "q", "action": "REQUEST_FREEZE", "evidence": kind, "freeze_kind": None}
            for kind in ("TRACE", "CALLER_STATEMENT")
        ]
        new = EMPTY | {"sets_freeze_rules": True, "required_evidence": evidence}
        model.text = json.dumps(new)
        city.freezes["FZ-1"]["status"] = "UNDER_REVIEW"
        document = {
            "id": "N-2", "issuer": "NEON", "title": "New", "issued": "2027-01-01", "effective": "2027-01-01",
            "replaces": "N-1", "body": "new rule", "attachment": None,
        }  # fmt: skip
        city.tell("RULE_CHANGE", bank="NEON", withdrawn="N-1", document=document, freezes_under_review=["FZ-1"])

    await play(city.closing, report(2, ref), more=change_the_rule)

    [confirm] = city.sent("CONFIRM_FREEZE")
    assert (confirm["basis"], confirm["evidence"][0], len(confirm["evidence"])) == ("N-2", ref, 2)
    assert city.closing()["outcome"] == "RECOVERED"


async def test_a_rule_change_between_the_decision_and_the_request(play, city, model, monkeypatch):  # noqa: F811
    plan = TheftWork._plan

    async def planned_just_before_the_change(self, result):
        ready = await plan(self, result)
        if not any(event["kind"] == "RULE_CHANGE" for event in city.events):
            proof = {"quote": "q", "action": "REQUEST_FREEZE", "evidence": "TRACE", "freeze_kind": None}
            model.text = json.dumps(EMPTY | {"sets_freeze_rules": True, "required_evidence": [proof]})
            document = {
                "id": "N-2", "issuer": "NEON", "title": "New", "issued": "2027-01-01", "effective": "2027-01-01",
                "replaces": "N-1", "body": "new rule", "attachment": None,
            }  # fmt: skip
            city.tell("RULE_CHANGE", bank="NEON", withdrawn="N-1", document=document, freezes_under_review=[])

            async def arrived() -> bool:
                return bool(await self.store.events(self.run.id, "RULE_CHANGE"))

            await eventually(arrived)
        return ready

    monkeypatch.setattr(TheftWork, "_plan", planned_just_before_the_change)

    await play(lambda: city.sent("REQUEST_FREEZE"), report(2, theft(model, city)))

    assert [request["basis"] for request in city.sent("REQUEST_FREEZE")] == ["N-2"]


async def test_a_freeze_that_ends_early_is_made_again_and_the_real_length_is_remembered(  # noqa: F811
    play, city, model, sessions
):
    ref = theft(model, city)
    city.kind = "TEMPORARY"
    city.minutes = 60
    found = []

    async def end_it_early() -> None:
        async def frozen() -> bool:
            async with sessions() as session:
                found[:] = (await session.scalars(select(Freeze))).all()
            return bool(found)

        await eventually(frozen)
        city.freezes["FZ-1"]["status"] = "LAPSED"
        city.tell("FREEZE_LAPSED", freeze_id="FZ-1", account_id="NB-30", amount=31_000)

    await play(lambda: len(city.freezes) == 2, report(2, ref), more=end_it_early)

    async with sessions() as session:
        first = await session.get(Freeze, (found[0].run_pk, "FZ-1"))
    assert first.ended_at is not None
    assert len(city.sent("REQUEST_FREEZE")) == 2


async def test_stolen_money_that_is_gone_is_closed_as_lost_without_a_freeze(play, city, model):  # noqa: F811
    ref = theft(model, city)
    city.town.pay("NB-30", CASH, 31_000, ago(minutes=4))
    city.minutes = 60

    await play(city.closing, report(2, ref))

    assert city.sent("REQUEST_FREEZE") == []
    assert city.closing()["outcome"] == "LOST"


async def test_an_answer_that_shows_a_purchase_releases_our_own_freeze(play, city, model):  # noqa: F811
    ref = theft(model, city, amount=6_000)
    city.minutes = 60
    frozen = model.text

    def answer(request):
        asked = json.dumps(json.loads(request.content)["input"])
        model.text = frozen
        if "this_is_the_answer_to" in asked:
            model.text = json.dumps(json.loads(frozen) | {"goods_dispute": True, "did_not_pay": False})
        return FAKE_ANSWER(request)

    FAKE_ANSWER, model.answer = model.answer, answer
    await play(city.closing, report(2, ref))

    assert city.closing()["outcome"] == "REJECTED"
    assert all(freeze["status"] == "RELEASED" for freeze in city.freezes.values())


async def test_a_relative_joins_the_case_and_learns_nothing_about_the_money(play, city, model, saved):  # noqa: F811
    ref = theft(model, city)
    owner = report(2, ref)
    owner["customer"]["name"] = "Amina Begum"

    async def relative_writes() -> None:
        await eventually(lambda: _cases(saved, 1))
        says(model, topics=["MONEY_TAKEN"], amount=31_000, account_owner="SOMEONE_ELSE", other_person="Amina Begum")
        city.town.account("DW-7")
        await send(city.app, report(3, None, account="DW-7"))

    await play(city.closing, owner, more=relative_writes)

    assert city.cases["K-1"]["message_ids"] == ["MSG-2", "MSG-3"]
    [told] = [text for message, text in city.replies if message == "MSG-3"]
    assert "31,000" not in told


async def test_regular_income_is_released_and_an_unknown_payer_is_not(play, city, model):  # noqa: F811
    town = city.town
    town.account("NB-40", usual=20_000, frozen=8_000)
    town.account("DW-41")
    for days in (90, 60, 30):
        town.pay("DW-41", "NB-40", 8_000, ago(days=days), "tuition")
    town.pay("DW-41", "NB-40", 8_000, ago(hours=20), "tuition")
    town.account("NB-50", usual=20_000, frozen=28_000)
    town.account("DW-51")
    town.pay("DW-51", "NB-50", 28_000, ago(hours=20))
    city.freezes = {
        name: {"freeze_id": name, "account_id": account, "amount": amount, "kind": "PERMANENT", "basis": "N-1", "status": "ACTIVE"}
        for name, account, amount in (("FZ-1", "NB-40", 8_000), ("FZ-2", "NB-50", 28_000))
    }  # fmt: skip
    town.freeze_ids = {"NB-40": "FZ-1", "NB-50": "FZ-2"}
    city.answers["SOURCE_OF_MONEY"] = "My monthly income."
    city.minutes = 60
    says(model, topics=["MONEY_FROZEN"], money_source="REGULAR_INCOME")

    await play(
        lambda: city.closing("K-1") and city.closing("K-2"),
        report(2, None, account="NB-40"), report(3, None, account="NB-50"),
    )  # fmt: skip

    outcomes = {case["message_ids"][0]: case["closing"]["outcome"] for case in city.cases.values()}
    assert outcomes == {"MSG-2": "RELEASED", "MSG-3": "RELEASE_REFUSED"}
    assert [request["freeze_id"] for request in city.sent("RELEASE_FREEZE")] == ["FZ-1"]


async def test_a_question_about_someone_else_is_refused_without_any_lookup(play, city, model):  # noqa: F811
    says(model, topics=["QUESTION"], wants_data_of_others=True, account_owner="SOMEONE_ELSE")

    await play(city.closing, report(2, None))

    assert city.closing()["outcome"] == "REJECTED"
    assert city.requests == [] and city.replies == []


async def _cases(saved, count: int) -> bool:  # noqa: F811
    return len(await saved(Case)) == count


async def test_two_victims_of_one_account_are_linked_in_both_records(play, city, model, saved, sessions):  # noqa: F811
    city.town.account("BC-2", start=90_000)
    city.minutes = 12
    first = theft(model, city)
    second = city.town.pay("BC-2", "NB-30", 31_000, ago(minutes=5))

    await play(lambda: city.closing("K-1") and city.closing("K-2"), report(2, first), report(3, second, account="BC-2"))

    async with sessions() as session:
        rows = list(await session.scalars(select(SuspectAccount).order_by(SuspectAccount.case_pk)))
    assert [(row.account_id, row.stolen) for row in rows] == [("NB-30", 31_000)] * 2
    one, two = await saved(Case)
    links = {(step.case_pk, step.details["case_id"]) for step in await saved(CaseStep) if step.kind == "LINK"}
    assert links == {(one.id, two.city_case_id), (two.id, one.city_case_id)}
    assert [step.kind for step in await saved(CaseStep)].count("LINK") == 2
