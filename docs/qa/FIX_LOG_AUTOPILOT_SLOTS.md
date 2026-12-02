# Autopilot, several Reels a day and a sport mix: fix log

Fixes for [QA_REPORT_AUTOPILOT_SLOTS.md](QA_REPORT_AUTOPILOT_SLOTS.md) and the Tester's round of 2026-12-02. Design: [AUTOPILOT.md](../AUTOPILOT.md).

## QA round

No Blockers or Majors.

| Finding | Fix |
|---|---|
| QAS-001: existing rows were converted to 57/29/14 | A row that still has the old default week gets the new default 75/15/10 |
| QAS-002: a time added after its hour ran the same day | When the times change, the slot marker moves to the latest new time already passed; that time starts the next day (AP-12) |
| QAS-003: a refill that failed blocked retries for 6 hours, and only due creators were checked | Checked every hour for every enabled creator; only queued, running and succeeded requests count; the gap is 5 hours |
| QAS-004: a refill could suggest a story that already ran | A suggested story that has run is never added again; the "don't repeat" list is 200 topics. Adding one by hand is still allowed |
| QAS-005: a sport at 0 was still published from leftover topics | The schedule never makes a sport at 0 (the slot is skipped); "Make the next one now" still can. The refill counts only sports in the mix |
| QAS-006: "exact" mix | The design and the screen say "roughly"; shares under 5 rarely or never run |
| QAS-007: a waiting slot is dropped at the next time or at 00:00 UTC | Kept and written down (AP-11) |
| QAS-008: quick clicks on the times overwrote each other | The time controls are disabled while a change is being saved |
| QAS-009: focus lost when a time changed | Rows are keyed by position |
| QAS-011, 014: stale wording; `step=5` | Corrected; any whole number is accepted |
| QAS-013: automatic mode and the refill | The "Fully automatic" confirmation names the refill |
| QAS-010 | Not fixed: two start tasks at the same moment could fail two topics for one slot on a refusal. One scheduler runs in production |

## Tester round

325 tests in `test_autopilot_full.py` (was 217).

| Bug | Fix |
|---|---|
| BUG-097: two refills at the same moment made two suggestion requests | The refill locks the settings row |
| BUG-098: `lastSlotAt` wasn't in the API's time format | Written as `...Z` like every other time |
| A slot waiting at midnight is dropped | By design (AP-11): making up yesterday's slot would start a Reel for anyone who turns the autopilot on before their first time. The test now states that |
| `test_schema` expected migration 0003 | Updated to 0004 |
| The monthly-reset test had the date 2026-12-01 written in | It now follows today's date (it began failing on 1 December; not related to the autopilot) |

## Not decided or not tested

- Turning the autopilot on after today's only time has passed still starts a Reel at the next hourly check (unchanged from before).
- A topic that fails to start counts as a run in the mix window.
- The database accepts duplicate hours; only the API refuses them.
- Real scheduler timing and a real model's refill suggestions: the offline stand-ins only.
- The screen's "disabled while saving" has no test of its own.
