"""Cases as the front end shows them. What may be shown is decided in `access`."""

from collections import defaultdict
from collections.abc import Sequence
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from app.cases import timing
from app.cases.store import case_subject, message_subject
from app.cases.freezes import ALIVE
from app.models import (
    Assessment,
    Case,
    CaseMessage,
    CaseStatus,
    CaseStep,
    Freeze,
    LlmCall,
    Message,
    Reply,
    Run,
    RunStatus,
)
from app.portal.access import NOTES, CaseFile, Role, Sight, concerns

NEWEST = 300  # cases in one list
NOT_CONFIRMED = "NOT_CONFIRMED"

# The same rule as `state_of`, for sums in the database. It needs a join with Run.
IS_HELD = Freeze.status.in_(ALIVE) & (
    Run.status.in_(RunStatus.ACTIVE) | ((Freeze.status == "ACTIVE") & (Freeze.kind == "PERMANENT"))
)


def state_of(freeze: Freeze, run: Run) -> str:
    """A freeze that is still temporary or under review when the run ends does not count."""
    is_final = freeze.status == "ACTIVE" and freeze.kind == "PERMANENT"
    if freeze.status in ALIVE and not is_final and run.status not in RunStatus.ACTIVE:
        return NOT_CONFIRMED
    return freeze.status


async def load(session: AsyncSession, *conditions: Any) -> list[CaseFile]:
    """The newest cases that meet the conditions, without their steps."""
    query = select(Case, Run).join(Run, Run.id == Case.run_pk).where(*conditions)
    rows = (await session.execute(query.order_by(Case.run_pk.desc(), Case.id.desc()).limit(NEWEST))).all()
    ids = [case.id for case, _ in rows]

    messages = await _grouped(
        session,
        select(CaseMessage.case_pk, Message)
        .join(Message, Message.id == CaseMessage.message_pk)
        .where(CaseMessage.case_pk.in_(ids))
        .order_by(Message.id),
    )
    assessments = await _grouped(
        session,
        select(CaseMessage.case_pk, Assessment)
        .join(Assessment, Assessment.message_pk == CaseMessage.message_pk)
        .where(CaseMessage.case_pk.in_(ids))
        .ext(distinct_on(CaseMessage.case_pk))
        .order_by(CaseMessage.case_pk, Assessment.id.desc()),
    )
    freezes = await _grouped(
        session, select(Freeze.case_pk, Freeze).where(Freeze.case_pk.in_(ids)).order_by(Freeze.started_at)
    )
    costs = await costs_by_subject(session)
    return [
        CaseFile(
            case, run, messages[case.id], next(iter(assessments[case.id]), None), freezes[case.id],
            cost_of(case, messages[case.id], costs),
        )
        for case, run in rows
        if messages[case.id]  # a case is saved together with its message, so this is always true
    ]  # fmt: skip


async def load_one(session: AsyncSession, case_pk: int, bank: str | None) -> CaseFile | None:
    """One case with its steps and replies. None as well when it does not concern the bank."""
    conditions = [Case.id == case_pk] + ([concerns(bank)] if bank else [])
    files = await load(session, *conditions)
    if not files:
        return None
    [file] = files
    steps = select(CaseStep).where(CaseStep.case_pk == case_pk).order_by(CaseStep.id)
    file.steps = list(await session.scalars(steps))
    ids = [message.id for message in file.messages]
    file.replies = list(await session.scalars(select(Reply).where(Reply.message_pk.in_(ids)).order_by(Reply.sent_at)))
    return file


async def latest_steps(session: AsyncSession, count: int) -> list[dict[str, Any]]:
    """What the desk did last, in all cases."""
    newest = (await session.scalars(select(CaseStep).order_by(CaseStep.id.desc()).limit(count))).all()
    wanted = {step.id for step in newest}
    files = await load(session, Case.id.in_({step.case_pk for step in newest}))
    steps = await _grouped(
        session,
        select(CaseStep.case_pk, CaseStep)
        .where(CaseStep.case_pk.in_([file.case.id for file in files]))
        .order_by(CaseStep.id),
    )
    found = []
    for file in files:
        file.steps = steps[file.case.id]
        line = {"run": file.run.id, "run_id": file.run.run_id, "case": file.case.id, "case_id": file.case.city_case_id}
        found += [line | step for step in Sight.of(file, None).steps(file) if step["id"] in wanted]
    return sorted(found, key=lambda step: (step["run"], step["at"], step["id"]), reverse=True)


async def _grouped(session: AsyncSession, query: Any) -> defaultdict[int, list[Any]]:
    found = defaultdict(list)
    for case_pk, item in await session.execute(query):
        found[case_pk].append(item)
    return found


# Money spent on models


async def costs_by_subject(session: AsyncSession) -> dict[str, Decimal]:
    query = select(LlmCall.subject, func.sum(LlmCall.cost_usd)).where(LlmCall.subject.like("run#%"))
    rows = await session.execute(query.group_by(LlmCall.subject))
    return {subject: cost or Decimal(0) for subject, cost in rows}


def cost_of(case: Case, messages: Sequence[Message], costs: dict[str, Decimal]) -> Decimal:
    """What we paid until now. The closing saved the same number in the case."""
    subjects = [case_subject(case), *(message_subject(message) for message in messages)]
    return sum((costs.get(subject, Decimal(0)) for subject in subjects), Decimal(0))


# What the front end gets


def summary(file: CaseFile, bank: str | None, links: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    """One line of a list. `links` are the accounts it shares with other cases, from `links.find_links`."""
    case, sight = file.case, Sight.of(file, bank)
    readable = [message for message in file.messages if sight.may_read(message)]
    payments = file.assessment.payments if file.assessment else []
    path = sight.money_path(file)
    reached = [step for step in path if sight.owns(step["to_account"])]
    stolen = sum(p["amount"] for p in payments) if sight.follows_the_money else sum(s["stolen"] for s in reached)
    freezes = sight.freezes(file)
    return {
        "id": case.id,
        "case_id": case.city_case_id,
        "run_id": file.run.run_id,
        "run_is_live": file.run.status in RunStatus.ACTIVE,
        "kind": case.kind,
        "status": case.status,
        "outcome": case.outcome if sight.role != Role.WRITER_BANK else None,  # it tells about the owner's money
        "opened_at": case.opened_at,
        "closed_at": case.closed_at,
        "role": sight.role,
        "about": (readable[0].facts or {}).get("summary") if readable else None,
        "customer": readable[0].payload["customer"]["name"] if readable and bank else None,
        "verdict": file.assessment.verdict if file.assessment and sight.role != Role.WRITER_BANK else None,
        "amount": stolen if payments and sight.role != Role.WRITER_BANK else None,
        "frozen": sum(freeze.amount for freeze in freezes if state_of(freeze, file.run) in ALIVE),
        "banks": sorted({account["bank"] for account in file.accounts()} if sight.follows_the_money else []),
        "urgent": urgent(file, sight),
        "unsure": is_unsure(file, sight),
        "linked": [link["account_id"] for link in links],
        "cost_usd": case.llm_cost_usd if case.llm_cost_usd is not None else file.cost,
    }


def detail(file: CaseFile, bank: str | None, links: Sequence[dict[str, Any]] = ()) -> dict[str, Any]:
    sight = Sight.of(file, bank)
    claim = file.assessment.details["claim"] if file.assessment else {}
    accounts = [sight.account(judged, claim) for judged in file.accounts()]
    readable = {message.id: message for message in file.messages if sight.may_read(message)}
    letters = [
        {"to": readable[reply.message_pk].message_id, "topic": reply.topic, "text": reply.text}
        for reply in file.replies
        if reply.message_pk in readable
    ]
    if file.case.message_to_caller and file.messages[0].id in readable:  # the city sends the closing to the first
        letters.append({"to": file.messages[0].message_id, "topic": "CLOSING", "text": file.case.message_to_caller})
    return summary(file, bank, links) | {
        "links": links,
        "note": NOTES[sight.role],
        "messages": [sight.message(message) for message in readable.values()],
        "hidden_messages": len(file.messages) - len(readable) if sight.follows_the_money else 0,
        "letters": letters,
        "money_path": sight.money_path(file),
        "accounts": [account for account in accounts if account is not None],
        "freezes": [freeze_line(freeze, file.run) for freeze in sight.freezes(file)],
        "unsure_about": sight.unsure(file),
        "steps": sight.steps(file),
        "report": file.case.report_to_bank if sight.role == Role.ADMIN else None,
    }


def freeze_line(freeze: Freeze, run: Run) -> dict[str, Any]:
    names = ("freeze_id", "account_id", "bank", "amount", "kind", "basis", "evidence", "started_at")
    line = {name: getattr(freeze, name) for name in names}
    status = state_of(freeze, run)
    return line | {"status": status, "ends_at": freeze.expires_at if freeze.kind == "TEMPORARY" and status in ALIVE else None}


def urgent(file: CaseFile, sight: Sight) -> list[str]:
    """What an officer should look at now. The system goes on by itself in any case."""
    if file.case.status == CaseStatus.CUT_OFF:
        return ["The run ended before this case was closed."]
    if file.case.status != CaseStatus.OPEN or file.run.status not in RunStatus.ACTIVE:
        return []
    found = []
    held: defaultdict[str, int] = defaultdict(int)
    for freeze in sight.freezes(file):
        if freeze.status in ALIVE:
            held[freeze.account_id] += freeze.amount
        if freeze.status == "UNDER_REVIEW":
            found.append(f"Freeze {freeze.freeze_id} must be confirmed under a new rule.")
        elif freeze.status in ALIVE and freeze.kind == "TEMPORARY":
            found.append(f"Freeze {freeze.freeze_id} is temporary and ends unless it is confirmed.")
    for judged in file.accounts():
        loose = judged["stolen_left"] - held[judged["account_id"]]
        is_ours = sight.follows_the_money or sight.owns(judged["account_id"])
        if is_ours and judged["advice"] in ("FREEZE", "ASK") and loose >= timing.MIN_FREEZE:
            found.append(f"{loose:,} Tk of stolen money is still loose in {judged['account_id']}.")
    return found


def is_unsure(file: CaseFile, sight: Sight) -> bool:
    if sight.role == Role.WRITER_BANK:
        return False
    seen = [judged for judged in file.accounts() if sight.owns(judged["account_id"])]
    low = any(judged["confidence"] == "LOW" and judged["advice"] != "LEAVE" for judged in seen)
    return low or (file.assessment is not None and file.assessment.verdict == "UNSURE") or bool(sight.unsure(file))
