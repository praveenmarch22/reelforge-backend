# ReelForge: test report for autopilot identity, step 2 (I-1 narrator, I-2 owner's take, I-3 first second)

| | |
|---|---|
| Date | 2026-12-06 |
| Role | Tester (automated tests only; no product code changed, nothing committed, live server not touched) |
| Build tested | Uncommitted working trees of `backend` and `frontend` (migration 0006, `narrator` in L1/L2, new `SCRIPT_RULES`, `narrator_for`, `script_input`, `script_prompt`, Narrator field, queue label) |
| Kind of tests | Backend: pytest in the dev container (`api` service), offline mocks. Frontend: Vitest + Testing Library (jsdom) against the fake `fetch`. No Playwright: `src/mocks` has no autopilot handlers, so the page can't load against the mock API in a browser |
| Checked against | [AUTOPILOT_IDENTITY.md](../AUTOPILOT_IDENTITY.md) I-1 to I-3; [QA_REPORT_AUTOPILOT_IDENTITY.md](QA_REPORT_AUTOPILOT_IDENTITY.md) |

## 1. Results

| Suite | Command | Result |
|---|---|---|
| Lint | `ruff format reelforge_api tests; ruff check reelforge_api tests` | Pass (format changed no product file) |
| Backend regression | `pytest tests/test_autopilot.py tests/test_autopilot_full.py tests/test_autopilot_quiz.py tests/test_autopilot_quiz_more.py tests/test_schema.py tests/test_autopilot_identity.py` | **466 passed, 0 failed** (8 min 57 s) |
| Backend, script rewrite + identity again | `pytest tests/test_scenes_and_scripts.py tests/test_autopilot_identity.py` | **116 passed, 0 failed** |
| Identity file alone | `pytest tests/test_autopilot_identity.py` | 14 passed (3 runs in total, same result each time) |
| Frontend typecheck | `npx tsc --noEmit -p .` and `npm run typecheck` (app + e2e) | Pass |
| Frontend autopilot | `npx vitest run src/features/autopilot` | **125 tests: 124 passed, 1 failed** (BUG-001). Same result on 2 runs |

The full backend suite (about 50 minutes) and the Playwright suite were not run.

## 2. What was added

### Backend: `api/tests/test_autopilot_identity.py` (8 tests added to the 6 that were there)

| Test | What it checks |
|---|---|
| `test_the_narrator_at_its_limits` | Exactly 500 characters accepted; 500 accented letters accepted (characters, not bytes); `\r\n` stored as `\n` and counted as one character (600 sent, 499 stored); a tab kept; whitespace only saves `""`; `null` leaves the saved text alone; a number, a list, an object, a lone `\r` and an escape character are each refused with `fields.narrator`, and nothing changes |
| `test_saving_the_narrator_leaves_the_other_settings_and_a_refused_body_saves_nothing` | PATCH `{narrator}` changes only `narrator` in L1 and nothing in the quiz settings; with a bad `mix` (400) or `enabled: true` without a channel (409) the narrator is not saved either |
| `test_each_creator_gets_their_own_narrator` | Three creators (two narrators, one none): each run's script job has its own creator's narrator, `""` for the one with none, and the rules for all three. `narrator_for` agrees |
| `test_the_model_is_given_the_narrator_the_rules_and_the_owners_take` | End to end through the worker (the mock LLM's prompt recorded): the prompt has the quoted NARRATOR block, the voice rule, every `SCRIPT_RULES` line and the topic's angle (I-2 builds on it). A Reel made by hand by the same creator gets none of them |
| `test_a_regenerated_script_uses_the_narrator_saved_now` | B8 with instructions after the narrator changed: the job input and the prompt have the new narrator and the instructions. After clearing it, B8 keeps the rules and the prompt has no NARRATOR block |
| `test_a_script_job_queued_before_the_narrator_existed_still_runs` | A script job whose input has no `narrator` key (as queued by the previous version during a deploy) succeeds and the Reel gets scenes |
| `test_a_quiz_reel_rewritten_by_hand_gets_no_narrator` | B8 on a quiz autopilot Reel: `narrator` is `""` |
| `test_migration_0006_can_be_undone_and_reapplied` | With a legends row (narrator, mode, playlist name, queued topic) and a quiz row: down to 0005 drops the column and keeps both rows; up again re-adds it `NOT NULL DEFAULT ''`, every row `''`, other settings and the queue unchanged, and the narrator can be saved again |

The version checks in `test_schema.py`, `test_autopilot_full.py` (0004/0003 migrations, L1 shape, L2) and `test_autopilot_quiz_more.py` (0005 migration) were already updated to 0006 and `narrator` in this change; they pass.

### Frontend: `src/features/autopilot/AutopilotPage.test.tsx`, new describe block "the narrator: edge cases (added by the Tester)" (4 tests)

| Test | Result |
|---|---|
| Spaces added around the saved text don't offer Save; emptying the box offers Save, sends `{narrator: ""}` and Save goes away | Pass |
| A server that sends no `narrator` (older API) shows an empty box with the placeholder and no Save | Pass |
| A 400 with `fields.narrator` shows the reason in the panel's alert, keeps the typed text and keeps Save | Pass |
| A narrator changed elsewhere and read again by the 5-second poll is shown in the box, with no Save | **Fail: BUG-001** |

The queue label "The story and your take, in one line" is covered by the existing "adding and removing topics" tests, which find the field by that label.

## 3. Failures that point to product bugs

### BUG-001: the Narrator box keeps the old text after the page reads a newer narrator, and offers a Save that would put the old text back

Same issue as QA's QAI-009, which QA could only find by reading the code. This test reproduces it every time.

- **Test:** `frontend/src/features/autopilot/AutopilotPage.test.tsx`, "the narrator: edge cases (added by the Tester) > a narrator changed elsewhere is shown when the page reads the state again".
- **Steps to reproduce:**
  1. Open `/app/autopilot` with `settings.narrator = "Old voice."` and a run that is `running` (so L1 is read again every 5 s).
  2. On the server, change the narrator to "New voice, saved on another device." (for example in a second tab).
  3. Wait for the next read of L1 (5 s).
- **Expected:** the box shows "New voice, saved on another device." and no Save button, as the playlist name field does (checked with a control test that passed; it was not kept in the file).
- **Actual:** the box still shows "Old voice.". Because the draft now differs from the saved value, Save appears, and pressing it overwrites the newer narrator with the old one.
- **Cause (best reading):** `NarratorField` in `src/features/autopilot/AutopilotPage.tsx` keeps `useState(narrator)`, which is set once when the field is first drawn. `PlaylistField` and the mix editor are drawn with `key={settings.playlistTitle}` / `key={…mix…}`, so they start again when the saved value changes. `<NarratorField>` has no `key`. Adding `key={settings.narrator ?? ''}` would follow the same pattern.
- **Severity:** Minor (two tabs or two devices are needed, but the result is a silent overwrite).

No backend test failed.

## 4. Not covered, and why

- **Playwright (browser) tests for the Autopilot page:** `src/mocks` has no autopilot handlers, so the page can't load against the mock API. Adding handlers would change product code (`src/`). QA ran the page in Chromium with stubbed calls.
- **What the model writes** (I-2 opinion line adds no fact, I-3 name within 2 seconds, scene 1 stock query, length at 15 s): this depends on a real model and can't be checked with the mocks. See QAI-001, QAI-002 and QAI-004 in the QA report.
- **Scene rewrite (B9) on an autopilot Reel** gets neither the narrator nor the rules. This is not new; it is QA's question 3. No test was written until it's decided whether that's intended.
- **B8 on a quiz Reel gets the legends `SCRIPT_RULES`** (`is_autopilot` is true for quiz Reels). This is not new; it is QA's question 4. My test only checks that this case gets no narrator.
- **Narrator naming a real person** (QAI-005): there's no product rule yet to test against.
- **The full backend suite** (about 50 minutes): not run, as instructed. Every file that touches the autopilot, the quiz, the schema and script rewrites was run.

## 5. Flaky or skipped

Nothing flaky and nothing skipped. The identity file passed 3 times, the autopilot Vitest file gave the same result twice, and the new polling test uses the fake clock with no fixed sleeps.
