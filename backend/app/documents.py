"""Downloads the bank documents and keeps them in the database."""

import asyncio
import hashlib
import io
import json
from datetime import date
from typing import Any

from pypdf import PdfReader
from pypdf.errors import PyPdfError
from sqlalchemy.dialects.postgresql import insert

from app.city import CityClient
from app.db import Sessions
from app.models import Document


async def sync_documents(city: CityClient, sessions: Sessions) -> int:
    """Store the whole library, and return how many documents it has."""
    listed = await city.list_documents()
    rows = await asyncio.gather(*(_to_row(city, document) for document in listed))
    async with sessions.begin() as session:
        for row in rows:
            statement = insert(Document).values(row)
            await session.execute(
                statement.on_conflict_do_update(
                    index_elements=["id"],
                    set_={name: statement.excluded[name] for name in row if name != "id"},
                )
            )
    return len(rows)


async def _to_row(city: CityClient, listed: dict[str, Any]) -> dict[str, Any]:
    pdf = await city.read_document_file(listed["id"]) if listed["attachment"] else None
    text = await asyncio.to_thread(_pdf_text, pdf) if pdf else listed["body"] or ""
    fields = {name: listed[name] for name in ("id", "issuer", "title", "issued", "effective", "replaces")}
    fingerprint = json.dumps(fields, sort_keys=True).encode() + (pdf or text.encode())
    return {
        **fields,
        "issued": date.fromisoformat(listed["issued"]),
        "effective": date.fromisoformat(listed["effective"]),
        "text": text,
        "pdf": pdf,
        "content_hash": hashlib.sha256(fingerprint).hexdigest(),
    }


def _pdf_text(pdf: bytes) -> str:
    """The text layer. Empty for a scan, and for a file we cannot open: the model then reads the image."""
    try:
        return "\n\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(pdf)).pages).strip()
    except PyPdfError:
        return ""
