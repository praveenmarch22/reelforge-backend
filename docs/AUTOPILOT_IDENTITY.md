# Autopilot identity: making the channel's Shorts feel made by a person

Status: **D-2 and D-3 applied 2026-12-07; I-1 to I-3 built 2026-12-07 (migration 0006); I-4 built 2026-12-07; I-7 next**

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

## How I-4 works (the visual signature)

- **What is drawn.** The same gold on dark navy as the quiz card, so both kinds of Short look like one channel.
  - **Name card (scene 1):** a lower third on the left, ending just above the captions (y=1120; a long name grows upwards): the legend's name in large white letters, and under it the year and the channel's name in gold ("2012 · CHANNEL"). Long words wrap. It is on screen from the first frame (which YouTube may pick for the Short's thumbnail; the upload sets none), slides off in its last half second, and shows for at most 4 seconds.
  - **End card (last scene):** for the last 3 seconds (or the whole scene if it is shorter), a panel in the upper half takes the place of the scene's on-screen text: the channel's name in gold and "Follow for a new legend every day". The captions keep running under it, so the narrator's sign-off is still read.
- **Where the words come from.** When a legends run starts, `project.settings.signature` saves `{"name", "year", "channel"}`:
  - `name`: the topic's legend (`subject`), as the queue has it.
  - `year`: the only year (1850 to 2099) written in the topic's angle; none when the angle has no year or several different ones. Numbers that only look like years are skipped: a season ("2005-06"), a count or a distance ("2000 Test runs", "1900 metres"). The topic suggestions prompt asks for the year in each angle, so a suggested angle's year comes from a model (QAS-001). That is why **the card shows the year only while the script says it too**: the script is fact-checked (QAI-001), and if the checker or the creator takes the year out of the narration, the card drops it as well.
  - `channel`: the connected YouTube channel's name at that moment, cut at a word with "…" past 40 characters; empty when none is connected, and the card then shows only what it has.
  - Saved with the project, it doesn't change when the channel is renamed later. A copy of the Reel (B7) has no signature: it is the creator's own Reel and may be rewritten about someone else.
  - It can't be edited in the editor (QAS-004). In approve mode, a wrong name means rejecting the run; the name is the queue's own text, which the owner can check before it runs.
- **The timeline** gives scene 1 `signature: {kind: "name", name, year, channel}` and the last scene `signature: {kind: "end", channel}`. A Reel of one scene gets only the name card. Quiz Reels and Reels the creator made themselves have no signature.
- The preview in the editor draws it too: it uses the same renderer files (`Signature.tsx` and `QuizCard.tsx` join the files the sync test compares).
- **What it is for.** The cards make the Shorts recognisable to viewers as one channel. They are a template themselves, so they don't answer YouTube's "reused content" review on their own: the narrator, the owner's take and the owner's own topics (I-1, I-2) do that.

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
