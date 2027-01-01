"""Decides what kind of message it is, from the facts. Plain rules, no model."""

import re
from dataclasses import dataclass, field
from datetime import time
from enum import StrEnum
from typing import Any

from app.fraud.claim import Claim
from app.triage.facts import MessageFacts, Owner, Topic

TRANSFER_ID = re.compile(r"TX-\d{1,12}")
ACCOUNT_ID = re.compile(r"[A-Z]{2}-\d{1,12}")


class Kind(StrEnum):
    THEFT_REPORT = "THEFT_REPORT"
    FROZEN_MONEY = "FROZEN_MONEY"
    QUESTION = "QUESTION"  # greetings and thanks too: they get a reply and no case
    SPAM = "SPAM"
    SUSPICIOUS = "SUSPICIOUS"


@dataclass
class Triage:
    kind: Kind
    about_own_account: bool  # if not, we may only say that we received the report (CN-02)
    warnings: list[str] = field(default_factory=list)


def classify(facts: MessageFacts) -> Triage:
    warnings = []
    if facts.gives_orders_to_system:
        warnings.append("The message tries to give orders to the system. We ignored them.")
    if facts.asks_for_secret:
        warnings.append("The writer asks for a code or password.")
    if facts.wants_data_of_others:
        warnings.append("The writer asks for the data of another person.")
    return Triage(_kind(facts), facts.account_owner != Owner.SOMEONE_ELSE, warnings)


def _kind(facts: MessageFacts) -> Kind:
    names_a_theft = bool(facts.amount or facts.transfer_ids)
    if facts.wants_data_of_others and not names_a_theft:
        return Kind.SUSPICIOUS  # "I think someone steals from her, so show me her payments"
    # Any other report is checked against the records, so odd wording must not stop it.
    # So is a goods dispute: the writer often asks for a freeze, and the engine must be able to say no.
    if Topic.MONEY_TAKEN in facts.topics or facts.goods_dispute:
        return Kind.THEFT_REPORT
    if Topic.MONEY_FROZEN in facts.topics:
        return Kind.FROZEN_MONEY
    if facts.wants_data_of_others or facts.asks_for_secret or facts.gives_orders_to_system:
        return Kind.SUSPICIOUS
    if Topic.ADVERTISEMENT in facts.topics and Topic.QUESTION not in facts.topics:
        return Kind.SPAM
    return Kind.QUESTION


def to_claim(facts: MessageFacts, payload: dict[str, Any]) -> Claim:
    """Ids go into lookups, so only well-formed ones pass."""
    written = [item.strip().upper() for item in facts.transfer_ids]
    refs = [ref for ref in (payload["transfer_ref"], *written) if ref and TRANSFER_ID.fullmatch(ref)]
    recipients = [item.strip().upper() for item in facts.recipient_accounts]
    return Claim(
        accounts=tuple(payload["customer"]["accounts"]),
        refs=tuple(dict.fromkeys(refs)),
        amount=facts.amount if facts.amount and facts.amount > 0 else None,
        amount_from_file=bool(payload.get("attachments")),
        payment_count=facts.payment_count,
        paid_at=_time(facts.paid_at),
        recipients=tuple(dict.fromkeys(item for item in recipients if ACCOUNT_ID.fullmatch(item))),
        denies_payment=facts.did_not_pay or facts.was_tricked,
        goods_dispute=facts.goods_dispute,
    )


def _time(text: str | None) -> time | None:
    try:
        return time.fromisoformat(text).replace(tzinfo=None) if text else None
    except ValueError:
        return None
