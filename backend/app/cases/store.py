"""What the desk keeps in the database. Everything it decides can be rebuilt from here after a restart."""

from collections.abc import Iterable
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import distinct_on, insert

from app.db import Sessions
from app.fraud.records import Transfer, parse_transfer
from app.models import (
    Action,
    Assessment,
    Case,
    CaseMessage,
    CaseStatus,
    CaseStep,
    Event,
    Evidence,
    Freeze,
    LlmCall,
    Message,
    Reply,
    Run,
    SuspectAccount,
)


class CaseStore:
    def __init__(self, sessions: Sessions) -> None:
        self.sessions = sessions

    async def run(self, run_pk: int) -> Run:
        async with self.sessions() as session:
            return await session.get_one(Run, run_pk)

    # Cases

    async def case(self, case_pk: int) -> Case:
        async with self.sessions() as session:
            return await session.get_one(Case, case_pk)

    async def cases(self, run_pk: int, kind: str | None = None) -> list[Case]:
        query = select(Case).where(Case.run_pk == run_pk).order_by(Case.id)
        return await self._all(query.where(Case.kind == kind) if kind else query)

    async def add_case(self, run_pk: int, city_case_id: str, kind: str, now: datetime, message: Message) -> Case:
        """Safe to repeat: the city's id and the message decide whether it is new."""
        async with self.sessions.begin() as session:
            await session.execute(
                insert(Case)
                .values(run_pk=run_pk, city_case_id=city_case_id, kind=kind, opened_at=now, status=CaseStatus.OPEN)
                .on_conflict_do_nothing()
            )
            case = await session.scalar(
                select(Case).where(Case.run_pk == run_pk, Case.city_case_id == city_case_id)
            )
            await session.execute(
                insert(CaseMessage).values(message_pk=message.id, case_pk=case.id).on_conflict_do_nothing()
            )
        return case

    async def update_message(self, message: Message, **values: Any) -> None:
        async with self.sessions.begin() as session:
            saved = await session.get_one(Message, message.id)
            for name, value in values.items():
                setattr(saved, name, value)
                setattr(message, name, value)

    async def add_message(self, case: Case, message: Message) -> None:
        async with self.sessions.begin() as session:
            await session.execute(
                insert(CaseMessage).values(message_pk=message.id, case_pk=case.id).on_conflict_do_nothing()
            )

    async def update_case(self, case: Case, **values: Any) -> None:
        async with self.sessions.begin() as session:
            row = await session.get_one(Case, case.id)
            for name, value in values.items():
                setattr(row, name, value)

    async def messages(self, case: Case) -> list[Message]:
        """The first caller comes first: the city sends questions and the closing to them."""
        return await self._all(
            select(Message).join(CaseMessage).where(CaseMessage.case_pk == case.id).order_by(Message.id)
        )

    async def case_of(self, message: Message) -> Case | None:
        async with self.sessions() as session:
            return await session.scalar(select(Case).join(CaseMessage).where(CaseMessage.message_pk == message.id))

    async def add_step(
        self, case_pk: int, key: str, now: datetime, kind: str, text: str, details: dict[str, Any] | None = None
    ) -> None:
        async with self.sessions.begin() as session:
            await session.execute(
                insert(CaseStep)
                .values(
                    case_pk=case_pk, key=key, city_time=now, kind=kind, text=text,
                    details=jsonable_encoder(details or {}),
                )
                .on_conflict_do_nothing()
            )  # fmt: skip

    async def steps(self, case: Case) -> list[CaseStep]:
        return await self._all(select(CaseStep).where(CaseStep.case_pk == case.id).order_by(CaseStep.id))

    async def llm_cost(self, case: Case, messages: Iterable[Message]) -> Decimal:
        subjects = [case_subject(case), *(message_subject(message) for message in messages)]
        async with self.sessions() as session:
            total = await session.scalar(select(func.sum(LlmCall.cost_usd)).where(LlmCall.subject.in_(subjects)))
        return total or Decimal(0)

    # Requests and answers

    async def actions(self, run_pk: int, city_case_id: str | None = None) -> list[Action]:
        query = select(Action).where(Action.run_pk == run_pk).order_by(Action.id)
        return await self._all(query.where(Action.case_id == city_case_id) if city_case_id else query)

    async def events(self, run_pk: int, *kinds: str) -> list[Event]:
        return await self._all(
            select(Event).where(Event.run_pk == run_pk, Event.kind.in_(kinds)).order_by(Event.n)
        )

    async def newest_event(self, run_pk: int) -> int:
        async with self.sessions() as session:
            return await session.scalar(select(func.max(Event.n)).where(Event.run_pk == run_pk)) or 0

    async def changed_accounts(self, run_pk: int, after: int) -> set[str] | None:
        """The accounts on which something happened since event `after`. None: it can be any account."""
        events = await self._all(select(Event).where(Event.run_pk == run_pk, Event.n > after))
        actions = {action.city_action_id: action for action in await self.actions(run_pk)}
        changed = set()
        for event in events:
            if event.kind in ("TRANSFER_SEEN", "FREEZE_LAPSED"):
                changed |= {event.payload["account_id"], event.payload.get("transfer", {}).get("other")}
            elif event.kind == "ACTION_RESULT":
                action = actions.get(event.payload["action_id"])
                if action is None or action.type == "RELEASE_FREEZE":
                    return None
                if action.type == "REQUEST_FREEZE":
                    changed.add(action.request["account_id"])
        return changed - {None}

    async def evidence(self, case: Case) -> list[Evidence]:
        return await self._all(select(Evidence).where(Evidence.case_pk == case.id).order_by(Evidence.id))

    async def add_evidence(self, case: Case, info: str, answer: dict[str, Any]) -> None:
        async with self.sessions.begin() as session:
            await session.execute(
                insert(Evidence)
                .values(
                    run_pk=case.run_pk, case_pk=case.id, evidence_id=answer["evidence_id"], info=info,
                    text=answer.get("text") or "", attachments=answer.get("attachments") or [],
                )
                .on_conflict_do_nothing()
            )  # fmt: skip

    async def save_facts(self, evidence: Evidence, facts: dict[str, Any]) -> None:
        async with self.sessions.begin() as session:
            (await session.get_one(Evidence, evidence.id)).facts = facts

    # Freezes

    async def freezes(self, run_pk: int) -> list[Freeze]:
        return await self._all(select(Freeze).where(Freeze.run_pk == run_pk).order_by(Freeze.started_at))

    async def save_freeze(self, **values: Any) -> None:
        keys = ("run_pk", "freeze_id")
        changed = {name: value for name, value in values.items() if name not in keys}
        async with self.sessions.begin() as session:
            await session.execute(insert(Freeze).values(**values).on_conflict_do_update(index_elements=keys, set_=changed))

    async def shortest_life(self, bank: str, basis: str) -> timedelta | None:
        """How soon this bank really ended an unconfirmed freeze, measured in all runs so far."""
        life = func.min(Freeze.ended_at - Freeze.renewed_at)
        async with self.sessions() as session:
            return await session.scalar(select(life).where(Freeze.bank == bank, Freeze.basis == basis))

    async def update_freeze(self, freeze: Freeze, **values: Any) -> None:
        async with self.sessions.begin() as session:
            row = await session.get_one(Freeze, (freeze.run_pk, freeze.freeze_id))
            for name, value in values.items():
                setattr(row, name, value)

    # Decisions

    async def latest_assessments(self, run_pk: int) -> list[tuple[int, Assessment]]:
        """The newest assessment of each case in the run."""
        query = (
            select(CaseMessage.case_pk, Assessment)
            .join(Assessment, Assessment.message_pk == CaseMessage.message_pk)
            .join(Message, Message.id == CaseMessage.message_pk)
            .where(Message.run_pk == run_pk)
            .ext(distinct_on(CaseMessage.case_pk))
            .order_by(CaseMessage.case_pk, Assessment.id.desc())
        )
        async with self.sessions() as session:
            return [(case_pk, assessment) for case_pk, assessment in await session.execute(query)]

    async def add_assessment(self, **values: Any) -> None:
        async with self.sessions.begin() as session:
            session.add(Assessment(**values))

    async def save_suspects(self, case: Case, now: datetime, stolen: dict[str, int]) -> None:
        """Remember the accounts of the thieves, and link the case with others whose money reached the same ones."""
        async with self.sessions.begin() as session:
            mine = SuspectAccount.case_pk == case.id
            await session.execute(delete(SuspectAccount).where(mine, SuspectAccount.account_id.not_in(stolen)))
            for account_id, amount in stolen.items():
                row = {"case_pk": case.id, "account_id": account_id, "run_pk": case.run_pk, "stolen": amount, "since": now}
                await session.execute(
                    insert(SuspectAccount)
                    .values(**row)
                    .on_conflict_do_update(index_elements=["case_pk", "account_id"], set_={"stolen": amount})
                )
        # Only after the commit: of two cases that do this at the same moment, at least one then sees the other.
        async with self.sessions() as session:
            others = await session.execute(
                select(SuspectAccount.account_id, Case)
                .join(Case, Case.id == SuspectAccount.case_pk)
                .where(SuspectAccount.run_pk == case.run_pk, SuspectAccount.account_id.in_(stolen), Case.id != case.id)
            )
            pairs = [(account_id, other) for account_id, other in others]
        for account_id, other in pairs:
            for this, that in ((case, other), (other, case)):
                text = f"{account_id} also received the stolen money of {that.city_case_id}, so the cases are linked."
                details = {"account_id": account_id, "case_id": that.city_case_id}
                await self.add_step(this.id, f"link:{account_id}:{that.city_case_id}", now, "LINK", text, details)

    # Replies

    async def reply(self, message: Message, topic: str) -> Reply | None:
        async with self.sessions() as session:
            return await session.get(Reply, (message.id, topic))

    async def add_reply(self, message: Message, topic: str, text: str) -> None:
        async with self.sessions.begin() as session:
            await session.execute(
                insert(Reply).values(message_pk=message.id, topic=topic, text=text).on_conflict_do_nothing()
            )

    async def _all(self, query: Any) -> list[Any]:
        async with self.sessions() as session:
            return list((await session.scalars(query)).all())


def payments_of(assessment: Assessment) -> list[Transfer]:
    return [parse_transfer(payment) for payment in assessment.payments]


def message_subject(message: Message) -> str:
    return f"run#{message.run_pk}/{message.message_id}"


def case_subject(case: Case) -> str:
    return f"run#{case.run_pk}/{case.city_case_id}"
