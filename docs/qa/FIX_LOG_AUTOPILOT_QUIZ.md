# Fix log: quiz autopilot and playlists

| | |
|---|---|
| Date | 2026-12-04 |
| Design | [AUTOPILOT_QUIZ.md](../AUTOPILOT_QUIZ.md) |
| Reports | [QA_REPORT_AUTOPILOT_QUIZ.md](QA_REPORT_AUTOPILOT_QUIZ.md), [TEST_REPORT_AUTOPILOT_QUIZ.md](TEST_REPORT_AUTOPILOT_QUIZ.md) |

## Found in a real local run (Gemini, ElevenLabs)

| # | Problem | Fix |
|---|---|---|
| R-1 | The timeline failed (500) on the intro and outro scenes: they have no countdown | Missing countdown counts as 0; the intro carries `secondsEach` for its card |
| R-2 | The first quiz came to 92 s, over the 90 s render limit | Shorter limits in the prompt, over-long fields dropped, and a whole-quiz estimate (QAQ-001 below). The next real quiz was about 77 s |
| R-3 | Every right answer was option A | The server moves each right option to a random letter, never the same for all three |
| R-4 | One fact was wrong ("broke the record" for a record only equalled), and the answer check passed it | A third call checks the question, answer and fact sentence as written; the prompt avoids equalled or shared records |
| R-5 | A failed quiz job left its Reel in "scripting", so the run never failed | The quiz job's stop step puts the Reel back to draft, as a script job does |
| R-6 | The intro card was invisible on the first frame (the thumbnail) | The intro card shows from frame 0 |

## QA findings

| # | Severity | Fix |
|---|---|---|
| QAQ-001 | Major | `quiz.estimated_length` counts every line read aloud, the countdowns and the gaps; a question that would take the quiz over 80 s is left out |
| QAQ-002 | Minor | Design and screen now say about 75 to 80 s and about 9 credits |
| QAQ-003 | Minor | Each layout part names its scene id; any reorder, removal or replacement ends the quiz layout |
| QAQ-004 | Minor | Every question asked in the run, kept or not, goes on round 2's "don't repeat" list |
| QAQ-005 | Minor | A question repeated within one answer is kept once |
| QAQ-006 | Minor | Connecting a different channel clears both autopilots' playlist ids |
| QAQ-007 | Minor | Quiz image prompts aren't name-stripped (no one is named) |
| QAQ-008 | Minor | `quiz` is on the language-model queue |
| QAQ-009 | Minor | Approving a Reel published by hand also adds it to the playlist |
| QAQ-010 | Minor | Tests added (here and by the Tester) |
| QAQ-011 | Polish | The reconnect notice says to press Change channel and pick the same channel |
| QAQ-012 | Polish | Credit history says "Quiz questions" |
| QAQ-013 | Polish | Wording left as is (it says what to expect: the next run asks again) |
| QAQ-014 | Polish | AUTOPILOT.md, AUTOPILOT_QUIZ.md and PROJECT_STATUS.md updated |
| Question 1 | | Quiz post text is fixed by the server (no caption job), so it can't give answers away |
| Question 2 | | Documented under "Limits to know": skip the run to drop a wrong quiz |
| Question 3 | | Letters are random per question (R-3) |
| Question 4 | | Playlists are made as visible as the autopilot's Shorts |

## Tester bugs

| # | Severity | Fix |
|---|---|---|
| BUG-001 | Minor | Undoing migration 0005 refunds a quiz still being written and puts its Reel back to draft |
| BUG-002 | Minor | Each Remove button names the run's date |
| Note | | A playlist quota failure says "YouTube's daily limit is reached; the next Short is added", not the upload message |

Left as is: the language-model queue's 240 s soft limit is shared by up to six quiz calls (each takes a few seconds; a slow provider fails the run, which is refunded and retried at the next time).
