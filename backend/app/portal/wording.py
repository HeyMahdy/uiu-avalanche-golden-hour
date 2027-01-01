"""The saved steps in words that an officer reads at a glance."""

from typing import Any

from app.banks import NAMES, bank_of

ASKS = {
    "TRANSACTION_ID": "the transaction id",
    "AMOUNT_AND_TIME": "the amount and time",
    "RECIPIENT": "who received the money",
    "PAYMENT_PROOF": "a proof of payment",
    "ONE_TIME_CODE": "the one-time code",
    "RECENT_ACTIVITY": "recent activity",
    "POLICE_REPORT": "a police report",
    "HOW_IT_HAPPENED": "how it happened",
    "SOURCE_OF_MONEY": "where the money came from",
}
REASONS = {
    "BASIS_INVALID": "the document we named does not allow it or is no longer in force",
    "EVIDENCE_MISSING": "evidence was missing",
    "POLICE_REPORT_REQUIRED": "a police report is required",
    "OVER_LIMIT": "the amount is over the limit",
    "WRONG_CHANNEL": "it came through the wrong channel",
    "DUPLICATE_REQUEST": "the bank already had a request for this account in this case",
    "INSUFFICIENT_BALANCE": "the account did not hold that much",
    "FREEZE_ENDED": "the freeze had already ended",
}
VERDICTS = {
    "THEFT": "Judged as a theft.",
    "NOT_THEFT": "Judged as an ordinary payment.",
    "UNSURE": "Not sure yet whether it is a theft.",
}
MATCHES = {
    "FOUND": "The payment is in the records.",
    "SOMEONE_ELSES": "The payment left somebody else's account.",
    "RECEIVED_BY_CALLER": "The caller received this payment.",
    "UNCLEAR": "Several payments fit the story.",
    "NOT_FOUND": "No payment in the records fits the story.",
}

OUTCOMES = {
    "RECOVERED": "the money is saved",
    "PARTIAL": "part of the money is saved",
    "LOST": "the money was already gone",
    "REJECTED": "nothing to act on",
    "DUPLICATE": "another case covers it",
    "RELEASED": "the freeze is released",
    "RELEASE_REFUSED": "the freeze stays",
}


def bank_name(account_id: str | None) -> str:
    return NAMES.get(bank_of(account_id or "") or "", "the bank")


def request_title(request: dict[str, Any], account_id: str | None) -> str:
    bank, freeze = bank_name(account_id), request.get("freeze_id")
    amount = f"{request.get('amount', 0):,} Tk"
    match request["type"]:
        case "REQUEST_FREEZE":
            return f"Asked {bank} to freeze {amount} in {account_id}"
        case "CONFIRM_FREEZE":
            return f"Asked {bank} to confirm freeze {freeze}"
        case "RELEASE_FREEZE":
            return f"Asked {bank} to release freeze {freeze}"
        case "ESCALATE":
            return f"Asked {bank} to approve a freeze of {amount} in {account_id}"
        case "WATCH_ACCOUNT":
            return f"Started to watch {account_id}"
        case "ASK_CALLER":
            return f"Asked the caller for {ASKS.get(request['info'], request['info'])}"
        case "SEND_CODE":
            return "Sent a one-time code to the phone of the account"
    return request["type"]


def answer_title(request: dict[str, Any], result: dict[str, Any], account_id: str | None) -> str:
    status, bank = result.get("status"), bank_name(account_id)
    subject = request.get("freeze_id") or account_id
    if request["type"] == "ASK_CALLER":
        asked = ASKS.get(request["info"], request["info"])
        return {
            "AVAILABLE": f"The caller gave us {asked}",
            "LATER": f"The caller will send {asked} later",
            "NONE": f"The caller does not have {asked}",
        }.get(status, f"The caller answered about {asked}")
    if request["type"] == "WATCH_ACCOUNT":
        return f"The watch on {account_id} is on"
    if status in ("REJECTED", "REFUSED", "NOT SENT"):
        reason = result.get("reason") or "no reason given"
        return f"{bank} refused for {subject}: {REASONS.get(reason, reason)}"
    if status == "APPROVED":
        return f"{bank} approved {result['amount']:,} Tk for {account_id}"
    if result.get("kind") == "TEMPORARY":
        return f"{bank} {'renewed' if result.get('renewed') else 'accepted'} a temporary freeze in {account_id}"
    return f"{bank} accepted the request for {subject}"


def freeze_title(state: dict[str, Any]) -> str:
    what = f"{state['amount']:,} Tk in {state['account_id']}"
    kind = state["kind"].lower()
    return {
        "STARTING": f"The freeze of {what} is starting",
        "ACTIVE": f"Frozen: {what}, {kind}",
        "UNDER_REVIEW": f"The freeze of {what} must be confirmed under a new rule",
        "LAPSED": f"The freeze of {what} ran out",
        "RELEASED": f"The freeze of {what} was released",
    }.get(state["status"], f"{what}: {state['status']}")
