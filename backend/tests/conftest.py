"""Real Postgres, fake city. Each pytest process uses its own temporary database."""

import asyncio
import os
import time
from collections.abc import Awaitable, Callable
from contextlib import asynccontextmanager

import asyncpg
import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

os.environ["LOG_FILE"] = ""  # the tests do not write into the log of the service

from app.config import Settings
from app.main import create_app
from app.models import Base, Event, Run, RunBank

ADMIN_URL = os.environ.get("TEST_ADMIN_DATABASE_URL", "postgresql://golden:golden@127.0.0.1:5432/postgres")
DB_NAME = f"golden_hour_test_{os.getpid()}"
DB_URL = f"{ADMIN_URL.rpartition('/')[0]}/{DB_NAME}"
KEY = "test-key-not-a-real-one"
AT = "2027-01-01T22:50:00+06:00"


def bank_joined(n: int, bank: str = "BCB", token: str = "token-1", run_id: str = "R-1") -> dict:
    return {"run_id": run_id, "n": n, "kind": "BANK_JOINED", "at": AT, "bank": bank, "name": bank, "token": token}


def run_started(n: int) -> dict:
    return {
        "run_id": "R-1", "n": n, "kind": "RUN_STARTED", "at": AT,
        "starts_at": AT, "ends_at": "2027-01-01T23:55:00+06:00", "seconds_per_minute": 9,
    }


def message(n: int) -> dict:
    return {
        "run_id": "R-1", "n": n, "kind": "MESSAGE", "at": AT, "id": f"MSG-{n}", "bank": "BCB",
        "customer": {"id": "C-1", "name": "Test Person", "accounts": ["BC-1"]},
        "text": "hello", "transfer_ref": None, "attachments": [],
    }


class FakeCity:
    """Answers connect and inbox like the API contract says, and can be told to fail."""

    def __init__(self) -> None:
        self.events: list[dict] = []
        self.run_exists = True
        self.connects: list[tuple[str, str]] = []
        self.inbox_reads: list[int] = []
        self.failures: list[httpx.Response | Exception] = []
        self.delay = 0.0

    async def answer(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == f"Bearer {KEY}"
        await asyncio.sleep(self.delay)
        if self.failures:
            failure = self.failures.pop(0)
            if isinstance(failure, Exception):
                raise failure
            return failure
        if not self.run_exists:
            return httpx.Response(404, json={"error": "RUN_NOT_FOUND", "message": ""})
        if request.url.path.endswith("/inbox"):
            after = int(request.url.params["after"])
            self.inbox_reads.append(after)
            return httpx.Response(200, json={"events": [e for e in self.events if e["n"] > after]})
        if request.method == "GET" and request.url.path.count("/") == 3:
            return httpx.Response(200, json={"run_id": "R-1", "status": "RUNNING", "at": AT})
        bank = request.url.path.split("/")[-2]
        self.connects.append((bank, request.read().decode()))
        return httpx.Response(200, json={"bank": bank, "connected": True})


class Database:
    def __init__(self, sessions: async_sessionmaker) -> None:
        self._sessions = sessions

    async def runs(self) -> list[Run]:
        return await self._all(select(Run).order_by(Run.id))

    async def events(self) -> list[Event]:
        return await self._all(select(Event).order_by(Event.run_pk, Event.n))

    async def banks(self) -> list[RunBank]:
        return await self._all(select(RunBank).order_by(RunBank.run_pk, RunBank.bank))

    async def processing_order(self) -> list[int]:
        return await self._all(select(Event.n).order_by(Event.processed_at))

    async def _all(self, query) -> list:
        async with self._sessions() as session:
            return list((await session.scalars(query)).all())

    async def all_processed(self, count: int) -> bool:
        events = await self.events()
        return len(events) == count and all(event.processed_at for event in events)


async def eventually(check: Callable[[], Awaitable[bool]], timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    while not await check():
        assert time.monotonic() < deadline, "the expected state was not reached in time"
        await asyncio.sleep(0.02)


@pytest.fixture(scope="session", autouse=True)
def database_exists():
    async def admin(statement: str) -> None:
        connection = await asyncpg.connect(ADMIN_URL)
        try:
            await connection.execute(statement)
        finally:
            await connection.close()

    asyncio.run(admin(f'CREATE DATABASE "{DB_NAME}"'))
    yield
    asyncio.run(admin(f'DROP DATABASE "{DB_NAME}" WITH (FORCE)'))


@pytest.fixture
async def sessions():
    engine = create_async_engine(DB_URL.replace("postgresql://", "postgresql+asyncpg://"))
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.drop_all)
        await connection.run_sync(Base.metadata.create_all)
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def db(sessions):
    return Database(sessions)


@pytest.fixture
def city() -> FakeCity:
    return FakeCity()


@pytest.fixture
def backend(db, city):
    """Starts a backend. Using it twice in a test is a restart."""

    @asynccontextmanager
    async def start():
        settings = Settings(
            _env_file=None, city_url="http://city.test", city_key=KEY, database_url=DB_URL,
            retry_base_seconds=0.01, retry_max_seconds=0.05,
        )
        app = create_app(settings, httpx.MockTransport(city.answer))
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://backend.test",
                headers={"Authorization": f"Bearer {KEY}"},
            ) as client:
                yield client

    return start
