"""A customer asks for frozen money back. Check the story against the records, then release or refuse."""

from dataclasses import asdict
from typing import Any

from app.cases import timing
from app.cases.letters import Topic
from app.cases.planner import Move
from app.cases.report import release_report
from app.cases.store import payments_of
from app.cases.work import CaseWork, merge_facts, to_past
from app.fraud.frozen import FrozenAssessment, assess_frozen
from app.fraud.judge import Verdict
from app.rules.schema import EvidenceKind
from app.triage.facts import MessageFacts, MoneySource


class ReleaseWork(CaseWork):
    async def work(self) -> bool:
        freeze = await self._freeze()
        if freeze is None:  # released or ended in the meantime
            opened = next(step for step in await self.store.steps(self.case) if step.key == "opened")
            return await self._close_released(opened.details, await self._assess(opened.details))
        await self.ask("SOURCE_OF_MONEY")
        state = self.answer_state("SOURCE_OF_MONEY")
        is_late = self.now - self.case.opened_at >= timing.WAIT_FOR_CALLER or self.must_close()
        if state in ("PENDING", "LATER") and not is_late:
            return False
        sent = [past for past in map(to_past, self.actions) if past.type == "RELEASE_FREEZE"]
        if any(past.is_open for past in sent) and not self.must_close():
            return False

        book = await self.tools.rules.book(self.run, self.now.date())
        if book.is_waiting(freeze["bank"]) and not is_late:
            return False
        rules = book.bank(freeze["bank"])
        result = await self._assess(freeze)
        if sent and sent[-1].reason == "FREEZE_ENDED":
            return await self._close_released(freeze, result)
        statement = self.statement("SOURCE_OF_MONEY")
        needed = rules.release_evidence or frozenset(EvidenceKind)
        if EvidenceKind.CALLER_STATEMENT in needed and statement is None:
            result.release = False
            result.reasons.append("The bank needs the customer's statement, and the customer gave none.")
        if not result.release:
            return await self._refuse(freeze, result, [])
        rejected = [past for past in sent if past.reason]
        if len(rejected) >= timing.MAX_ASKS or self.must_close():
            return await self._refuse(freeze, result, [f"The bank rejected the release: {p.reason}" for p in rejected])

        if rejected:
            needed = frozenset(EvidenceKind)  # the bank wanted more than its document says
        evidence = [freeze["account_id"]] if EvidenceKind.ACCOUNT_CHECK in needed else []
        evidence += [result.payment.ref] if EvidenceKind.TRACE in needed else []
        evidence += [statement] if EvidenceKind.CALLER_STATEMENT in needed and statement else []
        reason = " ".join(reason.text for reason in result.judgement.reasons_against)
        request = {
            "type": "RELEASE_FREEZE", "freeze_id": freeze["freeze_id"], "reason": reason, "evidence": evidence
        }  # fmt: skip
        await self.send(Move(request, "The records support the customer.", rules.release_documents))
        return False

    async def _freeze(self) -> dict[str, Any] | None:
        """The freeze that the case is about. Chosen once, when the case was opened."""
        opened = next(step for step in await self.store.steps(self.case) if step.key == "opened")
        account = await self.tools.city.read_account(self.run.run_id, opened.details["account_id"])
        found = next((f for f in account["freezes"] if f["freeze_id"] == opened.details["freeze_id"]), None)
        if found is None or found["status"] in ("RELEASED", "LAPSED"):
            return None
        return found | {"bank": account["bank"]}

    async def _assess(self, freeze: dict[str, Any]) -> FrozenAssessment:
        thefts = [
            payment
            for _, assessment in await self.store.latest_assessments(self.run.id)
            if assessment.verdict == Verdict.THEFT
            for payment in payments_of(assessment)
        ]
        ours = next((f for f in await self.store.freezes(self.run.id) if f.freeze_id == freeze["freeze_id"]), None)
        answers = [MessageFacts.model_validate(item.facts) for item in self.evidence if item.facts]
        facts = merge_facts(MessageFacts.model_validate(self.messages[0].facts), answers)
        result = await assess_frozen(
            await self.tools.records(self.run), freeze["account_id"], freeze["amount"], self.now, thefts,
            says_regular_income=facts.money_source == MoneySource.REGULAR_INCOME,
            traced_to=ours.evidence[0] if ours and ours.evidence else None,
        )  # fmt: skip
        text = "; ".join(result.reasons) or "The records support the customer."
        await self.step(f"decision:{result.release}:{text}", "DECISION", text, asdict(result))
        return result

    async def _close_released(self, freeze: dict[str, Any], result: FrozenAssessment) -> bool:
        report = release_report(self.case, self.messages, freeze, result, "RELEASED", [])
        return await self.close(
            "RELEASED", Topic.RELEASED, report, self._evidence(freeze, result), [], {"amount": freeze["amount"]}
        )

    async def _refuse(self, freeze: dict[str, Any], result: FrozenAssessment, notes: list[str]) -> bool:
        report = release_report(self.case, self.messages, freeze, result, "RELEASE_REFUSED", notes)
        unsure = [*(result.judgement.unknown if result.judgement else []), *notes]
        return await self.close(
            "RELEASE_REFUSED", Topic.RELEASE_REFUSED, report, self._evidence(freeze, result), unsure,
            {"amount": freeze["amount"]},
        )  # fmt: skip

    def _evidence(self, freeze: dict[str, Any], result: FrozenAssessment) -> list[str]:
        found = [freeze["account_id"]] + ([result.payment.ref] if result.payment else [])
        return found + [item.evidence_id for item in self.evidence]
