# Test report: autopilot identity I-4, the visual signature

Tester run, 2026-12-07. Design: `docs/AUTOPILOT_IDENTITY.md`, "How I-4 works (the visual signature)".

The product code changed while I was testing (after the QA report `QA_REPORT_AUTOPILOT_SIGNATURE.md`):
`timeline.signatures` now takes the narrations, and the year is shown only while the script says it.
Seasons, counts and distances no longer count as years. Channel names are cut at a word with "…".
A B7 copy now has no signature, and the name card grows upwards and wraps long words.
The tests below check the **current** design.

## Where the tests are

- Backend: `api/tests/test_autopilot_identity.py`, section "I-4: added by the Tester" (17 test functions, 37 cases).
- Renderer (and the editor preview, which uses the same files): `frontend/src/remotion/Signature.test.tsx` (12 tests).
  Each test draws one scene at one frame with Remotion's `Thumbnail` and checks the text a viewer sees.
- Stills rendered for a visual check: `npx remotion still` with long names and channels (see "Checked by eye").

## Results

| Command | Result |
|---|---|
| backend: `ruff check reelforge_api tests` | pass |
| backend: `pytest tests/test_autopilot_identity.py` | **55 passed, 7 failed** (same on every run, 5 runs) |
| frontend: `npx tsc --noEmit -p .` / `npm run typecheck` | pass |
| frontend: `npx vitest run src/remotion` | 23 passed (Signature.test.tsx 12/12, run twice) |
| frontend: `npm test` | 1029 passed, 27 files |
| frontend: `npm run test:e2e` | 197 passed, 9 failed on the full run (23 min, run while pytest was also running). The 9 failures were in onboarding, shell and resilience specs, none of them I-4. Rerun with `--last-failed`: **9 passed**. They were timeouts under machine load, not regressions. |

Of the 7 backend failures:
- **5 are product bugs** found by the Tester tests: BUG-001 and BUG-002 below.
- **2 are the developer's own I-4 tests**, which their later changes made out of date. Their code works; the tests need updating:
  - `test_timeline_signatures_need_a_name_and_handle_one_scene` still calls `signatures(saved, 1)` with a count, but the function now takes a list of narrations (`TypeError`).
  - `test_the_channel_name_on_the_card_is_kept_short` still expects `"x" * 40`; the product now gives 39 "x" and "…".

## Bugs

### BUG-001 (Minor): a season or range written with two full years shows the second year on the card

- Tests: `test_tester_odd_years_in_the_angle[The 1999/2000 season]`, `[The 2010-2011 season]`, `[The 2010–2011 season]` (en dash), `[1958-1970: three World Cups]`.
- Steps: add a legends topic with angle "The 1999/2000 season" and run it, or call `autopilot.signature_year("The 1999/2000 season")`.
- Expected: `""`. The design says a season ("2005-06") is skipped, and an angle with several different years gives no year.
- Actual: `"2000"`. Likewise "2010-2011" gives `"2011"`, and "1958-1970: three World Cups" gives `"1970"`.
- Cause: the `YEAR` pattern stops the *first* year from matching with `(?![-–/]\d)`, but nothing stops the *second* one: its lookbehind `(?<![\d.,])` doesn't include `-`, `–` or `/`. So only one "year" is left, and it counts as the only year.
- Effect: the narration check doesn't help much, because a script about "the 1999/2000 season" usually says "2000" too, so the card shows the wrong year.

### BUG-002 (Minor): a hyphenated count is read as a year

- Test: `test_tester_odd_years_in_the_angle[A 2000-goal career]`.
- Steps: `autopilot.signature_year("A 2000-goal career")`.
- Expected: `""`. "2000 goals" is already skipped as a count.
- Actual: `"2000"`. The narration check passes too, because `\b2000\b` matches "2000-goal" in the script. So the card would read "2000 · CHANNEL".
- Cause: the count words in the negative lookahead are only matched after whitespace (`\s+goals?`), not after a hyphen.

### Found earlier in this run and already fixed in the current code (no open bug)

I saw these on the first version, and the QA report covers them (QAS-002, QAS-005, QAS-007). My stills of the current code show they are fixed:
- an 80-character legend name pushed the name card down into the captions;
- an unbroken channel name ("FootballLegendsDaily", or 40 W's) ran past the right edge of both cards and out of the frame;
- a 41-character channel name was cut mid-word ("…OF ALL TIM").

The layout can't be checked in jsdom, so there is no automated regression test for it. It is checked by eye only.

## What the Tester tests cover (all pass unless listed above)

Backend (through the API, with the offline mocks):
- Reordering scenes (first and last swapped): the name card moves to the new first scene and the end card to the new last one, with the same text.
- Deleting scenes from the end, one at a time down to one: the end card always sits on the last scene. A one-scene Reel has only the name card.
- Deleting the first scene: the next scene gets the name card.
- Adding a scene at the end (C1) and duplicating the last scene (C4): the new last scene gets the end card. A scene added at position 1 gets the name card.
- B7 copy: the copy has no signature on any scene, and the original's cards are unchanged.
- Channel renamed after the run started: the cards keep the old name.
- YouTube disconnected after the run started: the cards keep the name. Disconnected before the run: channel is `""` on both cards.
- The creator can't write `settings.signature` (400 on `settings.signature`). Changing other settings (caption style, captions off) keeps the signature.
- B8 (new script) keeps the signature on the new scenes.
- The render snapshot (`renders.timeline`) carries both cards.
- Editing the narration: removing the year from every scene drops it from the card. Writing it again in any scene brings it back.
- Odd angles that work: "Euro 2004", "(1966)", "2010.", "1970's", "1970s" (no year), "1998-99", "1998–99", "2012/13", "2000 Test runs", "1900 metres", "2,000-goal", "1000th", "2100", Arabic-Indic and full-width digits, empty angle.
- A 75-character legend name with spaces around it: kept whole, trimmed.
- Channel names: special characters kept as text ("Tom & Jerry’s <Legends> “Fútbol” ⚽"), only spaces gives `""`, runs of spaces collapsed.
  Over 40 characters: cut at a word with "…". With no space: 39 characters and "…". Exactly 40: kept whole.
- `signatures()` with odd saved values: a numeric year, a null channel, a missing or whitespace-only name, `None`, no scenes.

Renderer (`Signature.test.tsx`):
- The name card is on frame 0 (the thumbnail) with the name and "2012 · LEGENDS DAILY", and the scene's on-screen text stays.
- The name card is gone at 4 s on a long scene, and lasts to the last frame of a scene shorter than 4 s.
- It shows only what it has: no year, no channel, neither (no stray "·").
- A channel name with markup and symbols is shown as text, upper-cased, and no HTML is injected.
- A one-scene Reel: name card only, the on-screen text stays to the end, no end card.
- End card: absent the frame before `duration - 3 s`. From that frame on, it is shown and the on-screen text is hidden, through the last frame.
- End card on a 1.5 s scene: shown from frame 0 to the end, and the on-screen text never shows.
- End card without a channel: only the follow line. The captions keep running under the end card.
- A middle scene (no signature) keeps its on-screen text to its last frame.
- A quiz scene never draws a signature, even if one is sent.

## Not covered

- Layout (overlap with the captions, wrapping, staying in the frame): jsdom has no layout. Checked by eye with stills only.
- The editor preview in a real browser (Playwright): the MSW mock data has no signed legends Reel. The preview uses the same files (sync test), so it is covered by the component tests.
- The year written in words in the script ("nineteen seventy"): the card drops it. That is by design, not tested.

## Checked by eye

Stills are in the scratchpad (`tester_sig/v2_*.png`), from the current code:
- an 80-character name: the card grows upwards and ends above the captions;
- "FootballLegendsDaily" on the end card: wraps inside the panel. Polish: it breaks mid-word, "FOOTBALLLEGENDSD / AILY";
- a 40-W channel: wraps, inside the frame.
