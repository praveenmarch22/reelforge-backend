"""The daily autopilots: legends (docs/AUTOPILOT.md), up to four Reels a day from a topic queue,
and quiz (docs/AUTOPILOT_QUIZ.md), fresh quiz questions at each time. Both are made and
published without the creator starting each step.

Two scheduled tasks drive it. `start_due` creates a project for each creator who has a daily
time that has come; `advance_all` moves every running topic one step by looking at its
project's status.
Each step calls the same functions the screens call, as the creator, so every rule (credits,
locks, limits) applies unchanged.
"""

from __future__ import annotations

import logging
import re
import uuid
from datetime import UTC, datetime, timedelta

from flask import g
from pydantic import ValidationError
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from . import jobs, projects, publishing, reel, renders, stats, visuals
from .errors import ApiError
from .extensions import db
from .models import AutopilotSettings, AutopilotTopic, Job, Post, PostStats, Project, Render, User
from .schemas import _iso
from .script_rules import DEFAULT_SETTINGS
from .sessions import now

log = logging.getLogger(__name__)

CATEGORIES = ("football", "f1", "cricket")
CATEGORY_NAMES = {"football": "football", "f1": "Formula 1", "cricket": "cricket"}
# A year: not part of a season ("2005-06"), a count or a distance ("2000 Test runs", "1900 metres").
YEAR = re.compile(
    r"(?<![\d.,/\u2013-])\b(18[5-9]\d|19\d\d|20\d\d)\b(?![-\u2013/]\d)"
    r"(?![\s-]+(?:test\b|odi\b|t20\b|runs?\b|goals?\b|wickets?\b|points?\b|metres?\b|meters?\b|"
    r"m\b|km\b|yards?\b|laps?\b|miles?\b|games?\b|matches\b|caps?\b|minutes?\b|days?\b))",
    re.IGNORECASE,
)
CHANNEL_MAX = 40
# Each sport's share of the Reels, adding up to 100 (the product owner's choice, 2026-12-02).
DEFAULT_MIX = {"football": 75, "cricket": 15, "f1": 10}
DEFAULT_HOURS = [17]  # UTC: US midday, European evening
HOURS_MAX = 4
# The mix is kept over the creator's last runs, so it holds whatever the order of the queue.
MIX_WINDOW = 20
# Automatic refill: below this many days of queued topics, at most once in this long (shorter
# than the gap between two usual daily times, so the next time can always ask again: QAS-003).
REFILL_BELOW_DAYS = 2
REFILL_EVERY = timedelta(hours=5)
# How many past topics the suggestions are told not to repeat (QAS-004).
AVOID_MAX = 200
SUGGEST_MIN, SUGGEST_MAX = 14, 28
ACTIVE = ("running", "publishing")
KINDS = ("legends", "quiz")
# What a new row starts with, per kind (docs/AUTOPILOT_QUIZ.md, "Decisions").
KIND_DEFAULTS = {
    "legends": {"playlist_title": "Sports Legends"},
    "quiz": {
        "playlist_title": "Sports Quiz",
        "run_hours_utc": [14],
        "mix": {"football": 100, "cricket": 0, "f1": 0},
        "auto_refill": False,
        "target_seconds": 60,
    },
}
PLAYLIST_SCOPES = (
    "https://www.googleapis.com/auth/youtube",
    "https://www.googleapis.com/auth/youtube.force-ssl",
)
QUEUE_MAX = 60
RUNS_SHOWN = 30
# A run that hasn't finished by then is failed, so it can never block the slots after it (QAP-003).
RUN_LIMIT = timedelta(hours=4)

# Given to the script model as rules of its own, outside the creator's quoted text (QAP-001).
SCRIPT_RULES = (
    "This video is about a real person. Use only widely documented facts; if unsure of a number or date, "
    "leave it out. No invented quotes, no private life, no rumours.",
    "visual_prompt and stock_query never name or describe a real person. Show places and objects instead: "
    "stadiums, crowds, trophies, cars, pitches, kit, a figure seen from behind or in silhouette.",
    # The first second decides whether the Short is watched (docs/AUTOPILOT_IDENTITY.md, I-3).
    "Scene 1 is one sentence of at most 12 words: it names the legend within its first five words and "
    "states the most surprising fact of the story. Never open with 'Did you know', a question to the "
    "viewer, or an introduction.",
    "Scene 1's stock_query shows that moment itself (a ball hitting the net, a trophy lifted, a scoreboard, "
    "a finish line), not a stadium or a crowd.",
    # QAI-001: pace without asking for numbers.
    "Every scene moves the story on: a turn, a contrast, a consequence. No filler sentences. "
    "Use only numbers that are famous and widely quoted; "
    "never work out averages, rates or comparisons yourself.",
    # A point of view, so the Short isn't a summary anyone could make (I-2).
    "One sentence gives the channel's own view of the story, in the first person, built on the angle in the "
    "TOPIC. It is worded as an opinion and states no fact of its own. Word it freshly each time.",
)
NARRATOR_MAX = 500
# Put in front of every AI image prompt of an autopilot Reel (QAP-001).
IMAGE_RULE = "no recognisable real person, no face, figures only from behind or in silhouette"


def utc_now() -> datetime:
    """The time the schedule goes by (one place, so tests can set it)."""
    return datetime.now(UTC)


def narrator_for(project_id) -> str:
    """The narrator the creator described for their legends Reels (I-1), for this autopilot
    project; "" for a quiz, another Reel, or none described."""
    if project_id is None:
        return ""
    return (
        db.session.execute(
            select(AutopilotSettings.narrator)
            .join(AutopilotTopic, AutopilotTopic.user_id == AutopilotSettings.user_id)
            .where(
                AutopilotTopic.project_id == project_id,
                AutopilotTopic.kind == "legends",
                AutopilotSettings.kind == "legends",
            )
            .limit(1)
        ).scalar_one_or_none()
        or ""
    )


def is_autopilot(project_id) -> bool:
    if project_id is None:
        return False
    return (
        db.session.execute(
            select(AutopilotTopic.id).where(AutopilotTopic.project_id == project_id).limit(1)
        ).first()
        is not None
    )


def image_prompt_for(project_id, scene_prompt: str) -> tuple[str, str]:
    """For an autopilot Reel: the scene prompt without the legend's name, and the rule to put in
    front of the whole image prompt. For any other Reel: the prompt unchanged and no rule."""
    topic = db.session.execute(
        select(AutopilotTopic).where(AutopilotTopic.project_id == project_id).limit(1)
    ).scalar_one_or_none()
    if topic is None:
        return scene_prompt, ""
    if topic.kind == "quiz":  # no one is named in a quiz's backgrounds (QAQ-007)
        return scene_prompt, IMAGE_RULE
    # The whole name first, then each of its words, as whole words only (BUG-094).
    names = [topic.subject, *sorted(topic.subject.split(), key=len, reverse=True)]
    cleaned = scene_prompt
    for name in names:
        if len(name) > 2:
            cleaned = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", "the athlete", cleaned, flags=re.IGNORECASE)
    return cleaned, IMAGE_RULE


def signature_year(angle: str) -> str:
    """The only year written in the angle, or "" when it has none or several (I-4). The card
    shows it only while the fact-checked script says it too (`timeline.signatures`)."""
    years = set(YEAR.findall(angle or ""))
    return years.pop() if len(years) == 1 else ""


def short_channel(title: str) -> str:
    """The channel's name for the cards: cut at a word, with an ellipsis, past CHANNEL_MAX."""
    title = " ".join((title or "").split())
    if len(title) <= CHANNEL_MAX:
        return title
    cut = title[: CHANNEL_MAX - 1]
    if " " in cut:
        cut = cut.rsplit(" ", 1)[0]
    return cut.rstrip(" -·,") + "…"


def signature_for(user: User, topic: AutopilotTopic) -> dict:
    """What a legends Reel's name card and end card say (docs/AUTOPILOT_IDENTITY.md, I-4)."""
    account = user.youtube_account
    return {
        "name": topic.subject,
        "year": signature_year(topic.angle),
        "channel": short_channel(account.channel_title if account is not None else ""),
    }


def settings_for(user_id, kind: str = "legends", *, lock: bool = False) -> AutopilotSettings:
    """The creator's settings for one kind of autopilot, created with that kind's defaults on
    first use (safe when two requests arrive together: QAP-010)."""
    db.session.execute(
        insert(AutopilotSettings.__table__)
        .values(user_id=user_id, kind=kind, **KIND_DEFAULTS[kind])
        .on_conflict_do_nothing(index_elements=["user_id", "kind"])
    )
    query = select(AutopilotSettings).where(
        AutopilotSettings.user_id == user_id, AutopilotSettings.kind == kind
    )
    return db.session.execute(query.with_for_update() if lock else query).scalar_one()


def topic_text(topic: AutopilotTopic) -> str:
    """The project's topic: the legend and the story (the rules travel separately)."""
    return f"{topic.subject} ({CATEGORY_NAMES.get(topic.category, topic.category)} legend): {topic.angle}"[
        :300
    ]


def _fail(topic_id, message: str) -> None:
    db.session.rollback()
    topic = db.session.get(AutopilotTopic, topic_id)
    if topic is not None and topic.status in ACTIVE + ("queued",):
        topic.status, topic.error = "failed", message[:300]
        topic.run_on = topic.run_on or now().date()  # so it shows at the top of the runs (QAP-004)
        db.session.commit()
    log.info("autopilot topic failed", extra={"topic_id": str(topic_id), "reason": message})


def _wait_for_creator(topic_id, message: str | None) -> None:
    """The Reel is made but isn't published; the creator decides (AP-3)."""
    db.session.rollback()
    topic = db.session.get(AutopilotTopic, topic_id)
    if topic is not None:
        topic.status, topic.error = "awaiting_approval", (message or "")[:300] or None
        db.session.commit()


# ---------------------------------------------------------------- starting a slot's Reel


def mix_of(settings: AutopilotSettings) -> dict[str, int]:
    """The creator's shares for every sport (0 for one left out)."""
    mix = settings.mix or DEFAULT_MIX
    return {c: int(mix.get(c, 0)) for c in CATEGORIES}


def split_by_mix(mix: dict[str, int], count: int) -> dict[str, int]:
    """`count` topics shared out by the mix, in whole topics (largest remainders first).
    A sport with no share gets none."""
    total = sum(mix.values())
    if total <= 0:
        mix, total = DEFAULT_MIX, sum(DEFAULT_MIX.values())
    exact = {c: count * mix.get(c, 0) / total for c in CATEGORIES}
    out = {c: int(exact[c]) for c in CATEGORIES}
    by_remainder = sorted(CATEGORIES, key=lambda c: (exact[c] - out[c], mix.get(c, 0)), reverse=True)
    for c in by_remainder[: count - sum(out.values())]:
        out[c] += 1
    return {c: n for c, n in out.items() if n > 0}


def slot_for(hours: list[int], at: datetime) -> datetime | None:
    """The latest of the creator's daily times that has come today (UTC), or None before the
    first one. Missed slots aren't made up: only the latest counts (AP-6)."""
    due = [h for h in hours or DEFAULT_HOURS if h <= at.hour]
    if not due:
        return None
    return at.replace(hour=max(due), minute=0, second=0, microsecond=0)


def next_topic(user_id, *, only_in_mix: bool = False) -> AutopilotTopic | None:
    """The first queued topic of the sport that is furthest below its share of the creator's
    last runs. If no sport in the mix has a queued topic: nothing for a scheduled run
    (`only_in_mix`: a sport at 0 is never made by itself, QAS-005), and the first queued topic
    of any sport for a run started by hand."""
    settings = settings_for(user_id)
    queued = list(
        db.session.execute(
            select(AutopilotTopic)
            .where(
                AutopilotTopic.user_id == user_id,
                AutopilotTopic.kind == "legends",
                AutopilotTopic.status == "queued",
            )
            .order_by(AutopilotTopic.position, AutopilotTopic.created_at)
        ).scalars()
    )
    if not queued:
        return None
    mix = mix_of(settings)
    total = sum(mix.values())
    available = {t.category for t in queued}
    wanted = [c for c in CATEGORIES if mix[c] > 0 and c in available]
    if not wanted or total <= 0:
        return None if only_in_mix else queued[0]
    sport = pick_sport(user_id, "legends", mix, wanted)
    return next(t for t in queued if t.category == sport)


def pick_sport(user_id, kind: str, mix: dict[str, int], wanted: list[str]) -> str:
    """The sport among `wanted` furthest below its share of the creator's last runs of this kind."""
    total = sum(mix.values())
    recent = list(
        db.session.execute(
            select(AutopilotTopic.category)
            .where(
                AutopilotTopic.user_id == user_id,
                AutopilotTopic.kind == kind,
                AutopilotTopic.status != "queued",
            )
            .order_by(AutopilotTopic.run_on.desc().nulls_last(), AutopilotTopic.updated_at.desc())
            .limit(MIX_WINDOW)
        ).scalars()
    )
    # How many of the next (len + 1) runs each sport should have had, less what it has had.
    behind = {c: mix[c] / total * (len(recent) + 1) - recent.count(c) for c in wanted}
    return max(wanted, key=lambda c: (round(behind[c], 6), mix[c]))


def start_next(
    user: User, *, today: datetime | None = None, slot: datetime | None = None
) -> AutopilotTopic | None:
    """Creates the project for the creator's next topic and starts its script. One at a time.
    Returns the topic (`running`, or `failed` with its reason), or None when a run is under way
    or the queue is empty (AP-1). `slot`: the scheduled time this run is for. The slot counts as
    handled whatever happens, so a failure isn't repeated every hour; a run started by hand has
    no slot and doesn't count as one (QAP-011)."""
    today = today or utc_now()
    g.user = user
    # The settings row stays locked until the project exists, so two starts at the same moment
    # can't take the same topic (BUG-092). Nothing is saved before that either: a fault here
    # leaves the slot open for the next hourly check (BUG-093).
    settings = settings_for(user.id, lock=True)
    if slot is not None and settings.last_slot_at is not None and settings.last_slot_at >= slot:
        db.session.rollback()  # another worker started it meanwhile
        return None
    busy = _busy(user.id, "legends")
    topic = None if busy else next_topic(user.id, only_in_mix=slot is not None)
    if topic is None:
        if slot is not None and not busy:
            settings.last_slot_at = slot  # an empty queue: the slot is skipped (AP-1)
        db.session.commit()
        return None
    topic_id = topic.id
    try:
        from .routes.projects import script_input, start_llm_job

        project = Project(
            user_id=user.id,
            topic=topic_text(topic),
            tone=settings.tone,
            mode="faceless",
            target_seconds=settings.target_seconds,
            style="cinematic",
            character="",
            voice_id=user.default_voice_id,
            settings={
                **DEFAULT_SETTINGS,
                "captionStyle": user.default_caption_style,
                "signature": signature_for(user, topic),
            },
            status="scripting",
        )
        db.session.add(project)
        db.session.flush()
        job = start_llm_job(
            "script",
            project=project,
            input=script_input(
                project,
                first=True,
                previousStatus="draft",
                rules=list(SCRIPT_RULES),
                narrator=settings.narrator,
                factCheck=True,
            ),
        )
        topic.status, topic.project_id, topic.run_on, topic.error = "running", project.id, today.date(), None
        if slot is not None:
            settings.last_slot_at = slot
        db.session.commit()
        jobs.dispatch([job])
    except ApiError as e:
        _fail(topic_id, e.message)
        if slot is not None:
            # A refusal (no credits, say) counts as the slot's run, so it isn't repeated hourly.
            settings_for(user.id, lock=True).last_slot_at = slot
            db.session.commit()
    return db.session.get(AutopilotTopic, topic_id)


def _busy(user_id, kind: str) -> bool:
    """One run of each kind at a time (Q-2)."""
    return (
        db.session.execute(
            select(AutopilotTopic.id)
            .where(
                AutopilotTopic.user_id == user_id,
                AutopilotTopic.kind == kind,
                AutopilotTopic.status == "running",
            )
            .limit(1)
        ).first()
        is not None
    )


def start_quiz(
    user: User, *, today: datetime | None = None, slot: datetime | None = None
) -> AutopilotTopic | None:
    """Starts a quiz run: a project and the job that writes and checks its questions
    (docs/AUTOPILOT_QUIZ.md). The same rules as `start_next`: one at a time, and a slot counts
    as handled whatever happens. Returns the topic, or None when a quiz is being made or no
    sport has a share."""
    from .quiz import recent_questions, sport_name, sport_title
    from .routes.projects import start_llm_job

    today = today or utc_now()
    g.user = user
    settings = settings_for(user.id, "quiz", lock=True)
    if slot is not None and settings.last_slot_at is not None and settings.last_slot_at >= slot:
        db.session.rollback()
        return None
    mix = mix_of(settings)
    wanted = [c for c in CATEGORIES if mix[c] > 0]
    if _busy(user.id, "quiz") or not wanted:
        if slot is not None and wanted:
            pass  # busy: the slot waits for the next hourly check (AP-11)
        elif slot is not None:
            settings.last_slot_at = slot
        db.session.commit()
        return None
    sport = pick_sport(user.id, "quiz", mix, wanted)
    position = (
        db.session.execute(
            select(func.coalesce(func.max(AutopilotTopic.position), 0)).where(
                AutopilotTopic.user_id == user.id
            )
        ).scalar_one()
        + 1
    )
    topic = AutopilotTopic(
        id=uuid.uuid4(),
        kind="quiz",
        user_id=user.id,
        position=position,
        category=sport,
        subject=f"{sport_title(sport)} quiz"[:80],
        angle="The questions are being written.",
        status="running",
        run_on=today.date(),
    )
    db.session.add(topic)
    db.session.flush()
    topic_id = topic.id
    try:
        project = Project(
            user_id=user.id,
            topic=f"{sport_title(sport)} legends quiz",
            tone="educational",
            mode="faceless",
            target_seconds=60,
            style="cinematic",
            character="",
            voice_id=user.default_voice_id,
            settings={**DEFAULT_SETTINGS, "captionStyle": user.default_caption_style, "showCaptions": False},
            status="scripting",
        )
        db.session.add(project)
        db.session.flush()
        job = start_llm_job(
            "quiz",
            project=project,
            input={"sport": sport, "sportName": sport_name(sport), "avoid": recent_questions(user.id)},
        )
        topic.project_id = project.id
        if slot is not None:
            settings.last_slot_at = slot
        db.session.commit()
        jobs.dispatch([job])
    except ApiError as e:
        db.session.rollback()
        g.user = user
        settings = settings_for(user.id, "quiz", lock=True)
        failed = AutopilotTopic(
            id=topic_id,
            kind="quiz",
            user_id=user.id,
            position=position,
            category=sport,
            subject=f"{sport_title(sport)} quiz"[:80],
            angle="No questions were written.",
            status="failed",
            error=e.message[:300],
            run_on=today.date(),
        )
        db.session.add(failed)
        if slot is not None:
            settings.last_slot_at = slot
        db.session.commit()
    return db.session.get(AutopilotTopic, topic_id)


def start_due(at: datetime | None = None) -> int:
    """Hourly: refills every creator's queue if it is running low, then, for every creator with
    a daily time that has come and isn't handled yet, starts that slot's Reel (AP-6)."""
    at = at or utc_now()
    rows = db.session.execute(
        select(
            AutopilotSettings.user_id,
            AutopilotSettings.kind,
            AutopilotSettings.run_hours_utc,
            AutopilotSettings.last_slot_at,
        ).where(AutopilotSettings.enabled.is_(True))
    ).all()
    db.session.commit()
    started = 0
    for user_id, kind, hours, last_slot_at in rows:
        user = db.session.get(User, user_id)
        if user is None or user.deleted_at is not None or user.disabled_at is not None:
            continue
        slot = slot_for(hours, at)
        if kind == "quiz":
            if slot is not None and (last_slot_at is None or last_slot_at < slot):
                try:
                    topic = start_quiz(user, today=at, slot=slot)
                    started += 1 if topic is not None and topic.status == "running" else 0
                except Exception:  # noqa: BLE001 - one creator's trouble never stops the others
                    db.session.rollback()
                    log.exception("quiz autopilot could not start", extra={"user_id": str(user_id)})
            continue
        if slot is not None and (last_slot_at is None or last_slot_at < slot):
            try:
                topic = start_next(user, today=at, slot=slot)
                started += 1 if topic is not None and topic.status == "running" else 0
            except Exception:  # noqa: BLE001 - one creator's trouble never stops the others
                db.session.rollback()
                log.exception("autopilot could not start", extra={"user_id": str(user_id)})
        # Every hour, due or not, and after the start so the topic just taken isn't counted:
        # a refill that failed is asked for again well before the next time (QAS-003).
        try:
            refill_if_low(user)
        except Exception:  # noqa: BLE001 - a refill that can't start never stops a run
            db.session.rollback()
            log.exception("autopilot could not refill", extra={"user_id": str(user_id)})
    return started


# ---------------------------------------------------------------- suggestions and the refill


def suggest(user: User) -> Job:
    """Starts the job that proposes a week of topics in the creator's mix: 7 for each daily
    time, within SUGGEST_MIN and SUGGEST_MAX (L3). Caller commits, then dispatches."""
    from .routes.projects import start_llm_job

    g.user = user
    settings = settings_for(user.id)
    count = min(SUGGEST_MAX, max(SUGGEST_MIN, 7 * len(settings.run_hours_utc or DEFAULT_HOURS)))
    known = db.session.execute(
        select(AutopilotTopic.subject, AutopilotTopic.angle)
        .where(AutopilotTopic.user_id == user.id, AutopilotTopic.kind == "legends")
        .order_by(AutopilotTopic.created_at.desc())
        .limit(AVOID_MAX)
    ).all()
    return start_llm_job(
        "autopilot_topics",
        input={
            "mix": split_by_mix(mix_of(settings), count),
            "avoid": [f"{k.subject}: {k.angle}" for k in known],
        },
    )


def refill_if_low(user: User) -> bool:
    """Asks for suggestions when fewer than REFILL_BELOW_DAYS days of topics in the creator's
    mix are queued, at most once every REFILL_EVERY (a request that failed doesn't count, so it
    is asked again at the next hourly check). True when a job was started."""
    # Locked, so two checks at the same moment ask once (BUG-097).
    settings = settings_for(user.id, lock=True)
    if not settings.enabled or not settings.auto_refill:
        db.session.commit()
        return False
    in_mix = [c for c, share in mix_of(settings).items() if share > 0] or list(CATEGORIES)
    queued = db.session.execute(
        select(func.count())
        .select_from(AutopilotTopic)
        .where(
            AutopilotTopic.user_id == user.id,
            AutopilotTopic.kind == "legends",
            AutopilotTopic.status == "queued",
            AutopilotTopic.category.in_(in_mix),
        )
    ).scalar_one()
    recent = db.session.execute(
        select(Job.id)
        .where(
            Job.user_id == user.id,
            Job.type == "autopilot_topics",
            Job.state.in_(("queued", "running", "succeeded")),
            Job.queued_at > now() - REFILL_EVERY,
        )
        .limit(1)
    ).first()
    if queued >= REFILL_BELOW_DAYS * len(settings.run_hours_utc or DEFAULT_HOURS) or recent is not None:
        db.session.commit()
        return False
    try:
        job = suggest(user)
        db.session.commit()
    except ApiError as e:
        db.session.rollback()
        log.info("autopilot refill refused", extra={"user_id": str(user.id), "reason": e.code})
        return False
    jobs.dispatch([job])
    return True


# ---------------------------------------------------------------- moving a run forward


def _latest_job(project_id, job_type: str) -> Job | None:
    return db.session.execute(
        select(Job)
        .where(Job.project_id == project_id, Job.type == job_type)
        .order_by(Job.queued_at.desc())
        .limit(1)
    ).scalar_one_or_none()


def _video(project_id) -> Render | None:
    return db.session.execute(
        select(Render)
        .where(Render.project_id == project_id, Render.state == "succeeded")
        .order_by(Render.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()


def publish(topic: AutopilotTopic, project: Project) -> None:
    """Publishes the topic's finished Reel to YouTube (the project is locked). Commits and
    dispatches. Raises ApiError (`render_outdated` when the Reel was edited after its video was
    made: the edited Reel is never published as the old video, QAP-002)."""
    from .project_schemas import PublishBody

    render = _video(project.id)
    if render is None:
        raise ApiError(409, "not_ready", "The Reel has no finished video.")
    if render.timeline_version < project.timeline_version or project.status not in (
        "rendered",
        "post_failed",
    ):
        raise ApiError(409, "render_outdated", "The Reel was edited after its video was made.")
    settings = settings_for(topic.user_id, topic.kind)
    try:
        body = PublishBody.model_validate(
            {
                "platform": "youtube",
                "title": (project.post_title or project.title)[:100].replace("<", "").replace(">", "").strip()
                or topic.subject,
                "caption": project.post_caption.replace("<", "").replace(">", ""),
                "hashtags": [h for h in project.hashtags if "<" not in h and ">" not in h],
                "visibility": settings.visibility,
            }
        )
    except ValidationError:
        raise ApiError(
            409, "post_text_invalid", "The title or description can't be published as it is."
        ) from None
    _, job = publishing.start_publish(render, project, body)
    topic.status, topic.error = "publishing", None
    db.session.commit()
    jobs.dispatch([job])


STILL_RETRY = "autopilotStillRetry"
# A clip that starts within this many frames of the failing one may be the one being drawn
# (scenes cross-fade into each other).
NEAR_FRAMES = 15


def clip_scene_at(render: Render | None, frame: int | None) -> str | None:
    """The id of the scene whose video clip the render failed on, from the render's own timeline."""
    if render is None or frame is None:
        return None
    clips = [
        s for s in (render.timeline or {}).get("scenes", []) if s.get("visual", {}).get("kind") == "video"
    ]
    for near in (0, NEAR_FRAMES):
        for scene in clips:
            start, length = scene.get("startFrame", 0), scene.get("durationInFrames", 0)
            if start - near <= frame < start + length + near:
                return scene.get("id")
    return None


def _still_in_place_of_clip(project: Project) -> bool:
    """A render that failed on one stock clip (the service timed out drawing a frame of it) is
    tried once more with an AI image in that scene's place, so the Short still goes out
    (docs/AUTOPILOT.md, AP-13). True if the new image is being made; the caller commits nothing."""
    if (project.settings or {}).get(STILL_RETRY):
        return False  # tried once already
    job = _latest_job(project.id, "render")
    render = renders.latest_render(project)
    scene_id = clip_scene_at(render, renders.failed_frame(job))
    scene = next((s for s in project.scenes if str(s.id) == scene_id), None)
    if scene is None or scene.visual_source != "stock" or scene.visual_status != "ready":
        return False
    project.settings = {**(project.settings or {}), STILL_RETRY: True}
    projects.mark_visual_outdated(scene)
    scene.visual_source = "ai_image"
    try:
        visual = visuals.start_visual_job(project, scene)
    except ApiError as e:
        log.warning(
            "no image in place of a failing clip", extra={"project_id": str(project.id), "code": e.code}
        )
        db.session.rollback()
        return False
    # The scene is being made again: the Reel waits for it, then renders (advance, "ready").
    project.status = "generating"
    projects.after_edit(project)
    log.info("a clip failed to render; trying an image in its place", extra={"project_id": str(project.id)})
    db.session.commit()
    jobs.dispatch([visual])
    return True


def advance(topic_id) -> None:
    """Moves one topic's run one step, from its project's status (AP-7)."""
    seen = db.session.get(AutopilotTopic, topic_id)
    if seen is None or seen.status not in ACTIVE:
        db.session.rollback()
        return
    user = db.session.get(User, seen.user_id)
    if user is None or user.deleted_at is not None or user.disabled_at is not None or seen.project_id is None:
        return _fail(topic_id, "The account or the Reel is gone.")
    g.user = user
    try:
        project = projects.get_project(user.id, str(seen.project_id), lock=True)
    except ApiError:
        return _fail(topic_id, "The Reel was deleted.")
    # The project first, then the topic: the same order everywhere (QAP-013).
    topic = db.session.execute(
        select(AutopilotTopic).where(AutopilotTopic.id == topic_id).with_for_update()
    ).scalar_one_or_none()
    if topic is None or topic.status not in ACTIVE:
        db.session.rollback()
        return
    status = project.status
    if now() - topic.updated_at > RUN_LIMIT:
        return _fail(topic_id, "This run took too long and was stopped. Open the Reel to carry on by hand.")

    if topic.status == "publishing":
        if status == "posted":
            topic.status, topic.error = "published", None
            db.session.commit()
            add_to_playlist(topic_id)
        elif status != "posting":
            post = db.session.execute(
                select(Post).where(Post.project_id == project.id).order_by(Post.created_at.desc()).limit(1)
            ).scalar_one_or_none()
            _wait_for_creator(topic_id, (post.error_message if post else None) or "Publishing didn't finish.")
        else:
            db.session.rollback()
        return

    if status in ("scripting", "generating", "rendering", "posting"):
        db.session.rollback()  # still working
        return
    if status == "draft" and not project.scenes:
        job = _latest_job(project.id, "quiz" if topic.kind == "quiz" else "script")
        return _fail(topic_id, (job.error_message if job else None) or "The script couldn't be written.")
    if status == "needs_attention":
        return _fail(topic_id, "Some scenes couldn't be made. Open the Reel to retry them.")
    if status == "render_failed":
        if _still_in_place_of_clip(project):
            return
        return _fail(topic_id, "The video couldn't be rendered. Open the Reel to try again.")
    if status == "posted":
        topic.status = "published"
        db.session.commit()
        add_to_playlist(topic_id)
        return

    try:
        if status == "draft":
            new_jobs, _ = reel.generate(project, None)
            if not new_jobs:
                # Nothing can be started (a scene waits for an upload, say): it needs the creator.
                return _fail(topic_id, "Some scenes need you. Open the Reel to finish them.")
            projects.after_edit(project)
            db.session.commit()
            jobs.dispatch(new_jobs)
        elif status == "ready":
            _, job = renders.start_render(project)
            db.session.commit()
            jobs.dispatch([job])
        elif status == "post_failed":
            post = publishing.latest_post(project.id)
            _wait_for_creator(topic_id, (post.error_message if post else None) or "Publishing didn't finish.")
        elif status == "rendered":
            caption = _latest_job(project.id, "caption")
            if not project.post_title and caption is None:
                _start_caption(topic, project)
            elif caption is not None and caption.state in ("queued", "running"):
                db.session.rollback()
            elif settings_for(user.id, topic.kind).mode == "auto":
                publish(topic, project)
            else:
                topic.status, topic.error = "awaiting_approval", None
                db.session.commit()
    except ApiError as e:
        if e.code == "already_running":
            db.session.rollback()  # another of the creator's Reels is rendering: next round
        elif status == "rendered":
            # The Reel is made: whatever stops the publish, it waits for the creator (AP-3).
            _wait_for_creator(topic_id, e.message)
        else:
            _fail(topic_id, e.message)


# ---------------------------------------------------------------- playlists


def playlist_allowed(account) -> bool:
    """Whether the YouTube connection may change playlists (docs/AUTOPILOT_QUIZ.md)."""
    return account is not None and any(s in (account.scopes or []) for s in PLAYLIST_SCOPES)


def add_to_playlist(topic_id) -> None:
    """Adds a published Short to its autopilot's playlist, making the playlist on first use. A
    failure never unpublishes anything: the reason is noted on the run (Q-3, Q-4)."""
    from . import connections
    from .models import YoutubeAccount
    from .providers.publish import PublishError, youtube

    topic = db.session.get(AutopilotTopic, topic_id)
    if topic is None or topic.project_id is None:
        return
    settings = settings_for(topic.user_id, topic.kind)
    title = (settings.playlist_title or "").strip()
    post = db.session.execute(
        select(Post)
        .where(Post.project_id == topic.project_id, Post.state == "published")
        .order_by(Post.created_at.desc())
        .limit(1)
    ).scalar_one_or_none()
    account = db.session.query(YoutubeAccount).filter_by(user_id=topic.user_id).one_or_none()
    db.session.commit()
    if not title or post is None or not post.media_id:
        return

    def note(message: str) -> None:
        found = db.session.get(AutopilotTopic, topic_id)
        if found is not None:
            found.error = message[:300]
            db.session.commit()

    if account is None or account.status != "connected" or not playlist_allowed(account):
        return note("Not added to the playlist: reconnect YouTube to allow playlists.")
    client = youtube(current_settings())
    try:
        token = connections.access_token(account.id)
        playlist_id = settings.playlist_id
        if playlist_id and not client.playlist_exists(token, playlist_id):
            playlist_id = None  # deleted on YouTube: made again (Q-4)
        if not playlist_id:
            # The playlist is as visible as the Shorts the autopilot publishes.
            playlist_id = client.create_playlist(token, title, settings.visibility)
            locked = settings_for(topic.user_id, topic.kind, lock=True)
            locked.playlist_id = playlist_id
            db.session.commit()
        client.add_to_playlist(token, playlist_id, post.media_id)
    except (PublishError, ApiError) as e:
        db.session.rollback()
        log.info("autopilot: playlist not updated", extra={"topic_id": str(topic_id), "reason": str(e)})
        reason = (
            e.message
            if isinstance(e, ApiError)
            else "YouTube's daily limit is reached; the next Short is added."
            if e.code == "quota_exceeded"
            else jobs.MESSAGES.get(e.code, "YouTube refused it.")
        )
        note(f"Not added to the playlist: {reason}")


def current_settings():
    from flask import current_app

    return current_app.extensions["settings"]


def _start_caption(topic: AutopilotTopic, project: Project) -> None:
    """The title and description for a finished Reel. If the language model can't be asked now
    (the hourly limit, no credits), the Reel's own title is used: a made Reel is never failed
    for its post text (QAP-007)."""
    from .routes.projects import start_llm_job

    topic_id, project_id = topic.id, project.id
    script = " ".join(s.narration for s in project.scenes)[:4000]
    try:
        job = start_llm_job(
            "caption",
            project=project,
            input={"title": project.title, "topic": f"{topic.subject}: {topic.angle}", "script": script},
        )
        db.session.commit()
        jobs.dispatch([job])
    except ApiError:
        db.session.rollback()
        project = db.session.get(Project, project_id)
        project.post_title = project.title[:100]
        db.session.commit()
        log.info("autopilot: post text skipped", extra={"topic_id": str(topic_id)})


def advance_all() -> int:
    """Every 2 minutes: one step for every run under way."""
    ids = list(
        db.session.execute(select(AutopilotTopic.id).where(AutopilotTopic.status.in_(ACTIVE))).scalars()
    )
    db.session.commit()
    for topic_id in ids:
        try:
            advance(topic_id)
        except Exception:  # noqa: BLE001 - one run's trouble never stops the others
            db.session.rollback()
            log.exception("autopilot could not advance", extra={"topic_id": str(topic_id)})
    return len(ids)


# ---------------------------------------------------------------- the queue


def add_topics(user_id, items: list[dict], *, new_only: bool = False) -> list[AutopilotTopic]:
    """Appends topics to the creator's queue (up to QUEUE_MAX queued ones). Caller commits.
    `new_only` (suggestions): a story that has already run is left out too, so a refill can't
    publish it a second time (QAS-004); the creator may still add one again by hand."""
    queued = db.session.execute(
        select(AutopilotTopic.position, AutopilotTopic.subject, AutopilotTopic.angle).where(
            AutopilotTopic.user_id == user_id, AutopilotTopic.status == "queued"
        )
    ).all()
    known = {(q.subject.lower(), q.angle.lower()) for q in queued}
    if new_only:
        ran = db.session.execute(
            select(AutopilotTopic.subject, AutopilotTopic.angle).where(
                AutopilotTopic.user_id == user_id, AutopilotTopic.status != "queued"
            )
        ).all()
        known |= {(r.subject.lower(), r.angle.lower()) for r in ran}
    position = max([q.position for q in queued], default=0)
    added = []
    for item in items:
        if len(queued) + len(added) >= QUEUE_MAX:
            break
        key = (item["subject"].lower(), item["angle"].lower())
        if key in known:
            continue
        known.add(key)
        position += 1
        topic = AutopilotTopic(
            id=uuid.uuid4(),
            user_id=user_id,
            position=position,
            category=item["category"],
            subject=item["subject"],
            angle=item["angle"],
        )
        db.session.add(topic)
        added.append(topic)
    return added


def topic_json(topic: AutopilotTopic) -> dict:
    out = {
        "id": str(topic.id),
        "category": topic.category,
        "subject": topic.subject,
        "angle": topic.angle,
        "status": topic.status,
        "projectId": str(topic.project_id) if topic.project_id else None,
        "error": topic.error,
        "runOn": topic.run_on.isoformat() if topic.run_on else None,
        "video": None,
        "url": None,
        "title": None,
        "stats": None,
    }
    if topic.project_id and topic.status in ("awaiting_approval", "publishing", "published", "skipped"):
        project = db.session.get(Project, topic.project_id)
        if project is not None:
            out["title"] = project.post_title or project.title
            render = _video(project.id) if topic.status == "awaiting_approval" else None
            if render is not None:
                out["video"] = renders.render_json(render, project)["video"]
            if topic.status == "published":
                post = db.session.execute(
                    select(Post)
                    .where(Post.project_id == project.id, Post.state == "published")
                    .order_by(Post.created_at.desc())
                    .limit(1)
                ).scalar_one_or_none()
                out["url"] = post.permalink if post else None
                out["stats"] = stats.stats_json(db.session.get(PostStats, post.id)) if post else None
    return out


def settings_json(settings: AutopilotSettings, account=None) -> dict:
    return {
        "playlistTitle": settings.playlist_title,
        "playlist": {
            "id": settings.playlist_id,
            "url": f"https://www.youtube.com/playlist?list={settings.playlist_id}",
        }
        if settings.playlist_id
        else None,
        "playlistAllowed": playlist_allowed(account),
        "statsAllowed": stats.stats_allowed(account),
        "enabled": settings.enabled,
        "mode": settings.mode,
        "runHoursUtc": sorted(settings.run_hours_utc or DEFAULT_HOURS),
        "mix": mix_of(settings),
        "autoRefill": settings.auto_refill,
        "tone": settings.tone,
        "targetSeconds": settings.target_seconds,
        "visibility": settings.visibility,
        "lastSlotAt": _iso(settings.last_slot_at),
        **({"narrator": settings.narrator} if settings.kind == "legends" else {}),
    }
