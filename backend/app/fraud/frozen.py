"""Judges money that a bank has frozen, when the account's owner says that it is honest.

It is the same judgement as for a theft, turned around: would we freeze this payment today?
A release needs a clear no with a reason, such as earlier dealings, a story that fits the records, and no link to a known theft.
"""

from dataclasses import dataclass, field
from datetime import datetime

from app.fraud.claim import Checked, Claim, Match, earlier_dealings
from app.fraud.judge import Advice, Judgement, judge_account
from app.fraud.records import CASH, Account, Movement, Records, Transfer
from app.fraud.trace import trace_money


@dataclass
class FrozenAssessment:
    release: bool
    payment: Transfer | None = None  # the payment that was frozen
    judgement: Judgement | None = None
    reasons: list[str] = field(default_factory=list)  # why it must stay, beyond the judgement


async def assess_frozen(
    records: Records,
    account_id: str,
    amount: int,
    as_of: datetime,
    known_thefts: list[Transfer],
    says_regular_income: bool,
    traced_to: str | None = None,
) -> FrozenAssessment:
    """`traced_to` is the payment behind the freeze, when the freeze is our own."""
    account = await records.account(account_id)
    movement = _frozen_payment(account, amount, traced_to) if account else None
    if account is None or movement is None:
        return FrozenAssessment(False, reasons=["No payment in the records explains the frozen amount."])
    if movement.other in (None, CASH):
        return FrozenAssessment(False, reasons=["The records do not show who sent the frozen money."])

    payment = Transfer(movement.ref, movement.at, movement.amount, movement.other, account.id, movement.memo)
    result = FrozenAssessment(False, payment)
    stolen = await trace_money(records, known_thefts, as_of)
    if any(step.ref == payment.ref for step in stolen.steps):
        result.reasons.append("A victim reported this money as stolen tonight.")
    if says_regular_income and not earlier_dealings(account, payment.from_account, payment.at):
        result.reasons.append("The customer says it is regular income, but this payer never paid the account before.")

    trace = await trace_money(records, [payment], as_of)
    checked = Checked(Match.SOMEONE_ELSES, [payment])
    claim = Claim(accounts=(payment.from_account,))
    result.judgement = await judge_account(records, claim, checked, trace.holdings[account.id], trace, as_of)
    if result.judgement.advice != Advice.LEAVE or not result.judgement.reasons_against:
        result.reasons.append("The records do not show clearly that this is honest money.")
    result.release = not result.reasons
    return result


def _frozen_payment(account: Account, amount: int, traced_to: str | None) -> Movement | None:
    """The newest payment in of exactly the frozen amount, otherwise the smallest one that covers it."""
    incoming = [m for m in account.movements if not m.is_out]
    if traced_to:
        return next((m for m in incoming if m.ref == traced_to), None)
    exact = [m for m in incoming if m.amount == amount]
    if exact:
        return exact[-1]
    return min((m for m in incoming if m.amount > amount), key=lambda m: m.amount, default=None)
