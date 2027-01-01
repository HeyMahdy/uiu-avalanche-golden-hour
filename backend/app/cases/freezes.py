"""Our record of a freeze follows the bank's record."""

from datetime import datetime
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.city import CityClient, CityRejected
from app.models import CaseStep, Freeze, Run

ALIVE = ("STARTING", "ACTIVE", "UNDER_REVIEW")


def changes(freeze: Freeze, state: dict[str, Any]) -> dict[str, Any]:
    """What the bank says now and we did not know yet."""
    changed = {name: state[name] for name in ("status", "kind", "amount") if state[name] != getattr(freeze, name)}
    if state["basis"] and state["basis"] != freeze.basis:
        changed["basis"] = state["basis"]
    return changed


def describe(freeze: Freeze) -> tuple[str, str]:
    """The key and the text of the step that tells about the freeze as it is now."""
    key = f"freeze:{freeze.freeze_id}:{freeze.kind}:{freeze.status}:{freeze.basis}"
    return key, f"{freeze.freeze_id} on {freeze.account_id}: {freeze.amount:,} Tk, {freeze.kind}, {freeze.status}."


async def settle(session: AsyncSession, city: CityClient, run: Run, at: datetime) -> None:
    """At the end of a run: a bank can answer after the case is closed, and nobody looks at the freeze any more."""
    query = select(Freeze).where(Freeze.run_pk == run.id, Freeze.status.in_(ALIVE)).order_by(Freeze.freeze_id)
    for freeze in (await session.scalars(query)).all():
        try:
            state = await city.read_freeze(run.run_id, freeze.freeze_id)
        except CityRejected:  # the city does not know it any more, so our last record stays
            continue
        changed = changes(freeze, state)
        if not changed:
            continue
        for name, value in changed.items():
            setattr(freeze, name, value)
        key, text = describe(freeze)
        step = {"key": key, "city_time": at, "kind": "FREEZE", "text": text, "details": jsonable_encoder(state)}
        await session.execute(insert(CaseStep).values(case_pk=freeze.case_pk, **step).on_conflict_do_nothing())
