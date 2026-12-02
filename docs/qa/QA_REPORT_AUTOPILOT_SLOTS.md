# QA report: autopilot slots, sport mix and automatic refill

| | |
|---|---|
| Date | 2026-12-02 |
| Scope | The uncommitted change in `backend` and `frontend`: several daily times, the sport mix, the automatic refill, migration 0004 |
| Reviewed against | `docs/AUTOPILOT.md` (revised 2026-12-02) |
| Verdict | **Pass with issues.** No Blocker and no Major. 9 Minor, 5 Notes |

## How this was checked

- **By reading:** every finding and every pass below, unless marked otherwise.
- **By running:** only copies of the pure logic, in a scratch script with no database: the `SettingsBody` field rules (pydantic 2.12.5), the deficit rule of `next_topic` over 400 simulated runs, `split_by_mix`, `slot_for`, and the migration's `mix_from_rotation` arithmetic.
- **Not run:** the pytest and frontend suites (the Tester holds the shared test database). The screen was not driven in a browser: `frontend/src/mocks` has no autopilot handlers, so the page cannot load against the mock API.

I found no way for one slot to start two Reels, and no way for a Reel to be published twice. The findings are about a wrong mix after the migration, Reels at times the creator did not expect, slots that can be lost quietly, and screen state.

## Do these two before deploying today

- **QAS-001:** after the migration the owner's mix will be 57/29/14, not 75/15/10.
- **QAS-002:** setting the three times before 17:00 UTC will start an extra Reel at the next hh:02.

## Findings

### QAS-001 (Minor): existing creators get football 57, Formula 1 29, cricket 14, not the new default

- **Where:** `api/migrations/versions/0004_autopilot_slots.py:24-34` and `:55-59`.
- **Requirement:** AUTOPILOT.md Decisions, "Default football 75, cricket 15, Formula 1 10, chosen by the product owner".
- **What happens:** the old `settings_for` wrote the default rotation into every row when it was created (`rotation=dict(DEFAULT_ROTATION)`, 4 football, 2 F1, 1 cricket). The migration converts that to 57/29/14. Only a row with an empty rotation gets 75/15/10, and no such row exists on a live database.
- **Scenario:** the owner deploys and does not touch the mix. The channel makes nearly three times the Formula 1 share that was decided.
- **Verified:** arithmetic run in the scratch script; the old insert read from `git show HEAD`.
- **Fix:** in the migration, give `DEFAULT_MIX` to rows whose rotation equals the old default, and convert only the edited ones. Or set the mix by hand straight after deploying.

### QAS-002 (Minor): adding or moving a time to an hour that has already passed today starts a Reel at the next hh:02

- **Where:** `api/reelforge_api/autopilot.py:150-156` (`slot_for`), `:268`.
- **Requirement:** AP-12 covers only "a time earlier than a slot already handled". This case is not described.
- **What happens:** the slot is the latest configured hour that has come. A new hour later than `last_slot_at` but earlier than now counts as an unhandled slot.
- **Scenario (today):** the migration gives `last_slot_at` = 1 December 17:00. At 14:10 UTC the owner sets 03, 11 and 17. At 15:02 a Reel starts for the "11:00" slot, and in fully automatic mode it is published around 15:30. The 17:00 Reel follows, or waits until 18:02 if the first is still being made.
- **Fix:** when `runHoursUtc` changes, set `last_slot_at` to the latest new slot that has already passed today, so only future times run. Otherwise say so in AP-12 and on the screen. For today, change the times after the 17:02 run.

### QAS-003 (Minor): the refill is checked only when a slot is due, and after that slot's start, so an empty queue always costs a slot

- **Where:** `autopilot.py:268-269` (the `continue` skips `refill_if_low`), `:279-283`, `:326-331`.
- **Requirement:** Decisions, "Automatic refill ... at most once every 6 hours"; the docstring at `:315-316` says refusals "are left for the next hourly check".
- **What happens, three parts:**
  1. A refused refill (429, 503) is retried at the next *slot*, not the next hour, because the slot is marked handled in the same tick.
  2. Any `autopilot_topics` job in the last 6 hours blocks a new one, including a failed one and one the creator started by hand that added nothing.
  3. The owner's 11:00 and 17:00 are exactly 6 hours apart. A job queued at 11:02:05 still counts as recent at 17:02:03, so whether 17:02 may refill depends on seconds.
- **Scenario:** the queue has 1 topic at 11:02. The Reel starts and the refill job fails (the model returns nothing usable). At 17:02 the queue is empty, the slot is skipped, and the refill may be blocked by the 11:02 job. At 03:02 the slot is skipped again and the refill then runs. Two slots lost with no failed run on the screen.
- **Fix:** call `refill_if_low` for every enabled creator each hour, before the slot check. Count only jobs that are queued, running or succeeded. Make the gap 5 hours, or compare with `>=` on whole hours.

### QAS-004 (Minor): at three a day the "do not repeat" list covers about 20 days, so the same story can be made again

- **Where:** `autopilot.py:298-303` (`limit(60)`), `:536-541` (`add_topics` compares with queued topics only).
- **Requirement:** none written. Decisions say YouTube does not monetise channels it judges mass-produced.
- **What happens:** the model is told to avoid the creator's newest 60 topics. At one a day that was 60 days; at three a day it is 20. A published topic is not checked when new ones are added, and a deleted run leaves the list altogether.
- **Scenario:** in week four the refill proposes a famous football story that was published in week one. In fully automatic mode it is made and posted again.
- **Fix:** send the last few hundred subjects (names only are short), and refuse in `add_topics` a subject and angle that already ran.

### QAS-005 (Minor, part question): a sport set to 0 is still published once the others run out

- **Where:** `autopilot.py:175-177` (fallback to `queued[0]`), `:321-331` (the refill counts the whole queue).
- **Requirement:** AUTOPILOT.md "Which topic is next": "If no sport in the mix has a queued topic, the first queued topic of any sport". The code matches the document; the question is whether the document is what the owner wants.
- **Scenario:** mix 100/0/0, queue of 8 football, 4 Formula 1, 2 cricket left from the rotation. After the 8 football Reels the queue still holds 6, which is not "low" for three times a day, so no refill. The next slot publishes a Formula 1 Reel. Then the queue is 5 and the refill runs.
- **Fix:** skip the slot when only 0-share sports are queued, and count only topics of sports in the mix when deciding to refill. Or say on the screen that queued topics of a sport at 0 are still used last.

### QAS-006 (Minor): very small shares are never made, and "exact" overstates the rule

- **Where:** `autopilot.py:39` (`MIX_WINDOW = 20`), `:187-188`; `AutopilotPage.tsx:290-302` accepts any whole number.
- **Requirement:** "This keeps the mix exact over time".
- **What happens (simulated, 400 runs):** 98/1/1 gives 100/0/0 for ever. 75/15/10 gives 76/14/9.5. 50/50/0 gives 53/47. 90/7/3 gives 90.5/4.75/4.75. With a window of 20 the rule works in steps of 5 points.
- **Fix:** accept multiples of 5 only (the input already steps by 5), or write "about" in the document and on the screen. The start order in the document (football, football, cricket, football, football, Formula 1, football) is correct.

### QAS-007 (Minor): a slot that waits for a busy run is dropped when the next time comes, or at midnight UTC

- **Where:** `autopilot.py:150-156`, `:209-217`.
- **Requirement:** AP-11 says the slot "waits and starts at the first hourly check after the earlier run ends". AP-6 says only the latest slot runs. AP-8 still says a stuck run "can't block the following days".
- **Scenario 1:** times 10, 11, 12, 13. The 10:02 Reel is still being made at 11:02. At 12:02 the slot is 12:00 and the 11:00 Reel is never made.
- **Scenario 2:** a time at 23:00 with the worker restarting at 23:02, or a run still under way. At 00:02 no time has come yet today, so the slot is gone.
- **Scenario 3:** times less than 4 hours apart and a run that hangs. It holds the following slots until the 4-hour limit.
- The owner's 03, 11 and 17 are not affected.
- **Fix:** state it in AP-11 and AP-8, and either warn on the screen for times closer than about 2 hours and for 23:00, or let a waiting slot survive.

### QAS-008 (Minor): two quick changes to the times are both built from the old list, so a removed time can come back

- **Where:** `AutopilotPage.tsx:185`, `:197`, `:210`. Each sends the whole list computed from `settings.runHoursUtc` as last rendered; nothing is disabled while `update.isPending`.
- **Scenario:** four times. The creator presses X on the first and, before the answer arrives, X on the second. The second request still contains the first. Result: the first is back, and a Reel is made at a time the creator removed. Pressing "Add a time" twice quickly adds one.
- **Fix:** disable the selects and the X and Add buttons while a times change is saving.

### QAS-009 (Minor, accessibility): changing a time by keyboard loses focus at every step

- **Where:** `AutopilotPage.tsx:180` (`key={hour}`), `:184`.
- **What happens:** the list item is keyed by the hour, so a changed hour makes a new element and focus leaves the select. On Windows each arrow key on a closed select fires a change, so each one-hour step is a saved PATCH followed by lost focus. The select is controlled by server data with no optimistic value, so it shows the old hour until the answer arrives. The server sorts the list, so the row may also move.
- **Fix:** key by index, keep the chosen value locally until the answer, and return focus to the select.

### Notes

- **QAS-010:** `autopilot.py:246-251`. On a refusal, `_fail` rolls back and releases the settings lock before the slot is marked. A second `autopilot.start` running at that instant could try the same slot and fail a second topic. It needs two overlapping start tasks; the production worker runs one beat. Marking the slot in the same transaction as the failure closes it.
- **QAS-011, document and comments:**
  - Line 11 still says "Football and Formula 1 carry the week; cricket has one day"; the default mix now gives cricket more than Formula 1.
  - Voice quota still speaks of "daily Reels"; at three a day the free ElevenLabs allowance lasts roughly a week by my estimate (not measured), then the voice changes to Edge TTS mid-month.
  - Credits: the document says 450 to 650 a month, the screen says 450 to 630 (`AutopilotPage.tsx:216`), and the screen's figure ignores the chosen length.
  - YouTube: "three a day leaves room for one more creator" holds for three; four a day leaves two uploads. The quota day is Pacific time, not UTC.
  - `tasks/jobs.py:28` and the `refill_if_low` docstring describe the old behaviour.
- **QAS-012:** `settings_json` writes `lastSlotAt` with `isoformat()` (`+00:00`); the rest of the API writes `...Z` through `schemas._iso`. The screen does not read it.
- **QAS-013, deploying:**
  - The API container runs the migration; the worker is a separate container. Old code on the new columns, or the reverse, fails every start and advance until both are new. Restart both together and not across hh:02.
  - `auto_refill` defaults to true for existing rows, so a creator already in fully automatic mode gets topics nobody has seen, without choosing it. The screen states this under the checkbox in automatic mode. The confirmation on "Fully automatic" does not mention it.
- **QAS-014:** the mix inputs. Clearing a field shows 0 and typing then shows "05"; `step={5}` marks 33 as invalid in the browser though the server accepts it. In time zones behind UTC the summary lists times out of clock order.

## What passed

All by reading unless marked.

- **One Reel per slot.** `start_next` locks the settings row, checks `last_slot_at >= slot` again under the lock, and writes the slot in the same commit as the project. The unlocked read in `start_due` is only a first filter. A redelivered task or a second beat finds the slot handled. Both datetimes are timezone-aware.
- **Unexpected error:** nothing is saved and the slot stays open for the next hour. A refusal marks the slot so it is not repeated hourly.
- **A run by hand** does not mark a slot. A busy creator's slot is left open (but see QAS-007).
- **Day boundary:** yesterday's 17:00 is earlier than today's 03:00, so the first slot of the day runs.
- **`next_topic`:** deterministic. Ties go to the larger share, then to a fixed order. Empty history picks the largest share. Failed and skipped runs count; deleted ones do not. Ordering by `run_on` then `updated_at` is stable enough with several a day. The documented start order was reproduced (run).
- **`split_by_mix`** (run): 21 topics at 75/15/10 gives 16/3/2; sports at 0 get none, and the job refuses topics of a sport not asked for.
- **Refill:** cannot loop (one job per 6 hours), costs 0 credits, uses one of the 20 language-model calls an hour, cannot pass `QUEUE_MAX` (it only runs under 8 queued; the job keeps at most 30), is skipped for disabled and deleted users and when the autopilot is off, and its errors never stop a run.
- **Migration 0004:**
  - `last_slot_at` = `last_run_on` at the old hour in UTC, null stays null.
  - The check allows 1 to 4 hours from 0 to 23 (distinctness is left to the API).
  - It runs in one transaction.
  - The downgrade restores the three columns and their check, takes the last hour, and resets every rotation to the default, as its comment says.
- **L2 validation (run on a copy of the model):**
  - Refused with 400 and `details.fields`: a boolean, a fraction or text as an hour or share; an empty list; five hours; 24; -1; an unknown sport; and a stale tab's `runHourUtc`, `rotation` or `lastRunOn`.
  - Refused by the route's own checks, in the same shape (read): duplicate hours, a missing sport, a sum other than 100.
- **Screen:** `MixEditor` keeps its draft through other saves and resets when the saved mix changes; Save shows only when changed and adding up to 100. Times show correctly for half-hour zones ("8:30 AM (03:00 UTC)"). Every new control has a label or legend. The automatic-mode risk of unseen topics is stated under the checkbox.
- **Operations:** 03, 11 and 17 are at least 6 hours apart, so the 4-hour limit always clears a stuck run before the next time. Three a day needs about 450 to 630 credits a month.

## Questions

1. QAS-005: should a sport at 0 ever be published from leftover queued topics?
2. QAS-002: when a time that has already passed today is added, should it run today?
3. Should the owner's row get 75/15/10 from the migration (QAS-001), or is setting it by hand intended?
