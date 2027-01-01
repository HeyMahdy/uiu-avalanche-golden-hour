"""The bank portal. The bank always comes from the officer's session, and never from the request."""

from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, StringConstraints
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Document, Message, Notice, Reply, Rule, Run
from app.portal.access import Sight, concerns
from app.portal.auth import Db, Officer, officer
from app.portal.cases import detail, freeze_line, load, load_one, summary
from app.portal.links import find_links
from app.rules.checks import Extracted, standings
from app.rules.schema import DocumentRules

router = APIRouter(prefix="/bank")
Who = Annotated[Officer, Depends(officer)]
LATEST_ANSWERS = 20


@router.get("/cases")
async def get_cases(who: Who, db: Db) -> list[dict[str, Any]]:
    async with db() as session:
        files = await load(session, concerns(who.bank))
        links = await find_links(session, files, who.bank)
    return [summary(file, who.bank, links.get(file.case.id, [])) for file in files]


@router.get("/cases/{case_pk}")
async def get_case(case_pk: int, who: Who, db: Db) -> dict[str, Any]:
    async with db() as session:
        file = await load_one(session, case_pk, who.bank)
        links = await find_links(session, [file], who.bank) if file else {}
    if file is None:  # the same answer for another bank's case and for none, so that it tells nothing
        raise HTTPException(404, "There is no such case at your bank.")
    return detail(file, who.bank, links.get(case_pk, []))


@router.get("/freezes")
async def get_freezes(who: Who, db: Db) -> list[dict[str, Any]]:
    async with db() as session:
        files = await load(session, concerns(who.bank))
    return [
        freeze_line(freeze, file.run)
        | {"case": file.case.id, "case_id": file.case.city_case_id, "run_id": file.run.run_id}
        | {"is_own": freeze.bank == who.bank, "outcome": file.case.outcome}
        for file in files
        for freeze in Sight.of(file, who.bank).freezes(file)
    ]


# Notices


class NoticeText(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=120)]
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=1000)]


@router.get("/notices")
async def get_notices(who: Who, db: Db) -> list[dict[str, Any]]:
    query = select(Notice).where(Notice.bank_id == who.bank, Notice.removed_at.is_(None))
    async with db() as session:
        return [_notice(item) for item in await session.scalars(query.order_by(Notice.written_at.desc()))]


@router.post("/notices", status_code=201)
async def post_notice(body: NoticeText, who: Who, db: Db) -> dict[str, Any]:
    async with db.begin() as session:
        return await _add_notice(session, body, who)


@router.put("/notices/{notice_id}")
async def put_notice(notice_id: int, body: NoticeText, who: Who, db: Db) -> dict[str, Any]:
    """Replaces a notice. The next answer to a customer uses the new one."""
    async with db.begin() as session:
        await _remove_notice(session, notice_id, who)
        return await _add_notice(session, body, who)


@router.delete("/notices/{notice_id}")
async def delete_notice(notice_id: int, who: Who, db: Db) -> dict[str, bool]:
    async with db.begin() as session:
        await _remove_notice(session, notice_id, who)
    return {"ok": True}


async def _add_notice(session: AsyncSession, body: NoticeText, who: Officer) -> dict[str, Any]:
    notice = Notice(bank_id=who.bank, title=body.title, text=body.text, written_by=who.name)
    session.add(notice)
    await session.flush()
    await session.refresh(notice)
    return _notice(notice)


async def _remove_notice(session: AsyncSession, notice_id: int, who: Officer) -> None:
    notice = await session.get(Notice, notice_id, with_for_update=True)
    if notice is None or notice.bank_id != who.bank or notice.removed_at is not None:
        raise HTTPException(404, "There is no such notice at your bank.")
    notice.removed_at = datetime.now(UTC)


def _notice(item: Notice) -> dict[str, Any]:
    return {name: getattr(item, name) for name in ("id", "title", "text", "written_at", "written_by")}


@router.get("/answers")
async def get_answers(who: Who, db: Db) -> list[dict[str, Any]]:
    """The latest answers to ordinary questions of the bank's customers, to see whether the notices arrive."""
    query = (
        select(Message, Reply, Run.run_id)
        .join(Reply, Reply.message_pk == Message.id)
        .join(Run, Run.id == Message.run_pk)
        .where(Reply.topic == "ANSWER", Message.payload["bank"].astext == who.bank)
        .order_by(Reply.sent_at.desc())
        .limit(LATEST_ANSWERS)
    )
    async with db() as session:
        return [
            {"id": message.id, "run_id": run_id, "question": message.payload["text"], "answer": reply.text,
             "sent_at": reply.sent_at}
            for message, reply, run_id in await session.execute(query)
        ]  # fmt: skip


# Documents: to read, not to change


@router.get("/documents")
async def get_documents(who: Who, db: Db) -> list[dict[str, Any]]:
    async with db() as session:
        items, today = await _library(session), datetime.now(UTC).date()
    standing = standings(items, today)
    return [
        {
            "id": item.document.id, "issuer": item.document.issuer, "title": item.document.title,
            "effective": item.document.effective, "replaces": item.document.replaces,
            "standing": standing[item.document.id], "summary": item.rules.summary,
            "about_freezes": item.rules.sets_freeze_rules, "text": item.document.text,
            "has_file": item.document.pdf is not None,
        }
        for item in sorted(items, key=lambda item: item.document.effective, reverse=True)
        if item.document.issuer in (who.bank, "CITY")
    ]  # fmt: skip


@router.get("/documents/{document_id}/file")
async def get_document_file(document_id: str, who: Who, db: Db) -> Response:
    async with db() as session:
        document = await session.get(Document, document_id)
    if document is None or document.issuer not in (who.bank, "CITY") or document.pdf is None:
        raise HTTPException(404, "There is no such file for your bank.")
    return Response(document.pdf, media_type="application/pdf", headers={"X-Content-Type-Options": "nosniff"})


async def _library(session: AsyncSession) -> list[Extracted]:
    rows = await session.execute(select(Document, Rule).join(Rule, Rule.document_id == Document.id))
    return [Extracted(document, DocumentRules.model_validate(rule.rules)) for document, rule in rows]

