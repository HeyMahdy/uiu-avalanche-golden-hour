"""Stores incoming events exactly once and decides which run they belong to."""

import hashlib
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Event, Run, RunBank, RunStatus

PUSH = "PUSH"
INBOX = "INBOX"


class IncomingEvent(BaseModel):
    """The fields every event has. The rest depends on `kind` and is kept as sent."""

    model_config = ConfigDict(extra="allow", hide_input_in_errors=True)

    run_id: str = Field(min_length=1)
    n: int = Field(ge=0)
    kind: str = Field(min_length=1)
    at: datetime


@dataclass(frozen=True)
class Stored:
    run_pk: int
    is_new: bool


async def store_event(session: AsyncSession, server: str, event: IncomingEvent, source: str) -> Stored:
    """Insert the event unless we have it. The caller commits."""
    payload = event.model_dump(mode="json")
    # One writer per run id at a time, so two first events cannot create the run twice.
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(f"{server}|{event.run_id}", 0))))

    run = await session.scalar(
        select(Run)
        .where(Run.server == server, Run.run_id == event.run_id)
        .order_by(Run.instance.desc())
        .limit(1)
    )
    if run is None or await _is_from_another_run(session, run, event, payload):
        run = Run(server=server, run_id=event.run_id, instance=run.instance + 1 if run else 1)
        session.add(run)
        await session.flush()

    if event.kind == "BANK_JOINED":
        await session.execute(
            insert(RunBank)
            .values(run_pk=run.id, bank=payload["bank"], token_hash=_hash(payload["token"]), status="PENDING")
            .on_conflict_do_nothing()
        )
    inserted = await session.scalar(
        insert(Event)
        .values(run_pk=run.id, n=event.n, kind=event.kind, at=event.at, payload=payload, source=source)
        .on_conflict_do_nothing(index_elements=["run_pk", "n"])
        .returning(Event.id)
    )
    return Stored(run.id, inserted is not None)


async def _is_from_another_run(session: AsyncSession, run: Run, event: IncomingEvent, payload: dict) -> bool:
    """True when a server has reused a run id, as a new Test Runner container does.

    Bank tokens are new in every run and always arrive first, so they identify the run.
    """
    known_kind = await session.scalar(select(Event.kind).where(Event.run_pk == run.id, Event.n == event.n))
    if known_kind is not None and known_kind != event.kind:
        return True
    if event.kind != "BANK_JOINED":
        return False
    bank = await session.get(RunBank, (run.id, payload["bank"]))
    if bank is not None:
        return bank.token_hash != _hash(payload["token"])
    # A bank we have not seen can only join a run that is still waiting for its banks.
    return known_kind is not None or run.status != RunStatus.JOINING


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()
