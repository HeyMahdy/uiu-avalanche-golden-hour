"""Build step 4: actions are never lost, and a freeze is never requested twice by accident."""

import asyncio
import json

import httpx
import pytest
from conftest import bank_joined, eventually, run_started
from sqlalchemy import select

from app.action_ledger import ActionLedger
from app.city import CityClient
from app.models import Action, Run

FREEZE = {"type": "REQUEST_FREEZE", "account_id": "NB-1", "amount": 5000, "basis": "DOC-1", "evidence": ["TX-1"]}
SENT_AT = "2027-01-01T23:10:00+06:00"


class FakeBank:
    """Behaves like the Test Runner was measured to do, also after a timeout."""

    def __init__(self) -> None:
        self.script: list[str] = []  # what happens to the next actions: lost, hidden, down, closed
        self.requests: list[dict] = []
        self.results: dict[str, dict | None] = {}
        self.keys: list[str] = []
        self.decision: dict = {"status": "PENDING"}

    def answer(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            action_id = request.url.path.split("/")[-1]
            return httpx.Response(200, json={"action_id": action_id, "result": self.results[action_id]})
        body = json.loads(request.read())
        action_id = f"A-{len(self.results) + 1}"
        if body["type"] == "LIST_REQUESTS":
            self.results[action_id] = {"requests": [{**r, **self.decision} for r in self.requests]}
            return self._started(action_id)
        self.keys.append(request.headers["idempotency-key"])
        fate = self.script.pop(0) if self.script else "works"
        if fate == "down":
            return httpx.Response(503, json={"error": "BANK_UNAVAILABLE", "message": ""})
        if fate == "closed":
            return httpx.Response(409, json={"error": "CASE_CLOSED", "message": ""})
        if fate in ("works", "hidden") and body["type"] == "REQUEST_FREEZE":
            self.requests.append({k: body[k] for k in ("account_id", "amount", "basis")} | {"sent_at": SENT_AT})
        if fate in ("lost", "hidden"):
            return httpx.Response(504, json={"error": "BANK_TIMEOUT", "message": ""})
        self.results[action_id] = None
        return self._started(action_id)

    @staticmethod
    def _started(action_id: str) -> httpx.Response:
        return httpx.Response(202, json={"action_id": action_id, "ready_at": "2027-01-01T23:16:00+06:00"})


@pytest.fixture
def bank() -> FakeBank:
    return FakeBank()


@pytest.fixture
async def run_pk(sessions) -> int:
    async with sessions.begin() as session:
        run = Run(server="http://city.test", run_id="R-1", instance=1, status="RUNNING", seconds_per_minute=1)
        session.add(run)
    return run.id


@pytest.fixture
async def new_ledger(sessions, bank):
    """Makes a ledger. Using it twice in a test is a restart."""
    made = []

    def make() -> ActionLedger:
        city = CityClient("http://city.test", "key", httpx.MockTransport(bank.answer), retry_base=0.001)
        made.append(ActionLedger(sessions, city, retry_base=0.001, retry_max=0.01, poll_seconds=0.01))
        return made[-1]

    yield make
    for ledger in made:
        await ledger.stop()


async def freezes(sessions) -> list[Action]:
    async with sessions() as session:
        query = select(Action).where(Action.type == "REQUEST_FREEZE").order_by(Action.id)
        return list((await session.scalars(query)).all())


async def test_accepted_action_is_recorded_with_its_city_id(new_ledger, sessions, run_pk):
    await new_ledger().start(run_pk, "K-1", FREEZE)
    [saved] = await freezes(sessions)
    assert (saved.status, saved.city_action_id, saved.request, saved.attempts) == ("STARTED", "A-1", FREEZE, 1)


async def test_action_is_saved_before_it_is_sent(new_ledger, sessions, run_pk, bank):
    bank.script = ["down"] * 1000
    sending = asyncio.create_task(new_ledger().start(run_pk, "K-1", FREEZE))

    async def saved_as_sending():
        return [action.status for action in await freezes(sessions)] == ["SENDING"]

    await eventually(saved_as_sending)
    sending.cancel()


async def test_bank_that_is_down_is_tried_again_with_the_same_key(new_ledger, run_pk, bank):
    bank.script = ["down", "down"]
    action = await new_ledger().start(run_pk, "K-1", FREEZE)
    assert action.status == "STARTED"
    assert len(bank.keys) == 3 and len(set(bank.keys)) == 1
    assert len(bank.requests) == 1


async def test_timeout_that_did_not_reach_the_bank_is_sent_again(new_ledger, run_pk, bank):
    bank.script = ["lost"]
    action = await new_ledger().start(run_pk, "K-1", FREEZE)
    assert (action.status, len(bank.requests), len(bank.keys)) == ("STARTED", 1, 2)


async def test_timeout_that_reached_the_bank_is_not_sent_again_and_its_result_is_found(
    new_ledger, sessions, run_pk, bank
):
    bank.script = ["hidden"]
    await new_ledger().start(run_pk, "K-1", FREEZE)
    assert len(bank.keys) == 1
    bank.decision = {"status": "ACCEPTED", "freeze_id": "FZ-1", "kind": "TEMPORARY"}

    async def finished():
        [action] = await freezes(sessions)
        return action.status == "FINISHED" and action.result["freeze_id"] == "FZ-1"

    await eventually(finished)
    assert len(bank.requests) == 1


async def test_equal_requests_made_on_purpose_are_not_mistaken_for_each_other(new_ledger, run_pk, bank):
    ledger = new_ledger()
    await ledger.start(run_pk, "K-1", FREEZE)
    bank.script = ["lost"]
    await ledger.start(run_pk, "K-1", FREEZE)
    assert len(bank.requests) == 2


async def test_harmless_action_is_sent_again_after_a_timeout(new_ledger, run_pk, bank):
    bank.script = ["lost"]
    action = await new_ledger().start(run_pk, "K-1", {"type": "ASK_CALLER", "info": "RECIPIENT"})
    assert (action.status, len(bank.keys)) == ("STARTED", 2)


async def test_refusal_is_recorded(new_ledger, sessions, run_pk, bank):
    bank.script = ["closed"]
    await new_ledger().start(run_pk, "K-1", FREEZE)
    [saved] = await freezes(sessions)
    assert (saved.status, saved.error) == ("REFUSED", "CASE_CLOSED")


@pytest.mark.parametrize("bank_has_it", [True, False])
async def test_crash_while_sending_is_repaired_after_a_restart(new_ledger, sessions, run_pk, bank, bank_has_it):
    async with sessions.begin() as session:
        session.add(
            Action(run_pk=run_pk, case_id="K-1", type="REQUEST_FREEZE", request=FREEZE, idempotency_key="key-1")
        )
    if bank_has_it:
        bank.requests.append({"account_id": "NB-1", "amount": 5000, "basis": "DOC-1", "sent_at": SENT_AT})
    new_ledger().reconcile(run_pk)

    async def started():
        return [action.status for action in await freezes(sessions)] == ["STARTED"]

    await eventually(started)
    assert len(bank.requests) == 1


async def test_result_missed_while_we_were_down_is_read_after_a_restart(new_ledger, sessions, run_pk, bank):
    await new_ledger().start(run_pk, "K-1", FREEZE)
    bank.results["A-1"] = {"status": "REJECTED", "reason": "OVER_LIMIT"}
    new_ledger().reconcile(run_pk)

    async def finished():
        [action] = await freezes(sessions)
        return action.status == "FINISHED" and action.result["reason"] == "OVER_LIMIT"

    await eventually(finished)


async def test_result_event_finishes_the_action(backend, db, sessions):
    async with backend() as client:
        for event in (bank_joined(1), run_started(2)):
            await client.post("/events", json=event)
        await eventually(lambda: db.all_processed(2))
        [run] = await db.runs()
        async with sessions.begin() as session:
            session.add(
                Action(
                    run_pk=run.id, case_id="K-1", type="REQUEST_FREEZE", request=FREEZE,
                    idempotency_key="key-1", status="STARTED", city_action_id="A-1",
                )
            )
        result = {"status": "ACCEPTED", "freeze_id": "FZ-1", "kind": "PERMANENT"}
        event = {"run_id": "R-1", "n": 3, "kind": "ACTION_RESULT", "at": SENT_AT, "action_id": "A-1", "result": result}
        await client.post("/events", json=event)
        await eventually(lambda: db.all_processed(3))
    [saved] = await freezes(sessions)
    assert (saved.status, saved.result) == ("FINISHED", result)
