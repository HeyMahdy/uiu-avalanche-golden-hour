"""A theft report: follow the money, hold it, prove it, and close with an honest result."""

from dataclasses import asdict, replace
from datetime import datetime, timedelta
from typing import Any

from fastapi.encoders import jsonable_encoder

from app.banks import bank_of
from app.cases import timing
from app.cases.freezes import ALIVE, changes, describe
from app.cases.letters import Topic, write
from app.cases.planner import Hold, Move, Plan, Situation, plan_theft
from app.cases.report import theft_report
from app.cases.store import payments_of
from app.cases.work import CaseWork, Tools, is_open, merge_facts, to_past
from app.fraud.claim import Match, readings
from app.fraud.judge import Advice, Assessment, Judgement, Verdict, assess_report
from app.fraud.records import Transfer
from app.fraud.thresholds import POINTS_DEALT_BEFORE, POINTS_DEALT_OFTEN
from app.fraud.trace import ASSUMPTIONS, Held
from app.models import Action, Freeze
from app.models import Assessment as SavedAssessment
from app.rules.schema import EvidenceKind
from app.triage.classify import to_claim
from app.triage.facts import MessageFacts

DEALT = (POINTS_DEALT_BEFORE, POINTS_DEALT_OFTEN)
DEFAULT_TEMPORARY = timedelta(minutes=30)  # when the document does not say how long


class TheftWork(CaseWork):
    needs_all_answers = False

    def __init__(self, tools: Tools, case_pk: int) -> None:
        super().__init__(tools, case_pk)
        self._seen: Any = None
        self._next_look: datetime | None = None
        self._last: tuple[Assessment, Plan] | None = None
        self._freezes: list[Freeze] = []  # all of ours in this run
        self._decisions: dict[int, SavedAssessment] = {}  # the newest of each case in this run
        self._thefts: list[Transfer] = []  # proven in other cases

    async def work(self) -> bool:
        await self._load_surroundings()
        news = self._news()
        if self._last and news == self._seen and self.now < self._next_look and not self.must_close():
            return False
        self._seen, self._next_look = news, self.now + timing.LOOK_AGAIN

        await self._refresh_freezes()
        result = await self._assess()
        plan = await self._plan(result)
        if not self.must_close():
            if not await self._send(plan.moves):
                return False  # look again at once
            await self._act(result, plan)
        self._last = (result, plan)
        return await self._finish(result, plan)

    async def _load_surroundings(self) -> None:
        self._freezes = await self.store.freezes(self.run.id)
        self._decisions = dict(await self.store.latest_assessments(self.run.id))
        self._payments = {case: payments_of(assessment) for case, assessment in self._decisions.items()}
        self._thefts = [
            payment
            for case, assessment in self._decisions.items()
            if case != self.case.id and assessment.verdict == Verdict.THEFT
            for payment in payments_of(assessment)
        ]
        self._changes = await self.store.events(self.run.id, "RULE_CHANGE", "FREEZE_LAPSED")
        self._movements = await self.store.events(self.run.id, "TRANSFER_SEEN")
        self._book = await self.tools.rules.book(self.run, self.now.date())

    def _news(self) -> Any:
        """Whatever can change a decision. Same news, same decision."""
        watched = {a.request["account_id"] for a in self.actions if a.type == "WATCH_ACCOUNT"}
        return (
            [a.id for a in self.actions if not is_open(a)],
            [(item.id, item.facts is None) for item in self.evidence],
            [(message.id, (message.triage or {}).get("read_by")) for message in self.messages],
            sorted({payment.ref for payment in self._thefts}),
            [event.n for event in self._changes],
            [change.rules is None for change in self._book.changes],
            [event.n for event in self._movements if event.payload["account_id"] in watched],
        )

    # Freezes

    def _own_freezes(self) -> list[Freeze]:
        own = [freeze for freeze in self._freezes if freeze.case_pk == self.case.id]
        for freeze in own:  # the database answers in UTC, but people read city time
            freeze.expires_at = freeze.expires_at and freeze.expires_at.astimezone(self.now.tzinfo)
        return own

    async def learned(self, action: Action) -> None:
        result = action.result or {}
        if action.type != "REQUEST_FREEZE" or result.get("status") != "ACCEPTED":
            return
        request = action.request
        bank, started = bank_of(request["account_id"]), action.ready_at or self.now
        known = next((f for f in await self.store.freezes(self.run.id) if f.freeze_id == result["freeze_id"]), None)
        if known is not None and known.renewed_at is not None and known.renewed_at >= started:
            return
        is_temporary = result["kind"] == "TEMPORARY"
        expires = started + await self._temporary_length(bank, request["basis"]) if is_temporary else None
        await self.store.save_freeze(
            run_pk=self.run.id, freeze_id=result["freeze_id"], case_pk=self.case.id, account_id=request["account_id"],
            bank=bank, amount=request["amount"], kind=result["kind"], basis=request["basis"], status="STARTING",
            evidence=[item for item in request["evidence"] if item.startswith("TX-")],
            started_at=known.started_at if known else started, renewed_at=started, expires_at=expires,
        )  # fmt: skip

    async def _temporary_length(self, bank: str, basis: str) -> timedelta:
        book = await self.tools.rules.book(self.run, self.now.date())
        minutes = [route.minutes for route in book.bank(bank).routes if route.basis == basis and route.minutes]
        promised = timedelta(minutes=minutes[0]) if minutes else DEFAULT_TEMPORARY
        measured = await self.store.shortest_life(bank, basis)
        return min(promised, max(measured, timing.SHORTEST_LIFE)) if measured else promised

    async def _refresh_freezes(self) -> None:
        """The bank knows best whether a freeze still holds the money."""
        lapsed = {event.payload["freeze_id"]: event.at for event in self._changes if event.kind == "FREEZE_LAPSED"}
        for freeze in self._own_freezes():
            if freeze.freeze_id in lapsed and freeze.ended_at is None:
                await self.store.update_freeze(freeze, ended_at=lapsed[freeze.freeze_id])
            if freeze.status not in ALIVE:
                continue
            state = await self.tools.city.read_freeze(self.run.run_id, freeze.freeze_id)
            changed = changes(freeze, state)
            if changed:
                await self.store.update_freeze(freeze, **changed)
                for name, value in changed.items():
                    setattr(freeze, name, value)
                key, text = describe(freeze)
                await self.step(key, "FREEZE", text, state)

    def _holds(self) -> list[Hold]:
        return [
            Hold(
                freeze.freeze_id, freeze.account_id, freeze.bank, freeze.amount, freeze.kind, freeze.status,
                tuple(freeze.evidence), freeze.renewed_at, freeze.expires_at,
            )
            for freeze in self._own_freezes()
        ]  # fmt: skip

    # The decision

    async def _assess(self) -> Assessment:
        owner = self.owner_message()
        others = [MessageFacts.model_validate(m.facts) for m in self.messages if m is not owner and m.facts]
        answers = [MessageFacts.model_validate(item.facts) for item in self.evidence if item.facts]
        facts = merge_facts(MessageFacts.model_validate(owner.facts), answers + others)
        payload = owner.payload
        refs = [m.payload["transfer_ref"] for m in self.messages if m.payload["transfer_ref"]]
        facts.transfer_ids = [*facts.transfer_ids, *refs]
        held = [
            Held(f.account_id, f.started_at, f.amount, frozenset(p.ref for p in self._payments.get(f.case_pk, [])))
            for f in self._freezes
            if f.status in ALIVE
        ]
        records = await self.tools.records(self.run)
        claim = to_claim(facts, payload)
        if any(item.attachments for item in self.evidence):
            claim = replace(claim, amount_from_file=True)
        result = await assess_report(records, claim, self.now, self._thefts, held)
        await self._save(result)
        return result

    async def _save(self, result: Assessment) -> None:
        """Only when something changed, so that the record shows decisions and not every look."""
        details = assessment_details(result)
        payments = jsonable_encoder([asdict(payment) for payment in result.checked.payments])
        last = self._decisions.get(self.case.id)
        if last and _gist(last.verdict, last.payments, last.details) == _gist(result.verdict, payments, details):
            return
        await self.store.add_assessment(
            message_pk=self.owner_message().id, city_time=self.now, verdict=result.verdict.value,
            payments=payments, details=details,
        )  # fmt: skip
        judged = ", ".join(f"{j.account_id} {j.advice} (score {j.score}, {j.confidence})" for j in result.accounts)
        text = f"{result.verdict}: claim {result.checked.match}. {judged or 'No account to judge yet'}."
        await self.step(f"decision:{self.now.isoformat()}", "DECISION", text, details)
        thieves = [j for j in result.accounts if j.advice in (Advice.FREEZE, Advice.WATCH)]
        is_theft = result.verdict == Verdict.THEFT
        await self.store.save_suspects(
            self.case, self.now, {j.account_id: j.stolen_received for j in thieves if is_theft}
        )

    async def _plan(self, result: Assessment) -> Plan:
        past = [to_past(action) for action in self.actions]
        situation = Situation(
            book=self._book, now=self.now, ends_at=self.run.ends_at, past=past,
            bank_past=[to_past(action) for action in await self.store.actions(self.run.id)],
            holds=self._holds(), statement=self.statement("HOW_IT_HAPPENED"),
            police_report=self._police_report(result),
        )  # fmt: skip
        wrong = self._wrong_holds(result)
        situation.holds = [hold for hold in situation.holds if hold not in wrong]
        targets = [judgement for judgement in result.accounts if judgement.advice == Advice.FREEZE]
        plan = plan_theft(situation, targets)
        for hold in wrong:
            plan.waiting = True
            releases = [p for p in past if p.type == "RELEASE_FREEZE" and p.request["freeze_id"] == hold.freeze_id]
            if not any(p.is_open for p in releases) and len(releases) < timing.MAX_ASKS:
                plan.moves.append(self._release(hold))
        return plan

    def _wrong_holds(self, result: Assessment) -> list[Hold]:
        """Freezes that we would not make again, because we learned more since.

        A slightly lower score is not enough: it must not free stolen money because a caller mixed up the time.
        """
        fine = {
            judgement.account_id
            for judgement in result.accounts
            if judgement.advice == Advice.LEAVE or (judgement.advice == Advice.ASK and result.is_dispute)
        }
        is_wrong = result.verdict == Verdict.NOT_THEFT
        return [hold for hold in self._holds() if hold.is_alive and (is_wrong or hold.account_id in fine)]

    def _release(self, hold: Hold) -> Move:
        rules = self._book.bank(hold.bank)
        statement = self.statement("HOW_IT_HAPPENED")
        evidence = [hold.account_id, *hold.evidence]
        if EvidenceKind.CALLER_STATEMENT in rules.release_evidence and statement:
            evidence.append(statement)
        reason = "What we learned since shows an ordinary payment, so the freeze was wrong."
        request = {"type": "RELEASE_FREEZE", "freeze_id": hold.freeze_id, "reason": reason, "evidence": evidence}
        return Move(request, reason, rules.release_documents)

    def _police_report(self, result: Assessment) -> str | None:
        """The file, if its amount and transaction match the records (NB-M03, 1.3)."""
        payments = result.checked.payments
        refs, amounts = {p.ref for p in payments}, {p.amount for p in payments} | {sum(p.amount for p in payments)}
        for item in self.evidence:
            if item.info == "POLICE_REPORT" and item.attachments and item.facts:
                named = set(item.facts["transfer_ids"])
                if readings(item.facts["amount"] or 0) & amounts and (not named or named & refs):
                    return item.attachments[0]["id"]
        return None

    # Doing it

    async def _send(self, moves: list[Move]) -> bool:
        """A look takes some seconds. If a bank changed a rule meanwhile, the plan may cite a withdrawn document."""
        known = [event.n for event in self._changes]
        for move in moves:
            if [event.n for event in await self.store.events(self.run.id, "RULE_CHANGE", "FREEZE_LAPSED")] != known:
                return False
            await self.send(move)
        return True

    async def _act(self, result: Assessment, plan: Plan) -> None:
        await self._ask_caller(result, plan)
        if result.verdict != Verdict.NOT_THEFT:
            await self._watch(result.accounts, result)
        saved = self._saved()
        owner = self.owner_message()
        if saved and await self.store.reply(owner, Topic.HOLDING) is None:
            total = sum(payment.amount for payment in result.checked.payments)
            letter = self.letter(Topic.HOLDING, owner, {"total": total, "saved": saved}, ())
            # The fixed text: it must go out now, and the closing explains more.
            await self.tools.reply(self.run, owner, Topic.HOLDING, await write(None, "", "", letter))

    async def _ask_caller(self, result: Assessment, plan: Plan) -> None:
        # The story can show that it was no theft, and some banks want it as a statement.
        await self.ask("HOW_IT_HAPPENED")
        if "HOW_IT_HAPPENED" in plan.needs:
            await self.ask_for_statement()
        if "POLICE_REPORT" in plan.needs:
            await self.ask("POLICE_REPORT", again=True)
        if not result.checked.payments:
            for info in ("TRANSACTION_ID", "AMOUNT_AND_TIME", "PAYMENT_PROOF"):
                await self.ask(info)
            if result.checked.match == Match.UNCLEAR:
                await self.ask("RECIPIENT")

    async def _watch(self, accounts: list[Judgement], result: Assessment) -> None:
        """Hear at once when stolen money moves on. Only connected banks can do this."""
        for judgement in accounts:
            holding = result.trace.holdings[judgement.account_id]
            is_loose = judgement.advice in (Advice.FREEZE, Advice.ASK) and holding.loose() >= timing.MIN_FREEZE
            watches = [a for a in self.actions if a.type == "WATCH_ACCOUNT"]
            is_watched = any(a.request["account_id"] == judgement.account_id for a in watches)
            if is_loose and holding.account.is_full and not is_watched:
                request = {"type": "WATCH_ACCOUNT", "account_id": judgement.account_id, "minutes": 30}
                await self.send(Move(request, "Stolen money is still loose there."))

    # The end

    def _saved(self) -> int:
        return sum(hold.amount for hold in self._holds() if hold.is_final)

    async def _finish(self, result: Assessment, plan: Plan) -> bool:
        if not self.must_close():
            if plan.waiting or plan.moves or self.is_reading() or self._book_is_waiting(result):
                return False
            if self.is_waiting_for("ASK_CALLER", "REQUEST_FREEZE", "CONFIRM_FREEZE", "RELEASE_FREEZE", "ESCALATE"):
                return False
            if any(hold.is_alive for hold in self._holds()):
                return False  # a rule change can still ask us to confirm it, and a closed case cannot act
            if not self._is_decided(result) and self.now - self.case.opened_at < timing.WAIT_FOR_CALLER:
                return False
        return await self._close(result, plan)

    def _book_is_waiting(self, result: Assessment) -> bool:
        return any(self._book.is_waiting(judgement.bank) for judgement in result.accounts)

    def _is_decided(self, result: Assessment) -> bool:
        if result.verdict == Verdict.NOT_THEFT or (result.is_dispute and result.verdict == Verdict.UNSURE):
            return True
        if result.verdict == Verdict.THEFT:  # all gone, unless an account downstream can still turn out bad
            return not any(
                j.advice == Advice.ASK and j.stolen_left >= timing.MIN_FREEZE for j in result.accounts
            )
        infos = {a.request["info"] for a in self.actions if a.type == "ASK_CALLER"}
        return not result.accounts and not any(self.answer_state(info) in ("PENDING", "LATER") for info in infos)

    async def _close(self, result: Assessment, plan: Plan) -> bool:
        payments = result.checked.payments
        total, saved = sum(payment.amount for payment in payments), self._saved()
        outcome, topic = _outcome(result, total, saved)
        facts = []
        for hold in self._holds():
            if hold.is_alive and not hold.is_final and hold.expires_at:
                facts.append(
                    f"Another {hold.amount:,} Tk is held only until {hold.expires_at:%H:%M}, unless the police "
                    "report reaches the bank before that."
                )
        if topic in (Topic.NOT_THEFT, Topic.UNCLEAR):
            facts += [text for text in result.checked.disagrees if "account" not in text]
            if any(reason.points in DEALT for j in result.accounts if j.hops == 1 for reason in j.reasons_against):
                facts.append("The customer has dealt with this receiver before, on earlier days.")
        unsure = [*result.checked.unknown, *(u for j in result.accounts for u in j.unknown), *plan.notes]
        report = theft_report(self.case, self.messages, result, self._own_freezes(), self.actions, unsure, outcome)
        amounts = {"total": total, "saved": saved, "gone": total - saved}
        return await self.close(outcome, topic, report, self._all_evidence(result), unsure, amounts, tuple(facts))

    def _all_evidence(self, result: Assessment) -> list[str]:
        found = [payment.ref for payment in result.checked.payments]
        for judgement in result.accounts:
            found += [*judgement.evidence, judgement.account_id]
        for item in self.evidence:
            found += [item.evidence_id, *(attachment["id"] for attachment in item.attachments)]
        approvals = [(a.result or {}).get("evidence_id") for a in self.actions if a.type == "ESCALATE"]
        return found + [approval for approval in approvals if approval]


def _outcome(result: Assessment, total: int, saved: int) -> tuple[str, Topic]:
    if result.verdict == Verdict.THEFT or saved:
        if total - saved < timing.MIN_FREEZE:
            return "RECOVERED", Topic.RECOVERED
        return ("PARTIAL", Topic.PARTIAL) if saved else ("LOST", Topic.LOST)
    if result.is_dispute:
        return "REJECTED", Topic.DISPUTE
    return "REJECTED", Topic.UNCLEAR if result.verdict == Verdict.UNSURE else Topic.NOT_THEFT


def _gist(verdict: str, payments: list[dict[str, Any]], details: dict[str, Any]) -> Any:
    """What makes a decision a new one."""
    accounts = [tuple(a[name] for name in ("account_id", "advice", "score", "stolen_left")) for a in details["accounts"]]
    return str(verdict), [payment["ref"] for payment in payments], accounts, details["cashed_out"]


def assessment_details(result: Assessment) -> dict[str, Any]:
    trace = result.trace
    return jsonable_encoder(
        {
            "claim": {
                "match": result.checked.match,
                "agrees": result.checked.agrees,
                "disagrees": result.checked.disagrees,
                "unknown": result.checked.unknown,
            },
            "accounts": [asdict(judgement) for judgement in result.accounts],
            "steps": [asdict(step) for step in trace.steps],
            "assumptions": [*ASSUMPTIONS, *trace.notes],
            "linked_reports": result.linked_reports,
            "cashed_out": result.cashed_out,
        }
    )
