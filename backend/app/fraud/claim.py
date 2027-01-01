"""Finds the payments that a caller means, and checks what they say against the bank's records."""

from dataclasses import dataclass, field, replace
from datetime import datetime, time, timedelta
from enum import StrEnum
from itertools import combinations, product

from app.fraud import thresholds as limits
from app.fraud.records import CASH, Account, Movement, Records, Transfer

LOOK_ALIKES = {"8": "84", "9": "97"}  # in a scan the Bangla 4 (৪) is easily read as 8, and the Bangla 7 (৭) as 9
MAX_RELATED = 12  # keeps the number of combinations small


@dataclass(frozen=True)
class Claim:
    """What the caller says, already reduced to facts."""

    accounts: tuple[str, ...]  # the caller's own, from the login, so always true
    refs: tuple[str, ...] = ()
    amount: int | None = None
    amount_from_file: bool = False  # perhaps misread
    payment_count: int | None = None
    paid_at: time | None = None  # city time
    recipients: tuple[str, ...] = ()  # account ids that the caller names as the receiver
    denies_payment: bool = False  # did not make it, or was tricked into it
    goods_dispute: bool = False


class Match(StrEnum):
    FOUND = "FOUND"
    SOMEONE_ELSES = "SOMEONE_ELSES"  # the payment left an account that is not the caller's
    RECEIVED_BY_CALLER = "RECEIVED_BY_CALLER"
    UNCLEAR = "UNCLEAR"  # several payments fit
    NOT_FOUND = "NOT_FOUND"


@dataclass
class Checked:
    match: Match
    payments: list[Transfer] = field(default_factory=list)
    agrees: list[str] = field(default_factory=list)
    disagrees: list[str] = field(default_factory=list)
    unknown: list[str] = field(default_factory=list)


async def check_claim(records: Records, claim: Claim, as_of: datetime) -> Checked:
    checked = await _check(records, claim, as_of)
    if not claim.amount_from_file or claim.amount is None or not _is_amount_wrong(claim, checked):
        return checked
    corrected = []
    for amount in readings(claim.amount) - {claim.amount}:
        other = await _check(records, replace(claim, amount=amount), as_of)
        if other.match == Match.FOUND and sum(payment.amount for payment in other.payments) == amount:
            other.unknown.append(f"The amount in the file is hard to read: {claim.amount:,} or {amount:,} Tk.")
            corrected.append(other)
    return corrected[0] if len(corrected) == 1 else checked


def _is_amount_wrong(claim: Claim, checked: Checked) -> bool:
    if checked.match == Match.FOUND:
        return not is_about(sum(payment.amount for payment in checked.payments), claim.amount)
    return checked.match == Match.NOT_FOUND


def readings(amount: int) -> set[int]:
    """What an amount in a scan can mean."""
    return {int("".join(digits)) for digits in product(*(LOOK_ALIKES.get(digit, digit) for digit in str(amount)))}


async def _check(records: Records, claim: Claim, as_of: datetime) -> Checked:
    named, missing = [], []
    for ref in dict.fromkeys(claim.refs):
        transfer = await records.transfer(ref)
        if transfer is None:
            missing.append(ref)
        else:
            named.append(transfer)
    checked = await _check_named(records, claim, named) if named else await _search(records, claim, as_of)
    checked.disagrees += [f"There is no transfer {ref}." for ref in missing]
    if checked.payments:
        _check_details(claim, checked)
    return checked


async def _check_named(records: Records, claim: Claim, named: list[Transfer]) -> Checked:
    first = named[0]
    if first.from_account not in claim.accounts:
        if first.to_account in claim.accounts:
            return Checked(
                Match.RECEIVED_BY_CALLER,
                disagrees=[f"{first.ref} brought money to the caller and did not take it."],
            )
        return Checked(
            Match.SOMEONE_ELSES,
            payments=[first],
            unknown=[f"{first.ref} left {first.from_account}, which is not the caller's account."],
        )
    payments = [transfer for transfer in named if transfer.from_account in claim.accounts]
    checked = Checked(Match.FOUND, payments, agrees=[f"{t.ref} exists and left the caller's account." for t in payments])
    total = sum(transfer.amount for transfer in payments)
    if is_about(total, claim.amount):
        checked.agrees.append(f"The amount fits: {total:,} Tk.")
        return checked

    more = await _rest_of_theft(records, claim, payments)
    if more:
        checked.payments = sorted(payments + more, key=lambda transfer: transfer.at)
        refs = ", ".join(transfer.ref for transfer in more)
        checked.agrees.append(f"The caller named only part of it. {refs} left in the same half hour, also to strangers.")
    total = sum(transfer.amount for transfer in checked.payments)
    if claim.amount is None:
        checked.unknown.append("The caller did not say how much was taken.")
    elif not is_about(total, claim.amount):
        checked.disagrees.append(f"The caller says {claim.amount:,} Tk, but the records show {total:,} Tk.")
    return checked


def _check_details(claim: Claim, checked: Checked) -> None:
    """Compare the time and the receiver, where the caller gave them."""
    if claim.paid_at is not None:
        when = checked.payments[0].at
        gap = abs(datetime.combine(when.date(), claim.paid_at, when.tzinfo) - when)
        if min(gap, timedelta(days=1) - gap) <= limits.TIME_TOLERANCE:
            checked.agrees.append(f"The time fits: {when:%H:%M}.")
        else:
            checked.disagrees.append(f"The caller says {claim.paid_at:%H:%M}, but the records show {when:%H:%M}.")
    receivers = {payment.to_account for payment in checked.payments}
    wrong = [account for account in claim.recipients if account not in receivers and account not in claim.accounts]
    if claim.recipients and not wrong:
        checked.agrees.append("The receiver fits.")
    elif wrong:
        checked.disagrees.append(f"The caller names {', '.join(wrong)}, but the money went to {', '.join(receivers)}.")


async def _rest_of_theft(records: Records, claim: Claim, named: list[Transfer]) -> list[Transfer]:
    """Payments that the caller left out: same account, same half hour, to people never paid before."""
    missing_amount = None if claim.amount is None else claim.amount - sum(t.amount for t in named)
    missing_count = None if claim.payment_count is None else claim.payment_count - len(named)
    if (missing_amount or 0) <= 0 and (missing_count or 0) <= 0:
        return []
    account = await records.account(named[0].from_account)
    if account is None:
        return []
    refs = {transfer.ref for transfer in named}
    nearby = [
        movement
        for movement in account.movements
        if movement.is_out
        and movement.ref not in refs
        and abs(movement.at - named[0].at) <= limits.SAME_THEFT
        and not earlier_dealings(account, movement.other, movement.at)
        and movement.amount > limits.SMALL_SHARE * named[0].amount
    ][:MAX_RELATED]
    if missing_amount is not None:
        chosen = _adding_up_to(nearby, missing_amount, claim.amount or 0)
    else:
        chosen = nearby if len(nearby) == missing_count else []
    return [await _as_transfer(records, account, movement) for movement in chosen]


async def _search(records: Records, claim: Claim, as_of: datetime) -> Checked:
    """The caller named no transfer, so look for tonight's payments that fit the story."""
    if claim.amount is None:
        return Checked(Match.NOT_FOUND, unknown=["The caller named no transfer and no amount."])
    options: list[list[Transfer]] = []
    for account_id in claim.accounts:
        account = await records.account(account_id)
        if account is None:
            continue
        tonight = [m for m in account.movements if m.is_out and as_of - limits.TONIGHT <= m.at <= as_of]
        single = [[m] for m in tonight if is_about(m.amount, claim.amount)]
        if not single:
            strangers = [m for m in tonight if not earlier_dealings(account, m.other, m.at)][-MAX_RELATED:]
            several = _adding_up_to(strangers, claim.amount, claim.amount)
            single = [several] if several else []
        options += [[await _as_transfer(records, account, movement) for movement in group] for group in single]
    if not options:
        return Checked(Match.NOT_FOUND, disagrees=[f"No payment of {claim.amount:,} Tk left the caller's accounts tonight."])
    if len(options) > 1:
        refs = ", ".join(transfer.ref for group in options for transfer in group)
        return Checked(Match.UNCLEAR, unknown=[f"Several payments fit the story: {refs}."])
    refs = ", ".join(transfer.ref for transfer in options[0])
    return Checked(Match.FOUND, options[0], agrees=[f"The caller named no transfer. {refs} fits the amount."])


def _adding_up_to(movements: list[Movement], amount: int, claimed: int) -> list[Movement]:
    """The smallest group with this sum. Nothing if two groups fit equally well."""
    for size in range(1, len(movements) + 1):
        fitting = [
            list(group)
            for group in combinations(movements, size)
            if abs(sum(m.amount for m in group) - amount) <= limits.AMOUNT_TOLERANCE * claimed
        ]
        if fitting:
            return fitting[0] if len(fitting) == 1 else []
    return []


def is_about(amount: int, claimed: int | None) -> bool:
    return claimed is not None and abs(amount - claimed) <= limits.AMOUNT_TOLERANCE * claimed


async def _as_transfer(records: Records, account: Account, movement: Movement) -> Transfer:
    if movement.other is None and (transfer := await records.transfer(movement.ref)):
        return transfer  # an unconnected bank does not name the receiver, but the transfer does
    return Transfer(movement.ref, movement.at, movement.amount, account.id, movement.other or "", movement.memo)


def earlier_dealings(account: Account, other: str | None, before: datetime) -> list[Movement]:
    """Transfers between the two on earlier days. Tonight's do not count: they may be the theft."""
    if other is None or other == CASH:
        return []
    return [m for m in account.movements if m.other == other and m.at < before - limits.TONIGHT]
