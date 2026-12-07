"""More tests of the quiz autopilot (docs/AUTOPILOT_QUIZ.md, docs/qa/QA_REPORT_AUTOPILOT_QUIZ.md
QAQ-010): the gaps left by `test_autopilot_quiz.py`.

- the quiz's daily times (AP-6, AP-11, AP-12 for the quiz kind, Q-2), and a refused start;
- L5 (remove, stop), L6 (approve) and L7 (skip) on quiz runs;
- L9/L10 field rules, as L2's;
- Q-3 and Q-4 for the quiz kind's playlist;
- Q-5 when a scene is replaced or copied, and a quiz at the length limit renders (QAQ-001);
- migration 0005 undone and applied again with quiz rows present.

Everything runs with the offline mocks, driven as in `test_autopilot_full.py`.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from sqlalchemy.exc import IntegrityError

from reelforge_api import jobs, quiz
from reelforge_api.providers.llm import MockLLM
from reelforge_api.providers.publish import MockYouTube
from reelforge_api.renders import MockRenderService
from reelforge_api.script_rules import JOB_COSTS, MAX_SECONDS

from .projects_support import balance, creator, get_project, run_jobs, set_balance
from .support import assert_error, assert_invalid
from .test_autopilot_full import (
    SENNA,
    TOPIC,
    add,
    at,
    drive_to,
    finish,
    fresh,  # noqa: F401 - autouse fixture
    it_is,
    run_now,
    slot,
    start_due,
    state,
    the_hourly_limit_is_reached_after,
    tick,
)
from .test_generate_and_timeline import timeline
from .test_publishing import connect
from .voice_support import no_real_voice_services  # noqa: F401 - autouse fixture

QUIZ_COST = JOB_COSTS["quiz"]


@pytest.fixture(autouse=True)
def no_playlists():
    MockYouTube.playlists.clear()
    MockYouTube.playlist_fail_with = None
    yield
    MockYouTube.playlists.clear()
    MockYouTube.playlist_fail_with = None


# ---------------------------------------------------------------- helpers


def quiz_state(browser) -> dict:
    res = browser.get("/autopilot/quiz")
    assert res.status_code == 200, res.get_data(as_text=True)
    return res.get_json()


def run_quiz(browser) -> dict:
    """L11 that must succeed; returns the new run."""
    res = browser.post("/autopilot/quiz/run")
    assert res.status_code == 202, res.get_data(as_text=True)
    return next(r for r in res.get_json()["runs"] if r["status"] == "running")


def quiz_run(browser, run_id: str) -> dict:
    return next(r for r in quiz_state(browser)["runs"] if r["id"] == run_id)


def quiz_creator(app, **settings):
    """A connected creator with the quiz autopilot on (and these settings)."""
    me = creator(app)
    connect(me.browser)
    res = me.browser.patch("/autopilot/quiz", {"enabled": True, **settings})
    assert res.status_code == 200, res.get_data(as_text=True)
    return me


def quiz_last_slot(browser) -> datetime | None:
    value = quiz_state(browser)["settings"]["lastSlotAt"]
    return None if value is None else datetime.fromisoformat(value).astimezone(UTC)


def end_the_quiz(database) -> None:
    """The quiz being made is finished and published (the steps in between have their own tests)."""
    database.run(
        "UPDATE autopilot_topics SET status = 'published' WHERE status = 'running' AND kind = 'quiz'"
    )


def quiz_projects(database, user_id: str) -> int:
    return database.value(
        "SELECT count(*) FROM autopilot_topics "
        "WHERE user_id = :u AND kind = 'quiz' AND project_id IS NOT NULL",
        u=user_id,
    )


def waiting_quiz(app, me) -> dict:
    run = run_quiz(me.browser)
    finish(app)
    waiting = quiz_run(me.browser, run["id"])
    assert waiting["status"] == "awaiting_approval", waiting
    return waiting


def published_quiz(app, me) -> dict:
    """A quiz made and published in automatic mode."""
    res = me.browser.patch("/autopilot/quiz", {"mode": "auto"})
    assert res.status_code == 200
    run = run_quiz(me.browser)
    finish(app)
    return quiz_run(me.browser, run["id"])


# ---------------------------------------------------------------- the quiz's daily times (AP-6, AP-11, Q-2)


def test_a_quiz_still_being_made_at_its_next_time_leaves_that_slot_open(app, database):
    """AP-11 for the quiz: one quiz at a time; the later slot waits and runs once, later."""
    me = quiz_creator(app, runHoursUtc=[9, 14])
    assert start_due(app, at(9)) == 1
    for busy in (at(14), at(14, 30), at(15)):
        assert start_due(app, busy) == 0
        assert quiz_last_slot(me.browser) == slot(9)  # the 14:00 slot stays open
    assert quiz_projects(database, me.id) == 1
    end_the_quiz(database)
    assert start_due(app, at(16)) == 1  # the first hourly check after the earlier quiz ended
    assert quiz_last_slot(me.browser) == slot(14)
    end_the_quiz(database)
    assert start_due(app, at(17)) == 0  # the 14:00 slot isn't made twice
    assert len(quiz_state(me.browser)["runs"]) == 2


def test_a_quiz_started_by_hand_makes_the_quiz_slot_wait_too(app, database):
    me = quiz_creator(app)
    run_quiz(me.browser)
    assert start_due(app, at(14)) == 0
    assert quiz_last_slot(me.browser) is None and quiz_projects(database, me.id) == 1
    end_the_quiz(database)
    assert start_due(app, at(15)) == 1
    assert quiz_last_slot(me.browser) == slot(14)


def test_a_quiz_slot_still_waiting_at_midnight_is_dropped(app, database):
    quiz_creator(app, runHoursUtc=[22, 23])
    assert start_due(app, at(22)) == 1
    assert start_due(app, at(23)) == 0  # still being made
    end_the_quiz(database)
    assert start_due(app, at(0, day=2)) == 0
    assert start_due(app, at(22, day=2)) == 1


def test_a_quiz_waiting_for_approval_does_not_hold_up_the_next_quiz(app):
    me = quiz_creator(app, runHoursUtc=[9, 14])
    assert start_due(app, at(9)) == 1
    finish(app)
    assert [r["status"] for r in quiz_state(me.browser)["runs"]] == ["awaiting_approval"]
    assert start_due(app, at(14)) == 1
    assert sorted(r["status"] for r in quiz_state(me.browser)["runs"]) == ["awaiting_approval", "running"]


def test_q2_a_legends_reel_being_made_does_not_hold_up_the_quiz(app, database):
    """Q-2: each kind has its own "one at a time"; both start in the same hourly check."""
    me = quiz_creator(app)
    res = me.browser.patch("/autopilot", {"enabled": True, "runHoursUtc": [14], "autoRefill": False})
    assert res.status_code == 200
    add(me.browser, TOPIC)
    add(me.browser, SENNA)
    run_now(me.browser)  # a legends Reel is already being made by hand
    assert start_due(app, at(14)) == 1  # the quiz; the legends slot waits for its own run
    assert [r["status"] for r in quiz_state(me.browser)["runs"]] == ["running"]
    assert [r["subject"] for r in state(me.browser)["queue"]] == ["Ayrton Senna"]
    # And the other way round: a quiz being made never holds up the legends Reel.
    database.run(
        "UPDATE autopilot_topics SET status = 'published' WHERE kind = 'legends' AND status = 'running'"
    )
    assert start_due(app, at(15)) == 1
    assert [r["status"] for r in quiz_state(me.browser)["runs"]] == ["running"]


def test_the_quiz_and_legends_runs_are_listed_apart(app):
    me = creator(app)
    add(me.browser, TOPIC)
    legends = run_now(me.browser)
    made = run_quiz(me.browser)
    assert [r["id"] for r in quiz_state(me.browser)["runs"]] == [made["id"]]
    assert [r["id"] for r in state(me.browser)["runs"]] == [legends["id"]]


def test_a_quiz_time_added_after_its_hour_has_passed_does_not_run_today(app):
    """AP-12 through L10."""
    me = quiz_creator(app)
    it_is(at(16, 10))
    assert me.browser.patch("/autopilot/quiz", {"runHoursUtc": [14, 20]}).status_code == 200
    assert quiz_last_slot(me.browser) == slot(14)
    assert start_due(app, at(16, 30)) == 0
    assert start_due(app, at(20)) == 1


def test_an_account_disabled_after_turning_the_quiz_on_gets_no_quiz(app, database):
    me = quiz_creator(app)
    database.run("UPDATE users SET disabled_at = now() WHERE id = :u", u=me.id)
    assert start_due(app, at(14)) == 0
    assert database.value("SELECT count(*) FROM autopilot_topics WHERE user_id = :u", u=me.id) == 0


# ---------------------------------------------------------------- a refused start


def test_a_scheduled_quiz_refused_for_credits_is_shown_failed_and_its_slot_handled(app, database):
    me = quiz_creator(app, runHoursUtc=[14, 20])
    set_balance(database, me.id, 0)
    assert start_due(app, at(14)) == 0
    found = quiz_state(me.browser)
    [failed] = found["runs"]
    assert failed["status"] == "failed" and failed["subject"] == "Football quiz"
    assert failed["error"] == f"This needs {QUIZ_COST} credits; you have 0."
    assert failed["runOn"] == "2026-12-01" and failed["projectId"] is None
    assert found["settings"]["enabled"] is True and quiz_last_slot(me.browser) == slot(14)
    # Nothing of the refused start is left behind: no project, no job, nothing charged.
    assert database.value("SELECT count(*) FROM projects WHERE user_id = :u", u=me.id) == 0
    assert database.value("SELECT count(*) FROM jobs WHERE user_id = :u", u=me.id) == 0
    assert balance(me.browser) == 0
    # Not tried again every hour.
    for later in (at(15), at(19)):
        assert start_due(app, later) == 0
    assert len(quiz_state(me.browser)["runs"]) == 1
    # With credits again, the next time runs.
    set_balance(database, me.id, 50)
    assert start_due(app, at(20)) == 1
    assert [r["status"] for r in quiz_state(me.browser)["runs"]] == ["running", "failed"]


def test_a_scheduled_quiz_refused_by_the_hourly_limit_is_shown_failed_and_its_slot_handled(
    app, database, monkeypatch
):
    me = quiz_creator(app)
    limit = the_hourly_limit_is_reached_after(monkeypatch, 0)
    before = balance(me.browser)
    assert start_due(app, at(14)) == 0
    [failed] = quiz_state(me.browser)["runs"]
    assert failed["status"] == "failed" and "Too many attempts" in failed["error"]
    assert quiz_last_slot(me.browser) == slot(14)
    assert balance(me.browser) == before
    assert database.value("SELECT count(*) FROM jobs WHERE user_id = :u", u=me.id) == 0
    limit["lifted"] = True
    assert start_due(app, at(15)) == 0  # the slot was handled
    assert start_due(app, at(14, day=2)) == 1


def test_l11_refused_for_credits_says_why_lists_the_failed_run_and_uses_no_slot(app, database):
    me = quiz_creator(app)
    set_balance(database, me.id, 0)
    error = assert_error(me.browser.post("/autopilot/quiz/run"), 409, "not_started")
    assert error["message"] == f"This needs {QUIZ_COST} credits; you have 0."
    [failed] = quiz_state(me.browser)["runs"]
    assert failed["status"] == "failed" and failed["error"] == error["message"]
    assert quiz_last_slot(me.browser) is None  # a run started by hand is no slot
    set_balance(database, me.id, 50)
    assert start_due(app, at(14)) == 1  # the day's quiz still comes


# ---------------------------------------------------------------- L5, L6, L7 on quiz runs


def test_l5_stopping_a_quiz_while_its_questions_are_written(app, database):
    """The stop: the autopilot takes it no further; the Reel stays in the library."""
    me = quiz_creator(app, mode="auto")
    run = run_quiz(me.browser)
    assert me.browser.delete(f"/autopilot/topics/{run['id']}").status_code == 204
    assert quiz_state(me.browser)["runs"] == []
    run_jobs(app)  # the questions job, already queued, still finishes
    for _ in range(3):
        assert tick(app) == 0
        run_jobs(app)
    project = get_project(me.browser, run["projectId"])
    assert project["status"] == "draft" and len(project["scenes"]) == 8
    assert database.value("SELECT count(*) FROM jobs WHERE type IN ('voice', 'visual', 'render')") == 0
    # The quiz autopilot is free at once.
    assert run_quiz(me.browser)["status"] == "running"


def test_l5_stopping_a_quiz_that_is_ready_renders_and_publishes_nothing(app):
    me = quiz_creator(app, mode="auto")
    run = run_quiz(me.browser)
    drive_to(app, me.browser, run["projectId"], "ready")
    assert me.browser.delete(f"/autopilot/topics/{run['id']}").status_code == 204
    for _ in range(3):
        assert tick(app) == 0
        run_jobs(app)
    assert get_project(me.browser, run["projectId"])["status"] == "ready"
    assert MockRenderService.started == [] and MockYouTube.uploads == []
    assert MockYouTube.playlists == {}


def test_l5_removes_a_failed_quiz_from_the_list(app, monkeypatch):
    real = MockLLM._quiz

    def all_unsure(self, c):
        found = real(self, c)
        for q in found["questions"]:
            q["question"] += " [unsure]"
        return found

    monkeypatch.setattr(MockLLM, "_quiz", all_unsure)
    me = creator(app)
    run = run_quiz(me.browser)
    finish(app)
    assert quiz_run(me.browser, run["id"])["status"] == "failed"
    assert me.browser.delete(f"/autopilot/topics/{run['id']}").status_code == 204
    assert quiz_state(me.browser)["runs"] == []
    assert_error(me.browser.delete(f"/autopilot/topics/{run['id']}"), 404, "not_found")


def test_l7_skip_a_waiting_quiz_keeps_the_reel_and_publishes_nothing(app):
    me = quiz_creator(app)
    waiting = waiting_quiz(app, me)
    res = me.browser.post(f"/autopilot/topics/{waiting['id']}/skip")
    assert res.status_code == 200, res.get_data(as_text=True)
    skipped = quiz_run(me.browser, waiting["id"])
    assert skipped["status"] == "skipped" and skipped["error"] is None and skipped["url"] is None
    assert skipped["title"] == "Which football legend set record number 1? | Football quiz"
    project = get_project(me.browser, waiting["projectId"])
    assert project["status"] == "rendered" and project["latestRender"]["state"] == "succeeded"
    assert tick(app) == 0 and MockYouTube.uploads == [] and MockYouTube.playlists == {}
    # A skipped quiz doesn't hold up the next one, and can be removed from the list.
    assert run_quiz(me.browser)["status"] == "running"
    assert me.browser.delete(f"/autopilot/topics/{waiting['id']}").status_code == 204
    assert get_project(me.browser, waiting["projectId"])["status"] == "rendered"
    assert [r["status"] for r in quiz_state(me.browser)["runs"]] == ["running"]


def test_l6_and_l7_only_on_a_quiz_that_is_waiting(app):
    me = quiz_creator(app)
    run = run_quiz(me.browser)
    assert_error(me.browser.post(f"/autopilot/topics/{run['id']}/approve"), 409, "not_waiting")
    assert_error(me.browser.post(f"/autopilot/topics/{run['id']}/skip"), 409, "not_waiting")
    assert quiz_run(me.browser, run["id"])["status"] == "running"


def test_l6_publishes_the_quiz_with_its_own_visibility_and_post_text(app):
    me = quiz_creator(app, visibility="unlisted")
    me.browser.patch("/autopilot", {"visibility": "private"})  # the legends setting doesn't apply
    waiting = waiting_quiz(app, me)
    res = me.browser.post(f"/autopilot/topics/{waiting['id']}/approve")
    assert res.status_code == 202, res.get_data(as_text=True)
    finish(app)
    [upload] = MockYouTube.uploads
    assert upload["metadata"]["status"]["privacyStatus"] == "unlisted"
    assert (
        upload["metadata"]["snippet"]["title"] == "Which football legend set record number 1? | Football quiz"
    )
    assert "Legend 1" not in upload["metadata"]["snippet"]["description"]  # no answer given away
    done = quiz_run(me.browser, waiting["id"])
    assert done["status"] == "published" and done["error"] is None and done["url"]
    # Twice publishes once.
    assert_error(me.browser.post(f"/autopilot/topics/{waiting['id']}/approve"), 409, "not_waiting")
    assert len(MockYouTube.uploads) == 1


def test_l6_after_the_quiz_was_edited_it_is_made_again_and_waits(app):
    me = quiz_creator(app)
    waiting = waiting_quiz(app, me)
    project = get_project(me.browser, waiting["projectId"])
    scene = project["scenes"][-1]
    res = me.browser.patch(f"/scenes/{scene['id']}", {"narration": "How many did you get? Tell us below."})
    assert res.status_code == 200, res.get_data(as_text=True)
    assert_error(me.browser.post(f"/autopilot/topics/{waiting['id']}/approve"), 409, "render_outdated")
    assert quiz_run(me.browser, waiting["id"])["status"] == "running"
    finish(app)
    assert quiz_run(me.browser, waiting["id"])["status"] == "awaiting_approval"
    assert MockYouTube.uploads == []


@pytest.mark.parametrize("at_status", ["scripting", "ready"])
def test_a_quiz_reel_deleted_mid_run_fails_the_run(app, database, at_status):
    me = creator(app)
    run = run_quiz(me.browser)
    if at_status != "scripting":
        drive_to(app, me.browser, run["projectId"], at_status)
    assert me.browser.delete(f"/projects/{run['projectId']}").status_code == 204
    finish(app)
    failed = quiz_run(me.browser, run["id"])
    assert failed["status"] == "failed" and failed["error"] == "The Reel was deleted."
    assert database.value("SELECT count(*) FROM jobs WHERE state IN ('queued', 'running')") == 0
    assert run_quiz(me.browser)["status"] == "running"


def test_another_creator_cannot_approve_skip_or_remove_a_quiz_run(app):
    me, other = quiz_creator(app), creator(app)
    connect(other.browser)
    waiting = waiting_quiz(app, me)
    assert_error(other.browser.post(f"/autopilot/topics/{waiting['id']}/approve"), 404, "not_found")
    assert_error(other.browser.post(f"/autopilot/topics/{waiting['id']}/skip"), 404, "not_found")
    assert_error(other.browser.delete(f"/autopilot/topics/{waiting['id']}"), 404, "not_found")
    assert quiz_run(me.browser, waiting["id"])["status"] == "awaiting_approval"
    assert MockYouTube.uploads == []


# ---------------------------------------------------------------- L9, L10: the fields


GOOD = {"mode": "auto", "runHoursUtc": [3, 11], "mix": {"football": 50, "f1": 25, "cricket": 25}}
BAD_QUIZ_SETTINGS = [
    ({"runHoursUtc": [24]}, "runHoursUtc"),
    ({"runHoursUtc": [-1]}, "runHoursUtc"),
    ({"runHoursUtc": [1, 2, 3, 4, 5]}, "runHoursUtc"),
    ({"runHoursUtc": ["9"]}, "runHoursUtc"),
    ({"runHoursUtc": [9.5]}, "runHoursUtc"),
    ({"runHoursUtc": [True]}, "runHoursUtc"),
    ({"runHoursUtc": 9}, "runHoursUtc"),
    ({"runHoursUtc": [9, 9]}, "runHoursUtc"),
    ({"mix": {"football": 100, "f1": 0}}, "mix"),
    ({"mix": {"football": 99, "f1": 0, "cricket": 0}}, "mix"),
    ({"mix": {"football": 100, "f1": 0, "cricket": 0, "tennis": 0}}, "mix"),
    ({"mix": {"football": "100", "f1": 0, "cricket": 0}}, "mix"),
    ({"mix": {"football": 110, "f1": -10, "cricket": 0}}, "mix"),
    ({"mix": {"football": 0, "f1": 0, "cricket": 0}}, "mix"),
    ({"mix": "football"}, "mix"),
    ({"mode": "manual"}, "mode"),
    ({"enabled": "yes"}, "enabled"),
    ({"enabled": 1}, "enabled"),
    ({"visibility": "friends"}, "visibility"),
    ({"playlistTitle": "x" * 61}, "playlistTitle"),
    ({"playlistTitle": 5}, "playlistTitle"),
    ({"playlistTitle": "Sports\nQuiz"}, "playlistTitle"),
    # Only the legends autopilot has these.
    ({"autoRefill": False}, "autoRefill"),
    ({"tone": "storytelling"}, "tone"),
    ({"targetSeconds": 60}, "targetSeconds"),
    # Read-only.
    ({"playlist": None}, "playlist"),
    ({"playlistAllowed": True}, "playlistAllowed"),
    ({"lastSlotAt": None}, "lastSlotAt"),
    ({"somethingElse": 1}, "somethingElse"),
]


@pytest.mark.parametrize(
    ("body", "field"), BAD_QUIZ_SETTINGS, ids=[str(b)[:50] for b, _ in BAD_QUIZ_SETTINGS]
)
def test_l10_refuses_bad_settings_and_saves_nothing(app, body, field):
    me = creator(app)
    before = quiz_state(me.browser)["settings"]
    named = assert_invalid(me.browser.patch("/autopilot/quiz", {**GOOD, **body}))
    assert any(name == field or name.startswith(f"{field}.") for name in named), named
    assert quiz_state(me.browser)["settings"] == before


def test_l10_refuses_a_body_that_is_not_an_object(app):
    me = creator(app)
    assert_error(me.browser.patch("/autopilot/quiz", ["auto"]), 400, "validation_error")
    assert_error(me.browser.patch("/autopilot/quiz"), 400, "validation_error")


def test_l10_turning_it_on_without_a_channel_saves_nothing_else(app):
    me = creator(app)
    before = quiz_state(me.browser)["settings"]
    assert_error(me.browser.patch("/autopilot/quiz", {**GOOD, "enabled": True}), 409, "not_connected")
    assert quiz_state(me.browser)["settings"] == before
    # Turning it off, or changing anything else, needs no channel.
    res = me.browser.patch("/autopilot/quiz", {**GOOD, "enabled": False})
    assert res.status_code == 200, res.get_data(as_text=True)
    assert res.get_json()["settings"]["mode"] == "auto"


def test_l10_saves_each_setting_and_leaves_the_others(app):
    me = quiz_creator(app)
    before = quiz_state(me.browser)["settings"]
    for body, key, value in (
        ({"mode": "auto"}, "mode", "auto"),
        ({"visibility": "private"}, "visibility", "private"),
        ({"runHoursUtc": [23, 0, 12, 6]}, "runHoursUtc", [0, 6, 12, 23]),
        ({"mix": {"football": 0, "f1": 0, "cricket": 100}}, "mix", {"football": 0, "f1": 0, "cricket": 100}),
        ({"playlistTitle": "Q" * 60}, "playlistTitle", "Q" * 60),
        ({"playlistTitle": "   "}, "playlistTitle", ""),
        ({"enabled": False}, "enabled", False),
    ):
        res = me.browser.patch("/autopilot/quiz", body)
        assert res.status_code == 200, (body, res.get_data(as_text=True))
        settings = res.get_json()["settings"]
        assert settings[key] == value, body
        before[key] = value
        assert {k: v for k, v in settings.items() if k != "lastSlotAt"} == {
            k: v for k, v in before.items() if k != "lastSlotAt"
        }
    # The legends autopilot is untouched by all of it.
    legends = state(me.browser)["settings"]
    assert legends["mode"] == "approve" and legends["runHoursUtc"] == [17]
    assert legends["visibility"] == "public" and legends["playlistTitle"] == "Sports Legends"


def test_the_quiz_endpoints_follow_the_verified_email_and_csrf_rules(app):
    me = creator(app, verified=False)
    assert me.browser.get("/autopilot/quiz").status_code == 200
    assert_error(me.browser.patch("/autopilot/quiz", {"mode": "auto"}), 403, "email_not_verified")
    assert_error(me.browser.post("/autopilot/quiz/run"), 403, "email_not_verified")
    other = creator(app)
    res = other.browser.call("PATCH", "/autopilot/quiz", {"mode": "auto"}, csrf=None)
    assert_error(res, 403, "csrf_failed")
    assert_error(other.browser.call("POST", "/autopilot/quiz/run", None, csrf=None), 403, "csrf_failed")
    found = quiz_state(other.browser)
    assert found["runs"] == [] and found["settings"]["mode"] == "approve"


def test_l9_shows_at_most_30_quiz_runs_newest_first(app, database):
    me = creator(app)
    quiz_state(me.browser)
    for n in range(32):
        database.run(
            "INSERT INTO autopilot_topics "
            "(user_id, kind, position, category, subject, angle, status, run_on) "
            "VALUES (:u, 'quiz', :n, 'football', 'Football quiz', :a, 'published', "
            "DATE '2026-10-01' + CAST(:n AS integer))",
            u=me.id,
            n=n + 1,
            a=f"Question {n}",
        )
    runs = quiz_state(me.browser)["runs"]
    assert len(runs) == 30
    assert runs[0]["angle"] == "Question 31" and runs[-1]["angle"] == "Question 2"
    assert state(me.browser)["runs"] == []


# ---------------------------------------------------------------- Q-3, Q-4 for the quiz's playlist


def test_q4_a_quiz_playlist_that_fails_is_noted_and_the_next_quiz_is_added(app):
    me = quiz_creator(app)
    MockYouTube.playlist_fail_with = "quota_exceeded"
    first = published_quiz(app, me)
    assert first["status"] == "published" and first["url"]
    assert first["error"].startswith("Not added to the playlist: ")
    assert quiz_state(me.browser)["settings"]["playlist"] is None
    second = published_quiz(app, me)
    assert second["status"] == "published" and second["error"] is None
    playlist = quiz_state(me.browser)["settings"]["playlist"]["id"]
    assert len(MockYouTube.playlists[playlist]) == 1


def test_q4_a_deleted_quiz_playlist_is_made_again_and_the_legends_one_is_left_alone(app):
    me = quiz_creator(app)
    me.browser.patch("/autopilot", {"mode": "auto"})
    add(me.browser, TOPIC)
    run_now(me.browser)
    finish(app)
    legends = state(me.browser)["settings"]["playlist"]["id"]
    published_quiz(app, me)
    first = quiz_state(me.browser)["settings"]["playlist"]["id"]
    assert first != legends
    del MockYouTube.playlists[first]  # deleted on YouTube
    again = published_quiz(app, me)
    assert again["status"] == "published" and again["error"] is None
    made = quiz_state(me.browser)["settings"]["playlist"]["id"]
    assert made in MockYouTube.playlists and len(MockYouTube.playlists[made]) == 1
    assert state(me.browser)["settings"]["playlist"]["id"] == legends
    assert len(MockYouTube.playlists[legends]) == 1


def test_renaming_the_quiz_playlist_leaves_the_legends_playlist(app):
    me = quiz_creator(app)
    me.browser.patch("/autopilot", {"mode": "auto"})
    add(me.browser, TOPIC)
    run_now(me.browser)
    finish(app)
    published_quiz(app, me)
    legends = state(me.browser)["settings"]["playlist"]
    assert quiz_state(me.browser)["settings"]["playlist"] is not None
    renamed = me.browser.patch("/autopilot/quiz", {"playlistTitle": "Quiz Time"}).get_json()["settings"]
    assert renamed["playlist"] is None and renamed["playlistTitle"] == "Quiz Time"
    assert state(me.browser)["settings"]["playlist"] == legends


def test_q3_a_quiz_published_without_the_playlist_permission_says_to_reconnect(app, database):
    me = quiz_creator(app)
    database.run(
        "UPDATE youtube_accounts SET scopes = ARRAY['https://www.googleapis.com/auth/youtube.upload']"
    )
    assert quiz_state(me.browser)["settings"]["playlistAllowed"] is False
    done = published_quiz(app, me)
    assert done["status"] == "published"
    assert done["error"] == "Not added to the playlist: reconnect YouTube to allow playlists."
    assert MockYouTube.playlists == {}


@pytest.mark.parametrize("account", ["reconnect_required", "disconnected"])
def test_q3_approving_a_quiz_published_by_hand_with_no_working_connection(app, database, account):
    """The approve of a Reel published by hand (QAQ-009) when the connection has since expired
    or gone: the run is published and says why it isn't in the playlist."""
    me = quiz_creator(app)
    waiting = waiting_quiz(app, me)
    project_id = waiting["projectId"]
    database.run("UPDATE projects SET status = 'posted' WHERE id = :p", p=project_id)
    database.run(
        "INSERT INTO posts (project_id, render_id, platform, caption, state, media_id, title) "
        "VALUES (:p, (SELECT id FROM renders WHERE project_id = :p ORDER BY created_at DESC LIMIT 1), "
        "'youtube', '', 'published', 'vid-by-hand', 'x')",
        p=project_id,
    )
    if account == "disconnected":
        database.run("DELETE FROM youtube_accounts WHERE user_id = :u", u=me.id)
    else:
        database.run("UPDATE youtube_accounts SET status = 'reconnect_required' WHERE user_id = :u", u=me.id)
    res = me.browser.post(f"/autopilot/topics/{waiting['id']}/approve")
    assert res.status_code == 200, res.get_data(as_text=True)
    done = quiz_run(me.browser, waiting["id"])
    assert done["status"] == "published"
    assert done["error"].startswith("Not added to the playlist:") and "reconnect YouTube" in done["error"]
    assert MockYouTube.playlists == {}


# ---------------------------------------------------------------- Q-5 and the length (QAQ-001, QAQ-003)


def made_quiz(app, me) -> dict:
    run = run_quiz(me.browser)
    run_jobs(app)
    return get_project(me.browser, run["projectId"])


def has_quiz_card(browser, project_id: str) -> bool:
    return any("quiz" in s for s in timeline(browser, project_id)["timeline"]["scenes"])


def test_q5_a_scene_replaced_by_a_new_one_at_the_same_place_ends_the_layout(app):
    me = creator(app)
    project = made_quiz(app, me)
    assert has_quiz_card(me.browser, project["id"])
    third = project["scenes"][2]
    assert me.browser.delete(f"/scenes/{third['id']}").status_code in (200, 204)
    res = me.browser.post(
        f"/projects/{project['id']}/scenes", {"position": 3, "narration": third["narration"]}
    )
    assert res.status_code == 201, res.get_data(as_text=True)
    assert len(get_project(me.browser, project["id"])["scenes"]) == 8
    assert not has_quiz_card(me.browser, project["id"])


def test_q5_a_copied_scene_ends_the_layout(app):
    me = creator(app)
    project = made_quiz(app, me)
    res = me.browser.post(f"/scenes/{project['scenes'][1]['id']}/duplicate")
    assert res.status_code == 201, res.get_data(as_text=True)
    assert not has_quiz_card(me.browser, project["id"])


def test_q5_editing_a_scenes_words_keeps_the_layout(app):
    """Not a reorder, add or remove: the card stays (the design names only those three)."""
    me = creator(app)
    project = made_quiz(app, me)
    outro = project["scenes"][-1]
    assert me.browser.patch(f"/scenes/{outro['id']}", {"narration": "Comment your score!"}).status_code == 200
    assert has_quiz_card(me.browser, project["id"])


def test_q5_reordering_back_to_the_quizs_own_order_brings_the_layout_back(app):
    me = creator(app)
    project = made_quiz(app, me)
    ids = [s["id"] for s in project["scenes"]]
    path = f"/projects/{project['id']}/scenes/reorder"
    assert me.browser.post(path, {"sceneIds": [ids[0], ids[2], ids[1], *ids[3:]]}).status_code == 200
    assert not has_quiz_card(me.browser, project["id"])
    assert me.browser.post(path, {"sceneIds": ids}).status_code == 200
    assert has_quiz_card(me.browser, project["id"])


def test_qaq001_a_quiz_near_the_length_limit_renders_under_90_seconds(app, monkeypatch):
    """The longest quiz the job accepts still renders: the run reaches its approval, never
    `409 too_long` after its credits were spent."""
    real = MockLLM._quiz
    words = "in the final of that great old cup played long ago"

    def long_but_allowed(self, c):
        found = real(self, c)
        for n, q in enumerate(found["questions"]):
            # Each one a little longer than the one before, all within each field's limit.
            q["question"] = (q["question"][:-1] + " " + " ".join(words.split()[: 4 + 2 * n]) + "?")[:120]
            q["fact"] = ("It still stands today, " + words)[: 60 + 10 * n]
        return found

    monkeypatch.setattr(MockLLM, "_quiz", long_but_allowed)
    me = creator(app)
    run = run_quiz(me.browser)
    finish(app)
    done = quiz_run(me.browser, run["id"])
    assert done["status"] == "awaiting_approval", done
    project = get_project(me.browser, run["projectId"])
    questions = project["settings"]["quiz"]["questions"]
    estimate = quiz.estimated_length("football", questions)
    assert 60 < estimate <= quiz.QUIZ_SECONDS_MAX, estimate  # the test is near the limit
    found = timeline(me.browser, project["id"])["timeline"]
    assert found["durationInFrames"] <= MAX_SECONDS * found["fps"]
    assert project["latestRender"]["state"] == "succeeded"


# ---------------------------------------------------------------- migration 0005 with quiz rows


def test_migration_0005_can_be_undone_and_reapplied_with_quiz_rows(app, database):
    from flask_migrate import downgrade, upgrade

    from reelforge_api.extensions import db

    # A creator with both autopilots: a legends topic queued, a quiz published (with its
    # playlist), a quiz that failed and a quiz still being written.
    me = quiz_creator(app, runHoursUtc=[9])
    res = me.browser.patch(
        "/autopilot", {"enabled": True, "mode": "auto", "playlistTitle": "My Legends", "autoRefill": False}
    )
    assert res.status_code == 200
    add(me.browser, TOPIC)
    published = published_quiz(app, me)
    assert published["status"] == "published"
    set_balance(database, me.id, 0)
    assert me.browser.post("/autopilot/quiz/run").status_code == 409  # a failed run
    set_balance(database, me.id, 50)
    writing = run_quiz(me.browser)  # its quiz job is still queued
    quiz_project = published["projectId"]
    balance_before = balance(me.browser)
    other_jobs = database.value("SELECT count(*) FROM jobs WHERE type <> 'quiz'")
    assert database.value("SELECT count(*) FROM jobs WHERE type = 'quiz'") == 2

    def columns(table: str) -> set[str]:
        return {
            r["column_name"]
            for r in database.rows(
                "SELECT column_name FROM information_schema.columns WHERE table_name = :t", t=table
            )
        }

    with app.app_context():
        try:
            downgrade(revision="0004")
            db.session.rollback()
            assert database.value("SELECT version_num FROM alembic_version") == "0004"
            assert not {"kind", "playlist_title", "playlist_id"} & columns("autopilot_settings")
            assert "kind" not in columns("autopilot_topics")
            # Only the legends rows are left; every other job and every Reel stays.
            rows = database.rows("SELECT user_id, enabled, mode FROM autopilot_settings")
            assert [(str(r["user_id"]), r["enabled"], r["mode"]) for r in rows] == [(me.id, True, "auto")]
            topics = database.rows("SELECT subject, status FROM autopilot_topics")
            assert [(t["subject"], t["status"]) for t in topics] == [("Pelé", "queued")]
            assert database.value("SELECT count(*) FROM jobs WHERE type = 'quiz'") == 0
            assert database.value("SELECT count(*) FROM jobs") == other_jobs
            assert database.value("SELECT status FROM projects WHERE id = :p", p=quiz_project) == "posted"
            assert database.value("SELECT count(*) FROM projects WHERE id = :p", p=writing["projectId"]) == 1
            with pytest.raises(IntegrityError, match="jobs_type_check"):
                database.run(
                    "INSERT INTO jobs (user_id, type, credits_reserved, input) "
                    "VALUES (:u, 'quiz', 0, '{}'::jsonb)",
                    u=me.id,
                )
        finally:
            db.session.rollback()
            upgrade()
            db.session.rollback()
    assert database.value("SELECT version_num FROM alembic_version") == "0007"
    # The quiz still being written gave its credit back (BUG-001); nothing else changed.
    assert balance(me.browser) == balance_before + QUIZ_COST

    legends = state(me.browser)
    # Existing rows get the default playlist name (the custom one went with the column).
    assert legends["settings"]["playlistTitle"] == "Sports Legends"
    assert legends["settings"]["playlist"] is None
    assert legends["settings"]["enabled"] is True and legends["settings"]["mode"] == "auto"
    assert [t["subject"] for t in legends["queue"]] == ["Pelé"] and legends["runs"] == []
    found = quiz_state(me.browser)
    assert found["runs"] == []
    assert found["settings"]["enabled"] is False and found["settings"]["runHoursUtc"] == [14]
    assert found["settings"]["playlistTitle"] == "Sports Quiz"
    # The quiz autopilot works again from scratch.
    jobs.manual_queue.clear()  # the deleted quiz job
    again = run_quiz(me.browser)
    run_jobs(app)
    assert len(get_project(me.browser, again["projectId"])["scenes"]) == 8
    with pytest.raises(IntegrityError):
        database.run("UPDATE autopilot_settings SET kind = 'other' WHERE user_id = :u", u=me.id)


def test_migration_0005_undone_while_a_quiz_is_being_written_leaves_no_stuck_reel_or_lost_credit(
    app, database
):
    """A quiz job still queued when 0005 is undone is deleted with the other quiz rows. Its Reel
    should not be left `scripting` (nothing would ever finish it, and a Reel being scripted can't
    be edited), and the credit reserved for it should come back."""
    from flask_migrate import downgrade, upgrade

    from reelforge_api.extensions import db

    me = creator(app)
    before = balance(me.browser)
    writing = run_quiz(me.browser)
    assert balance(me.browser) == before - QUIZ_COST
    with app.app_context():
        try:
            downgrade(revision="0004")
            db.session.rollback()
            status = database.value("SELECT status FROM projects WHERE id = :p", p=writing["projectId"])
            left = database.value("SELECT balance FROM credit_accounts WHERE user_id = :u", u=me.id)
        finally:
            db.session.rollback()
            upgrade()
            db.session.rollback()
    jobs.manual_queue.clear()
    assert (status, left) == (
        "draft",
        before,
    ), f"after the downgrade the quiz's Reel is {status!r} and the balance {left} (was {before})"
