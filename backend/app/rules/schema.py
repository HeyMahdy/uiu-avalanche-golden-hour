"""What the model must return for each document. Every fact carries its supporting quote."""

from datetime import date
from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class Bank(StrEnum):
    BCB = "BCB"
    DOEL = "DOEL"
    NEON = "NEON"
    OHB = "OHB"
    SKY = "SKY"


class FreezeAction(StrEnum):
    REQUEST_FREEZE = "REQUEST_FREEZE"
    CONFIRM_FREEZE = "CONFIRM_FREEZE"
    RELEASE_FREEZE = "RELEASE_FREEZE"


class FreezeKind(StrEnum):
    TEMPORARY = "TEMPORARY"
    PERMANENT = "PERMANENT"


class EvidenceKind(StrEnum):
    TRACE = "TRACE"
    ACCOUNT_CHECK = "ACCOUNT_CHECK"
    CALLER_STATEMENT = "CALLER_STATEMENT"


class RepeatPolicy(StrEnum):
    SEPARATE_REQUESTS_ALLOWED = "SEPARATE_REQUESTS_ALLOWED"
    ONE_REQUEST_ONLY = "ONE_REQUEST_ONLY"
    RENEWS_FREEZE = "RENEWS_FREEZE"


class Fact(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quote: str = Field(description="The shortest passage that proves this, copied exactly from the document")


class DateFact(Fact):
    day: date


class Replacement(Fact):
    document_id: str = Field(description="The id of the older document")
    section: str | None = Field(description="The section replaced, or null when the whole document is replaced")


class FreezeLimit(Fact):
    freeze_kind: FreezeKind | None = Field(description="null when the limit is not only for one kind")
    max_amount: int | None = Field(
        description="Most Taka in one request. null when the document says there is no limit"
    )


class RequiredEvidence(Fact):
    action: FreezeAction
    evidence: EvidenceKind
    freeze_kind: FreezeKind | None = Field(description="null when it is not only for one kind")


class AmountThreshold(Fact):
    action: FreezeAction
    above_amount: int = Field(description="Needed above this many Taka. 0 when always needed")
    freeze_kind: FreezeKind | None = Field(description="null when it is not only for one kind")


class Channel(Fact):
    channel: str = Field(description="The value to send, such as NIGHT")
    from_time: str = Field(description="24-hour HH:MM")
    until_time: str = Field(description="24-hour HH:MM")


class TemporaryFreeze(Fact):
    duration_minutes: int


class RepeatRequests(Fact):
    policy: RepeatPolicy


class Basis(Fact):
    document_id: str = Field(description="The document id that a request must cite")


class Ambiguity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    topic: str = Field(description="Which field it concerns")
    question: str = Field(description="What a person must decide, in one or two English sentences")
    quote: str | None


class DocumentRules(BaseModel):
    """The fraud-freeze rules stated by one document."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(description="One English sentence on what the document is for")
    bank: Bank | None = Field(description="The bank whose accounts it governs. null if not exactly one")
    sets_freeze_rules: bool = Field(
        description="true only if the document itself sets a rule for fraud freezes or their release"
    )
    in_force_from: DateFact | None
    in_force_until: DateFact | None
    replaces: list[Replacement]
    basis: Basis | None
    freeze_limits: list[FreezeLimit]
    required_evidence: list[RequiredEvidence]
    approval_thresholds: list[AmountThreshold]
    police_report_thresholds: list[AmountThreshold]
    channels: list[Channel]
    temporary_freeze: TemporaryFreeze | None
    repeat_requests: RepeatRequests | None
    ambiguities: list[Ambiguity]
