"""The bank records the engine reads, in one shape for connected and unconnected banks."""

import asyncio
import time
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from datetime import date, datetime
from typing import Any, Protocol

from app.city import CityClient, CityRejected

CASH = "CASH"
LIST_LIMIT = 200  # the city returns no more transfers than this at a time
MAX_PAGES = 5  # 1,000 transfers: months of history even for a busy shop


@dataclass(frozen=True)
class Transfer:
    ref: str
    at: datetime
    amount: int
    from_account: str
    to_account: str
    memo: str = ""


@dataclass(frozen=True)
class Movement:
    """One transfer seen from an account. `other` is None when the bank does not name it."""

    ref: str
    at: datetime
    amount: int
    is_out: bool
    other: str | None
    memo: str = ""
    dealt_before: bool | None = None


@dataclass(frozen=True)
class Account:
    id: str
    bank: str
    type: str
    opened: date
    usual_months: tuple[int, ...]  # money in during each earlier month
    movements: tuple[Movement, ...]  # oldest first
    customer_id: str | None = None
    owner: str | None = None
    phone: str | None = field(default=None, repr=False)
    sim_changed: datetime | None = None
    balance: int | None = None  # None at a bank that is not connected
    frozen: int = 0
    history_is_cut: bool = False  # older transfers exist that we did not read

    @property
    def is_full(self) -> bool:
        return self.balance is not None


class Records(Protocol):
    async def account(self, account_id: str) -> Account | None: ...

    async def transfer(self, ref: str) -> Transfer | None: ...


class CityRecords:
    """Reads the city once for each account and transfer, also when several cases ask at the same time.

    `life` is how many real seconds an account stays good. `forget` is for accounts that have changed.

    What cannot change any more, old pages and single transfers, is kept as long as this object.
    """

    def __init__(self, city: CityClient, run_id: str, life: float | None = None) -> None:
        self._city = city
        self._run_id = run_id
        self._life = life
        self._older: dict[str, tuple[list[dict[str, Any]], bool]] = {}
        self._accounts: dict[str, tuple[float, Account | None]] = {}  # with the moment we asked
        self._forgotten: dict[str, float] = {}
        self._locks: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._transfers: dict[str, Transfer] = {}

    async def account(self, account_id: str) -> Account | None:
        async with self._locks[account_id]:
            asked_at, account = self._accounts.get(account_id, (None, None))
            is_old = self._life is not None and asked_at is not None and time.monotonic() - asked_at >= self._life
            if asked_at is None or is_old:
                asked_at = time.monotonic()
                account = await self._read_account(account_id)
                if self._forgotten.get(account_id, 0.0) <= asked_at:  # otherwise it changed while we read
                    self._accounts[account_id] = (asked_at, account)
            return account

    def forget(self, account_ids: Iterable[str] | None = None) -> None:
        """Something happened on these accounts, or perhaps on any: read them again."""
        now = time.monotonic()
        for account_id in list(self._locks) if account_ids is None else account_ids:
            self._forgotten[account_id] = now
            self._accounts.pop(account_id, None)

    async def _read_account(self, account_id: str) -> Account | None:
        try:
            raw = await self._city.read_account(self._run_id, account_id)
            newest = await self._city.list_transfers(self._run_id, account_id)
            older, is_cut = await self._read_older(account_id, newest)
        except CityRejected as error:
            _only_if_missing(error)
            return None
        return replace(parse_account(raw, newest + older), history_is_cut=is_cut)

    async def _read_older(self, account_id: str, newest: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], bool]:
        if len(newest) < LIST_LIMIT:
            return [], False
        if account_id not in self._older:
            pages, last = [], newest
            while len(last) >= LIST_LIMIT and len(pages) < MAX_PAGES - 1:
                last = await self._city.list_transfers(self._run_id, account_id, until=last[-1]["at"])
                pages.append(last)
            # The newest page too: some of it will have left the newest 200 when we look again.
            self._older[account_id] = ([item for page in [newest, *pages] for item in page], len(last) >= LIST_LIMIT)
        older, is_cut = self._older[account_id]
        known = {item["ref"] for item in newest}
        unique = {item["ref"]: item for item in older if item["ref"] not in known}
        return list(unique.values()), is_cut

    async def transfer(self, ref: str) -> Transfer | None:
        if ref not in self._transfers:
            try:
                self._transfers[ref] = parse_transfer(await self._city.read_transfer(self._run_id, ref))
            except CityRejected as error:
                _only_if_missing(error)
                return None  # not kept: nobody can name a transfer before it happens, but it may happen
            self._forget_older_than(self._transfers[ref])
        return self._transfers[ref]

    def _forget_older_than(self, transfer: Transfer) -> None:
        """An account without this transfer in its list was read before the transfer happened."""
        for account_id in (transfer.from_account, transfer.to_account):
            _, account = self._accounts.get(account_id, (None, None))
            if account is not None and all(movement.ref != transfer.ref for movement in account.movements):
                self.forget([account_id])


def _only_if_missing(error: CityRejected) -> None:
    if error.status != 404 or error.code == "RUN_NOT_FOUND":
        raise error


def parse_account(raw: dict[str, Any], movements: list[dict[str, Any]]) -> Account:
    parsed = [
        Movement(
            ref=item["ref"],
            at=datetime.fromisoformat(item["at"]),
            amount=item["amount"],
            is_out=item["dir"] == "OUT",
            other=CASH if item["other_bank"] == CASH else item.get("other"),
            memo=item.get("memo", ""),
            dealt_before=item.get("dealt_before"),
        )
        for item in reversed(movements)  # the city sends the newest first
    ]
    parsed.sort(key=lambda movement: movement.at)
    this_month = max((month["month"] for month in raw["monthly"]), default="")
    if parsed:
        this_month = parsed[-1].at.strftime("%Y-%m")
    sim_changed = raw.get("sim_changed")
    return Account(
        id=raw["account_id"],
        bank=raw["bank"],
        type=raw["type"],
        opened=date.fromisoformat(raw["opened"]),
        usual_months=tuple(month["in"] for month in raw["monthly"] if month["month"] < this_month),
        movements=tuple(parsed),
        customer_id=raw.get("customer_id"),
        owner=raw.get("owner"),
        phone=raw.get("phone"),
        sim_changed=datetime.fromisoformat(sim_changed) if sim_changed else None,
        balance=raw.get("balance"),
        frozen=sum(
            freeze["amount"]
            for freeze in raw.get("freezes", raw.get("own_freezes", []))
            if freeze["status"] in ("STARTING", "ACTIVE", "UNDER_REVIEW")
        ),
    )


def parse_transfer(raw: dict[str, Any]) -> Transfer:
    return Transfer(
        ref=raw["ref"],
        at=datetime.fromisoformat(raw["at"]),
        amount=raw["amount"],
        from_account=raw["from_account"],
        to_account=raw["to_account"],
        memo=raw["memo"],
    )
