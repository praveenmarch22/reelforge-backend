# ReelForge: quiz autopilot

| | |
|---|---|
| Date | 2026-12-04 |
| Status | Design, asked for by the product owner on 2026-12-04 ("build the quiz kind of thing … in the autopilot, another tab") |
| Goal | A second autopilot that makes and publishes a sports quiz Short every day, beside the legends autopilot ([AUTOPILOT.md](AUTOPILOT.md)), with each kind in its own YouTube playlist |

## Decisions

- **Format:** one Short holds **three questions**. Each question is read out with three options (A, B, C); a **5-second countdown** runs on screen; then the answer is revealed, the right option lights up and one sentence of fact is read. An intro opens it and an outro asks viewers how many they got. About 60 seconds.
- **Only fixed facts.** Questions are about things that can't change: a final's scorer, a record set in a given year, an award in a given year, a first. Never running totals ("how many goals has Ronaldo scored"), the current season, transfers or anything disputed. A wrong answer on a quiz channel is worse than no video.
- **Every answer is checked, twice.** A second language-model call, given only the questions and options, answers each one on its own, using the other model when one is available. A question it answers differently, or isn't sure of, is dropped. A third call then checks each remaining question, its answer and the fact sentence as written (a wrong year, a record that was only equalled, a "first" that wasn't). If fewer than three remain, new questions are asked for once more, with every question already asked on the "don't repeat" list; if still fewer, the run fails with that reason. (Added after the first real run, where a fact said a record was broken when it was only equalled.)
- **Answer letters are mixed.** The models put the right option first; the server moves each right option to a random letter, never the same letter for all three.
- **Length.** A quiz must render under 90 seconds. Each field has a limit (question 120 characters, option 40, fact 130), and the whole quiz is estimated (every line read aloud at 2.5 words a second, the countdowns, a little room between scenes): a question that would take the estimate over 80 seconds is left out. Real quizzes come out at about 75 to 80 seconds.
- **Fixed post text.** The title is the first question plus "| Football quiz" (each quiz its own: the same title every day looked like repeated content to YouTube); the description and hashtags are fixed. A caption written from the narration could give the answers away.
- **Sport mix:** the same kind of shares as the legends autopilot, kept separately. Default **football 100** (the owner asked for football quizzes); cricket and F1 can be given a share.
- **Daily times:** 1 to 4 UTC hours, like the legends autopilot. Default **14:00 UTC** (7:30 pm in India, US morning, European afternoon), between the legends times.
- **No topic queue.** Each run asks for fresh questions; the questions of the last 100 quiz runs are given to the model as "don't repeat".
- **Playlists, for both autopilots.** Each tab has a playlist name (defaults "Sports Legends" and "Sports Quiz"). After a Short is published it is added to that playlist, which is created on first use, as visible as the autopilot's Shorts. An empty name means no playlist; a new name, or connecting another channel, starts a new playlist.
- **Playlists need a broader YouTube permission** (`youtube`, "manage your YouTube account"), because the upload permission can't touch playlists. New connections ask for it; an existing connection must be reconnected once. Without it, publishing works as before and the screen says to reconnect.
- **Cost:** what the same Reel costs by hand. The questions cost 1 credit (like a script; the checks are free), the voice about 6 (about 75 seconds), the render 2: about 9 credits a quiz.
- **Screen:** the Autopilot page gets two tabs, **Legends** (everything there today) and **Quiz**.

## How a quiz run works

```mermaid
flowchart LR
    S[Quiz time comes] --> J[Quiz job:<br/>write 3 questions<br/>+ check each answer]
    J -->|3 checked| P[Project with 8 scenes]
    J -->|fewer than 3| F[Run failed, reason shown]
    P --> G[Voices + stock backgrounds]
    G --> R[Render with the quiz layout]
    R --> C[Title + description]
    C --> Y[Publish] --> L[Add to the quiz playlist]
```

From "Project with 8 scenes" on, a quiz run is an ordinary autopilot run: the same state machine (`advance`), the same approve-first or automatic mode, the same limits (one run of each kind at a time, 4-hour run limit, slots as in AP-6, AP-11, AP-12).

**The scenes**, in order: intro; then question 1, answer 1, question 2, answer 2, question 3, answer 3; outro. Each has narration (voiced), a stock background for the sport, and no captions (the card shows the text). A question scene lasts its voice plus the 5-second countdown.

**The layout** is kept in the project's settings (`settings.quiz`: the sport, the questions with options, answer and fact, and which scene shows what). The timeline gives each scene its part of it, and the renderer draws the quiz card over the background. Each part of the layout names its scene: if the creator adds, removes, reorders or regenerates scenes by hand, the layout no longer matches and the Reel renders as an ordinary one.

## Data (migration 0005)

- **autopilot_settings:** new column `kind` (`legends` | `quiz`); the key becomes (`user_id`, `kind`). New `playlist_title` and `playlist_id` (the playlist made for it). A quiz row starts with football 100, 14:00 UTC, approve first.
- **autopilot_topics:** new column `kind`. A quiz run is a topic row made at its slot: `category` the sport, `subject` "Football quiz", `angle` the first question (shortened).
- **jobs:** new job type `quiz`.

## API (group L, additions)

| # | Endpoint | Purpose |
|---|---|---|
| L1, L2 | `GET`, `PATCH /autopilot` | Unchanged for the legends autopilot, plus `playlistTitle` (0 to 60 characters) and, read-only, `playlist` (`{id, url}` or null) and `playlistAllowed` (the connection has the playlist permission) |
| L9 | `GET /autopilot/quiz` | The quiz settings and its recent runs |
| L10 | `PATCH /autopilot/quiz` | `enabled`, `mode`, `runHoursUtc`, `mix`, `visibility`, `playlistTitle`, with the same rules as L2. Turning it on needs a connected channel |
| L11 | `POST /autopilot/quiz/run` | Make a quiz now (doesn't count as a slot). `409 not_started` while one is being made |
| L5, L6, L7 | delete, approve, skip | Work on quiz runs too |

## Edge cases

| # | Case | Behaviour |
|---|---|---|
| Q-1 | The model can't give three questions that pass the check | Asked once more; then the run fails with "Not enough questions could be checked" (the question credit is refunded, as for any failed job) |
| Q-2 | A legends run and a quiz run are due together | Each kind has its own "one at a time"; renders queue on the one render worker |
| Q-3 | The connection lacks the playlist permission | The Short is published; the run notes "Not added to the playlist: reconnect YouTube" |
| Q-4 | Adding to the playlist fails (quota, deleted playlist) | The Short stays published, the reason is noted on the run; a deleted playlist is made again next time |
| Q-5 | The creator edits a quiz Reel's scenes | See "The layout" above |
| Q-6 | The language model repeats an old question | The "don't repeat" list covers the last 100 runs; a repeat after that is possible |

## Limits to know

- **The check is a second opinion, not proof.** Both models can share a wrong belief. Approve-first mode is the safe setting until the quizzes have run for a while.
- **YouTube:** each upload uses about a sixth of the app's daily quota; three legends and one quiz a day use about two thirds. Playlist calls use a little more.
- **Credits:** one quiz a day is about 270 a month on top of the legends autopilot.
- **Editing a quiz's narration doesn't change its card.** To fix a wrong question while approving, skip the run (or edit the scenes, which makes it an ordinary Reel).
