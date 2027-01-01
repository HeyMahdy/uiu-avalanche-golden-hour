"""Writes docs/rules-review.md, where a person checks the rules against the documents."""

import re
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from hashlib import sha256

from app.rules.checks import CITY_OFFICE, Extracted, Flag, Standing
from app.rules.schema import Bank, DocumentRules, FreezeKind

TICK = re.compile(r"^- \[x\] Checked: \*\*(\S+)\*\* `(\w+)`", re.IGNORECASE | re.MULTILINE)
FREEZE_WORDS = re.compile(r"freez|froze|ফ্রিজ", re.IGNORECASE)
ISSUER_ORDER = [*Bank, CITY_OFFICE]


def render_review(
    items: list[Extracted],
    flags: dict[str, list[Flag]],
    standing: dict[str, Standing],
    missing: dict[str, str],
    on: date,
    model: str,
    cost: Decimal | None,
    previous: str = "",
) -> str:
    """`previous` is the last version of the file: ticks stay while the rules are unchanged."""
    ticked = set(TICK.findall(previous))
    with_rules = sorted((i for i in items if i.rules.sets_freeze_rules), key=_reading_order)
    without_rules = sorted((i for i in items if not i.rules.sets_freeze_rules), key=_reading_order)
    in_force = [i for i in with_rules if standing[i.document.id] == Standing.IN_FORCE]
    out_of_force = [i for i in with_rules if standing[i.document.id] != Standing.IN_FORCE]
    flagged = [i for i in with_rules + without_rules if flags.get(i.document.id)]

    lines = [
        "# Freeze rules: human check",
        "",
        f"Made by `python -m app.rules`. Do not edit anything here except the tick boxes. Model: {model}. "
        f"Standing is for {on}.",
        "",
        "For each document below, open the original, compare each value with its quote, answer the flags, "
        "and change `[ ]` to `[x]`. A tick is kept until the rules of that document change.",
        "",
        "| | |",
        "|---|---|",
        f"| Documents read | {len(items)} of {len(items) + len(missing)} |",
        f"| Set freeze rules and are in force | {_ids(in_force)} |",
        f"| Set freeze rules but must not be used | {_ids(out_of_force, standing)} |",
        f"| Documents with flags | {len(flagged)} |",
        f"| Cost of reading this library | {'unknown' if cost is None else f'${cost:.2f}'} |",
        "",
    ]
    if missing:
        lines += ["## Not read", "", "These documents have no rules in the database. Run the command again.", ""]
        lines += [f"- **{identifier}**: {reason}" for identifier, reason in sorted(missing.items())] + [""]

    lines += ["## 1. All flags", ""]
    for item in flagged:
        lines += [f"**{item.document.id}** {_cell(item.document.title)} ({standing[item.document.id]})", ""]
        lines += [_flag_line(flag) for flag in flags[item.document.id]] + [""]
    if not flagged:
        lines += ["None.", ""]

    lines += ["## 2. Rules in force", ""]
    for item in in_force:
        lines += _document_section(item, standing[item.document.id], ticked)
    lines += ["## 3. Rules that must not be used", ""]
    for item in out_of_force:
        lines += _document_section(item, standing[item.document.id], ticked)

    lines += [
        "## 4. Documents without freeze rules",
        "",
        "Look for a mistake in the ones that mention freezes.",
        "",
        "| Document | Standing | Mentions freezes | What it is for |",
        "|---|---|---|---|",
    ]
    for item in without_rules:
        document = item.document
        mentions = "scan" if not document.text else "yes" if FREEZE_WORDS.search(document.text) else ""
        lines.append(
            f"| {document.id} {_cell(document.title)} | {standing[document.id]} | {mentions} "
            f"| {_cell(item.rules.summary)} |"
        )
    return "\n".join(lines) + "\n"


def _document_section(item: Extracted, standing: Standing, ticked: set[tuple[str, str]]) -> list[str]:
    document, rules = item.document, item.rules
    version = sha256((document.content_hash + rules.model_dump_json()).encode()).hexdigest()[:8]
    tick = "x" if (document.id, version) in ticked else " "
    return [
        f"### {document.id}: {document.title}",
        "",
        f"{document.issuer}, {'PDF' if document.pdf else 'text'}, issued {document.issued}, "
        f"effective {document.effective}, replaces {document.replaces or 'nothing'}. **{standing}**",
        "",
        "| Rule | Value | Quote |",
        "|---|---|---|",
        *(f"| {name} | {_cell(value)} | {_cell(quote)} |" for name, value, quote in _rows(rules)),
        "",
        f"- [{tick}] Checked: **{document.id}** `{version}`",
        "",
    ]


def _rows(rules: DocumentRules) -> Iterator[tuple[str, str, str]]:
    yield "Bank", rules.bank or "not one bank", ""
    if rules.in_force_from:
        yield "In force from", str(rules.in_force_from.day), rules.in_force_from.quote
    if rules.in_force_until:
        yield "In force until", str(rules.in_force_until.day), rules.in_force_until.quote
    for old in rules.replaces:
        part = f"section {old.section} of " if old.section else ""
        yield "Replaces", part + old.document_id, old.quote
    if rules.basis:
        yield "Basis to cite", rules.basis.document_id, rules.basis.quote
    for limit in rules.freeze_limits:
        amount = "no limit" if limit.max_amount is None else f"{limit.max_amount:,} Tk in one request"
        yield "Freeze limit", amount + _only(limit.freeze_kind), limit.quote
    for needed in rules.required_evidence:
        yield "Evidence", f"{needed.action}: {needed.evidence}" + _only(needed.freeze_kind), needed.quote
    for name, thresholds in (
        ("Approval", rules.approval_thresholds),
        ("Police report", rules.police_report_thresholds),
    ):
        for threshold in thresholds:
            when = f"above {threshold.above_amount:,} Tk" if threshold.above_amount else "always"
            yield name, f"{threshold.action}: {when}" + _only(threshold.freeze_kind), threshold.quote
    for channel in rules.channels:
        yield "Channel", f"{channel.channel}, {channel.from_time} to {channel.until_time}", channel.quote
    if rules.temporary_freeze:
        yield "Temporary freeze", f"{rules.temporary_freeze.duration_minutes} minutes", rules.temporary_freeze.quote
    if rules.repeat_requests:
        yield "Second request", rules.repeat_requests.policy, rules.repeat_requests.quote


def _only(kind: FreezeKind | None) -> str:
    return f" (only {kind.lower()} freezes)" if kind else ""


def _reading_order(item: Extracted) -> tuple[int, str]:
    issuer = item.document.issuer
    return (ISSUER_ORDER.index(issuer) if issuer in ISSUER_ORDER else len(ISSUER_ORDER), item.document.id)


def _ids(items: list[Extracted], standing: dict[str, Standing] | None = None) -> str:
    names = (i.document.id + (f" ({standing[i.document.id]})" if standing else "") for i in items)
    return ", ".join(names) or "none"


def _flag_line(flag: Flag) -> str:
    quote = f' "{_cell(flag.quote)}"' if flag.quote else ""
    return f"- `{flag.topic}` {_cell(flag.message)}{quote}"


def _cell(text: str) -> str:
    return re.sub(r"\s+", " ", text).replace("|", "\\|").strip()
