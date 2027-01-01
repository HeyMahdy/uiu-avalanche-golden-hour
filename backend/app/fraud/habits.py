"""What is normal for an account, read from its own past."""

from datetime import datetime
from statistics import median

from app.fraud import thresholds as limits
from app.fraud.records import Account, Movement


def usual_month(account: Account) -> int | None:
    """Money in during a typical earlier month. None when there is no past to compare with."""
    return int(median(account.usual_months)) if account.usual_months else None


def tonight(account: Account, as_of: datetime) -> list[Movement]:
    return [m for m in account.movements if as_of - limits.TONIGHT <= m.at <= as_of]


def income_tonight(account: Account, as_of: datetime) -> int:
    return sum(m.amount for m in tonight(account, as_of) if not m.is_out)


def is_above_habit(account: Account, as_of: datetime) -> bool:
    usual = usual_month(account)
    return usual is not None and income_tonight(account, as_of) >= limits.ABOVE_HABIT * max(usual, 1)


def is_steady_business(account: Account, as_of: datetime) -> bool:
    """A shop or agent with a past, whose night is not out of line with that past."""
    return (
        account.type in ("BUSINESS", "AGENT")
        and as_of.date() - account.opened >= limits.STEADY_AGE
        and sum(1 for month in account.usual_months if month > 0) >= limits.STEADY_MONTHS
        and not is_above_habit(account, as_of)
    )
