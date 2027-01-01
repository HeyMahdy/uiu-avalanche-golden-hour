"""The five banks of the city (rulebook, section 5)."""

NAMES = {
    "BCB": "Byte City Bank",
    "DOEL": "Doel Wallet",
    "NEON": "Neon Bank",
    "OHB": "Old Harbour Bank",
    "SKY": "Skyline Bank",
}
PREFIXES = {"BCB": "BC", "DOEL": "DW", "NEON": "NB", "OHB": "OH", "SKY": "SK"}  # of account and document ids
_BANKS = {prefix: bank for bank, prefix in PREFIXES.items()}


def bank_of(account_id: str) -> str | None:
    """None for CASH, which is not an account."""
    return _BANKS.get(account_id[:2]) if account_id[2:3] == "-" else None
