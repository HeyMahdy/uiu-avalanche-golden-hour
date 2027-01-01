"""The web server. `POST /events` stores an event and answers; the worker does the rest."""

import logging
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import FastAPI, HTTPException, Request
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.action_ledger import ActionLedger
from app.cases.clock import CityClock
from app.cases.desk import Desk
from app.cases.intake import Intake
from app.cases.questions import Answerer
from app.cases.store import CaseStore
from app.cases.work import Tools
from app.city import CityClient
from app.config import Settings
from app.db import create_engine, create_sessions, create_tables
from app.event_store import PUSH, IncomingEvent, store_event
from app.investigator import Investigator
from app.llm import Llm
from app.rules.extract import RuleExtractor
from app.rules.run_rules import RunRules
from app.portal.auth import create_admin
from app.portal.site import add_front_end
from app.private_logs import set_up_logs
from app.worker import Worker

log = logging.getLogger(__name__)


def create_app(
    settings: Settings | None = None,
    city_transport: httpx.AsyncBaseTransport | None = None,
    model_client: Any = None,
) -> FastAPI:
    for noisy in ("httpx", "httpx2"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    settings = settings or Settings()
    set_up_logs(settings.log_file, settings.secrets())
    city_key = settings.city_key.get_secret_value()
    expected_header = f"Bearer {city_key}".encode()

    engine = create_engine(settings)
    sessions = create_sessions(engine)
    city = CityClient(settings.city_url, city_key, city_transport, settings.retry_base_seconds)
    retries = (settings.retry_base_seconds, settings.retry_max_seconds)
    ledger = ActionLedger(sessions, city, *retries)
    openai_key = settings.openai_api_key.get_secret_value()
    llm = Llm(openai_key, sessions, model_client) if openai_key else None
    if llm is None:
        log.warning("no OPENAI_API_KEY: messages are sorted by simple keywords only")
    extractor = RuleExtractor(llm, settings.openai_model, settings.openai_rules_model) if llm else None
    rules = RunRules(sessions, city, extractor)
    tools = Tools(CaseStore(sessions), city, ledger, rules, CityClock(city), llm, settings.openai_model)
    desk = Desk(tools, *retries)
    intake = Intake(tools, Answerer(sessions, city, llm, settings.openai_model))
    investigator = Investigator(sessions, city, llm, settings.openai_model, intake, desk, *retries)
    worker = Worker(sessions, city, ledger, investigator, desk, settings.city_url, *retries)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await create_tables(engine)
        if not await create_admin(sessions, settings):
            log.warning("no ADMIN_EMAIL and ADMIN_PASSWORD: nobody can sign in as the admin")
        await worker.start()
        yield
        await worker.stop()
        await investigator.stop()
        await desk.stop()
        await rules.stop()
        await ledger.stop()
        if llm is not None:
            await llm.close()
        await city.close()
        await engine.dispose()

    app = FastAPI(title="Golden Hour", lifespan=lifespan)
    app.state.sessions = sessions
    app.state.log_file = settings.log_file

    @app.post("/events")
    async def receive_event(request: Request) -> dict[str, bool]:
        header = request.headers.get("authorization", "").encode()
        if not secrets.compare_digest(header, expected_header):
            raise HTTPException(401, "Wrong or missing key")
        try:
            event = IncomingEvent.model_validate_json(await request.body())
        except ValidationError:
            raise HTTPException(422, "Not an event") from None

        if event.kind == "CONNECTION_CHECK":  # outside any run, so there is nothing to store
            log.info("connection check received")
            return {"ok": True}
        try:
            async with sessions.begin() as session:
                stored = await store_event(session, settings.city_url, event, PUSH)
        except (SQLAlchemyError, OSError) as error:
            # Without a 200 the city sends the event again, so nothing is lost.
            log.error("event %s/%s not stored: %s", event.run_id, event.n, type(error).__name__)
            raise HTTPException(503, "Try again") from None
        if not stored.is_new:
            log.info("run %s: event %s is a duplicate", event.run_id, event.n)
        worker.wake(stored.run_pk)
        return {"ok": True}

    @app.get("/healthz")
    async def health() -> dict[str, bool]:
        try:
            async with engine.connect() as connection:
                await connection.execute(text("SELECT 1"))
        except (SQLAlchemyError, OSError):
            raise HTTPException(503, "Database unavailable") from None
        return {"ok": True}

    add_front_end(app)  # last, because its pages answer every other path
    return app
