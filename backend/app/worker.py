"""Processes stored events in order, one task per run, and fills gaps from the inbox."""

import asyncio
import logging
from datetime import UTC, datetime

from sqlalchemy import select, update
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.action_ledger import ActionLedger
from app.city import CityClient, CityRejected, CityUnavailable
from app.event_store import INBOX, IncomingEvent, store_event
from app.handlers import HANDLERS
from app.cases.desk import Desk
from app.investigator import Investigator
from app.models import Case, CaseStatus, Event, Run, RunStatus

log = logging.getLogger(__name__)

# An event whose handler keeps crashing is recorded as failed, so it cannot block the run.
MAX_HANDLER_CRASHES = 3


class Worker:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        city: CityClient,
        ledger: ActionLedger,
        investigator: Investigator,
        desk: Desk,
        server: str,
        retry_base: float,
        retry_max: float,
    ) -> None:
        self._sessions = sessions
        self._city = city
        self._ledger = ledger
        self._investigator = investigator
        self._desk = desk
        self._server = server
        self._retry_base = retry_base
        self._retry_max = retry_max
        self._tasks: dict[int, asyncio.Task[None]] = {}
        self._wakeups: dict[int, asyncio.Event] = {}

    async def start(self) -> None:
        """Resume every unfinished run of this server."""
        async with self._sessions.begin() as session:  # we stopped just when these runs ended
            over = select(Run.id).where(Run.status.not_in(RunStatus.ACTIVE))
            left_open = (Case.status == CaseStatus.OPEN) & Case.run_pk.in_(over)
            await session.execute(update(Case).where(left_open).values(status=CaseStatus.CUT_OFF))
        async with self._sessions() as session:
            run_pks = await session.scalars(
                select(Run.id).where(Run.server == self._server, Run.status.in_(RunStatus.ACTIVE))
            )
            for run_pk in run_pks.all():
                self.wake(run_pk, resync=True)

    async def stop(self) -> None:
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def wake(self, run_pk: int, resync: bool = False) -> None:
        """Tell the run's task that there is work. Never waits."""
        self._wakeups.setdefault(run_pk, asyncio.Event()).set()
        if run_pk not in self._tasks:
            task = asyncio.create_task(self._work_on_run(run_pk, resync))
            self._tasks[run_pk] = task
            task.add_done_callback(lambda _: self._tasks.pop(run_pk, None))

    async def _work_on_run(self, run_pk: int, resync: bool) -> None:
        wakeup = self._wakeups[run_pk]
        failures = 0
        while True:
            wakeup.clear()
            try:
                if resync:
                    # From 0, not from our last n: seeing the bank tokens again proves that this
                    # is still the same run and not a new container that reuses its id.
                    await self._catch_up(run_pk, after=0)
                    self._ledger.reconcile(run_pk)
                    self._investigator.wake(run_pk)
                    await self._desk.resume(run_pk)
                    resync = False
                await self._drain(run_pk)
            except Exception as error:
                failures += 1
                delay = min(self._retry_base * 2 ** (failures - 1), self._retry_max)
                # Only the type for unknown errors: their text can contain customer data.
                reason = error if isinstance(error, CityUnavailable) else type(error).__name__
                log.warning("run #%s: %s, retry in %.1fs", run_pk, reason, delay)
                await asyncio.sleep(delay)
            else:
                failures = 0
                await wakeup.wait()

    async def _drain(self, run_pk: int) -> None:
        """Process all stored events of the run, lowest number first."""
        gap_checked_after: int | None = None
        crashes = 0
        while True:
            async with self._sessions() as session:
                run = await session.get_one(Run, run_pk)
                event = await session.scalar(
                    select(Event)
                    .where(Event.run_pk == run_pk, Event.processed_at.is_(None))
                    .order_by(Event.n)
                    .limit(1)
                )
                if event is None or run.status == RunStatus.ABANDONED:
                    return
                # If the inbox does not have the missing numbers either, they do not exist.
                is_gap = event.n > run.processed_n + 1 and gap_checked_after != run.processed_n
                if not is_gap:
                    event_n = event.n  # a rollback makes the loaded event unreadable
                    try:
                        await self._process(session, run, event)
                    except (CityUnavailable, SQLAlchemyError, OSError):
                        raise  # not the event's fault: wait and try it again
                    except Exception as error:
                        crashes += 1
                        log.error("run #%s: event %s crashed: %s", run_pk, event_n, type(error).__name__)
                        if crashes < MAX_HANDLER_CRASHES:
                            continue
                        await session.rollback()
                        await self._give_up(run_pk, event_n, reason=type(error).__name__)
                    crashes = 0
                    continue
                gap_checked_after = run.processed_n
            await self._catch_up(run_pk, after=gap_checked_after)

    async def _process(self, session: AsyncSession, run: Run, event: Event) -> None:
        handler = HANDLERS.get(event.kind)
        if handler is not None:
            await handler(session, self._city, run, event)
        _mark_processed(run, event)
        await session.commit()
        if event.kind == "MESSAGE":
            self._investigator.wake(run.id)
        log.info("run %s: event %s %s processed", run.run_id, event.n, event.kind)

    async def _give_up(self, run_pk: int, event_n: int, reason: str) -> None:
        async with self._sessions.begin() as session:
            run = await session.get_one(Run, run_pk)
            event = await session.scalar(select(Event).where(Event.run_pk == run_pk, Event.n == event_n))
            event.error = reason
            _mark_processed(run, event)

    async def _catch_up(self, run_pk: int, after: int) -> None:
        """Store every event after `after` that the city has and we do not."""
        async with self._sessions() as session:
            run = await session.get_one(Run, run_pk)
        try:
            events = await self._city.read_inbox(run.run_id, after)
        except CityRejected as error:
            if error.status != 404:
                raise
            await self._abandon(run_pk)
            return

        owners: set[int] = set()
        added = 0
        async with self._sessions.begin() as session:
            for raw in events:
                stored = await store_event(session, self._server, IncomingEvent.model_validate(raw), INBOX)
                owners.add(stored.run_pk)
                added += stored.is_new
        log.info("run %s: inbox after %s had %s events, %s new", run.run_id, after, len(events), added)

        newer_runs = owners - {run_pk}
        if newer_runs:
            await self._abandon(run_pk)
            for newer in newer_runs:
                self.wake(newer)

    async def _abandon(self, run_pk: int) -> None:
        async with self._sessions.begin() as session:
            run = await session.get_one(Run, run_pk)
            run.status = RunStatus.ABANDONED
        log.warning("run #%s: the city no longer has this run, so we stop working on it", run_pk)


def _mark_processed(run: Run, event: Event) -> None:
    event.processed_at = datetime.now(UTC)
    run.processed_n = max(run.processed_n, event.n)
