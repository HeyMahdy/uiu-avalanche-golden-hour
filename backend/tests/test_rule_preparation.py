"""Build step 5: documents, the model and the database together. No real model is called."""

import io
import json
from datetime import date
from decimal import Decimal

import httpx
import httpx2
import pytest
from pypdf import PdfWriter
from sqlalchemy import select
from test_rule_checks import EMPTY

import app.rules.__main__ as preparation
from app.city import CityClient
from app.documents import _pdf_text, sync_documents
from app.llm import Llm, LlmError
from app.models import Document, LlmCall, Rule
from app.rules.extract import RuleExtractor
from app.rules.schema import DocumentRules

TODAY = date(2027, 1, 1)


def blank_pdf() -> bytes:
    """A PDF without text, as a scan is."""
    writer, file = PdfWriter(), io.BytesIO()
    writer.add_blank_page(width=100, height=100)
    writer.write(file)
    return file.getvalue()


SCAN = blank_pdf()


class Library:
    def __init__(self) -> None:
        self.bodies: dict[str, str | None] = {"N-1": "Up to 40,000 Tk.", "N-2": None}

    def answer(self, request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/file"):
            return httpx.Response(200, content=SCAN)
        documents = [
            {
                "id": identifier, "issuer": "NEON", "title": "T", "issued": "2026-01-01", "effective": "2026-02-01",
                "replaces": None, "body": body, "attachment": None if body else {"id": identifier},
            }
            for identifier, body in self.bodies.items()
        ]
        return httpx.Response(200, json={"documents": documents, "total": len(documents), "next": None})


class FakeModel:
    """Answers like the Responses API."""

    def __init__(self) -> None:
        self.requests: list[dict] = []
        self.status = 200
        self.text = json.dumps(EMPTY)

    def answer(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(json.loads(request.read()))
        if self.status != 200:
            return httpx2.Response(self.status, json={"error": {"message": "no", "code": "bad_request"}})
        message = {
            "id": "m", "type": "message", "role": "assistant", "status": "completed",
            "content": [{"type": "output_text", "text": self.text, "annotations": []}],
        }
        usage = {
            "input_tokens": 1000, "output_tokens": 200, "total_tokens": 1200,
            "input_tokens_details": {"cached_tokens": 400, "cache_write_tokens": 100},
            "output_tokens_details": {"reasoning_tokens": 0},
        }
        return httpx2.Response(
            200,
            json={
                "id": "r", "object": "response", "created_at": 0, "status": "completed", "model": "m",
                "output": [message], "usage": usage, "parallel_tool_calls": False, "tool_choice": "auto", "tools": [],
            },
        )


@pytest.fixture
def model() -> FakeModel:
    return FakeModel()


@pytest.fixture
def llm(sessions, model) -> Llm:
    return Llm("key", sessions, httpx2.AsyncClient(transport=httpx2.MockTransport(model.answer)))


@pytest.fixture
def extractor(llm) -> RuleExtractor:
    return RuleExtractor(llm, "gpt-6-luna", "gpt-6.2-sol")


@pytest.fixture
async def library(sessions) -> Library:
    library = Library()
    await sync(library, sessions)
    return library


async def sync(library, sessions) -> None:
    city = CityClient("http://city.test", "key", httpx.MockTransport(library.answer))
    await sync_documents(city, sessions)
    await city.close()


async def everything(sessions, table) -> list:
    async with sessions() as session:
        return list((await session.scalars(select(table))).all())


async def test_texts_and_pdfs_are_stored(sessions, library):
    stored = {document.id: document for document in await everything(sessions, Document)}
    assert (stored["N-1"].text, stored["N-1"].pdf) == ("Up to 40,000 Tk.", None)
    assert (stored["N-2"].text, stored["N-2"].pdf) == ("", SCAN)


def test_pdf_that_cannot_be_opened_counts_as_a_scan():
    assert _pdf_text(b"not a pdf") == ""


async def test_model_gets_text_as_text_and_a_scan_as_a_detailed_file(sessions, library, extractor, model):
    for document in sorted(await everything(sessions, Document), key=lambda d: d.id):
        await extractor.extract(document)
    text, scan = (request["input"][0]["content"] for request in model.requests)
    assert "Up to 40,000 Tk." in text[0]["text"]
    assert scan[1]["type"] == "input_file" and scan[1]["detail"] == "high"
    assert model.requests[0]["text"]["format"]["strict"] is True
    assert model.requests[0]["store"] is False


async def test_cost_of_each_call_is_recorded(sessions, llm):
    await llm.extract("gpt-6.2-sol", "TEST", "N-1", "", [{"type": "input_text", "text": "x"}], DocumentRules)
    [call] = await everything(sessions, LlmCall)
    # 500 fresh at $2, 400 cached at $0.10, 100 written at $2.50 and 200 output at $10 a million
    assert call.cost_usd == Decimal("0.003290")


async def test_failed_call_is_an_llm_error_and_is_recorded(sessions, llm, model):
    model.status = 400
    with pytest.raises(LlmError):
        await llm.extract("gpt-6.2-sol", "TEST", "N-1", "", [{"type": "input_text", "text": "x"}], DocumentRules)
    assert "400" in (await everything(sessions, LlmCall))[0].error


async def test_answer_that_does_not_fit_the_schema_is_an_llm_error(llm, model):
    model.text = "{}"
    with pytest.raises(LlmError):
        await llm.extract("gpt-6.2-sol", "TEST", "N-1", "", [{"type": "input_text", "text": "x"}], DocumentRules)


async def test_only_documents_with_freeze_rules_are_read_by_the_stronger_model(sessions, library, extractor, model):
    [document] = [d for d in await everything(sessions, Document) if d.id == "N-1"]
    await extractor.extract(document)
    model.text = json.dumps(EMPTY | {"sets_freeze_rules": True})
    await extractor.extract(document)
    assert [request["model"] for request in model.requests] == ["gpt-6-luna", "gpt-6-luna", "gpt-6.2-sol"]


async def test_only_new_and_changed_documents_are_read_again(sessions, library, extractor, model):
    assert await preparation.read_new_documents(extractor, sessions) == {}
    assert len(model.requests) == 2
    await preparation.read_new_documents(extractor, sessions)
    assert len(model.requests) == 2

    library.bodies["N-1"] = "Up to 60,000 Tk."
    await sync(library, sessions)
    await preparation.read_new_documents(extractor, sessions)
    assert len(model.requests) == 3


async def test_flags_are_saved_and_a_failed_document_is_reported(sessions, library, extractor, model):
    limit = {"freeze_kind": None, "max_amount": 50000, "quote": "Up to 40,000 Tk."}
    model.text = json.dumps(EMPTY | {"sets_freeze_rules": True, "freeze_limits": [limit]})
    await preparation.read_new_documents(extractor, sessions)
    library.bodies["N-2"], model.status = "Changed.", 400
    await sync(library, sessions)
    failed = await preparation.read_new_documents(extractor, sessions)

    review = await preparation.check_and_review(sessions, extractor.id, failed, TODAY)
    assert "**N-2**: 400" in review
    flags = {rule.document_id: rule.flags for rule in await everything(sessions, Rule)}
    assert [flag["topic"] for flag in flags["N-1"]] == ["freeze_limits"]
