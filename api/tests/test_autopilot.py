"""The daily autopilot (docs/AUTOPILOT.md): the queue, a full run with the offline mocks, the
approval step, and the failure cases."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from reelforge_api import autopilot
from reelforge_api.providers.publish import MockYouTube

from .projects_support import creator, get_project, run_jobs
from .support import assert_error
from .test_publishing import connect
from .voice_support import no_real_voice_services  # noqa: F401 - autouse fixture


@pytest.fixture(autouse=True)
def fresh_mock():
    MockYouTube.fail_with, MockYouTube.no_channel, MockYouTube.processing = None, False, "processed"
    MockYouTube.uploads.clear()
    yield


def advance(app, rounds: int = 12) -> None:
    """What the scheduler and the workers do, until nothing moves any more."""
    for _ in range(rounds):
        with app.app_context():
            autopilot.advance_all()
        if not run_jobs(app):
            with app.app_context():
                if not autopilot.advance_all():
                    return


def state(browser) -> dict:
    res = browser.get("/autopilot")
    assert res.status_code == 200, res.get_data(as_text=True)
    return res.get_json()


TOPIC = {"category": "football", "subject": "Pelé", "angle": "Three World Cups by the age of 29"}


def test_defaults_and_settings(app):
    me = creator(app)
    first = state(me.browser)
    assert first["settings"]["enabled"] is False and first["settings"]["mode"] == "approve"
    assert first["settings"]["runHoursUtc"] == [17] and first["queue"] == []
    assert first["settings"]["mix"] == {"football": 75, "f1": 10, "cricket": 15}
    assert first["settings"]["autoRefill"] is True and first["settings"]["lastSlotAt"] is None
    # Turning it on needs a channel.
    assert_error(me.browser.patch("/autopilot", {"enabled": True}), 409, "not_connected")
    connect(me.browser)
    mix = {"football": 50, "f1": 30, "cricket": 20}
    res = me.browser.patch("/autopilot", {"enabled": True, "runHoursUtc": [17, 3, 11], "mix": mix})
    assert res.status_code == 200, res.get_data(as_text=True)
    settings = res.get_json()["settings"]
    assert settings["enabled"] is True and settings["runHoursUtc"] == [3, 11, 17] and settings["mix"] == mix
    for bad in (
        {"runHoursUtc": [24]},
        {"runHoursUtc": []},
        {"runHoursUtc": [1, 2, 3, 4, 5]},
        {"runHoursUtc": [9, 9]},
        {"mix": {"football": 80, "f1": 10, "cricket": 15}},
        {"mix": {"football": 100}},
    ):
        assert_error(me.browser.patch("/autopilot", bad), 400, "validation_error")
    assert state(me.browser)["settings"]["runHoursUtc"] == [3, 11, 17]


def test_the_queue_add_suggest_and_remove(app):
    me = creator(app)
    assert me.browser.post("/autopilot/topics", TOPIC).status_code == 201
    assert_error(me.browser.post("/autopilot/topics", TOPIC), 409, "not_added")  # no repeats
    res = me.browser.post("/autopilot/topics/suggest")
    assert res.status_code == 202, res.get_data(as_text=True)
    run_jobs(app)
    queue = state(me.browser)["queue"]
    assert len(queue) == 15  # the one by hand and two weeks suggested
    assert {t["category"] for t in queue} == {"football", "f1", "cricket"}
    assert me.browser.delete(f"/autopilot/topics/{queue[0]['id']}").status_code == 204
    assert len(state(me.browser)["queue"]) == 14
    # Someone else's topic can't be touched.
    other = creator(app)
    assert other.browser.delete(f"/autopilot/topics/{queue[1]['id']}").status_code == 404


def test_a_full_run_waits_for_approval_then_publishes(app):
    me = creator(app)
    connect(me.browser)
    me.browser.post("/autopilot/topics", TOPIC)
    res = me.browser.post("/autopilot/run")
    assert res.status_code == 202, res.get_data(as_text=True)
    advance(app)

    [run] = state(me.browser)["runs"]
    assert run["status"] == "awaiting_approval", run
    assert run["video"]["url"] and run["title"]
    project = get_project(me.browser, run["projectId"])
    assert project["status"] == "rendered" and "Pelé" in project["topic"]
    # The rules for real people travel with the script job as instructions (QAP-001).
    with app.app_context():
        from reelforge_api.extensions import db
        from reelforge_api.models import Job

        script = db.session.query(Job).filter_by(project_id=run["projectId"], type="script").one()
        assert any("real person" in rule for rule in script.input["rules"])
    assert MockYouTube.uploads == []  # nothing is published before the approval

    assert me.browser.post(f"/autopilot/topics/{run['id']}/approve").status_code == 202
    advance(app)
    [done] = state(me.browser)["runs"]
    assert done["status"] == "published" and done["url"].startswith("https://youtube.com/shorts/")
    assert len(MockYouTube.uploads) == 1


def test_automatic_mode_publishes_without_asking(app):
    me = creator(app)
    connect(me.browser)
    me.browser.patch("/autopilot", {"mode": "auto", "visibility": "unlisted"})
    me.browser.post("/autopilot/topics", TOPIC)
    assert me.browser.post("/autopilot/run").status_code == 202
    advance(app)
    [run] = state(me.browser)["runs"]
    assert run["status"] == "published", run
    assert MockYouTube.uploads[0]["metadata"]["status"]["privacyStatus"] == "unlisted"


def test_skip_keeps_the_reel_and_publishes_nothing(app):
    me = creator(app)
    connect(me.browser)
    me.browser.post("/autopilot/topics", TOPIC)
    me.browser.post("/autopilot/run")
    advance(app)
    [run] = state(me.browser)["runs"]
    assert me.browser.post(f"/autopilot/topics/{run['id']}/skip").status_code == 200
    assert state(me.browser)["runs"][0]["status"] == "skipped" and MockYouTube.uploads == []
    assert get_project(me.browser, run["projectId"])["status"] == "rendered"
    assert_error(me.browser.post(f"/autopilot/topics/{run['id']}/approve"), 409, "not_waiting")


def test_one_run_at_a_time_and_an_empty_queue(app):
    me = creator(app)
    assert_error(me.browser.post("/autopilot/run"), 409, "queue_empty")
    me.browser.post("/autopilot/topics", TOPIC)
    me.browser.post(
        "/autopilot/topics", {**TOPIC, "subject": "Diego Maradona", "angle": "The 1986 World Cup"}
    )
    assert me.browser.post("/autopilot/run").status_code == 202
    assert_error(me.browser.post("/autopilot/run"), 409, "not_started")


def test_each_daily_time_starts_one_reel_and_only_once(app, database, monkeypatch):
    monkeypatch.setattr(autopilot, "utc_now", lambda: datetime(2026, 12, 1, 0, 30, tzinfo=UTC))
    me = creator(app)
    connect(me.browser)
    me.browser.patch("/autopilot", {"enabled": True, "runHoursUtc": [3, 11, 17], "autoRefill": False})
    for n in range(3):
        me.browser.post("/autopilot/topics", {**TOPIC, "angle": f"Story {n}"})
    day = datetime(2026, 12, 1, 2, 30, tzinfo=UTC)

    def finish_the_run():
        database.run("UPDATE autopilot_topics SET status = 'published' WHERE status = 'running'")

    with app.app_context():
        assert autopilot.start_due(day) == 0  # before the first time
        assert autopilot.start_due(day.replace(hour=3)) == 1
        assert autopilot.start_due(day.replace(hour=4)) == 0  # once for each time
        finish_the_run()
        assert autopilot.start_due(day.replace(hour=10)) == 0
        assert autopilot.start_due(day.replace(hour=12)) == 1  # the time has passed (AP-6)
        finish_the_run()
        assert autopilot.start_due(day.replace(hour=17)) == 1
        assert autopilot.start_due(day.replace(hour=23)) == 0
    found = state(me.browser)
    assert len(found["runs"]) == 3 and found["queue"] == []
    assert found["settings"]["lastSlotAt"].startswith("2026-12-01T17:00:00")


def test_the_next_topic_keeps_the_sport_mix(app, database):
    me = creator(app)
    me.browser.patch("/autopilot", {"mix": {"football": 75, "cricket": 15, "f1": 10}})
    # Cricket and F1 are first in the queue: the mix decides, not the order.
    for sport, count in (("cricket", 3), ("f1", 2), ("football", 15)):
        for n in range(count):
            me.browser.post(
                "/autopilot/topics", {"category": sport, "subject": f"{sport} {n}", "angle": "A story"}
            )
    order = []
    for _ in range(20):
        res = me.browser.post("/autopilot/run")
        assert res.status_code == 202, res.get_data(as_text=True)
        database.run("UPDATE autopilot_topics SET status = 'published' WHERE status = 'running'")
        order.append(next(r["category"] for r in res.get_json()["runs"] if r["status"] == "running"))
    assert order[:7] == ["football", "football", "cricket", "football", "football", "f1", "football"]
    assert {s: order.count(s) for s in ("football", "cricket", "f1")} == {
        "football": 15,
        "cricket": 3,
        "f1": 2,
    }


def test_a_low_queue_is_refilled_once(app, database, monkeypatch):
    monkeypatch.setattr(autopilot, "utc_now", lambda: datetime(2026, 12, 1, 0, 30, tzinfo=UTC))
    me = creator(app)
    connect(me.browser)
    me.browser.patch("/autopilot", {"enabled": True, "runHoursUtc": [3, 11, 17]})
    me.browser.post("/autopilot/topics", TOPIC)

    def suggestions():
        return database.value(
            "SELECT count(*) FROM jobs WHERE type = 'autopilot_topics' AND user_id = :u", u=me.id
        )

    day = datetime(2026, 12, 1, 3, 5, tzinfo=UTC)
    with app.app_context():
        assert autopilot.start_due(day) == 1
    assert suggestions() == 1  # fewer than two days of topics are left
    database.run("UPDATE autopilot_topics SET status = 'published' WHERE status = 'running'")
    with app.app_context():
        autopilot.start_due(day.replace(hour=11))
    assert suggestions() == 1  # not again within six hours
    me.browser.patch("/autopilot", {"autoRefill": False})
    database.run("DELETE FROM jobs WHERE type = 'autopilot_topics'")
    with app.app_context():
        autopilot.start_due(day.replace(hour=17))
    assert suggestions() == 0  # switched off


def test_a_time_added_after_its_hour_does_not_run_today(app, database, monkeypatch):
    monkeypatch.setattr(autopilot, "utc_now", lambda: datetime(2026, 12, 1, 14, 10, tzinfo=UTC))
    me = creator(app)
    connect(me.browser)
    me.browser.patch("/autopilot", {"enabled": True, "runHoursUtc": [17], "autoRefill": False})
    assert state(me.browser)["settings"]["lastSlotAt"] is None
    for n in range(2):
        me.browser.post("/autopilot/topics", {**TOPIC, "angle": f"Story {n}"})
    # 03:00 and 11:00 have passed: they start tomorrow. 17:00 still runs today.
    found = me.browser.patch("/autopilot", {"runHoursUtc": [3, 11, 17]}).get_json()
    assert found["settings"]["lastSlotAt"].startswith("2026-12-01T11:00:00")
    day = datetime(2026, 12, 1, 15, 2, tzinfo=UTC)
    with app.app_context():
        assert autopilot.start_due(day) == 0
        assert autopilot.start_due(day.replace(hour=17)) == 1
    # Saving the same times again changes nothing.
    again = me.browser.patch("/autopilot", {"runHoursUtc": [17, 11, 3]}).get_json()
    assert again["settings"]["lastSlotAt"].startswith("2026-12-01T17:00:00")


def test_a_sport_at_zero_is_never_made_by_the_schedule(app, database, monkeypatch):
    monkeypatch.setattr(autopilot, "utc_now", lambda: datetime(2026, 12, 1, 0, 30, tzinfo=UTC))
    me = creator(app)
    connect(me.browser)
    me.browser.patch(
        "/autopilot",
        {"enabled": True, "autoRefill": False, "mix": {"football": 100, "f1": 0, "cricket": 0}},
    )
    me.browser.post(
        "/autopilot/topics", {"category": "f1", "subject": "Ayrton Senna", "angle": "Donington 1993"}
    )
    with app.app_context():
        assert autopilot.start_due(datetime(2026, 12, 1, 17, 2, tzinfo=UTC)) == 0
    found = state(me.browser)
    assert found["runs"] == [] and len(found["queue"]) == 1
    assert found["settings"]["lastSlotAt"].startswith("2026-12-01T17:00:00")  # the slot is skipped
    # By hand it can still be made.
    assert me.browser.post("/autopilot/run").status_code == 202


def test_a_suggestion_that_has_already_run_is_not_added_again(app, database):
    me = creator(app)
    me.browser.post("/autopilot/topics", TOPIC)
    database.run("UPDATE autopilot_topics SET status = 'published'")
    fresh = {**TOPIC, "angle": "The 1970 final"}
    with app.app_context():
        added = autopilot.add_topics(me.id, [dict(TOPIC), fresh], new_only=True)
        assert [t.angle for t in added] == ["The 1970 final"]
        assert len(autopilot.add_topics(me.id, [dict(TOPIC)])) == 1  # by hand it may be added again


def test_without_credits_the_topic_fails_with_the_reason(app, database):
    me = creator(app)
    database.run("UPDATE credit_accounts SET balance = 0 WHERE user_id = :u", u=me.id)
    me.browser.post("/autopilot/topics", TOPIC)
    res = me.browser.post("/autopilot/run")
    assert res.status_code == 409 and "credit" in res.get_json()["error"]["message"].lower()
    assert state(me.browser)["runs"][0]["status"] == "failed"


def test_a_reel_made_while_youtube_is_not_connected_waits_with_the_reason(app):
    me = creator(app)
    me.browser.patch("/autopilot", {"mode": "auto"})
    me.browser.post("/autopilot/topics", TOPIC)
    me.browser.post("/autopilot/run")
    advance(app)
    [run] = state(me.browser)["runs"]
    assert run["status"] == "awaiting_approval" and "YouTube" in run["error"]
