"""The admin panel: banks, activity, failures and what the models cost."""

import asyncio
from collections import defaultdict
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import case, delete, func, or_, select

from app.banks import NAMES, bank_of
from app.models import (
    Action,
    ActionStatus,
    Bank,
    BankAccess,
    BankStatus,
    Case,
    CaseStatus,
    CaseStep,
    Event,
    Freeze,
    LlmCall,
    Message,
    MessageStatus,
    Notice,
    Run,
    RunBank,
    User,
    UserRole,
    UserSession,
)
from app.portal.auth import Db, admin
from app.private_logs import matching, read_log
from app.portal.cases import IS_HELD, detail, latest_steps, load, load_one, summary
from app.portal.links import find_links

router = APIRouter(prefix="/admin", dependencies=[Depends(admin)])
LATEST = 60  # lines in the activity feed
MAX_FAILURES = 200
MAX_LOG_LINES = 300


# Banks


@router.get("/banks")
async def get_banks(db: Db) -> list[dict[str, Any]]:
    async with db() as session:
        banks = {bank.id: bank for bank in await session.scalars(select(Bank))}
        officers = {
            user.bank_id: user for user in await session.scalars(select(User).where(User.role == UserRole.OFFICER))
        }
        # The newest run in which each bank could have taken part.
        newest = select(func.max(Run.id)).scalar_subquery()
        joined = {row.bank: row for row in await session.scalars(select(RunBank).where(RunBank.run_pk == newest))}
        bank_column = Message.payload["bank"].astext
        messages = dict((await session.execute(select(bank_column, func.count()).group_by(bank_column))).all())
        held = case((IS_HELD, Freeze.amount), else_=0)
        freezes = {
            bank: (count, amount)
            for bank, count, amount in await session.execute(
                select(Freeze.bank, func.count(), func.sum(held))
                .join(Run, Run.id == Freeze.run_pk)
                .group_by(Freeze.bank)
            )
        }
    return [
        {
            "id": key,
            "name": name,
            "access": banks[key].access if key in banks else None,
            "signed_up_at": banks[key].signed_up_at if key in banks else None,
            "officer": officers[key].name if key in officers else None,
            "email": officers[key].email if key in officers else None,
            "connection": joined[key].status if key in joined else "NOT_CONNECTED",
            "messages": messages.get(key, 0),
            "freezes": freezes.get(key, (0, 0))[0],
            "frozen": freezes.get(key, (0, 0))[1],
        }
        for key, name in NAMES.items()
    ]


class Decision(BaseModel):
    access: Literal["APPROVED", "SUSPENDED"]


@router.put("/banks/{bank_id}")
async def put_bank(bank_id: str, body: Decision, db: Db) -> dict[str, bool]:
    """Opens or closes the portal of a bank. The desk goes on working for it either way."""
    async with db.begin() as session:
        bank = await session.get(Bank, bank_id, with_for_update=True)
        if bank is None:
            raise HTTPException(404, "This bank has not signed up.")
        if body.access == BankAccess.SUSPENDED and bank.access != BankAccess.APPROVED:
            raise HTTPException(409, "Only an approved bank can be suspended.")
        bank.access, bank.decided_at = body.access, datetime.now(UTC)
    return {"ok": True}


@router.delete("/banks/{bank_id}")
async def delete_bank(bank_id: str, db: Db) -> dict[str, bool]:
    """Turns a sign-up down, so that the real bank can sign up instead."""
    async with db.begin() as session:
        bank = await session.get(Bank, bank_id, with_for_update=True)
        if bank is None or bank.access != BankAccess.PENDING:
            raise HTTPException(409, "Only a sign-up that still waits can be turned down.")
        officers = select(User.id).where(User.bank_id == bank_id)
        await session.execute(delete(UserSession).where(UserSession.user_id.in_(officers)))
        await session.execute(delete(User).where(User.bank_id == bank_id))
        await session.execute(delete(Notice).where(Notice.bank_id == bank_id))
        await session.delete(bank)
    return {"ok": True}


# Activity and cases


@router.get("/activity")
async def get_activity(db: Db) -> dict[str, Any]:
    async with db() as session:
        runs = (await session.scalars(select(Run).order_by(Run.id.desc()).limit(10))).all()
        counts = dict((await session.execute(select(Case.status, func.count()).group_by(Case.status))).all())
        by_run = dict((await session.execute(select(Case.run_pk, func.count()).group_by(Case.run_pk))).all())
        outcomes = dict(
            (
                await session.execute(
                    select(Case.outcome, func.count()).where(Case.outcome.is_not(None)).group_by(Case.outcome)
                )
            ).all()
        )
        frozen = await session.scalar(select(func.sum(Freeze.amount)).join(Run, Run.id == Freeze.run_pk).where(IS_HELD))
        feed = await latest_steps(session, LATEST)
    return {
        "runs": [
            {
                "id": run.id, "run_id": run.run_id, "server": run.server, "status": run.status,
                "started_at": run.created_at, "cases": by_run.get(run.id, 0),
            }
            for run in runs
        ],
        "cases": sum(counts.values()),
        "open": counts.get(CaseStatus.OPEN, 0),
        "cut_off": counts.get(CaseStatus.CUT_OFF, 0),
        "frozen": frozen or 0,
        "outcomes": outcomes,
        "feed": feed,
    }  # fmt: skip


@router.get("/cases")
async def get_cases(db: Db) -> list[dict[str, Any]]:
    async with db() as session:
        files = await load(session)
        links = await find_links(session, files, None)
    return [summary(file, None, links.get(file.case.id, [])) for file in files]


@router.get("/cases/{case_pk}")
async def get_case(case_pk: int, db: Db) -> dict[str, Any]:
    async with db() as session:
        file = await load_one(session, case_pk, None)
        links = await find_links(session, [file], None) if file else {}
    if file is None:
        raise HTTPException(404, "There is no such case.")
    return detail(file, None, links.get(case_pk, []))


# Failures


@router.get("/failures")
async def get_failures(db: Db) -> list[dict[str, Any]]:
    """Everything that went wrong, and whether the system got over it."""
    found: list[dict[str, Any]] = []

    def add(at: datetime | None, run_id: str | None, kind: str, text: str, is_solved: bool, **more: Any) -> None:
        found.append({"at": at, "run_id": run_id, "kind": kind, "text": text, "is_solved": is_solved} | more)

    async with db() as session:
        status = Action.result["status"].astext
        actions = await session.execute(
            select(Action, Run.run_id, Case.id)
            .join(Run, Run.id == Action.run_pk)
            .outerjoin(Case, (Case.run_pk == Action.run_pk) & (Case.city_case_id == Action.case_id))
            .where(
                or_(
                    Action.status == ActionStatus.REFUSED,
                    status.in_(("REJECTED", "REFUSED")),
                    Action.attempts > 1,
                    (Action.status == ActionStatus.SENDING) & (Run.status == "ENDED"),
                )
            )
            .order_by(Action.id.desc())
            .limit(MAX_FAILURES)
        )
        accepted = defaultdict(int)  # the newest accepted request for each account in a case
        for action in await session.scalars(select(Action).where(status == "ACCEPTED")):
            target = (action.run_pk, action.case_id, _target(action))
            accepted[target] = max(accepted[target], action.id)
        for action, run_id, case_pk in actions:
            target = _target(action)
            bank = bank_of(action.request.get("account_id") or "")
            reason = (action.result or {}).get("reason") or action.error
            more = {"bank": bank, "case": case_pk, "case_id": action.case_id}
            if action.status == ActionStatus.SENDING:
                add(action.created_at, run_id, "NO ANSWER", f"{action.type} {target}: never answered", False, **more)
            elif action.status == ActionStatus.REFUSED or reason:
                is_solved = accepted[(action.run_pk, action.case_id, target)] > action.id
                add(action.created_at, run_id, "REJECTED", f"{action.type} {target}: {reason}", is_solved, **more)
            else:
                text = f"{action.type} {target}: the bank did not answer, sent {action.attempts} times"
                add(action.created_at, run_id, "BANK DOWN", text, True, **more)

        for row, run_id, at in await session.execute(
            select(RunBank, Run.run_id, Run.created_at)
            .join(Run, Run.id == RunBank.run_pk)
            .where(RunBank.status == BankStatus.FAILED)
        ):
            add(at, run_id, "CONNECTION", f"{NAMES[row.bank]} did not connect: {row.error}", False, bank=row.bank)
        for event, run_id in await session.execute(
            select(Event, Run.run_id).join(Run, Run.id == Event.run_pk).where(Event.error.is_not(None))
        ):
            add(event.received_at, run_id, "EVENT", f"Event {event.n} {event.kind}: {event.error}", False)
        for message, run_id, at in await session.execute(  # a message itself knows only city time
            select(Message, Run.run_id, Run.created_at)
            .join(Run, Run.id == Message.run_pk)
            .where(Message.status == MessageStatus.FAILED)
        ):
            text = f"{message.message_id} was not finished: {message.error}"
            add(at, run_id, "MESSAGE", text, False, bank=message.payload["bank"])
        last_step = select(func.max(CaseStep.created_at)).where(CaseStep.case_pk == Case.id).scalar_subquery()
        for item, run_id, at in await session.execute(
            select(Case, Run.run_id, last_step)
            .join(Run, Run.id == Case.run_pk)
            .where(Case.status == CaseStatus.CUT_OFF)
        ):
            text = f"{item.city_case_id}: the run ended before the case was closed"
            add(at, run_id, "CASE", text, False, case=item.id, case_id=item.city_case_id)
        for call in await session.scalars(
            select(LlmCall).where(LlmCall.error.is_not(None)).order_by(LlmCall.id.desc()).limit(MAX_FAILURES)
        ):
            text = f"{call.model} for {call.purpose}: {call.error}"
            add(call.created_at, None, "MODEL", text, True)  # there is a fallback for every call
    return sorted(found, key=lambda item: item["at"] or datetime.min.replace(tzinfo=UTC), reverse=True)[:MAX_FAILURES]


def _target(action: Action) -> str:
    request = action.request
    return request.get("account_id") or request.get("freeze_id") or request.get("info") or ""


# Costs


@router.get("/costs")
async def get_costs(db: Db) -> dict[str, Any]:
    async with db() as session:

        async def by(column: Any) -> list[dict[str, Any]]:
            rows = await session.execute(
                select(column, func.count(), func.sum(LlmCall.cost_usd), func.sum(LlmCall.input_tokens + LlmCall.output_tokens))
                .group_by(column)
                .order_by(func.sum(LlmCall.cost_usd).desc().nulls_last())
            )
            return [
                {"name": name, "calls": calls, "cost_usd": cost or 0, "tokens": tokens}
                for name, calls, cost, tokens in rows
            ]

        total, calls, unpriced = (
            await session.execute(
                select(
                    func.coalesce(func.sum(LlmCall.cost_usd), 0),
                    func.count(),
                    func.count().filter(LlmCall.cost_usd.is_(None) & LlmCall.error.is_(None)),
                )
            )
        ).one()
        cases = [summary(file, None) for file in await load(session)]
        purposes, models = await by(LlmCall.purpose), await by(LlmCall.model)
    costs = [Decimal(item["cost_usd"]) for item in cases]
    names = ("id", "case_id", "run_id", "kind", "outcome", "opened_at", "cost_usd")
    return {
        "total_usd": total,
        "calls": calls,
        "unpriced": unpriced,
        "average_case_usd": sum(costs) / len(costs) if costs else 0,
        "by_purpose": purposes,
        "by_model": models,
        "cases": [{name: item[name] for name in names} for item in cases],
    }


# Logs


class LogSearch(BaseModel):
    text: str = Field("", max_length=200)


@router.post("/logs")  # POST, because an address with the searched words in it would itself be logged
async def search_logs(body: LogSearch, request: Request) -> dict[str, Any]:
    lines = await asyncio.to_thread(read_log, request.app.state.log_file)
    found = matching(lines, body.text)
    return {"total": len(lines), "found": len(found), "lines": found[:-MAX_LOG_LINES - 1:-1]}
