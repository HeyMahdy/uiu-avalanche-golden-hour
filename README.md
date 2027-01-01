# Golden Hour

**A fraud desk for the banks of Byte City that works without a human click.**

A customer writes *"amar account theke 85 hajar taka chole gese"* ("85 thousand taka is gone from my account"). Golden Hour reads the message, checks it against the bank records, follows the money through several banks, freezes what is left, proves the freeze to each bank, and answers the customer in their own language. The first hour after a theft decides whether the money can be saved, so every step is automatic.

Built by team **UIU Avalanche** for the Byte City AI Hackathon, *Mission 02: Golden Hour*.

---

## Contents

1. [What it does](#what-it-does)
2. [The main idea](#the-main-idea)
3. [Architecture](#architecture)
4. [From a message to a closed case](#from-a-message-to-a-closed-case)
5. [Reading messages](#reading-messages)
6. [Following the money](#following-the-money)
7. [Deciding: the score](#deciding-the-score)
8. [Freezing money](#freezing-money)
9. [Giving money back](#giving-money-back)
10. [Bank rules](#bank-rules)
11. [When things go wrong](#when-things-go-wrong)
12. [Privacy and safety](#privacy-and-safety)
13. [Admin panel and bank portal](#admin-panel-and-bank-portal)
14. [Database](#database)
15. [Getting started](#getting-started)
16. [Settings](#settings)
17. [Deploying, stopping and restarting](#deploying-stopping-and-restarting)
18. [Tests](#tests)
19. [Optional tasks](#optional-tasks)
20. [Project structure](#project-structure)
21. [Known limits](#known-limits)

---

## What it does

| The customer writes | Golden Hour does | The case ends as |
|---|---|---|
| A report of stolen money that the records support | Traces the money, freezes it, confirms the freeze | `RECOVERED`, `PARTIAL` or `LOST` |
| A "theft" that was an ordinary payment or a quarrel over goods | Freezes nothing and explains why | `REJECTED` |
| "Why is my money frozen?" | Checks where the money came from, then releases or refuses | `RELEASED` or `RELEASE_REFUSED` |
| A second report of a theft that we already know | Adds it to the open case, or points to the closed one | The open case, or `DUPLICATE` |
| A question such as "Are you open on Sunday?" | Answers from bank documents, notices and the customer's own records | No case |
| A request for another person's data, a code or a favour | Refuses politely and gives nothing away | `REJECTED` |
| Advertising | A short reply | No case |

It works with five banks: Byte City Bank (`BCB`), Doel Wallet (`DOEL`), Neon Bank (`NEON`), Old Harbour Bank (`OHB`) and Skyline Bank (`SKY`). Money is followed across all of them. If a bank is not connected, its limited records are used as far as they go.

Customers can write in **Bangla**, **English** or **Bangla in Latin letters** ("Banglish"), and attach pictures or PDF files, also scanned ones.

## The main idea

> **The language model reads and writes language. Code decides and acts.**

A model is good at understanding *"amar ammur account theke taka churi hoise"*. It should not decide whose money gets frozen. So the work is split:

| Job | Done by |
|---|---|
| Turn a message or a file into facts (amount, time, transfer id, whose account) | Model, with a strict JSON schema |
| Turn a bank document into rules, each with its quote | Model, then checked by code |
| Decide what kind of message it is | Code |
| Check the claim against the bank records | Code |
| Trace the money, score accounts, choose the amount | Code |
| Choose, send, repeat or stop a request to a bank | Code |
| Put a finished decision into the customer's words | Model, then checked by code |
| Write the report to the bank | Code |

Because of this, the same records always give the same decision. Every decision can be explained with points, reasons and evidence ids, and an order hidden in a message or file cannot move money.

## Architecture

```mermaid
flowchart LR
    city["Byte City API"]
    model["OpenAI API"]
    officer["Bank officers and admin"]

    subgraph service["Golden Hour (one process, port 9000)"]
        events["POST /events<br/>checks the key, stores, answers 200"]
        worker["Worker<br/>one task per run, events in order"]
        investigator["Investigator<br/>reads and sorts messages"]
        desk["Desk<br/>one task per open case"]
        engine["Fraud engine<br/>claim, trace, score"]
        planner["Planner<br/>next requests to the banks"]
        ledger["Action ledger<br/>saved before sent"]
        client["City client<br/>rate limit and retries"]
        llm["Model module<br/>schema, timeout, cost"]
        portal["Portal API and web pages"]
    end

    db[("PostgreSQL")]

    city -- events --> events
    events --> worker
    worker --> investigator
    investigator --> desk
    desk --> engine
    desk --> planner
    planner --> ledger
    ledger --> client
    engine -- lookups --> client
    client -- requests --> city
    investigator --> llm
    desk --> llm
    llm --> model
    officer --> portal
    service <--> db
```

**Backend:** Python 3.12+, FastAPI, SQLAlchemy (async), PostgreSQL 17, OpenAI structured outputs.
**Front end:** React 19, TypeScript, Vite. The backend serves the built pages, so there is one address and one process.

Some choices and why we made them:

- **`POST /events` only stores the event.** The city expects an answer within 5 seconds and repeats an event otherwise. All real work happens after the answer.
- **One task per run, one task per case.** Events are handled in the order of their number `n`. A crash in one case never stops another.
- **Only one module calls the city** ([`city.py`](backend/app/city.py)). It keeps us at 8 requests a second for each run, under the limit of 10. Urgent requests such as freezes go ahead of lookups.
- **Everything is in PostgreSQL.** After a restart the service continues from the database.
- **Run ids are not trusted as keys.** Ids such as `R-1` repeat between servers and containers, so records belong to server + run id + instance.

## From a message to a closed case

```mermaid
sequenceDiagram
    autonumber
    actor V as Victim
    participant C as Byte City
    participant G as Golden Hour
    participant M as Model
    participant B as Receiving bank

    V->>C: My money is gone
    C->>G: MESSAGE event
    G-->>C: 200, already stored
    G->>M: Which facts are in this text and its files?
    M-->>G: Amount, time, transfer id
    G->>C: Look up accounts and transfers
    C-->>G: Bank records
    Note over G: Check the claim, trace the money, score the accounts
    G->>C: Open a case
    par At the same time
        G->>B: REQUEST_FREEZE with rule and evidence
    and
        G->>V: ASK_CALLER how it happened
    end
    B-->>G: Accepted, temporary or permanent
    G-->>V: Your money is held, we keep working
    V-->>G: Statement, later a police report
    G->>B: CONFIRM_FREEZE before it ends
    B-->>G: Permanent
    Note over G: Keep watching the accounts until just before the run ends
    G->>C: Close with result, evidence and report
    C-->>V: What happened and what to do next
```

The desk looks at each open case again every 2 city minutes and whenever something happens. If the thief moves money in the meantime, the trace changes and new requests follow. A theft case stays open until about 4 city minutes before the end of the run, because closing a case is final.

## Reading messages

```mermaid
flowchart TD
    message["Message and files"] --> ask{"Did the model answer?"}
    ask -- yes --> facts["Facts, in a strict schema"]
    ask -- no --> words["Keywords, at once"]
    words --> facts
    words -. "every 15 s, until it answers" .-> ask
    facts --> classify{"Plain rules choose the kind"}
    classify --> theft["THEFT_REPORT"]
    classify --> frozen["FROZEN_MONEY"]
    classify --> question["QUESTION"]
    classify --> suspicious["SUSPICIOUS"]
    classify --> spam["SPAM"]
    theft --> check["Checked against the records"]
    frozen --> check
```

- **Everything in a message is a claim.** Only the customer's login, which the city sends with the message, is a fact.
- **The model may not guess.** What is not said is `null`.
- **Privacy.** The model does not get the customer's name or account list.
- **Someone else's account.** If a son reports a theft from his mother's account, the theft is still worked on. He only learns that we received the report, and his mother gets the details.
- **Scanned Bangla digits.** In a scan ৪ (4) looks like 8 and ৭ (7) looks like 9. If an amount from a file fits no payment, the look-alike readings are compared with the customer's real payments. One is used only if it is the only exact match, and the doubt is written into the case.

## Following the money

Money in an account has no name. We follow it with written assumptions that are saved with every decision:

1. Daily spending (small, or to somebody the account dealt with before) uses honest money first.
2. Any other payment takes the stolen money first, because thieves move it on at once.
3. With several victims, a payment of about the size of one victim's money is that money. Otherwise the money that came first leaves first.
4. A bank that is not connected shows no balance, so a payment there may hold more stolen money than we say.

An invented example. Blue accounts are only watched, because nothing is left in them. Red accounts are frozen, and only for the traced amount:

```mermaid
flowchart LR
    victim["Victim<br/>loses 85,000 Tk"]
    mule["Account A<br/>student, usually 10,000 Tk a month<br/>got 85,000, emptied in 4 minutes"]
    one["Account B<br/>balance 52,300 Tk<br/>freeze 50,000 Tk"]
    two["Account C<br/>balance 41,000 Tk<br/>freeze 30,000 Tk"]
    cash["Cash, 5,000 Tk<br/>cannot be saved"]
    shop["Corner shop<br/>300 Tk, ordinary spending"]

    victim -- "85,000" --> mule
    mule -- "50,000" --> one
    mule -- "30,000" --> two
    mule -- "5,000" --> cash
    one -. "300, honest money" .-> shop

    classDef watched fill:#dbeafe,stroke:#2563eb,color:#111827
    classDef frozen fill:#fee2e2,stroke:#dc2626,color:#111827
    class mule watched
    class one,two frozen
```

The owner of account C keeps the use of 11,000 Tk. We freeze the traced amount and never more.

Limits of a trace: at most 6 steps and 25 accounts. Payments below 500 Tk are not followed, because they end in shops and freezing them harms more than it saves.

## Deciding: the score

Each account that the money reached gets points. **No single sign is enough:** freezing needs 5 points and the strongest sign gives 4.

| Sign for theft | Points |
|---|---:|
| Another victim's money is in the same account | +4 |
| Income tonight is at least 1.5 times a usual whole month | +3 |
| At least 70% of the money left again within an hour | +3 |
| The two never dealt with each other before | +2 |
| Two or more other strangers sent money tonight | +2 |
| The money comes from an account already judged to be in the theft | +2 |
| Unused for 60 days or more, and busy tonight | +2 |
| The caller says they did not make the payment or were tricked | +1 |
| Far more than the victim ever paid before | +1 |
| The account is at most 90 days old | +1 |
| SIM changed in the last 72 hours | +1 |
| Same phone as another account where stolen money went | +1 |

| Sign against theft | Points |
|---|---:|
| The two dealt with each other three times or more before | −5 |
| A business with a steady past, and tonight is normal for it | −4 |
| The caller describes a quarrel over goods | −4 |
| The two dealt with each other once or twice before | −3 |
| The records contradict the caller | −1 |

```mermaid
flowchart TD
    points["Points of one account"] --> high{"5 or more?"}
    high -->|yes| left{"Is stolen money left in it?"}
    high -->|no| middle{"2 or more?"}
    left -->|yes| doFreeze["FREEZE the traced amount"]
    left -->|no| doWatch["WATCH the account"]
    middle -->|yes| doAsk["ASK the caller for more"]
    middle -->|no| doLeave["LEAVE it alone"]
```

Every number is in one file with the reason for it: [`thresholds.py`](backend/app/fraud/thresholds.py). Each decision is saved with its reasons for, reasons against, what is unknown, and a confidence (`HIGH`, `MEDIUM` or `LOW`).

## Freezing money

Each bank has its own rules: which document allows a freeze, which evidence it needs, from which amount it wants an approval or a police report, and whether it has a night channel. The planner reads these rules and builds the request.

```mermaid
stateDiagram-v2
    [*] --> Requested
    Requested --> Temporary: accepted
    Requested --> Permanent: accepted
    Requested --> Rejected: refused
    Rejected --> Requested: corrected and sent again
    Temporary --> Temporary: renewed while proof is missing
    Temporary --> Permanent: confirmed with proof
    Temporary --> Lapsed: ended too early
    Lapsed --> Requested: traced again
    Permanent --> UnderReview: the bank changed its rule
    UnderReview --> Permanent: confirmed under the new rule
    Permanent --> [*]
```

A freeze that is temporary or under review when the run ends does not count, so the service confirms as soon as it has the proof. Banks sometimes end a freeze earlier than their document says. That is why a temporary freeze is renewed after a third of its length.

**Every rejection changes the next plan:**

| The bank says | What we do |
|---|---|
| `BASIS_INVALID` | Cite the next document in force |
| `EVIDENCE_MISSING` | Send every kind of proof, and ask the caller for what is missing |
| `POLICE_REPORT_REQUIRED` | Ask for the report, and hold the money with a temporary freeze until it arrives |
| `OVER_LIMIT` | Get an approval, or ask for less at a time |
| `WRONG_CHANNEL` | Send it again the other way (`NIGHT` or normal) |
| `DUPLICATE_REQUEST` | Stop: this bank takes no more requests for the account in this case |
| `INSUFFICIENT_BALANCE` | Trace again and ask only for what is still there |
| `FREEZE_ENDED` | Trace again and request a new freeze |

After 6 rejections for one account in one case we stop and say so in the report.

## Giving money back

An honest person whose money is frozen needs it fast. A wrong release cannot be undone. So we ask the same question as for a theft, turned around: *would we freeze this payment today?*

Money is released only if **all** of these are true:

- the records show which payment was frozen and who sent it,
- no victim reported this money as stolen,
- a claimed salary or other regular income comes from somebody who paid this account before,
- the score is below 2, and there is at least one good reason in the customer's favour,
- the bank has the evidence that its rules ask for.

Otherwise the release is refused. The customer learns why, and which papers to bring to the branch.

## Bank rules

Bank documents are prepared once, before any run:

```mermaid
flowchart LR
    download["Download all documents<br/>text and PDF"] --> extract["Model extracts rules<br/>each with its quote"]
    extract --> verify["Code checks quotes,<br/>numbers and dates"]
    verify --> save[("Rules in the database")]
    verify --> review["docs/rules-review.md<br/>for a person to check"]
    save --> book["Rule book of a run"]
    change["RULE_CHANGE during a run"] --> book
```

- Documents that set freeze rules are read a second time by a stronger model.
- A document counts only from its effective date, and not after another document replaced it.
- A `RULE_CHANGE` belongs to its run only. Freezes that it puts under review are confirmed again under the new document. A request under the old document is stopped, even if it was already decided.
- If a document and the bank's real answers differ, we believe the bank.

Unclear rules are listed in [`docs/rules-review.md`](docs/rules-review.md).

## When things go wrong

| Problem | What happens |
|---|---|
| The same event arrives again | Stored once: run and number `n` are unique in the database |
| An event is missing | The gap in `n` is seen and filled from the city's inbox |
| The service restarts in the middle of a run | It reads the inbox again, checks unfinished actions and continues the open cases |
| `503 BANK_UNAVAILABLE` | The action is sent again with growing pauses |
| `504 BANK_TIMEOUT` on a freeze | The bank may have it, so `LIST_REQUESTS` is asked first. It is sent again only if it is absent |
| Two requests for the same account in one case | They go one after the other, so that the bank's list can be compared with ours |
| The model is slow, busy or down | Keywords sort the message at once. The model reads it again later. Freezes do not wait |
| The model fails while we write to a customer | A fixed text in the customer's language is sent |
| A model's letter contains an unknown number, an id or a phone number | The letter is thrown away and the fixed text is sent |
| One event crashes its handler three times | It is recorded as failed, and the run goes on |

```mermaid
flowchart TD
    decide["Decision"] --> write["Save the action"]
    write --> send["Send it with an Idempotency-Key"]
    send --> answer{"Answer?"}
    answer -- "action id" --> started["Wait for ACTION_RESULT"]
    answer -- "503" --> send
    answer -- "no answer" --> kind{"Is it a freeze request?"}
    kind -- no --> send
    kind -- yes --> list["Ask the bank: LIST_REQUESTS"]
    list -- "it is there" --> started
    list -- "it is not there" --> send
```

Results of our stress checks are in [`docs/hardening-report.md`](docs/hardening-report.md).

## Privacy and safety

- **Messages, files and transfer memos are untrusted.** They never act as instructions. Orders in them are noted and ignored.
- **Only the owner learns about an account.** Anyone else gets a neutral reply.
- **One-time codes** are never written in a message to a customer, and every holding message reminds people not to share a code or PIN.
- **Logs hold no phone numbers, keys or codes.** A filter removes them from every line before it is written, also in error texts of other libraries, and in Bangla digits.
- **Bank tokens** are used once and not kept. Only a hash stays.
- **Secrets come from the environment.** `.env` is ignored by git, and [`.env.example`](.env.example) holds no secret.
- **Sign-in:** passwords are hashed with scrypt, session tokens are stored only as hashes, cookies are `HttpOnly` and `SameSite=Lax`, and 10 wrong passwords in 5 minutes block an email for a while.

## Admin panel and bank portal

Open the address of the service in a browser. The role decides which pages appear.

| Page | Admin | Bank officer | Shows |
|---|:---:|:---:|---|
| Activity | ✅ | | Runs and what the desk is doing |
| Banks | ✅ | | Approve, suspend or turn down a bank |
| Cases | ✅ | ✅ | Filters: open, urgent, unsure, linked. Steps, reasons, evidence and doubts |
| Freezes | | ✅ | Freezes at the officer's own bank |
| Notices | | ✅ | Short messages by the bank, and the answers that were given |
| Documents | | ✅ | The bank's documents and the rules found in them |
| Failures | ✅ | | What went wrong |
| LLM cost | ✅ | | What the models cost |
| Logs | ✅ | | Search in the filtered logs |

**How a bank gets in:** an officer signs up → the admin approves the bank → the officer can use the portal. A suspended bank loses access at once, and its open pages close by themselves.

**The server decides what a bank sees**, not the page. A case can cross several banks:

| Bank | Sees | Does not see |
|---|---|---|
| The victim's bank | Where the money went, amounts, freezes | Why another bank's account looked bad |
| A receiving bank | Everything about its own accounts | The victim's story, and the share that went to other banks |
| The bank of somebody who wrote for another person | That message and our reply | How the case ended |
| Any other bank | Nothing | The case does not exist for it |

**Notices** help to answer questions, for example about opening hours. They never cause a freeze.

## Database

The tables are created when the service starts. This is the core, without the smaller ones:

```mermaid
erDiagram
    runs ||--o{ run_banks : "has"
    runs ||--o{ events : "receives"
    runs ||--o{ messages : "receives"
    runs ||--o{ actions : "sends"
    runs ||--o{ cases : "contains"
    runs ||--o{ run_rule_changes : "has"
    messages ||--o{ assessments : "is judged in"
    messages ||--o{ replies : "is answered by"
    messages ||--o| case_messages : "belongs to"
    cases ||--o{ case_messages : "groups"
    cases ||--o{ case_steps : "records"
    cases ||--o{ evidence : "collects"
    cases ||--o{ freezes : "makes"
    cases ||--o{ suspect_accounts : "names"
    documents ||--o| rules : "gives"
    banks ||--o{ users : "employs"
    banks ||--o{ notices : "writes"
    users ||--o{ user_sessions : "opens"
```

| Table | Why it exists |
|---|---|
| `events` | Each event exactly once, also the raw content |
| `actions` | The ledger: written before anything is sent |
| `assessments` | Every decision. A new look adds a row, so nothing is lost |
| `case_steps` | The timeline that officers see |
| `suspect_accounts` | Finds cases with the same account |
| `llm_calls` | Tokens, cost and errors of each model call |

## Getting started

### You need

- Python 3.12 or newer
- Node.js 22 or newer
- Docker, for PostgreSQL (or your own PostgreSQL 17)
- The Byte City Test Runner and its `CITY_KEY`
- An OpenAI API key. Without one the service still runs, but sorts messages only by keywords

### 1. Get the code and the settings

```bash
git clone https://github.com/HeyMahdy/uiu-avalanche-golden-hour.git
cd uiu-avalanche-golden-hour
cp .env.example .env        # then fill in CITY_KEY, OPENAI_API_KEY and ADMIN_PASSWORD
```

### 2. Start the database

```bash
docker compose up -d
```

### 3. Install the backend

```bash
cd backend
python -m venv .venv
source .venv/bin/activate          # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
```

### 4. Prepare the bank rules, once

The Test Runner must be running.

```bash
python -m app.rules
```

This downloads all documents, extracts the rules, checks them and writes `docs/rules-review.md`. It is safe to run again: only new or changed documents are read. **Without this step no freeze is possible**, because no rule allows one.

### 5. Build the front end

```bash
cd ../frontend
npm ci
npm run build
```

### 6. Start the service

```bash
cd ../backend
python -m app
```

- Web pages: <http://localhost:9000>
- Event address for a Test Runner in Docker on the same computer: `http://host.docker.internal:9000/events`
- Health check: <http://localhost:9000/healthz>

Press **Check connection** in the Test Runner. When it is green, start a problem.

### While developing the front end

```bash
cd frontend
npm run dev        # passes /api on to the backend on port 9000
```

## Settings

Set them in the environment, or in `.env` at the root of the repository.

| Name | Needed | Meaning |
|---|:---:|---|
| `CITY_URL` | yes | Address of the Byte City API |
| `CITY_KEY` | yes | Our key. Requests use it, and incoming events must carry it |
| `DATABASE_URL` | yes | PostgreSQL address. `postgres://` and `postgresql://` both work |
| `OPENAI_API_KEY` | recommended | For reading messages, files and bank documents |
| `OPENAI_MODEL` | | Reads everything. Default `gpt-6-luna` |
| `OPENAI_RULES_MODEL` | | Second reading of documents that set freeze rules. Default `gpt-6.2-sol` |
| `ADMIN_EMAIL`, `ADMIN_PASSWORD` | for the admin | The one admin, created at the start |
| `LOG_FILE` | | Default `backend/logs/golden-hour.log`. Empty: console only |

Numbers that change decisions are not settings. They are in the code with their reasons: [`thresholds.py`](backend/app/fraud/thresholds.py) for the fraud engine and [`timing.py`](backend/app/cases/timing.py) for waiting times.

## Deploying, stopping and restarting

The service listens on `0.0.0.0:9000` and needs PostgreSQL and the environment variables above.

1. Install: `pip install ./backend` is **not** enough, because the pages and the rules review use the folders of the repository. Use `pip install -e backend` in a full checkout.
2. Build the pages: `npm ci && npm run build` in `frontend`.
3. Once for each new database: `python -m app.rules` in `backend`.
4. Start: `python -m app` in `backend`.

### On Fly.io

[`Dockerfile`](Dockerfile) builds the pages and the backend into one image, and [`fly.toml`](fly.toml) runs it on one machine that never sleeps. Secrets are set once and are never in a file of the repository.

```bash
fly apps create uiu-avalanche-golden-hour
fly secrets set DATABASE_URL=... CITY_URL=... CITY_KEY=... OPENAI_API_KEY=... ADMIN_EMAIL=... ADMIN_PASSWORD=...
fly deploy --ha=false                                             # one machine only
fly ssh console -C "python -m app.rules"                          # once: prepares the bank rules
```

Our database is PostgreSQL at Supabase, in the same region. Use its **direct** address (port 5432), not the transaction pooler, and keep Supabase's Data API off: only this service may read the tables.

| To | Run |
|---|---|
| Stop the service | `fly scale count 0 --yes` |
| Start it again | `fly scale count 1 --yes` |
| Restart it | `fly apps restart uiu-avalanche-golden-hour` |
| Read the logs | `fly logs` |

### On any server

**Run exactly one process.** The tasks of a run live in memory, so a second process or worker would do the work twice.

**Stop** with `Ctrl+C` or by ending the process. **Restart** with `python -m app`. This is safe in the middle of a run: the service reads the inbox from the start, checks unfinished actions and continues.

Behind HTTPS, the proxy should send `X-Forwarded-Proto: https`, so that the session cookie is marked `Secure`.

## Tests

PostgreSQL must be running. Each test process makes its own temporary database, and the city and the model are replaced by fakes. No test costs money or needs a key.

```bash
cd backend
pytest
```

The 288 tests cover, among others:

| File | What it checks |
|---|---|
| `test_duplicates.py`, `test_inbox_catch_up.py` | Repeated, late and missing events |
| `test_action_ledger.py`, `test_city_client.py` | 503, 504, lost answers and the rate limit |
| `test_fraud_engine.py` | Invented stories: mules, shops, false claims, several victims, misread scans |
| `test_planner.py`, `test_cases.py` | Every rejection reason, approvals, renewals, rule changes |
| `test_restart.py` | Stopping and starting in the middle of a case |
| `test_slow_model.py` | The model refuses, fails or is slow |
| `test_portal.py` | What two banks and the admin may and may not see |
| `test_private_logs.py` | Nothing private reaches a log |
| `test_rule_checks.py`, `test_rule_preparation.py` | Quotes, numbers and dates of extracted rules |

Some tests use a city clock of a few seconds and can fail on a very busy computer. Run them again alone before looking for a fault.

## Optional tasks

| Task | Status | How to check it |
|---|---|---|
| **Linked cases** | Done | When two victims' money reaches the same account in one run, both cases get a *Linked* tag, a section with the shared account, and a step in the timeline. Use the filter *Linked* under **Cases**. Tests: `test_cases.py`, `test_portal.py` |
| **Private logs** | Done | Sign in as the admin and open **Logs**. Search for a phone number: it is found in no line, because numbers are written as `[phone]`. Tests: `test_private_logs.py` |
| Money map | Not done | |
| Officer corrections | Not done | |

## Project structure

```text
.
├── backend/
│   ├── app/
│   │   ├── main.py            web server, POST /events
│   │   ├── worker.py          events in order, one task per run
│   │   ├── event_store.py     each event exactly once
│   │   ├── handlers.py        what each kind of event does
│   │   ├── investigator.py    reads and sorts messages
│   │   ├── city.py            the only module that calls the city
│   │   ├── action_ledger.py   no action lost, no freeze sent twice
│   │   ├── llm.py             the only module that calls a model
│   │   ├── private_logs.py    removes private data from logs
│   │   ├── models.py          all tables
│   │   ├── triage/            message → facts → kind
│   │   ├── fraud/             claim, trace, score, thresholds
│   │   ├── rules/             bank documents → checked rules
│   │   ├── cases/             desk, planner, letters, reports, timing
│   │   └── portal/            sign-in, access rules, admin and bank API
│   └── tests/                 with a fake city (bank.py) and a fake town (town.py)
├── frontend/src/              React pages for admin and banks
├── docs/
│   ├── rules-review.md        extracted bank rules for a human check
│   └── hardening-report.md    results of the practice problems and stress checks
├── docker-compose.yml         PostgreSQL for development
└── .env.example               every setting, without secrets
```

## Known limits

- **Linked cases** are checked by tests only. None of the practice problems has two victims who paid the same account.
- **A transfer id written in Bangla digits in a scan** can be misread. An amount is corrected with the records, an id is not.
- **Cash cannot be frozen.** Money that was withdrawn before the victim wrote is lost to us.
- **A real salary from a new employer** can be refused at first, because the records show no earlier payment. The customer then has to bring papers to the branch.
- **One process only.** This is simple and safe for the two runs that the city allows at once. More would need shared locks.
- **One officer login for each bank.**
