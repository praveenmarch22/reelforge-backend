# Fix log: autopilot identity, step 4 (I-7, the watch numbers)

These are the developer's answers to `QA_REPORT_AUTOPILOT_STATS.md` and `TEST_REPORT_AUTOPILOT_STATS.md`. Both reports are left as written.

| Finding | Fix |
|---|---|
| QAT-001 (Major), Pacific days | The Analytics start and end dates are Pacific Time days (`stats.pacific_day`), so a Short posted at 03:00 UTC counts from its first hour. |
| QAT-002 (Major), the Analytics API | PUBLISHING_YOUTUBE.md setup step 1 says to enable the **YouTube Analytics API**. The by-hand list in AUTOPILOT_IDENTITY.md now starts with: enable the API, add the permission on the consent screen, deploy, reconnect. |
| QAT-003 (Minor) | `NO_PERMISSION` is only `insufficientPermissions` and `ACCESS_TOKEN_SCOPE_INSUFFICIENT`. The general "forbidden" (for example a video of another channel) is logged for that Short and doesn't stop the others. A missing permission is logged too. |
| QAT-004 (Minor) | `analytics_through` is the last day asked for, a Pacific day. The doc says YouTube fills the last 2 to 3 days late. |
| QAT-005 (Minor) | `maxResults` is no longer sent with `id`. |
| QAT-006 (Minor), "within 6 hours" for good | The text before any numbers is now "No numbers yet: they are read from YouTube every 6 hours", which stays true. |
| QAT-007 (Minor), untested Google calls | The Tester added tests of the real `YouTube` class (request parameters, error mapping, answers) and of migration 0007 down and up. |
| QAT-008 (Polish) | The hover text is replaced by a visible line above the runs explaining "engaged" and "watched". |
| Question 1, reconnecting | **A real bug, fixed.** Reconnecting the same channel revoked the old token, and Google's revoke withdraws the app's whole access to that account, the new token included. Both autopilots would then have stopped publishing. Now the old token is only replaced. Switching to another channel still revokes it. |
| Question 2, a row of zeros | A row with zero views counts as "not in yet" (the screen keeps the waiting text). |
| Question 3, over 100% | Not known for Shorts. The page shows the number YouTube gives. To be checked on the first real numbers. |
| Question 4, storage | Shorts older than 28 days are fetched once a week, so no kept number is older than 7 days. Disconnecting deletes that channel's numbers. Deleting the account deletes them with the posts. |
| BUG-001 (Major) | A token refused on the statistics call marks the channel "reconnect", as uploads do. |
| BUG-002 (Minor) | Each Short is saved on its own, so a later refusal keeps it, and the count matches. |
| BUG-003 (Minor) | Google's reason is read from `error.details` too. |
| BUG-004 (Polish) | Singular for one: "1 view", "1 like", "1 new subscriber". |
| Tester: 2 developer tests out of date | Updated to the weekly refresh and to the Pacific day. |
| Observation: disconnect then reconnect | A disconnect deletes the channel's connection row, and its posts lose the link to it, so their old Shorts aren't fetched again and show "No numbers yet". Left as it is: their numbers were deleted on disconnect, as the storage rule asks. |
| Observation: another channel | The old channel's Shorts are tried with the new channel's token and fail one by one (logged). This doesn't block the new channel's numbers. Left as it is. |
