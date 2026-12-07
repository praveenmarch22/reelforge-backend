# Test report: autopilot identity I-7, the watch numbers

Date: 2026-12-07. Tester agent. Tested: the uncommitted I-7 changes in backend and frontend, against docs/AUTOPILOT_IDENTITY.md ("How I-7 works") and the fixes made after docs/qa/QA_REPORT_AUTOPILOT_STATS.md.

**Note:** the developer changed product code while these tests were being written: the Pacific-day dates, the weekly refresh after 28 days (`STALE`), the narrower `NO_PERMISSION`, the zero-row check, deleting the numbers on disconnect, and new frontend copy. The tests and the results below are for the code as it was at the last run.

## Commands and results

| Command (as given) | Result |
|---|---|
| Backend: `ruff format tests; ruff check reelforge_api tests && pytest tests/test_autopilot_stats.py` | `ruff check` fails on **product** code: `reelforge_api/stats.py:144` E501 (117 > 110), in the developer's in-progress change. The tests pass `ruff check tests`. pytest run on its own: **47 passed, 4 failed** (51). Two runs, same result. |
| Frontend: `npx tsc --noEmit -p .` | passes |
| Frontend: `npx vitest run src/features/autopilot` | **139 passed, 1 failed** (140). Two runs, same result. |

Of the backend failures, 3 are new Tester tests that find bugs (BUG-001 to BUG-003). The fourth is the developer's own test, `test_shorts_older_than_28_days_keep_their_last_numbers`. It now contradicts the new `STALE` rule (see "Tests out of date"). The one frontend failure is BUG-004.

## What the new tests cover

Backend, `backend/api/tests/test_autopilot_stats.py`, section "added by the Tester": 37 tests (34 pass, 3 fail).
- **Which Shorts are fetched:**
  - Each channel gets only its own Shorts and numbers (two creators).
  - A channel in `reconnect_required` makes no calls.
  - A Reel published to YouTube by hand is not fetched next to an autopilot one.
  - A **legends** run gets numbers on `GET /autopilot`.
- **Ages:**
  - A Short published exactly 28 days ago is refreshed; one a second older is not.
  - A Short older than 28 days without numbers is fetched once, then weekly (`STALE`).
  - The Analytics dates are Pacific days: a 03:00 UTC Short starts on the previous day.
- **Batching:**
  - 51 due Shorts are asked for in calls of 50 and 1, and all 51 are saved.
  - A failed second batch keeps the first; the remaining Short is fetched next time.
- **Analytics answers:**
  - Zero views give no division by zero. Missing columns give `null` fields.
  - Numbers already saved aren't wiped when a later answer is empty.
  - A non-permission error still asks every Short.
  - `no_permission` stops the Analytics calls for the rest of the run.
- **Reconnecting:**
  - Reconnecting the same channel keeps the account row, turns `statsAllowed` on, and the Analytics numbers arrive.
  - Disconnecting deletes only that channel's numbers.
  - After changing to *another* channel, a 403 for the old channel's video no longer stops the new channel's Shorts (QAT-003 fix verified).
- **Other:**
  - `statsAllowed` is false without a channel (legends and quiz).
  - The beat entry runs every 6 hours (0, 6, 12, 18) at minute 35, on `maintenance`, and the task runs.
  - Deleting a post deletes its numbers (cascade).
  - Migration 0007 can be undone (table gone, posts kept) and redone (empty table, works).
- **The real `YouTube` client**, with `requests.get` replaced:
  - `videos.list` parameters. Hidden likes and switched-off comments become `None`. A deleted video is left out.
  - `reports.query` parameters: `channel==MINE`, `video==ID`, the dates and the six metrics.
  - No rows gives `None`. A row of zeros gives `None`. Unknown columns are dropped.
  - Error mapping: 403 insufficientPermissions, ACCESS_TOKEN_SCOPE_INSUFFICIENT, PERMISSION_DENIED alone, forbidden, 401, quotaExceeded and 500 for Analytics; 401 and quotaExceeded for statistics; a 503 is retried.

Frontend, `frontend/src/features/autopilot/AutopilotPage.test.tsx`, the two "added by the Tester" describe blocks: 10 tests (9 pass, 1 fails).
- **Number formatting:** separators (1,234,567). Zero views, likes and comments still show; zero shares and subscribers don't. No "(… s)" without seconds. Over 100% watched is shown as is.
- **Views only:** the line shows only the views, with "2 to 3 days".
- **Reconnect notice:**
  - A backend without `statsAllowed` is treated as allowed: no notice.
  - No notice and no "2 to 3 days" promise when there's no channel or the channel needs reconnecting.
  - No notice when nothing is published.
  - The notice appears once, above the list.
- **Quiz tab:** shows the numbers, the notice and the watch numbers.
- **Singular wording:** see BUG-004.

## Bugs

### BUG-001 (Major): a token refused on the statistics call doesn't mark the channel "reconnect"

- **Design:** "A refused token marks the channel 'reconnect' as uploads do."
- **Steps:**
  1. A connected creator has a published autopilot Short.
  2. The access token is still within its expiry, but Google refuses it (revoked) on `videos.list` (401 → `reconnect_required`).
  3. `autopilot.stats` runs.
- **Expected:** `youtube_accounts.status = 'reconnect_required'`.
- **Actual:** it stays `connected`. `stats.refresh_account` catches every `PublishError` from `video_statistics`, logs it and returns; only the Analytics branch calls `connections.mark_reconnect`. A channel without the Analytics permission, which is every channel until it reconnects, can therefore never be marked this way. It retries every 6 hours until the daily `connections.check`.
- **Test:** `test_tester_a_refused_token_on_the_statistics_call_marks_the_channel_reconnect`.

### BUG-002 (Minor): the count returned after an Analytics refusal includes rows that were rolled back

- **Steps:**
  1. Two due Shorts in one batch.
  2. Analytics answers the first, then refuses the token on the second.
- **Expected:** the return value equals what was saved.
- **Actual:** it returns 1, but 0 rows are saved: `db.session.rollback()` drops the first Short's row of the same batch, while `saved` has already counted it. Only the logged and returned number is wrong. As a side effect, the first Short's fresh views are lost too.
- **Test:** `test_tester_the_count_returned_matches_what_was_saved_when_analytics_refuses_the_token`.

### BUG-003 (Minor): `ACCESS_TOKEN_SCOPE_INSUFFICIENT` in `NO_PERMISSION` can never match

- **Steps:** `video_analytics` gets a 403 in Google's newer error format: `{"error": {"status": "PERMISSION_DENIED", "details": [{"@type": "...ErrorInfo", "reason": "ACCESS_TOKEN_SCOPE_INSUFFICIENT"}]}}`.
- **Expected:** `no_permission`.
- **Actual:** `upload_failed`. `_error_reason` reads only `error.errors[].reason` and then `error.status`, never `error.details[].reason`, so that constant is unreachable. When Google answers in this format for a withdrawn permission, each Short's Analytics call fails and is logged every 6 hours, instead of being skipped quietly.
- **Test:** `test_tester_analytics_errors_are_mapped[403 ACCESS_TOKEN_SCOPE_INSUFFICIENT in details]`.

### BUG-004 (Polish): "1 likes", "1 new subscribers"

- **Steps:** a published run with `stats` of views 1, likes 1, comments 1, shares 1 and subscribersGained 1.
- **Expected:** "1 view · 1 like · 1 comment" and "… · 1 share · 1 new subscriber".
- **Actual:** "1 views · 1 likes · 1 comments", "1 shares · 1 new subscribers". `RunNumbers` always uses the plural.
- **Test:** `autopilot: the watch numbers, wording (added by the Tester) > one of a thing is written in the singular`.

## Tests out of date or clock-dependent (developer's tests, not product bugs)

- **`test_shorts_older_than_28_days_keep_their_last_numbers` fails.** It expects nothing to be fetched 29 days later. With `STALE` (7 days), the Short is refreshed, because its last fetch is more than 7 days old. The test needs updating to the new rule (the Tester test `..._fetched_once_then_weekly` covers the new rule).
- **`test_a_published_short_gets_its_numbers` depends on the time of day.** It asserts `through == now().date()` (the UTC day), but the code now saves `pacific_day(at)`. It passes from about 08:00 UTC (07:00 in northern summer) to midnight, and fails from 00:00 UTC until then. It passed today only because the run was at about 10:00 UTC.
- **`ruff check reelforge_api` fails** on `stats.py:144` (line too long). This is in the developer's in-progress change.

## Observations (not failing tests)

- **Reconnecting after a disconnect.** Disconnect, then connect the same channel: the old posts have `youtube_account_id = NULL`, so they are never fetched again, and the runs say "No numbers yet: they are read from YouTube every 6 hours." for good. This is the same as QAT-006, and consistent with deleting the numbers on disconnect, but the text promises something that won't happen.
- **After "Change channel" to another channel,** the old channel's Shorts are still fetched with the new token. Their Analytics call now fails per Short and is logged every 6 hours for up to 28 days, then weekly (because of `STALE`) for good. The design says only Shorts "published to it" are fetched.
- **The frontend mock API (`src/mocks`)** has no autopilot endpoints, so I-7 can't be seen in the browser in mock mode. No end-to-end test was written.

## Not covered

- The real Google APIs: nothing was called live. The mapping tests use Google's documented error shapes.
- An end-to-end (Playwright) test, because the mock API lacks the autopilot endpoints.
- The full backend suite was not run, as instructed.
