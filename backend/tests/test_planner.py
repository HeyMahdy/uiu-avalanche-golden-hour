"""Build step 8: what to ask a bank next. The bank and its documents are invented."""

from datetime import date, datetime, timedelta

import pytest
from test_rule_checks import EMPTY

from app.cases.planner import Hold, Past, Plan, Situation, plan_theft
from app.fraud.judge import Advice, Confidence, Judgement
from app.models import Document
from app.rules.book import RuleBook, RuleChange
from app.rules.checks import Extracted
from app.rules.schema import DocumentRules

NOW = datetime.fromisoformat("2027-01-01T23:00:00+06:00")
REQUEST, CONFIRM = "REQUEST_FREEZE", "CONFIRM_FREEZE"


def needs(action: str, *kinds: str) -> list[dict]:
    return [{"quote": "q", "action": action, "evidence": kind, "freeze_kind": None} for kind in kinds]


def above(action: str, amount: int) -> list[dict]:
    return [{"quote": "q", "action": action, "above_amount": amount, "freeze_kind": None}]


def paper(identifier: str, effective: date = date(2026, 1, 1), **rules) -> Extracted:
    document = Document(
        id=identifier, issuer="NEON", title="T", issued=effective, effective=effective, replaces=None, text="t",
        content_hash=identifier,
    )  # fmt: skip
    basis = {"quote": "q", "document_id": identifier}
    found = EMPTY | {"sets_freeze_rules": True, "basis": basis, "required_evidence": needs(REQUEST, "TRACE")}
    return Extracted(document, DocumentRules.model_validate(found | rules))


def limit(amount: int) -> list[dict]:
    return [{"quote": "q", "freeze_kind": None, "max_amount": amount}]


TEMPORARY = {
    "temporary_freeze": {"quote": "q", "duration_minutes": 30},
    "required_evidence": [*needs(REQUEST, "TRACE", "CALLER_STATEMENT"), *needs(CONFIRM, "TRACE")],
    "police_report_thresholds": above(CONFIRM, 20_000),
}


def target(amount: int, account: str = "NB-5") -> Judgement:
    return Judgement(
        account_id=account, bank="NEON", hops=1, advice=Advice.FREEZE, confidence=Confidence.HIGH, score=9,
        stolen_received=amount, stolen_left=amount, amount_to_freeze=amount, evidence=["TX-1"], reasons_for=[],
        reasons_against=[], unknown=[],
    )  # fmt: skip


def plan(amount: int, *papers: Extracted, past=(), now=NOW, **known) -> Plan:
    situation = Situation(
        RuleBook(list(papers), NOW.date()), now, NOW + timedelta(hours=1), list(past), list(past), **known
    )
    return plan_theft(situation, [target(amount)] if amount else [])


def rejected(reason: str, amount: int = 30_000, basis: str = "N-1", **more) -> Past:
    request = {"type": REQUEST, "account_id": "NB-5", "amount": amount, "basis": basis, "evidence": ["TX-1"]}
    return Past(request | more, is_open=False, reason=reason)


def only_request(plan: Plan) -> dict:
    [move] = plan.moves
    return move.request


def test_a_simple_request_cites_the_document_and_its_evidence():
    request = only_request(plan(30_000, paper("N-1")))

    assert request == {
        "type": REQUEST, "account_id": "NB-5", "amount": 30_000, "basis": "N-1", "evidence": ["TX-1"]
    }  # fmt: skip


def test_a_newer_document_wins_for_each_point_it_states_and_an_old_one_fills_the_rest():
    manual = paper("N-1", freeze_limits=limit(10_000), required_evidence=needs(REQUEST, "TRACE", "ACCOUNT_CHECK"))
    circular = paper("N-2", date(2026, 6, 1), freeze_limits=limit(40_000), required_evidence=[])

    request = only_request(plan(30_000, manual, circular))

    assert (request["amount"], request["basis"], request["evidence"]) == (30_000, "N-2", ["TX-1", "NB-5"])


# Each rejection reason


def test_basis_invalid_cites_the_next_document_in_force():
    papers = (paper("N-1"), paper("N-2", date(2026, 6, 1)))

    assert only_request(plan(30_000, *papers, past=[rejected("BASIS_INVALID", basis="N-2")]))["basis"] == "N-1"


def test_basis_invalid_everywhere_stops_with_a_reason():
    result = plan(30_000, paper("N-1"), past=[rejected("BASIS_INVALID")])

    assert (result.moves, result.waiting) == ([], False)
    assert "No document in force" in result.notes[0]


def test_evidence_missing_asks_for_a_statement_and_then_sends_every_proof():
    past = [rejected("EVIDENCE_MISSING")]

    first = plan(30_000, paper("N-1"), past=past)
    then = plan(30_000, paper("N-1"), past=past, statement="ST-1")

    assert (first.moves, first.needs, first.waiting) == ([], {"HOW_IT_HAPPENED"}, True)
    assert only_request(then)["evidence"] == ["TX-1", "NB-5", "ST-1"]


def test_police_report_required_asks_for_it_and_holds_the_money_meanwhile():
    past = [rejected("POLICE_REPORT_REQUIRED")]
    alone = plan(30_000, paper("N-1"), past=past)
    with_temporary = plan(30_000, paper("N-1"), paper("N-T", **TEMPORARY), past=past, statement="ST-1")
    with_report = plan(30_000, paper("N-1"), past=past, police_report="F-1")

    assert (alone.moves, alone.needs) == ([], {"POLICE_REPORT"})
    assert only_request(with_temporary)["basis"] == "N-T"
    assert with_temporary.needs == {"POLICE_REPORT"}  # to confirm it later
    assert only_request(with_report)["evidence"] == ["TX-1", "F-1"]


def test_over_limit_asks_for_less_at_a_time():
    result = plan(30_000, paper("N-1"), past=[rejected("OVER_LIMIT")])

    assert [move.request["amount"] for move in result.moves] == [15_000, 15_000]


def test_over_limit_gets_an_approval_where_the_bank_has_them():
    bank = paper("N-1", approval_thresholds=above(REQUEST, 50_000))

    assert only_request(plan(30_000, bank, past=[rejected("OVER_LIMIT")]))["type"] == "ESCALATE"


@pytest.mark.parametrize(("sent", "next_channel"), [({}, "NIGHT"), ({"channel": "NIGHT"}, None)])
def test_wrong_channel_is_sent_again_the_other_way(sent, next_channel):
    request = only_request(plan(30_000, paper("N-1"), past=[rejected("WRONG_CHANNEL", **sent)]))

    assert request.get("channel") == next_channel


def test_duplicate_request_ends_the_asking_for_this_account():
    result = plan(30_000, paper("N-1"), past=[rejected("DUPLICATE_REQUEST")])

    assert (result.moves, result.waiting, len(result.notes)) == ([], False, 1)


@pytest.mark.parametrize(("left", "asked"), [(12_000, 12_000), (30_000, 15_000)])
def test_insufficient_balance_asks_for_what_is_left(left, asked):
    """The second case: our records still show the full amount, so they cannot be right."""
    assert only_request(plan(left, paper("N-1"), past=[rejected("INSUFFICIENT_BALANCE")]))["amount"] == asked


def test_freeze_ended_requests_a_new_freeze():
    gone = hold(status="LAPSED")
    confirm = {"type": CONFIRM, "freeze_id": "FZ-1", "basis": "N-T", "evidence": []}
    past = [Past(confirm, is_open=False, reason="FREEZE_ENDED")]

    request = only_request(plan(15_000, paper("N-1"), paper("N-T", **TEMPORARY), past=past, holds=[gone]))

    assert (request["type"], request["basis"]) == (REQUEST, "N-1")


def test_it_gives_up_after_many_rejections():
    result = plan(30_000, paper("N-1"), past=[rejected("EVIDENCE_MISSING")] * 6, statement="ST-1")

    assert (result.moves, result.waiting) == ([], False)


# Amounts


def test_a_large_amount_waits_for_the_approval_and_then_sends_it():
    bank = paper("N-1", approval_thresholds=above(REQUEST, 50_000))
    escalate = only_request(plan(80_000, bank))
    waiting = plan(80_000, bank, past=[Past(escalate, is_open=True)])
    approval = {"status": "APPROVED", "evidence_id": "AP-1", "amount": 80_000}
    approved = plan(80_000, bank, past=[Past(escalate, is_open=False, result=approval)])
    refused = plan(80_000, bank, past=[Past(escalate, False, "EVIDENCE_MISSING", {"status": "REFUSED"})])

    assert (escalate["type"], escalate["amount"]) == ("ESCALATE", 80_000)
    assert (waiting.moves, waiting.waiting) == ([], True)
    assert only_request(approved)["evidence"] == ["TX-1", "AP-1"]
    assert only_request(refused)["amount"] == 50_000


def test_a_limit_splits_only_where_the_bank_allows_several_requests():
    many = paper("N-1", freeze_limits=limit(50_000))
    one = {"quote": "q", "policy": "ONE_REQUEST_ONLY"}
    single = paper("N-1", freeze_limits=limit(50_000), repeat_requests=one)

    assert [m.request["amount"] for m in plan(120_000, many).moves] == [50_000, 50_000, 20_000]
    assert [m.request["amount"] for m in plan(120_000, single).moves] == [50_000]


def test_money_that_is_already_requested_is_not_requested_twice():
    open_request = Past(rejected("").request, is_open=True)

    result = plan(30_000, paper("N-1"), past=[open_request])

    assert (result.moves, result.waiting) == ([], True)


@pytest.mark.parametrize(("clock", "channel"), [("23:29", None), ("23:30", "NIGHT"), ("05:59", "NIGHT"), ("06:00", None)])
def test_the_night_channel_follows_the_clock(clock, channel):
    window = {"quote": "q", "channel": "NIGHT", "from_time": "23:30", "until_time": "06:00"}
    now = datetime.combine(NOW.date(), datetime.strptime(clock, "%H:%M").time(), NOW.tzinfo)

    assert only_request(plan(30_000, paper("N-1", channels=[window]), now=now)).get("channel") == channel


# Freezes that are not final


def hold(amount: int = 15_000, status: str = "ACTIVE", kind: str = "TEMPORARY", minutes: int = 25) -> Hold:
    end = NOW + timedelta(minutes=minutes)
    return Hold("FZ-1", "NB-5", "NEON", amount, kind, status, ("TX-1",), end - timedelta(minutes=30), end)


def test_a_temporary_freeze_is_confirmed_at_once_when_it_can_be():
    request = only_request(plan(0, paper("N-T", **TEMPORARY), holds=[hold()], statement="ST-1"))

    assert request == {"type": CONFIRM, "freeze_id": "FZ-1", "basis": "N-T", "evidence": ["TX-1"]}


def test_without_the_police_report_it_is_renewed_before_it_ends_and_confirmed_when_the_report_comes():
    bank = paper("N-T", **TEMPORARY)
    early = plan(0, bank, holds=[hold(30_000)], statement="ST-1")
    late = plan(0, bank, holds=[hold(30_000, minutes=20)], statement="ST-1")
    proven = plan(0, bank, holds=[hold(30_000, minutes=20)], statement="ST-1", police_report="F-1")

    assert (early.moves, early.needs) == ([], {"POLICE_REPORT"})
    assert (only_request(late)["type"], only_request(late)["amount"]) == (REQUEST, 30_000)
    assert (only_request(proven)["type"], only_request(proven)["evidence"]) == (CONFIRM, ["TX-1", "F-1"])


def test_a_renewal_or_confirmation_on_its_way_is_not_repeated():
    bank = paper("N-T", **TEMPORARY)
    renewal = Past(only_request(plan(0, bank, holds=[hold(30_000, minutes=9)], statement="ST-1")), is_open=True)
    confirm = Past(only_request(plan(0, bank, holds=[hold()])), is_open=True)

    assert plan(0, bank, holds=[hold(30_000, minutes=9)], statement="ST-1", past=[renewal]).moves == []
    assert plan(0, bank, holds=[hold()], past=[confirm]).moves == []


def change(rules: DocumentRules | None) -> RuleChange:
    return RuleChange("NEON", "N-1", paper("N-9").document, rules)


def test_a_rule_change_confirms_the_freeze_again_under_the_new_document():
    under_review = hold(kind="PERMANENT", status="UNDER_REVIEW")
    new = paper("N-9", required_evidence=needs(REQUEST, "TRACE", "CALLER_STATEMENT")).rules

    def after(rules: DocumentRules | None, **known) -> Plan:
        book = RuleBook([paper("N-1")], NOW.date(), [change(rules)])
        return plan_theft(Situation(book, NOW, NOW + timedelta(hours=1), holds=[under_review], **known), [])

    unread, unproven, proven = after(None), after(new), after(new, statement="ST-1")

    assert (unread.moves, unread.waiting) == ([], True)
    assert (unproven.moves, unproven.needs) == ([], {"HOW_IT_HAPPENED"})
    assert only_request(proven) == {
        "type": CONFIRM, "freeze_id": "FZ-1", "basis": "N-9", "evidence": ["TX-1", "ST-1"]
    }  # fmt: skip


def test_a_final_freeze_needs_nothing():
    result = plan(0, paper("N-1"), holds=[hold(kind="PERMANENT")])

    assert (result.moves, result.waiting) == ([], False)
