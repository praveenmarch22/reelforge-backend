# Autopilot identity: making the channel's Shorts feel made by a person

Status: **D-2 and D-3 applied 2026-12-07; I-1 to I-3 built 2026-12-07 (migration 0006); I-4 built 2026-12-07; I-7 built 2026-12-07 (migration 0007; the owner reconnects YouTube once)**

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

## How I-7 works (the watch numbers)

**What YouTube gives an app (checked 2026-12-07 in the YouTube Analytics API docs).** The "viewed vs swiped away" number in YouTube Studio is **not** in the API. What it does give, per video:
- From the Data API (`videos.list`, `statistics`; the `youtube.readonly` permission the app already has): views, likes and comments, up to date.
- From the Analytics API (`reports.query`, `filters=video==ID`; needs `yt-analytics.readonly`): `views`, `engagedViews` (views that went past the first frame or were started by a tap; what monetisation counts), `averageViewDuration` (seconds), `averageViewPercentage` (% of the Short watched, loops left out), `shares`, `subscribersGained`. These come 2 to 3 days late.

So the runs list shows, for each published Short:
- **Views, likes, comments** (now).
- **Engaged**: engaged views as a share of the Analytics views. The closest the API has to "didn't swipe away straight away".
- **Watched**: the average % of the Short watched, and the average seconds. The number that says whether the opening and the story hold people.
- **Shares** and **subscribers gained**.
- Until the Analytics numbers are in: "Watch numbers come 2 to 3 days after posting."

**How the numbers are fetched.**
- A scheduled task, `autopilot.stats`, every 6 hours (minute 35, away from the hourly start at :02): for every connected YouTube channel, each autopilot Short published to it in the last 28 days and not refreshed in the last 5 hours.
- Views, likes and comments: one `videos.list` call per 50 Shorts.
- Analytics: one `reports.query` call per Short, from the day it was published to today, both in Pacific Time, the time zone YouTube Analytics counts days in (QAT-001), only when the channel has granted `yt-analytics.readonly`. A refusal for a missing permission (`insufficientPermissions`) skips the Analytics numbers for the rest of that run and is logged. Any other error leaves the old numbers and is tried again next time. A row of zero views counts as "not in yet". A refused token marks the channel "reconnect" as uploads do.
- Stored in a new table `post_stats` (migration 0007), one row per post: the numbers, the last day asked for (`analytics_through`; YouTube fills the last 2 to 3 days late) and when they were fetched.
- **Keeping the numbers (YouTube's storage rules).** After 28 days a Short is fetched once a week instead of every 6 hours, so no kept number is more than 7 days old. Disconnecting YouTube deletes the numbers of that channel's Shorts; deleting the account deletes them with the posts.
- **Reconnecting the same channel** no longer revokes the old token at Google: revoking withdraws the app's whole access to that Google account, the token just issued included (QAT question 1). The old token is simply replaced. Changing to another channel still revokes the old one.
- Only autopilot runs (legends and quiz) are fetched. Reels posted by hand aren't, for now.

**The permission.** `yt-analytics.readonly` is added to the permissions asked when connecting. A channel connected before has to be reconnected once (Settings, YouTube, Change channel, the same channel). Until then the Autopilot page says so above the runs, and the runs show views, likes and comments only. The autopilot settings answer gets `statsAllowed`.

**API.** Each run in L1 (and the quiz's runs) gets `stats`: `null` until fetched, then `{views, likes, comments, engagedPercent, watchedPercent, watchedSeconds, shares, subscribersGained, through, refreshedAt}`. The Analytics fields are `null` until YouTube has them.

## For the owner to do by hand (no code)

1. For the watch numbers (I-7), once: in the Google Cloud project, enable the **YouTube Analytics API** and add `yt-analytics.readonly` on the OAuth consent screen; then, after the deploy, reconnect YouTube in ReelForge (Settings, YouTube, Change channel, the same channel).
2. Hide or delete the two old videos that aren't about sports (the Wi-Fi and ocean videos).
3. Write the channel's About section: what the channel is, who makes it, how (AI voice and
   stock footage, scripts and picks by the owner).
4. Now and then, add a topic yourself, with your own angle (I-2).
5. Turn on 2-step verification on the Google account and have an AdSense account ready.
6. If the application is refused for reused content: appeal within 21 days with a short unlisted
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
