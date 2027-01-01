"""Decides what becomes of a message: an answer, a new case, or a place in a case that exists."""

import logging
from datetime import datetime, timedelta
from typing import Any

from app.cases.letters import Letter, Topic, write
from app.cases.questions import Answerer
from app.cases.store import message_subject, payments_of
from app.cases.work import Tools
from app.city import CityNoAnswer, CityRejected
from app.fraud.claim import Checked, Match, check_claim, is_about
from app.models import Case, CaseKind, CaseStatus, Message, Run, RunStatus
from app.triage.classify import Kind, to_claim
from app.triage.facts import Language, MessageFacts

log = logging.getLogger(__name__)


class Intake:
    def __init__(self, tools: Tools, answerer: Answerer) -> None:
        self._tools = tools
        self._store = tools.store
        self._answerer = answerer

    async def handle(self, run: Run, message: Message) -> Case | None:
        """Returns the case to work on, if there is one. Safe to repeat after a restart."""
        known = await self._store.case_of(message)
        if known is not None:
            return known
        now = await self._tools.clock.now(run)
        match message.kind:
            case Kind.THEFT_REPORT:
                return await self._theft(run, message, now)
            case Kind.FROZEN_MONEY:
                return await self._frozen(run, message, now)
            case Kind.SUSPICIOUS:
                return await self._open(run, message, CaseKind.REFUSED, now, "A request that we must not act on.")
            case Kind.SPAM:
                await self._reply(run, message, Topic.SPAM)
            case _:
                text = await self._answerer.answer(run, message, now, message_subject(message))
                await self._tools.reply(run, message, "ANSWER", text)
        return None

    async def time_left(self, run: Run) -> timedelta:
        run = await self._store.run(run.id)
        if run.ends_at is None or run.status not in RunStatus.ACTIVE:
            return timedelta(0)
        return run.ends_at - await self._tools.clock.now(run)

    async def correct_owner(self, run: Run, message: Message) -> None:
        """After a second reading, which knows only the words again."""
        if message.kind != Kind.THEFT_REPORT:
            return
        claim = to_claim(MessageFacts.model_validate(message.facts), message.payload)
        now = await self._tools.clock.now(run)
        await self._correct_owner(message, await check_claim(await self._tools.records(run), claim, now))

    async def _theft(self, run: Run, message: Message, now: datetime) -> Case:
        facts = MessageFacts.model_validate(message.facts)
        checked = await check_claim(await self._tools.records(run), to_claim(facts, message.payload), now)
        await self._correct_owner(message, checked)
        related = await self._find_related(run, message, {payment.ref for payment in checked.payments})
        if related is None:
            return await self._open(run, message, CaseKind.THEFT, now, "A report of stolen money.")
        if related.status != CaseStatus.OPEN:
            why = f"{related.city_case_id} already covers it, and it is closed."
            return await self._open(run, message, CaseKind.DUPLICATE, now, why)
        try:
            await self._tools.city.add_message(run.run_id, related.city_case_id, message.message_id)
        except CityRejected as error:
            if error.code != "MESSAGE_IN_CASE":
                raise
        await self._store.add_message(related, message)
        text = f"{message.message_id} is about the same theft, so it joins this case."
        await self._store.add_step(related.id, f"joined:{message.message_id}", now, "MESSAGE", text)
        if not (message.triage or {}).get("about_own_account", True):
            await self._reply(run, message, Topic.RECEIVED)
        return related

    async def _frozen(self, run: Run, message: Message, now: datetime) -> Case | None:
        facts = message.facts or {}
        freezes = []
        for account_id in message.payload["customer"]["accounts"]:  # from the login, so truly theirs
            account = await self._tools.city.read_account(run.run_id, account_id)
            freezes += [f for f in account.get("freezes", []) if f["status"] not in ("RELEASED", "LAPSED")]
        if not freezes:
            if (message.triage or {}).get("about_own_account", True):
                await self._reply(run, message, Topic.NO_FREEZE)
                return None
            return await self._open(run, message, CaseKind.REFUSED, now, "Asks about the frozen money of someone else.")
        freezes.sort(key=lambda freeze: abs(freeze["amount"] - (facts.get("amount") or freeze["amount"])))
        text = f"Asks to release {freezes[0]['freeze_id']}."
        return await self._open(run, message, CaseKind.FROZEN_MONEY, now, text, freezes[0])

    async def _correct_owner(self, message: Message, checked: Checked) -> None:
        """Whose money it is decides what we may tell the writer, so the records count and not the words."""
        if not checked.payments:
            return
        is_own = checked.match != Match.SOMEONE_ELSES
        if message.triage["about_own_account"] != is_own:
            await self._store.update_message(message, triage=message.triage | {"about_own_account": is_own})

    async def _find_related(self, run: Run, message: Message, refs: set[str]) -> Case | None:
        """A case about the same payments, or the other half of a family that wrote twice."""
        cases = {case.id: case for case in await self._store.cases(run.id, CaseKind.THEFT)}
        if not cases:
            return None
        for case_pk, assessment in await self._store.latest_assessments(run.id):
            if case_pk in cases and refs & {payment.ref for payment in payments_of(assessment)}:
                return cases[case_pk]
        for case in cases.values():
            for other in await self._store.messages(case):
                if other.payload["transfer_ref"] in refs or _are_family(message, other):
                    return case
        return None

    async def _open(
        self, run: Run, message: Message, kind: str, now: datetime, text: str, details: dict[str, Any] | None = None
    ) -> Case:
        try:
            city_case_id = await self._tools.city.open_case(run.run_id, [message.message_id])
        except (CityNoAnswer, CityRejected) as error:
            # Opened before, by a call whose answer we never saw.
            found = await self._city_case_of(run, message)
            if found is None:
                raise
            log.warning("%s: %s, but %s exists", message.message_id, error, found)
            city_case_id = found
        case = await self._store.add_case(run.id, city_case_id, kind, now, message)
        summary = (message.facts or {}).get("summary", "")
        warnings = (message.triage or {}).get("warnings", [])
        opening = {"message": message.message_id, "summary": summary, "warnings": warnings} | (details or {})
        await self._store.add_step(case.id, "opened", now, "OPENED", text, opening)
        log.info("run %s: %s opened for %s", run.run_id, city_case_id, message.message_id)
        return case

    async def _city_case_of(self, run: Run, message: Message) -> str | None:
        cases = (await self._tools.city.read_run(run.run_id))["cases"]
        return next((case["case_id"] for case in cases if message.message_id in case["message_ids"]), None)

    async def _reply(self, run: Run, message: Message, topic: Topic) -> None:
        found = message.facts or {}
        letter = Letter(topic, Language(found["language"]), story=found["summary"])
        text = await write(None, "", "", letter)  # the same words for everyone: no model needed
        await self._tools.reply(run, message, topic, text)


def _are_family(one: Message, other: Message) -> bool:
    """One wrote about the other's account, by name, and the amounts do not contradict each other."""
    amounts = (one.facts["amount"], other.facts["amount"])
    if all(amounts) and not is_about(*amounts):
        return False
    return _names(one, other) or _names(other, one)


def _names(writer: Message, owner: Message) -> bool:
    named = set((writer.facts["other_person"] or "").lower().split())
    full = set(owner.payload["customer"]["name"].lower().split())
    return bool(named) and (named <= full or full <= named)
