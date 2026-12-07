# Fix log: autopilot identity, step 3 (I-4, the visual signature)

These are the developer's answers to `QA_REPORT_AUTOPILOT_SIGNATURE.md` and `TEST_REPORT_AUTOPILOT_SIGNATURE.md`. Both reports are left as written.

| Finding | Fix |
|---|---|
| QAS-001 (Major), a year from a model | The card shows the angle's year only while the script says it too (`timeline.signatures`). The script is fact-checked (QAI-001). If the checker or the creator takes the year out of the narration, the card drops it. The doc no longer says a year is never asked of a model. |
| QAS-002 (Major), long names over the captions | The name card's bottom edge is fixed at y=1120, just above the captions (y=1150), and a long name grows upwards. Names over 30 characters use a smaller size. Checked on stills with an 80-character name. |
| QAS-003 (Minor), wrong years | The year rule skips seasons ("2005-06", "1999/2000", "2010–2011"), ranges ("1958-1970"), and counts or distances ("2000 Test runs", "1900 metres", "A 2000-goal career", the Tester's BUG-001 and BUG-002). A birth year that the script doesn't say is dropped by the script check above. |
| QAS-004 (Minor), can't be edited | A B7 copy no longer carries a signature, so it can be rewritten about someone else. Editing the card in the editor is left out. In approve mode a wrong name means rejecting the run, and the name is the queue's own text, which the owner can check before it runs. Recorded in AUTOPILOT_IDENTITY.md. |
| QAS-005 (Minor), unbroken names | Every card text wraps (`overflowWrap: anywhere`), so nothing runs off the frame. A long name with no spaces wraps mid-word, which is acceptable for a rare case. |
| QAS-006 (Minor), docs | PIPELINE_STRATEGY.md lists `ready`, `quiz` and `signature` on a scene. AUTOPILOT.md mentions the cards. PROJECT_STATUS.md has a row. |
| QAS-007 (Polish) | The channel name is cut at a word, with "…", past 40 characters (`autopilot.short_channel`). |
| QAS-008 (Polish) | The queue form says: "A year written here goes on the opening card when the script says it too." |
| QAS-009 (Polish), three text blocks on the first frame | Left to the first real Shorts. The name card leaves after 4 seconds. |
| Question 1 (template) | Agreed. AUTOPILOT_IDENTITY.md now says the cards are for recognisability. The narrator and the owner's take and topics answer the reused-content review. |
| Question 2 (thumbnail) | Agreed: the doc says YouTube *may* pick the first frame. The upload sets no thumbnail. |
| Question 3 (no channel at start) | Left as designed. Legends runs need a connected channel to be switched on, so this only affects a run made by hand before connecting. |
| Question 4 (is a year worth it) | Kept, with the script check above. |
| Tester: 2 outdated developer tests | Updated to the new `signatures(settings, narrations)` and to the "…" cut. |
