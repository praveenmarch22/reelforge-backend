"""The quiz autopilot's Reels (docs/AUTOPILOT_QUIZ.md): three checked questions made into eight
scenes, and the quiz layout the timeline gives the renderer.

The layout is kept in the project's settings (`settings.quiz`). It describes the scenes by
position; if the creator adds, removes or reorders scenes, it no longer matches and the Reel is
drawn as an ordinary one (Q-5).
"""

from __future__ import annotations

import uuid

from sqlalchemy import select

from .extensions import db
from .jobs import cancel_active
from .models import AutopilotTopic, Project, Scene
from .projects import detach_jobs, release_assets

COUNTDOWN_SECONDS = 5
# The longest a quiz may be estimated at: room under the render limit (90 s) for slower voices.
QUIZ_SECONDS_MAX = 80
LETTERS = "ABC"
SPORT_NAMES = {"football": "football", "f1": "Formula 1", "cricket": "cricket"}
# Backgrounds by the scene's part, so the Short doesn't show one clip throughout.
STOCK_QUERIES = {
    "football": {
        "intro": "football stadium lights",
        "question": "football stadium crowd",
        "answer": "football fans celebrating",
        "outro": "football on grass",
    },
    "f1": {
        "intro": "race track night",
        "question": "race cars on track",
        "answer": "racing car finish line",
        "outro": "race track aerial",
    },
    "cricket": {
        "intro": "cricket stadium lights",
        "question": "cricket stadium crowd",
        "answer": "cricket fans celebrating",
        "outro": "cricket ball on grass",
    },
}
NUMBER_WORDS = ("one", "two", "three", "four", "five", "six")


def sport_name(sport: str) -> str:
    return SPORT_NAMES.get(sport, sport)


def sport_title(sport: str) -> str:
    """ "Football", "Formula 1": the name at the start of a title."""
    name = sport_name(sport)
    return name[:1].upper() + name[1:]


def intro_line(sport: str, total: int) -> str:
    return (
        f"{NUMBER_WORDS[total - 1].capitalize()} {sport_name(sport)} legends questions, "
        f"{NUMBER_WORDS[COUNTDOWN_SECONDS - 1]} seconds each. Let's go!"
    )


OUTRO_LINE = "How many did you get? Comment your score, and follow for the next quiz."


def question_line(index: int, q: dict) -> str:
    o = q["options"]
    return f"Question {NUMBER_WORDS[index]}. {q['question']} Is it A, {o[0]}; B, {o[1]}; or C, {o[2]}?"


def answer_line(q: dict) -> str:
    right = q["answer"]
    return f"It's {LETTERS[right]}, {q['options'][right]}! {q['fact']}".strip()


def post_title(sport: str, questions: list[dict]) -> str:
    """The YouTube title: the first question, so each quiz's title is its own (the same title
    every day looked like repeated content). It asks; it never gives an answer."""
    tail = f" | {sport_title(sport)} quiz"
    first = (questions[0]["question"] if questions else "").strip()
    if not first:
        return f"{sport_title(sport)} legends quiz"
    room = 100 - len(tail)
    if len(first) > room:
        first = first[: room - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"
    return first + tail


def estimated_length(sport: str, questions: list[dict]) -> float:
    """About how long the quiz runs: every line read aloud, each countdown, and a little room
    between scenes (QAQ-001)."""
    from .script_rules import estimated_seconds

    lines = [intro_line(sport, len(questions)), OUTRO_LINE]
    for index, q in enumerate(questions):
        lines += [question_line(index, q), answer_line(q)]
    return sum(estimated_seconds(line) + 0.4 for line in lines) + COUNTDOWN_SECONDS * len(questions)


def _scene(position: int, narration: str, mood: str, sport: str, part: str) -> Scene:
    query = STOCK_QUERIES.get(sport, {}).get(part, "stadium crowd")
    return Scene(
        id=uuid.uuid4(),
        position=position,
        narration=narration,
        on_screen_text="",
        visual_prompt=f"{query}, wide shot, no people in focus",
        stock_query=query,
        mood=mood,
        visual_source="stock",
    )


def fill_project(project: Project, sport: str, questions: list[dict]) -> None:
    """Replaces the project's scenes with the quiz (the project is locked). Caller commits."""
    old = list(project.scenes)
    if old:
        cancel_active(scene_ids=[s.id for s in old])
        detach_jobs([s.id for s in old])
        asset_ids = [a for s in old for a in (s.voice_asset_id, s.visual_asset_id, s.keyframe_asset_id)]
        for scene in old:
            db.session.delete(scene)
        db.session.flush()
        release_assets(asset_ids)

    scenes = [_scene(1, intro_line(sport, len(questions)), "excited", sport, "intro")]
    layout: list[dict] = [{"kind": "intro"}]
    for index, q in enumerate(questions):
        scenes.append(_scene(len(scenes) + 1, question_line(index, q), "tense", sport, "question"))
        layout.append({"kind": "question", "question": index})
        scenes.append(_scene(len(scenes) + 1, answer_line(q), "triumphant", sport, "answer"))
        layout.append({"kind": "answer", "question": index})
    scenes.append(_scene(len(scenes) + 1, OUTRO_LINE, "joyful", sport, "outro"))
    layout.append({"kind": "outro"})
    # Each part names its scene, so a reordered, removed or replaced scene ends the quiz layout (Q-5).
    for part, scene in zip(layout, scenes, strict=True):
        part["sceneId"] = str(scene.id)

    for scene in scenes:
        scene.project_id = project.id
        db.session.add(scene)
    project.settings = {
        **(project.settings or {}),
        "showCaptions": False,
        "quiz": {"sport": sport, "questions": questions, "layout": layout},
    }
    if project.title in ("Untitled Reel", ""):
        project.title = f"{sport_title(sport)} legends quiz"
    # The post text is fixed: a caption written from the narration could give the answers away.
    project.post_title = post_title(sport, questions)
    project.post_caption = (
        f"{len(questions)} {sport_name(sport)} legends questions, {COUNTDOWN_SECONDS} seconds each. "
        "Comment your score and follow for the next quiz."
    )
    project.hashtags = ["shorts", "quiz", sport_name(sport).replace(" ", "").lower()]
    project.music_mood = "excited"
    project.status = "draft"
    topic = db.session.execute(
        select(AutopilotTopic).where(AutopilotTopic.project_id == project.id).with_for_update()
    ).scalar_one_or_none()
    if topic is not None and questions:
        topic.angle = questions[0]["question"][:160]
    db.session.flush()
    db.session.expire(project, ["scenes"])


def layout_for(project: Project, scene_ids: list[str]) -> list[dict] | None:
    """Each scene's part of the quiz card, or None when the Reel isn't a quiz or its scenes (in
    order) are no longer the quiz's own (Q-5)."""
    quiz = (project.settings or {}).get("quiz")
    if not isinstance(quiz, dict):
        return None
    layout, questions = quiz.get("layout"), quiz.get("questions")
    if not isinstance(layout, list) or not isinstance(questions, list):
        return None
    if [p.get("sceneId") if isinstance(p, dict) else None for p in layout] != scene_ids:
        return None
    name = sport_name(str(quiz.get("sport", "")))
    title = f"{name.upper()} LEGENDS QUIZ"
    parts = []
    for part in layout:
        kind = part.get("kind") if isinstance(part, dict) else None
        if kind in ("intro", "outro"):
            parts.append(
                {"kind": kind, "title": title, "total": len(questions), "secondsEach": COUNTDOWN_SECONDS}
            )
            continue
        index = part.get("question")
        if (
            kind not in ("question", "answer")
            or not isinstance(index, int)
            or not 0 <= index < len(questions)
        ):
            return None
        q = questions[index]
        parts.append(
            {
                "kind": kind,
                "title": title,
                "number": index + 1,
                "total": len(questions),
                "question": q["question"],
                "options": q["options"],
                "answer": q["answer"],
                "fact": q.get("fact", ""),
                "countdownSeconds": COUNTDOWN_SECONDS if kind == "question" else 0,
            }
        )
    return parts


def recent_questions(user_id, limit_runs: int = 100) -> list[str]:
    """The questions of the creator's last quiz runs, for "don't repeat" (Q-6)."""
    rows = db.session.execute(
        select(Project.settings)
        .join(AutopilotTopic, AutopilotTopic.project_id == Project.id)
        .where(AutopilotTopic.user_id == user_id, AutopilotTopic.kind == "quiz")
        .order_by(AutopilotTopic.created_at.desc())
        .limit(limit_runs)
    ).scalars()
    out = []
    for settings in rows:
        quiz = (settings or {}).get("quiz") or {}
        out += [q.get("question", "") for q in quiz.get("questions", []) if isinstance(q, dict)]
    return [q for q in out if q][:300]
