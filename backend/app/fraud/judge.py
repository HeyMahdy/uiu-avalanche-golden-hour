"""Scores each account that the money reached, and says what to do with it and why."""

from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum

from app.fraud import thresholds as limits
from app.fraud.claim import Checked, Claim, Match, check_claim, earlier_dealings
from app.fraud.habits import income_tonight, is_above_habit, is_steady_business, tonight, usual_month
from app.fraud.records import CASH, Account, Records, Transfer
from app.fraud.trace import Held, Holding, Trace, trace_money


class Verdict(StrEnum):
    THEFT = "THEFT"
    NOT_THEFT = "NOT_THEFT"
    UNSURE = "UNSURE"


class Confidence(StrEnum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class Advice(StrEnum):
    FREEZE = "FREEZE"
    WATCH = "WATCH"  # part of the theft, but nothing is left in it
    ASK = "ASK"  # find out more first
    LEAVE = "LEAVE"


@dataclass(frozen=True)
class Reason:
    points: int
    text: str
    evidence: tuple[str, ...] = ()


@dataclass
class Judgement:
    """The decision about one account."""

    account_id: str
    bank: str
    hops: int
    advice: Advice
    confidence: Confidence
    score: int
    stolen_received: int
    stolen_left: int  # this caller's money that is still there
    amount_to_freeze: int
    evidence: list[str]  # transfers that reached the account, for a TRACE
    reasons_for: list[Reason]
    reasons_against: list[Reason]
    unknown: list[str]


@dataclass
class Assessment:
    """The decision about one report."""

    verdict: Verdict
    checked: Checked
    is_dispute: bool = False  # the caller bought something and is unhappy with it
    accounts: list[Judgement] = field(default_factory=list)
    trace: Trace = field(default_factory=Trace)
    linked_reports: dict[str, list[str]] = field(default_factory=dict)  # account -> other victims' payments
    cashed_out: int = 0


async def assess_report(
    records: Records,
    claim: Claim,
    as_of: datetime,
    known_thefts: list[Transfer] | None = None,
    freezes: Iterable[Held] = (),
) -> Assessment:
    """Judge a report of stolen money.

    `known_thefts` are payments already judged stolen in this run, and `freezes` are ours.
    """
    checked = await check_claim(records, claim, as_of)
    if not checked.payments:
        wrong = checked.match == Match.RECEIVED_BY_CALLER
        return Assessment(Verdict.NOT_THEFT if wrong else Verdict.UNSURE, checked, claim.goods_dispute)

    own = {payment.ref for payment in checked.payments}
    others = [payment for payment in known_thefts or [] if payment.ref not in own]
    trace = await trace_money(records, checked.payments + others, as_of, freezes)
    assessment = Assessment(Verdict.UNSURE, checked, claim.goods_dispute, trace=trace, cashed_out=trace.cashed_out(own))
    suspects: set[str] = set()
    for holding in sorted(trace.holdings.values(), key=lambda h: (h.hops, h.first_at)):
        carried = [step for step in holding.received if own & step.stolen.keys()]
        if not carried:
            continue  # only other victims' money came here
        linked = sorted({source for step in holding.received for source in step.stolen} - own)
        if linked:
            assessment.linked_reports[holding.account.id] = linked
        judgement = await _judge(records, claim, checked, holding, own, linked, suspects, trace, as_of)
        if judgement.score >= limits.FREEZE_SCORE:
            suspects.add(holding.account.id)
        assessment.accounts.append(judgement)
    assessment.verdict = _verdict(assessment.accounts, suspects)
    return assessment


async def judge_account(
    records: Records, claim: Claim, checked: Checked, holding: Holding, trace: Trace, as_of: datetime
) -> Judgement:
    """Judge one account on its own, without other reports."""
    own = {payment.ref for payment in checked.payments}
    return await _judge(records, claim, checked, holding, own, [], set(), trace, as_of)


def _verdict(accounts: list[Judgement], suspects: set[str]) -> Verdict:
    if suspects:
        return Verdict.THEFT
    first = [judgement for judgement in accounts if judgement.hops == 1]
    if first and all(judgement.advice == Advice.LEAVE for judgement in first):
        return Verdict.NOT_THEFT
    return Verdict.UNSURE


async def _judge(
    records: Records,
    claim: Claim,
    checked: Checked,
    holding: Holding,
    own: set[str],
    linked: list[str],
    suspects: set[str],
    trace: Trace,
    as_of: datetime,
) -> Judgement:
    account = holding.account
    carried = [step for step in holding.received if own & step.stolen.keys()]
    payers = [await records.account(step.from_account) for step in carried]
    reasons: list[Reason] = []
    unknown: list[str] = []

    reasons += _dealings(account, carried, payers, unknown)
    if holding.hops == 1:
        reasons += _caller(claim, checked, carried, payers)
    elif any(step.from_account in suspects for step in carried):
        reasons.append(Reason(limits.POINTS_FROM_SUSPECT, "The money came from an account that we judged to be in the theft."))
    reasons += _behaviour(holding, linked, as_of, unknown)
    reasons += _identity(account, trace, as_of)

    score = sum(reason.points for reason in reasons)
    left = holding.remaining(own)
    loose = holding.loose(own)
    free = loose if account.balance is None else max(0, min(loose, account.balance - account.frozen))
    if score >= limits.FREEZE_SCORE:
        advice = Advice.FREEZE if left else Advice.WATCH
    else:
        advice = Advice.ASK if score >= limits.ASK_SCORE else Advice.LEAVE
    return Judgement(
        account_id=account.id,
        bank=account.bank,
        hops=holding.hops,
        advice=advice,
        confidence=_confidence(score, unknown),
        score=score,
        stolen_received=sum(step.stolen.get(source, 0) for step in carried for source in own),
        stolen_left=left,
        amount_to_freeze=free if advice == Advice.FREEZE else 0,
        evidence=[step.ref for step in carried],
        reasons_for=[reason for reason in reasons if reason.points > 0],
        reasons_against=[reason for reason in reasons if reason.points < 0],
        unknown=unknown,
    )


def _confidence(score: int, unknown: list[str]) -> Confidence:
    if limits.ASK_SCORE <= score < limits.FREEZE_SCORE:
        return Confidence.LOW
    clear = score >= limits.SURE_SCORE or score < 0
    return Confidence.HIGH if clear and not unknown else Confidence.MEDIUM


def _dealings(account: Account, carried: list, payers: list[Account | None], unknown: list[str]) -> list[Reason]:
    earlier: dict[str, None] = {}
    could_be_hidden = False
    flagged_before = False
    for step, payer in zip(carried, payers, strict=True):
        for side, other in ((payer, account.id), (account, step.from_account)):
            if side is None:
                continue
            earlier |= dict.fromkeys(m.ref for m in earlier_dealings(side, other, step.at))
            flagged_before |= any(m.ref == step.ref and m.dealt_before for m in side.movements)
        could_be_hidden |= payer is None or (payer.history_is_cut and account.history_is_cut)
    refs = tuple(earlier)
    if len(refs) >= limits.OFTEN:
        return [Reason(limits.POINTS_DEALT_OFTEN, f"The two have dealt with each other {len(refs)} times before.", refs)]
    if refs or flagged_before:
        return [Reason(limits.POINTS_DEALT_BEFORE, "The two have dealt with each other on an earlier day.", refs)]
    if could_be_hidden:
        unknown.append("Older dealings between the two may exist: we read only the newest part of both histories.")
        return []
    return [Reason(limits.POINTS_NEVER_DEALT, "The two never dealt with each other before tonight.")]


def _caller(claim: Claim, checked: Checked, carried: list, payers: list[Account | None]) -> list[Reason]:
    reasons = []
    if claim.goods_dispute:
        reasons.append(Reason(limits.POINTS_GOODS_DISPUTE, "The caller describes a quarrel over goods or a service."))
    elif claim.denies_payment and checked.match == Match.FOUND:  # only the owner can say so
        reasons.append(Reason(limits.POINTS_CALLER_DENIES, "The caller says they did not make it or were tricked into it."))
    if checked.disagrees:
        reasons.append(Reason(limits.POINTS_STORY_WRONG, " ".join(checked.disagrees)))
    for step, payer in zip(carried, payers, strict=True):
        if payer is None:
            continue
        largest = max((m.amount for m in payer.movements if m.is_out and m.at < step.at - limits.TONIGHT), default=0)
        if step.amount >= limits.UNUSUAL_FOR_PAYER * largest:
            text = f"{step.amount:,} Tk is far more than the payer's largest earlier payment ({largest:,} Tk)."
            reasons.append(Reason(limits.POINTS_UNUSUAL_FOR_PAYER, text, (step.ref,)))
            break
    return reasons


def _behaviour(holding: Holding, linked: list[str], as_of: datetime, unknown: list[str]) -> list[Reason]:
    account = holding.account
    reasons = []
    if is_steady_business(account, as_of):
        text = f"It is a {account.type.lower()} account with a steady past, and tonight is normal for it (CN-03, 3)."
        reasons.append(Reason(limits.POINTS_STEADY_BUSINESS, text))
    usual = usual_month(account)
    if usual is None:
        unknown.append("The account has no earlier months to compare with.")
    elif is_above_habit(account, as_of):
        income = income_tonight(account, as_of)
        text = f"It received {income:,} Tk tonight. In a whole usual month it receives {usual:,} Tk."
        reasons.append(Reason(limits.POINTS_ABOVE_HABIT, text, (account.id,)))

    received = sum(sum(step.stolen.values()) for step in holding.received)
    passed = [step for step in holding.sent if step.at - holding.first_at <= limits.PASSED_ON_WITHIN]
    gone = sum(sum(step.stolen.values()) for step in passed)
    if received and gone >= limits.PASSED_ON_SHARE * received:
        cash = " as cash" if all(step.to_account == CASH for step in passed) else ""
        minutes = int((passed[-1].at - holding.first_at).total_seconds() // 60)
        text = f"{gone:,} of {received:,} Tk left again{cash} within {minutes} minutes."
        reasons.append(Reason(limits.POINTS_PASSED_ON, text, tuple(step.ref for step in passed)))
    if linked:
        text = f"Money from {len(linked)} other reported payment(s) is in the same account."
        reasons.append(Reason(limits.POINTS_REPORTED_BY_OTHERS, text, tuple(linked)))

    known = {step.ref for step in holding.received}
    strangers = [
        m
        for m in tonight(account, as_of)
        if not m.is_out
        and m.ref not in known
        and m.other != CASH
        and m.amount >= limits.STRANGER_AMOUNT
        and not (m.dealt_before or earlier_dealings(account, m.other, m.at))
    ]
    if len(strangers) >= limits.STRANGERS and not is_steady_business(account, as_of):
        text = f"{len(strangers)} other strangers sent it money tonight."
        reasons.append(Reason(limits.POINTS_STRANGERS, text, tuple(m.ref for m in strangers)))

    before = [m.at for m in account.movements if m.at < holding.first_at - limits.TONIGHT]
    if account.is_full and before and holding.first_at - before[-1] >= limits.ASLEEP:
        days = (holding.first_at - before[-1]).days
        reasons.append(Reason(limits.POINTS_WOKE_UP, f"It was not used for {days} days before tonight."))
    return reasons


def _identity(account: Account, trace: Trace, as_of: datetime) -> list[Reason]:
    reasons = []
    age = as_of.date() - account.opened
    if age <= limits.NEW_ACCOUNT:
        reasons.append(Reason(limits.POINTS_NEW_ACCOUNT, f"It was opened only {age.days} days ago."))
    if account.sim_changed and as_of - account.sim_changed <= limits.SIM_CHANGED:
        reasons.append(Reason(limits.POINTS_SIM_CHANGED, "The SIM of its phone was changed in the last 72 hours."))
    sharing = [
        other.account.id
        for other in trace.holdings.values()
        if account.phone and other.account.id != account.id and other.account.phone == account.phone
    ]
    if sharing:
        # The number itself is never written down: reasons are shown and logged.
        text = f"It has the same phone as {', '.join(sharing)}, where stolen money also went."
        reasons.append(Reason(limits.POINTS_SHARED_PHONE, text))
    return reasons
