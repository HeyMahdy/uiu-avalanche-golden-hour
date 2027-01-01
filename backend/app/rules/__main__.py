"""Prepare the bank rules before a run: python -m app.rules

Downloads every document, lets the model read the ones that are new or changed, checks the
answers, saves them and writes docs/rules-review.md. Safe to run again at any time.
"""

import argparse
import asyncio
import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from app.city import CityClient
from app.config import Settings
from app.db import Sessions, create_engine, create_sessions, create_tables
from app.documents import sync_documents
from app.llm import Llm, LlmError
from app.models import Document, LlmCall, Rule
from app.rules.checks import Extracted, Flag, check_document, check_library, settle_date, standings
from app.rules.extract import RuleExtractor
from app.rules.review import render_review
from app.rules.schema import DocumentRules

REVIEW_FILE = Path(__file__).resolve().parents[3] / "docs" / "rules-review.md"
MODEL_CALLS_AT_ONCE = 16


async def read_new_documents(extractor: RuleExtractor, sessions: Sessions) -> dict[str, str]:
    """Extract the documents without current rules. Returns the ones that failed, with the reason."""
    async with sessions() as session:
        query = select(Document).outerjoin(
            Rule,
            (Rule.document_id == Document.id)
            & (Rule.content_hash == Document.content_hash)
            & (Rule.extractor == extractor.id),
        )
        pending = (await session.scalars(query.where(Rule.document_id.is_(None)).order_by(Document.id))).all()
    print(f"{len(pending)} documents to read with {extractor.id}")
    slots = asyncio.Semaphore(MODEL_CALLS_AT_ONCE)
    failed: dict[str, str] = {}

    async def read(document: Document) -> None:
        async with slots:
            try:
                rules = await extractor.extract(document)
            except LlmError as error:
                failed[document.id] = str(error)
                print(f"  {document.id}: {error}")
                return
        values = {
            "content_hash": document.content_hash,
            "extractor": extractor.id,
            "rules": rules.model_dump(mode="json"),
            "flags": [],
        }
        async with sessions.begin() as session:
            await session.execute(
                insert(Rule)
                .values(document_id=document.id, **values)
                .on_conflict_do_update(index_elements=["document_id"], set_=values)
            )

    await asyncio.gather(*(read(document) for document in pending))
    return failed


async def check_and_review(sessions: Sessions, extractor_id: str, failed: dict[str, str], on: date) -> str:
    """Save the flags of every document and return the text of the review file."""
    async with sessions.begin() as session:
        documents = (await session.scalars(select(Document))).all()
        rows = {row.document_id: row for row in await session.scalars(select(Rule))}
        items, missing = [], {}
        for document in documents:
            row = rows.get(document.id)
            if row and row.content_hash == document.content_hash and row.extractor == extractor_id:
                items.append(Extracted(document, DocumentRules.model_validate(row.rules)))
            else:
                missing[document.id] = failed.get(document.id, "not read yet")

        for item in items:
            settle_date(item)
            rows[item.document.id].rules = item.rules.model_dump(mode="json")
        library_flags = check_library(items, on)
        flags: dict[str, list[Flag]] = {}
        for item in items:
            identifier = item.document.id
            flags[identifier] = check_document(item) + library_flags.get(identifier, [])
            rows[identifier].flags = [flag.as_dict() for flag in flags[identifier]]
        cost: Decimal | None = await session.scalar(
            select(func.sum(LlmCall.cost_usd)).where(LlmCall.purpose == "RULE_EXTRACTION")
        )
    previous = REVIEW_FILE.read_text(encoding="utf-8") if REVIEW_FILE.exists() else ""
    return render_review(items, flags, standings(items, on), missing, on, extractor_id, cost, previous)


async def prepare(on: date, skip_download: bool) -> int:
    settings = Settings()
    api_key = settings.openai_api_key.get_secret_value()
    engine = create_engine(settings)
    sessions = create_sessions(engine)
    try:
        await create_tables(engine)
        if not skip_download:
            city = CityClient(settings.city_url, settings.city_key.get_secret_value())
            try:
                print(f"{await sync_documents(city, sessions)} documents downloaded")
            finally:
                await city.close()
        if not api_key:
            print("OPENAI_API_KEY is missing in .env, so no document was read.", file=sys.stderr)
            return 1
        llm = Llm(api_key, sessions)
        extractor = RuleExtractor(llm, settings.openai_model, settings.openai_rules_model)
        try:
            failed = await read_new_documents(extractor, sessions)
        finally:
            await llm.close()
        review = await check_and_review(sessions, extractor.id, failed, on)
        REVIEW_FILE.parent.mkdir(exist_ok=True)
        REVIEW_FILE.write_text(review, encoding="utf-8", newline="\n")
        print(f"wrote {REVIEW_FILE}")
        return 1 if failed else 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--on", type=date.fromisoformat, default=date.today(), help="judge standing on this day")
    parser.add_argument("--skip-download", action="store_true", help="use the documents already in the database")
    arguments = parser.parse_args()
    sys.exit(asyncio.run(prepare(arguments.on, arguments.skip_download)))
