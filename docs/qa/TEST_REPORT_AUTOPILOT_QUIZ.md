# ReelForge: test report for the quiz autopilot

| | |
|---|---|
| Date | 2026-12-04 |
| Role | Tester (automated tests only; no product code changed) |
| Build tested | `backend/` and `frontend/` working trees, quiz autopilot uncommitted, **after** the QAQ fixes. Those fixes are: whole-quiz length budget, layout tied to scene ids, rejected or repeated questions not asked again, `quiz` on the llm queue, playlist reset when the channel changes, quiz image prompts not name-stripped, approve of a Reel published by hand adds it to the playlist, playlist privacy follows visibility, fixed quiz post text, random answer letters, and `quiz_facts` |
| Kind of tests | Backend: pytest in the `api` container against `reelforge_test` with the offline mocks, one pytest at a time. Frontend: Vitest, Testing Library and jsdom against the fake `fetch` in `src/test/fakeApi.ts` |
| Checked against | [AUTOPILOT_QUIZ.md](../AUTOPILOT_QUIZ.md) (Q-1 to Q-6, L9 to L11, and L5 to L7 on quiz runs); [QA_REPORT_AUTOPILOT_QUIZ.md](QA_REPORT_AUTOPILOT_QUIZ.md) (the QAQ-010 coverage gaps) |

## 1. Results

| Suite | Command | Result |
|---|---|---|
| Backend, new file | `pytest tests/test_autopilot_quiz_more.py` | **68 tests: 67 passed, 1 failed** (BUG-001). Same result on 2 runs |
| Backend, existing autopilot files | `pytest tests/test_autopilot_quiz.py tests/test_autopilot.py tests/test_autopilot_full.py` | **373 passed**, 0 failed (7 min 58 s) |
| Frontend typecheck | `npm run typecheck` | Pass |
| Frontend, new file | `npx vitest run src/features/autopilot/AutopilotQuiz.test.tsx` | **23 tests: 22 passed, 1 failed** (BUG-002). Same result on 2 runs |
| Frontend, all unit and component tests | `npm test` | **1009 tests: 1008 passed, 1 failed** (26 files). The one failure is BUG-002 |
| Frontend end to end | `npm run test:e2e` | **Not a valid result: 15 passed, 191 failed (38.8 min).** Playwright reused a dev server that was already running on port 5173 (PID 24312), apparently in real-backend mode, so the MSW demo login the e2e specs depend on was missing. The failure screenshots show a plain login page. This is the environment, not the quiz change: no e2e spec touches the autopilot. The running server was not stopped. Rerun with port 5173 free, or with a mock-mode dev server |

Not run: the whole backend suite (about 50 minutes; not asked for).

## 2. What was added

| File | Tests | What |
|---|---|---|
| `backend/api/tests/test_autopilot_quiz_more.py` | 68 (with `parametrize`) | Quiz slot rules, refused starts, L5, L6 and L7 on quiz runs, L9 and L10 field rules, Q-3 and Q-4 for the quiz playlist, Q-5 for replaced, copied and edited scenes, a quiz near the length limit, migration 0005 with quiz rows |
| `frontend/src/features/autopilot/AutopilotQuiz.test.tsx` | 23 | Keyboard use of the Legends and Quiz tabs, error states on the Quiz tab, Skip, Stop and Remove on quiz runs, polling |

### Covered: backend

- **Slots (AP-6, AP-11, AP-12, Q-2) for the quiz kind:**
  - A quiz still being made at its next time leaves that slot open. It runs once at the first check after the earlier quiz ends, and is not made twice.
  - A quiz started by hand (L11) makes the slot wait too.
  - A slot still waiting at midnight is dropped.
  - A quiz waiting for approval does not hold up the next quiz.
  - A legends Reel being made does not hold up the quiz, and the reverse.
  - Quiz and legends runs are listed separately.
  - A quiz time added after its hour has passed does not run today.
  - A disabled account gets no quiz.
- **Refused start:**
  - A scheduled quiz refused for credits (402) or by the hourly limit (429) is shown as a failed run with the reason. The slot is marked handled. No project or job is left and nothing is charged. It is not retried every hour, and the next time runs.
  - L11 refused for credits returns `409 not_started` with the reason, lists the failed run and uses no slot.
- **L5, L6, L7 on quiz runs:**
  - Stop while the questions are being written: the job finishes and the Reel stays a draft with 8 scenes. No voice, visual or render job is started, and the next quiz can start at once.
  - Stop when the Reel is ready: nothing is rendered, uploaded or added to a playlist.
  - A failed quiz can be removed from the list.
  - Skip keeps the rendered Reel and publishes nothing.
  - Approve and skip are refused with `not_waiting` on a running quiz.
  - Approve publishes with the quiz's own visibility (not the legends one) and the fixed post text. Approving a second time publishes nothing more.
  - Approve after an edit sends the Reel back to be made and it waits again.
  - A quiz Reel deleted during writing or once ready fails the run, with no job left active.
  - Another creator gets `404` on approve, skip and delete.
- **L9 and L10:**
  - 29 refused bodies, each naming its field with nothing saved. These include out-of-range or duplicate hours, bad mixes, a 61-character or multi-line playlist name, the legends-only `autoRefill`, `tone` and `targetSeconds`, and the read-only `playlist`, `playlistAllowed` and `lastSlotAt`.
  - A body that is not an object is refused.
  - Turning the quiz on without a channel saves nothing else. Turning it off needs no channel.
  - Each setting is saved on its own and the legends settings are untouched.
  - Unverified-email and CSRF rules hold on L10 and L11.
  - L9 shows at most 30 runs, newest first.
- **Q-3 and Q-4 for the quiz playlist:**
  - A quota failure is noted on the run and the next quiz is added.
  - A deleted quiz playlist is made again, and the legends playlist is left alone.
  - Renaming the quiz playlist leaves the legends playlist alone.
  - Publishing without the playlist permission notes "reconnect".
  - Approving a quiz published by hand while the connection is `reconnect_required` or removed: the run is published and the note says why it is not in the playlist.
- **Q-5 and QAQ-001:**
  - A scene deleted and replaced at the same place ends the quiz layout, even though there are 8 scenes again.
  - A copied scene ends the layout.
  - Editing a scene's words keeps the layout.
  - Reordering back to the quiz's own order brings the layout back.
  - A quiz the job accepts near the length limit (estimate between 60 and 80 s) is rendered under 90 s and reaches approval.
- **Migration 0005:**
  - Undone and applied again with quiz settings, a published quiz with a playlist, a failed quiz and a queued quiz job present.
  - After the downgrade: the quiz rows and the `quiz` jobs are gone, every other job and every Reel stays, and the ledger is unchanged.
  - After the upgrade: the legends settings come back with "Sports Legends", the quiz starts from its defaults and works again, and `kind` refuses other values.

### Covered: frontend

- **Tabs from the keyboard:**
  - The tab list is one Tab stop.
  - The arrow keys (left, right, up and down) choose and focus a tab and wrap round. Home and End go to the first and last tab. Other keys do nothing.
  - Enter and Space choose a tab.
  - The panel is labelled by its tab and `?tab=quiz` is kept in the address. An unknown `?tab=` opens Legends.
- **Errors on the Quiz tab:**
  - The quiz can't be loaded (500), or the server can't be reached.
  - Turn on refused with `409 not_connected`.
  - A playlist name refused with 400 shows that field's message.
  - Make a quiz now refused for credits: the reason shows and the failed run appears without waiting for a poll.
  - Make a quiz now while one is already being made.
  - A failed quiz shows its reason.
  - A published quiz with a playlist note shows the note.
  - Publish refused with `reconnect_required`.
- **Skip, Stop and Remove on quiz runs:**
  - Skip and Stop update the quiz list (the QAQ-010 frontend gap).
  - Declining the Stop question stops nothing.
  - A failed quiz can be removed.
  - A Skip or Stop that fails says so.
- **Polling:** the tab checks every 5 s while a quiz is being made and slows down once it waits for approval. Legends is not polled while hidden.

### Not covered yet

- The Celery soft limit for a quiz job (QAQ-008, rest): 240 s for up to six model calls. This needs a slow real provider.
- Real voice durations against the length estimate (QAQ-001 margin). The mock voice uses the same 2.5 words a second as the estimate.
- The Quiz tab in a real browser. `src/mocks` has no autopilot handlers, so Playwright can't load the page.

## 3. Bugs found

### BUG-001 (Minor): undoing migration 0005 while a quiz is being written leaves its Reel stuck in `scripting` and keeps the reserved credit

- **Test:** `test_autopilot_quiz_more.py::test_migration_0005_undone_while_a_quiz_is_being_written_leaves_no_stuck_reel_or_lost_credit`
- **Steps:**
  1. With a balance of 100, `POST /autopilot/quiz/run`. The quiz job is queued and 1 credit is reserved.
  2. Before a worker takes the job, run `flask db downgrade 0004`.
- **Expected:** the Reel is left as a `draft` (as `Quiz.on_stop` leaves a stopped quiz) and the credit comes back (balance 100).
- **Actual:** the project stays `scripting` with no job to finish it, so scene edits are refused for good. The balance is 99.
- **Cause:** the downgrade runs `DELETE FROM jobs WHERE type = 'quiz'` on queued and running jobs as well. That bypasses `jobs.fail` and `on_stop`, so there is no refund and the project status is not reset.
- **Fix:** before the delete, set `scripting` projects that have an active quiz job to `draft`, and refund the active jobs' `credits_reserved`. Or refuse to downgrade while quiz jobs are active.

### BUG-002 (Minor, accessibility): failed or skipped quiz runs all get the same "Remove" button name

- **Test:** `AutopilotQuiz.test.tsx` > "quiz tab: Skip, Stop and Remove" > "with two failed quizzes, each Remove button says which run it removes"
- **Steps:** open `/app/autopilot?tab=quiz` with two failed football quizzes in the runs list.
- **Expected:** each Remove button's accessible name says which run it removes.
- **Actual:** both are "Remove Football quiz from the list".
- **Cause:** `Runs` in `AutopilotPage.tsx` builds the label from `r.subject`, and every quiz run's subject is "<Sport> quiz".
- **Fix:** add the date (`runOn`) or the title or first question to the label.

## 4. Other observations (no failing test)

- **Wording of the Q-4 note:** a playlist quota failure is noted as "Not added to the playlist: YouTube's daily upload limit is reached…". The upload worked; it is the playlist call that hit the quota.
- **Wording of the Q-3 note:** the note for an expired or removed connection ("reconnect YouTube to allow playlists") is the same one used for a missing permission. It is understandable, but it is not about permission.
- **QAQ-012 is still open:** the credits history shows the raw job type "quiz".
- **`aria-controls` on the tabs:** the unselected tab's `aria-controls` points to a panel id that is not in the page, because only the chosen panel is rendered. This is polish.
- **Reply to L6, L7 and L5 on quiz runs:** they answer with the legends state. This is as designed, and the frontend refetches the quiz state; the tests confirm the quiz list updates.
