# QA report: autopilot identity I-4, the visual signature

Date: 2026-12-07. Reviewed: the uncommitted change in `backend` (autopilot.py `signature_year` / `signature_for` / legends start, timeline.py `signatures`, prompts.py topic prompt, renderer `Signature.tsx`, `Scene.tsx`, `types.ts`, the I-4 tests in `api/tests/test_autopilot_identity.py`) and `frontend/src/remotion` (copies, `sync.test.ts`).
Against: `docs/AUTOPILOT_IDENTITY.md` (I-4 row, "How I-4 works"), `renderer/src/QuizCard.tsx`, `docs/AUTOPILOT.md`, `docs/AUTOPILOT_QUIZ.md`, `docs/PIPELINE_STRATEGY.md` "The timeline JSON".

How verified:
- **Rendered**: Remotion stills of scene 1 (frame 45) and the end card (frame 500) at 1080x1920 (scale 0.5) for: a typical name, a two-line name and a long channel, the 60 and 80 character subjects the queue allows, a channel with no spaces, and no channel and no year. Props and PNGs are in `C:\Users\prave\AppData\Local\Temp\claude\7eb4211e7f53a8a8\8a51fa00-9804-43fe-b084-756b78335cd1\scratchpad\qas\`.
- **Ran**: `vitest src/remotion/sync.test.ts` (7 pass, so the five renderer files match the preview copies), `tsc --noEmit` in the renderer (clean), and the year regex on sample angles in plain Python. pytest was **not** run (the Tester is running it).
- **Read**: everything else.

## Verdict: pass with issues

The cards draw as designed, in the quiz card's colours, and normal names render cleanly. Two things need fixing before deploy. First, the year on the card comes from text a model wrote and nothing checks it, which the design says cannot happen (QAS-001). Second, the name card grows downwards into the captions when the name or channel wraps (QAS-002).

| Severity | Count |
|---|---|
| Major | 2 |
| Minor | 4 |
| Polish | 3 |

## Findings

### QAS-001 (Major): the year on the card is written by a model and never checked
- **Requirement:** AUTOPILOT_IDENTITY "How I-4 works": "A year is never asked of a model, so the card can't show an invented one", and "Each Short stays checked as now: real facts only".
- **What happens:** the same change makes the topic suggestions prompt ask the model for the year (`prompts.py`: `"the story in one line with the year it happened"`). Most queued angles come from that model, so the card's year is now a year the model was asked for. The QAI-001 fact check (`job_types.fact_checked`, `script_fact_prompt`) checks only the scene narrations. The angle is passed to it as the TOPIC, but it is never checked. If the checker removes a wrong year from the narration, the card still shows it, in large type in the first frame and the thumbnail.
- **The design contradicts itself:** line 48 says both "a year is never asked of a model" and "the topic suggestions prompt now asks for the year in each angle".
- **Expected:** a year shown only if it has been checked. For example, show it only when the fact-checked narration contains the same year, or add the angle to the check, or don't show a year.
- **How verified:** by reading the code.

### QAS-002 (Major): the name card runs into the captions when the name or channel wraps
- **Requirement:** AUTOPILOT_IDENTITY: the name card is "a lower third on the left, **above the captions**". The brief asked for no overlap with the captions.
- **What happens:** the card's top is fixed at y=880 and it grows downwards. The captions start at y=1150 (`Captions.tsx`).
  - With a typical name ("Cristiano Ronaldo", "2008 · LEGENDS DAILY") the card ends at about y=1050, which is fine.
  - With a two-line name and a two-line channel line ("Franz Beckenbauer and Gerd Müller", "1974 · FOOTBALL LEGENDS DAILY STORIES") the card ends a few pixels above the captions.
  - With a 60-character subject (the topic prompt's limit) or 80 characters (the queue form's and API's limit, `routes/autopilot.py:149`), the gold year and channel line is drawn under the caption text and can't be read.
  - The font only steps down once, from 66px to 52px above 18 characters, and the number of lines isn't limited. A 40-character channel wraps to two lines.
- **Expected:** the card stays above y≈1130 whatever the text. For example, anchor its bottom and let it grow upwards, limit the name to 2 lines and the channel line to 1 line with an ellipsis, or make the font smaller.
- **How verified:** rendered (`qas\mid.png`, `qas\long_45.png`, `qas\max.png`).

### QAS-003 (Minor): "the only year in the angle" picks up numbers and years that aren't the story's year
- **Requirement:** AUTOPILOT_IDENTITY: the year shown is the year of the story (the I-4 row: "the legend's name with the year"). Also "real facts only".
- **Ran in Python** (`signature_year`):

  | Angle | Card shows | Problem |
  |---|---|---|
  | "Barcelona won the 2005-06 Champions League" | `2005` | The final was in 2006 |
  | "The 2005/06 treble season" | `2005` | Same: only the first half of the season |
  | "First to 2000 Test runs for England" | `2000` | A run count, not a year |
  | "Ran 1900 metres in one match" | `1900` | A distance, not a year |
  | "Born 1940, three World Cups" | `1940` | Shown as if it were the year of the story |

  Seasons written as "2005-06" are common in football angles.
- **Expected:** show no year (or the full "2005-06") for a season, and don't treat counts as years. For example, require a year-like context, or reject a match followed by a unit word or "-NN"/"/NN".
- **How verified:** ran the function's regex directly. The rest was read.

### QAS-004 (Minor): wrong card text can't be corrected, even in approve mode
- **Requirement:** AUTOPILOT_IDENTITY / QAI-001: "approve mode is the way to read each Short first". Also PRD editing: the creator controls the Reel before it is published.
- **What happens:** `settings.signature` is saved when the run starts. It can't be edited or removed: `SettingsBody` forbids extra keys, and the editor has no control for it. Editing the topic's angle in the queue after the run starts doesn't change it either.
  - If the owner sees a wrong year or name in the preview (QAS-001, QAS-003), the only choice is to throw the Reel away.
  - The same applies to a B7 copy. It keeps the card as designed, but the creator can rewrite the copy's narration to be about someone else and the old legend's name card stays.
- **Expected:** at least a way to remove the card (or edit its name and year) from the editor or the run's review.
- **How verified:** by reading the code (`project_schemas.SettingsBody`, `routes/projects.duplicate_project`).

### QAS-005 (Minor): a channel name with no spaces runs off the frame
- **Requirement:** a Short is 1080 wide. The card must stay inside the frame and clear of the right-hand Shorts buttons.
- **What happens:** a 40-character channel with no spaces (CamelCase or joined names are common on YouTube) doesn't wrap. The gold line runs past the card and off the right edge of the 1080 frame. On the end card the same name overflows the 860px panel. The name has the same problem: a long single word isn't wrapped (`overflowWrap` isn't set).
- **How verified:** rendered (`qas\word_45.png`).

### QAS-006 (Minor): docs not updated
- **Requirement:** the brief, and the existing doc pattern (the quiz has its own section in AUTOPILOT_QUIZ.md).
- **What's missing:**
  - `docs/PIPELINE_STRATEGY.md` "The timeline JSON" doesn't list the scene's `signature` field. It also lacks `quiz` and `ready`, so this was already out of date.
  - `docs/AUTOPILOT.md` doesn't say that legends Shorts carry a name card and an end card, or where the words come from.
  - `PROJECT_STATUS.md` has no row for I-4.
  - The contradictory sentence in AUTOPILOT_IDENTITY line 48 (QAS-001).
- **How verified:** by reading the docs.

### QAS-007 (Polish): the channel name is cut mid-word without an ellipsis
- `signature_for` keeps the first 40 characters (`[:CHANNEL_MAX].strip()`). A long channel shows as "...LEGENDS OF ALL TIM" on both cards (rendered, `qas\long_500.png`). Cut at a word boundary, or add "…".

### QAS-008 (Polish): the queue form doesn't say the year in the angle goes on the card
- AUTOPILOT_IDENTITY "For the owner to do by hand" no. 3 asks the owner to add topics with their own angle.
- The form's hint ("Your take becomes the narrator's opinion in the Short") doesn't mention that a year written in the angle appears on the name card, or that two years means none. Topics the owner adds will usually get a card with no year.
- How verified: by reading `AutopilotPage.tsx`.

### QAS-009 (Polish): three blocks of text at once on the opening frame
- For the first 4 seconds, scene 1 shows the on-screen text (top), the name card (middle) and the captions (below) together. That is the frame that decides the swipe (I-3).
- It is legible in the renders. Note it for the real-render check the design's "Order" item 3 asks for. Moving the card to the bottom-left corner of the scene's text area, or fading the on-screen text while the card is up, would reduce the clutter.
- How verified: rendered.

## What passed

| Check | How verified |
|---|---|
| Both renderer copies are identical, and `Signature.tsx` and `QuizCard.tsx` are now covered by the sync test (7/7 pass). The editor preview draws exactly what is rendered. | Ran |
| The renderer typechecks. | Ran |
| Gold `#ffc83c` and white on the navy panel at 0.82 opacity. Worst case, with pure white video behind: gold about 7.7:1 and white about 12:1. This passes WCAG AA, and AAA for the 34px line. | Calculated |
| Name card: there from frame 0 (no fade-in), leaves with a slide and fade in the last 0.5 s, on screen for at most 4 s or the scene's length. This matches the design. | Rendered at frames 0 to 140, and read |
| End card: the last 3 s, or the whole scene if shorter. It replaces the on-screen text (`OnScreenText until`), the captions keep running under it, and without a channel it shows only "Follow for a new legend every day". | Rendered (`qas\none_500.png`), and read |
| The end card sits in the upper half (about y=300 to 530): clear of the Shorts title and channel area at the bottom and of the right-hand buttons. The name card's right edge is at most x≈890. | Rendered. Compared with the published Shorts overlay areas, not checked on a phone. |
| Colours, panel, border and fonts are the same as QuizCard, so the two kinds of Short look like one channel. | Read |
| Timeline: name card on scene 1, end card on the last scene, nothing in between, only the name card for a one-scene Reel, nothing for quiz, hand-made or old projects, and nothing when the saved name is empty or not an object. | Read (plus the I-4 tests, which I didn't run) |
| Reordering, adding or deleting scenes: the cards follow position, so they always sit on the current first and last scenes. Unlike the quiz layout there is nothing to fall out of step. | Read |
| Renders already queued: `renders.py` saves the timeline when the render is queued, and projects started before deploy have no `settings.signature`. Neither changes, and an older renderer ignores the extra field. | Read |
| The signature is saved when the run starts, so renaming the channel later doesn't change old Reels. A B7 copy keeps it, as the design says. | Read |
| Card text is drawn with React, so names are escaped. | Read |

## Questions

1. **Does a fixed overlay help with the YPP "reused content" review?** The policy refuses channels whose videos come "from generic templates" with no point of view from the creator. A lower third and end card that are the same on every Short make the channel recognisable, but they are also a template. I-1 and I-2 add the creator. I-4 adds branding, not originality. Is the claim in the I-4 row ("recognisably the channel's" as a help to YPP) what the owner wants to rely on, or should the doc present I-4 as recognisability for viewers only?
2. **Is it really "in the thumbnail"?** The design says the name card is in the thumbnail because it is there from frame 0. The upload doesn't set a thumbnail (no thumbnail call in publishing), and YouTube picks a Shorts frame itself (the owner can change it only in the app). Should the doc say "in the first frame" instead?
3. **Which channel when no channel is connected at the start?** In approve mode a run can start before YouTube is connected and be published after. The card then has no channel name at all, which is the case where branding matters most. Is that acceptable, or should the channel be filled in at render time?
4. **Should the year be shown at all** if checking it (QAS-001) costs another model call? A card with only the name and channel would still meet the I-4 goal.
