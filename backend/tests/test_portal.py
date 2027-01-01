"""Build step 10: who may sign in, and what each bank sees of a case that crosses banks."""

import json
from contextlib import asynccontextmanager
from decimal import Decimal

import httpx
import pytest
from conftest import DB_URL, KEY, FakeCity
from sqlalchemy import select
from town import ago

from app.config import Settings
from app.main import create_app
from app.models import (
    Assessment,
    Bank,
    Case,
    CaseMessage,
    CaseStep,
    Document,
    Freeze,
    LlmCall,
    Message,
    Notice,
    Reply,
    Rule,
    Run, SuspectAccount,
    User,
    UserSession,
)
from test_rule_checks import EMPTY

ADMIN = {"email": "admin@golden.test", "password": "only-for-this-test"}
PASSWORD = "a-long-test-password"


@pytest.fixture
async def app(sessions):
    settings = Settings(
        _env_file=None, city_url="http://city.test", city_key=KEY, database_url=DB_URL,
        admin_email=ADMIN["email"], admin_password=ADMIN["password"],
    )  # fmt: skip
    app = create_app(settings, httpx.MockTransport(FakeCity().answer))
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
def browser(app):
    """Each call is another browser, with its own cookies."""

    @asynccontextmanager
    async def open_one():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://portal.test/api") as client:
            yield client

    return open_one


@pytest.fixture
async def admin(browser):
    async with browser() as client:
        assert (await client.post("/sign-in", json=ADMIN)).status_code == 200
        yield client


def sign_up_form(bank: str, **other) -> dict:
    form = {"bank": bank, "name": f"Officer of {bank}", "email": f"officer@{bank.lower()}.test", "password": PASSWORD}
    return form | other


@pytest.fixture
async def bcb(browser, admin):
    async with browser() as client:
        assert (await client.post("/sign-up", json=sign_up_form("BCB"))).status_code == 201
        assert (await admin.put("/admin/banks/BCB", json={"access": "APPROVED"})).status_code == 200
        yield client


@pytest.fixture
async def neon(browser, admin):
    async with browser() as client:
        assert (await client.post("/sign-up", json=sign_up_form("NEON"))).status_code == 201
        assert (await admin.put("/admin/banks/NEON", json={"access": "APPROVED"})).status_code == 200
        yield client


# A case: 80,000 Tk left BC-1 at BCB. NEON got 50,000 Tk of it, and DOEL 30,000 Tk.


def judged(account_id: str, bank: str, stolen: int, *reasons: str, unknown: str) -> dict:
    return {
        "account_id": account_id, "bank": bank, "hops": 1, "advice": "FREEZE", "confidence": "MEDIUM", "score": 6,
        "stolen_received": stolen, "stolen_left": stolen, "amount_to_freeze": stolen, "evidence": [f"TX-{account_id}"],
        "reasons_for": [{"points": 2, "text": text, "evidence": []} for text in reasons], "reasons_against": [],
        "unknown": [unknown],
    }  # fmt: skip


def moved(ref: str, source: str, target: str, amount: int, stolen: dict[str, int]) -> dict:
    at = ago(minutes=5).isoformat()
    return {"ref": ref, "at": at, "from_account": source, "to_account": target, "amount": amount, "stolen": stolen}


def letter(run: Run, number: int, bank: str, name: str, text: str, is_own: bool = True) -> Message:
    payload = {"text": text, "bank": bank, "customer": {"name": name, "accounts": []}, "attachments": []}
    return Message(
        run_pk=run.id, message_id=f"MSG-{number}", received_at=ago(minutes=4), status="DONE", kind="THEFT_REPORT",
        payload=payload, facts={"summary": f"Summary of {text}"}, triage={"about_own_account": is_own, "warnings": []},
    )  # fmt: skip


@pytest.fixture
async def crossing(sessions) -> int:
    """The case K-1. It returns our id of it."""
    details = {
        "claim": {"match": "FOUND", "agrees": ["Claim agrees"], "disagrees": ["Claim differs"], "unknown": ["Claim gap"]},
        "accounts": [
            judged(
                "NB-20", "NEON", 50_000, "NEON account habit", "Claim differs",
                "50,000 Tk is far more than the payer's largest earlier payment (14,500 Tk).", unknown="NEON gap",
            ),
            judged("DW-30", "DOEL", 30_000, "DOEL account habit", unknown="DOEL gap"),
        ],
        "steps": [
            moved("TX-NB-20", "BC-1", "NB-20", 50_000, {"TX-NB-20": 50_000}),
            moved("TX-DW-30", "BC-1", "DW-30", 30_000, {"TX-DW-30": 30_000}),
            moved("TX-OTHER", "BC-9", "NB-20", 7_000, {"TX-OTHER": 7_000}),  # of another victim
        ],
        "assumptions": [], "linked_reports": {}, "cashed_out": 0,
    }  # fmt: skip
    async with sessions.begin() as session:
        run = Run(server="http://city.test", run_id="R-1", instance=1, status="ENDED")
        session.add(run)
        await session.flush()
        case = Case(
            run_pk=run.id, city_case_id="K-1", kind="THEFT", status="CLOSED", outcome="RECOVERED",
            opened_at=ago(minutes=4), closed_at=ago(minutes=1), message_to_caller="Closing letter",
            report_to_bank="Full report", evidence=["ST-1"], unsure_about=["Claim gap", "NEON gap", "DOEL gap"],
            llm_cost_usd=Decimal("0.0005"),
        )  # fmt: skip
        victim = letter(run, 1, "BCB", "Victim Name", "Victim story")
        session.add_all([case, victim])
        await session.flush()
        session.add(CaseMessage(case_pk=case.id, message_pk=victim.id))
        payments = [
            {"ref": f"TX-{to}", "at": ago(minutes=5).isoformat(), "amount": amount, "from_account": "BC-1",
             "to_account": to, "memo": ""}
            for to, amount in (("NB-20", 50_000), ("DW-30", 30_000))
        ]  # fmt: skip
        session.add(
            Assessment(
                message_pk=victim.id, city_time=ago(minutes=4), verdict="THEFT", payments=payments, details=details
            )
        )
        session.add(Reply(message_pk=victim.id, topic="HOLDING", text="Holding letter"))
        for number, (bank, account, amount) in enumerate((("NEON", "NB-20", 50_000), ("DOEL", "DW-30", 30_000)), 1):
            session.add(
                Freeze(
                    run_pk=run.id, freeze_id=f"FZ-{number}", case_pk=case.id, account_id=account, bank=bank,
                    amount=amount, kind="PERMANENT", basis=f"{account[:2]}-M1", status="ACTIVE", evidence=[],
                    started_at=ago(minutes=3),
                )
            )  # fmt: skip

        def step(key: str, kind: str, line: str, /, **more) -> None:
            session.add(CaseStep(case_pk=case.id, key=key, city_time=ago(minutes=3), kind=kind, text=line, details=more))

        step("opened", "OPENED", "A report of stolen money.", message="MSG-1", summary="Victim summary", warnings=[])
        step("decision:1", "DECISION", "THEFT: claim FOUND. NB-20 FREEZE, DW-30 FREEZE.", **details)
        ask = {"type": "ASK_CALLER", "info": "HOW_IT_HAPPENED", "message_id": "MSG-1"}
        step("action:1:sent", "REQUEST", "ASK_CALLER HOW_IT_HAPPENED. We need it.", request=ask, documents=[])
        step("action:1:result", "ANSWER", "x", status="AVAILABLE", text="Victim answer", attachments=[])
        for number, account, amount in ((2, "NB-20", 50_000), (3, "DW-30", 30_000)):
            request = {"type": "REQUEST_FREEZE", "account_id": account, "amount": amount, "basis": "B", "evidence": []}
            line = f"REQUEST_FREEZE {account}. Reason about {account}"
            step(f"action:{number}:sent", "REQUEST", line, request=request, documents=[])
            step(f"action:{number}:result", "ANSWER", "x", status="ACCEPTED", kind="PERMANENT", freeze_id="FZ-1")
        step("something:new", "UNKNOWN_KIND", "Unknown step text")
        step("closed", "CLOSED", "Closed as RECOVERED.", outcome="RECOVERED", evidence=["ST-1"], report_to_bank="Full report")
        return case.id


async def text_of(client: httpx.AsyncClient, path: str) -> str:
    response = await client.get(path)
    assert response.status_code == 200, response.text
    return json.dumps(response.json(), ensure_ascii=False)


# Linked cases: the crossing case shares NB-20 with a theft from another bank, and DW-30 with one from BCB itself


@pytest.fixture
async def linked(sessions, crossing) -> dict[str, int]:
    found = {"K-1": crossing}
    async with sessions.begin() as session:
        run = await session.scalar(select(Run))
        session.add_all(
            SuspectAccount(case_pk=crossing, account_id=account, run_pk=run.id, stolen=amount, since=ago(minutes=3))
            for account, amount in (("NB-20", 50_000), ("DW-30", 30_000))
        )
        for number, bank, source, target in ((2, "DOEL", "DW-7", "NB-20"), (3, "BCB", "BC-5", "DW-30")):
            case = Case(run_pk=run.id, city_case_id=f"K-{number}", kind="THEFT", status="OPEN", opened_at=ago(minutes=2))
            victim = letter(run, number, bank, f"Victim {number}", f"Story {number}")
            session.add_all([case, victim])
            await session.flush()
            owner = {"NB": "NEON", "DW": "DOEL"}[target[:2]]
            details = {
                "claim": {"match": "FOUND", "agrees": [], "disagrees": [], "unknown": []},
                "accounts": [judged(target, owner, 9_000, unknown="gap")],
                "steps": [moved(f"TX-{number}", source, target, 9_000, {f"TX-{number}": 9_000})],
                "assumptions": [], "linked_reports": {}, "cashed_out": 0,
            }  # fmt: skip
            payment = {"ref": f"TX-{number}", "at": ago(minutes=4).isoformat(), "amount": 9_000, "from_account": source,
                       "to_account": target, "memo": ""}  # fmt: skip
            session.add_all(
                [
                    CaseMessage(case_pk=case.id, message_pk=victim.id),
                    Assessment(
                        message_pk=victim.id, city_time=ago(minutes=2), verdict="THEFT", payments=[payment], details=details
                    ),
                    SuspectAccount(
                        case_pk=case.id, account_id=target, run_pk=run.id, stolen=9_000, since=ago(minutes=2)
                    ),
                    CaseStep(
                        case_pk=crossing, key=f"link:{target}:K-{number}", city_time=ago(minutes=2), kind="LINK",
                        text=f"{target} also received the stolen money of K-{number}, so the cases are linked.",
                        details={"account_id": target, "case_id": f"K-{number}"},
                    ),
                ]
            )  # fmt: skip
            found[f"K-{number}"] = case.id
    return found


async def links_of(client, path: str) -> dict[str, tuple[list[str], int]]:
    links = (await client.get(path)).json()["links"]
    return {link["account_id"]: ([case["case_id"] for case in link["cases"]], link["elsewhere"]) for link in links}


async def test_a_linked_case_is_named_only_to_a_bank_that_may_see_it(bcb, neon, admin, linked):
    path = f"cases/{linked['K-1']}"
    assert await links_of(admin, f"/admin/{path}") == {"NB-20": (["K-2"], 0), "DW-30": (["K-3"], 0)}
    # BCB follows its customer's money, but K-2 is about a victim at another bank.
    assert await links_of(bcb, f"/bank/{path}") == {"NB-20": ([], 1), "DW-30": (["K-3"], 0)}
    # NEON owns NB-20, and so both victims of it concern it. It never learns about DW-30.
    assert await links_of(neon, f"/bank/{path}") == {"NB-20": (["K-2"], 0)}
    assert "DW-30" not in await text_of(neon, f"/bank/{path}")
    assert "K-2" not in await text_of(bcb, f"/bank/{path}")
    assert "Victim 2" not in await text_of(neon, f"/bank/{path}")


async def test_the_lists_mark_linked_cases(bcb, neon, linked):
    marked = {line["case_id"]: line["linked"] for line in (await bcb.get("/bank/cases")).json()}
    assert marked == {"K-3": ["DW-30"], "K-1": ["NB-20", "DW-30"]}
    marked = {line["case_id"]: line["linked"] for line in (await neon.get("/bank/cases")).json()}
    assert marked == {"K-2": ["NB-20"], "K-1": ["NB-20"]}


async def test_only_the_admin_can_search_the_logs(browser, bcb, admin):
    async with browser() as client:
        assert (await client.post("/admin/logs", json={"text": ""})).status_code == 401
    assert (await bcb.post("/admin/logs", json={"text": ""})).status_code == 403
    assert (await admin.post("/admin/logs", json={"text": "01XXX-110234"})).json() == {"total": 0, "found": 0, "lines": []}


# Signing in


PRIVATE = [
    "/bank/cases", "/bank/cases/1", "/bank/freezes", "/bank/notices", "/bank/answers", "/bank/documents",
    "/bank/documents/NB-M1/file",
]  # fmt: skip
ADMIN_ONLY = [
    "/admin/banks", "/admin/activity", "/admin/cases", "/admin/cases/1", "/admin/failures", "/admin/costs",
]  # fmt: skip


def test_every_route_of_the_front_end_is_in_these_lists(app):
    """A new route must be added here, so that it is tested with the wrong people too."""
    paths = {path for path, routes in app.openapi()["paths"].items() if "get" in routes and path.startswith("/api/")}
    listed = {path.replace("/1", "/{case_pk}").replace("/NB-M1/", "/{document_id}/") for path in PRIVATE + ADMIN_ONLY}
    assert paths == {f"/api{path}" for path in listed | {"/me"}}


@pytest.mark.parametrize("path", ["/me", *PRIVATE, *ADMIN_ONLY])
async def test_nobody_sees_anything_without_signing_in(browser, path):
    async with browser() as client:
        assert (await client.get(path)).status_code == 401


async def test_a_bank_sees_nothing_before_approval_or_while_suspended(browser, admin, crossing):
    async with browser() as bank:
        waiting = await bank.post("/sign-up", json=sign_up_form("NEON"))
        assert waiting.json()["bank"]["access"] == "PENDING"

        async def answers() -> set[int]:
            notice = {"title": "Opening hours", "text": "We open at 9."}
            writes = [await bank.post("/bank/notices", json=notice), await bank.delete("/bank/notices/1")]
            return {(await bank.get(path)).status_code for path in PRIVATE} | {answer.status_code for answer in writes}

        assert await answers() == {403}
        await admin.put("/admin/banks/NEON", json={"access": "APPROVED"})
        assert (await bank.get("/bank/cases")).status_code == 200
        await admin.put("/admin/banks/NEON", json={"access": "SUSPENDED"})
        assert await answers() == {403}  # at once, with the session that it already had
        assert (await bank.get("/me")).json()["bank"]["access"] == "SUSPENDED"


async def test_officers_are_no_admins_and_the_admin_is_no_officer(bcb, admin):
    assert {(await bcb.get(path)).status_code for path in ADMIN_ONLY} == {403}
    assert (await bcb.put("/admin/banks/NEON", json={"access": "APPROVED"})).status_code == 403
    assert (await bcb.delete("/admin/banks/BCB")).status_code == 403
    assert {(await admin.get(path)).status_code for path in PRIVATE} == {403}


async def test_nobody_can_join_a_bank_that_has_an_account_or_sign_up_as_an_admin(browser, bcb, sessions):
    async with browser() as stranger:
        second = await stranger.post("/sign-up", json=sign_up_form("BCB", email="stranger@else.test"))
        assert second.status_code == 409 and "already has an account" in second.text
        same_email = await stranger.post("/sign-up", json=sign_up_form("SKY", email="officer@bcb.test"))
        assert same_email.status_code == 409 and "email" in same_email.text
        sneaky = await stranger.post("/sign-up", json=sign_up_form("SKY", role="ADMIN", access="APPROVED"))
        assert (sneaky.json()["role"], sneaky.json()["bank"]["access"]) == ("OFFICER", "PENDING")
    async with sessions() as session:
        assert set(await session.scalars(select(Bank.id))) == {"BCB", "SKY"}


async def test_a_wrong_sign_up_is_turned_down_and_the_real_bank_can_sign_up(browser, admin, bcb):
    async with browser() as wrong, browser() as right:
        await wrong.post("/sign-up", json=sign_up_form("OHB", email="wrong@else.test"))
        assert (await admin.delete("/admin/banks/OHB")).status_code == 200
        assert (await wrong.get("/me")).status_code == 401
        assert (await right.post("/sign-up", json=sign_up_form("OHB"))).status_code == 201
    assert (await admin.delete("/admin/banks/BCB")).status_code == 409  # approved already


async def test_passwords_and_sessions_are_kept_as_hashes_and_signing_out_ends_the_session(browser, bcb, sessions):
    async with sessions() as session:
        user = await session.scalar(select(User).where(User.bank_id == "BCB"))
        assert PASSWORD not in user.password_hash
        tokens = set(await session.scalars(select(UserSession.token_hash)))
    cookie = bcb.cookies["session"]
    assert cookie not in tokens
    await bcb.post("/sign-out")
    async with browser() as thief:
        thief.cookies.set("session", cookie)
        assert (await thief.get("/bank/cases")).status_code == 401


async def test_many_wrong_passwords_are_stopped(browser):
    async with browser() as client:
        wrong = {"email": "guess@golden.test", "password": "wrong"}
        answers = [(await client.post("/sign-in", json=wrong)).status_code for _ in range(11)]
    assert answers == [401] * 10 + [429]


async def test_another_website_cannot_use_the_officers_cookie(bcb):
    notice = {"title": "Opening hours", "text": "We open at 9."}
    foreign = await bcb.post("/bank/notices", json=notice, headers={"Sec-Fetch-Site": "cross-site"})
    assert foreign.status_code == 403
    assert (await bcb.get("/bank/notices")).json() == []


# Two banks, one case


async def test_the_customers_bank_follows_the_money_but_learns_nothing_about_foreign_accounts(bcb, crossing):
    seen = await text_of(bcb, f"/bank/cases/{crossing}")

    for shown in (
        "CUSTOMER_BANK", "Victim Name", "Victim story", "Victim answer", "Holding letter", "Closing letter",
        "NB-20", "DW-30", "FZ-1", "FZ-2", "Claim agrees", "Claim differs", "Claim gap",
    ):  # fmt: skip
        assert shown in seen, shown
    for hidden in (
        "NEON account habit", "DOEL account habit", "NEON gap", "DOEL gap", "Reason about", "TX-OTHER", "BC-9",
        "Unknown step text", "Full report",
    ):  # fmt: skip
        assert hidden not in seen, hidden


async def test_a_receiving_bank_sees_only_its_own_share(neon, crossing):
    seen = await text_of(neon, f"/bank/cases/{crossing}")

    for shown in ("RECEIVING_BANK", "NB-20", "FZ-1", "NEON account habit", "NEON gap", "Reason about NB-20", "50000"):
        assert shown in seen, shown
    for hidden in (
        "Victim Name", "Victim story", "Victim answer", "Victim summary", "Summary of", "Holding letter",
        "Closing letter", "Claim agrees", "Claim differs", "Claim gap", "14,500", "DW-30", "FZ-2", "30,000", "30000",
        "DOEL", "ST-1", "TX-OTHER", "BC-9", "Unknown step text", "Full report",
    ):  # fmt: skip
        assert hidden not in seen, hidden


async def test_lists_and_freezes_are_cut_to_the_bank_in_the_same_way(bcb, neon, crossing):
    [for_bcb], [for_neon] = (await bcb.get("/bank/cases")).json(), (await neon.get("/bank/cases")).json()
    assert (for_bcb["amount"], for_bcb["frozen"], for_bcb["customer"]) == (80_000, 80_000, "Victim Name")
    assert (for_neon["amount"], for_neon["frozen"], for_neon["customer"]) == (50_000, 50_000, None)
    assert for_neon["about"] is None and for_neon["banks"] == []
    assert [f["freeze_id"] for f in (await bcb.get("/bank/freezes")).json()] == ["FZ-1", "FZ-2"]
    assert [f["freeze_id"] for f in (await neon.get("/bank/freezes")).json()] == ["FZ-1"]


async def test_a_temporary_freeze_counts_only_while_the_run_is_going(neon, admin, crossing, sessions):
    async def frozen() -> tuple[int, str, int]:
        [line], [freeze] = (await neon.get("/bank/cases")).json(), (await neon.get("/bank/freezes")).json()
        banks = {bank["id"]: bank["frozen"] for bank in (await admin.get("/admin/banks")).json()}
        return line["frozen"], freeze["status"], banks["NEON"]

    async with sessions.begin() as session:
        run = await session.scalar(select(Run))
        (await session.get_one(Freeze, (run.id, "FZ-1"))).kind = "TEMPORARY"
    assert await frozen() == (0, "NOT_CONFIRMED", 0)
    async with sessions.begin() as session:
        (await session.scalar(select(Run))).status = "RUNNING"
    assert await frozen() == (50_000, "ACTIVE", 50_000)


async def test_a_case_that_does_not_concern_the_bank_does_not_exist_for_it(bcb, neon, sessions):
    async with sessions.begin() as session:
        run = Run(server="http://city.test", run_id="R-1", instance=1, status="ENDED")
        session.add(run)
        await session.flush()
        case = Case(run_pk=run.id, city_case_id="K-1", kind="FROZEN_MONEY", opened_at=ago(minutes=4))
        message = letter(run, 1, "BCB", "Private Person", "Private story")
        session.add_all([case, message])
        await session.flush()
        session.add(CaseMessage(case_pk=case.id, message_pk=message.id))

    assert (await bcb.get(f"/bank/cases/{case.id}")).status_code == 200
    assert (await neon.get("/bank/cases")).json() == []
    foreign, missing = await neon.get(f"/bank/cases/{case.id}"), await neon.get("/bank/cases/999999")
    assert (foreign.status_code, foreign.json()) == (missing.status_code, missing.json()) == (404, foreign.json())


async def test_the_bank_of_a_relative_sees_only_the_relatives_message(neon, bcb, sessions, crossing):
    """Here NEON's only customer in the case is a son who wrote for his mother at BCB."""
    async with sessions.begin() as session:
        case = await session.get_one(Case, crossing)
        run = await session.get_one(Run, case.run_pk)
        son = letter(run, 2, "NEON", "Son Name", "Son story", is_own=False)
        session.add(son)
        await session.flush()
        session.add(CaseMessage(case_pk=crossing, message_pk=son.id))
        session.add(Reply(message_pk=son.id, topic="RECEIVED", text="We got your report"))
        freeze = await session.get_one(Freeze, (run.id, "FZ-1"))
        freeze.bank, freeze.account_id = "DOEL", "DW-20"
        assessment = await session.scalar(select(Assessment))
        for row in [assessment, *await session.scalars(select(CaseStep))]:
            text = json.dumps(row.details).replace("NB-20", "DW-20").replace('"bank": "NEON"', '"bank": "DOEL"')
            row.details = json.loads(text)

    seen = await text_of(neon, f"/bank/cases/{crossing}")
    assert all(shown in seen for shown in ("WRITER_BANK", "Son Name", "Son story", "We got your report"))
    hidden = ("Victim", "BC-1", "DW-20", "DW-30", "FZ-", "THEFT:", "80000", "50000", "Closing letter", "Claim", "RECOVERED")
    assert [text for text in hidden if text in seen] == []
    for_bcb = (await bcb.get(f"/bank/cases/{crossing}")).json()
    assert "Son story" not in json.dumps(for_bcb) and for_bcb["hidden_messages"] == 1


async def test_the_admin_sees_the_record_without_the_customers_name(admin, crossing):
    seen = await text_of(admin, f"/admin/cases/{crossing}")
    assert all(shown in seen for shown in ("Victim story", "NEON account habit", "DOEL account habit", "Full report"))
    assert "Victim Name" not in seen + await text_of(admin, "/admin/cases")


# Notices and documents


async def test_a_bank_writes_replaces_and_removes_only_its_own_notices(bcb, neon):
    created = (await neon.post("/bank/notices", json={"title": "Hours", "text": "We close at 2 PM."})).json()
    change = {"title": "Hours", "text": "We close at 5 PM."}
    assert (await bcb.get("/bank/notices")).json() == []
    assert (await bcb.put(f"/bank/notices/{created['id']}", json=change)).status_code == 404
    assert (await bcb.delete(f"/bank/notices/{created['id']}")).status_code == 404

    changed = (await neon.put(f"/bank/notices/{created['id']}", json=change)).json()
    assert [n["text"] for n in (await neon.get("/bank/notices")).json()] == ["We close at 5 PM."]
    assert (await neon.delete(f"/bank/notices/{changed['id']}")).status_code == 200
    assert (await neon.get("/bank/notices")).json() == []
    assert (await neon.delete(f"/bank/notices/{changed['id']}")).status_code == 404


async def test_a_bank_reads_its_own_documents_and_those_of_the_city(neon, sessions):
    day = ago(days=100).date()
    async with sessions.begin() as session:
        for key, issuer in (("NB-M1", "NEON"), ("BC-M1", "BCB"), ("CN-01", "CITY")):
            session.add(
                Document(
                    id=key, issuer=issuer, title=key, issued=day, effective=day, replaces=None, text="", pdf=b"%PDF-1",
                    content_hash="h",
                )
            )  # fmt: skip
            await session.flush()
            session.add(Rule(document_id=key, content_hash="h", extractor="e", rules=EMPTY, flags=[]))

    assert {d["id"] for d in (await neon.get("/bank/documents")).json()} == {"NB-M1", "CN-01"}
    assert (await neon.get("/bank/documents/NB-M1/file")).content == b"%PDF-1"
    assert (await neon.get("/bank/documents/BC-M1/file")).status_code == 404


# The admin panel


async def test_failures_and_costs_come_from_the_records(admin, crossing, sessions):
    from app.models import Action

    async with sessions.begin() as session:
        run_pk = await session.scalar(select(Case.run_pk))
        for key, account, result, attempts in (
            ("1", "NB-20", {"status": "REJECTED", "reason": "WRONG_CHANNEL"}, 1),
            ("2", "NB-20", {"status": "ACCEPTED"}, 2),
            ("3", "DW-30", {"status": "REJECTED", "reason": "OVER_LIMIT"}, 1),
        ):
            session.add(
                Action(
                    run_pk=run_pk, case_id="K-1", type="REQUEST_FREEZE", request={"account_id": account},
                    idempotency_key=key, status="FINISHED", attempts=attempts, result=result,
                )
            )  # fmt: skip
            await session.flush()
        for subject, cost in ((f"run#{run_pk}/K-1", "0.002"), (f"run#{run_pk}/MSG-1", "0.001"), ("NB-M1", "0.5")):
            session.add(LlmCall(purpose="LETTER", subject=subject, model="m", cost_usd=Decimal(cost)))
        (await session.get_one(Case, crossing)).llm_cost_usd = None  # still open: counted from the calls

    failures = {(f["kind"], f["bank"], f["is_solved"]) for f in (await admin.get("/admin/failures")).json()}
    assert failures == {("REJECTED", "NEON", True), ("BANK DOWN", "NEON", True), ("REJECTED", "DOEL", False)}
    costs = (await admin.get("/admin/costs")).json()
    assert (float(costs["total_usd"]), float(costs["cases"][0]["cost_usd"])) == (0.503, 0.003)
    activity = (await admin.get("/admin/activity")).json()
    assert activity["cases"] == 1
    assert "Asked Neon Bank to freeze 50,000 Tk in NB-20" in [step["text"] for step in activity["feed"]]
    banks = {bank["id"]: bank for bank in (await admin.get("/admin/banks")).json()}
    assert (banks["NEON"]["frozen"], banks["BCB"]["messages"], banks["SKY"]["access"]) == (50_000, 1, None)


async def test_removed_notices_stay_in_the_records(neon, sessions):
    created = (await neon.post("/bank/notices", json={"title": "Hours", "text": "We close at 2 PM."})).json()
    await neon.delete(f"/bank/notices/{created['id']}")
    async with sessions() as session:
        assert (await session.scalar(select(Notice))).removed_at is not None
