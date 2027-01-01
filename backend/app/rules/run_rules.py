"""The rule book of one run: the prepared library plus the changes that banks announced in that run."""

import asyncio
import hashlib
import logging
from datetime import date
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from app.city import CityClient
from app.db import Sessions
from app.llm import LlmError
from app.models import Document, Event, Rule, Run, RunRuleChange
from app.rules.book import RuleBook, RuleChange, rules_not_read
from app.rules.checks import Extracted
from app.rules.extract import RuleExtractor
from app.rules.schema import DocumentRules

log = logging.getLogger(__name__)


class RunRules:
    def __init__(self, sessions: Sessions, city: CityClient, extractor: RuleExtractor | None) -> None:
        self._sessions = sessions
        self._city = city
        self._extractor = extractor
        self._library: list[Extracted] | None = None
        self._reading: dict[tuple[int, str], asyncio.Task[None]] = {}

    async def book(self, run: Run, on: date) -> RuleBook:
        """Never waits for the model: a change that is still being read is marked as such."""
        if not self._library:
            self._library = await self._load_library()
        async with self._sessions() as session:
            events = (
                await session.scalars(
                    select(Event).where(Event.run_pk == run.id, Event.kind == "RULE_CHANGE").order_by(Event.n)
                )
            ).all()
            read = {
                row.document_id: DocumentRules.model_validate(row.rules)
                for row in await session.scalars(select(RunRuleChange).where(RunRuleChange.run_pk == run.id))
            }
        changes = []
        for event in events:
            document = _to_document(event.payload["document"])
            if document.id not in read:
                self._start_reading(run, event.payload["document"])
            changes.append(
                RuleChange(event.payload["bank"], event.payload["withdrawn"], document, read.get(document.id))
            )
        return RuleBook(self._library, on, changes)

    async def stop(self) -> None:
        tasks = list(self._reading.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _load_library(self) -> list[Extracted]:
        async with self._sessions() as session:
            rows = await session.execute(select(Document, Rule).join(Rule, Rule.document_id == Document.id))
            items = [Extracted(document, DocumentRules.model_validate(rule.rules)) for document, rule in rows]
        if not items:
            log.error("no bank rules in the database, so nothing can be frozen: run python -m app.rules")
        return items

    def _start_reading(self, run: Run, raw: dict[str, Any]) -> None:
        key = (run.id, raw["id"])
        if key not in self._reading:
            task = asyncio.create_task(self._read(run, raw))
            self._reading[key] = task
            task.add_done_callback(lambda _: self._reading.pop(key, None))

    async def _read(self, run: Run, raw: dict[str, Any]) -> None:
        try:
            document = _to_document(raw)
            if raw.get("attachment"):
                document.pdf = await self._city.read_attachment(run.run_id, raw["attachment"]["url"])
                document.content_hash = hashlib.sha256(document.pdf).hexdigest()
            rules, read_by = await self._rules_of(document)
            async with self._sessions.begin() as session:
                await session.execute(
                    insert(RunRuleChange)
                    .values(
                        run_pk=run.id, document_id=document.id, content_hash=document.content_hash,
                        rules=rules.model_dump(mode="json"), read_by=read_by,
                    )
                    .on_conflict_do_nothing()
                )  # fmt: skip
            log.info("run %s: %s read by %s", run.run_id, document.id, read_by)
        except Exception as error:  # the next look at the rules starts it again
            log.warning("run %s: rule change not read: %s", run.run_id, type(error).__name__)

    async def _rules_of(self, document: Document) -> tuple[DocumentRules, str]:
        async with self._sessions() as session:
            known = await session.scalar(
                select(RunRuleChange)
                .where(RunRuleChange.content_hash == document.content_hash, RunRuleChange.read_by != NOT_READ)
                .limit(1)
            )
        if known is not None:  # the same words in another run
            return DocumentRules.model_validate(known.rules), known.read_by
        if self._extractor is not None:
            try:
                rules = await self._extractor.extract_change(document)
                return rules, self._extractor.rules_model
            except LlmError as error:
                log.warning("%s: %s, so we will send every proof we have", document.id, error)
        return rules_not_read(document), NOT_READ


NOT_READ = "NOBODY"


def _to_document(raw: dict[str, Any]) -> Document:
    text = raw["body"] or ""
    return Document(
        id=raw["id"],
        issuer=raw["issuer"],
        title=raw["title"],
        issued=date.fromisoformat(raw["issued"]),
        effective=date.fromisoformat(raw["effective"]),
        replaces=raw["replaces"],
        text=text,
        pdf=None,
        content_hash=hashlib.sha256(text.encode()).hexdigest(),
    )
