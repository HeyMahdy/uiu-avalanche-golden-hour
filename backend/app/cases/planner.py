"""Decides the next requests to a bank. Pure code: the same situation gives the same plan.

What a bank answered before is part of the situation, so every rejection changes the next plan:

- BASIS_INVALID           cite the next document that is in force
- EVIDENCE_MISSING        send every kind of proof, and ask the caller for what is missing
- POLICE_REPORT_REQUIRED  ask for the report, and use a temporary freeze until it arrives
- OVER_LIMIT              get an approval where the bank has them, otherwise ask for less at a time
- WRONG_CHANNEL           send it again the other way
- DUPLICATE_REQUEST       the bank takes no more for this account in this case
- INSUFFICIENT_BALANCE    trace again, and ask only for what is still there
- FREEZE_ENDED            the freeze is gone: trace again and request a new one
"""

from dataclasses import dataclass, field, replace
from datetime import datetime
from typing import Any

from app.cases import timing
from app.fraud.judge import Judgement
from app.rules.book import BankRules, FreezeRoute, RuleBook
from app.rules.schema import EvidenceKind, FreezeKind

ALL_EVIDENCE = frozenset(EvidenceKind)


@dataclass(frozen=True)
class Move:
    """One request to send, and why."""

    request: dict[str, Any]
    why: str
    documents: tuple[str, ...] = ()


@dataclass(frozen=True)
class Past:
    """A request that was sent before. `reason` is set when the bank rejected it."""

    request: dict[str, Any]
    is_open: bool
    reason: str | None = None
    result: dict[str, Any] | None = None

    @property
    def type(self) -> str:
        return self.request["type"]

    @property
    def account_id(self) -> str | None:
        return self.request.get("account_id")


@dataclass(frozen=True)
class Hold:
    """A freeze of ours."""

    freeze_id: str
    account_id: str
    bank: str
    amount: int
    kind: str
    status: str
    evidence: tuple[str, ...]  # the transfers that it is based on
    renewed_at: datetime | None = None  # when it was last started or renewed
    expires_at: datetime | None = None

    @property
    def is_alive(self) -> bool:
        return self.status in ("STARTING", "ACTIVE", "UNDER_REVIEW")

    @property
    def is_final(self) -> bool:
        return self.status in ("STARTING", "ACTIVE") and self.kind == FreezeKind.PERMANENT


@dataclass
class Situation:
    """All that a plan depends on."""

    book: RuleBook
    now: datetime
    ends_at: datetime
    past: list[Past] = field(default_factory=list)  # of this case
    bank_past: list[Past] = field(default_factory=list)  # of the whole run, to learn what banks refuse
    holds: list[Hold] = field(default_factory=list)
    statement: str | None = None
    police_report: str | None = None  # only a report that fits the records

    def refused_bases(self) -> frozenset[str]:
        return frozenset(p.request["basis"] for p in self.bank_past if p.reason == "BASIS_INVALID")

    def rules(self, bank: str) -> BankRules:
        return self.book.bank(bank, self.refused_bases())

    def open_requests(self, type: str, **match: Any) -> list[Past]:
        return [
            p
            for p in self.past
            if p.is_open and p.type == type and all(p.request.get(key) == value for key, value in match.items())
        ]


@dataclass
class Plan:
    moves: list[Move] = field(default_factory=list)
    needs: set[str] = field(default_factory=set)  # what to ask the caller for
    waiting: bool = False  # something can still change, so the case is not finished
    notes: list[str] = field(default_factory=list)  # why nothing more is possible

    def add(self, other: "Plan") -> None:
        self.moves += other.moves
        self.needs |= other.needs
        self.waiting |= other.waiting
        self.notes += other.notes


def plan_theft(situation: Situation, targets: list[Judgement]) -> Plan:
    plan = Plan()
    for hold in situation.holds:
        if hold.is_alive and not hold.is_final:
            plan.add(_keep(situation, hold))
    for target in targets:
        if target.amount_to_freeze >= timing.MIN_FREEZE:
            plan.add(_freeze(situation, target))
    return plan


# A new freeze


def _freeze(situation: Situation, target: Judgement) -> Plan:
    if situation.book.is_waiting(target.bank):
        return Plan(waiting=True)
    mine = [p for p in situation.past if p.type == "REQUEST_FREEZE" and p.account_id == target.account_id]
    rejected = [p for p in mine if p.reason]
    last = rejected[-1] if mine and mine[-1].reason else None
    name = target.account_id

    if any(p.reason == "DUPLICATE_REQUEST" for p in rejected):
        return Plan(notes=[f"{target.bank} takes no second request for {name} in this case."])
    if len(rejected) >= timing.MAX_REJECTIONS:
        return Plan(notes=[f"{target.bank} rejected {len(rejected)} requests for {name}. We stopped asking."])
    route = _choose_route(situation, target)
    if route is None:
        return Plan(notes=[f"No document in force at {target.bank} allows a freeze."])

    pending = sum(p.request["amount"] for p in mine if p.is_open)
    amount = target.amount_to_freeze - pending
    if last and last.reason == "INSUFFICIENT_BALANCE" and amount >= last.request["amount"]:
        amount = last.request["amount"] // 2  # the records we see do not explain it, so try less
    if amount < timing.MIN_FREEZE:
        return Plan(waiting=pending > 0)
    if route.one_request_only and any(not p.reason for p in mine):
        return Plan(waiting=pending > 0, notes=[f"{route.basis} allows one request for each account and case."])
    if pending and route.kind == FreezeKind.TEMPORARY:
        return Plan(waiting=True)  # a second request would only renew the first
    return _ask_bank(situation, target, route, amount, last)


def _ask_bank(
    situation: Situation, target: Judgement, route: FreezeRoute, amount: int, last: Past | None
) -> Plan:
    plan = Plan(waiting=True)
    wanted = ALL_EVIDENCE if last and last.reason == "EVIDENCE_MISSING" else route.evidence
    evidence, missing = _collect(situation, wanted, target.account_id, tuple(target.evidence))
    approval = None
    if route.approval_above is not None and amount > route.approval_above:
        approval, refused, asked = _approval(situation, target.account_id, amount)
        if refused:
            plan.notes.append(f"{target.bank} refused the approval, so we ask for {route.approval_above:,} Tk.")
            amount = route.approval_above
        elif approval is None:
            if not asked:
                request = {"type": "ESCALATE", "account_id": target.account_id, "amount": amount, "evidence": evidence}
                why = f"More than {route.approval_above:,} Tk needs an approval first."
                plan.moves.append(Move(request, why, route.documents))
            return plan
        else:
            evidence.append(approval[0])
            amount = min(amount, approval[1])
    if _over(amount, route.police_above):
        if situation.police_report is None:
            plan.needs.add("POLICE_REPORT")
            return plan
        evidence.append(situation.police_report)
    elif route.kind == FreezeKind.TEMPORARY and _over(amount, route.confirm_police_above):
        plan.needs.add("POLICE_REPORT")  # needed later to confirm, and callers take long to get one
    if missing:
        plan.needs |= missing
        return plan

    channel = situation.rules(target.bank).channel(situation.now)
    if last and last.reason == "WRONG_CHANNEL":
        channel = None if last.request.get("channel") else "NIGHT"
    for part in _split(amount, route):
        request = {
            "type": "REQUEST_FREEZE", "account_id": target.account_id, "amount": part,
            "basis": route.basis, "evidence": evidence,
        }  # fmt: skip
        if channel:
            request["channel"] = channel
        why = f"Score {target.score}, and {part:,} Tk of the stolen money is in {target.account_id}."
        if last:
            why += f" Corrected after {last.reason}."
        plan.moves.append(Move(request, why, route.documents))
    return plan


def _choose_route(situation: Situation, target: Judgement) -> FreezeRoute | None:
    rules = situation.rules(target.bank)
    permanent, temporary = rules.route(FreezeKind.PERMANENT), rules.route(FreezeKind.TEMPORARY)
    if permanent is None:
        return temporary and _learn(situation, temporary)
    permanent = _learn(situation, permanent)
    needs_report = _over(target.amount_to_freeze, permanent.police_above)
    if temporary is not None and needs_report and situation.police_report is None:
        return _learn(situation, temporary)  # holds the money until the report arrives
    return permanent


def _learn(situation: Situation, route: FreezeRoute) -> FreezeRoute:
    """If a document says one thing and the bank another, believe the bank."""
    for past in situation.bank_past:
        if past.type != "REQUEST_FREEZE" or past.request["basis"] != route.basis:
            continue
        amount = past.request["amount"]
        if past.reason == "POLICE_REPORT_REQUIRED":
            route = replace(route, police_above=min(amount - 1, _or_more(route.police_above, amount)))
        elif past.reason == "OVER_LIMIT":
            had_approval = any(item.startswith("AP-") for item in past.request["evidence"])
            if route.approval_above is not None and not had_approval:
                route = replace(route, approval_above=min(amount - 1, route.approval_above))
            else:
                route = replace(route, max_amount=min(amount // 2, _or_more(route.max_amount, amount)))
    return route


def _split(amount: int, route: FreezeRoute) -> list[int]:
    if route.max_amount is None or amount <= route.max_amount:
        return [amount]
    if route.one_request_only:
        return [route.max_amount]
    whole, rest = divmod(amount, route.max_amount)
    parts = [route.max_amount] * whole
    return parts + [rest] if rest >= timing.MIN_FREEZE else parts


def _approval(situation: Situation, account_id: str, amount: int) -> tuple[tuple[str, int] | None, bool, bool]:
    """An approval that we have, whether it was refused, and whether we are waiting for one."""
    asked = [p for p in situation.past if p.type == "ESCALATE" and p.account_id == account_id]
    for past in reversed(asked):
        result = past.result or {}
        if result.get("status") == "APPROVED" and 2 * past.request["amount"] >= amount:
            return (result["evidence_id"], past.request["amount"]), False, True
    refused = bool(asked) and not asked[-1].is_open and (asked[-1].result or {}).get("status") != "APPROVED"
    return None, refused, any(p.is_open for p in asked)


# A freeze that is not final yet


def _keep(situation: Situation, hold: Hold) -> Plan:
    """Confirm a freeze as soon as we can prove it, and renew it while we cannot."""
    plan = Plan(waiting=True)
    if situation.book.is_waiting(hold.bank):
        return plan
    confirms = [p for p in situation.past if p.type == "CONFIRM_FREEZE" and p.request["freeze_id"] == hold.freeze_id]
    rules = situation.rules(hold.bank)
    route = rules.route(FreezeKind(hold.kind)) or rules.route(FreezeKind.PERMANENT)
    if route is None:
        return Plan(notes=[f"No document in force at {hold.bank} can confirm {hold.freeze_id}."])
    last = confirms[-1].reason if confirms else None
    if len([p for p in confirms if p.reason]) >= timing.MAX_REJECTIONS:
        return Plan(notes=[f"{hold.bank} rejected every confirmation of {hold.freeze_id}."])

    if not any(p.is_open for p in confirms):
        wanted = ALL_EVIDENCE if last == "EVIDENCE_MISSING" else route.confirm_evidence
        evidence, missing = _collect(situation, wanted, hold.account_id, hold.evidence)
        needs_report = _over(hold.amount, route.confirm_police_above) or last == "POLICE_REPORT_REQUIRED"
        if needs_report and situation.police_report is None:
            missing.add("POLICE_REPORT")
        elif needs_report:
            evidence.append(situation.police_report)
        if not missing:
            request = {
                "type": "CONFIRM_FREEZE", "freeze_id": hold.freeze_id, "basis": route.basis, "evidence": evidence
            }  # fmt: skip
            reason = "The rule behind it changed." if hold.status == "UNDER_REVIEW" else "It ends unless confirmed."
            plan.moves.append(Move(request, reason, route.documents))
            return plan
        plan.needs |= missing
    plan.add(_renew(situation, hold, route))
    return plan


def _renew(situation: Situation, hold: Hold, route: FreezeRoute) -> Plan:
    if hold.kind != FreezeKind.TEMPORARY or hold.renewed_at is None or hold.expires_at is None:
        return Plan()
    if situation.now < hold.renewed_at + (hold.expires_at - hold.renewed_at) * timing.RENEW_AFTER:
        return Plan()
    if situation.open_requests("REQUEST_FREEZE", account_id=hold.account_id):
        return Plan()
    is_confirming = any(p.is_open and p.request.get("freeze_id") == hold.freeze_id for p in situation.past)
    if is_confirming and situation.now < hold.renewed_at + (hold.expires_at - hold.renewed_at) / 2:
        return Plan()  # probably needless
    evidence, missing = _collect(situation, route.evidence, hold.account_id, hold.evidence)
    if missing:
        return Plan(needs=missing)
    request = {
        "type": "REQUEST_FREEZE", "account_id": hold.account_id, "amount": hold.amount,
        "basis": route.basis, "evidence": evidence,
    }  # fmt: skip
    if channel := situation.rules(hold.bank).channel(situation.now):
        request["channel"] = channel
    why = f"The temporary freeze ends at {hold.expires_at:%H:%M} and we cannot confirm it yet, so we renew it."
    return Plan(moves=[Move(request, why, route.documents)])


# Evidence


def _collect(
    situation: Situation, wanted: frozenset[EvidenceKind], account_id: str, transfers: tuple[str, ...]
) -> tuple[list[str], set[str]]:
    """The evidence ids that we can send, and what we must ask the caller for."""
    found: list[str] = []
    missing: set[str] = set()
    if EvidenceKind.TRACE in wanted:
        found += transfers
    if EvidenceKind.ACCOUNT_CHECK in wanted:
        found.append(account_id)
    if EvidenceKind.CALLER_STATEMENT in wanted:
        if situation.statement:
            found.append(situation.statement)
        else:
            missing.add("HOW_IT_HAPPENED")
    return found, missing


def _over(amount: int, threshold: int | None) -> bool:
    return threshold is not None and amount > threshold


def _or_more(value: int | None, otherwise: int) -> int:
    return otherwise if value is None else value
