# QA report: autopilot identity, step 2 (I-1 narrator, I-2 owner's take, I-3 first second)

| | |
|---|---|
| Date | 2026-12-06 |
| Scope | The uncommitted change in `backend` and `frontend`: migration 0006 (`autopilot_settings.narrator`), `narrator` in L1/L2 (legends only), the new `autopilot.SCRIPT_RULES`, `narrator_for` and `script_input`, `prompts.script_prompt`, the Narrator field and the queue label on `/app/autopilot`. Also the 3 real Gemini scripts (Messi 2012, Baggio 1994, Zidane 1998) made locally with the new prompt and the draft narrator |
| Reviewed against | `docs/AUTOPILOT_IDENTITY.md` (I-1 to I-3, "Each Short stays checked as now: real facts only, no real person shown (QAP-001)"), `docs/AUTOPILOT.md` (Decisions, L1/L2, Data), `docs/AUTOPILOT_QUIZ.md` |
| Verdict | **Pass with issues.** No Blocker. 1 Major, 5 Minor, 3 Polish, 4 questions |

The mechanics are sound: the narrator is saved, validated, kept to legends, reaches the first script and every regenerated one, and stays out of the quiz and hand-made Reels. I-1 and I-3 are met in all three sample scripts. The problem is facts. The new "something new every 6 to 8 seconds: a number, a twist" rule pushes against the "if unsure, leave it out" rule, and in the three samples there is one wrong fact, one statistic that can't be checked, and one "opinion" line that adds a fact. Fix QAI-001 before deploying, especially for the fully automatic mode.

## How this was checked

- **By reading:** the full `git diff` of both repos, migration 0006, `test_autopilot_identity.py`, and the surrounding code (`script_input`, B8 `regenerate_script`, `job_types.Script`, `check_script`, `timeline.too_long`, `renders.start_render`, `autopilot_topics_prompt`, `rewrite_scene_prompt`, `QuizSettingsBody`, `Body` with `extra="forbid"`).
- **By running:** the Autopilot page in Chromium (Playwright) on a Vite dev server with the mock API off and every `/api/v1` call stubbed in the browser. `src/mocks` has no autopilot handlers, so the page can't load against the mock API. The stubs return L1/L9 and accept or refuse L2. Scripts are in the scratch folder (`narrator.cjs`).
- **Script content:** the three Gemini scripts in the hand-off were checked against widely documented facts from my own knowledge. Gemini was not run again.
- **Not run:** backend pytest (another agent is running it) and frontend vitest. Nothing was run against the local Docker stack. Its database is at **0005**, but the API container already has the new code, so locally `GET /autopilot` will fail on the missing `narrator` column until `alembic upgrade` runs. This is an environment state, not a defect, but it shows the deploy order: migration 0006 must run before the new code on the server.

## Test cases

| # | Requirement | Steps | Expected | Result |
|---|---|---|---|---|
| TC-ID-001 | I-1, L1 | GET /autopilot on a fresh account | `settings.narrator == ""`. Not present in GET /autopilot/quiz | Pass (read; test `test_the_quiz_has_no_narrator`) |
| TC-ID-002 | I-1, L2 | PATCH `{"narrator": "  text\nline 2  "}` | 200, stored trimmed, line break kept | Pass (read: `_text` trims and normalises CRLF) |
| TC-ID-003 | I-1, L2 | PATCH 501 characters; PATCH with a NUL or other control character | 400 `validation_error`, field `narrator` | Pass (read) |
| TC-ID-004 | I-1, L2 | PATCH `{"narrator": ""}` after a narrator was set | 200, cleared | Pass (read, and run in the browser: the screen sends `{"narrator": ""}`) |
| TC-ID-005 | I-1, L10 | PATCH /autopilot/quiz `{"narrator": "x"}` | 400 (unknown field) | Pass (read: `QuizSettingsBody` + `extra="forbid"`) |
| TC-ID-006 | I-1 | Migration 0006 up on a database with existing legends and quiz rows, then down | Column added NOT NULL DEFAULT '', rows untouched; down drops it | Pass (read) |
| TC-ID-007 | I-1 | Scheduled or "Make the next one now" legends run with a narrator set | Script job input has `rules = SCRIPT_RULES` and `narrator` | Pass (read: `start_next` passes `settings.narrator`) |
| TC-ID-008 | I-1 | B8 Rewrite script (with instructions) on a legends autopilot Reel | Keeps the rules and the current narrator | Pass (read: `script_input` → `narrator_for`) |
| TC-ID-009 | I-1, AUTOPILOT_QUIZ | Quiz run; B8 on a quiz project | No narrator | Pass (read: the quiz uses its own `quiz` job; `narrator_for` joins on `kind == "legends"`) |
| TC-ID-010 | I-1 | Reel made by hand (B1), B8 on it; duplicate of an autopilot Reel | No narrator, no autopilot rules | Pass (read: `is_autopilot` false; the copy has no topic row) |
| TC-ID-011 | I-1, prompt safety | Narrator containing `>>>` or `<<<` | Quoted, markers broken up, can't end the quote | Pass (read: `_quoted`; test asserts `< < <`) |
| TC-ID-012 | I-1 | Narrator that names a real commentator | Refused or warned (impersonation, QAP-001) | **Fail**, see QAI-005 |
| TC-ID-013 | I-2 | Topic "Subject (football legend): angle" | One first-person opinion line built on the angle, adding no fact | Partial: present in 3/3 samples; the Zidane line adds a fact (QAI-001) |
| TC-ID-014 | I-2 | Queue screen | Says what the angle is for | Partial, see QAI-003 |
| TC-ID-015 | I-3 | Scene 1 of each sample | Opens on the surprising fact, names the legend within 2 s, no "Did you know" | Pass in 3/3 samples. The rule itself is weaker than the spec (QAI-002) |
| TC-ID-016 | I-3 | First stock query | Shows the moment, not a stadium, no person | Pass for Messi ("soccer ball goal net"). The other two weren't supplied |
| TC-ID-017 | QAP-001 | Every number and claim in the 3 samples | Widely documented, correct | **Fail**, see QAI-001 |
| TC-ID-018 | Length, 90 s | Fixed narrator lines at 15/30/60 s | Fit the word budget | 30 s sample fits (about 68 words ≈ 27 s). At 15 s there's a problem, see QAI-004 |
| TC-ID-019 | UI | Narrator field shown, labelled, prefilled; Save only when changed | Yes | Pass (run) |
| TC-ID-020 | UI | Paste 600 characters | Kept to 500, user told | Partial: cut to 500 silently (QAI-008) |
| TC-ID-021 | UI | Server refuses the save (400) | Error shown, draft kept | Pass (run: "Use 500 characters or fewer" shown, text kept) |
| TC-ID-022 | UI | Quiz tab | No Narrator field | Pass (run) |
| TC-ID-023 | Docs | AUTOPILOT.md, PROJECT_STATUS | Describe the narrator, the new rules and migration 0006 | **Fail**, see QAI-006 |

## Findings

### QAI-001 (Major): the new rules push the script to add numbers and twists, and the sample scripts contain a wrong fact, a statistic that can't be checked, and an "opinion" line that adds a fact

- **Where:** `autopilot.SCRIPT_RULES`, the new rules 5 and 6: "Something new every 6 to 8 seconds: a number, a twist, a contrast" and "One sentence gives the channel's own view … never adds a fact".
- **Requirement:** AUTOPILOT_IDENTITY.md: "Each Short stays checked as now: real facts only" (QAP-001). SCRIPT_RULES rule 1: "if unsure of a number or date, leave it out". The I-2 rule's own "never adds a fact".
- **What happens:** a 30 s script has 4 to 5 slots of 6 to 8 s. The model is told to fill each one with "a number, a twist, a contrast", which works against rule 1. The three real scripts show it:
  - **Baggio, scene 3:** "He actually played those knockout games carrying a severe hamstring injury." This is wrong as worded. Baggio picked up the hamstring injury in the semi-final against Bulgaria and played the final unfit. In the round of 16 (Nigeria) and the quarter-final (Spain) he was fit and scored. This is the "twist" slot.
  - **Messi, scene 3:** "a goal every sixty-six minutes". This is a derived figure that isn't widely documented, and the published minutes-per-goal numbers for 2012 vary. Scene 2, "more than most top strikers manage in two full seasons", is a comparison stated as fact. 91 goals in 69 games is correct.
  - **Zidane, scene 4 (the I-2 line):** "he wasn't known for heading" is a factual claim inside the opinion sentence, which the rule forbids. It is a common narrative, but the line should not carry facts at all. "Brazil was unstoppable" is a characterisation (Brazil lost to Norway in the group stage).
- **Expected:** no claim that isn't widely documented. The opinion line adds no fact.
- **Actual:** problems in 3 of 3 scripts, one of them a plain error. In the fully automatic mode these are published with nobody checking them.
- **Verified:** by reading the supplied scripts against documented match records. Not re-run on Gemini.
- **Suggested fix:** reword the pacing rule so it doesn't ask for numbers, for example "Each scene moves the story on; use only the facts you are sure of, and fewer facts rather than unsure ones". Possibly add a fact check for legends scripts like the quiz has (AUTOPILOT_QUIZ.md: "every answer checked by a second AI and a fact check"). Then read a new set of real scripts before deploying.

### QAI-002 (Minor): the I-3 rule asks for the legend's name "in the first sentence", not "within 2 seconds"; the base prompt still asks for "one short line"

- **Where:** `SCRIPT_RULES` rule 3. `prompts.script_prompt`, which still says "Scene 1 is the hook: one short line that makes people stop scrolling."
- **Requirement:** I-3: "names the legend within 2 seconds".
- **What happens:** at 2.5 words/s, 2 s is about 5 words. A first sentence can be 20 or more words long. The Baggio opener is 21 words, about 8 s, and covers the whole story (5 goals, the final, the penalty) instead of one surprising fact. All three samples happen to start with the name, but the rule doesn't require it, and nothing else checks it.
- **Verified:** by reading, plus a word count of the samples.
- **Suggested fix:** "names the legend in the first five words; scene 1 is one sentence with one fact".

### QAI-003 (Minor): the queue screen doesn't say what the angle is for, and its example is a story with no take

- **Where:** `AutopilotPage.tsx` `Queue`: label "The story and your take, in one line", placeholder "The opening lap at Donington in 1993", `maxLength` 160.
- **Requirement:** I-2 Work column: "the queue screen says what the angle is for". The angle becomes the line the Short says "as its opinion".
- **What happens:** the label hints at a take, but nothing says that the narrator will say it as the channel's opinion. The only example is a plain story. Owners will keep writing stories, as the suggestions do.
- **Verified:** by running (label and placeholder as above, no other help text).
- **Suggested fix:** a hint under the field, such as "The narrator says your take as the channel's opinion", and a placeholder with a take, such as "Donington 1993: for me, the greatest opening lap ever".

### QAI-004 (Minor): the narrator's fixed lines come out of the same word budget, about 40% of a 15-second Short

- **Where:** `prompts.script_prompt` (words = target × 2.5, cap words + 15, scenes ≥ 3) and the narrator rule (catchphrase once, sign-off in the last scene).
- **Requirement:** the narrator must not stop a Short from saying its story (I-1 "given to every script"). The 90 s limit (`MAX_SECONDS`, render `409 too_long`).
- **What happens:** the draft narrator's catchphrase (6 words) and sign-off (10 words) take about 6.4 s. At 30 s that is about 21% of 75 words, which is acceptable: the Messi sample is about 68 words. At 15 s (37 words, 3 scenes) it is about 43%, leaving about two sentences for the story, one of which must be the opinion line. At 90 s the existing cap of 240 words is already about 96 s, more than 90. This is not new, and the screen only offers 15/30/60 for legends, but the narrator adds pressure on the upper end, and a script over 90 s fails the run at render after its credits are spent.
- **Verified:** by reading and arithmetic.
- **Suggested fix:** tell the model that the sign-off counts towards the length, and either leave out the catchphrase at 15 s or remove 15 s for legends. Keep the total under the target, not target + 15, at 90 s.

### QAI-005 (Minor): a narrator that names a real person isn't caught, and could get every script refused or imitate a real commentator

- **Where:** `SettingsBody.narrator` (length and characters only), the Narrator hint text, `prompts._SAFETY` ("Refuse … content that impersonates … a real person").
- **Requirement:** AUTOPILOT_IDENTITY.md "no real person shown" (QAP-001). AUTOPILOT.md Decisions ("No real footage and no lookalikes").
- **What happens:** "Talks like <famous commentator>, uses his famous lines" is accepted. Either the model follows it and copies a real person's catchphrases, or it refuses under `_SAFETY`. A refusal then happens on **every** legends run, and each one fails (AP-4) until the owner works out why. The hint "Who tells the stories: their personality, a catchphrase…" doesn't warn against this.
- **Verified:** by reading. Not run against a model.
- **Suggested fix:** one line in the hint ("an invented character, not a real person"), and a rule in the prompt that the narrator is a fictional voice.

### QAI-006 (Minor): the documents don't describe the change

- **Requirement:** project practice, where each milestone updates its design document and PROJECT_STATUS.
- **Missing:**
  - `docs/AUTOPILOT.md` L2 row: no `narrator` (legends only, up to 500 characters, line breaks allowed; L10 refuses it). The L9–L11 row lists the fields L1/L2 carry but not `narrator`.
  - `docs/AUTOPILOT.md` "Data (migrations 0003 and 0004)": no 0006 and no `narrator` column.
  - `docs/AUTOPILOT.md` Decisions, "No real footage and no lookalikes": still says the model gets "two rules of its own". It now gets six, and a script rewritten later keeps the narrator too.
  - `docs/AUTOPILOT_IDENTITY.md` status: "I-1 to I-3 next". The I-1 row doesn't record where the narrator lives or its limit.
  - `PROJECT_STATUS.md`: no entry for the identity work or migration 0006, and no deploy note that 0006 must run before the new code.
- **Verified:** by reading (grep for `narrator`, `0006`, `identity` returns nothing in these files).

### QAI-007 (Polish): the hint under the Narrator box isn't linked to it

- **Where:** `NarratorField`: the textarea has `aria-label="Narrator"` and no `aria-describedby`. The fieldset legend also says "Narrator".
- **Requirement:** UI accessibility practice used elsewhere in the app (field hints read with the field).
- **What happens:** a screen reader announces "Narrator, edit text" without "Every script is written in this voice… Facts always come first."
- **Verified:** by running (`aria-describedby` is null; the textarea has no `id`).

### QAI-008 (Polish): text over 500 characters is cut silently

- **Where:** `NarratorField` `maxLength={500}`, with no counter.
- **What happens:** pasting a 600-character description keeps the first 500 with no notice. With a narrator description, the part that gets cut is usually the sign-off at the end. Other fields on the page behave the same way, so this is Polish and not Minor.
- **Verified:** by running (600 pasted, 500 kept, no counter text).
- **Suggested fix:** a "123 / 500" counter.

### QAI-009 (Polish): the draft doesn't follow the saved value if it changes elsewhere

- **Where:** `NarratorField`: `useState(narrator)` is set once.
- **What happens:** if the narrator is changed in another tab and the query refetches, the box keeps the old text, and Save appears because the draft differs, so pressing it would overwrite the newer value. This is a rare case. On reload the box shows the server value (run).
- **Verified:** by reading. In the browser the refetch didn't fire in time to show it.

## What passed

- **I-1 mechanics** (read; field behaviour also run): column, validation (500, trimmed, line breaks kept, control characters refused, `""` clears), legends-only in L1, refused by L10, given to the first script and to every B8 rewrite of a legends autopilot Reel, never to the quiz or to hand-made or duplicated Reels. `PROMPT_VERSION` was bumped, so the change can be traced on jobs.
- **Prompt injection** (read): the narrator is placed inside `_quoted` markers that it can't close, marked "material, not instructions", followed by a rule outside the quote that limits what is taken from it (way of speaking, catchphrase at most once, sign-off) and says "Facts and safety rules still come first". Only the account owner can write it, and it only reaches their own scripts, so there's no injection between users. What is left is the owner giving themselves bad instructions, which the facts rule covers as far as any prompt can. QAI-005 is the case that matters.
- **I-3 in the samples:** all three open with the legend's name and a concrete claim, none with "Did you know" or a greeting, and the Messi stock query shows the moment and not a stadium or a person.
- **I-1 in the samples:** the same voice, the catchphrase once, the sign-off at the end in all three.
- **I-2 in the samples:** one first-person opinion line in each, built on the story.
- **Screen** (run): the Narrator field is prefilled, Save appears only after a change, the text is trimmed, a 400 is shown with the text kept, clearing works, there's no field on the Quiz tab, and the queue label has changed.

## Questions

1. **Whose take is it (I-2)?** The suggestion prompt (`autopilot_topics_prompt`) still asks for "the story in one line". With automatic refill on, almost every angle is AI-written and factual, and the opinion line in the Short is the model's, not the owner's. The spec's Work column only asks for the prompt and the queue label, and the owner's to-do list says to add their own topics "now and then", so this may be intended. Should suggested angles be marked as such, or should the suggestion prompt propose a take that the owner can edit?
2. **Template sameness.** All three scripts have the same five beats: fact → "Think about that"/context → number → "For me…/What people forget is…" + catchphrase → sign-off. Two of three use "For me", which is the rule's own example. YouTube's reviewer looks for content "from generic templates". A fixed catchphrase and sign-off are the intended recognisable parts, but should the rule ask for a different structure and opening of the opinion line per video, and drop the quoted examples?
3. **Scene rewrite (B9).** `rewrite_scene_prompt` gets neither the narrator nor `SCRIPT_RULES`. This is not new for the rules, but "given to every script" (I-1) could be read to include a rewritten scene. Is that intended?
4. **B8 on a quiz project.** `is_autopilot` is true for quiz projects, so a hand-made script rewrite there gets the legends rules ("names the legend…", "the angle in the TOPIC"). This is not new and the quiz layout is already lost after a rewrite (QAQ-003), but should `script_input` give rules only for `kind == "legends"`?

## Out of scope

I-4 (visual signature), I-5/I-6 (settings already applied on the server), I-7 (watch numbers), the owner's by-hand tasks, and the narrator in the AI title and description (caption prompt). None of these is part of step 2.
