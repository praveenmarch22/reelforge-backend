# Fix log: autopilot identity, step 2 (I-1 to I-3)

These are the developer's answers to `QA_REPORT_AUTOPILOT_IDENTITY.md` and `TEST_REPORT_AUTOPILOT_IDENTITY.md`. Both reports are left as written.

| Finding | Fix |
|---|---|
| QAI-001 (Major), facts | **The pacing rule.** It no longer asks for numbers: "Every scene moves the story on: a turn, a contrast, a consequence", with "use only numbers that are famous and widely quoted; never work out averages, rates or comparisons yourself".<br>**The opinion rule.** It says the line "states no fact of its own" and no longer gives example openings.<br>**New fact check.** A second model (the providers in reverse order) now checks every scene of every legends autopilot script, including rewrites (`job_types.fact_checked`, `prompts.script_fact_prompt`). A doubtful claim is only taken out, never replaced: in a first version the checker "corrected" Baggio's five knockout goals to four, which was wrong. A fixed scene may not grow by more than 40 characters.<br>**Re-checked on real scripts with Groq** (Gemini was failing that day): the check removed a disputed shootout score and an invented detail of a goal.<br>**Still open.** It missed one wrong detail (Messi's 2012 record goal "against Leverkusen"). The check lowers the risk; it doesn't remove it. This is recorded in AUTOPILOT_IDENTITY.md. |
| QAI-002 (Minor) | Scene 1 is now "one sentence of at most 12 words" that "names the legend within its first five words". |
| QAI-003 (Minor) | The angle field's example now gives a take ("Three World Cups by 29, and nobody will ever match it"). A line under it says the take becomes the narrator's opinion. |
| QAI-004 (Minor), length | The Narrator hint says to keep the catchphrase and sign-off short because they use the Short's time. The 90-second case predates this change, and the page offers 15, 30 and 60 seconds for legends. |
| QAI-005 (Minor), real person | The Narrator hint says: "Don't name or imitate a real person." There is no server check: the narrator is the owner's own text and only reaches their own scripts. Each script's safety rules still apply. |
| QAI-006 (Minor), docs | AUTOPILOT.md: the rules sentence, `narrator` in L2, and the Data heading (0006). AUTOPILOT_IDENTITY.md: status and "How I-1 to I-3 work". PROJECT_STATUS.md: a 2026-12-07 row. Migration 0006 runs on deploy (`flask db upgrade` in the api command). |
| QAI-007 (Polish) | The hint is linked to the box with `aria-describedby`. |
| QAI-008 (Polish) | A counter (n/500) is shown and read politely by screen readers. |
| QAI-009 (Polish) / BUG-001 | `<NarratorField key={settings.narrator}>` restarts the box when the saved narrator changes. The Tester's test now passes. |
| Question 1 (AI-written angles) | Correct: with automatic refill the view comes from an AI-written angle. AUTOPILOT_IDENTITY.md asks the owner to add topics with their own take now and then. |
| Question 2 (sameness) | The example openings were removed from the rule, and it asks for fresh wording each time. I-4 (the visual signature) is meant to be the channel's deliberate sameness. |
| Questions 3 and 4 (B9 rewrite, quiz B8) | These behaved the same way before this change. They are left as they are and noted for later. |
