"""What every kind of case has in common: asking, learning the answers, recording and closing."""

import asyncio
import logging
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from app.action_ledger import ActionLedger
from app.cases import timing
from app.cases.clock import CityClock
from app.cases.letters import Letter, Topic, write
from app.cases.planner import Move, Past
from app.cases.store import CaseStore, case_subject
from app.city import CityClient, CityRejected
from app.fraud.records import CityRecords
from app.llm import Llm
from app.models import Action, ActionStatus, Case, CaseStatus, Evidence, Message, Run, RunStatus
from app.rules.run_rules import RunRules
from app.triage.facts import Language, MessageFacts
from app.triage.reader import NOT_READ, read_facts

log = logging.getLogger(__name__)

READ_TRIES = 3  # for a file that the model could not read
READ_PATIENCE = 8.0  # seconds that urgent work waits for an answer to be read
STATEMENTS = ("HOW_IT_HAPPENED", "AMOUNT_AND_TIME", "RECIPIENT")  # any answer counts as a statement


@dataclass
class Tools:
    """What the cases of all runs share."""

    store: CaseStore
    city: CityClient
    ledger: ActionLedger
    rules: RunRules
    clock: CityClock
    llm: Llm | None
    model: str
    lookups: dict[int, tuple[int, CityRecords]] = field(default_factory=dict)  # with the newest event they know

    async def records(self, run: Run) -> CityRecords:
        """Cases often follow the same accounts, so they share lookups. An event refreshes the accounts it is about.

        Without this the lookups grow with the square of the number of cases, and use up the city's limit.
        """
        known, records = self.lookups.get(run.id, (0, None))
        newest = await self.store.newest_event(run.id)
        if records is None:
            city_life = timing.SHARE_LOOKUPS / timedelta(minutes=1) * (run.seconds_per_minute or 0)
            records = CityRecords(self.city, run.run_id, life=max(city_life, timing.SHARE_SECONDS))
        elif newest > known:
            records.forget(await self.store.changed_accounts(run.id, known))
        known, _ = self.lookups.get(run.id, (0, None))  # another case can have been here while we waited
        self.lookups[run.id] = (max(newest, known), records)
        return records

    async def reply(self, run: Run, message: Message, topic: str, text: str) -> None:
        """One reply for each topic, also after a restart."""
        if await self.store.reply(message, topic) is None:
            await self.city.reply(run.run_id, message.message_id, text)
            await self.store.add_reply(message, topic, text)


class CaseWork:
    """Looks at one case again and again until it is closed. All that must survive is in the store."""

    needs_all_answers = True  # False if there is urgent work that an unread answer must not hold up

    def __init__(self, tools: Tools, case_pk: int) -> None:
        self.tools = tools
        self.store = tools.store
        self._case_pk = case_pk
        self._known: set[str] = set()  # answers already written down, to save work only
        self._read_tries: dict[int, int] = {}
        self._reading: dict[int, tuple[float, asyncio.Task[None]]] = {}  # by evidence, with the start
        self.run: Run
        self.case: Case
        self.now: datetime
        self.messages: list[Message] = []
        self.actions: list[Action] = []
        self.evidence: list[Evidence] = []

    async def tick(self) -> bool:
        """One look. Returns True when the case is finished."""
        self.case = await self.store.case(self._case_pk)
        if self.case.status != CaseStatus.OPEN:
            return True
        self.run = await self.store.run(self.case.run_pk)
        if self.run.status not in RunStatus.ACTIVE:
            await self.store.update_case(self.case, status=CaseStatus.CUT_OFF)
            log.warning("%s: the run ended before the case was closed", self.case.city_case_id)
            return True
        self.now = await self.tools.clock.now(self.run)
        self.messages = await self.store.messages(self.case)
        self.actions = await self.store.actions(self.run.id, self.case.city_case_id)
        await self._learn()
        return False if self._waits_for_reading() else await self.work()

    async def work(self) -> bool:
        raise NotImplementedError

    async def learned(self, action: Action) -> None:
        """Called once for each finished action of this case, and again after a restart."""

    # Answers

    async def _learn(self) -> None:
        for action in self.actions:
            if action.status not in (ActionStatus.FINISHED, ActionStatus.REFUSED) or str(action.id) in self._known:
                continue
            result = action.result or {"status": "NOT SENT", "reason": action.error}
            if action.type == "ASK_CALLER" and result["status"] == "AVAILABLE":
                await self.store.add_evidence(self.case, action.request["info"], result)
            await self.learned(action)
            if action.type != "LIST_REQUESTS":
                await self.step(f"action:{action.id}:result", "ANSWER", _describe_answer(action, result), result)
            self._known.add(str(action.id))

        ids = {message.message_id for message in self.messages}
        for event in await self.store.events(self.run.id, "CALLER_UPDATE"):
            key = f"update:{event.n}"
            if event.payload["message_id"] in ids and key not in self._known:
                await self.store.add_evidence(self.case, event.payload["info"], event.payload)
                await self.step(key, "ANSWER", f"The caller sent {event.payload['info']} later.", event.payload)
                self._known.add(key)
        self.evidence = await self.store.evidence(self.case)
        self._read_evidence()

    def _read_evidence(self) -> None:
        """In the background: a slow model must not keep a freeze from being confirmed."""
        for item in self.evidence:
            tries = self._read_tries.get(item.id, 0)
            if item.facts is None and tries < READ_TRIES and item.id not in self._reading:
                self._read_tries[item.id] = tries + 1
                task = asyncio.create_task(self._read_one(self.run, self.case, item))
                self._reading[item.id] = (time.monotonic(), task)
                task.add_done_callback(lambda _, key=item.id: self._reading.pop(key, None))

    async def _read_one(self, run: Run, case: Case, item: Evidence) -> None:
        try:
            files = [await self.tools.city.read_file(run.run_id, attachment["id"]) for attachment in item.attachments]
            payload = {"text": item.text, "transfer_ref": None}
            facts, reader = await read_facts(
                self.tools.llm, self.tools.model, case_subject(case), payload, files, answer_to=item.info
            )
            if reader != NOT_READ:
                await self.store.save_facts(item, facts.model_dump(mode="json"))
        except Exception as error:  # the next look tries again. Only the type: the text can contain customer data.
            log.warning("%s: %s not read: %s", case.city_case_id, item.evidence_id, type(error).__name__)

    def is_reading(self) -> bool:
        return bool(self._reading)

    def _waits_for_reading(self) -> bool:
        """An answer can change the decision, so it is normally read first. That takes two or three seconds."""
        if not self._reading or self.must_close():
            return False
        oldest = min(started for started, _ in self._reading.values())
        return self.needs_all_answers or time.monotonic() - oldest < READ_PATIENCE

    def stop(self) -> None:
        for _, task in list(self._reading.values()):
            task.cancel()

    # Questions to the caller

    async def ask(self, info: str, again: bool = False) -> None:
        """Ask once. With `again`, repeat when the caller did not have it the last time."""
        asked = [a for a in self.actions if a.type == "ASK_CALLER" and a.request["info"] == info]
        if asked:
            last = asked[-1]
            had_none = last.status == ActionStatus.FINISHED and last.result["status"] == "NONE"
            is_time = last.ready_at is None or self.now - last.ready_at >= timing.ASK_AGAIN
            if not (again and had_none and is_time and len(asked) < timing.MAX_ASKS):
                return
        request = {"type": "ASK_CALLER", "info": info, "message_id": self.owner_message().message_id}
        await self.send(Move(request, f"We need {info} from the caller."))

    def answer_state(self, info: str) -> str | None:
        """None if never asked, otherwise PENDING, LATER, NONE or AVAILABLE."""
        if any(item.info == info for item in self.evidence):
            return "AVAILABLE"
        asked = [a for a in self.actions if a.type == "ASK_CALLER" and a.request["info"] == info]
        if not asked:
            return None
        if asked[-1].status == ActionStatus.REFUSED:
            return "NONE"
        return asked[-1].result["status"] if asked[-1].status == ActionStatus.FINISHED else "PENDING"

    async def ask_for_statement(self) -> None:
        for info in STATEMENTS:
            if self.answer_state(info) in (None, "PENDING", "LATER", "AVAILABLE"):
                await self.ask(info)
                return

    def statement(self, *preferred: str) -> str | None:
        found = [item for item in self.evidence if item.evidence_id.startswith("ST-")]
        found.sort(key=lambda item: item.info not in preferred)
        return found[0].evidence_id if found else None

    def owner_message(self) -> Message:
        """The caller who owns the account, if one wrote. Otherwise the first caller."""
        return next((m for m in self.messages if _owns(m)), self.messages[0])

    # Requests

    async def send(self, move: Move) -> Action:
        action = await self.tools.ledger.submit(self.run.id, self.case.city_case_id, move.request)
        self.actions.append(action)
        details = {"request": move.request, "documents": move.documents}
        await self.step(f"action:{action.id}:sent", "REQUEST", f"{_describe_request(move.request)} {move.why}", details)
        log.info("%s: %s", self.case.city_case_id, _describe_request(move.request))
        return action

    def is_waiting_for(self, *types: str) -> bool:
        return any(a.type in types and is_open(a) for a in self.actions)

    async def step(self, key: str, kind: str, text: str, details: dict[str, Any] | None = None) -> None:
        await self.store.add_step(self.case.id, key, self.now, kind, text, details)

    # Closing

    def minutes_left(self) -> timedelta:
        return self.run.ends_at - self.now

    def must_close(self) -> bool:
        """Near the end of the run, with a little patience for an answer that is on its way."""
        busy = self.is_waiting_for("REQUEST_FREEZE", "CONFIRM_FREEZE", "RELEASE_FREEZE")
        real_time = timedelta(minutes=timing.CLOSE_SECONDS / (self.run.seconds_per_minute or 9))
        if self.run.starts_at:  # most of a very fast run must stay for the work itself
            real_time = min(real_time, (self.run.ends_at - self.run.starts_at) / 5)
        return self.minutes_left() <= max(timing.CLOSE_BEFORE_END, real_time) / (2 if busy else 1)

    def letter(self, topic: Topic, message: Message, amounts: dict[str, int], facts: tuple[str, ...]) -> Letter:
        found = message.facts or {}
        return Letter(topic, Language(found["language"]), amounts, facts, found["summary"])

    async def close(
        self,
        outcome: str,
        topic: Topic,
        report: str,
        evidence: list[str],
        unsure: list[str],
        amounts: dict[str, int] | None = None,
        facts: tuple[str, ...] = (),
    ) -> bool:
        first, owner = self.messages[0], self.owner_message()
        if not _owns(first) and topic not in (Topic.PRIVACY, Topic.DUPLICATE):
            # The closing goes to the first caller. Someone else's money is not for them to know.
            if owner is not first:
                text = await self._write(self.letter(topic, owner, amounts or {}, facts))
                await self.tools.reply(self.run, owner, topic, text)
            topic, amounts, facts = Topic.RECEIVED, {}, ()
        text = await self._write(self.letter(topic, first, amounts or {}, facts))
        cost = await self.store.llm_cost(self.case, self.messages)
        closing = {
            "outcome": outcome, "message_to_caller": text, "report_to_bank": report,
            "evidence": list(dict.fromkeys(evidence)),
        }  # fmt: skip
        try:
            await self.tools.city.close_case(self.run.run_id, self.case.city_case_id, closing)
        except CityRejected as error:
            if error.code != "CASE_CLOSED":  # closed already, but the answer was lost
                raise
        await self.step("closed", "CLOSED", f"Closed as {outcome}.", closing | {"unsure_about": unsure})
        await self.store.update_case(
            self.case, status=CaseStatus.CLOSED, outcome=outcome, closed_at=self.now, message_to_caller=text,
            report_to_bank=report, evidence=closing["evidence"], unsure_about=unsure, llm_cost_usd=cost,
        )  # fmt: skip
        log.info("%s: closed as %s", self.case.city_case_id, outcome)
        return True

    async def _write(self, letter: Letter) -> str:
        return await write(self.tools.llm, self.tools.model, case_subject(self.case), letter)


def _owns(message: Message) -> bool:
    return bool((message.triage or {}).get("about_own_account", True))


def is_open(action: Action) -> bool:
    return action.status in (ActionStatus.SENDING, ActionStatus.STARTED)


def to_past(action: Action) -> Past:
    result = action.result or {}
    reason = result.get("reason") if result.get("status") in ("REJECTED", "REFUSED") else None
    if action.status == ActionStatus.REFUSED:
        reason = action.error or "REFUSED"
    return Past(action.request, is_open(action), reason, action.result)


def merge_facts(first: MessageFacts, later: list[MessageFacts]) -> MessageFacts:
    """Answers complete the first story. What the caller said first stays, unless it was nothing."""
    merged = first.model_dump()
    for facts in later:
        for name, value in facts.model_dump().items():
            if isinstance(value, bool):
                merged[name] = merged[name] or value
            elif isinstance(value, list):
                merged[name] = list(dict.fromkeys([*merged[name], *value]))
            elif merged[name] in (None, "NOT_SAID"):
                merged[name] = value
    return MessageFacts.model_validate(merged)


def _describe_request(request: dict[str, Any]) -> str:
    target = request.get("account_id") or request.get("freeze_id") or request.get("info") or ""
    amount = f" {request['amount']:,} Tk" if "amount" in request else ""
    basis = f" under {request['basis']}" if "basis" in request else ""
    return f"{request['type']}{amount} {target}{basis}."


def _describe_answer(action: Action, result: dict[str, Any]) -> str:
    status = result.get("status", "DONE")
    reason = f": {result['reason']}" if result.get("reason") else ""
    return f"{_describe_request(action.request)[:-1]} - {status}{reason}."

