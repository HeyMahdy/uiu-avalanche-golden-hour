"""All tables."""

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Index, Numeric, Text, UniqueConstraint, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


class Base(DeclarativeBase):
    type_annotation_map = {
        datetime: DateTime(timezone=True),
        dict[str, Any]: JSONB,
        list[dict[str, Any]]: JSONB,
        str: Text,
    }


class RunStatus:
    JOINING = "JOINING"
    RUNNING = "RUNNING"
    ENDED = "ENDED"
    ABANDONED = "ABANDONED"  # the server no longer knows this run
    ACTIVE = (JOINING, RUNNING)


class BankStatus:
    PENDING = "PENDING"
    CONNECTED = "CONNECTED"
    FAILED = "FAILED"


class Run(Base):
    """One play of a problem.

    Ids such as R-1 repeat between servers and between Test Runner containers, so our own
    `id` is the only safe key. `instance` counts the different runs seen under one run_id.
    """

    __tablename__ = "runs"
    __table_args__ = (UniqueConstraint("server", "run_id", "instance"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    server: Mapped[str]
    run_id: Mapped[str]
    instance: Mapped[int]
    status: Mapped[str] = mapped_column(default=RunStatus.JOINING)
    processed_n: Mapped[int] = mapped_column(default=0)
    starts_at: Mapped[datetime | None]
    ends_at: Mapped[datetime | None]
    seconds_per_minute: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RunBank(Base):
    """A bank that joined a run. Only a hash of its token is kept."""

    __tablename__ = "run_banks"

    run_pk: Mapped[int] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    bank: Mapped[str] = mapped_column(primary_key=True)
    token_hash: Mapped[str]
    status: Mapped[str] = mapped_column(default=BankStatus.PENDING)
    error: Mapped[str | None]
    connected_at: Mapped[datetime | None]


class Event(Base):
    """An event exactly once, however often and by whichever route it arrived."""

    __tablename__ = "events"
    __table_args__ = (
        UniqueConstraint("run_pk", "n"),
        Index("ix_events_unprocessed", "run_pk", "n", postgresql_where=text("processed_at IS NULL")),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    run_pk: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    n: Mapped[int]
    kind: Mapped[str]
    at: Mapped[datetime]
    payload: Mapped[dict[str, Any]]
    source: Mapped[str]
    received_at: Mapped[datetime] = mapped_column(server_default=func.now())
    processed_at: Mapped[datetime | None]
    error: Mapped[str | None]


class ActionStatus:
    SENDING = "SENDING"  # recorded, but we do not know yet that the city has it
    STARTED = "STARTED"
    FINISHED = "FINISHED"
    REFUSED = "REFUSED"  # the city did not accept the request


class Action(Base):
    """The ledger: every action is written here before it is sent."""

    __tablename__ = "actions"
    __table_args__ = (UniqueConstraint("run_pk", "city_action_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_pk: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    case_id: Mapped[str]
    type: Mapped[str]
    request: Mapped[dict[str, Any]]
    idempotency_key: Mapped[str] = mapped_column(unique=True)
    status: Mapped[str] = mapped_column(default=ActionStatus.SENDING)
    attempts: Mapped[int] = mapped_column(default=0)
    city_action_id: Mapped[str | None]
    ready_at: Mapped[datetime | None]
    result: Mapped[dict[str, Any] | None]
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    finished_at: Mapped[datetime | None]


class MessageStatus:
    NEW = "NEW"
    READ = "READ"  # facts are saved, so the model is never asked twice
    DONE = "DONE"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"  # the run had already ended
    OPEN = (NEW, READ)


class Message(Base):
    """A customer's message, the facts that the model found in it, and the kind our code gave it."""

    __tablename__ = "messages"
    __table_args__ = (UniqueConstraint("run_pk", "message_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_pk: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    message_id: Mapped[str]
    received_at: Mapped[datetime]
    payload: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(default=MessageStatus.NEW)
    facts: Mapped[dict[str, Any] | None]
    triage: Mapped[dict[str, Any] | None]
    kind: Mapped[str | None]
    error: Mapped[str | None]


class Assessment(Base):
    """What the fraud engine decided about a theft report. A new look adds a row, so nothing is lost."""

    __tablename__ = "assessments"

    id: Mapped[int] = mapped_column(primary_key=True)
    message_pk: Mapped[int] = mapped_column(ForeignKey("messages.id"), index=True)
    city_time: Mapped[datetime]  # the records as they stood then
    verdict: Mapped[str]
    payments: Mapped[list[dict[str, Any]]]
    details: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class CaseKind:
    THEFT = "THEFT"
    FROZEN_MONEY = "FROZEN_MONEY"
    REFUSED = "REFUSED"  # a request that we must not act on
    DUPLICATE = "DUPLICATE"  # a closed case already covers it


class CaseStatus:
    OPEN = "OPEN"
    CLOSED = "CLOSED"
    CUT_OFF = "CUT_OFF"  # the run ended before we closed it


class Case(Base):
    """One matter at the city's desk, and how it ended."""

    __tablename__ = "cases"
    __table_args__ = (UniqueConstraint("run_pk", "city_case_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_pk: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    city_case_id: Mapped[str]
    kind: Mapped[str]
    status: Mapped[str] = mapped_column(default=CaseStatus.OPEN)
    outcome: Mapped[str | None]
    opened_at: Mapped[datetime]  # city time, like closed_at
    closed_at: Mapped[datetime | None]
    message_to_caller: Mapped[str | None]
    report_to_bank: Mapped[str | None]
    evidence: Mapped[list[str] | None] = mapped_column(JSONB)
    unsure_about: Mapped[list[str] | None] = mapped_column(JSONB)
    llm_cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))


class CaseMessage(Base):
    """A message belongs to one case at most."""

    __tablename__ = "case_messages"

    message_pk: Mapped[int] = mapped_column(ForeignKey("messages.id"), primary_key=True)
    case_pk: Mapped[int] = mapped_column(ForeignKey("cases.id"), index=True)


class CaseStep(Base):
    """What happened in a case, in order. `key` keeps a step from being written twice after a restart."""

    __tablename__ = "case_steps"
    __table_args__ = (UniqueConstraint("case_pk", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    case_pk: Mapped[int] = mapped_column(ForeignKey("cases.id"))
    key: Mapped[str]
    city_time: Mapped[datetime]
    kind: Mapped[str]
    text: Mapped[str]
    details: Mapped[dict[str, Any]]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class Evidence(Base):
    """What a caller told or sent us. A claim, not a fact."""

    __tablename__ = "evidence"
    __table_args__ = (UniqueConstraint("run_pk", "evidence_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_pk: Mapped[int] = mapped_column(ForeignKey("runs.id"))
    case_pk: Mapped[int] = mapped_column(ForeignKey("cases.id"), index=True)
    evidence_id: Mapped[str]
    info: Mapped[str]
    text: Mapped[str]
    attachments: Mapped[list[dict[str, Any]]]
    facts: Mapped[dict[str, Any] | None]


class Freeze(Base):
    """A freeze that our requests made."""

    __tablename__ = "freezes"

    run_pk: Mapped[int] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    freeze_id: Mapped[str] = mapped_column(primary_key=True)
    case_pk: Mapped[int] = mapped_column(ForeignKey("cases.id"), index=True)
    account_id: Mapped[str]
    bank: Mapped[str]
    amount: Mapped[int]
    kind: Mapped[str]
    basis: Mapped[str]
    status: Mapped[str]
    evidence: Mapped[list[str]] = mapped_column(JSONB)
    started_at: Mapped[datetime]  # city time, like the next three
    renewed_at: Mapped[datetime | None]  # the last start
    expires_at: Mapped[datetime | None]  # as far as we know: banks do not always keep to their documents
    ended_at: Mapped[datetime | None]


class SuspectAccount(Base):
    """An account that a case judged to be part of a theft. Two cases with the same one in a run are linked."""

    __tablename__ = "suspect_accounts"

    case_pk: Mapped[int] = mapped_column(ForeignKey("cases.id"), primary_key=True)
    account_id: Mapped[str] = mapped_column(primary_key=True)
    run_pk: Mapped[int] = mapped_column(ForeignKey("runs.id"), index=True)
    stolen: Mapped[int]  # how much of this victim's money reached the account
    since: Mapped[datetime]  # city time


class Reply(Base):
    """An answer to a customer outside the closing of a case. `topic` allows one of each kind."""

    __tablename__ = "replies"

    message_pk: Mapped[int] = mapped_column(ForeignKey("messages.id"), primary_key=True)
    topic: Mapped[str] = mapped_column(primary_key=True)
    text: Mapped[str]
    sent_at: Mapped[datetime] = mapped_column(server_default=func.now())


class RunRuleChange(Base):
    """A document that a bank replaced during a run. It counts for that run only."""

    __tablename__ = "run_rule_changes"

    run_pk: Mapped[int] = mapped_column(ForeignKey("runs.id"), primary_key=True)
    document_id: Mapped[str] = mapped_column(primary_key=True)
    content_hash: Mapped[str]
    rules: Mapped[dict[str, Any]]
    read_by: Mapped[str]


class Document(Base):
    """A bank document as the city published it. The library is the same on every server."""

    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(primary_key=True)
    issuer: Mapped[str]
    title: Mapped[str]
    issued: Mapped[date]
    effective: Mapped[date]
    replaces: Mapped[str | None]
    text: Mapped[str]  # empty for a scan, which has no text to copy
    pdf: Mapped[bytes | None]
    content_hash: Mapped[str]
    fetched_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class Rule(Base):
    """What the model found in one document, and what our checks say about it."""

    __tablename__ = "rules"

    document_id: Mapped[str] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    content_hash: Mapped[str]
    extractor: Mapped[str]
    rules: Mapped[dict[str, Any]]
    flags: Mapped[list[dict[str, Any]]]
    extracted_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class LlmCall(Base):
    """One call to a model, with its estimated cost."""

    __tablename__ = "llm_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    purpose: Mapped[str]
    subject: Mapped[str]  # what the call was about, such as a document id
    model: Mapped[str]
    input_tokens: Mapped[int] = mapped_column(default=0)
    cached_tokens: Mapped[int] = mapped_column(default=0)
    output_tokens: Mapped[int] = mapped_column(default=0)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))  # null when the price is unknown
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class BankAccess:
    """May the officers of a bank use the portal? The desk works for every bank, whatever this says."""

    PENDING = "PENDING"
    APPROVED = "APPROVED"
    SUSPENDED = "SUSPENDED"


class Bank(Base):
    """A bank that signed up for the portal."""

    __tablename__ = "banks"

    id: Mapped[str] = mapped_column(primary_key=True)
    access: Mapped[str] = mapped_column(default=BankAccess.PENDING)
    signed_up_at: Mapped[datetime] = mapped_column(server_default=func.now())
    decided_at: Mapped[datetime | None]


class UserRole:
    ADMIN = "ADMIN"
    OFFICER = "OFFICER"


class User(Base):
    """Somebody who can sign in: our own admin, or a fraud officer of one bank."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(unique=True)
    name: Mapped[str]
    role: Mapped[str]
    bank_id: Mapped[str | None] = mapped_column(ForeignKey("banks.id", ondelete="CASCADE"))
    password_hash: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(server_default=func.now())


class UserSession(Base):
    """A browser that is signed in. Only a hash of its token is kept."""

    __tablename__ = "user_sessions"

    token_hash: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    expires_at: Mapped[datetime]


class Notice(Base):
    """A short message that a bank wrote itself. It helps to answer questions and never allows a freeze."""

    __tablename__ = "notices"

    id: Mapped[int] = mapped_column(primary_key=True)
    bank_id: Mapped[str] = mapped_column(ForeignKey("banks.id"), index=True)
    title: Mapped[str]
    text: Mapped[str]
    written_at: Mapped[datetime] = mapped_column(server_default=func.now())
    written_by: Mapped[str]
    removed_at: Mapped[datetime | None]  # kept, because earlier answers were built on it
