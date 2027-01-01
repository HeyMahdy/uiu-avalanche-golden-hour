"""An invented town for the fraud tests. It answers in the same JSON as the city."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from itertools import count
from typing import Any

from app.fraud.records import CASH, Account, Transfer, parse_account, parse_transfer

BANKS = {"BC": "BCB", "DW": "DOEL", "NB": "NEON", "OH": "OHB", "SK": "SKY"}
NOW = datetime.fromisoformat("2027-01-01T23:30:00+06:00")


def ago(**span: float) -> datetime:
    return NOW - timedelta(**span)


@dataclass
class _Person:
    type: str
    opened: str
    usual: list[int]
    start: int
    limited: bool
    phone: str
    sim_changed: datetime | None
    frozen: int


class Town:
    def __init__(self) -> None:
        self._people: dict[str, _Person] = {}
        self._transfers: list[dict[str, Any]] = []
        self._numbers = count(1)
        self.freeze_ids: dict[str, str] = {}  # account -> id of the freeze on it

    def account(
        self, name: str, type: str = "PERSONAL", usual: int | list[int] = 30_000, start: int = 20_000,
        opened: str = "2022-03-01", limited: bool = False, phone: str = "", sim_changed: datetime | None = None,
        frozen: int = 0,
    ) -> str:  # fmt: skip
        months = usual if isinstance(usual, list) else [usual] * 5
        self._people[name] = _Person(type, opened, months, start, limited, phone or name, sim_changed, frozen)
        return name

    def pay(self, payer: str, receiver: str, amount: int, at: datetime, memo: str = "") -> str:
        ref = f"TX-{next(self._numbers)}"
        self._transfers.append(
            {
                "ref": ref, "at": at.isoformat(), "amount": amount, "memo": memo,
                "from_account": payer, "to_account": receiver,
                "from_bank": self._bank(payer), "to_bank": self._bank(receiver),
            }
        )  # fmt: skip
        return ref

    @staticmethod
    def _bank(account_id: str) -> str:
        return CASH if account_id == CASH else BANKS[account_id[:2]]

    def raw_account(self, name: str) -> dict[str, Any] | None:
        person = self._people.get(name)
        if person is None:
            return None
        months = [{"month": f"2026-{12 - i:02}", "in": amount} for i, amount in enumerate(person.usual)]
        raw = {
            "account_id": name, "bank": self._bank(name), "view": "LIMITED" if person.limited else "FULL",
            "type": person.type, "opened": person.opened, "monthly": [{"month": "2027-01", "in": 1}, *months],
        }  # fmt: skip
        if person.limited:
            return raw | {"own_freezes": []}
        balance = person.start
        for transfer in self._transfers:
            balance += transfer["amount"] * ((transfer["to_account"] == name) - (transfer["from_account"] == name))
        freezes = []
        if person.frozen:
            freezes = [{"freeze_id": self.freeze_ids.get(name), "account_id": name, "amount": person.frozen, "status": "ACTIVE"}]
        sim_changed = person.sim_changed.isoformat() if person.sim_changed else None
        return raw | {
            "customer_id": f"C-{name}", "owner": f"Owner of {name}", "phone": person.phone,
            "sim_changed": sim_changed, "balance": balance, "freezes": freezes,
        }  # fmt: skip

    def raw_transfers(self, name: str) -> list[dict[str, Any]]:
        limited = self._people[name].limited
        listed = []
        for transfer in self._transfers:
            if name not in (transfer["from_account"], transfer["to_account"]):
                continue
            is_out = transfer["from_account"] == name
            other = transfer["to_account" if is_out else "from_account"]
            at = datetime.fromisoformat(transfer["at"])
            if limited and at < ago(hours=24):
                continue
            item = {"ref": transfer["ref"], "at": transfer["at"], "dir": "OUT" if is_out else "IN"}
            item |= {"amount": transfer["amount"], "other_bank": self._bank(other)}
            listed.append(item | ({"dealt_before": False} if limited else {"other": other, "memo": transfer["memo"]}))
        return sorted(listed, key=lambda item: item["at"], reverse=True)

    def raw_transfer(self, ref: str) -> dict[str, Any] | None:
        return next((transfer for transfer in self._transfers if transfer["ref"] == ref), None)

    # The Records interface

    async def account_or_none(self, name: str) -> Account | None:
        raw = self.raw_account(name)
        return parse_account(raw, self.raw_transfers(name)) if raw else None

    async def transfer(self, ref: str) -> Transfer | None:
        raw = self.raw_transfer(ref)
        return parse_transfer(raw) if raw else None


class TownRecords:
    def __init__(self, town: Town) -> None:
        self.account = town.account_or_none
        self.transfer = town.transfer
