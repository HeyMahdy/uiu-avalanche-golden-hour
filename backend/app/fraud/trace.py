"""Follows stolen money from account to account, and keeps it apart from honest money.

Money in an account has no name, so some assumption is needed: see ASSUMPTIONS.
"""

import heapq
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from itertools import count

from app.fraud import thresholds as limits
from app.fraud.claim import earlier_dealings
from app.fraud.habits import is_steady_business
from app.fraud.records import CASH, Account, Movement, Records, Transfer

# Saved with every decision, so that a person can see how we split the money.
ASSUMPTIONS = (
    "Daily spending (small, or to someone the account dealt with before) uses honest money first.",
    "Any other payment takes the stolen money first, because thieves move it on at once.",
    "With several victims, a payment of about the size of one victim's money is that money. "
    "Otherwise the money that came first leaves first.",
    "At a bank that shows no balance, we cannot see honest money, so payments may hold more stolen money than we say.",
)


@dataclass
class Lot:
    """Stolen money of one victim that is in an account now."""

    source: str  # the payment that left the victim
    amount: int


@dataclass(frozen=True)
class Held:
    """A freeze of ours: from `at` on, this much cannot leave the account."""

    account_id: str
    at: datetime
    amount: int
    sources: frozenset[str]  # the payments of the victims for whom it was made


@dataclass(frozen=True)
class Step:
    """One transfer that carried stolen money."""

    ref: str
    at: datetime
    from_account: str
    to_account: str
    amount: int
    stolen: dict[str, int]  # how much of it, for each source


@dataclass
class Holding:
    """What the trace knows about one account that stolen money reached."""

    account: Account
    hops: int
    first_at: datetime
    received: list[Step] = field(default_factory=list)
    sent: list[Step] = field(default_factory=list)
    lots: list[Lot] = field(default_factory=list)  # stolen money that can still leave
    held: list[Lot] = field(default_factory=list)  # stolen money that we froze
    honest: int = 0

    def loose(self, sources: set[str] | None = None) -> int:
        return sum(lot.amount for lot in self.lots if sources is None or lot.source in sources)

    def remaining(self, sources: set[str] | None = None) -> int:
        """Loose and frozen together."""
        return self.loose(sources) + sum(lot.amount for lot in self.held if sources is None or lot.source in sources)


@dataclass
class Trace:
    holdings: dict[str, Holding] = field(default_factory=dict)
    steps: list[Step] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def cashed_out(self, sources: set[str]) -> int:
        return sum(
            amount
            for step in self.steps
            if step.to_account == CASH
            for source, amount in step.stolen.items()
            if source in sources
        )


async def trace_money(
    records: Records, payments: list[Transfer], as_of: datetime, freezes: Iterable[Held] = ()
) -> Trace:
    """Trace several payments together. They may have different victims."""
    return await _Tracer(records, as_of, freezes).run(payments)


class _Tracer:
    def __init__(self, records: Records, as_of: datetime, freezes: Iterable[Held]) -> None:
        self._freezes = list(freezes)
        self._records = records
        self._as_of = as_of
        self._trace = Trace()
        self._queue: list[tuple[datetime, int, str, Movement | Held]] = []  # what happened in tainted accounts, by time
        self._order = count()
        self._victims: dict[str, str] = {}  # source payment -> account it was taken from
        self._credited: set[str] = set()  # transfers already counted at the receiving side

    async def run(self, payments: list[Transfer]) -> Trace:
        self._victims = {payment.ref: payment.from_account for payment in payments}
        waiting = sorted(payments, key=lambda payment: payment.at)
        while waiting or self._queue:
            if waiting and (not self._queue or waiting[0].at <= self._queue[0][0]):
                payment = waiting.pop(0)
                if payment.at <= self._as_of:
                    step = Step(
                        payment.ref, payment.at, payment.from_account, payment.to_account,
                        payment.amount, {payment.ref: payment.amount},
                    )  # fmt: skip
                    await self._arrive(step, hops=1)
            else:
                _, _, account_id, item = heapq.heappop(self._queue)
                holding = self._trace.holdings[account_id]
                if isinstance(item, Held):
                    _hold(holding, item)
                else:
                    await self._happen(holding, item)
        return self._trace

    async def _arrive(self, step: Step, hops: int) -> None:
        if step.ref in self._credited:
            return
        self._credited.add(step.ref)
        self._trace.steps.append(step)
        if step.to_account in (CASH, ""):
            return
        if all(self._victims[source] == step.to_account for source in step.stolen):
            self._note(f"{step.ref} brought money back to {step.to_account}.")
            return
        holding = self._trace.holdings.get(step.to_account)
        if holding is None:
            holding = await self._open(step, hops)
            if holding is None:
                return
        holding.received.append(step)
        holding.lots += [Lot(source, amount) for source, amount in step.stolen.items()]
        holding.honest += step.amount - sum(step.stolen.values())

    async def _open(self, step: Step, hops: int) -> Holding | None:
        """Start to watch an account from the moment stolen money reached it."""
        if len(self._trace.holdings) >= limits.MAX_ACCOUNTS:
            self._note(f"Stopped at {limits.MAX_ACCOUNTS} accounts. The money may have gone further.")
            return None
        account = await self._records.account(step.to_account)
        if account is None:
            self._note(f"{step.to_account} could not be read.")
            return None
        holding = Holding(account, hops, step.at)
        self._trace.holdings[account.id] = holding
        since = [m for m in account.movements if step.at <= m.at <= self._as_of]
        if account.balance is None:
            self._note(f"{account.bank} does not show the balance of {account.id}, so honest money there is unknown.")
        else:
            # Undo what happened from then on, to get the honest balance before the stolen money.
            everything_since = [m for m in account.movements if m.at >= step.at]
            holding.honest = max(
                0, account.balance + sum(m.amount if m.is_out else -m.amount for m in everything_since)
            )
        if is_steady_business(account, self._as_of):
            self._note(f"Did not follow the money beyond {account.id}: it is an ordinary business (CN-03, 3).")
            since = []
        elif hops >= limits.MAX_HOPS:
            self._note(f"Did not follow the money beyond {account.id}: {hops} transfers away.")
            since = []
        for movement in since:
            heapq.heappush(self._queue, (movement.at, next(self._order), account.id, movement))
        for freeze in self._freezes:
            if freeze.account_id == account.id and freeze.at <= self._as_of:
                heapq.heappush(self._queue, (max(freeze.at, step.at), next(self._order), account.id, freeze))
        return holding

    async def _happen(self, holding: Holding, movement: Movement) -> None:
        if not movement.is_out:
            if movement.ref not in self._credited:
                holding.honest += movement.amount
            return
        stolen = self._take(holding, movement)
        if not stolen:
            return
        other = movement.other
        if other is None:  # an unconnected bank does not name the receiver, but the transfer does
            transfer = await self._records.transfer(movement.ref)
            other = transfer.to_account if transfer else ""
        step = Step(movement.ref, movement.at, holding.account.id, other, movement.amount, stolen)
        holding.sent.append(step)
        if other != CASH and sum(stolen.values()) < limits.MIN_FOLLOWED:
            self._credited.add(step.ref)
            self._trace.steps.append(step)
            return
        await self._arrive(step, holding.hops + 1)

    def _take(self, holding: Holding, movement: Movement) -> dict[str, int]:
        """Split a payment into honest and stolen money. Returns the stolen part for each source."""
        total_stolen = holding.loose()
        if total_stolen == 0:
            holding.honest = max(0, holding.honest - movement.amount)
            return {}
        if self._is_daily_spending(holding, movement, total_stolen):
            honest_part = movement.amount
            if holding.account.is_full:
                honest_part = min(holding.honest, movement.amount)
        else:
            honest_part = max(0, movement.amount - total_stolen)
        holding.honest = max(0, holding.honest - honest_part)
        return _take_from_lots(holding, movement.amount - honest_part)

    @staticmethod
    def _is_daily_spending(holding: Holding, movement: Movement, total_stolen: int) -> bool:
        if movement.other == CASH:
            return False
        known = movement.dealt_before or earlier_dealings(holding.account, movement.other, movement.at)
        return bool(known) or movement.amount <= limits.SMALL_SHARE * total_stolen

    def _note(self, text: str) -> None:
        if text not in self._trace.notes:
            self._trace.notes.append(text)


def _hold(holding: Holding, freeze: Held) -> None:
    """Move stolen money out of reach, first that of the victims the freeze was made for."""
    wanted = freeze.amount
    for lot in sorted(holding.lots, key=lambda lot: lot.source not in freeze.sources):
        part = min(lot.amount, wanted)
        if part > 0:
            holding.held.append(Lot(lot.source, part))
            lot.amount -= part
            wanted -= part
    holding.lots = [lot for lot in holding.lots if lot.amount > 0]
    holding.honest = max(0, holding.honest - wanted)


def _take_from_lots(holding: Holding, wanted: int) -> dict[str, int]:
    def same_money(lot: Lot) -> bool:
        return lot.amount * (1 - limits.COMMISSION) <= wanted <= lot.amount

    taken: dict[str, int] = {}
    for lot in sorted(holding.lots, key=lambda lot: not same_money(lot)):  # stable, so oldest first
        part = min(lot.amount, wanted)
        if part > 0:
            taken[lot.source] = taken.get(lot.source, 0) + part
            lot.amount -= part
            wanted -= part
    holding.lots = [lot for lot in holding.lots if lot.amount > 0]
    return taken
