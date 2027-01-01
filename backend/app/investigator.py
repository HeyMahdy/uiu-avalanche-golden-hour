"""Reads each stored message, sorts it, and hands it to the desk.

It works beside the event worker, and saves after each step. After a restart it goes on with the
messages that are not finished, without paying for the model again.
"""

import asyncio
import logging
from dataclasses import asdict
from datetime import timedelta
from typing import Any

from fastapi.encoders import jsonable_encoder
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError

from app.cases.desk import Desk
from app.cases.intake import Intake
from app.city import CityClient, CityRejected, CityUnavailable
from app.db import Sessions
from app.llm import Llm
from app.models import Message, MessageStatus, Run
from app.triage.classify import Kind, classify
from app.triage.reader import NOT_READ, read_facts

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3  # for errors that are not the city's or the database's
CASE_KINDS = (Kind.THEFT_REPORT, Kind.FROZEN_MONEY, Kind.SUSPICIOUS)
READ_AGAIN_PAUSE = 15.0  # seconds
READ_AGAIN_TRIES = 12
READ_AGAIN_UNTIL = timedelta(minutes=12)  # before the end of the run


def _is_half_read(message: Message) -> bool:
    return (message.triage or {}).get("read_by") == NOT_READ


class Investigator:
    def __init__(
        self,
        sessions: Sessions,
        city: CityClient,
        llm: Llm | None,
        model: str,
        intake: Intake,
        desk: Desk,
        retry_base: float,
        retry_max: float,
    ) -> None:
        self._sessions = sessions
        self._city = city
        self._llm = llm
        self._model = model
        self._intake = intake
        self._desk = desk
        self._retry_base = retry_base
        self._retry_max = retry_max
        self._tasks: dict[int, asyncio.Task[None]] = {}  # by message
        self._searches: set[asyncio.Task[None]] = set()
        self._locks: dict[int, asyncio.Lock] = {}  # by run

    def wake(self, run_pk: int) -> None:
        """Look for unfinished messages of the run. Never waits."""
        search = asyncio.create_task(self._start_open_messages(run_pk))
        self._searches.add(search)
        search.add_done_callback(self._searches.discard)

    async def stop(self) -> None:
        tasks = [*self._searches, *self._tasks.values()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _start_open_messages(self, run_pk: int) -> None:
        half_read = (Message.kind.in_(CASE_KINDS)) & (Message.triage["read_by"].astext == NOT_READ)
        query = select(Message.id).where(Message.run_pk == run_pk, Message.status.in_(MessageStatus.OPEN) | half_read)
        failures = 0
        while True:
            try:
                async with self._sessions() as session:
                    message_pks = (await session.scalars(query.order_by(Message.id))).all()
                break
            except (SQLAlchemyError, OSError):
                failures += 1
                await asyncio.sleep(self._delay(failures))
        for message_pk in message_pks:
            if message_pk not in self._tasks:
                task = asyncio.create_task(self._work_on(run_pk, message_pk))
                self._tasks[message_pk] = task
                task.add_done_callback(lambda _, key=message_pk: self._tasks.pop(key, None))

    async def _work_on(self, run_pk: int, message_pk: int) -> None:
        failures = crashes = 0
        while True:
            try:
                await self._investigate(run_pk, message_pk)
                return
            except (CityUnavailable, SQLAlchemyError, OSError) as error:
                failures += 1
                log.warning("message #%s: %s, trying again", message_pk, type(error).__name__)
            except Exception as error:
                failures += 1
                crashes += 1
                # Only the type: the text can contain customer data.
                log.error("message #%s crashed: %s", message_pk, type(error).__name__)
                if crashes >= MAX_ATTEMPTS:
                    await self._update(message_pk, status=MessageStatus.FAILED, error=type(error).__name__)
                    return
            await asyncio.sleep(self._delay(failures))

    def _delay(self, failures: int) -> float:
        return min(self._retry_base * 2 ** (failures - 1), self._retry_max)

    async def _investigate(self, run_pk: int, message_pk: int) -> None:
        async with self._sessions() as session:
            message = await session.get_one(Message, message_pk)
            run = await session.get_one(Run, run_pk)
        if message.status == MessageStatus.NEW:
            # Old events of ended runs keep arriving. They must not cost money.
            if await self._has_ended(run.run_id):
                await self._update(message_pk, status=MessageStatus.SKIPPED)
                return
            found = await self._read(run.run_id, message)
            message = await self._update(message.id, status=MessageStatus.READ, **found)
        if message.kind not in CASE_KINDS and _is_half_read(message):
            message = await self._read_again(run, message)  # an answer can wait, and it may be a theft after all
        if message.kind in CASE_KINDS:
            # One at a time in a run, so that two reports of one theft cannot open two cases.
            async with self._locks.setdefault(run.id, asyncio.Lock()):
                case = await self._intake.handle(run, message)
        else:  # answering can take a while, and no theft may wait for it
            case = await self._intake.handle(run, message)
        if case is not None:
            self._desk.start(run, case)
        await self._update(message_pk, status=MessageStatus.DONE)
        if case is not None and _is_half_read(message):  # the desk works with the keywords meanwhile
            message = await self._read_again(run, message)
            if not _is_half_read(message):
                await self._intake.correct_owner(run, message)

    async def _read_again(self, run: Run, message: Message) -> Message:
        """The model was down. Try until it is back, or until there is no time left to use what it finds."""
        for _ in range(READ_AGAIN_TRIES):
            if self._llm is None or await self._intake.time_left(run) < READ_AGAIN_UNTIL:
                break
            await asyncio.sleep(READ_AGAIN_PAUSE)
            found = await self._read(run.run_id, message)
            if found["triage"]["read_by"] != NOT_READ:
                return await self._update(message.id, **found)
        return message

    async def _has_ended(self, run_id: str) -> bool:
        try:
            return (await self._city.read_run(run_id))["status"] == "ENDED"
        except CityRejected as error:
            if error.status == 404:
                return True
            raise

    async def _read(self, run_id: str, message: Message) -> dict[str, Any]:
        files = []
        for attachment in message.payload["attachments"]:
            try:
                files.append(await self._city.read_file(run_id, attachment["id"]))
            except CityRejected as error:
                log.warning("%s: a file could not be read: %s", message.message_id, error.code)
        subject = f"run#{message.run_pk}/{message.message_id}"
        facts, reader = await read_facts(self._llm, self._model, subject, message.payload, files)
        triage = classify(facts)
        log.info("%s is %s, read by %s", message.message_id, triage.kind, reader)
        return {
            "facts": facts.model_dump(mode="json"),
            "triage": jsonable_encoder(asdict(triage) | {"read_by": reader}),
            "kind": triage.kind.value,
        }

    async def _update(self, message_pk: int, **values: Any) -> Message:
        async with self._sessions.begin() as session:
            message = await session.get_one(Message, message_pk)
            for name, value in values.items():
                setattr(message, name, value)
        return message
