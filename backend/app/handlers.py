"""What to do for each kind of event. Kinds without a handler are only recorded for now."""

import logging
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from app.action_ledger import record_result
from app.cases.freezes import settle
from app.city import CityClient, CityRejected
from app.models import BankStatus, Event, Message, Run, RunBank, RunStatus

log = logging.getLogger(__name__)


async def _bank_joined(session: AsyncSession, city: CityClient, run: Run, event: Event) -> None:
    name = event.payload["bank"]
    bank = await session.get_one(RunBank, (run.id, name))
    try:
        await city.connect_bank(run.run_id, name, event.payload["token"])
    except CityRejected as error:
        bank.status, bank.error = BankStatus.FAILED, error.code
        log.error("run %s: bank %s refused to connect: %s", run.run_id, name, error.code)
    else:
        bank.status, bank.connected_at = BankStatus.CONNECTED, datetime.now(UTC)
        log.info("run %s: bank %s connected", run.run_id, name)
    # The token is of no further use, so we do not keep it.
    event.payload = {key: value for key, value in event.payload.items() if key != "token"}


async def _run_started(session: AsyncSession, city: CityClient, run: Run, event: Event) -> None:
    run.status = RunStatus.RUNNING
    run.starts_at = datetime.fromisoformat(event.payload["starts_at"])
    run.ends_at = datetime.fromisoformat(event.payload["ends_at"])
    run.seconds_per_minute = event.payload["seconds_per_minute"]


async def _message(session: AsyncSession, city: CityClient, run: Run, event: Event) -> None:
    """Only store it. The investigator reads it, so a slow model never delays the next event."""
    session.add(Message(run_pk=run.id, message_id=event.payload["id"], received_at=event.at, payload=event.payload))


async def _action_result(session: AsyncSession, city: CityClient, run: Run, event: Event) -> None:
    await record_result(session, run.id, event.payload["action_id"], event.payload["result"])


async def _run_ended(session: AsyncSession, city: CityClient, run: Run, event: Event) -> None:
    run.status = RunStatus.ENDED
    await settle(session, city, run, event.at)


Handler = Callable[[AsyncSession, CityClient, Run, Event], Awaitable[None]]

HANDLERS: dict[str, Handler] = {
    "BANK_JOINED": _bank_joined,
    "RUN_STARTED": _run_started,
    "MESSAGE": _message,
    "ACTION_RESULT": _action_result,
    "RUN_ENDED": _run_ended,
}
