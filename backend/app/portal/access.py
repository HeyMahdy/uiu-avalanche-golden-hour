"""What a bank may see of a case. The server decides here, and the page only shows what it gets.

A case can cross banks, so there are two questions. Does the case concern the bank at all (`concerns`)? And which
parts of it (`Sight`)?

- The customer's bank, whose account the money left, follows the money everywhere: account ids, amounts and freezes.
  It does not see why another bank's account looked bad, because that quotes the account's history.
- A receiving bank sees everything about its own accounts, and nothing about the victim's story or about the share
  that went to other banks.
- A linked case is named only to a bank that may see that case and the account they share. Others learn only that
  there is one more victim.
- The bank of somebody who wrote for another person sees only that message and our reply, and not how it ended.

Anything that this file does not know stays hidden.
"""

import re
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import ColumnElement, cast, func, or_, select
from sqlalchemy.dialects.postgresql import JSONPATH

from app.banks import NAMES, PREFIXES, bank_of
from app.models import Assessment, Case, CaseKind, CaseMessage, CaseStep, Freeze, Message, Reply, Run
from app.portal.wording import OUTCOMES, MATCHES, VERDICTS, answer_title, freeze_title, request_title

PAYER_HISTORY = re.compile(r"the payer's largest earlier payment \([\d,]+ Tk\)")


def concerns(bank: str) -> ColumnElement[bool]:
    """The SQL condition for the cases of a bank. Every query of the bank portal starts from it."""
    decided = select(CaseMessage.case_pk).join(Assessment, Assessment.message_pk == CaseMessage.message_pk)
    paid_from = cast(f'$[*].from_account ? (@ starts with "{PREFIXES[bank]}-")', JSONPATH)
    return or_(
        Case.id.in_(
            select(CaseMessage.case_pk)
            .join(Message, Message.id == CaseMessage.message_pk)
            .where(Message.payload["bank"].astext == bank)
        ),
        Case.id.in_(decided.where(Assessment.details["accounts"].contains([{"bank": bank}]))),
        Case.id.in_(decided.where(func.jsonb_path_exists(Assessment.payments, paid_from))),
        Case.id.in_(select(Freeze.case_pk).where(Freeze.bank == bank)),
    )


@dataclass
class CaseFile:
    """All records of one case."""

    case: Case
    run: Run
    messages: list[Message]
    assessment: Assessment | None  # the newest decision about a theft
    freezes: list[Freeze]
    cost: Decimal | None
    steps: list[CaseStep] = field(default_factory=list)
    replies: list[Reply] = field(default_factory=list)

    def writer(self) -> Message:
        """The person whose case it is: the owner of the money, if that person wrote."""
        return next((m for m in self.messages if (m.triage or {}).get("about_own_account", True)), self.messages[0])

    def customer_bank(self) -> str:
        if self.assessment and self.assessment.payments:
            return bank_of(self.assessment.payments[0]["from_account"]) or self.writer().payload["bank"]
        return self.writer().payload["bank"]

    def accounts(self) -> list[dict[str, Any]]:
        return self.assessment.details["accounts"] if self.assessment else []

    def account_of_freeze(self, freeze_id: str) -> str | None:
        found = {freeze.freeze_id: freeze.account_id for freeze in self.freezes}
        if self.case.kind == CaseKind.FROZEN_MONEY:  # a freeze that the customer complains about can be older than us
            found |= {s.details.get("freeze_id"): s.details.get("account_id") for s in self.steps if s.key == "opened"}
        return found.get(freeze_id)


class Role(StrEnum):
    ADMIN = "ADMIN"
    CUSTOMER_BANK = "CUSTOMER_BANK"
    RECEIVING_BANK = "RECEIVING_BANK"
    WRITER_BANK = "WRITER_BANK"


NOTES = {
    Role.ADMIN: "You see the whole record, except who the customer is.",
    Role.CUSTOMER_BANK: (
        "Your customer's money is at stake, so you can follow it to every bank. Why an account at another bank looked "
        "suspicious is shown only to that bank, because it describes another person's account."
    ),
    Role.RECEIVING_BANK: (
        "Stolen money reached your bank. You see everything about your own accounts. The victim's story, and money "
        "that went to other banks, stay with the customer's bank."
    ),
    Role.WRITER_BANK: (
        "Your customer wrote about somebody else's account. You see that message and our reply. The rest belongs to "
        "the bank of the account's owner."
    ),
}


@dataclass(frozen=True)
class Sight:
    """One pair of eyes on one case. `bank` is None for the admin."""

    bank: str | None
    role: Role

    @classmethod
    def of(cls, file: CaseFile, bank: str | None) -> "Sight":
        if bank is None:
            return cls(None, Role.ADMIN)
        if bank == file.customer_bank():
            return cls(bank, Role.CUSTOMER_BANK)
        reached = {account["bank"] for account in file.accounts()} | {freeze.bank for freeze in file.freezes}
        only_wrote = bank not in reached and any(m.payload["bank"] == bank for m in file.messages)
        return cls(bank, Role.WRITER_BANK if only_wrote else Role.RECEIVING_BANK)

    @property
    def follows_the_money(self) -> bool:
        return self.role in (Role.ADMIN, Role.CUSTOMER_BANK)

    def follows(self, account_id: str) -> bool:
        """May these eyes know that the stolen money of this case reached the account?"""
        return self.follows_the_money or (self.role == Role.RECEIVING_BANK and self.owns(account_id))

    def owns(self, account_id: str | None) -> bool:
        return self.bank is None or (account_id is not None and bank_of(account_id) == self.bank)

    def may_read(self, message: Message) -> bool:
        return self.bank is None or message.payload["bank"] == self.bank

    # Parts of a case

    def message(self, message: Message) -> dict[str, Any] | None:
        if not self.may_read(message):
            return None
        facts = message.facts or {}
        return {
            "id": message.message_id, "at": message.received_at, "bank": message.payload["bank"],
            "customer": message.payload["customer"]["name"] if self.bank else None,
            "text": message.payload["text"], "kind": message.kind, "summary": facts.get("summary"),
            "warnings": (message.triage or {}).get("warnings", []),
        }  # fmt: skip

    def account(self, judged: dict[str, Any], claim: dict[str, Any]) -> dict[str, Any] | None:
        """The decision about one account."""
        is_own = self.owns(judged["account_id"])
        if not is_own and not self.follows_the_money:
            return None
        shown = {name: judged[name] for name in ("account_id", "bank", "advice", "stolen_received", "stolen_left")}
        shown["is_own"] = is_own
        if is_own:
            shown |= {name: judged[name] for name in ("score", "confidence", "evidence")}
            shown["unknown"] = judged["unknown"]
            for name in ("reasons_for", "reasons_against"):
                shown[name] = [self._reason(reason, claim) for reason in judged[name]]
        return shown

    def _reason(self, reason: dict[str, Any], claim: dict[str, Any]) -> dict[str, Any]:
        text = reason["text"]
        if not self.follows_the_money:  # the payer is a customer of another bank
            text = PAYER_HISTORY.sub("the payer's earlier payments", text)
            if claim["disagrees"] and text == " ".join(claim["disagrees"]):
                text = "The caller's story does not fit the records."
        return {"text": text, "points": reason["points"], "evidence": reason["evidence"]}

    def money_path(self, file: CaseFile) -> list[dict[str, Any]]:
        """Where this customer's money went, without the other victims that the same trace met."""
        if file.assessment is None:
            return []
        own = {payment["ref"] for payment in file.assessment.payments}
        path = []
        for step in file.assessment.details["steps"]:
            stolen = sum(amount for ref, amount in step["stolen"].items() if ref in own)
            ends = (step["from_account"], step["to_account"])
            if stolen and (self.follows_the_money or any(self.owns(account) for account in ends)):
                shown = {name: step[name] for name in ("ref", "at", "from_account", "to_account", "amount")}
                path.append(shown | {"stolen": stolen})
        return path

    def freezes(self, file: CaseFile) -> list[Freeze]:
        return [freeze for freeze in file.freezes if self.follows_the_money or self.owns(freeze.account_id)]

    def unsure(self, file: CaseFile) -> list[str]:
        """What the system was not certain about, in the words of the record."""
        claim = file.assessment.details["claim"]["unknown"] if file.assessment else []
        by_account = {text: judged["account_id"] for judged in file.accounts() for text in judged["unknown"]}
        found = []
        for text in dict.fromkeys([*claim, *by_account, *(file.case.unsure_about or [])]):
            if text in by_account:
                account_id = by_account[text]
                if self.owns(account_id):
                    found.append(f"{account_id}: {text}")
                elif self.follows_the_money:
                    found.append(f"Something about {account_id} is unknown. Only {NAMES[bank_of(account_id)]} sees what.")
            elif self.follows_the_money or (text not in claim and self._names_us(text)):
                found.append(text)
        return found

    def _names_us(self, text: str) -> bool:
        return self.bank is not None and re.search(rf"\b({self.bank}|{PREFIXES[self.bank]}-\w+)\b", text) is not None

    # Steps

    def steps(self, file: CaseFile) -> list[dict[str, Any]]:
        requests = {
            step.key.removesuffix(":sent"): step.details["request"] for step in file.steps if step.kind == "REQUEST"
        }
        shown = []
        for step in sorted(file.steps, key=lambda step: step.city_time):  # two looks at a case can overlap a little
            content = self._step(file, step, requests)
            if content is not None:
                shown.append({"id": step.id, "at": step.city_time, "kind": step.kind, "documents": []} | content)
        return shown

    def _step(self, file: CaseFile, step: CaseStep, requests: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
        match step.kind:
            case "OPENED":
                return {"text": step.text}
            case "MESSAGE":
                return {"text": step.text} if self.role != Role.RECEIVING_BANK else None
            case "CLOSED":
                if self.role == Role.WRITER_BANK:
                    return {"text": "Closed."}
                outcome = OUTCOMES.get(step.details["outcome"], step.details["outcome"])
                return {"text": f"Closed: {outcome}.", "evidence": step.details["evidence"] if self.follows_the_money else []}
            case "DECISION" if self.role != Role.WRITER_BANK:
                return self._decision(step)
            case "FREEZE":
                account_id = step.details["account_id"]
                is_ours = self.follows_the_money or self.owns(account_id)
                return {"text": freeze_title(step.details)} if is_ours else None
            case "LINK":  # which case the other one is, the page shows only to those who may see it
                account_id = step.details["account_id"]
                text = f"Another victim's money reached {account_id} too, so the cases are linked"
                return {"text": step.text if self.bank is None else text} if self.follows(account_id) else None
            case "REQUEST":
                return self._request(file, step, step.details["request"])
            case "ANSWER":
                if step.key.startswith("update:"):  # the caller sent something later
                    request = {"type": "ASK_CALLER"} | {name: step.details[name] for name in ("message_id", "info")}
                else:
                    request = requests.get(step.key.removesuffix(":result"))
                return self._request(file, step, request) if request else None
        return None

    def _request(self, file: CaseFile, step: CaseStep, request: dict[str, Any]) -> dict[str, Any] | None:
        if self.role == Role.WRITER_BANK:
            return None
        is_question = request["type"] in ("ASK_CALLER", "SEND_CODE")
        account_id = request.get("account_id") or file.account_of_freeze(request.get("freeze_id", ""))
        is_own = self.owns(account_id)
        if not (is_question or is_own or self.follows_the_money):
            return None
        is_answer = step.kind == "ANSWER"
        text = answer_title(request, step.details, account_id) if is_answer else request_title(request, account_id)
        if step.key.startswith("update:"):
            text += ", later than asked"
        if is_question:
            asked = next((m for m in file.messages if m.message_id == request.get("message_id")), None)
            may_read = asked is not None and self.may_read(asked)
            return {
                "text": text,
                "quote": step.details.get("text") if may_read else None,  # the caller's own words
                "files": [item["name"] for item in step.details.get("attachments", [])] if may_read else [],
            }
        return {
            "text": text,
            # The reason speaks about the account, so it is for the bank of the account.
            "why": step.text.partition(". ")[2] or None if is_own and not is_answer else None,
            "documents": step.details.get("documents", []),
            "evidence": [] if is_answer else request.get("evidence", []),
            "is_problem": step.details.get("status") in ("REJECTED", "REFUSED", "NOT SENT"),
        }

    def _decision(self, step: CaseStep) -> dict[str, Any] | None:
        if "accounts" not in step.details:  # about a request to release a freeze, so about the writer's own account
            return {"text": step.text} if self.follows_the_money else None
        claim = step.details["claim"]
        seen = [self.account(judged, claim) for judged in step.details["accounts"]]
        accounts = [account for account in seen if account is not None]
        if not accounts and not self.follows_the_money:
            return None
        verdict = step.text.partition(":")[0]
        return {
            "text": f"{VERDICTS.get(verdict, verdict)} {MATCHES.get(claim['match'], '')}".strip(),
            "accounts": accounts,
            "agrees": claim["agrees"] if self.follows_the_money else [],
            "disagrees": claim["disagrees"] if self.follows_the_money else [],
        }
