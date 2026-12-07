# QA report: autopilot identity I-7, the watch numbers

Date: 2026-12-07. Reviewed: the uncommitted changes in backend and frontend (stats.py, providers/publish.py, models.py, migration 0007, tasks, autopilot.py, src/api/autopilot.ts, AutopilotPage.tsx, the tests and the three docs), against AUTOPILOT_IDENTITY.md (the I-7 row and "How I-7 works"), PUBLISHING_YOUTUBE.md, AUTOPILOT.md and AUTOPILOT_QUIZ.md.

## Verdict: pass with issues

No Blockers. 2 Major, 5 Minor, 1 Polish, 4 questions.

The design meets the goal as well as the API allows. YouTube's API has no "viewed vs swiped away" number, so the design uses engaged views as a share of views, and average % watched, as the closest numbers it has. The code matches the design closely. The two Majors are: the Analytics days are taken in UTC, but YouTube counts its days in Pacific Time, so the 03:00 UTC Shorts lose their first hours of numbers; and the owner is never told that the YouTube Analytics API must be switched on in Google Cloud, so without it the numbers never come and nothing on screen says why.

**How this was checked.** Verified by running: only `npx tsc --noEmit -p .` in the frontend (passes). Nothing could be checked in the browser: the frontend's mock API has no autopilot endpoints, and the real backend wasn't started because the Tester is running pytest against it. Everything else below comes from reading the code and Google's published documentation for `reports.query` and `videos.list`.

## Findings

### QAT-001 (Major): the Analytics start date is the UTC day, but YouTube's days are Pacific Time

- **Requirement:** AUTOPILOT_IDENTITY "How I-7 works": "Watched: ... the number that says whether the opening and the story hold people"; "from the day it was published to today (UTC)".
- **What happens:** `stats.refresh_account` sends `startDate = post.published_at.date()` (UTC). YouTube Analytics counts its days in Pacific Time (YouTube Studio and the Reporting API both say so). The legends autopilot posts at 03:00 UTC, which is 19:00 PT on the day before. With `startDate` set to the UTC day, the report leaves out that whole PT day: the first 5 hours after posting, when YouTube shows the Short to its test audience. The 17:00 UTC post isn't affected (09:00 PT, the same day).
- **Expected:** numbers that cover the Short from the moment it was published.
- **Actual:** for every 03:00 UTC Short, views, engaged %, watched % and shares leave out the first evening. Those hours are exactly what the owner wants to compare between openings.
- **Suggested fix:** start one day before the UTC publish date, or use the PT date. No views can exist before publishing, so an earlier start does no harm. This also means correcting "(UTC)" in the design.
- **How verified:** by reading the code and Google's documentation. Not run against YouTube.

### QAT-002 (Major): the YouTube Analytics API must be switched on in Google Cloud; no document says so, and its absence can't be seen

- **Requirement:** PUBLISHING_YOUTUBE "Setup the product owner does once"; AUTOPILOT_IDENTITY "For the owner to do by hand"; the brief's "what the owner must do by hand after deploy".
- **What happens:** `reports.query` belongs to a separate API, **YouTube Analytics API**. It has to be enabled in the Cloud project on its own; enabling the YouTube Data API v3 doesn't cover it. Setup step 1 still says to enable only the Data API. Step 2 was updated with the new scope, but step 1 wasn't. The by-hand list in AUTOPILOT_IDENTITY mentions neither enabling the API nor the reconnect (only the status line mentions the reconnect).
- **If the API isn't enabled:** Google answers `403`. If the body carries `reason: accessNotConfigured`, each Short gets an `upload_failed` warning in the worker log every 6 hours. If the body carries only `status: PERMISSION_DENIED`, the call matches `NO_PERMISSION`, and the Analytics calls are switched off without any log. Either way `statsAllowed` is true, so the page shows "Watch numbers come 2 to 3 days after posting." forever.
- **Expected:** the docs list every step in order: (1) enable the YouTube Analytics API, (2) add `yt-analytics.readonly` on the consent screen, (3) deploy, (4) reconnect the same channel. A missing API should be noticeable, at least as a warning in the log.
- **How verified:** by reading the docs, the code and Google's documentation.

### QAT-003 (Minor): any 403 "forbidden" or "PERMISSION_DENIED" turns off the Analytics calls for the rest of the run, without a log; after a channel change, this affects the new channel's Shorts

- **Requirement:** design: "A refusal for a missing permission skips the Analytics numbers. Any other error leaves the old numbers and is tried again next time."
- **What happens:** `NO_PERMISSION` contains the general reasons `forbidden` and `PERMISSION_DENIED` as well as the scope reasons (`insufficientPermissions`, `ACCESS_TOKEN_SCOPE_INSUFFICIENT`). A `no_permission` result sets `analytics = False` for the rest of that account's run and writes nothing to the log.
- **A real case:** posts are found by `youtube_account_id`, not by channel. A "Change channel" to a **different** channel reuses the same `youtube_accounts` row (connections.py, callback). The old channel's Shorts are then still due for up to 28 days. `due_posts` lists them first (oldest first), and `ids=channel==MINE` with `filters=video==<a video of another channel>` is refused with 403 `forbidden`. The run then stops asking for Analytics before it reaches the new channel's Shorts, every 6 hours, for up to 28 days.
- **Expected:** only a genuine missing-scope answer should count as "no permission". Other 403s should be handled per Short and logged.
- **How verified:** by reading the code. That Google answers 403 `forbidden` for another channel's video is from its documentation and wasn't tried here.

### QAT-004 (Minor): `analytics_through` holds the day the numbers were fetched, not the last day they cover

- **Requirement:** design: "the last day the Analytics numbers cover (`analytics_through`)".
- **Actual:** `analytics_through = at.date()`, which is today. The Analytics numbers are 2 to 3 days behind, so `through` (in the API answer and in `RunStats.through`, described as "The last day the watch numbers cover") claims coverage YouTube doesn't have yet. Nothing on screen shows it today, but any future "numbers up to ..." text would be wrong.
- **How verified:** by reading the code. The backend test asserts `through == today`, so it locks in the current behaviour.

### QAT-005 (Minor): `videos.list` is sent `maxResults` together with `id`

- **Requirement:** Google's `videos.list` reference: `maxResults` "is not supported for use in conjunction with the `id` parameter".
- **Actual:** `video_statistics` sends `id=...&maxResults=50`. Google probably ignores it. If it ever refuses it, every views/likes/comments fetch fails and is logged as `upload_failed`. Removing the parameter costs nothing.
- **How verified:** by reading the code and Google's reference.

### QAT-006 (Minor): runs that will never be fetched say "Numbers come within 6 hours of posting." for good

- **Requirement:** design: "`null` until fetched"; the text promises numbers will come.
- **Cases:** a published run whose post no longer has a connection (the channel was disconnected, so `youtube_account_id` became NULL); a Short deleted on YouTube before its first fetch; a Short already older than 28 days at its first fetch; with QAT-003, the previous channel's Shorts after a channel change. The promise is never kept in any of these.
- **Expected:** the line should appear only while a fetch is still possible: for example, only for Shorts published in the last 28 days to the channel connected now. Otherwise show nothing, or a short "No numbers".
- **How verified:** by reading the code (`RunNumbers`, `due_posts`).

### QAT-007 (Minor): the real Google calls aren't tested

- **Requirement:** the project's practice: `test_publishing_youtube_http.py` tests the real `YouTube` client's requests and error mapping.
- **Actual:** the tests replace `video_statistics` and `video_analytics` with the mock, so none of these are exercised: the request parameters (`ids=channel==MINE`, the metrics, `filters`, the dates), the 403 → `no_permission` mapping, the reading of `columnHeaders` and `rows`, and `_count` for hidden likes. QAT-001, QAT-003 and QAT-005 all sit in this untested code. Also, unlike 0004 to 0006, migration 0007 has no undo/redo test. Smaller point: `test_all_nineteen_tables_exist` now checks 20 tables.
- **How verified:** by reading the tests.

### QAT-008 (Polish): the explanation of "engaged" and "watched" is reachable only by mouse hover

- **Requirement:** accessibility, and the design's intent that the owner understands what "Engaged" means.
- **Actual:** the explanation is a `title` attribute on a `<p>`. Keyboard users, touch screens (the owner checking on a phone) and most screen readers can't reach it. "68% engaged" means little without it.
- **Expected:** a visible short legend, or a button that opens the explanation.
- **How verified:** by reading the code.

## What passed (read in the code unless marked otherwise)

- **Scope:** `yt-analytics.readonly` is added to `SCOPES`, together with `include_granted_scopes=true` and `prompt=consent`. `statsAllowed` is read from the scopes stored for the connection, like `playlistAllowed`.
- **Existing connections:** uploads and playlist checks are unaffected. The callback still requires only the upload scope, `playlist_allowed` is separate, and existing refresh tokens keep the scopes they had. Without the new scope, only the Analytics calls are skipped (backend test `test_without_the_analytics_permission_...`).
- **Requests:** `videos.list` uses `part=statistics` in batches of 50. `reports.query` uses `ids=channel==MINE`, valid metric names (`views, engagedViews, averageViewDuration, averageViewPercentage, shares, subscribersGained`), `filters=video==ID` and no dimensions, so the answer is one row of totals. Hidden likes and switched-off comments become null.
- **Quota:** about one Data API unit per 50 Shorts every 6 hours. The Analytics API has its own quota, and about 84 calls per run is far below it.
- **Errors:**
  - A refused token marks the channel "reconnect" through `access_token` and the Analytics 401 path.
  - A failed statistics call keeps the old numbers and tries again next time.
  - A Short deleted on YouTube keeps its last numbers.
  - One channel's failure doesn't stop the others.
- **Load:** channels without due Shorts cost one query and no Google call. The task runs at minute 35 every 6 hours on the maintenance queue, with a 28-day window and a 5-hour freshness check.
- **Data:** the `post_stats` table cascades with its post. Only autopilot Shorts are fetched.
- **API shape:** `stats` (the 10 fields of the design) and `statsAllowed` are on both the legends and quiz answers. AUTOPILOT.md and PUBLISHING_YOUTUBE F1 and step 2 are updated.
- **Frontend:**
  - Numbers show on published runs only.
  - The two waiting texts match the design.
  - The reconnect notice sits above the runs, only when connected, only when something is published and only without the permission, with a working link to Settings, YouTube. The "Change channel" button it names exists there.
  - Type-check passes (**verified by running** `npx tsc --noEmit -p .`).

## Questions

- **Q-1 (please answer before asking the owner to reconnect).** When a channel is reconnected, the callback revokes the *old* refresh token (QB6-007). Google's revoke endpoint can withdraw the app's whole grant for that user, which would include the token just issued. If that happens, the next upload or the daily check marks the channel "reconnect", and the fully automatic legends and quiz autopilots stop publishing. The playlist reconnect (AUTOPILOT_QUIZ) is still pending, so a same-channel reconnect may never have been done on the live server. Has it been tried against real Google? If not, try it once right after reconnecting (one `connections.check` or a test call), or skip the revoke when the channel is the same.
- **Q-2.** For a Short with no Analytics data yet, does `reports.query` return no rows, or one row of zeros? The code assumes no rows. With a row of zeros, the screen would show "0% watched on average (0 s)" for the first 2 to 3 days instead of "Watch numbers come 2 to 3 days after posting." The first partial days are also shown like final numbers.
- **Q-3.** The design says `averageViewPercentage` leaves loops out. For Shorts, YouTube Studio shows averages above 100% when viewers loop. If the API does the same, the screen would show something like "112% watched on average". Is that acceptable, or should the text change?
- **Q-4.** Data kept: the numbers stay for good, including after the channel is disconnected (posts are kept, YT-12). YouTube's API Services Developer Policies limit how long API data may be stored, and require deleting data for a user who revokes access. That matters for the compliance audit mentioned in PUBLISHING_YOUTUBE YT-1. Does the owner want that rule applied now (for example, delete `post_stats` on disconnect), or deferred?

## Not defects, for the record

- "Viewed vs swiped away" from the plan isn't shown. It isn't in the API, and the design replaces it with engaged % (accepted as documented).
- Reels posted by hand get no numbers ("for now", in the design).
- PROJECT_STATUS.md has no I-7 line yet. Earlier steps added theirs after QA and the Tester, so it is still to do, not a defect.
- The runs list has no sorting or averages for comparing openings. The design doesn't ask for them, but with up to about 84 lines, comparing means scanning.
