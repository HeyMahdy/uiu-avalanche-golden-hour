"""Build step 5: the checks that do not trust the model, and the review file."""

from datetime import date

import pytest

from app.models import Document
from app.rules.checks import Extracted, Standing, check_document, check_library, normalise, settle_date, standings
from app.rules.review import render_review
from app.rules.schema import DocumentRules

TODAY = date(2027, 1, 1)
EMPTY = {
    "summary": "A test document.", "bank": "NEON", "sets_freeze_rules": False, "in_force_from": None,
    "in_force_until": None, "replaces": [], "basis": None, "freeze_limits": [], "required_evidence": [],
    "approval_thresholds": [], "police_report_thresholds": [], "channels": [], "temporary_freeze": None,
    "repeat_requests": None, "ambiguities": [],
}


def item(identifier="N-1", text="", issuer="NEON", effective="2026-01-01", library_replaces=None, pdf=None, **rules):
    document = Document(
        id=identifier, issuer=issuer, title=f"Title of {identifier}", issued=date(2025, 1, 1),
        effective=date.fromisoformat(effective), replaces=library_replaces, text=text, pdf=pdf, content_hash=identifier,
    )
    return Extracted(document, DocumentRules.model_validate(EMPTY | rules))


def limit(amount, quote):
    return {"sets_freeze_rules": True, "freeze_limits": [{"freeze_kind": None, "max_amount": amount, "quote": quote}]}


def topics(flags):
    return [flag.topic for flag in flags]


def test_correct_quote_and_value_raise_no_flag():
    text = "1. One request may freeze up to **40,000\nTk**."
    assert check_document(item(text=text, **limit(40000, "may freeze up to 40,000 Tk"))) == []


def test_bangla_digits_prove_a_number():
    text = "এক অনুরোধে সর্বোচ্চ ৪০,০০০ টাকা"
    assert check_document(item(text=text, **limit(40000, text))) == []


def test_invented_quote_is_flagged():
    [flag] = check_document(item(text="Up to 40,000 Tk.", **limit(40000, "At most 40,000 Tk.")))
    assert "not in the document" in flag.message


@pytest.mark.parametrize("wrong", [4000, 400000, 50000])
def test_value_that_the_quote_does_not_show_is_flagged(wrong):
    [flag] = check_document(item(text="Up to 40,000 Tk.", **limit(wrong, "Up to 40,000 Tk.")))
    assert str(wrong) in flag.message


@pytest.mark.parametrize(("quote", "flagged"), [("from 10:15 PM", False), ("from 22:15", False), ("from 9:15", True)])
def test_times_are_proved_in_either_clock(quote, flagged):
    channel = {"channel": "NIGHT", "from_time": "22:15", "until_time": "22:15", "quote": f"NIGHT {quote}"}
    flags = check_document(item(text=f"NIGHT {quote}", sets_freeze_rules=True, channels=[channel]))
    assert bool(flags) == flagged


def test_scan_must_be_compared_by_eye():
    [flag] = check_document(item(text="", pdf=b"%PDF", **limit(40000, "Up to 40,000 Tk.")))
    assert "scan" in flag.message


def test_issuer_without_authority_is_flagged_and_never_in_force():
    fake = item(issuer="Some Council", bank=None)
    assert topics(check_document(fake)) == ["authority"]
    assert standings([fake], TODAY) == {"N-1": Standing.NO_AUTHORITY}


def test_text_that_differs_from_the_library_is_flagged():
    text = "In force from 2 February 2026. This replaces N-0. Cite N-9."
    flags = check_document(
        item(
            text=text, bank="SKY",
            in_force_from={"day": "2026-02-02", "quote": "In force from 2 February 2026"},
            replaces=[{"document_id": "N-0", "section": None, "quote": "This replaces N-0"}],
            basis={"document_id": "N-9", "quote": "Cite N-9"},
        )
    )
    assert topics(flags) == ["in_force_from", "bank", "replaces", "basis"]


@pytest.mark.parametrize("quote", ["In force from 5 March 2026", "কার্যকর | ৫ মার্চ ২০২৬"])
def test_garbled_date_is_settled_when_the_quote_shows_the_library_date(quote):
    stated = item(text=quote, effective="2026-03-05", in_force_from={"day": "1111-03-05", "quote": quote})
    settle_date(stated)
    assert stated.rules.in_force_from.day == date(2026, 3, 5)
    assert check_document(stated) == []


def test_date_that_really_differs_is_not_settled():
    quote = "In force from 15 March 2026"
    stated = item(text=quote, effective="2026-03-05", in_force_from={"day": "2026-03-15", "quote": quote})
    settle_date(stated)
    assert topics(check_document(stated)) == ["in_force_from"]


def test_city_notice_must_be_read_in_full():
    assert topics(check_document(item(issuer="CITY", bank=None, text="x", sets_freeze_rules=True))) == ["general rules"]


def test_rule_for_temporary_freezes_is_not_a_conflict_with_the_general_rule():
    general, temporary = limit(40000, "q"), limit(60000, "q")
    temporary["freeze_limits"][0]["freeze_kind"] = "TEMPORARY"
    assert check_library([item("N-1", **general), item("N-2", **temporary)], TODAY) == {}


def test_claim_without_rules_is_flagged():
    assert topics(check_document(item(text="x", sets_freeze_rules=True))) == ["sets_freeze_rules"]


def test_standing_follows_dates_and_replacements():
    items = [
        item("OLD"),
        item("NEW", library_replaces="OLD", effective="2026-06-01"),
        item("FUTURE", library_replaces="NEW", effective="2027-02-01"),
        item("FOREIGN", issuer="SKY", library_replaces="NEW"),
    ]
    assert standings(items, TODAY) == {
        "OLD": Standing.REPLACED, "NEW": Standing.IN_FORCE,
        "FUTURE": Standing.NOT_YET, "FOREIGN": Standing.IN_FORCE,
    }


def test_partial_replacement_keeps_the_old_document_in_force_but_flags_it():
    part = {"document_id": "OLD", "section": "1", "quote": "replaces section 1 of OLD"}
    newer = item("NEW", effective="2026-06-01", replaces=[part])
    items = [item("OLD"), newer]
    assert standings(items, TODAY)["OLD"] == Standing.IN_FORCE
    assert topics(check_library(items, TODAY)["OLD"]) == ["replaced in part"]


def test_two_documents_in_force_that_disagree_are_both_flagged():
    old, new = item("OLD", **limit(40000, "q")), item("NEW", effective="2026-06-01", **limit(60000, "q"))
    flags = check_library([old, new], TODAY)
    assert set(flags) == {"OLD", "NEW"}
    assert "NEW took effect last" in flags["OLD"][0].message
    assert check_library([old, item("GONE", issuer="Some Council", **limit(60000, "q"))], TODAY) == {}


def test_basis_that_is_not_in_force_is_flagged():
    citing = item("N-2", effective="2026-06-01", library_replaces="N-1", basis={"document_id": "N-1", "quote": "Cite N-1"})
    assert topics(check_library([item("N-1"), citing], TODAY)["N-2"]) == ["basis"]


def test_normalise_ignores_only_what_a_copy_may_change():
    assert normalise("**Up  to**\n“1,000”") == 'up to "1000"'
    assert normalise("up to **1,000 Tk**.") == normalise("up to 1,000 Tk.")
    assert normalise("100") != normalise("1000")


def review(items, previous="", missing=None):
    flags = {i.document.id: check_document(i) for i in items}
    return render_review(items, flags, standings(items, TODAY), missing or {}, TODAY, "model", None, previous)


def test_review_shows_rules_quotes_flags_and_missing_documents():
    text = review([item(text="Up to 40,000 Tk.", **limit(50000, "Up to 40,000 Tk."))], missing={"N-7": "timeout"})
    assert "| Freeze limit | 50,000 Tk in one request | Up to 40,000 Tk. |" in text
    assert "does not show the value 50000" in text
    assert "**N-7**: timeout" in text
    assert "| Documents read | 1 of 2 |" in text


def test_tick_is_kept_only_while_the_rules_are_the_same():
    text = "Up to 40,000 or 60,000 Tk."
    same, changed = item(text=text, **limit(40000, text)), item(text=text, **limit(60000, text))
    ticked = review([same]).replace("- [ ] Checked", "- [x] Checked")
    assert "- [x] Checked: **N-1**" in review([same], previous=ticked)
    assert "- [ ] Checked: **N-1**" in review([changed], previous=ticked)
