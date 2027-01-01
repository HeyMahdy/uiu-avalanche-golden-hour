"""The rules that count for a bank right now, put together from every document in force.

One document rarely says everything. A circular changes one point of a manual, so each point is
taken from the newest document that states it (CN-01, 3).
"""

from collections.abc import Callable, Iterable, Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any

from app.models import Document
from app.rules.checks import Extracted, Standing, standings
from app.rules.schema import (
    AmountThreshold,
    Basis,
    Channel,
    DocumentRules,
    EvidenceKind,
    FreezeAction,
    FreezeKind,
    RepeatPolicy,
    RequiredEvidence,
)


@dataclass(frozen=True)
class FreezeRoute:
    """One way to get a freeze at a bank: what to cite, what to send and how much to ask for."""

    kind: FreezeKind
    basis: str
    documents: tuple[str, ...]  # where the rule comes from, newest first
    evidence: frozenset[EvidenceKind]
    max_amount: int | None = None
    approval_above: int | None = None
    police_above: int | None = None
    one_request_only: bool = False
    minutes: int | None = None  # how long a temporary freeze lasts
    confirm_evidence: frozenset[EvidenceKind] = frozenset({EvidenceKind.TRACE})
    confirm_police_above: int | None = None


@dataclass(frozen=True)
class BankRules:
    routes: tuple[FreezeRoute, ...] = ()
    release_evidence: frozenset[EvidenceKind] = frozenset()
    release_documents: tuple[str, ...] = ()
    channels: tuple[Channel, ...] = ()

    def route(self, kind: FreezeKind) -> FreezeRoute | None:
        return next((route for route in self.routes if route.kind == kind), None)

    def channel(self, at: datetime) -> str | None:
        return next((c.channel for c in self.channels if _is_within(at.time(), c.from_time, c.until_time)), None)


@dataclass(frozen=True)
class RuleChange:
    """A bank replaced a document during a run. `rules` is None while we are still reading it."""

    bank: str
    withdrawn: str
    document: Document
    rules: DocumentRules | None


@dataclass
class RuleBook:
    items: list[Extracted]
    on: date
    changes: list[RuleChange] = field(default_factory=list)

    def is_waiting(self, bank: str) -> bool:
        return any(change.bank == bank and change.rules is None for change in self.changes)

    def bank(self, bank: str, refused: frozenset[str] = frozenset()) -> BankRules:
        """The rules of one bank, without the bases that the bank itself has refused."""
        documents = list(self._in_force(bank))
        routes = []
        for kind in (FreezeKind.PERMANENT, FreezeKind.TEMPORARY):
            group = [item for item in documents if _is_temporary(item) == (kind == FreezeKind.TEMPORARY)]
            route = _route(kind, [item for item in group if _basis(item) not in refused])
            if route is not None:
                routes.append(route)
        releases = [item for item in documents if _evidence(item, FreezeAction.RELEASE_FREEZE)]
        return BankRules(
            routes=tuple(routes),
            release_evidence=_evidence(releases[0], FreezeAction.RELEASE_FREEZE) if releases else frozenset(),
            release_documents=tuple(item.document.id for item in releases[:1]),
            channels=_first(documents, lambda item: tuple(item.rules.channels)) or (),
        )

    def _in_force(self, bank: str) -> Iterator[Extracted]:
        """Newest first. A document that arrived during the run comes before all others."""
        withdrawn = {change.withdrawn for change in self.changes if change.bank == bank}
        for change in reversed(self.changes):
            if change.bank == bank and change.rules is not None and change.document.id not in withdrawn:
                yield Extracted(change.document, change.rules)
        standing = standings(self.items, self.on)
        library = [
            item
            for item in self.items
            if item.document.issuer == bank
            and item.rules.sets_freeze_rules
            and standing[item.document.id] == Standing.IN_FORCE
            and item.document.id not in withdrawn
        ]
        yield from sorted(library, key=lambda item: item.document.effective, reverse=True)


def rules_not_read(document: Document) -> DocumentRules:
    """For a new document that the model could not read: cite it and send every proof we can get."""
    everything = [
        RequiredEvidence(quote="", action=action, evidence=evidence, freeze_kind=None)
        for action in FreezeAction
        for evidence in EvidenceKind
    ]
    empty: dict[str, Any] = {name: [] for name, item in DocumentRules.model_fields.items() if "list" in str(item)}
    empty |= dict.fromkeys(("in_force_from", "in_force_until", "temporary_freeze", "repeat_requests"))
    return DocumentRules.model_validate(
        empty
        | {
            "summary": "Not read by the model.",
            "bank": document.issuer,
            "sets_freeze_rules": True,
            "basis": Basis(quote="", document_id=document.id),
            "required_evidence": everything,
        }
    )


def _route(kind: FreezeKind, items: list[Extracted]) -> FreezeRoute | None:
    request = FreezeAction.REQUEST_FREEZE
    evidence = _first(items, lambda item: _evidence(item, request))
    if not evidence:
        return None
    limit = _first(items, lambda item: item.rules.freeze_limits)
    repeat = _first(items, lambda item: item.rules.repeat_requests)
    temporary = _first(items, lambda item: item.rules.temporary_freeze)
    confirm = FreezeAction.CONFIRM_FREEZE
    police = _above(items, lambda item: item.rules.police_report_thresholds, request)
    police_to_confirm = _above(items, lambda item: item.rules.police_report_thresholds, confirm)
    return FreezeRoute(
        kind=kind,
        basis=_first(items, lambda item: item.rules.basis and item.rules.basis.document_id) or items[0].document.id,
        documents=tuple(item.document.id for item in items),
        evidence=evidence,
        max_amount=limit[0].max_amount if limit else None,
        approval_above=_above(items, lambda item: item.rules.approval_thresholds, request),
        police_above=police,
        one_request_only=repeat is not None and repeat.policy == RepeatPolicy.ONE_REQUEST_ONLY,
        minutes=temporary.duration_minutes if temporary else None,
        confirm_evidence=_first(items, lambda item: _evidence(item, confirm)) or evidence,
        confirm_police_above=police_to_confirm if police_to_confirm is not None else police,
    )


def _is_temporary(item: Extracted) -> bool:
    return item.rules.temporary_freeze is not None


def _basis(item: Extracted) -> str:
    return item.rules.basis.document_id if item.rules.basis else item.document.id


def _evidence(item: Extracted, action: FreezeAction) -> frozenset[EvidenceKind]:
    return frozenset(needed.evidence for needed in item.rules.required_evidence if needed.action == action)


def _above(
    items: list[Extracted], of: Callable[[Extracted], list[AmountThreshold]], action: FreezeAction
) -> int | None:
    found = _first(items, lambda item: [t.above_amount for t in of(item) if t.action == action])
    return min(found) if found else None


def _first[T](items: Iterable[Extracted], of: Callable[[Extracted], T]) -> T | None:
    return next((value for value in map(of, items) if value), None)


def _is_within(now: time, start: str, end: str) -> bool:
    first, last = time.fromisoformat(start), time.fromisoformat(end)
    return first <= now < last if first <= last else now >= first or now < last
