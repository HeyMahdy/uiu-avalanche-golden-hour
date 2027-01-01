"""Cases whose stolen money reached the same account. The desk finds them, and this file shows them."""

from collections import defaultdict
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.banks import bank_of
from app.models import Case, SuspectAccount
from app.portal.access import CaseFile, Sight, concerns
from app.portal.cases import load

Links = dict[int, list[dict[str, Any]]]  # case -> the accounts that it shares with others


async def find_links(session: AsyncSession, files: Sequence[CaseFile], bank: str | None) -> Links:
    runs = {file.run.id for file in files}
    rows = await session.scalars(
        select(SuspectAccount)
        .where(SuspectAccount.run_pk.in_(runs))
        .order_by(SuspectAccount.since, SuspectAccount.case_pk)
    )
    groups = defaultdict(list)
    for row in rows:
        groups[row.run_pk, row.account_id].append(row)
    shared = {key: group for key, group in groups.items() if len(group) > 1}

    known = {file.case.id: file for file in files}
    missing = {row.case_pk for group in shared.values() for row in group} - known.keys()
    if missing:
        conditions = [Case.id.in_(missing)] + ([concerns(bank)] if bank else [])
        known |= {file.case.id: file for file in await load(session, *conditions)}

    links: Links = defaultdict(list)
    for (_, account_id), group in shared.items():
        seen = [row for row in group if row.case_pk in known and Sight.of(known[row.case_pk], bank).follows(account_id)]
        for row in seen:
            others = [_other(known[other.case_pk], other, bank) for other in seen if other is not row]
            links[row.case_pk].append(
                {
                    "account_id": account_id, "bank": bank_of(account_id), "stolen": row.stolen,
                    "cases": others, "elsewhere": len(group) - 1 - len(others),
                }
            )  # fmt: skip
    return links


def _other(file: CaseFile, row: SuspectAccount, bank: str | None) -> dict[str, Any]:
    sight = Sight.of(file, bank)
    writer = file.writer()
    name = writer.payload["customer"]["name"] if bank and sight.may_read(writer) else None
    return {"id": file.case.id, "case_id": file.case.city_case_id, "customer": name, "stolen": row.stolen}
