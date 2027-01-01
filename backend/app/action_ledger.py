"""Sends actions to the city so that none is lost and no money is frozen twice.

Every action is saved before it is sent. What to do without an answer depends on the action:

- REQUEST_FREEZE must not be sent twice. We measured what the city does after a BANK_TIMEOUT: the
  bank can have the request although the run does not list it, no ACTION_RESULT follows, and
  sending it again with the same Idempotency-Key makes a second request. Only LIST_REQUESTS shows
  the truth, so we ask it first, and also use it to learn the result of such a hidden request.
- Every other action does no harm when it happens twice, so it is simply sent again.
"""

import asyncio
import logging
import uuid
from collections import defaultdict
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.city import CityClient, CityNoAnswer, CityRejected, CityUnavailable
from app.db import Sessions
from app.models import Action, ActionStatus, Event, Run

log = logging.getLogger(__name__)

REACHED_THE_BANK = (ActionStatus.STARTED, ActionStatus.FINISHED)
LIST_REQUESTS_CITY_MINUTES = 1


async def record_result(session: AsyncSession, run_pk: int, action_id: str, result: dict[str, Any]) -> None:
    """Save the result from an ACTION_RESULT event. The caller commits."""
    action = await session.scalar(
        select(Action).where(Action.run_pk == run_pk, Action.city_action_id == action_id)
    )
    if action is not None:
        _finish(action, result)


class ActionLedger:
    def __init__(
        self,
        sessions: Sessions,
        city: CityClient,
        retry_base: float = 0.5,
        retry_max: float = 5.0,
        poll_seconds: float = 1.0,
    ) -> None:
        self._sessions = sessions
        self._city = city
        self._retry_base = retry_base
        self._retry_max = retry_max
        self._poll_seconds = poll_seconds
        self._freeze_locks: defaultdict[tuple[int, str, str], asyncio.Lock] = defaultdict(asyncio.Lock)
        self._tasks: set[asyncio.Task[None]] = set()

    async def start(self, run_pk: int, case_id: str, request: dict[str, Any]) -> Action:
        """Record the action and send it until the city has it or refuses it.

        While a bank is down this keeps trying; the end of the run ends it with a refusal.
        """
        action = await self._record(run_pk, case_id, request)
        await self._deliver(action, may_have_happened=False)
        return action

    async def submit(self, run_pk: int, case_id: str, request: dict[str, Any]) -> Action:
        """Record the action now and send it in the background."""
        action = await self._record(run_pk, case_id, request)
        attempts = 0

        async def deliver() -> None:
            nonlocal attempts
            attempts += 1
            await self._deliver(action, may_have_happened=attempts > 1)

        self._in_background(deliver)
        return action

    async def _record(self, run_pk: int, case_id: str, request: dict[str, Any]) -> Action:
        action = Action(
            run_pk=run_pk, case_id=case_id, type=request["type"], request=request, idempotency_key=str(uuid.uuid4())
        )
        async with self._sessions.begin() as session:
            session.add(action)
        return action

    def reconcile(self, run_pk: int) -> None:
        """After a restart: finish what was being sent, and read results we may have missed."""
        self._in_background(lambda: self._reconcile(run_pk))

    async def stop(self) -> None:
        for task in self._tasks:
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    # Sending

    async def _deliver(self, action: Action, may_have_happened: bool) -> None:
        if action.type != "REQUEST_FREEZE":
            await self._send_until_answered(action, may_have_happened)
            return
        # One at a time for each account, so that the bank's list can be compared with ours.
        async with self._freeze_locks[action.run_pk, action.case_id, action.request["account_id"]]:
            await self._send_until_answered(action, may_have_happened)

    async def _send_until_answered(self, action: Action, may_have_happened: bool) -> None:
        run = await self._run(action.run_pk)
        failures = 0
        while True:
            try:
                if may_have_happened and action.type == "REQUEST_FREEZE" and await self._bank_has(run, action):
                    log.warning("action #%s: the bank has the request although it did not answer", action.id)
                    await self._save(action, status=ActionStatus.STARTED)
                    self._in_background(lambda: self._follow_hidden(action))
                    return
                may_have_happened = False
                await self._save(action, attempts=action.attempts + 1)
                started = await self._city.start_action(
                    run.run_id, action.case_id, action.request, action.idempotency_key
                )
            except CityRejected as error:
                await self._save(action, status=ActionStatus.REFUSED, error=error.code)
                log.warning("action #%s %s refused: %s", action.id, action.type, error.code)
                return
            except CityUnavailable as error:
                may_have_happened = may_have_happened or isinstance(error, CityNoAnswer)
                failures += 1
                log.warning("action #%s %s: %s", action.id, action.type, error)
                await self._pause(failures)
            else:
                await self._save_started(action, started)
                return

    async def _save_started(self, action: Action, started: dict[str, Any]) -> None:
        action.status = ActionStatus.STARTED
        action.city_action_id = started["action_id"]
        action.ready_at = datetime.fromisoformat(started["ready_at"])
        async with self._sessions.begin() as session:
            # On a fast clock the result can arrive before we get here.
            early = await session.scalar(
                select(Event).where(
                    Event.run_pk == action.run_pk,
                    Event.kind == "ACTION_RESULT",
                    Event.payload["action_id"].astext == action.city_action_id,
                )
            )
            if early is not None:
                _finish(action, early.payload["result"])
            await session.merge(action)

    # Requests that the bank has but did not confirm

    async def _bank_has(self, run: Run, action: Action) -> bool:
        listed = await self._requests_like(run, action)
        async with self._sessions() as session:
            confirmed = await self._same_requests(session, action)
        return len(listed) > len(confirmed)

    async def _follow_hidden(self, action: Action) -> None:
        """Ask for the bank's list until it has decided about a request that has no action id."""
        run = await self._run(action.run_pk)
        async with self._sessions() as session:
            position = [same.id for same in await self._same_requests(session, action)].index(action.id)
        while True:
            listed = await self._requests_like(run, action)
            if len(listed) > position and listed[position]["status"] != "PENDING":
                async with self._sessions.begin() as session:
                    _finish(await session.get_one(Action, action.id), listed[position])
                return
            await asyncio.sleep(self._poll_seconds)

    async def _requests_like(self, run: Run, action: Action) -> list[dict[str, Any]]:
        """The freeze requests in the bank's list with the same target, oldest first."""
        listing = await self.start(run.id, action.case_id, {"type": "LIST_REQUESTS"})
        if listing.status == ActionStatus.REFUSED:
            raise CityRejected(409, listing.error or "UNKNOWN")
        result = await self._wait_for_result(run, listing)
        same = [request for request in result["requests"] if _target(request) == _target(action.request)]
        return sorted(same, key=lambda request: datetime.fromisoformat(request["sent_at"]))

    async def _same_requests(self, session: AsyncSession, action: Action) -> list[Action]:
        """Our requests with the same target that are known to have reached the bank, oldest first."""
        actions = await session.scalars(
            select(Action)
            .where(
                Action.run_pk == action.run_pk,
                Action.case_id == action.case_id,
                Action.type == "REQUEST_FREEZE",
                Action.status.in_(REACHED_THE_BANK),
            )
            .order_by(Action.id)
        )
        return [other for other in actions if _target(other.request) == _target(action.request)]

    async def _wait_for_result(self, run: Run, action: Action) -> dict[str, Any]:
        seconds = 30 + 3 * LIST_REQUESTS_CITY_MINUTES * (run.seconds_per_minute or 0)
        try:
            async with asyncio.timeout(seconds):
                while True:
                    answer = await self._city.read_action(run.run_id, action.city_action_id)
                    if answer["result"] is not None:
                        return answer["result"]
                    await asyncio.sleep(self._poll_seconds)
        except TimeoutError:
            raise CityUnavailable("no result from LIST_REQUESTS") from None

    # After a restart

    async def _reconcile(self, run_pk: int) -> None:
        async with self._sessions() as session:
            open_actions = (
                await session.scalars(
                    select(Action)
                    .where(Action.run_pk == run_pk, Action.status.in_((ActionStatus.SENDING, ActionStatus.STARTED)))
                    .order_by(Action.id)
                )
            ).all()
        run = await self._run(run_pk)
        for action in open_actions:
            # Each on its own, so a bank that is down does not hold up the others.
            if action.status == ActionStatus.SENDING:
                self._in_background(lambda action=action: self._deliver(action, may_have_happened=True))
            elif action.city_action_id is None:
                self._in_background(lambda action=action: self._follow_hidden(action))
            else:
                answer = await self._city.read_action(run.run_id, action.city_action_id)
                if answer["result"] is not None:
                    async with self._sessions.begin() as session:
                        await record_result(session, run_pk, action.city_action_id, answer["result"])

    def _in_background(self, work: Callable[[], Awaitable[None]]) -> None:
        task = asyncio.create_task(self._until_done(work))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def _until_done(self, work: Callable[[], Awaitable[None]]) -> None:
        failures = 0
        while True:
            try:
                await work()
                return
            except CityRejected as error:
                log.warning("background work on actions ended: %s", error.code)  # the run or case is over
                return
            except Exception as error:
                failures += 1
                log.warning("background work on actions: %s, trying again", type(error).__name__)
                await self._pause(failures)

    # Small helpers

    async def _pause(self, failures: int) -> None:
        await asyncio.sleep(min(self._retry_base * 2 ** (failures - 1), self._retry_max))

    async def _run(self, run_pk: int) -> Run:
        async with self._sessions() as session:
            return await session.get_one(Run, run_pk)

    async def _save(self, action: Action, **changes: Any) -> None:
        for name, value in changes.items():
            setattr(action, name, value)
        async with self._sessions.begin() as session:
            await session.merge(action)


def _finish(action: Action, result: dict[str, Any]) -> None:
    action.status = ActionStatus.FINISHED
    action.result = result
    action.finished_at = datetime.now(UTC)


def _target(request: dict[str, Any]) -> tuple[str, int, str]:
    return request["account_id"], request["amount"], request["basis"]
