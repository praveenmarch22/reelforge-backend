"""The daily autopilot's API (docs/AUTOPILOT.md, group L)."""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from flask import Blueprint, jsonify
from pydantic import Field
from sqlalchemy import select

from .. import autopilot, jobs, projects
from ..auth import current_user, require_user
from ..errors import ApiError
from ..extensions import db
from ..models import AutopilotTopic, YoutubeAccount
from ..project_schemas import _line, _text
from ..schemas import Body, read_body
from ..script_rules import TONES

bp = Blueprint("autopilot", __name__, url_prefix="/autopilot")

Category = Literal["football", "f1", "cricket"]


def _account(user_id):
    return db.session.query(YoutubeAccount).filter_by(user_id=user_id).one_or_none()


def _state() -> dict:
    user = current_user()
    settings = autopilot.settings_for(user.id)
    mine = select(AutopilotTopic).where(AutopilotTopic.user_id == user.id, AutopilotTopic.kind == "legends")
    queue = db.session.execute(
        mine.where(AutopilotTopic.status == "queued").order_by(
            AutopilotTopic.position, AutopilotTopic.created_at
        )
    ).scalars()
    # The newest runs only; each needs its Reel's details (QAP-009).
    runs = db.session.execute(
        mine.where(AutopilotTopic.status != "queued")
        .order_by(AutopilotTopic.run_on.desc().nulls_last(), AutopilotTopic.updated_at.desc())
        .limit(autopilot.RUNS_SHOWN)
    ).scalars()
    state = {
        "settings": autopilot.settings_json(settings, _account(user.id)),
        "queue": [autopilot.topic_json(t) for t in queue],
        "runs": [autopilot.topic_json(t) for t in runs],
    }
    db.session.commit()  # the settings row is created on first use
    return state


@bp.get("")
@require_user()
def get_autopilot():
    """L1. Settings, the queue and the recent runs."""
    return jsonify(_state())


Hour = Annotated[int, Field(strict=True, ge=0, le=23)]
Share = Annotated[int, Field(strict=True, ge=0, le=100)]


class SettingsBody(Body):
    enabled: bool | None = None
    mode: Literal["approve", "auto"] | None = None
    run_hours_utc: Annotated[list[Hour], Field(min_length=1, max_length=autopilot.HOURS_MAX)] | None = None
    mix: dict[Category, Share] | None = None
    auto_refill: bool | None = None
    tone: Literal[TONES] | None = None  # type: ignore[valid-type]
    target_seconds: Literal[15, 30, 60, 90] | None = None
    visibility: Literal["private", "unlisted", "public"] | None = None
    playlist_title: Annotated[str, _line(60)] | None = None
    narrator: Annotated[str, _text(autopilot.NARRATOR_MAX)] | None = None


def _update(kind: str, body: Body) -> None:
    """L2 and L10: the same rules for both kinds (a field the body hasn't got is left alone).
    Caller commits."""

    def sent(field: str):
        return getattr(body, field, None)

    user = current_user()
    settings = autopilot.settings_for(user.id, kind, lock=True)
    if sent("enabled"):
        account = _account(user.id)
        if account is None or account.status != "connected":
            raise ApiError(
                409, "not_connected", "Connect your YouTube channel before turning the autopilot on."
            )
    hours, mix = sent("run_hours_utc"), sent("mix")
    if hours is not None and len(set(hours)) != len(hours):
        raise ApiError(
            400,
            "validation_error",
            "Each daily time can be used once.",
            {"fields": {"runHoursUtc": "Choose different times."}},
        )
    if mix is not None and (set(mix) != set(autopilot.CATEGORIES) or sum(mix.values()) != 100):
        raise ApiError(
            400,
            "validation_error",
            "The sport mix must add up to 100.",
            {"fields": {"mix": "Give football, f1 and cricket a share each, adding up to 100."}},
        )
    for field in ("enabled", "mode", "auto_refill", "tone", "target_seconds", "visibility", "narrator"):
        value = sent(field)
        if value is not None:
            setattr(settings, field, value)
    title = sent("playlist_title")
    if title is not None and title.strip() != settings.playlist_title:
        settings.playlist_title = title.strip()
        settings.playlist_id = None  # a new name is a new playlist, made at the next publish
    if hours is not None and sorted(hours) != sorted(settings.run_hours_utc):
        settings.run_hours_utc = sorted(hours)
        # A time added or moved to an hour that has already passed today doesn't run today: the
        # schedule starts at the next time still to come (AP-12, QAS-002).
        passed = autopilot.slot_for(settings.run_hours_utc, autopilot.utc_now())
        if passed is not None and (settings.last_slot_at is None or settings.last_slot_at < passed):
            settings.last_slot_at = passed
    if mix is not None:
        settings.mix = dict(mix)


@bp.patch("")
@require_user(verified=True)
def update_autopilot():
    """L2. Turning it on needs a connected YouTube channel."""
    _update("legends", read_body(SettingsBody))
    db.session.commit()
    return jsonify(_state())


@bp.post("/topics/suggest")
@require_user(verified=True)
def suggest_topics():
    """L3. The language model proposes a week of topics in the creator's mix (a job, free)."""
    job = autopilot.suggest(current_user())
    db.session.commit()
    answer = jsonify(job=jobs.job_json(job, False))
    jobs.dispatch([job])
    return answer, 202


class TopicBody(Body):
    category: Category
    subject: Annotated[str, _line(80, required=True)]
    angle: Annotated[str, _line(160, required=True)]


@bp.post("/topics")
@require_user(verified=True)
def add_topic():
    """L4. One topic, added by hand."""
    body = read_body(TopicBody)
    added = autopilot.add_topics(current_user().id, [body.model_dump()])
    if not added:
        raise ApiError(409, "not_added", "That topic is already in the queue, or the queue is full.")
    db.session.commit()
    return jsonify(_state()), 201


def _topic(topic_id: str, *, lock: bool = True) -> AutopilotTopic:
    try:
        wanted = uuid.UUID(topic_id)
    except (ValueError, TypeError):
        raise ApiError(404, "not_found", "We couldn't find that.") from None
    query = select(AutopilotTopic).where(
        AutopilotTopic.id == wanted, AutopilotTopic.user_id == current_user().id
    )
    topic = db.session.execute(query.with_for_update() if lock else query).scalar_one_or_none()
    if topic is None:
        raise ApiError(404, "not_found", "We couldn't find that.")
    return topic


@bp.delete("/topics/<topic_id>")
@require_user()
def delete_topic(topic_id: str):
    """L5. Removes a topic from the queue or a run from the list. For a run under way this is
    the stop: the autopilot takes it no further, and the Reel stays in the library as it is."""
    topic = _topic(topic_id)
    db.session.delete(topic)
    db.session.commit()
    return "", 204


@bp.post("/topics/<topic_id>/approve")
@require_user(verified=True)
def approve(topic_id: str):
    """L6. Publishes a Reel that is waiting. If the Reel was edited since its video was made,
    the autopilot renders it again and it waits here once more (`409 render_outdated`)."""
    seen = _topic(topic_id, lock=False)
    if seen.status != "awaiting_approval" or seen.project_id is None:
        raise ApiError(409, "not_waiting", "This Reel isn't waiting to be published.")
    # The project first, then the topic: the same order as the autopilot's own steps.
    project = projects.get_project(current_user().id, str(seen.project_id), lock=True)
    topic = _topic(topic_id)
    if topic.status != "awaiting_approval":
        raise ApiError(409, "not_waiting", "This Reel isn't waiting to be published.")
    if project.status == "posted":
        topic.status, topic.error = "published", None  # published by hand meanwhile
        db.session.commit()
        autopilot.add_to_playlist(topic.id)  # QAQ-009
        return jsonify(_state()), 200
    try:
        autopilot.publish(topic, project)
    except ApiError as e:
        if e.code != "render_outdated":
            raise
        db.session.rollback()
        topic = _topic(topic_id)
        topic.status, topic.error = "running", None
        db.session.commit()
        raise ApiError(
            409,
            "render_outdated",
            "You edited the Reel after this video was made. A new one is being made and will wait here.",
        ) from None
    return jsonify(_state()), 202


@bp.post("/topics/<topic_id>/skip")
@require_user()
def skip(topic_id: str):
    """L7. Doesn't publish it; the Reel stays in the library."""
    topic = _topic(topic_id)
    if topic.status != "awaiting_approval":
        raise ApiError(409, "not_waiting", "This Reel isn't waiting to be published.")
    topic.status, topic.error = "skipped", None
    db.session.commit()
    return jsonify(_state())


@bp.post("/run")
@require_user(verified=True)
def run_now():
    """L8. Starts the next topic now. One run at a time."""
    user = current_user()
    waiting = db.session.execute(
        select(AutopilotTopic.id)
        .where(AutopilotTopic.user_id == user.id, AutopilotTopic.status == "queued")
        .limit(1)
    ).first()
    if waiting is None:
        raise ApiError(409, "queue_empty", "The queue is empty. Add or suggest topics first.")
    topic = autopilot.start_next(user)
    if topic is None:
        raise ApiError(409, "not_started", "A Reel is already being made. Wait for it to finish.")
    if topic.status == "failed":
        raise ApiError(409, "not_started", topic.error or "It couldn't start.")
    return jsonify(_state()), 202


# ---------------------------------------------------------------- the quiz autopilot (L9 to L11)


def _quiz_state() -> dict:
    user = current_user()
    settings = autopilot.settings_for(user.id, "quiz")
    runs = db.session.execute(
        select(AutopilotTopic)
        .where(AutopilotTopic.user_id == user.id, AutopilotTopic.kind == "quiz")
        .order_by(AutopilotTopic.run_on.desc().nulls_last(), AutopilotTopic.updated_at.desc())
        .limit(autopilot.RUNS_SHOWN)
    ).scalars()
    state = {
        "settings": autopilot.settings_json(settings, _account(user.id)),
        "runs": [autopilot.topic_json(t) for t in runs],
    }
    db.session.commit()  # the settings row is created on first use
    return state


class QuizSettingsBody(Body):
    enabled: bool | None = None
    mode: Literal["approve", "auto"] | None = None
    run_hours_utc: Annotated[list[Hour], Field(min_length=1, max_length=autopilot.HOURS_MAX)] | None = None
    mix: dict[Category, Share] | None = None
    visibility: Literal["private", "unlisted", "public"] | None = None
    playlist_title: Annotated[str, _line(60)] | None = None


@bp.get("/quiz")
@require_user()
def get_quiz():
    """L9. The quiz settings and recent runs."""
    return jsonify(_quiz_state())


@bp.patch("/quiz")
@require_user(verified=True)
def update_quiz():
    """L10. The same rules as L2."""
    _update("quiz", read_body(QuizSettingsBody))
    db.session.commit()
    return jsonify(_quiz_state())


@bp.post("/quiz/run")
@require_user(verified=True)
def run_quiz():
    """L11. Makes a quiz now. One at a time."""
    topic = autopilot.start_quiz(current_user())
    if topic is None:
        raise ApiError(409, "not_started", "A quiz is already being made, or no sport has a share.")
    if topic.status == "failed":
        raise ApiError(409, "not_started", topic.error or "It couldn't start.")
    return jsonify(_quiz_state()), 202
