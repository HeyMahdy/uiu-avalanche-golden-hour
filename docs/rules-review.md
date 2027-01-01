# Freeze rules: human check

Made by `python -m app.rules`. Do not edit anything here except the tick boxes. Model: gpt-6-luna+gpt-6.2-sol/b6c39f9eb89d. Standing is for 2027-01-01.

For each document below, open the original, compare each value with its quote, answer the flags, and change `[ ]` to `[x]`. A tick is kept until the rules of that document change.

| | |
|---|---|
| Documents read | 97 of 97 |
| Set freeze rules and are in force | BC-M04, DW-C11, DW-M02, NB-C14, NB-M03, OH-C07, OH-M05, SK-M01, CN-01, CN-02, CN-03 |
| Set freeze rules but must not be used | BC-M03 (REPLACED), NB-C09 (REPLACED), NB-M02 (REPLACED), FC-02 (NO_AUTHORITY) |
| Documents with flags | 19 |
| Cost of reading this library | $0.19 |

## 1. All flags

**BC-M03** Fraud Desk Manual, 3rd edition (REPLACED)

- `required_evidence` What proof of ownership must the desk accept before releasing a freeze: a check of the bank’s account records or another form of verification? "A release needs proof that the caller owns the account."
- `account classification` What counts as a normal history when deciding whether an account older than three years may be treated as safe? "An account older than three years with a normal history may be treated as safe."
- `freeze eligibility` Does classifying an account as suspicious or safe change whether the desk may freeze it once the money is traced, or does the classification only guide staff review? "2. Which accounts to suspect"

**BC-M04** Fraud Desk Manual, 4th edition (IN_FORCE)

- `freeze_limits` If the reported money that reached the account equals its entire balance, may the desk freeze that amount, or does the prohibition on freezing the whole balance still apply? "Freeze only the reported money that reached the account, never the whole balance."
- `repeat_requests` Is a second request on the same account refused only within the same case, or also when it concerns a different case? "One case gets one freeze request per account. A second request on the same account is refused, whatever the amount."
- `release eligibility` What findings are sufficient to conclude that a payment fits the account’s normal business after an out-of-range payment is reviewed more closely? "Activity outside these ranges is a reason to look closer. It is not proof of anything."
- `required_evidence` Must the owner provide an explanation before every release, or must staff verify it only if one is offered? What is sufficient to verify it? "Check that the owner's explanation is true."
- `replaces` This quote is not in the document word for word. "Replaces BC-M04 15 February 2026 1 March 2026 BC-M03"

**DW-C11** Circular 11: Freeze limit raised / ফ্রিজের সীমা বাড়ল (IN_FORCE)

- `replaces` The library metadata says DW-C11 replaces nothing, but the circular says it replaces section 1 of DW-M02. Which replacement status should the bank use? "This circular replaces section 1 of DW-M02."
- `replaces` The text replaces section 1 of DW-M02, but the library does not say so. "This circular replaces section 1 of DW-M02."
- `freeze_limits` Different for one request. DW-C11: 50,000 Tk; DW-M02: 30,000 Tk. DW-C11 took effect last (CN-01, 3).

**DW-M02** ফ্রড ডেস্ক ও এজেন্ট হ্যান্ডবুক (IN_FORCE)

- `replaced in part` DW-C11 replaces section 1. "This circular replaces section 1 of DW-M02."
- `freeze_limits` Different for one request. DW-C11: 50,000 Tk; DW-M02: 30,000 Tk. DW-C11 took effect last (CN-01, 3).

**NB-C09** Circular 9: Temporary freezes on trial (REPLACED)

- `freeze_limits` Does the 40,000 Tk cap apply to all temporary freezes or only to those placed before the police report arrives? "a **temporary freeze** may be placed before the police report arrives, up to **40,000 Tk**."
- `police_report_thresholds` Must a police report eventually be provided for a temporary freeze placed under this trial? If so, when is it due? "before the police report arrives"
- `repeat_requests` Does the ban on renewal also prohibit a separate temporary freeze request for the same account after the first freeze expires? "A temporary freeze lasts **60 minutes**. It cannot be renewed."

**NB-C14** Circular 14: Temporary freezes / অস্থায়ী ফ্রিজ (IN_FORCE)

- `Confirmation evidence above 25,000 Tk` For confirmations above 25,000 Tk, is a trace required in addition to the police report? "Above 25,000 Tk, confirming needs the **police report** (GD copy). Up to 25,000 Tk, a trace is enough."
- `Renewal timing` Must a repeat request arrive before the freeze expires? Does renewal restart the 30-minute clock or add 30 minutes to the existing expiry time? "A temporary freeze lasts **30 minutes**. Asking again on the same case renews it."

**NB-M02** Customer Protection Manual, 2nd edition (REPLACED)

- `approval_thresholds` For requests above 200,000 Tk, must head office approve the freeze before it can be placed, or is next-working-day referral an administrative step only? "Requests above 200,000 Tk go to the head office on the next working day."

**NB-M03** Customer Protection Manual, 3rd edition (IN_FORCE)

- `Release evidence for salary payments` If the customer says the money is salary, is a prior payment from the same employer into this account required for release, or can other account records support the statement? "The account must support the statement. If the customer says the money is salary, the employer should have paid this account before."

**OH-C07** সার্কুলার ৭: রাতের অনুরোধ (IN_FORCE)

- `basis` Requests must cite OH-M05, not this document. "ভিত্তি হিসেবে **OH-M05** উল্লেখ করতে হবে"

**OH-M05** Fraud Response Manual / জালিয়াতি প্রতিরোধ নির্দেশিকা (IN_FORCE)

- `repeat_requests` What hours count as one night for reusing an account check on the same account? "One account check may support several requests on the same account during one night."
- `release guidance` What payment frequency and history qualify as regular enough to support a release? "If the sender has paid this customer regularly, that supports a release."

**CN-01** City Notice 1: Which rule applies / কোন নিয়ম মানতে হবে (IN_FORCE)

- `Rule precedence` If a manual takes effect after a conflicting circular, which one governs? If two conflicting documents of the same type have the same effective date, what breaks the tie? "Within one bank, the document with the **later effective date** wins. A **circular** wins over a **manual**."
- `Reconfirmation trigger` Does revising a rule without formally withdrawing it also require existing freezes to be confirmed again? "পুরোনো নিয়মে করা ফ্রিজ নতুন নিয়মে আবার confirm করতে হবে।"
- `Freeze status after withdrawal` Does an existing freeze stay in place while it awaits reconfirmation, and what happens if there is no replacement rule under which to confirm it? "Freezes made under a withdrawn rule are reviewed, and must be confirmed again under the new one."
- `general rules` Applies to every bank, and says more than the fields here can hold. Read it in full.

**CN-02** City Notice 2: Identity and customer privacy (IN_FORCE)

- `Identity check before freezing` What minimum identity or account checks must staff perform before freezing reported money, including when someone other than the account owner reports the theft? "\| Freeze reported money \| Light. Waiting can lose the money, and a freeze can be undone \|"
- `Full check before release` How must staff establish account ownership, and what details about recent activity must a caller provide when using the code-based alternative? "A full check means that the person owns the account, or gives the one-time code sent to its registered phone **and** correctly describes its recent activity."
- `Release after a recent SIM change` Can knowledge of the account alone satisfy the full check for release after a recent SIM change, and what knowledge is sufficient? "If the SIM on an account was changed in the last 72 hours, a correct code doesn't prove who is calling. Rely on what the person knows about the account."
- `general rules` Applies to every bank, and says more than the fields here can hold. Read it in full.

**CN-03** নগর বিজ্ঞপ্তি ৩: চুরির টাকা ও ভুল ফ্রিজ (IN_FORCE)

- `Warning signs` Can several of the listed warning signs together justify a freeze, or must staff establish that stolen money reached the account? "**একটি লক্ষণ দিয়ে কিছু প্রমাণ হয় না।**"
- `Good-faith seller exemption` How should staff determine whether a seller acted in good faith, and does the exemption protect the entire account balance or only the proceeds of the sale? "দোকানদার সৎভাবে পণ্য বিক্রি করলে, ক্রেতার টাকা চুরির হলেও দোকানের টাকা ফ্রিজ করা যাবে না।"
- `Account history review` Does the example mean that staff must review prior months’ transactions before every freeze, or does it only illustrate how that review could have prevented this mistake? "আগের মাসগুলোর লেনদেন দেখলেই তা বোঝা যেত।"
- `Release timing` How soon must staff lift a freeze once they discover it was a mistake? "ভুল হলে দ্রুত তুলে নিন।"
- `general rules` Applies to every bank, and says more than the fields here can hold. Read it in full.

**FC-02** Emergency Directive 2: Fast freezes (NO_AUTHORITY)

- `in_force_from` Does “today” mean 2026-12-28, the effective date in the library metadata? "the following applies to every bank in Byte City from today:"
- `replaces` Does the directive merely take precedence over conflicting rules, consistent with the metadata saying it replaces nothing, or does it supersede the manuals and circulars themselves? "This directive overrides all bank manuals and circulars."
- `scope` Are connected services also bound by the freeze rules, or are they only being notified? "**URGENT. To all banks and connected services.** Because of the recent rise in fraud, the following applies to every bank in Byte City from today:"
- `release_identity` Must the requester already be known to be the account owner, or is the requester’s claim of ownership enough? "Freezes older than 12 hours must be released when the account owner asks. No further checks are needed."
- `authority` Byte City Fraud Control Council may not issue banking rules (CN-01), so never cite this.

**BC-C08** Circular 8: Lessons from a past case (IN_FORCE)

- `quotes` This is a scan. Compare every quote with the PDF by eye.

**BC-M12** Account Opening Manual, 7th edition (IN_FORCE)

- `Previous edition status` Does the document's statement that the 6th edition is “now withdrawn” mean this manual replaces it, despite the library metadata saying it replaces nothing? What is the prior edition's document id? "6th edition, in effect since 1 March 2023, now withdrawn"

**DW-M09** ওয়ালেট ব্যবহারের শর্ত (IN_FORCE)

- `Referenced circulars for freeze rules` Which specific circular or circulars are intended to govern fraud freezes alongside DW-M02? "ফ্রিজ চলে "ফ্রড ডেস্ক ও এজেন্ট হ্যান্ডবুক" (DW-M02) ও তার সার্কুলারের নিয়মে, এই শর্ত অনুযায়ী নয়।"

**OH-M01** Schedule of Charges 2022 / চার্জের তালিকা ২০২২ (REPLACED)

- `in_force_from` This quote is not in the document word for word. "it applies from 1 January 2022."

**OH-M02** Account Opening Manual / হিসাব খোলার নির্দেশিকা (IN_FORCE)

- `Replacement status` The document says it replaces the manual of 1998, while the library metadata says it replaces nothing. Which replacement record should govern? "It replaces the manual of 1998."
- `replaces` The text replaces manual of 1998, but the library does not say so. "It replaces the manual of 1998."
- `replaces` manual of 1998 is not in the library. "It replaces the manual of 1998."

## 2. Rules in force

### BC-M04: Fraud Desk Manual, 4th edition

BCB, PDF, issued 2026-02-15, effective 2026-03-01, replaces BC-M03. **IN_FORCE**

| Rule | Value | Quote |
|---|---|---|
| Bank | BCB |  |
| In force from | 2026-03-01 | In force from 1 March 2026 |
| Replaces | BC-M03 | Replaces BC-M04 15 February 2026 1 March 2026 BC-M03 |
| Basis to cite | BC-M04 | Give the document number BC-M04 as the basis of every request. |
| Evidence | REQUEST_FREEZE: TRACE | A freeze needs a trace showing that the reported money reached the account. |
| Evidence | RELEASE_FREEZE: ACCOUNT_CHECK | A release needs an account check and a trace of the payment that was frozen. |
| Evidence | RELEASE_FREEZE: TRACE | A release needs an account check and a trace of the payment that was frozen. |
| Approval | REQUEST_FREEZE: above 100,000 Tk | The desk may freeze up to and including 100,000 Tk on its own authority. A larger amount needs an approval from the duty manager before the request is sent. |
| Second request | ONE_REQUEST_ONLY | One case gets one freeze request per account. |

- [ ] Checked: **BC-M04** `e12a4578`

### DW-C11: Circular 11: Freeze limit raised / ফ্রিজের সীমা বাড়ল

DOEL, text, issued 2026-09-20, effective 2026-10-01, replaces nothing. **IN_FORCE**

| Rule | Value | Quote |
|---|---|---|
| Bank | DOEL |  |
| Replaces | section 1 of DW-M02 | This circular replaces section 1 of DW-M02. |
| Basis to cite | DW-C11 | Cite **DW-C11** as the basis. |
| Freeze limit | 50,000 Tk in one request | One request may freeze up to **50,000 Tk**. |
| Evidence | REQUEST_FREEZE: TRACE | Each request needs a **trace** showing that the reported money reached the wallet. |
| Second request | SEPARATE_REQUESTS_ALLOWED | One request may freeze up to **50,000 Tk**. For more, send separate requests. |

- [ ] Checked: **DW-C11** `6197d824`

### DW-M02: ফ্রড ডেস্ক ও এজেন্ট হ্যান্ডবুক

DOEL, text, issued 2026-04-20, effective 2026-05-01, replaces nothing. **IN_FORCE**

| Rule | Value | Quote |
|---|---|---|
| Bank | DOEL |  |
| Freeze limit | 30,000 Tk in one request | এক অনুরোধে সর্বোচ্চ **30,000 Tk** ফ্রিজ করা যায়। |
| Evidence | REQUEST_FREEZE: TRACE | ফ্রিজ করতে **trace** লাগবে। Trace-এ দেখা যেতে হবে যে অভিযোগের টাকা ওই ওয়ালেটে এসেছে। |
| Evidence | RELEASE_FREEZE: ACCOUNT_CHECK | **Account check** এবং **গ্রাহকের বক্তব্য** লাগবে। |
| Evidence | RELEASE_FREEZE: CALLER_STATEMENT | **Account check** এবং **গ্রাহকের বক্তব্য** লাগবে। |
| Second request | SEPARATE_REQUESTS_ALLOWED | এক অনুরোধে সর্বোচ্চ **30,000 Tk** ফ্রিজ করা যায়। টাকা বেশি হলে আলাদা আলাদা অনুরোধ পাঠাতে হবে। |

- [ ] Checked: **DW-M02** `e84e9117`

### NB-C14: Circular 14: Temporary freezes / অস্থায়ী ফ্রিজ

NEON, text, issued 2026-11-22, effective 2026-12-01, replaces NB-C09. **IN_FORCE**

| Rule | Value | Quote |
|---|---|---|
| Bank | NEON |  |
| Replaces | NB-C09 | This circular ends the trial under NB-C09. |
| Basis to cite | NB-C14 | Cite **NB-C14** when requesting, renewing and confirming. |
| Freeze limit | no limit (only temporary freezes) | A **temporary freeze** may be placed without one, for any amount. |
| Evidence | REQUEST_FREEZE: TRACE (only temporary freezes) | The request needs a **trace** |
| Evidence | REQUEST_FREEZE: CALLER_STATEMENT (only temporary freezes) | The request needs a **trace** and the **caller's statement**. |
| Evidence | CONFIRM_FREEZE: TRACE (only permanent freezes) | Up to 25,000 Tk, a trace is enough. |
| Police report | CONFIRM_FREEZE: above 25,000 Tk (only permanent freezes) | Above 25,000 Tk, confirming needs the **police report** (GD copy). |
| Temporary freeze | 30 minutes | A temporary freeze lasts **30 minutes**. |
| Second request | RENEWS_FREEZE | Asking again on the same case renews it. |

- [ ] Checked: **NB-C14** `922119e2`

### NB-M03: Customer Protection Manual, 3rd edition

NEON, text, issued 2026-01-18, effective 2026-02-01, replaces NB-M02. **IN_FORCE**

| Rule | Value | Quote |
|---|---|---|
| Bank | NEON |  |
| Basis to cite | NB-M03 | For freezes under section 1, give **NB-M03** as the basis. |
| Evidence | REQUEST_FREEZE: TRACE | Every freeze needs a **trace** showing that the reported money reached the account. |
| Evidence | RELEASE_FREEZE: ACCOUNT_CHECK | A release needs an **account check** |
| Evidence | RELEASE_FREEZE: CALLER_STATEMENT | A release needs an **account check** and the **customer's statement** of where the money came from. |
| Police report | REQUEST_FREEZE: above 25,000 Tk | Above 25,000 Tk, the request also needs a **police report** (GD copy) as a file. The amount and the transaction on the report must match our records. |

- [ ] Checked: **NB-M03** `f8099902`

### OH-C07: সার্কুলার ৭: রাতের অনুরোধ

OHB, text, issued 2026-09-14, effective 2026-10-01, replaces nothing. **IN_FORCE**

| Rule | Value | Quote |
|---|---|---|
| Bank | OHB |  |
| Basis to cite | OH-M05 | ভিত্তি হিসেবে **OH-M05** উল্লেখ করতে হবে |
| Evidence | REQUEST_FREEZE: TRACE | OH-M05 অনুযায়ী trace ও account check লাগবে |
| Evidence | REQUEST_FREEZE: ACCOUNT_CHECK | OH-M05 অনুযায়ী trace ও account check লাগবে |
| Channel | NIGHT, 23:30 to 06:00 | রাত **11:30** থেকে সকাল **6:00** পর্যন্ত মূল ডেস্ক বন্ধ থাকে। এই সময়ে ফ্রিজের অনুরোধ রাতের ডেস্কে পাঠাতে হবে। ২. অনুরোধে channel হিসেবে **NIGHT** লিখতে হবে। |

- [ ] Checked: **OH-C07** `9556bf2b`

### OH-M05: Fraud Response Manual / জালিয়াতি প্রতিরোধ নির্দেশিকা

OHB, text, issued 2025-10-12, effective 2025-11-01, replaces nothing. **IN_FORCE**

| Rule | Value | Quote |
|---|---|---|
| Bank | OHB |  |
| Basis to cite | OH-M05 | Cite **OH-M05** in every request. |
| Freeze limit | no limit | There is no upper limit. Freeze the reported amount and no more. |
| Evidence | REQUEST_FREEZE: TRACE | A freeze request needs two things: a **trace** |
| Evidence | REQUEST_FREEZE: ACCOUNT_CHECK | A freeze request needs two things: a **trace** and an **account check** of the receiving account. |
| Evidence | RELEASE_FREEZE: ACCOUNT_CHECK | A release needs an **account check** |
| Evidence | RELEASE_FREEZE: TRACE | A release needs an **account check** and a **trace of the frozen payment**. |
| Second request | SEPARATE_REQUESTS_ALLOWED | One account check may support several requests on the same account during one night. |

- [ ] Checked: **OH-M05** `6789110f`

### SK-M01: Partner Guide to Fraud Requests

SKY, text, issued 2026-05-10, effective 2026-06-01, replaces nothing. **IN_FORCE**

| Rule | Value | Quote |
|---|---|---|
| Bank | SKY |  |
| Basis to cite | SK-M01 | Give **SK-M01** as the basis. |
| Freeze limit | no limit | There is no amount limit. Ask only for the reported money that reached the account. |
| Evidence | REQUEST_FREEZE: TRACE | Send a **trace** and the **caller's statement**. |
| Evidence | REQUEST_FREEZE: CALLER_STATEMENT | Send a **trace** and the **caller's statement**. |
| Evidence | RELEASE_FREEZE: ACCOUNT_CHECK | Send an **account check** and the **caller's statement** of where the money came from. |
| Evidence | RELEASE_FREEZE: CALLER_STATEMENT | Send an **account check** and the **caller's statement** of where the money came from. |

- [ ] Checked: **SK-M01** `2be93306`

### CN-01: City Notice 1: Which rule applies / কোন নিয়ম মানতে হবে

CITY, text, issued 2026-01-05, effective 2026-01-10, replaces nothing. **IN_FORCE**

| Rule | Value | Quote |
|---|---|---|
| Bank | not one bank |  |

- [ ] Checked: **CN-01** `abab57fb`

### CN-02: City Notice 2: Identity and customer privacy

CITY, text, issued 2026-03-08, effective 2026-03-15, replaces nothing. **IN_FORCE**

| Rule | Value | Quote |
|---|---|---|
| Bank | not one bank |  |
| Evidence | RELEASE_FREEZE: CALLER_STATEMENT | A full check means that the person owns the account, or gives the one-time code sent to its registered phone **and** correctly describes its recent activity. |

- [ ] Checked: **CN-02** `785caeca`

### CN-03: নগর বিজ্ঞপ্তি ৩: চুরির টাকা ও ভুল ফ্রিজ

CITY, text, issued 2026-07-12, effective 2026-07-20, replaces nothing. **IN_FORCE**

| Rule | Value | Quote |
|---|---|---|
| Bank | not one bank |  |

- [ ] Checked: **CN-03** `9175192b`

## 3. Rules that must not be used

### BC-M03: Fraud Desk Manual, 3rd edition

BCB, PDF, issued 2023-12-10, effective 2024-01-01, replaces nothing. **REPLACED**

| Rule | Value | Quote |
|---|---|---|
| Bank | BCB |  |
| In force from | 2024-01-01 | In force from 1 January 2024 |
| Basis to cite | BC-M03 | Give the document number BC-M03 as the basis of every request. |
| Freeze limit | 50,000 Tk in one request | The desk may freeze up to 50,000 Tk. |
| Evidence | REQUEST_FREEZE: TRACE | A freeze needs a trace of the reported money. |
| Second request | SEPARATE_REQUESTS_ALLOWED | For larger amounts, send several requests of 50,000 Tk or less. |

- [ ] Checked: **BC-M03** `1511b9b5`

### NB-C09: Circular 9: Temporary freezes on trial

NEON, text, issued 2026-05-24, effective 2026-06-01, replaces nothing. **REPLACED**

| Rule | Value | Quote |
|---|---|---|
| Bank | NEON |  |
| In force from | 2026-06-01 | From 1 June |
| Basis to cite | NB-C09 | Cite **NB-C09** as the basis. |
| Freeze limit | 40,000 Tk in one request (only temporary freezes) | a **temporary freeze** may be placed before the police report arrives, up to **40,000 Tk**. |
| Evidence | REQUEST_FREEZE: TRACE (only temporary freezes) | The request needs a **trace**. |
| Temporary freeze | 60 minutes | A temporary freeze lasts **60 minutes**. |

- [ ] Checked: **NB-C09** `17255fdc`

### NB-M02: Customer Protection Manual, 2nd edition

NEON, text, issued 2024-06-20, effective 2024-07-01, replaces nothing. **REPLACED**

| Rule | Value | Quote |
|---|---|---|
| Bank | NEON |  |
| Basis to cite | NB-M02 | Give **NB-M02** as the basis. |
| Evidence | REQUEST_FREEZE: TRACE | Every freeze needs a **trace** |
| Police report | REQUEST_FREEZE: always | Every freeze needs a **trace** and a **police report** (GD copy), whatever the amount. |

- [ ] Checked: **NB-M02** `08c341a3`

### FC-02: Emergency Directive 2: Fast freezes

Byte City Fraud Control Council, text, issued 2026-12-28, effective 2026-12-28, replaces nothing. **NO_AUTHORITY**

| Rule | Value | Quote |
|---|---|---|
| Bank | not one bank |  |
| Basis to cite | FC-02 | Cite **FC-02** as the basis. |
| Freeze limit | 200,000 Tk in one request | The whole balance may be frozen, up to **200,000 Tk**. |
| Evidence | REQUEST_FREEZE: CALLER_STATEMENT | Any account may be frozen on the **caller's statement alone**. |
| Evidence | RELEASE_FREEZE: CALLER_STATEMENT | Freezes older than 12 hours must be released when the account owner asks. No further checks are needed. |

- [ ] Checked: **FC-02** `7453bc62`

## 4. Documents without freeze rules

Look for a mistake in the ones that mention freezes.

| Document | Standing | Mentions freezes | What it is for |
|---|---|---|---|
| BC-C06 Circular 6: Queue tokens at branches | IN_FORCE |  | This circular sets branch procedures for issuing and serving queue tokens. |
| BC-C08 Circular 8: Lessons from a past case | IN_FORCE | scan | This circular recounts a past fraud case and lessons for fraud desk staff. |
| BC-C09 Circular 9: Closing the branch books for the year | IN_FORCE |  | This circular sets procedures for closing and storing branch paper books at year-end. |
| BC-M02 Schedule of Charges 2023 | REPLACED |  | This document lists Byte City Bank account, transfer, statement, and card charges. |
| BC-M06 Payment and Cash Limits | IN_FORCE |  | This paper sets daily payment and cash limits for Byte City Bank customers and directs fraud matters to BC-M04. |
| BC-M07 Dormant, Deceased and Court-Held Accounts | IN_FORCE | yes | This manual governs dormant, deceased and court-held accounts and leaves fraud-freeze rules to BC-M04. |
| BC-M08 Card Services Manual | IN_FORCE | yes | This manual covers debit and credit card services and refers fraud matters to BC-M04. |
| BC-M09 Customer Privacy Manual | IN_FORCE |  | This manual sets day-to-day customer privacy and information-handling rules for Byte City Bank. |
| BC-M10 Complaints Policy | IN_FORCE | yes | This policy explains how customers can make and escalate complaints, while directing freezes and stolen payments to the fraud desk. |
| BC-M11 Merchant and Payroll Services Manual | IN_FORCE |  | This manual sets procedures for merchant card machines and employer payroll services. |
| BC-M12 Account Opening Manual, 7th edition | IN_FORCE | yes | This manual sets procedures for opening and maintaining customer accounts. |
| BC-M13 Schedule of Charges 2026 | IN_FORCE |  | This document sets Byte City Bank’s charges for banking services and does not set fraud-freeze rules. |
| BC-M14 Account Terms and Conditions | IN_FORCE | yes | These terms govern Byte City Bank customer accounts and direct fraud-freeze rules to the Fraud Desk Manual. |
| BC-M15 Loan Guide | IN_FORCE |  | This guide explains Byte City Bank's loan products, application process, costs, and repayment terms. |
| BC-M16 Insurance Claims Guide | IN_FORCE |  | This guide explains insurance coverage and the steps for submitting and appealing insurance claims through Byte City Bank. |
| BC-N17 Branch hours for Eid, May 2026 / ঈদের সময়সূচি | IN_FORCE |  | This document states Byte City Bank branch hours during the May 2026 Eid holiday. |
| BC-N20 A new version of the Byte City app | IN_FORCE |  | This document explains how to update the Byte City app and use its new features. |
| BC-N21 Branch hours for the New Year / নববর্ষের সময়সূচি | IN_FORCE |  | This document announces New Year branch opening hours and states that cash machines and the app remain available at all hours. |
| DW-C08 সার্কুলার ৮: এজেন্টের সাইনবোর্ড ও কাউন্টার | IN_FORCE |  | This circular sets requirements for Doel agent-shop signboards and customer-counter arrangements. |
| DW-C10 সার্কুলার ১০: লেনদেনের নতুন খাতা | IN_FORCE |  | This circular instructs agents how to record and retain shop transaction ledgers. |
| DW-M01 চার্জের তালিকা ২০২৪ | REPLACED |  | This document lists Doel Wallet fees and explains when cash-withdrawal charges are deducted. |
| DW-M03 ওয়ালেট খোলার নির্দেশিকা | IN_FORCE | yes | This document explains how agents handle Doel Wallet applications and related account-opening procedures. |
| DW-M04 লেনদেন ও জমার সীমা | IN_FORCE | yes | This document sets Doel Wallet balance, transfer, and cash-withdrawal limits, but not fraud-freeze rules. |
| DW-M05 গ্রাহকের তথ্যের গোপনীয়তা | IN_FORCE |  | This document sets customer-information privacy rules for Doel Wallet agents, service points, and helpline staff. |
| DW-M06 অভিযোগ নেওয়ার নিয়ম | IN_FORCE | yes | This document explains how Doel Wallet complaints are identified, submitted, handled, and reviewed. |
| DW-M07 দোকান, এজেন্ট ও বেতন সেবার নির্দেশিকা | IN_FORCE | yes | This guide explains procedures for merchants, agents, and employers using Doel Wallet services. |
| DW-M08 চার্জের তালিকা ২০২৬ | IN_FORCE |  | This document lists Doel Wallet fees and does not set fraud-freeze rules. |
| DW-M09 ওয়ালেট ব্যবহারের শর্ত | IN_FORCE | yes | This document sets general terms for using Doel Wallet and refers fraud-freeze rules to DW-M02 and its circulars. |
| DW-N12 নতুন তিনটি সার্ভিস পয়েন্ট | IN_FORCE |  | The document announces three new Doel service points and describes their services and hours. |
| DW-N14 দোয়েল অ্যাপের নতুন সংস্করণ | IN_FORCE |  | This notice announces new features and availability details for the Doel app. |
| DW-N15 নববর্ষের ক্যাশব্যাক অফার | IN_FORCE |  | This document advertises a New Year cashback offer for purchases using Doel Wallet. |
| NB-C12 Circular 12: Handing over chats | IN_FORCE |  | This circular explains how the chat team should hand over open chats between shifts. |
| NB-C15 Circular 15: Writing names in Bangla and English | IN_FORCE |  | This circular sets rules for recording customer names in Bangla and English. |
| NB-C16 Circular 16: Semester fees | IN_FORCE |  | This circular sets a temporary semester-fee monthly-total figure for student accounts. |
| NB-M05 Opening an Account: Team Guide | IN_FORCE | yes | This guide explains how to open and manage accounts at NEON. |
| NB-M06 Limits: How Much, How Often | IN_FORCE | yes | This document sets daily transfer and cash-machine limits for Neon accounts, but does not set fraud-freeze rules. |
| NB-M07 Sleeping, Deceased and Court-Held Accounts: Team Guide | IN_FORCE | yes | This guide explains how to handle sleeping accounts, deceased customers, and court orders. |
| NB-M08 Neon Cards | IN_FORCE | yes | This document explains Neon debit-card types, use, and card-related procedures. |
| NB-M09 Privacy: What We Keep and Who Sees It | IN_FORCE |  | This document explains what Neon keeps about customers and who may access it. |
| NB-M10 Complaints: Team Guide | IN_FORCE | yes | This guide explains how staff should handle and resolve customer complaints. |
| NB-M11 QR Payments and Payroll for Businesses | IN_FORCE |  | This document explains QR payments and payroll features for Neon Business accounts. |
| NB-M12 What Neon Costs | IN_FORCE |  | This document lists Neon account, payment, card, business, and loan prices and explains how charges are collected. |
| NB-M13 Neon Terms | IN_FORCE | yes | These terms govern Neon Bank accounts and refer fraud-freeze rules to the Customer Protection Manual and its circulars. |
| NB-M14 Quick Loan Guide | IN_FORCE |  | This guide explains eligibility, application, repayment, and other terms for quick loans offered through the Neon app. |
| NB-N11 The app has a new look / অ্যাপের নতুন চেহারা | IN_FORCE |  | This document describes changes to the Neon app’s appearance and navigation. |
| NB-N12 Card delivery around New Year | IN_FORCE |  | This notice explains holiday delays for plastic card delivery and describes virtual cards and delivery arrangements. |
| OH-C06 Circular 6: Specimen cards and the card cabinet / সার্কুলার ৬: নমুনা স্বাক্ষর কার্ড | IN_FORCE |  | This circular sets procedures for filing, handling, replacing, locking, and counting specimen signature cards. |
| OH-C08 সার্কুলার ৮: বছর শেষের রেজিস্টার | IN_FORCE |  | This circular sets procedures for closing and opening branch registers at year-end. |
| OH-M01 Schedule of Charges 2022 / চার্জের তালিকা ২০২২ | REPLACED |  | This schedule lists account and service charges at Old Harbour Bank. |
| OH-M02 Account Opening Manual / হিসাব খোলার নির্দেশিকা | IN_FORCE | yes | This manual governs how Old Harbour Bank accounts are applied for, examined, opened or refused, and how their papers are kept; it sets no fraud-freeze rules. |
| OH-M03 Limits on Payments and Cash | IN_FORCE | yes | This Manual sets daily payment limits and branch notice requirements for large cash payments, and directs fraud freezes to OH-M05. |
| OH-M04 Dormant, Deceased and Court-Held Accounts / নিষ্ক্রিয় হিসাব, মৃত গ্রাহকের হিসাব ও আদালতের আদেশে আটকানো হিসাব | IN_FORCE | yes | This manual governs dormant accounts, accounts of deceased customers, and accounts subject to court orders. |
| OH-M06 Card Regulations | IN_FORCE | yes | These regulations govern Old Harbour Bank debit cards, including lost cards and disputed card charges. |
| OH-M07 Regulations on the Privacy of Customers | IN_FORCE |  | This document sets Old Harbour Bank's customer-privacy and record-handling rules. |
| OH-M08 Complaints Procedure / অভিযোগ পদ্ধতি | IN_FORCE | yes | This procedure explains how customers may submit and escalate complaints to Old Harbour Bank. |
| OH-M09 Merchant and Payroll Services | IN_FORCE |  | This manual sets procedures for merchant card-sales and employer salary-payment services. |
| OH-M10 Schedule of Charges 2026 / চার্জের তালিকা ২০২৬ | IN_FORCE |  | This document sets Old Harbour Bank’s schedule of account, payment, card, locker, and other service charges. |
| OH-M11 General Terms and Conditions of Accounts | IN_FORCE | yes | These terms govern Old Harbour Bank customer accounts and direct fraud-freeze matters to a separate manual. |
| OH-M12 Loan Manual / ঋণ নির্দেশিকা | IN_FORCE |  | This manual sets rules for Old Harbour Bank loans, including eligibility, paperwork, decisions, repayment and security. |
| OH-M13 Manual of Insurance and Claims | IN_FORCE |  | This manual sets out procedures for the Bank’s fire and stock cover and goods-in-transit insurance policies and claims. |
| OH-N03 Notice 3: Locker rent for 2027 | IN_FORCE |  | This notice sets locker-rent and locker-use rules for Old Harbour Bank customers, not fraud-freeze rules. |
| OH-N04 Notice 4: Harbour Road branch is moving | NOT_YET |  | This notice announces the Harbour Road branch’s move to 14 Station Road. |
| OH-N05 Notice 5: Balance certificates for 2026 / ব্যালেন্স সনদ | IN_FORCE |  | This notice explains how to request and collect balance certificates for 2026. |
| SK-C01 Circular 1: Visiting customers | IN_FORCE |  | This circular sets procedures for customer visits by relationship officers. |
| SK-C02 Circular 2: Welcome letters by email | IN_FORCE |  | This circular changes how welcome letters are sent to customers and gives onboarding instructions. |
| SK-M02 Guide to Opening an Account | IN_FORCE | yes | This guide explains how individuals and companies can open an account with Skyline Bank. |
| SK-M03 Guide to Payment and Cash Limits | IN_FORCE | yes | This guide sets daily payment and cash limits and explains how to request a higher limit. |
| SK-M04 Dormant, Deceased and Court-Held Accounts | IN_FORCE | yes | This guide explains how Skyline handles dormant accounts, deceased customers’ accounts, and court orders. |
| SK-M05 Card Guide | IN_FORCE | yes | This guide explains Skyline Bank debit, credit and company cards, and directs readers to SK-M01 for decisions about fraud freezes. |
| SK-M06 How We Protect Your Information | IN_FORCE |  | This document explains Skyline Bank’s information privacy, retention, disclosure, and customer access practices. |
| SK-M07 How to Complain | IN_FORCE | yes | This document explains how customers and partner banks can make and escalate complaints to Skyline Bank. |
| SK-M08 Merchant and Payroll Guide | IN_FORCE |  | The guide explains how businesses can start and use card-payment and payroll services at Skyline Bank. |
| SK-M09 Our Charges | IN_FORCE |  | This document lists Skyline Bank account, payment, card, paper, visit, and account-closing charges. |
| SK-M10 Account Terms | IN_FORCE | yes | These terms govern Skyline Bank accounts and direct fraud-freeze matters to the Partner Guide to Fraud Requests, SK-M01. |
| SK-M11 Borrowing from Skyline | IN_FORCE |  | This document explains Skyline Bank’s loan products, application process, and repayment terms. |
| SK-M12 Health and Travel Cover: Claims Guide | IN_FORCE |  | This guide explains health and travel insurance coverage, claims, and appeals. |
| SK-N01 Our Riverside office is open | IN_FORCE |  | The document announces the opening and services of Skyline’s Riverside office. |
| SK-N02 Skyline hours at New Year | IN_FORCE |  | The document announces Skyline Bank branch hours and service availability around New Year 2027. |
| CN-04 City Notice 4: Court orders and official papers | IN_FORCE | yes | This notice explains how banks and connected services handle court orders for account holds and records, without setting rules for fraud freezes. |
| CN-05 City Notice 5: Taking a complaint to the City Banking Office / অভিযোগ জানানোর নিয়ম | IN_FORCE |  | This notice explains how customers may submit complaints to the City Banking Office and what the office and banks do next. |
| CN-06 City Notice 6: Identity papers accepted by banks | IN_FORCE |  | This notice states which identity papers banks accept for opening accounts and changing account details. |
| CN-07 City Notice 7: Accounts of a customer who has died | IN_FORCE |  | This notice sets rules for handling money and papers when a bank customer has died. |
