# Autopilot identity: making the channel's Shorts feel made by a person

Status: **D-2 and D-3 applied 2026-12-07; I-1 to I-3 built 2026-12-07 (migration 0006); I-4 next**

## Why

To join the YouTube Partner Program, a person at YouTube reviews the channel. It looks at the
channel's main theme, its most viewed, newest and most watched videos, the titles, thumbnails and
descriptions, and the About section. Channels of AI-made videos that all look alike are refused
as *reused content* ("mass-produced", "from generic templates", with no idea or point of view of
the creator). Using AI is allowed; videos with nobody behind them are not.

Today every autopilot Short has the same layout, stock clips, an AI voice and an AI script, and
nothing in it comes from the owner. Views alone won't get the channel accepted.

What the first two weeks showed (21 videos):
- **The topic decides the views.** Football gets 500 to 1,100 views; cricket and F1 get 12 to
  200. The posting time made no difference.
- **A title shared by two videos** was shown to almost nobody (1 view against 646).

## The changes

| # | Change | What the viewer notices | Work |
|---|---|---|---|
| I-1 | **Channel voice**: a short description of the narrator's personality, catchphrase and sign-off, kept in the autopilot settings and given to every script | The same recognisable narrator in every Short | Small: a settings field and the script prompt |
| I-2 | **The owner's take**: each topic's *angle* (already in the queue, editable) becomes a line the script must say, in the channel's own words, as its opinion ("Most people forget…", "For me, this beats…") | A point of view, not a summary of Wikipedia | Small: the script prompt; the queue screen says what the angle is for |
| I-3 | **A stronger first second**: the first line opens on the most surprising fact or number and names the legend within 2 seconds; no "Did you know" or introductions. The first scene's stock query shows the moment (a goal net, a trophy), not a stadium | Fewer people swipe away | Small: script rules |
| I-4 | **A visual signature**: the channel name and the legend's name with the year as a lower third in the first scene, in the channel's colours, and the same end card in the last scene (like the quiz card) | Every Short is recognisably the channel's | Medium: the renderer (both copies) and the timeline |
| I-5 | **Football only** | Topics YouTube can place and an audience that comes back | None: the mix in the settings |
| I-6 | **Fewer, better Shorts**: fewer posts a day | Each one gets the full test audience | None: the times in the settings |
| I-7 | **Watch numbers**: the YouTube Analytics permission (`yt-analytics.readonly`), and per Short in the runs list: viewed vs swiped away, and the average % watched | The owner sees which openings work, not just views | Medium: a reconnect, the publishing provider, the runs screen |

Each Short stays checked as now: real facts only, no real person shown (QAP-001).

## How I-1 to I-3 work

- `autopilot_settings.narrator` (migration 0006), set on the Autopilot page (L2 `narrator`), legends only.
- Every legends autopilot script, and every rewrite of one, gets the rules in `autopilot.SCRIPT_RULES` and the narrator, quoted as creator text.
- QAI-001: the rules ask for no numbers of the model's own working out, and a second model (the providers in reverse order) checks every scene's claims. A doubtful claim is taken out, never replaced. If no model can check, the script fails like any failed script. The check is a safety net, not a guarantee: approve mode is the way to read each Short first.

## For the owner to do by hand (no code)

1. Hide or delete the two old videos that aren't about sports (the Wi-Fi and ocean videos).
2. Write the channel's About section: what the channel is, who makes it, how (AI voice and
   stock footage, scripts and picks by the owner).
3. Now and then, add a topic yourself, with your own angle (I-2).
4. Turn on 2-step verification on the Google account and have an AdSense account ready.
5. If the application is refused for reused content: appeal within 21 days with a short unlisted
   video showing how the Shorts are made and what the owner adds.

## Decisions needed

| # | Question | Decided |
|---|---|---|
| D-1 | Who writes the channel voice (I-1)? | Claude drafts it from the owner's answers; the owner edits it in the settings |
| D-2 | Football only (I-5)? | Yes, 100% football |
| D-3 | How many Shorts a day (I-6)? | 2 legends and 1 quiz |
| D-4 | Add the watch numbers (I-7), which needs reconnecting YouTube once? | Yes, after I-1 to I-4 |

## Order

1. Settings only: D-2 and D-3 (today, on the server).
2. I-1, I-2, I-3 (one change: settings field, prompts, tests), then a real local run on Gemini to
   read 3 scripts before deploying.
3. I-4 (renderer), checked on real renders.
4. I-7.

Each step goes through the Tester and QA agents, as every milestone does.
