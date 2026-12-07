# ReelForge: daily autopilot

| | |
|---|---|
| Date | 2026-11-29, revised 2026-12-02 (several Reels a day, sport mix) |
| Status | Design, agreed with the product owner on 2026-11-29 ("do whatever you think is good") |
| Goal | Up to four Reels a day, made and published without the creator starting each one |

## Decisions

- **Channel niche:** sports legends, for a **global** English-speaking audience. Football carries the channel; cricket and Formula 1 have smaller shares.
- **Sport mix** (editable, 2026-12-02): shares that add up to 100. Default **football 75, cricket 15, Formula 1 10**, chosen by the product owner after football drew the most views. It replaces the weekday rotation.
- **Daily times** (editable, 2026-12-02): one to four whole hours in UTC, one Reel at each. Default 17:00 UTC (US midday, European evening). The owner's channel runs three: 03:00, 11:00 and 17:00 UTC (morning, afternoon and night in India; US evening, European late morning, US midday).
- **Automatic refill** (2026-12-02, on by default): when fewer than two days of topics in the mix are queued, the autopilot asks for suggestions itself, at most once every 5 hours (checked every hour; a request that failed is asked again). A suggested story that has already run is never added again. In fully automatic mode nobody sees these topics before they are published; the screen says so. Without it, three Reels a day empties a queue in days and every slot after that is skipped.
- **Posting mode:** starts as **approve first** (the Reel is made, the creator presses Publish or Skip). A switch makes it fully automatic. Reason: facts about real people must be right, and YouTube doesn't monetise channels it judges mass-produced.
- **No real footage and no lookalikes.** Scenes use stock clips and AI images. The script model gets rules of its own, outside the creator's quoted text: only widely documented facts (no invented quotes, private life or rumours), visuals that never name or describe a real person, and the identity rules of [AUTOPILOT_IDENTITY.md](AUTOPILOT_IDENTITY.md) (the opening, the pace, the channel's view). A second model then checks every claim and takes out any it doubts. Every AI image prompt of an autopilot Reel starts with a no-face rule and has the legend's name replaced by "the athlete". A script rewritten later keeps the rules.
- **Nothing is charged differently:** each Reel costs what the same Reel costs by hand. If the credits run out, the run stops and says so.

## How it works

```mermaid
flowchart LR
    Q[Topic queue] -->|at each daily time| P[Create project<br/>script job]
    P --> G[Generate<br/>voices + visuals]
    G --> R[Render]
    R --> C[AI title + description]
    C -->|approve first| W[Waits for Publish or Skip]
    C -->|automatic| Y[Publish to YouTube]
    W --> Y
```

Two scheduled tasks drive it, using only what exists already (projects, jobs, renders, posts):

- **`autopilot.start`** (hourly): for each creator with autopilot on, finds the latest of today's times that has come (the **slot**). If that slot hasn't been handled, it takes the next queued topic and creates its project, then refills the queue if it is low.
- **`autopilot.advance`** (every 2 minutes): moves each running topic one step, by looking at its project's status: `draft` → Generate; `ready` → Render; `rendered` → write the post text, then publish or wait. A failed step marks the topic `failed` with the reason; nothing is retried automatically, except a render that fails on one stock clip (AP-13).

A legends Reel carries the channel's visual signature (AUTOPILOT_IDENTITY.md, I-4): a name card in its first scene and an end card in its last, saved in `project.settings.signature` when the run starts.

**Which topic is next.** The sport whose share of the creator's last 20 runs is furthest below its share in the mix, among the sports that have a queued topic; within the sport, queue order. Ties go to the larger share. If no sport in the mix has a queued topic, a scheduled slot is skipped (a sport at 0 is never made by the schedule); **Make the next one now** takes the first queued topic of any sport. This keeps the mix over time without fixed days, to within about 5 points (the window is 20 runs, so shares below 5 rarely or never run): with 75/15/10 the order starts football, football, cricket, football, football, Formula 1, football.

Each step runs as the creator, through the same functions the screens call, so every rule (credits, locks, limits) applies unchanged.

## Data (migrations 0003, 0004 and 0006)

**autopilot_settings** (one row per user): `enabled`, `mode` (`approve` | `auto`), `run_hours_utc` (1 to 4 distinct hours), `mix` (sport → share, summing to 100), `auto_refill`, `tone`, `target_seconds`, `visibility`, `last_slot_at` (the start of the last slot handled). Migration 0004 converts `run_hour_utc`, the weekday `rotation` and `last_run_on` into these and drops them.

**autopilot_topics**: `user_id`, `position`, `category`, `subject`, `angle`, `status` (`queued`, `running`, `awaiting_approval`, `publishing`, `published`, `skipped`, `failed`), `project_id`, `error`, `run_on`.

## API (group L)

| # | Endpoint | Purpose |
|---|---|---|
| L1 | `GET /autopilot` | Settings, the queue and recent runs |
| L2 | `PATCH /autopilot` | Change settings: `enabled`, `mode`, `runHoursUtc` (1 to 4 distinct hours 0–23, returned sorted), `mix` (all three sports, whole numbers 0–100 that add up to 100), `autoRefill`, `tone`, `targetSeconds`, `visibility`, `narrator` (the channel's narrator, up to 500 characters, line breaks allowed; legends only). Turning it on needs a connected YouTube channel |
| L3 | `POST /autopilot/topics/suggest` | The language model proposes a week of topics in the mix: 7 for each daily time, at least 14 and at most 28 (a job, free). They are added to the queue |
| L4 | `POST /autopilot/topics` | Add one topic by hand |
| L5 | `DELETE /autopilot/topics/:id` | Remove a queued topic or a run from the list. For a run under way this is the **stop**: the autopilot takes it no further and the Reel stays as it is |
| L6 | `POST /autopilot/topics/:id/approve` | Publish a Reel that is waiting. `409 render_outdated` if the Reel was edited after its video was made: the autopilot renders it again and it waits once more, so an old video is never published. `409 not_waiting` otherwise |
| L7 | `POST /autopilot/topics/:id/skip` | Don't publish it (the Reel stays in the library) |
| L8 | `POST /autopilot/run` | Start the next topic now (one run at a time; it doesn't count as a scheduled slot). `409 queue_empty`, `409 not_started` with the reason |
| L9 to L11 | `/autopilot/quiz`, `/autopilot/quiz/run` | The quiz autopilot: [AUTOPILOT_QUIZ.md](AUTOPILOT_QUIZ.md). L1 and L2 also carry `playlistTitle`, `playlist`, `playlistAllowed` and `statsAllowed` (the connection may read watch numbers); each published run carries `stats` (AUTOPILOT_IDENTITY.md, I-7) |

## Edge cases

| # | Case | Behaviour |
|---|---|---|
| AP-1 | The queue is empty | The slot is skipped; the screen says the queue is empty. With automatic refill on, suggestions are requested for the next slot |
| AP-2 | Not enough credits | The topic fails with that reason; autopilot stays on |
| AP-3 | YouTube needs reconnecting, or is switched off | The Reel waits as `awaiting_approval` with the reason |
| AP-4 | A step fails (script refused, a scene failed, render failed) | The topic is `failed` with the reason; the project stays for the creator to fix by hand |
| AP-5 | An earlier Reel still awaits approval | The next slot still runs; several can wait |
| AP-6 | The server was down at a time | The slot runs at the next hourly check on the same UTC day. If two times passed meanwhile, only the latest runs: missed slots aren't made up |
| AP-7 | The creator edits the autopilot's project by hand | The autopilot carries on from whatever status the project has (an edit means a new render, at the usual cost) |
| AP-8 | A run never finishes | After 4 hours it is failed with that reason, so it can't block the slots after it |
| AP-9 | The title and description can't be written (hourly limit, model down) | The Reel's own title is used; a finished Reel is never failed for its post text |
| AP-11 | The earlier Reel is still being made when the next time comes | The slot waits and starts at the first hourly check after the earlier run ends. If the next time (or 00:00 UTC) comes first, the waiting slot is dropped: keep times at least two hours apart, and avoid 23:00 UTC |
| AP-12 | The times or the mix are changed during the day | A time added or moved to an hour that has already passed today doesn't run today; the schedule carries on from the next time still to come. The new mix applies from the next run |
| AP-10 | Autopilot is turned off during a run | The run under way finishes its current path; use **Stop** on the run to end it |
| AP-13 | The render fails on one stock clip (the render service times out drawing a frame of it, and names the frame) | Once per run, that scene's clip is replaced by an AI image (1 credit) and the Reel is rendered again. If that render fails too, or the frame isn't known, the topic fails as in AP-4 |

## Screen: `/app/autopilot`

A switch (on/off), the mode, the daily times (add and remove, up to four), the sport mix (three shares that must add up to 100) and the automatic refill; the queue with **Suggest topics**, add and remove; and the runs: waiting ones with the video, **Publish** and **Skip**; published ones with their link; failed ones with the reason.

## Limits to know (from the QA review, 2026-11-29)

- **Days are UTC.** The daily times are UTC hours and "today" is the UTC day; the screen shows each time in local time.
- **Credits:** a 30-second Reel costs about 5 to 7 credits, so 100 a month covers 14 to 20 Reels. Three Reels a day needs about 450 to 630 a month (an admin can set the allowance).
- **Voice quota:** the free ElevenLabs plan covers part of a month of daily Reels, and roughly a week at three a day (an estimate, not measured); after that the voice falls back to Edge TTS, which sounds different. The free plan's terms on commercial use should be checked before monetising.
- **YouTube:** each upload uses a large share of the API project's daily quota (about 6 uploads a day for the whole app, so three a day for one creator uses half of it). While the Google app is in Testing, the connection expires every 7 days and must be reconnected. YouTube may keep uploads private until the app is audited, and it does not monetise channels it judges mass-produced. The upload does not yet set YouTube's "altered or synthetic content" disclosure.
- **Stock footage and trade marks** (club crests, team liveries) are not covered by the rules above.
