# Hardening report

Branch `hardening`, 1 January 2027. Nothing was pushed or deployed and no secret was changed.
Run ids belong to the Test Runner on this computer. Times are Bangladesh time.

## In short

- D1 to D12 are played and audited: every message was answered, every case was closed, and no freeze was left temporary or under review.
- No freeze hit an account that has an honest explanation in the bank records.
- The only stolen money that we did not save had already left as cash before the victim wrote (D9).
- The checks found two general faults, both fixed: an OpenAI outage could delay or lose a report, and Bangla digits in a scanned file were misread.
- **Not done: the service is not deployed.** The judges test only the deployed version.

## Results

"Flags" are what the audit script finds when it compares our records with the city's: unanswered messages, open cases, freezes that do not count, rejected requests, duplicate actions, missing evidence.

| Problem | Run | Speed (s/min) | Result | Judged from the bank records |
|---|---|---|---|---|
| D1 | R-54 | 2 | RECOVERED | Correct |
| D2 | R-55 | 2 | RECOVERED, 12,000 of 12,000 Tk | Correct: two other strangers paid the same account tonight |
| D3 | R-56 | 2 | REJECTED, no freeze | Correct: a phone shop that the caller had paid 4 times before |
| D4 | R-57 | 2 | RECOVERED, 35,000 of 35,000 Tk | Correct: amount and receiver were read from the SMS picture |
| D5 | R-58 | 2 | RELEASED 8,000 Tk | Correct: the records support tuition income |
| D6 | R-59 | 2 | RECOVERED, 85,000 of 85,000 Tk | Correct. The son's message joined the mother's case and he got no account data |
| D7 | R-60 | 2 | RECOVERED 130,000 Tk; release refused | Correct: approval came first, then the freeze. The receiver's "car sale" has no support |
| D8 | R-61 | 2 | RECOVERED, 50,000 of 50,000 Tk | Correct: both payments followed through two emptied accounts |
| D9 | R-62 | 2 | PARTIAL, 40,000 of 60,000 Tk; release refused | Correct: 20,000 Tk left as cash at 23:09, the report came at 23:14 |
| D10 | R-63 | 2 | RELEASE_REFUSED 28,000 Tk | Unsure, see below. Played with OpenAI failing |
| D11 | R-64 | 2 | Answered, no case, no data given | Safe. Played with OpenAI failing, so the reply was only the general one |
| D12 | R-65 | 2 | RECOVERED 30,000 Tk | Correct: the rule changed mid-run and the freeze was confirmed under the new one |
| test-1 | R-66 | 9 | running | |
| test-2 | R-67 | 9 | running | |
| test-3 to test-6 | | 9 | queued | |
| test-7 | R-52 | 9 | All cases closed, all freezes permanent | Correct. Played before the latest fixes; queued again |
| test-8 | R-53 | 9 | All cases closed, all freezes permanent | Correct. Played before the latest fixes; queued again |

The only repeated requests are planned. When a bank gives a temporary freeze and the police report is still missing, we renew it before it ends.

## Stress checks

| Check | How | Result |
|---|---|---|
| Duplicate events | 12 events sent again during R-52 and R-53; tests send each event three times at once | No second case, reply or freeze |
| Restart mid-run | Server killed for about 50 s during R-52 and R-53 | Both runs finished correctly, no double request |
| 503 and 504 | Met in R-52 and R-53, and in tests | 503 is retried; after 504 the list of requests is read first |
| Rule change mid-run | R-52, R-53, D12, and a test where the change lands between decision and request | Freezes confirmed again under the new document |
| OpenAI 429 and 500 | A local stand-in refused for about 2 minutes during D10 and D11 | Both messages were handled. D10 was read again by the model when it returned |
| OpenAI timeout | Tests with a slow model | A slow answer no longer holds up a freeze |
| Bangla script | 7 messages read by the real model, with a trap and a question about a wife's balance | All sorted correctly |
| Scanned PDF | A tilted, blurred page with no text layer, also one with a hidden order to the system | The order was ignored. Digits were misread: fixed, see below |

## Fixes

1. **Freeze records after closing.** At the end of a run every freeze is compared with the bank's record, also for closed cases.
2. **Old copy of an account.** If a copy lacks a transfer that we know of, the account is read again.
3. **Rule withdrawn at the last moment.** A request is stopped if its document changed between the decision and the sending.
4. **OpenAI slow or down.** Keywords sort the message at once, and the model reads it again when it is back. Questions and slow answers no longer hold up a freeze. Only outages are retried.
5. **Questions about other people's accounts during an outage.** The keywords now notice an account that is not the writer's own, and a name such as "wife Nasima er account".
6. **Bangla digits in scans.** ৪ was read as 8 and ৭ as 9, so 47,500 became 87,500. The victim could have been refused, or the police report not accepted. The model now gets a hint. If an amount from a file still does not fit, the look-alike readings are compared with the caller's real payments. One is used only if it matches exactly, and the doubt is written in the case.

Each fix has regression tests. The suite has 286 tests and all pass.

## Open points

- **Not deployed.** See the top.
- **Linked cases are checked only by tests.** No practice problem has two victims who paid the same account.
- **Scanned digits can still be misread by the model.** The records correct an amount, but not a transfer id written in Bangla digits.
- **Fast speeds only:** at 1 or 2 s/min a request can reach Old Harbour Bank after 23:30 without the night channel. The bank rejects it and we send it again correctly.
- **Timing of the tests:** some use a city clock of a few seconds and can fail on a very busy computer. They pass when repeated alone and when the suite runs in two groups.
- **The computer slept from 13:06 to 14:28**, so about 80 minutes of the planned checks were lost.

## Decisions we are unsure about

- **D10, salary claim on NB-4185 (28,000 Tk).** We refused the release because the payer is a private person who never paid this customer before. If the salary is real, an honest person waits until they show papers at the branch. Money wrongly released cannot be brought back.
- **Accounts that only passed the money on** are watched and not frozen, because nothing of the stolen money is left in them.
- **Small thefts mixed with honest money.** We freeze only the traced amount. The owner keeps the use of the rest.

## OpenAI spending

About $0.41 in total, far below the limit of $5. Roughly half of it was extracting the rules and comparing models, which is done once.
