# QA report: quiz autopilot and autopilot playlists

| | |
|---|---|
| Date | 2026-12-04 |
| Scope | The uncommitted change in `backend` and `frontend`: migration 0005, `quiz.py`, the `quiz` job, kind-aware autopilot, L9 to L11, playlists, the quiz card in the renderer, the Legends/Quiz tabs |
| Reviewed against | `docs/AUTOPILOT_QUIZ.md` (design, 2026-12-04), `docs/AUTOPILOT.md` (AP-1 to AP-12, L1 to L8) |
| Verdict | **Pass with issues.** No Blocker. 1 Major, 9 Minor, 4 Polish, 4 questions |

## How this was checked

- **By reading:** every finding and pass below unless marked otherwise. The code was read as it stood at about 19:00; `job_types.py`, `prompts.py` and `test_autopilot_quiz.py` changed during the review (a fact-check call and option shuffling were added), and the current version is what is reviewed.
- **By running:**
  - `npx vitest run src/features/autopilot` in `frontend`: 96 of 96 pass.
  - The real `check_quiz`, `checked_questions`, `estimated_seconds` and `voice_credits` in the API container (pure functions, no database, no pytest), with the scene narration built exactly as `quiz.fill_project` builds it, and the timeline arithmetic of `timeline.build` (narration estimate + 0.3 s padding + 5 s countdown on question scenes).
  - `diff` of `backend/renderer/src/{QuizCard,Scene,types}` against `frontend/src/remotion/`: identical.
- **Not run:** backend pytest (the shared test database is in use). The screen was not driven in a browser: `frontend/src/mocks` has no autopilot handlers, so the page cannot load against the mock API.

## Findings

### QAQ-001 (Major): a quiz that passes the length check can be longer than 90 seconds; the render is refused and the run fails after its credits are spent

- **Where:** `api/reelforge_api/job_types.py:474-477` (`QUESTION_MAX, OPTION_MAX, FACT_MAX = 120, 40, 130`, `QUIZ_CHARS_MAX = 210`), `quiz.py` `fill_project`, `renders.py:150` (`409 too_long`), `autopilot.py` `advance` (`status == "ready"` → `_fail`).
- **Requirement:** AUTOPILOT_QUIZ.md Decisions ("About 60 seconds"); the 90 s render limit (`MAX_SECONDS`); the code comment at `job_types.py:475` says three questions within these limits "stay under 90 seconds".
- **What happens:** the limits are per question and count only the model's text. The spoken narration adds "Question one. … Is it A, …; B, …; or C, …?" and "It's A, <option>! " (the right option is read twice), plus 0.3 s padding per scene and 5 s per countdown. Three questions within the limits can reach well over 90 s. The run then goes `draft → generating → ready`, `start_render` raises `409 too_long`, and `advance` fails the run. The questions, voice and visuals were already charged and are not refunded (those jobs succeeded).
- **Steps to reproduce:** feed `check_quiz` three questions such as `{"question": "In the 1999 final of the cup, who was it that got the goal that won it for his side in the last of the added time?", "options": ["Ole Gunnar Solskjaer", "Teddy Sheringham", "Dwight Yorke"], "answer": 0, "fact": "It was the third of three in a row."}` (197 characters, all individual limits met). All three are accepted. Build the eight narrations as `fill_project` does.
- **Expected:** a quiz the check accepts always renders (under 90 s).
- **Actual:** estimated length 93.8 s; render refused; run failed.
- **Verified:** by running the real `check_quiz` and `estimated_seconds` in the API container. Real voice durations differ from the 2.5 words/s estimate (numbers like "1999" take longer to say), so the margin is smaller than the estimate suggests.
- **Fix:** check the whole quiz, not each question: after choosing three, estimate the full narration with `estimated_seconds` exactly as the scenes will read it, add the countdowns and padding, and swap out the longest question if the total is over about 80 s. Or bring the caps down to the prompt's own (90 / 25 / 90). Add a test that a quiz at the limits renders.

### QAQ-002 (Minor): at the prompt's own limits a quiz runs about 80 seconds, not about 60, and costs about 9 credits, not 7

- **Where:** `prompts.quiz_prompt` (question 90, option 25, fact 90 characters), `quiz.fill_project`; screen text "About 7 credits" and "210 credits a month" in `AutopilotPage.tsx` (QuizTab).
- **Requirement:** AUTOPILOT_QUIZ.md Decisions: "About 60 seconds"; "the voice about 4 … about 7 credits a quiz"; Limits: "about 210 a month".
- **What happens:** with short questions (about 35 to 50 characters) the estimate is 62 to 64 s and the voice is 4 credits. With questions near the prompt's limits it is 80.6 s, 63 s of narration, so the voice is 6 credits (2 per started 30 s) and the quiz about 9.
- **Verified:** by running the narration estimate (scratch copy of the arithmetic; the same copy matched the real code to the frame for QAQ-001's case).
- **Fix:** lower the prompt's limits, or state "60 to 80 seconds, 7 to 9 credits" in the design and on the screen.

### QAQ-003 (Minor): reordering scenes, or replacing one, keeps the quiz card on the wrong scenes (Q-5)

- **Where:** `quiz.py:149-156` (`layout_for` only compares the number of scenes).
- **Requirement:** AUTOPILOT_QUIZ.md "The layout" and Q-5: "If the creator adds, removes or reorders scenes by hand, the layout no longer matches and the Reel renders as an ordinary one."
- **Steps to reproduce:** make a quiz (L11) → open the Reel → `POST /projects/:id/scenes/reorder` moving scene 3 (answer 1) before scene 2 (question 1). Or delete one scene and add a new one. Or regenerate the script into eight scenes.
- **Expected:** the Reel renders as an ordinary one.
- **Actual:** the layout still applies by position: the answer card (right option highlighted) shows before the question, and the 5 s countdown hold moves to whichever scene is now second. A new blank scene gets a question card.
- **Verified:** by reading. The only Q-5 test (`test_q5_an_edited_quiz_renders_as_an_ordinary_reel`) deletes a scene, which changes the count.
- **Fix:** store the scene ids in `settings.quiz.layout` and require the ordered ids to match.

### QAQ-004 (Minor): a question the second opinion rejected can come back in the second round and be published

- **Where:** `job_types.py` `Quiz.work` (`avoid = [*i.get("avoid", []), *(q["question"] for q in kept)]`; `fresh` filters only against `kept`).
- **Requirement:** AUTOPILOT_QUIZ.md Decisions: "A question it answers differently, or isn't sure of, is dropped."
- **What happens:** in round 2 the model is told not to repeat the kept questions, but not the rejected ones. Models often repeat a favourite question; it is checked again, and a second, independent check can say "sure" this time. The rejection is then undone.
- **Verified:** by reading.
- **Fix:** add every round-1 candidate (kept or not) to `avoid`, and drop any round-2 candidate whose text matches a rejected one.

### QAQ-005 (Minor): the same question twice in one answer is kept twice

- **Where:** `job_types.py` `check_quiz` (no de-duplication), `Quiz.work` (`fresh` compares only with `kept`, which is empty in round 1).
- **Requirement:** AUTOPILOT_QUIZ.md Decisions: "three questions"; Q-6 (no repeats).
- **Steps to reproduce:** model answer with the same question two or three times.
- **Expected:** one copy is kept.
- **Actual:** `check_quiz` returns all three copies and `checked_questions` keeps all three; the Short asks the same question three times.
- **Verified:** by running `check_quiz` and `checked_questions` in the API container.
- **Fix:** de-duplicate by lower-cased question text in `check_quiz`.

### QAQ-006 (Minor): after switching to another YouTube channel, the stored playlist belongs to the old channel and every add fails

- **Where:** `autopilot.py:716` (`playlist_exists` then `add_to_playlist`), `connections.py` (a new connection keeps `autopilot_settings.playlist_id`).
- **Requirement:** Q-4: "a deleted playlist is made again next time".
- **Steps to reproduce:** publish one Short (playlist made) → Settings → Change channel to a second channel → the next run publishes.
- **Expected:** a playlist is made on the new channel.
- **Actual:** if the old playlist is public, `playlists.list?id=` still finds it, `playlistItems.insert` is refused (not the owner), and every run notes "Not added to the playlist" indefinitely. Renaming the playlist is the only way out.
- **Verified:** by reading; the YouTube behaviour is from the Data API (a public playlist is readable by id from any account).
- **Fix:** store the channel id with the playlist id (or clear `playlist_id` on both kinds when the connected channel changes), and on a "forbidden"/"not found" from the insert, clear it so it is made again next time.

### QAQ-007 (Minor): if a quiz scene falls back to an AI image, the prompt is spoiled by the legends rules

- **Where:** `autopilot.py` `image_prompt_for` (used by `visuals._make_image`, including the free stock fallback).
- **Requirement:** AUTOPILOT_QUIZ.md "The scenes": "a stock background for the sport".
- **What happens:** quiz topics have `subject = "Football quiz"`. `image_prompt_for` replaces the subject's words in the scene prompt with "the athlete", so "football stadium lights, wide shot, no people in focus" becomes "the athlete stadium lights, wide shot, no people in focus", with the "figures only from behind" rule in front. Cricket is affected the same way; Formula 1 is not.
- **Verified:** by reading.
- **Fix:** apply the name stripping only to `kind == "legends"` topics.

### QAQ-008 (Minor): the `quiz` job is missing from the job queue and time-limit tables

- **Where:** `jobs.py:37` (`QUEUES`), `credits.py` (`NOTES`).
- **Requirement:** task design rule 3 (stuck jobs), as applied to every language-model job.
- **What happens:** `quiz` goes to the `default` queue (it is still consumed by the main worker, so it runs). `fail_stuck` uses the 15-minute default instead of the 5-minute language-model limit, so a stuck quiz takes about 16 minutes to fail. The Celery limit is the language-model one (240 s soft) for a job that now makes up to six model calls (questions, check, fact check, twice), each with retries and fallback; with a slow provider it can hit `timed_out`.
- **Verified:** by reading.
- **Fix:** add `"quiz": "llm"` to `QUEUES` and give the quiz a longer soft limit (or split the check into its own job). See also QAQ-012 for `NOTES`.

### QAQ-009 (Minor): approving a Reel that was already published by hand marks it published but does not add it to the playlist

- **Where:** `routes/autopilot.py:202` (`if project.status == "posted": topic.status = "published"` with no `add_to_playlist`).
- **Requirement:** AUTOPILOT_QUIZ.md Decisions: "After a Short is published it is added to that playlist."
- **What happens:** the same situation reached through `advance` (`status == "posted"`) does call `add_to_playlist`; this path doesn't.
- **Verified:** by reading.
- **Fix:** call `autopilot.add_to_playlist(topic.id)` after the commit.

### QAQ-010 (Minor): gaps in test coverage

Backend (read, not run):

- No test that a quiz at the length limits renders (QAQ-001), or of `409 too_long` on a quiz run.
- Q-5 is tested only by deleting a scene; reorder is not tested (QAQ-003).
- Migration 0005 has no test of its own. The existing 0003/0004 round-trip tests pass through 0005's downgrade only with no quiz rows. Nothing checks that a downgrade with quiz settings, quiz topics and `quiz` jobs present succeeds, or that the upgrade gives existing rows `playlist_title = 'Sports Legends'`.
- The quiz slot rules are not tested: a quiz still running when its time comes (AP-11, slot left open), a scheduled quiz refused at the start (402 or 429: slot marked handled and the run shown failed).
- L5 (delete or stop) and L7 (skip) on a quiz run are not tested. The approve test checks only `status_code in (200, 202)`.
- Q-3 is tested only with a missing scope, not with a disconnected or `reconnect_required` account.
- Round 2 is never exercised with a repeat of a rejected question (QAQ-004), and duplicates within an answer aren't tested (QAQ-005).
- `test_slot_handling_follows_it_is` ends with `assert slot(15, day=2)`, which is always true (it builds a datetime). It should check the quiz's `lastSlotAt`. The test name also reads as a leftover.

Frontend (run): the delete and skip cache refresh for a quiz run is not tested (approve is).

### QAQ-011 (Polish): the reconnect notice links to a page whose button says "Change channel"

- **Where:** `AutopilotPage.tsx` `PlaylistField` ("Reconnect YouTube once"), `SettingsPage.tsx:281` (a connected account shows only "Change channel" and "Disconnect").
- **Requirement:** AUTOPILOT_QUIZ.md Decisions: "an existing connection must be reconnected once".
- **What happens:** "Change channel" does start the OAuth flow again and grants the new scope, but nothing on the Settings page says so or mentions playlists.
- **Verified:** by reading.
- **Fix:** label the button "Reconnect" (or add "Reconnect to allow playlists") when `playlistAllowed` is false.

### QAQ-012 (Polish): the credits history shows the raw job type "quiz" / "Refund: quiz"

- **Where:** `credits.py` `NOTES` (no `quiz` entry; `NOTES.get(job.type, job.type)`).
- **Verified:** by reading.
- **Fix:** add `"quiz": "Quiz questions"`.

### QAQ-013 (Polish): the Q-1 failure message differs from the design

- **Where:** `job_types.py:607`.
- **Requirement:** Q-1: "the run fails with 'Not enough questions could be checked'".
- **Actual:** "Not enough quiz questions could be checked. The next run asks again." (stored with code `provider_failed`).
- **Verified:** by reading. Either text is fine; align the doc or the code.

### QAQ-014 (Polish): the documents don't describe what was built

- `docs/API_DESIGN.md` and `docs/AUTOPILOT.md` (group L table) have no L9 to L11 and no `playlistTitle` / `playlist` / `playlistAllowed` on L1/L2. `PROJECT_STATUS.md` doesn't mention the milestone.
- `AUTOPILOT_QUIZ.md` doesn't mention the fact-check call (a third model call per round) or that the right options are shuffled to A, B and C once each.
- **Verified:** by reading (grep for "quiz" and "playlist").

## What passed

By reading unless marked:

- **Migration 0005:** the upgrade adds `kind` with a check, moves the key to `(user_id, kind)`, adds `playlist_title` (`'Sports Legends'` for existing rows, as decided) and `playlist_id`, rebuilds the topics index with `kind`, and adds `quiz` to `jobs_type_check` (the list is 0003's plus `quiz`). The downgrade deletes quiz jobs, topics and settings *before* dropping `kind` and restoring the one-column key, so it can't fail on duplicate `user_id`. `credit_ledger.job_id` has no foreign key, so deleting quiz jobs is safe.
- **Kinds kept apart:** `_busy` is per kind (Q-2). `next_topic`, `pick_sport`, `suggest`, `refill_if_low` and the L1 list filter on `legends`, so quiz runs don't skew the legends mix or block a legends run. `publish`, `advance` (auto or approve) and `add_to_playlist` read the run's own kind's settings, so the quiz's mode, visibility and playlist apply.
- **Quiz run state machine:** the project starts `scripting`. A successful job fills eight scenes and the run goes on as an ordinary autopilot run. A failed or cancelled job leaves an empty `draft` (`Quiz.on_stop`), and `advance` fails the run with the quiz job's own message. `jobs.fail` refunds the question credit (Q-1).
- **Slots:** `start_quiz` follows `start_next`. A slot already handled is ignored. A busy quiz leaves the slot open (AP-11). A refused start marks the slot handled and shows a failed run. A run started by hand (L11) doesn't count as a slot. L10 changing the times applies AP-12 through the shared `_update`.
- **L9 to L11:** L10 refuses fields only the legends autopilot has. Turning it on needs a connected channel. L11 returns `409 not_started` while a quiz is being made.
- **Playlists:** a missing permission notes the reason and keeps the Short published (Q-3). A quota or other failure is noted (Q-4). A deleted playlist (not found) is made again. An empty name means no playlist. A new name clears `playlist_id`. The `youtube` scope is requested for new connections, and `playlistAllowed` accepts `youtube` or `youtube.force-ssl`.
- **Timeline and renderer:** the 5 s hold is added to question scenes only. The countdown is drawn over the last 5 s of the scene (after the voice and padding) and counts 5 to 1. The answer scene highlights the right option. Captions are off. The renderer files are identical in both repos (verified by `diff`).
- **Frontend cache keys:** `['autopilot', 'quiz']` sits under `['autopilot']`. Each mutation writes its own key and refetches the other exactly. Errors refetch both. Approve, skip and delete (which answer with the legends state) refresh the quiz tab. Each tab polls on its own runs. The tab is kept in `?tab=`. Verified by running vitest (96/96), including "a quiz waiting for approval can be published from the Quiz tab".

## Questions

1. **Can the post title give an answer away?** `_start_caption` passes the whole narration, answers included, to the caption model. Should quiz captions be told not to reveal answers?
2. **How should a creator fix a wrong answer while approving?** Editing a scene's narration doesn't change `settings.quiz`, so the card still shows the old question and highlights the old answer. The design relies on approve-first mode to catch wrong answers but gives no way to correct one other than breaking the layout (Q-5).
3. **Is the A/B/C pattern intended?** `shuffled` gives the three right answers A, B and C once each. A viewer who knows two answers can work out the third.
4. **Should the playlist's privacy follow the autopilot's visibility?** Playlists are always created `public`, even when the autopilot publishes `unlisted` or `private`.
