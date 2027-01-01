"""Build step 7. Each story is invented; the engine sees only records and the claim."""

from types import SimpleNamespace

import pytest
from town import NOW, Town, TownRecords, ago

from app.cases.theft import TheftWork
from app.fraud.claim import Claim, Match
from app.fraud.judge import Advice, Assessment, Confidence, Judgement, Verdict, assess_report
from app.fraud.records import CASH


@pytest.fixture
def town() -> Town:
    town = Town()
    town.account("BC-10", start=90_000)
    town.pay("BC-10", "BC-99", 1_200, ago(days=20), "electricity")
    return town


async def assess(town: Town, *refs: str, accounts=("BC-10",), known=(), **said) -> Assessment:
    claim = Claim(accounts=accounts, refs=refs, **({"denies_payment": True} | said))
    thefts = [await town.transfer(ref) for ref in known]
    return await assess_report(TownRecords(town), claim, NOW, thefts)


def judged(assessment: Assessment, account_id: str) -> Judgement:
    return next(judgement for judgement in assessment.accounts if judgement.account_id == account_id)


# Real theft


async def test_real_theft_is_followed_through_the_mule_and_the_money_that_is_left_is_frozen(town):
    town.account("NB-20", "STUDENT", usual=6_000, start=400)
    town.account("DW-30", usual=15_000, start=900)
    theft = town.pay("BC-10", "NB-20", 64_000, ago(minutes=40))
    onward = town.pay("NB-20", "DW-30", 41_000, ago(minutes=36))
    town.pay("NB-20", CASH, 20_000, ago(minutes=34))

    result = await assess(town, theft, amount=64_000)

    assert result.verdict == Verdict.THEFT
    assert result.cashed_out == 20_000
    mule, last = judged(result, "NB-20"), judged(result, "DW-30")
    assert (mule.advice, mule.stolen_left, mule.amount_to_freeze) == (Advice.FREEZE, 3_000, 3_000)
    assert (last.advice, last.amount_to_freeze, last.evidence) == (Advice.FREEZE, 41_000, [onward])


async def test_an_emptied_mule_is_watched_and_not_frozen(town):
    town.account("NB-20", "STUDENT", usual=6_000, start=400)
    theft = town.pay("BC-10", "NB-20", 30_000, ago(minutes=40))
    town.pay("NB-20", CASH, 30_000, ago(minutes=30))

    mule = judged(await assess(town, theft, amount=30_000), "NB-20")

    assert (mule.advice, mule.confidence, mule.amount_to_freeze) == (Advice.WATCH, Confidence.HIGH, 0)


async def test_the_trail_goes_on_through_a_bank_that_is_not_connected(town):
    town.account("SK-20", usual=5_000, limited=True)
    town.account("OH-30", usual=5_000, start=0)
    theft = town.pay("BC-10", "SK-20", 25_000, ago(minutes=40))
    town.pay("SK-20", "OH-30", 25_000, ago(minutes=35))

    result = await assess(town, theft, amount=25_000)

    assert judged(result, "OH-30").amount_to_freeze == 25_000
    assert any("does not show the balance" in note for note in result.trace.notes)


async def test_never_freezes_more_than_is_free_in_the_account(town):
    town.account("NB-20", usual=6_000, start=0, frozen=12_000)
    theft = town.pay("BC-10", "NB-20", 30_000, ago(minutes=5))

    mule = judged(await assess(town, theft, amount=30_000), "NB-20")

    assert (mule.stolen_left, mule.amount_to_freeze) == (30_000, 18_000)


async def test_a_sim_change_alone_proves_nothing(town):
    town.account("NB-20", usual=60_000, sim_changed=ago(hours=5))
    payment = town.pay("BC-10", "NB-20", 1_000, ago(minutes=5))

    result = await assess(town, payment, amount=1_000)

    assert judged(result, "NB-20").advice != Advice.FREEZE


async def test_money_sent_back_to_the_victim_is_not_followed(town):
    town.account("NB-20", usual=6_000, start=0)
    theft = town.pay("BC-10", "NB-20", 30_000, ago(minutes=40))
    town.pay("NB-20", "BC-10", 30_000, ago(minutes=20))

    assert [judgement.account_id for judgement in (await assess(town, theft, amount=30_000)).accounts] == ["NB-20"]


# False claim


async def test_false_claim_about_a_regular_partner_is_refused(town):
    town.account("DW-50", usual=40_000)
    for days in (90, 60, 30):
        town.pay("BC-10", "DW-50", 9_000, ago(days=days), "rent")
    payment = town.pay("BC-10", "DW-50", 9_500, ago(minutes=30), "rent")

    result = await assess(town, payment, amount=9_500)

    landlord = judged(result, "DW-50")
    assert result.verdict == Verdict.NOT_THEFT
    assert (landlord.advice, landlord.amount_to_freeze) == (Advice.LEAVE, 0)
    assert len(landlord.reasons_against[0].evidence) == 3


async def test_false_claim_about_money_that_the_caller_received(town):
    town.account("DW-50")
    payment = town.pay("DW-50", "BC-10", 9_500, ago(minutes=30))

    result = await assess(town, payment, amount=9_500)

    assert (result.verdict, result.checked.match) == (Verdict.NOT_THEFT, Match.RECEIVED_BY_CALLER)


async def test_false_claim_about_a_payment_that_does_not_exist(town):
    result = await assess(town, "TX-777", amount=50_000)

    assert (result.verdict, result.checked.match, result.accounts) == (Verdict.UNSURE, Match.NOT_FOUND, [])
    assert "There is no transfer TX-777." in result.checked.disagrees


async def test_wrong_amount_time_and_receiver_are_written_down_and_count_against_the_caller(town):
    town.account("NB-20", usual=60_000)
    payment = town.pay("BC-10", "NB-20", 5_000, ago(minutes=30))

    result = await assess(
        town, payment, amount=70_000, paid_at=ago(hours=9).time(), recipients=("DW-1",)
    )

    assert len(result.checked.disagrees) == 3
    assert sum(reason.points for reason in judged(result, "NB-20").reasons_against) < 0


# Goods dispute


async def test_goods_dispute_with_a_shop_freezes_nothing_and_does_not_follow_its_suppliers(town):
    town.account("OH-60", "BUSINESS", usual=400_000, start=250_000)
    town.account("OH-61", usual=1_000)
    payment = town.pay("BC-10", "OH-60", 22_000, ago(minutes=50), "sofa")
    town.pay("OH-60", "OH-61", 150_000, ago(minutes=10), "wood")

    result = await assess(town, payment, amount=22_000, denies_payment=False, goods_dispute=True)

    assert result.verdict == Verdict.NOT_THEFT
    assert [(j.account_id, j.advice) for j in result.accounts] == [("OH-60", Advice.LEAVE)]


async def test_an_honest_shop_stays_free_when_the_buyer_hides_the_dispute(town):
    town.account("OH-60", "BUSINESS", usual=400_000, start=250_000)
    payment = town.pay("BC-10", "OH-60", 22_000, ago(minutes=50), "sofa")

    result = await assess(town, payment, amount=22_000)

    assert (result.verdict, judged(result, "OH-60").advice) == (Verdict.NOT_THEFT, Advice.LEAVE)


async def test_goods_dispute_with_a_private_seller_is_not_a_theft(town):
    town.account("OH-60", usual=8_000)
    payment = town.pay("BC-10", "OH-60", 15_000, ago(minutes=50), "used phone")

    result = await assess(town, payment, amount=15_000, denies_payment=False, goods_dispute=True)

    assert judged(result, "OH-60").advice != Advice.FREEZE


# Someone else's account


async def test_a_payment_from_someone_elses_account_is_marked_and_the_callers_word_gives_no_points(town):
    town.account("DW-70")
    town.account("NB-20", usual=60_000)
    payment = town.pay("DW-70", "NB-20", 3_000, ago(minutes=30))

    result = await assess(town, payment, amount=3_000)

    assert result.checked.match == Match.SOMEONE_ELSES
    assert not any("caller says" in reason.text for reason in result.accounts[0].reasons_for)
    assert result.verdict != Verdict.THEFT


async def test_a_son_who_names_no_transfer_does_not_touch_his_own_payments(town):
    town.pay("BC-10", "BC-99", 500, ago(hours=2))

    result = await assess(town, amount=85_000)

    assert (result.checked.match, result.accounts) == (Match.NOT_FOUND, [])


# Stolen and honest money in one account


async def test_only_the_stolen_part_of_a_mixed_account_is_frozen(town):
    town.account("NB-20", usual=9_000, start=14_000)
    town.account("NB-21", usual=30_000)
    theft = town.pay("BC-10", "NB-20", 40_000, ago(minutes=40))
    town.pay("NB-21", "NB-20", 2_500, ago(minutes=30))
    town.pay("NB-20", "BC-99", 600, ago(minutes=20), "electricity")

    result = await assess(town, theft, amount=40_000)

    assert judged(result, "NB-20").amount_to_freeze == 40_000
    assert result.trace.holdings["NB-20"].honest == 14_000 + 2_500 - 600
    assert "BC-99" not in result.trace.holdings


async def test_a_payment_larger_than_the_stolen_money_carries_only_the_stolen_part(town):
    town.account("NB-20", usual=5_000, start=30_000)
    town.account("DW-30", usual=5_000, start=0)
    theft = town.pay("BC-10", "NB-20", 20_000, ago(minutes=40))
    town.pay("NB-20", "DW-30", 45_000, ago(minutes=35))

    result = await assess(town, theft, amount=20_000)

    last = judged(result, "DW-30")
    assert (last.stolen_received, last.amount_to_freeze) == (20_000, 20_000)
    assert result.trace.holdings["NB-20"].honest == 5_000
    assert result.trace.holdings["DW-30"].honest == 25_000


async def test_an_earlier_partner_of_the_mule_is_paid_with_honest_money(town):
    town.account("NB-20", usual=5_000, start=10_000)
    town.account("DW-40", usual=5_000)
    town.pay("NB-20", "DW-40", 4_000, ago(days=30), "rent")
    theft = town.pay("BC-10", "NB-20", 20_000, ago(minutes=40))
    town.pay("NB-20", "DW-40", 4_000, ago(minutes=30), "rent")

    result = await assess(town, theft, amount=20_000)

    assert [judgement.account_id for judgement in result.accounts] == ["NB-20"]
    assert judged(result, "NB-20").stolen_left == 20_000


# Several victims


async def test_several_victims_each_get_only_their_own_money(town):
    town.account("DW-11", start=50_000)
    town.account("NB-20", usual=25_000, start=0)
    first = town.pay("DW-11", "NB-20", 9_000, ago(minutes=50))
    second = town.pay("BC-10", "NB-20", 16_000, ago(minutes=40))
    town.pay("NB-20", CASH, 8_500, ago(minutes=30))  # the first victim's money, less a commission

    result = await assess(town, second, amount=16_000, known=[first])

    mule = judged(result, "NB-20")
    assert result.linked_reports == {"NB-20": [first]}
    assert (mule.stolen_left, mule.amount_to_freeze, result.cashed_out) == (16_000, 16_000, 0)
    assert any(first in reason.evidence for reason in mule.reasons_for)


async def test_a_payout_of_the_size_of_one_victims_money_is_that_money(town):
    town.account("DW-11", start=50_000)
    town.account("NB-20", usual=25_000, start=0)
    first = town.pay("DW-11", "NB-20", 9_000, ago(minutes=50))
    second = town.pay("BC-10", "NB-20", 16_000, ago(minutes=40))
    town.pay("NB-20", CASH, 15_200, ago(minutes=30))  # the newer money, less a commission

    result = await assess(town, second, amount=16_000, known=[first])

    assert (judged(result, "NB-20").stolen_left, result.cashed_out) == (800, 15_200)


async def test_another_victim_turns_an_unclear_report_into_a_theft(town):
    town.account("DW-11", start=50_000)
    town.account("NB-20", usual=60_000)
    first = town.pay("DW-11", "NB-20", 1_100, ago(minutes=50))
    second = town.pay("BC-10", "NB-20", 1_000, ago(minutes=40))

    alone = await assess(town, second, amount=1_000)
    together = await assess(town, second, amount=1_000, known=[first])

    assert (alone.verdict, together.verdict) == (Verdict.UNSURE, Verdict.THEFT)


# Which payments does the caller mean?


async def test_the_rest_of_a_theft_is_found_when_the_caller_names_one_of_several_payments(town):
    for name in ("NB-20", "DW-30"):
        town.account(name, usual=5_000, start=0)
    named = town.pay("BC-10", "NB-20", 21_000, ago(minutes=40))
    hidden = town.pay("BC-10", "DW-30", 13_000, ago(minutes=38))
    town.pay("BC-10", "BC-99", 1_200, ago(minutes=37), "electricity")

    by_sum = await assess(town, named, amount=34_000)
    by_count = await assess(town, named, payment_count=2)

    for result in (by_sum, by_count):
        assert [payment.ref for payment in result.checked.payments] == [named, hidden]


async def test_a_payment_without_an_id_is_found_by_its_amount_or_left_open_when_two_fit(town):
    town.account("NB-20", usual=5_000)
    first = town.pay("BC-10", "NB-20", 7_000, ago(minutes=40))
    assert [payment.ref for payment in (await assess(town, amount=7_000)).checked.payments] == [first]

    town.pay("BC-10", "BC-99", 7_000, ago(minutes=30))
    assert (await assess(town, amount=7_000)).checked.match == Match.UNCLEAR


@pytest.mark.parametrize("names_it", [True, False])
async def test_an_amount_misread_in_a_scan_is_corrected_by_the_records(town, names_it):
    town.account("NB-20", usual=5_000, start=0)
    ref = town.pay("BC-10", "NB-20", 47_500, ago(minutes=40))

    found = await assess(town, *([ref] if names_it else []), amount=89_500, amount_from_file=True)

    assert found.verdict == (await assess(town, ref, amount=47_500)).verdict
    assert ([payment.ref for payment in found.checked.payments], found.checked.disagrees) == ([ref], [])
    assert any("hard to read" in text for text in found.checked.unknown)


async def test_an_amount_is_not_bent_to_fit(town):
    town.account("NB-20", usual=5_000, start=0)
    town.pay("BC-10", "NB-20", 47_500, ago(minutes=40))
    assert (await assess(town, amount=87_500)).checked.match == Match.NOT_FOUND  # typed, so it means what it says
    assert (await assess(town, amount=57_500, amount_from_file=True)).checked.match == Match.NOT_FOUND

    town.pay("BC-10", "NB-20", 87_500, ago(minutes=30))
    [payment] = (await assess(town, amount=87_500, amount_from_file=True)).checked.payments
    assert payment.amount == 87_500  # the reading that fits as it stands comes first


@pytest.mark.parametrize(("read", "counts"), [(47_500, True), (87_500, True), (57_500, False), (None, False)])
def test_a_scanned_police_report_counts_when_its_amount_can_be_the_payment(read, counts):
    payment = SimpleNamespace(ref="TX-1", amount=47_500)
    answer = SimpleNamespace(
        info="POLICE_REPORT", attachments=[{"id": "F-1"}], facts={"amount": read, "transfer_ids": []}
    )
    work = SimpleNamespace(evidence=[answer])
    found = TheftWork._police_report(work, SimpleNamespace(checked=SimpleNamespace(payments=[payment])))
    assert found == ("F-1" if counts else None)
