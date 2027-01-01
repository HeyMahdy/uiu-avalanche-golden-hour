"""The report to the bank. Written by code from the records, so every word of it can be checked."""

from app.fraud.frozen import FrozenAssessment
from app.fraud.judge import Assessment, Judgement
from app.models import Action, Case, Freeze, Message


def theft_report(
    case: Case,
    messages: list[Message],
    result: Assessment,
    freezes: list[Freeze],
    actions: list[Action],
    unsure: list[str],
    outcome: str,
) -> str:
    lines = [f"{case.city_case_id}: {outcome}. Reported in {_ids(messages)}."]
    for payment in result.checked.payments:
        lines.append(
            f"Payment {payment.ref} at {payment.at:%H:%M}: {payment.amount:,} Tk from {payment.from_account} "
            f"to {payment.to_account}."
        )
    lines += _list("Claim and records agree", result.checked.agrees)
    lines += _list("Claim and records differ", result.checked.disagrees)
    if result.accounts:
        lines += ["", "Accounts that the money reached:"]
        lines += [_account(judgement) for judgement in result.accounts]
    if result.cashed_out:
        lines.append(f"Taken out as cash: {result.cashed_out:,} Tk.")
    for account, refs in result.linked_reports.items():
        lines.append(f"{account} also received money from other reported thefts: {', '.join(refs)}.")
    if freezes:
        lines += ["", "Freezes:"]
        for freeze in freezes:
            until = f", ends {freeze.expires_at:%H:%M}" if freeze.expires_at and freeze.kind == "TEMPORARY" else ""
            lines.append(
                f"- {freeze.freeze_id}: {freeze.amount:,} Tk in {freeze.account_id} ({freeze.bank}), {freeze.kind}, "
                f"{freeze.status}{until}. Basis {freeze.basis}, evidence {', '.join(freeze.evidence)}."
            )
    rejected = [
        f"{a.type} {a.request.get('account_id') or a.request.get('freeze_id')}: {(a.result or {}).get('reason')}"
        for a in actions
        if (a.result or {}).get("status") in ("REJECTED", "REFUSED")
    ]
    lines += _list("Rejected by banks", rejected)
    lines += _list("Not certain", unsure)
    return "\n".join(lines)


def release_report(
    case: Case, messages: list[Message], freeze: dict, result: FrozenAssessment, outcome: str, notes: list[str]
) -> str:
    lines = [
        f"{case.city_case_id}: {outcome}. {_ids(messages)} asks to release {freeze['freeze_id']}, "
        f"{freeze['amount']:,} Tk in {freeze['account_id']}. The writer owns the account."
    ]
    if result.payment:
        payment = result.payment
        lines.append(f"The frozen payment is {payment.ref}: {payment.amount:,} Tk from {payment.from_account}.")
    if result.judgement:
        lines.append(_account(result.judgement))
    lines += _list("Reasons to keep the freeze", result.reasons)
    lines += _list("Notes", notes)
    return "\n".join(lines)


def _account(judgement: Judgement) -> str:
    reasons = [f"  + {reason.text}" for reason in judgement.reasons_for]
    reasons += [f"  - {reason.text}" for reason in judgement.reasons_against]
    head = (
        f"- {judgement.account_id} ({judgement.bank}): received {judgement.stolen_received:,} Tk of it, "
        f"{judgement.stolen_left:,} Tk still there. {judgement.advice}, score {judgement.score}, "
        f"confidence {judgement.confidence}."
    )
    return "\n".join([head, *reasons])


def _list(title: str, items: list[str]) -> list[str]:
    unique = list(dict.fromkeys(items))
    return ["", f"{title}:", *(f"- {item}" for item in unique)] if unique else []


def _ids(messages: list[Message]) -> str:
    return ", ".join(message.message_id for message in messages)
