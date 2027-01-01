"""Checks that do not trust the model: quotes, numbers, dates and how documents affect each other."""

import re
import unicodedata
from collections import defaultdict
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from datetime import date
from enum import StrEnum
from typing import Any

from pydantic import BaseModel

from app.models import Document
from app.rules.schema import Bank, DocumentRules, Fact, FreezeKind

# City Notice 1 (CN-01), section 1: a document from anyone else has no force.
CITY_OFFICE = "CITY"
RULE_MAKERS = {*Bank, CITY_OFFICE}

BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")
STRAIGHT_QUOTES = str.maketrans("‘’“”–—", "''\"\"--")

MONTHS = (
    ("january", "জানুয়ারি"), ("february", "ফেব্রুয়ারি"), ("march", "মার্চ"), ("april", "এপ্রিল"),
    ("may", "মে"), ("june", "জুন"), ("july", "জুলাই"), ("august", "আগস্ট"),
    ("september", "সেপ্টেম্বর"), ("october", "অক্টোবর"), ("november", "নভেম্বর"), ("december", "ডিসেম্বর"),
)  # fmt: skip


class Standing(StrEnum):
    IN_FORCE = "IN_FORCE"
    NOT_YET = "NOT_YET"
    REPLACED = "REPLACED"
    NO_AUTHORITY = "NO_AUTHORITY"


@dataclass(frozen=True)
class Flag:
    topic: str
    message: str
    quote: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class Extracted:
    document: Document
    rules: DocumentRules


# One document


def settle_date(item: Extracted) -> None:
    """Correct a date that the model quoted well but wrote down wrong.

    The cheap model often garbles the year. When its own quote shows the library's date, the two
    agree, so there is nothing for a person to decide.
    """
    stated = item.rules.in_force_from
    if stated and _shows_date(stated.quote, item.document.effective):
        stated.day = item.document.effective


def _shows_date(quote: str, day: date) -> bool:
    names = "|".join(normalise(name) for name in MONTHS[day.month - 1])
    return re.search(rf"(?<!\d){day.day} (?:{names}),? {day.year}(?!\d)", normalise(quote)) is not None


def check_document(item: Extracted) -> list[Flag]:
    """Everything a person must look at in one document, without knowing the others."""
    document, rules = item.document, item.rules
    flags = [Flag(a.topic, a.question, a.quote) for a in rules.ambiguities]
    if document.issuer not in RULE_MAKERS:
        flags.append(Flag("authority", f"{document.issuer} may not issue banking rules (CN-01), so never cite this."))
    flags += _check_facts(item)
    flags += _check_metadata(item)
    if rules.basis and rules.basis.document_id != document.id:
        flags.append(
            Flag("basis", f"Requests must cite {rules.basis.document_id}, not this document.", rules.basis.quote)
        )
    if document.issuer == CITY_OFFICE and rules.sets_freeze_rules:
        flags.append(
            Flag("general rules", "Applies to every bank, and says more than the fields here can hold. Read it in full.")
        )
    elif rules.sets_freeze_rules != _states_any_rule(rules):
        flags.append(
            Flag("sets_freeze_rules", f"The model answered {rules.sets_freeze_rules}, but the rules it found disagree.")
        )
    return flags


def _check_facts(item: Extracted) -> Iterator[Flag]:
    facts = list(_facts(item.rules))
    if not item.document.text:
        if facts:
            yield Flag("quotes", "This is a scan. Compare every quote with the PDF by eye.")
    for topic, fact in facts:
        if item.document.text and normalise(fact.quote) not in normalise(item.document.text):
            yield Flag(topic, "This quote is not in the document word for word.", fact.quote)
        for value in _values_to_prove(fact):
            if not _proves(fact.quote, value):
                yield Flag(topic, f"The quote does not show the value {value}.", fact.quote)


def _check_metadata(item: Extracted) -> Iterator[Flag]:
    document, rules = item.document, item.rules
    if rules.in_force_from and rules.in_force_from.day != document.effective:
        yield Flag(
            "in_force_from",
            f"The text says {rules.in_force_from.day}, the library says {document.effective}.",
            rules.in_force_from.quote,
        )
    if rules.bank and rules.bank != document.issuer:
        yield Flag("bank", f"The model read {rules.bank}, but the issuer is {document.issuer}.")
    for replacement in rules.replaces:
        if replacement.document_id != document.replaces:
            part = f"section {replacement.section} of " if replacement.section else ""
            yield Flag(
                "replaces",
                f"The text replaces {part}{replacement.document_id}, but the library does not say so.",
                replacement.quote,
            )


def _states_any_rule(rules: DocumentRules) -> bool:
    return any(
        (
            rules.freeze_limits,
            rules.required_evidence,
            rules.approval_thresholds,
            rules.police_report_thresholds,
            rules.channels,
            rules.temporary_freeze,
            rules.repeat_requests,
        )
    )


def _facts(rules: DocumentRules) -> Iterator[tuple[str, Fact]]:
    for name in DocumentRules.model_fields:
        value = getattr(rules, name)
        for entry in value if isinstance(value, list) else [value]:
            if isinstance(entry, Fact):
                yield name, entry


def _values_to_prove(fact: BaseModel) -> list[str]:
    """The numbers, times and ids in a fact. 0 means "always", which no quote writes as a number."""
    names = ("max_amount", "above_amount", "duration_minutes", "document_id", "channel", "from_time", "until_time")
    return [str(value) for name in names if (value := getattr(fact, name, None))]


def _proves(quote: str, value: str) -> bool:
    text = normalise(quote)
    if re.fullmatch(r"\d\d:\d\d", value):
        hour, minute = int(value[:2]), value[3:]
        return any(re.search(rf"(?<!\d){h}:{minute}", text) for h in (value[:2], str(hour), str(hour % 12 or 12)))
    if value.isdigit():
        return re.search(rf"(?<!\d){value}(?!\d)", text) is not None
    return value.lower() in text


def normalise(text: str) -> str:
    """Ignore what a copy may change: line breaks, Markdown marks, quote style, digit script, 1,000."""
    text = unicodedata.normalize("NFC", text).translate(BANGLA_DIGITS).translate(STRAIGHT_QUOTES)
    text = re.sub(r"(?<=\d),(?=\d)", "", text)
    text = re.sub(r"[*`]", "", text)
    text = re.sub(r"[#|]", " ", text)
    return re.sub(r"\s+", " ", text).strip().lower()


# The library as a whole


def standings(items: list[Extracted], on: date) -> dict[str, Standing]:
    """Which documents are in force on a day. Partly replaced documents stay in force."""
    result: dict[str, Standing] = {}
    for item in items:
        if item.document.issuer not in RULE_MAKERS:
            result[item.document.id] = Standing.NO_AUTHORITY
        elif item.document.effective > on:
            result[item.document.id] = Standing.NOT_YET
        else:
            result[item.document.id] = Standing.IN_FORCE
    for old, new in _replaced_by(items):
        # Only a document that is itself in force, or was once, can end another one.
        if result.get(new) in (Standing.IN_FORCE, Standing.REPLACED) and result.get(old) == Standing.IN_FORCE:
            result[old] = Standing.REPLACED
    return result


def _replaced_by(items: list[Extracted]) -> Iterator[tuple[str, str]]:
    issuers = {item.document.id: item.document.issuer for item in items}
    for item in items:
        older = {item.document.replaces} | {r.document_id for r in item.rules.replaces if r.section is None}
        for old in older - {None, item.document.id}:
            if issuers.get(old) == item.document.issuer:
                yield old, item.document.id


def check_library(items: list[Extracted], on: date) -> dict[str, list[Flag]]:
    """Flags that need more than one document: partial replacements, bad references and conflicts."""
    flags: defaultdict[str, list[Flag]] = defaultdict(list)
    standing = standings(items, on)
    by_bank: defaultdict[str, list[Extracted]] = defaultdict(list)
    for item in items:
        identifier, rules = item.document.id, item.rules
        for replacement in rules.replaces:
            if replacement.document_id not in standing:
                flags[identifier].append(
                    Flag("replaces", f"{replacement.document_id} is not in the library.", replacement.quote)
                )
            elif replacement.section and standing[identifier] == Standing.IN_FORCE:
                flags[replacement.document_id].append(
                    Flag("replaced in part", f"{identifier} replaces section {replacement.section}.", replacement.quote)
                )
        if rules.basis and standing[identifier] == Standing.IN_FORCE:
            if standing.get(rules.basis.document_id) != Standing.IN_FORCE:
                flags[identifier].append(
                    Flag("basis", f"{rules.basis.document_id} must be cited, but it is not in force.", rules.basis.quote)
                )
        if rules.sets_freeze_rules and standing[identifier] == Standing.IN_FORCE:
            by_bank[item.document.issuer].append(item)
    for members in by_bank.values():
        for topic, message, documents in _conflicts(members):
            for identifier in documents:
                flags[identifier].append(Flag(topic, message))
    return dict(flags)


def _conflicts(items: list[Extracted]) -> Iterator[tuple[str, str, list[str]]]:
    """Documents of one bank, all in force, that say different things about the same point."""
    points: defaultdict[tuple[str, str], dict[str, str]] = defaultdict(dict)
    for item in items:
        for topic, point, value in _comparable(item.rules):
            points[topic, point][item.document.id] = value
    newest_first = {
        item.document.id: index
        for index, item in enumerate(sorted(items, key=lambda i: i.document.effective, reverse=True))
    }
    for (topic, point), values in points.items():
        if len(set(values.values())) > 1:
            stated = "; ".join(f"{identifier}: {values[identifier]}" for identifier in sorted(values))
            newest = min(values, key=newest_first.__getitem__)
            yield topic, f"Different for {point}. {stated}. {newest} took effect last (CN-01, 3).", sorted(values)


def _comparable(rules: DocumentRules) -> Iterator[tuple[str, str, str]]:
    """Topic, point and value. A rule for temporary freezes only is another route, not a conflict."""
    for limit in rules.freeze_limits:
        amount = "no limit" if limit.max_amount is None else f"{limit.max_amount:,} Tk"
        yield "freeze_limits", "one request" + _only(limit.freeze_kind), amount
    for topic in ("approval_thresholds", "police_report_thresholds"):
        for threshold in getattr(rules, topic):
            yield topic, threshold.action + _only(threshold.freeze_kind), f"above {threshold.above_amount:,} Tk"
    evidence: defaultdict[str, set[str]] = defaultdict(set)
    for needed in rules.required_evidence:
        evidence[needed.action + _only(needed.freeze_kind)].add(needed.evidence)
    for point, kinds in evidence.items():
        yield "required_evidence", point, " + ".join(sorted(kinds))
    if rules.temporary_freeze:
        yield "temporary_freeze", "its length", f"{rules.temporary_freeze.duration_minutes} minutes"
    if rules.repeat_requests:
        yield "repeat_requests", "the same account", rules.repeat_requests.policy


def _only(kind: FreezeKind | None) -> str:
    return f" ({kind.lower()} only)" if kind else ""
