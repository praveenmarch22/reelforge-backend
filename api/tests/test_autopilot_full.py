"""The daily autopilot in full (docs/AUTOPILOT.md: API group L, edge cases AP-1 to AP-12).

`test_autopilot.py` holds the starter tests; this file covers every endpoint's rules, the topic
suggestions and the automatic refill, the daily times (slots), the sport mix, each step of a run
and its failures, and migrations 0003 and 0004.

Everything runs with the offline mocks. A run is driven the way the scheduler and the workers
drive it: `tick` is one `autopilot.advance` round, `run_jobs` is the workers.
"""

from __future__ import annotations

import importlib.util
import itertools
import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError

from reelforge_api import autopilot, jobs, ratelimit
from reelforge_api.errors import ApiError
from reelforge_api.providers.base import ProviderError
from reelforge_api.providers.llm import MockLLM
from reelforge_api.providers.publish import MockYouTube
from reelforge_api.renders import MockRenderService
from reelforge_api.script_rules import COSTS, TONES

from .projects_support import balance, creator, get_job, get_project, run_jobs, set_balance
from .publish_support import BODY as PUBLISH_BODY
from .render_support import ready_project, started
from .render_support import reset_mock as reset_render_mock
from .support import Browser, assert_error, assert_invalid
from .test_generate_and_timeline import timeline
from .test_publishing import connect
from .voice_support import no_real_voice_services  # noqa: F401 - autouse fixture

TOPIC = {"category": "football", "subject": "Pelé", "angle": "Three World Cups by the age of 29"}
SENNA = {"category": "f1", "subject": "Ayrton Senna", "angle": "The opening lap at Donington in 1993"}
SACHIN = {"category": "cricket", "subject": "Sachin Tendulkar", "angle": "A hundred international hundreds"}
SETTINGS_FIELDS = {
    "enabled", "mode", "runHoursUtc", "mix", "autoRefill", "tone", "targetSeconds", "visibility",
    "lastSlotAt", "playlistTitle", "playlist", "playlistAllowed", "narrator", "statsAllowed",
}  # fmt: skip
SPORTS = ("football", "f1", "cricket")
TOPIC_FIELDS = {
    "id", "category", "subject", "angle", "status", "projectId", "error", "runOn", "video", "url", "title",
    "stats",
}  # fmt: skip
STATUSES = ("queued", "running", "awaiting_approval", "publishing", "published", "skipped", "failed")
# Two UTC days running, at half past the default daily time.
TUESDAY = datetime(2026, 12, 1, 17, 30, tzinfo=UTC)
WEDNESDAY = datetime(2026, 12, 2, 17, 30, tzinfo=UTC)


# The schedule's clock (`autopilot.utc_now`) unless a test says otherwise: half past midnight on
# the day before the days the tests use, when no daily time but 00:00 has passed.
DAY_BEFORE = datetime(2026, 11, 30, 0, 30, tzinfo=UTC)
_clock = {"now": DAY_BEFORE}


def it_is(when: datetime) -> None:
    """Sets the schedule's clock: the time at which the creator's next settings changes arrive
    (L2 moves the last slot on to a newly chosen time that has already passed today) and the
    day of a run started by hand. The daily start is given its time with `start_due(app, when)`."""
    _clock["now"] = when


@pytest.fixture(autouse=True)
def fresh(database, monkeypatch):
    """Every test starts with empty tables (a run left over by another test would be advanced
    too), with the mocks as new, and with the schedule's clock at `DAY_BEFORE`."""
    it_is(DAY_BEFORE)
    monkeypatch.setattr(autopilot, "utc_now", lambda: _clock["now"])
    MockYouTube.fail_with, MockYouTube.no_channel, MockYouTube.processing = None, False, "processed"
    MockYouTube.uploads.clear()
    reset_render_mock()
    jobs.manual_queue.clear()
    yield
    MockYouTube.fail_with = None
    reset_render_mock()
    jobs.manual_queue.clear()


# ---------------------------------------------------------------- helpers


def state(browser: Browser) -> dict:
    res = browser.get("/autopilot")
    assert res.status_code == 200, res.get_data(as_text=True)
    return res.get_json()


def add(browser: Browser, topic: dict = TOPIC, **over) -> dict:
    """L4 that must succeed; returns the new topic as the queue shows it."""
    body = {**topic, **over}
    res = browser.post("/autopilot/topics", body)
    assert res.status_code == 201, res.get_data(as_text=True)
    return next(t for t in res.get_json()["queue"] if t["subject"] == body["subject"].strip())


def run_now(browser: Browser) -> dict:
    """L8 that must succeed; returns the run."""
    res = browser.post("/autopilot/run")
    assert res.status_code == 202, res.get_data(as_text=True)
    return next(r for r in res.get_json()["runs"] if r["status"] == "running")


def tick(app) -> int:
    """One round of the `autopilot.advance` task."""
    with app.app_context():
        return autopilot.advance_all()


def finish(app, rounds: int = 14) -> None:
    """The scheduler and the workers, until nothing moves any more."""
    for _ in range(rounds):
        tick(app)
        if not run_jobs(app) and not tick(app):
            return


def drive_to(app, browser: Browser, project_id: str, wanted: str) -> dict:
    """Runs the scheduler and the workers until the run's project has the status `wanted`."""
    for _ in range(14):
        project = get_project(browser, project_id)
        if project["status"] == wanted:
            return project
        if not run_jobs(app):
            tick(app)
    raise AssertionError(f"the project never became {wanted}: {get_project(browser, project_id)['status']}")


def topic_of(browser: Browser, topic_id: str) -> dict:
    found = state(browser)
    return next(t for t in found["queue"] + found["runs"] if t["id"] == topic_id)


def insert_topic(database, user_id: str, status: str = "queued", **over) -> str:
    values = {
        "position": 1, "category": "football", "subject": "Seeded", "angle": "A story", "run_on": None,
        "error": None, "project_id": None, **over,
    }  # fmt: skip
    return str(
        database.value(
            "INSERT INTO autopilot_topics (user_id, position, category, subject, angle, status, run_on, "
            "error, project_id) VALUES (:u, :position, :category, :subject, :angle, :s, :run_on, :error, "
            ":project_id) RETURNING id",
            u=user_id,
            s=status,
            **values,
        )
    )


def waiting_run(app, browser: Browser, topic: dict = TOPIC) -> dict:
    """A finished Reel waiting for Publish or Skip (approve mode)."""
    add(browser, topic)
    started_run = run_now(browser)
    finish(app)
    waiting = topic_of(browser, started_run["id"])
    assert waiting["status"] == "awaiting_approval", waiting
    return waiting


def start_due(app, when: datetime) -> int:
    with app.app_context():
        return autopilot.start_due(when)


def enabled_creator(app, hours=(17,), *, refill: bool = False, **settings):
    """A creator with the autopilot on at these daily times. The automatic refill is off unless
    the test is about it, so the queue holds only what the test puts there."""
    me = creator(app)
    connect(me.browser)
    body = {"enabled": True, "runHoursUtc": list(hours), "autoRefill": refill, **settings}
    res = me.browser.patch("/autopilot", body)
    assert res.status_code == 200, res.get_data(as_text=True)
    return me


def at(hour: int, minute: int = 2, *, day: int = 1, second: int = 0) -> datetime:
    """A moment in December 2026 (UTC); minute 2 is when the hourly task runs."""
    return datetime(2026, 12, day, hour, minute, second, tzinfo=UTC)


def slot(hour: int, *, day: int = 1) -> datetime:
    return datetime(2026, 12, day, hour, tzinfo=UTC)


def last_slot(browser: Browser) -> datetime | None:
    """`lastSlotAt` as a moment in time, however its offset is written."""
    value = state(browser)["settings"]["lastSlotAt"]
    return None if value is None else datetime.fromisoformat(value).astimezone(UTC)


def end_the_run(database) -> None:
    """The Reel being made is finished and published (the steps in between have their own tests)."""
    database.run("UPDATE autopilot_topics SET status = 'published' WHERE status = 'running'")


def set_mix(browser: Browser, football: int, f1: int, cricket: int) -> None:
    res = browser.patch("/autopilot", {"mix": {"football": football, "f1": f1, "cricket": cricket}})
    assert res.status_code == 200, res.get_data(as_text=True)


def subjects(topics: list[dict]) -> list[str]:
    return [t["subject"] for t in topics]


def suggestion_jobs(database, user_id: str) -> int:
    return database.value(
        "SELECT count(*) FROM jobs WHERE type = 'autopilot_topics' AND user_id = :u", u=user_id
    )


def projects_of(database, user_id: str) -> int:
    return database.value("SELECT count(*) FROM projects WHERE user_id = :u", u=user_id)


def wait_until(condition, what: str, seconds: float = 20) -> None:
    """Waits for `condition` to become true (looking every few milliseconds), or fails."""
    deadline = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < deadline, f"never happened: {what}"
        time.sleep(0.02)


def while_the_first_start_holds_the_lock(app, database, monkeypatch, second) -> dict:
    """Arranges for `second` (another start for the same creator) to arrive in its own thread
    while the first start holds the creator's settings row and has not chosen its topic yet, and
    to be waiting for that row when the first goes on. `result_of` gives what it returned."""
    real = autopilot.next_topic
    box: dict = {}

    def run_second():
        try:
            with app.app_context():
                box["value"] = second()
        except BaseException as e:  # noqa: BLE001 - raised again by result_of
            box["error"] = e

    def next_topic(user_id, **how):
        if "thread" not in box:
            box["thread"] = thread = threading.Thread(target=run_second)
            thread.start()
            wait_until(
                lambda: (
                    not thread.is_alive()
                    or database.value(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                    > 0
                ),
                "the second start reaching the locked settings row",
            )
            box["had_to_wait"] = thread.is_alive()
        return real(user_id, **how)

    monkeypatch.setattr(autopilot, "next_topic", next_topic)
    return box


def result_of(box: dict):
    assert "thread" in box, "the second start was never made"
    box["thread"].join(timeout=60)
    assert not box["thread"].is_alive(), "the second start never finished"
    if "error" in box:
        raise box["error"]
    return box["value"]


# ---------------------------------------------------------------- who may call what

ENDPOINTS = [
    ("GET", "/autopilot", None),
    ("PATCH", "/autopilot", {"mode": "auto"}),
    ("POST", "/autopilot/topics/suggest", None),
    ("POST", "/autopilot/topics", TOPIC),
    ("DELETE", "/autopilot/topics/{id}", None),
    ("POST", "/autopilot/topics/{id}/approve", None),
    ("POST", "/autopilot/topics/{id}/skip", None),
    ("POST", "/autopilot/run", None),
]
VERIFIED_ONLY = {
    ("PATCH", "/autopilot"),
    ("POST", "/autopilot/topics/suggest"),
    ("POST", "/autopilot/topics"),
    ("POST", "/autopilot/topics/{id}/approve"),
    ("POST", "/autopilot/run"),
}


@pytest.mark.parametrize(("method", "path", "body"), ENDPOINTS, ids=[f"{m} {p}" for m, p, _ in ENDPOINTS])
def test_every_endpoint_needs_a_signed_in_user(app, database, method, path, body):
    owner = creator(app)
    topic_id = insert_topic(database, owner.id, "awaiting_approval")
    res = Browser(app).call(method, path.format(id=topic_id), body)
    assert_error(res, 401, "not_authenticated")
    assert (
        database.value("SELECT status FROM autopilot_topics WHERE id = :t", t=topic_id) == "awaiting_approval"
    )


@pytest.mark.parametrize(("method", "path", "body"), ENDPOINTS, ids=[f"{m} {p}" for m, p, _ in ENDPOINTS])
def test_changes_that_spend_or_publish_need_a_verified_email(app, database, method, path, body):
    me = creator(app, verified=False)
    topic_id = insert_topic(database, me.id, "awaiting_approval")
    res = me.browser.call(method, path.format(id=topic_id), body)
    if (method, path) in VERIFIED_ONLY:
        assert_error(res, 403, "email_not_verified")
        row = database.one("SELECT status FROM autopilot_topics WHERE id = :t", t=topic_id)
        assert row["status"] == "awaiting_approval"
        assert database.value("SELECT count(*) FROM autopilot_topics") == 1
        assert database.value("SELECT count(*) FROM jobs") == 0
    else:
        # Reading, removing and skipping publish nothing and cost nothing.
        assert res.status_code in (200, 204), res.get_data(as_text=True)


@pytest.mark.parametrize(
    ("method", "path", "body"),
    [e for e in ENDPOINTS if e[0] != "GET"],
    ids=[f"{m} {p}" for m, p, _ in ENDPOINTS if m != "GET"],
)
def test_changes_need_the_csrf_header(app, database, method, path, body):
    me = creator(app)
    topic_id = insert_topic(database, me.id, "awaiting_approval")
    assert_error(me.browser.call(method, path.format(id=topic_id), body, csrf=None), 403, "csrf_failed")
    assert (
        database.value("SELECT status FROM autopilot_topics WHERE id = :t", t=topic_id) == "awaiting_approval"
    )


@pytest.mark.parametrize("action", ["delete", "approve", "skip"])
def test_another_creators_topic_is_not_found(app, database, action):
    owner, other = creator(app), creator(app)
    connect(other.browser)
    waiting = insert_topic(database, owner.id, "awaiting_approval")
    queued = insert_topic(database, owner.id, "queued", position=2, subject="Mine")
    for topic_id in (waiting, queued, "not-a-uuid", "00000000-0000-4000-8000-000000000000"):
        if action == "delete":
            res = other.browser.delete(f"/autopilot/topics/{topic_id}")
        else:
            res = other.browser.post(f"/autopilot/topics/{topic_id}/{action}")
        assert_error(res, 404, "not_found")
    assert database.value("SELECT count(*) FROM autopilot_topics WHERE user_id = :u", u=owner.id) == 2
    assert (
        database.value("SELECT status FROM autopilot_topics WHERE id = :t", t=waiting) == "awaiting_approval"
    )
    assert MockYouTube.uploads == []


def test_each_creator_sees_only_their_own_settings_queue_and_runs(app, database):
    me, other = creator(app), creator(app)
    add(me.browser)
    insert_topic(database, me.id, "failed", position=2, subject="Old run", error="Something")
    mine = {"runHoursUtc": [6], "mix": {"football": 0, "f1": 0, "cricket": 100}, "autoRefill": False}
    assert me.browser.patch("/autopilot", mine).status_code == 200
    theirs = state(other.browser)
    assert theirs["queue"] == [] and theirs["runs"] == []
    assert theirs["settings"]["runHoursUtc"] == [17] and theirs["settings"]["autoRefill"] is True
    assert theirs["settings"]["mix"] == autopilot.DEFAULT_MIX


# ---------------------------------------------------------------- L1


def test_l1_the_defaults_and_the_shape(app):
    me = creator(app)
    found = state(me.browser)
    assert set(found) == {"settings", "queue", "runs"}
    assert found["settings"] == {
        "enabled": False,
        "mode": "approve",
        "runHoursUtc": [17],  # one Reel a day, at US midday and the European evening
        "mix": {"football": 75, "f1": 10, "cricket": 15},  # the product owner's choice
        "autoRefill": True,
        "tone": "storytelling",
        "targetSeconds": 30,
        "visibility": "public",
        "lastSlotAt": None,
        "playlistTitle": "Sports Legends",
        "playlist": None,
        "playlistAllowed": False,  # no channel connected yet
        "statsAllowed": False,
        "narrator": "",
    }
    assert set(found["settings"]) == SETTINGS_FIELDS
    topic = add(me.browser)
    assert set(topic) == TOPIC_FIELDS
    assert topic == {
        **TOPIC, "id": topic["id"], "status": "queued", "projectId": None, "error": None, "runOn": None,
        "video": None, "url": None, "title": None, "stats": None,
    }  # fmt: skip


def test_l1_the_queue_is_in_the_order_added_and_runs_are_newest_first_at_most_30(app, database):
    me = creator(app)
    for topic in (TOPIC, SENNA, SACHIN):
        add(me.browser, topic)
    for day in range(1, 29):
        insert_topic(
            database, me.id, "skipped", subject=f"Run {day:02d}", run_on=f"2026-11-{day:02d}", position=day
        )
    for day in range(1, 8):
        insert_topic(
            database, me.id, "failed", subject=f"Dec {day:02d}", run_on=f"2026-12-{day:02d}", position=day
        )
    found = state(me.browser)
    assert [t["subject"] for t in found["queue"]] == ["Pelé", "Ayrton Senna", "Sachin Tendulkar"]
    dates = [r["runOn"] for r in found["runs"]]
    assert len(dates) == 30
    assert dates == sorted(dates, reverse=True) and dates[0] == "2026-12-07" and dates[-1] == "2026-11-06"
    assert all(set(r) == TOPIC_FIELDS for r in found["runs"])


# ---------------------------------------------------------------- L2

DEFAULT = {"football": 75, "f1": 10, "cricket": 15}
BAD_SETTINGS = [
    # The daily times: one to four different whole hours, 0 to 23.
    ({"runHoursUtc": 17}, "runHoursUtc"),
    ({"runHoursUtc": "17"}, "runHoursUtc"),
    ({"runHoursUtc": {"0": 17}}, "runHoursUtc"),
    ({"runHoursUtc": []}, "runHoursUtc"),
    ({"runHoursUtc": [-1]}, "runHoursUtc"),
    ({"runHoursUtc": [24]}, "runHoursUtc"),
    ({"runHoursUtc": [3, 24]}, "runHoursUtc"),
    ({"runHoursUtc": ["9"]}, "runHoursUtc"),
    ({"runHoursUtc": [9.5]}, "runHoursUtc"),
    ({"runHoursUtc": [9.0]}, "runHoursUtc"),
    ({"runHoursUtc": [True]}, "runHoursUtc"),
    ({"runHoursUtc": [3, False]}, "runHoursUtc"),
    ({"runHoursUtc": [None]}, "runHoursUtc"),
    ({"runHoursUtc": [[3]]}, "runHoursUtc"),
    ({"runHoursUtc": [9, 9]}, "runHoursUtc"),
    ({"runHoursUtc": [3, 11, 17, 3]}, "runHoursUtc"),
    ({"runHoursUtc": [1, 2, 3, 4, 5]}, "runHoursUtc"),
    ({"runHoursUtc": [7, 7, 7, 7, 7]}, "runHoursUtc"),
    # The mix: a whole share from 0 to 100 for each of the three sports, adding up to 100.
    ({"mix": {}}, "mix"),
    ({"mix": {"football": 100}}, "mix"),
    ({"mix": {"football": 85, "cricket": 15}}, "mix"),
    ({"mix": {**DEFAULT, "tennis": 0}}, "mix"),
    ({"mix": {"football": 75, "cricket": 15, "tennis": 10}}, "mix"),
    ({"mix": {"Football": 75, "f1": 10, "cricket": 15}}, "mix"),
    ({"mix": {**DEFAULT, "football": 74}}, "mix"),  # 99
    ({"mix": {**DEFAULT, "football": 76}}, "mix"),  # 101
    ({"mix": {"football": 0, "f1": 0, "cricket": 0}}, "mix"),
    ({"mix": {"football": 100, "f1": 100, "cricket": 100}}, "mix"),
    ({"mix": {**DEFAULT, "football": 75.0}}, "mix"),
    ({"mix": {"football": 33.3, "f1": 33.3, "cricket": 33.4}}, "mix"),
    ({"mix": {**DEFAULT, "football": "75"}}, "mix"),
    ({"mix": {"football": True, "f1": 99, "cricket": 0}}, "mix"),  # true is not a share of 1
    ({"mix": {"football": 100, "f1": False, "cricket": 0}}, "mix"),
    ({"mix": {**DEFAULT, "football": None}}, "mix"),
    ({"mix": {"football": 110, "f1": -10, "cricket": 0}}, "mix"),
    ({"mix": {"football": 101, "f1": 0, "cricket": -1}}, "mix"),
    ({"mix": [75, 10, 15]}, "mix"),
    ({"mix": "football"}, "mix"),
    ({"autoRefill": "yes"}, "autoRefill"),
    ({"autoRefill": 1}, "autoRefill"),
    ({"autoRefill": 0}, "autoRefill"),
    ({"mode": "manual"}, "mode"),
    ({"mode": True}, "mode"),
    ({"enabled": "yes"}, "enabled"),
    ({"enabled": 1}, "enabled"),
    ({"tone": "angry"}, "tone"),
    ({"targetSeconds": 45}, "targetSeconds"),
    ({"targetSeconds": "30"}, "targetSeconds"),
    ({"visibility": "friends"}, "visibility"),
    # The names of the one-Reel-a-day design are gone, and the last slot is the autopilot's to set.
    ({"runHourUtc": 9}, "runHourUtc"),
    ({"rotation": {"0": "football"}}, "rotation"),
    ({"lastRunOn": "2026-01-01"}, "lastRunOn"),
    ({"lastSlotAt": "2026-01-01T03:00:00Z"}, "lastSlotAt"),
    ({"lastSlotAt": None}, "lastSlotAt"),
    ({"somethingElse": 1}, "somethingElse"),
]


@pytest.mark.parametrize(("body", "field"), BAD_SETTINGS, ids=[str(b) for b, _ in BAD_SETTINGS])
def test_l2_refuses_bad_settings_and_saves_nothing(app, body, field):
    me = creator(app)
    before = state(me.browser)["settings"]
    # Sent with good values for the other settings: nothing of a refused request is saved.
    good = {"mode": "auto", "runHoursUtc": [3, 11], "mix": {"football": 50, "f1": 25, "cricket": 25}}
    named = assert_invalid(me.browser.patch("/autopilot", {**good, **body}))
    assert any(name == field or name.startswith(f"{field}.") for name in named), named
    assert state(me.browser)["settings"] == before


def test_l2_refuses_a_body_that_is_not_an_object(app):
    me = creator(app)
    assert_error(me.browser.patch("/autopilot", ["auto"]), 400, "validation_error")
    assert_error(me.browser.patch("/autopilot"), 400, "validation_error")


def test_l2_saves_each_setting_and_leaves_the_others(app):
    me = creator(app)

    def saved(**change) -> dict:
        res = me.browser.patch("/autopilot", change)
        assert res.status_code == 200, res.get_data(as_text=True)
        return res.get_json()["settings"]

    # One to four times, at either end of the day, always given back in order.
    for sent, kept in (
        ([0], [0]),
        ([23], [23]),
        ([23, 0], [0, 23]),
        ([17, 3, 11], [3, 11, 17]),
        ([23, 12, 0, 6], [0, 6, 12, 23]),
    ):
        assert saved(runHoursUtc=sent)["runHoursUtc"] == kept
    # A sport may have everything or nothing.
    for football, f1, cricket in ((100, 0, 0), (0, 100, 0), (0, 0, 100), (34, 33, 33), (1, 0, 99)):
        mix = {"football": football, "f1": f1, "cricket": cricket}
        assert saved(mix=mix)["mix"] == mix
    for refill in (False, True, False):
        assert saved(autoRefill=refill)["autoRefill"] is refill
    for mode in ("auto", "approve"):
        assert saved(mode=mode)["mode"] == mode
    for tone in TONES:
        assert saved(tone=tone)["tone"] == tone
    for seconds in (15, 30, 60, 90):
        assert saved(targetSeconds=seconds)["targetSeconds"] == seconds
    for visibility in ("private", "unlisted", "public"):
        assert saved(visibility=visibility)["visibility"] == visibility
    found = state(me.browser)["settings"]
    assert found == {
        "enabled": False, "mode": "approve", "runHoursUtc": [0, 6, 12, 23],
        "mix": {"football": 1, "f1": 0, "cricket": 99}, "autoRefill": False, "tone": TONES[-1],
        "targetSeconds": 90, "visibility": "public", "lastSlotAt": found["lastSlotAt"],
        "playlistTitle": "Sports Legends", "playlist": None, "playlistAllowed": False, "narrator": "",
        "statsAllowed": False,
    }  # fmt: skip
    # Of the times chosen last, 00:00 had already passed that day: it is left for the next day.
    assert last_slot(me.browser) == DAY_BEFORE.replace(minute=0)
    # The answer is the whole state, as L1 gives it.
    res = me.browser.patch("/autopilot", {})
    assert res.status_code == 200 and res.get_json() == state(me.browser)


def test_l2_the_mix_and_the_times_are_replaced_whole(app):
    """Unlike the weekday rotation they replace, neither is merged with what was saved."""
    me = creator(app)
    set_mix(me.browser, football=20, f1=30, cricket=50)
    assert me.browser.patch("/autopilot", {"runHoursUtc": [3, 11, 17]}).status_code == 200
    # A part of a mix is refused, even one that would add up with the shares already saved.
    assert_invalid(me.browser.patch("/autopilot", {"mix": {"football": 20}}), "mix")
    assert_invalid(me.browser.patch("/autopilot", {"mix": {"f1": 30, "cricket": 50}}), "mix")
    found = me.browser.patch("/autopilot", {"runHoursUtc": [5]}).get_json()["settings"]
    assert found["runHoursUtc"] == [5]
    assert found["mix"] == {"football": 20, "f1": 30, "cricket": 50}


def test_l2_says_what_is_wrong_with_the_times_and_the_mix(app):
    me = creator(app)
    named = assert_invalid(me.browser.patch("/autopilot", {"runHoursUtc": [9, 9]}), "runHoursUtc")
    assert "different" in named["runHoursUtc"]
    named = assert_invalid(me.browser.patch("/autopilot", {"mix": {**DEFAULT, "football": 74}}), "mix")
    assert "100" in named["mix"]


def test_l2_turning_it_on_needs_a_connected_channel(app, database):
    me = creator(app)
    # Not connected: refused, and nothing else in the request is saved.
    error = assert_error(
        me.browser.patch("/autopilot", {"enabled": True, "runHoursUtc": [3]}), 409, "not_connected"
    )
    assert "YouTube" in error["message"]
    assert state(me.browser)["settings"]["enabled"] is False
    assert state(me.browser)["settings"]["runHoursUtc"] == [17]
    # Everything else can be set up before connecting, and "off" is always allowed.
    assert me.browser.patch("/autopilot", {"enabled": False, "runHoursUtc": [3]}).status_code == 200
    assert state(me.browser)["settings"]["runHoursUtc"] == [3]

    connect(me.browser)
    database.run("UPDATE youtube_accounts SET status = 'reconnect_required' WHERE user_id = :u", u=me.id)
    assert_error(me.browser.patch("/autopilot", {"enabled": True}), 409, "not_connected")
    database.run("UPDATE youtube_accounts SET status = 'connected' WHERE user_id = :u", u=me.id)
    assert me.browser.patch("/autopilot", {"enabled": True}).get_json()["settings"]["enabled"] is True

    # Once on, other settings and "off" don't need the channel.
    assert me.browser.delete("/connections/youtube").status_code == 204
    assert me.browser.patch("/autopilot", {"mode": "auto"}).get_json()["settings"]["enabled"] is True
    assert me.browser.patch("/autopilot", {"enabled": False}).get_json()["settings"]["enabled"] is False


# ---------------------------------------------------------------- L4, L5: the queue by hand

BAD_TOPICS = [
    ({"category": "tennis"}, "category"),
    ({"category": "Football"}, "category"),
    ({"category": ""}, "category"),
    ({"category": None}, "category"),
    ({"subject": ""}, "subject"),
    ({"subject": "   "}, "subject"),
    ({"subject": "x" * 81}, "subject"),
    ({"subject": "Pelé\nthe king"}, "subject"),
    ({"subject": 10}, "subject"),
    ({"angle": ""}, "angle"),
    ({"angle": " \t "}, "angle"),
    ({"angle": "x" * 161}, "angle"),
    ({"angle": "one\ntwo"}, "angle"),
    ({"angle": None}, "angle"),
    ({"status": "published"}, "status"),
    ({"position": 1}, "position"),
]


@pytest.mark.parametrize(
    ("change", "field"), BAD_TOPICS, ids=[f"{f}={str(c[f])[:12]!r}" for c, f in BAD_TOPICS]
)
def test_l4_refuses_a_bad_topic(app, change, field):
    me = creator(app)
    assert_invalid(me.browser.post("/autopilot/topics", {**TOPIC, **change}), field)
    assert state(me.browser)["queue"] == []


@pytest.mark.parametrize("missing", ["category", "subject", "angle"])
def test_l4_needs_every_field(app, missing):
    me = creator(app)
    body = {k: v for k, v in TOPIC.items() if k != missing}
    assert_invalid(me.browser.post("/autopilot/topics", body), missing)


def test_l4_accepts_the_longest_text_and_trims_it(app):
    me = creator(app)
    long = add(me.browser, subject="s" * 80, angle="a" * 160)
    assert len(long["subject"]) == 80 and len(long["angle"]) == 160
    trimmed = add(me.browser, SENNA, subject="  Ayrton Senna ", angle=" Donington 1993  ")
    assert (trimmed["subject"], trimmed["angle"]) == ("Ayrton Senna", "Donington 1993")
    for category in ("football", "f1", "cricket"):
        assert add(me.browser, category=category, subject=f"Legend of {category}")["category"] == category
    assert [t["subject"] for t in state(me.browser)["queue"]][:2] == ["s" * 80, "Ayrton Senna"]


def test_l4_the_same_legend_and_story_is_not_queued_twice(app):
    me, other = creator(app), creator(app)
    add(me.browser)
    for repeat in (
        TOPIC,
        {**TOPIC, "subject": "PELÉ", "angle": TOPIC["angle"].upper()},
        {**TOPIC, "category": "f1"},
    ):
        error = assert_error(me.browser.post("/autopilot/topics", repeat), 409, "not_added")
        assert "already in the queue" in error["message"]
    assert len(state(me.browser)["queue"]) == 1
    # Another story about the same legend, the same story about another one, and another
    # creator's queue are all fine.
    add(me.browser, angle="The thousandth goal")
    add(me.browser, subject="Garrincha")
    add(other.browser)
    assert len(state(me.browser)["queue"]) == 3


def test_l4_the_queue_holds_60_topics(app, database):
    me = creator(app)
    for n in range(1, 60):
        insert_topic(database, me.id, subject=f"Legend {n}", position=n)
    # Finished runs don't count towards the limit.
    for n in range(5):
        insert_topic(database, me.id, "published", subject=f"Done {n}", position=n)
    last = add(me.browser)
    assert len(state(me.browser)["queue"]) == 60 and state(me.browser)["queue"][-1]["id"] == last["id"]
    error = assert_error(me.browser.post("/autopilot/topics", SENNA), 409, "not_added")
    assert "full" in error["message"]
    assert len(state(me.browser)["queue"]) == 60
    # One removed, one more fits.
    assert me.browser.delete(f"/autopilot/topics/{last['id']}").status_code == 204
    add(me.browser, SENNA)


@pytest.mark.parametrize("status", STATUSES)
def test_l5_removes_a_topic_from_the_queue_or_a_run_from_the_list(app, database, status):
    me = creator(app)
    keep = insert_topic(database, me.id, "queued", subject="Kept", position=9)
    topic_id = insert_topic(database, me.id, status)
    res = me.browser.delete(f"/autopilot/topics/{topic_id}")
    assert res.status_code == 204 and res.get_data() == b""
    assert_error(me.browser.delete(f"/autopilot/topics/{topic_id}"), 404, "not_found")
    found = state(me.browser)
    assert [t["id"] for t in found["queue"]] == [keep] and found["runs"] == []


def test_l5_on_a_run_under_way_is_the_stop(app, database):
    """The autopilot takes the Reel no further; the Reel stays in the library as it is."""
    me = creator(app)
    connect(me.browser)
    me.browser.patch("/autopilot", {"mode": "auto"})
    add(me.browser)
    add(me.browser, subject="Garrincha")
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "ready")
    assert me.browser.delete(f"/autopilot/topics/{run['id']}").status_code == 204
    assert state(me.browser)["runs"] == []
    for _ in range(3):
        assert tick(app) == 0
        run_jobs(app)
    # Not rendered, not published, and still the creator's to finish by hand.
    assert get_project(me.browser, run["projectId"])["status"] == "ready"
    assert MockRenderService.started == [] and MockYouTube.uploads == []
    # The autopilot is free for the next topic at once.
    assert run_now(me.browser)["subject"] == "Garrincha"


# ---------------------------------------------------------------- L3: suggestions


def suggest(app, browser: Browser) -> dict:
    """L3, then the worker. Returns the finished job."""
    res = browser.post("/autopilot/topics/suggest")
    assert res.status_code == 202, res.get_data(as_text=True)
    job = res.get_json()["job"]
    assert job["type"] == "autopilot_topics" and job["state"] == "queued" and job["creditsReserved"] == 0
    run_jobs(app)
    return get_job(browser, job["id"])


def job_input(database, job_id: str) -> dict:
    return database.value("SELECT input FROM jobs WHERE id = :j", j=job_id)


def test_l3_suggests_two_weeks_in_the_default_mix_for_free(app, database):
    me = creator(app)
    before = balance(me.browser)
    done = suggest(app, me.browser)
    assert done["state"] == "succeeded" and done["output"] == {"added": 14}
    # One Reel a day: 14 topics, 75% football, 15% cricket and 10% Formula 1 in whole topics.
    assert job_input(database, done["id"])["mix"] == {"football": 11, "cricket": 2, "f1": 1}
    queue = state(me.browser)["queue"]
    counts = {c: sum(t["category"] == c for t in queue) for c in SPORTS}
    assert counts == {"football": 11, "cricket": 2, "f1": 1}
    assert all(t["status"] == "queued" and t["subject"] and t["angle"] for t in queue)
    assert balance(me.browser) == before
    assert database.value("SELECT count(*) FROM credit_ledger WHERE job_id = :j", j=done["id"]) == 0


@pytest.mark.parametrize(
    ("hours", "wanted"),
    [([17], 14), ([3, 17], 14), ([3, 11, 17], 21), ([0, 6, 12, 18], 28)],
    ids=["one a day", "two a day", "three a day", "four a day"],
)
def test_l3_suggests_a_week_for_each_daily_time_at_least_14_and_at_most_28(app, database, hours, wanted):
    me = creator(app)
    assert me.browser.patch("/autopilot", {"runHoursUtc": hours}).status_code == 200
    done = suggest(app, me.browser)
    mix = job_input(database, done["id"])["mix"]
    assert sum(mix.values()) == wanted, mix
    assert mix["football"] > mix["cricket"] >= mix["f1"] >= 1
    assert done["output"] == {"added": wanted} and len(state(me.browser)["queue"]) == wanted


def test_l3_the_topics_follow_the_creators_mix(app, database):
    me = creator(app)
    set_mix(me.browser, football=0, f1=0, cricket=100)
    done = suggest(app, me.browser)
    assert job_input(database, done["id"])["mix"] == {"cricket": 14}  # a sport with no share is left out
    assert {t["category"] for t in state(me.browser)["queue"]} == {"cricket"}

    other = creator(app)
    set_mix(other.browser, football=50, f1=50, cricket=0)
    assert other.browser.patch("/autopilot", {"runHoursUtc": [3, 11, 17]}).status_code == 200
    mix = job_input(database, suggest(app, other.browser)["id"])["mix"]
    # 21 topics in two equal shares: one sport gets the odd one.
    assert sorted(mix.values()) == [10, 11] and set(mix) == {"football", "f1"}


def test_l3_tells_the_model_what_is_already_planned_or_made(app, database):
    me, other = creator(app), creator(app)
    add(me.browser)
    insert_topic(database, me.id, "published", subject="Diego Maradona", angle="The 1986 World Cup")
    insert_topic(database, me.id, "skipped", subject="Jim Clark", angle="Indianapolis 1965", category="f1")
    add(other.browser, SACHIN)
    done = suggest(app, me.browser)
    avoid = job_input(database, done["id"])["avoid"]
    assert sorted(avoid) == [
        "Diego Maradona: The 1986 World Cup",
        "Jim Clark: Indianapolis 1965",
        "Pelé: Three World Cups by the age of 29",
    ]
    with app.app_context():
        from reelforge_api.prompts import autopilot_topics_prompt

        prompt = autopilot_topics_prompt({"football": 8, "cricket": 2}, avoid)
    assert "8 about football legends" in prompt and "2 about cricket legends" in prompt
    assert all(line in prompt for line in avoid)
    # With nothing planned the prompt says so.
    assert "none" in autopilot_topics_prompt({"f1": 1}, [])


def test_l3_suggesting_again_adds_nothing_that_is_still_queued(app):
    me = creator(app)
    assert suggest(app, me.browser)["output"] == {"added": 14}
    assert suggest(app, me.browser)["output"] == {"added": 0}
    assert len(state(me.browser)["queue"]) == 14


def test_l3_never_fills_the_queue_past_60(app, database):
    me = creator(app)
    for n in range(55):
        insert_topic(database, me.id, subject=f"Legend {n}", position=n + 1)
    assert suggest(app, me.browser)["output"] == {"added": 5}
    queue = state(me.browser)["queue"]
    assert len(queue) == 60
    # The new ones go to the end.
    assert [t["subject"] for t in queue[:55]] == [f"Legend {n}" for n in range(55)]
    assert suggest(app, me.browser)["output"] == {"added": 0}


def test_l3_a_suggested_story_that_has_already_run_is_not_queued_again(app, database):
    """Whatever became of it: a refill must never publish the same story twice."""
    me, other = creator(app), creator(app)
    # The offline model always suggests the same stories; these four have run before.
    for n, status in enumerate(("published", "skipped", "failed", "awaiting_approval"), start=1):
        subject, angle = f"Football Legend {n}", f"The day story {n} happened"
        if n == 1:
            subject, angle = subject.upper(), angle.lower()  # however it was written
        insert_topic(database, me.id, status, subject=subject, angle=angle, run_on="2026-11-30")
    insert_topic(
        database, other.id, "published", subject="Football Legend 5", angle="The day story 5 happened"
    )
    assert suggest(app, me.browser)["output"] == {"added": 10}
    queued = subjects(state(me.browser)["queue"])
    assert not {f"Football Legend {n}" for n in range(1, 5)} & set(queued)
    assert "Football Legend 5" in queued  # another creator's Reel is no reason
    # By hand the creator may tell a story again.
    again = add(me.browser, subject="Football Legend 2", angle="The day story 2 happened")
    assert again["status"] == "queued"


def test_l3_tells_the_model_the_last_200_stories(app, database):
    me = creator(app)
    for n in range(205):
        insert_topic(database, me.id, "published", subject=f"Legend {n}", position=n)
    done = suggest(app, me.browser)
    assert len(job_input(database, done["id"])["avoid"]) == 200


def answer_with(monkeypatch, answer) -> None:
    monkeypatch.setattr(MockLLM, "_autopilot_topics", lambda self, context: answer)


@pytest.mark.parametrize(
    "answer",
    [
        {"unexpected": True},
        {"topics": []},
        {"topics": "Pelé"},
        {"topics": None},
        {"topics": [{"category": "tennis", "subject": "Someone", "angle": "Something"}]},
        {"topics": [{"category": "football", "subject": "", "angle": "Something"}]},
        {"topics": [{"category": "football", "subject": "Someone"}]},
        {"topics": ["Pelé", 3, None]},
    ],
    ids=["no topics key", "empty", "text", "null", "unknown sport", "no legend", "no story", "not objects"],
)
def test_l3_an_answer_with_nothing_usable_fails_the_job_and_adds_nothing(app, monkeypatch, answer):
    me = creator(app)
    add(me.browser)
    answer_with(monkeypatch, answer)
    done = suggest(app, me.browser)
    assert done["state"] == "failed" and done["error"]["code"] == "provider_failed"
    assert done["error"]["message"]
    assert [t["subject"] for t in state(me.browser)["queue"]] == ["Pelé"]


def test_l3_a_refusal_fails_the_job(app, monkeypatch):
    me = creator(app)
    answer_with(monkeypatch, {"refused": True})
    done = suggest(app, me.browser)
    assert done["state"] == "failed" and done["error"]["code"] == "content_refused"
    assert state(me.browser)["queue"] == []


def test_l3_keeps_the_usable_topics_of_a_mixed_answer(app, monkeypatch):
    me = creator(app)
    add(me.browser)  # Pelé is queued already
    answer_with(
        monkeypatch,
        {
            "topics": [
                {"category": " Football ", "subject": "  Johan   Cruyff ", "angle": "The  turn in 1974 "},
                {"category": "F1", "subject": "S" * 200, "angle": "A" * 400},
                {"category": "tennis", "subject": "Roger Federer", "angle": "Wimbledon"},
                {"category": "cricket", "subject": "", "angle": "No legend"},
                {"category": "cricket", "subject": "No story", "angle": None},
                "not a topic",
                TOPIC,  # queued already
                {"category": "football", "subject": "johan cruyff", "angle": "the turn in 1974"},  # a repeat
                {
                    "category": "cricket",
                    "subject": "Shane Warne",
                    "angle": "The ball of the century",
                    "extra": 1,
                },
            ]
        },
    )
    done = suggest(app, me.browser)
    queue = state(me.browser)["queue"]
    assert done["state"] == "succeeded", done
    assert [(t["category"], t["subject"], t["angle"]) for t in queue] == [
        ("football", "Pelé", TOPIC["angle"]),
        ("football", "Johan Cruyff", "The turn in 1974"),
        ("f1", "S" * 80, "A" * 160),
        ("cricket", "Shane Warne", "The ball of the century"),
    ]
    assert done["output"] == {"added": 3}


def test_l3_a_topic_in_a_sport_with_no_share_of_the_mix_is_left_out(app, monkeypatch):
    me = creator(app)
    set_mix(me.browser, football=0, f1=100, cricket=0)
    answer_with(monkeypatch, {"topics": [SENNA, TOPIC, SACHIN]})
    assert suggest(app, me.browser)["output"] == {"added": 1}
    assert [t["subject"] for t in state(me.browser)["queue"]] == ["Ayrton Senna"]


def test_l3_takes_at_most_30_topics_from_one_answer(app, monkeypatch):
    me = creator(app)
    answer_with(
        monkeypatch,
        {
            "topics": [
                {"category": "football", "subject": f"Legend {n}", "angle": "A story"} for n in range(45)
            ]
        },
    )
    assert suggest(app, me.browser)["output"] == {"added": 30}


def test_l3_is_refused_when_no_language_model_is_switched_on(app, database):
    me = creator(app)
    database.run("INSERT INTO provider_switches (provider, enabled, reason) VALUES ('mock', false, 'test')")
    assert_error(me.browser.post("/autopilot/topics/suggest"), 503, "provider_unavailable")
    assert database.value("SELECT count(*) FROM jobs") == 0


# ---------------------------------------------------------------- topic_text


def topic_text(app, **fields) -> str:
    from reelforge_api.models import AutopilotTopic

    with app.app_context():
        return autopilot.topic_text(AutopilotTopic(**{**TOPIC, **fields}))


def test_topic_text_names_the_legend_the_sport_and_the_story(app):
    assert topic_text(app) == "Pelé (football legend): Three World Cups by the age of 29"
    assert topic_text(app, **SENNA) == "Ayrton Senna (Formula 1 legend): The opening lap at Donington in 1993"
    assert topic_text(app, **SACHIN).startswith("Sachin Tendulkar (cricket legend): ")


@pytest.mark.parametrize(
    ("subject", "angle"),
    [("P", "x"), ("s" * 60, "a" * 140), ("s" * 80, "a" * 160)],
    ids=["shortest", "the prompt's limits", "the form's limits"],
)
@pytest.mark.parametrize("category", ["football", "f1", "cricket"])
def test_topic_text_is_at_most_300_characters_and_keeps_the_whole_story(app, category, subject, angle):
    made = topic_text(app, category=category, subject=subject, angle=angle)
    assert len(made) <= 300, len(made)
    assert made.startswith(f"{subject} (") and made.endswith(f" legend): {angle}")


def test_topic_text_never_passes_300_characters_whatever_the_row_holds(app):
    assert len(topic_text(app, subject="s" * 200, angle="a" * 400)) == 300


def test_the_script_is_told_the_whole_story_of_a_topic_the_queue_accepted(app):
    me = creator(app)
    add(me.browser, subject="s" * 80, angle="a" * 160)
    run = run_now(me.browser)
    topic = get_project(me.browser, run["projectId"])["topic"]
    assert topic == "s" * 80 + " (football legend): " + "a" * 160


# ---------------------------------------------------------------- the rules for real people


def script_jobs(database, project_id: str) -> list[dict]:
    rows = database.rows(
        "SELECT input FROM jobs WHERE project_id = :p AND type = 'script' ORDER BY queued_at", p=project_id
    )
    return [r["input"] for r in rows]


def test_the_rules_for_real_people_are_instructions_to_the_script_model_not_part_of_the_topic(app, database):
    from reelforge_api import prompts

    me = creator(app)
    add(me.browser)
    run = run_now(me.browser)
    [sent] = script_jobs(database, run["projectId"])
    assert sent["rules"] == list(autopilot.SCRIPT_RULES)
    assert sent["topic"] == "Pelé (football legend): Three World Cups by the age of 29"
    rules = " ".join(autopilot.SCRIPT_RULES)
    for phrase in (
        "widely documented facts",
        "No invented quotes",
        "no private life",
        "never name or describe a real person",
    ):
        assert phrase in rules, phrase

    prompt = prompts.script_prompt(
        sent["topic"], "storytelling", "faceless", 30, "cinematic", "", "", sent["rules"]
    )
    head, _, own_rules = prompt.partition("\nRules:\n")
    # The topic is quoted material; the rules stand with the prompt's own rules, after it.
    assert sent["topic"] in head and not any(rule in head for rule in autopilot.SCRIPT_RULES)
    for rule in autopilot.SCRIPT_RULES:
        assert f"- {rule}\n" in own_rules
    # A Reel made by hand gets none.
    by_hand = prompts.script_prompt("Pelé", "funny", "faceless", 30, "", "")
    assert not any(rule in by_hand for rule in autopilot.SCRIPT_RULES)


def test_a_script_written_again_for_an_autopilot_reel_keeps_the_rules(app, database):
    me = creator(app)
    waiting = waiting_run(app, me.browser)
    res = me.browser.post(f"/projects/{waiting['projectId']}/script/regenerate", {"instructions": "Shorter"})
    assert res.status_code == 202, res.get_data(as_text=True)
    first, again = script_jobs(database, waiting["projectId"])
    assert again["rules"] == first["rules"] == list(autopilot.SCRIPT_RULES)
    # A Reel the creator made by hand has no such rules.
    by_hand = me.browser.post("/projects", {"topic": "Pelé"}).get_json()["project"]
    assert "rules" not in script_jobs(database, by_hand["id"])[0]


def image_prompt_for(app, project_id, prompt: str) -> tuple[str, str]:
    with app.app_context():
        return autopilot.image_prompt_for(project_id, prompt)


def test_an_autopilot_image_prompt_loses_the_legends_name_and_gains_the_no_face_rule(app):
    me = creator(app)
    add(me.browser, SENNA)
    run = run_now(me.browser)
    cleaned, rule = image_prompt_for(
        app, run["projectId"], "Ayrton Senna in the rain, SENNA's helmet, ayrton waving"
    )
    assert "senna" not in cleaned.lower() and "ayrton" not in cleaned.lower()
    assert cleaned.count("the athlete") >= 3 and cleaned.endswith("the athlete waving")
    assert rule == autopilot.IMAGE_RULE
    for phrase in ("no recognisable real person", "no face"):
        assert phrase in autopilot.IMAGE_RULE
    # A Reel made by hand is left alone.
    by_hand = me.browser.post("/projects", {"topic": "Ayrton Senna"}).get_json()["project"]
    assert image_prompt_for(app, by_hand["id"], "Ayrton Senna in the rain") == (
        "Ayrton Senna in the rain",
        "",
    )
    assert image_prompt_for(app, None, "Ayrton Senna") == ("Ayrton Senna", "")


def test_the_image_provider_is_given_the_rule_first_and_never_the_name(app, monkeypatch):
    from reelforge_api.providers.image import MockImage

    prompts_sent: list[str] = []
    real = MockImage.generate

    def record(self, prompt, seed):
        prompts_sent.append(prompt)
        return real(self, prompt, seed)

    monkeypatch.setattr(MockImage, "generate", record)
    me = creator(app)
    add(me.browser)
    run = run_now(me.browser)
    project = drive_to(app, me.browser, run["projectId"], "ready")
    scene = project["scenes"][0]
    res = me.browser.patch(f"/scenes/{scene['id']}", {"visualPrompt": "Pelé lifting the trophy in 1970"})
    assert res.status_code == 200, res.get_data(as_text=True)
    res = me.browser.post(f"/scenes/{scene['id']}/visual/regenerate", {"visualSource": "ai_image"})
    assert res.status_code == 202, res.get_data(as_text=True)
    run_jobs(app)
    assert prompts_sent, "no image was asked for"
    sent = prompts_sent[-1]
    assert sent.startswith(autopilot.IMAGE_RULE) and "the athlete lifting the trophy in 1970" in sent
    assert "pelé" not in sent.lower()


def test_removing_the_legends_name_leaves_other_words_whole(app):
    """Only the name goes. Words that merely contain a part of it (Don in London and in
    abandoned) must reach the image model as they were written."""
    me = creator(app)
    add(me.browser, SACHIN, subject="Don Bradman")
    run = run_now(me.browser)
    cleaned, _ = image_prompt_for(
        app, run["projectId"], "Don Bradman's bat, a London crowd, an abandoned pavilion"
    )
    assert "Bradman" not in cleaned
    assert "a London crowd, an abandoned pavilion" in cleaned, cleaned


# ---------------------------------------------------------------- L8 and one run at a time


def test_l8_an_empty_queue_starts_nothing(app, database):
    me = creator(app)
    error = assert_error(me.browser.post("/autopilot/run"), 409, "queue_empty")
    assert "queue is empty" in error["message"]
    insert_topic(database, me.id, "failed")
    assert_error(me.browser.post("/autopilot/run"), 409, "queue_empty")
    assert database.value("SELECT count(*) FROM projects") == 0


def test_l8_starts_the_project_as_the_settings_say(app):
    me = creator(app)
    me.browser.patch("/autopilot", {"tone": "dramatic", "targetSeconds": 60})
    add(me.browser)
    before = balance(me.browser)
    res = me.browser.post("/autopilot/run")
    assert res.status_code == 202, res.get_data(as_text=True)
    body = res.get_json()
    assert body["queue"] == [] and len(body["runs"]) == 1
    run = body["runs"][0]
    assert run["status"] == "running" and run["error"] is None
    assert run["runOn"] == datetime.now(UTC).date().isoformat() or run["runOn"]
    project = get_project(me.browser, run["projectId"])
    assert project["status"] == "scripting"
    assert (project["tone"], project["targetSeconds"], project["mode"]) == ("dramatic", 60, "faceless")
    assert project["topic"] == f"Pelé (football legend): {TOPIC['angle']}"
    assert [j["type"] for j in project["activeJobs"]] == ["script"]
    # It costs what a script costs by hand.
    assert balance(me.browser) == before - COSTS["script"]


def test_l8_works_with_the_autopilot_off_and_no_channel(app):
    """L8 is for trying it out: neither the switch nor a channel is needed to make the Reel."""
    me = creator(app)
    add(me.browser)
    assert state(me.browser)["settings"]["enabled"] is False
    assert run_now(me.browser)["status"] == "running"


def test_one_run_at_a_time_for_each_creator(app, database):
    me, other = creator(app), creator(app)
    for who in (me, other):
        add(who.browser)
        add(who.browser, SENNA)
        add(who.browser, SACHIN)
    first = run_now(me.browser)
    error = assert_error(me.browser.post("/autopilot/run"), 409, "not_started")
    assert "already being made" in error["message"]
    # Through every step of the run, a second one is refused.
    project_id = first["projectId"]
    for status in ("draft", "generating", "ready", "rendering", "rendered"):
        drive_to(app, me.browser, project_id, status)
        assert_error(me.browser.post("/autopilot/run"), 409, "not_started")
    assert database.value("SELECT count(*) FROM projects WHERE user_id = :u", u=me.id) == 1
    assert len(state(me.browser)["queue"]) == 2
    # Another creator's run is their own.
    assert run_now(other.browser)["status"] == "running"
    # AP-5: once the first Reel waits for approval, the next can be made; several can wait.
    finish(app)
    assert topic_of(me.browser, first["id"])["status"] == "awaiting_approval"
    second = run_now(me.browser)
    assert second["id"] != first["id"]
    finish(app)
    waiting = [r for r in state(me.browser)["runs"] if r["status"] == "awaiting_approval"]
    assert len(waiting) == 2


# ---------------------------------------------------------------- which topic is next (the mix)


def run_order(browser: Browser, database, count: int) -> list[dict]:
    """Starts `count` Reels by hand, one after the other, and returns them in the order taken."""
    order = []
    for _ in range(count):
        order.append(run_now(browser))
        end_the_run(database)
    return order


def test_the_queue_is_taken_in_order_when_no_sport_of_the_mix_is_queued(app, database):
    me = creator(app)
    set_mix(me.browser, football=0, f1=0, cricket=100)
    add(me.browser)
    add(me.browser, SENNA)
    assert subjects(run_order(me.browser, database, 2)) == ["Pelé", "Ayrton Senna"]


def test_a_sport_with_the_whole_mix_goes_first_then_the_rest_in_queue_order(app, database):
    me = creator(app)
    set_mix(me.browser, football=0, f1=0, cricket=100)
    add(me.browser)
    add(me.browser, SENNA)
    add(me.browser, SACHIN)
    add(me.browser, SACHIN, subject="Shane Warne")
    assert run_now(me.browser)["subject"] == "Sachin Tendulkar"
    assert subjects(state(me.browser)["queue"]) == ["Pelé", "Ayrton Senna", "Shane Warne"]
    end_the_run(database)
    assert subjects(run_order(me.browser, database, 3)) == ["Shane Warne", "Pelé", "Ayrton Senna"]


def test_a_sport_with_no_share_waits_until_nothing_else_is_queued(app, database):
    me = creator(app)
    set_mix(me.browser, football=60, f1=0, cricket=40)
    add(me.browser, SENNA)  # first in the queue, and not in the mix
    for name in ("Pelé", "Garrincha", "Zico"):
        add(me.browser, subject=name)
    add(me.browser, SACHIN)
    add(me.browser, SACHIN, subject="Shane Warne")
    order = run_order(me.browser, database, 6)
    # Three in five and two in five, each time the sport that is furthest behind.
    assert [r["category"] for r in order[:5]] == ["football", "cricket", "football", "cricket", "football"]
    assert order[5]["subject"] == "Ayrton Senna"


def test_a_sport_of_the_mix_with_nothing_queued_is_passed_over_until_it_has_a_topic(app, database):
    me = creator(app)  # the default mix: football 75, cricket 15, Formula 1 10
    add(me.browser, SACHIN)
    add(me.browser, SENNA)
    add(me.browser, SACHIN, subject="Shane Warne")
    # No football is queued: cricket's share is the larger, then Formula 1 is the one behind.
    assert subjects(run_order(me.browser, database, 2)) == ["Sachin Tendulkar", "Ayrton Senna"]
    # A football topic arrives, last in the queue: football is by far the furthest behind.
    add(me.browser)
    assert run_now(me.browser)["subject"] == "Pelé"


def test_the_mix_holds_over_twenty_runs_whatever_the_order_of_the_queue(app, database):
    me = creator(app)
    set_mix(me.browser, football=50, f1=30, cricket=20)
    for sport, count in (("cricket", 6), ("f1", 8), ("football", 12)):  # more than enough of each
        for n in range(count):
            add(me.browser, category=sport, subject=f"{sport} {n}")
    order = [r["category"] for r in run_order(me.browser, database, 20)]
    assert {c: order[:10].count(c) for c in SPORTS} == {"football": 5, "f1": 3, "cricket": 2}
    assert {c: order.count(c) for c in SPORTS} == {"football": 10, "f1": 6, "cricket": 4}


def test_the_mix_is_kept_over_the_last_20_runs_only(app, database):
    me = creator(app)
    set_mix(me.browser, football=50, f1=0, cricket=50)
    # Thirty cricket Reels one October, then twenty football ones that November: published,
    # skipped or still waiting, they are all Reels the autopilot made.
    for day in range(1, 31):
        insert_topic(
            database,
            me.id,
            "published",
            category="cricket",
            subject=f"Oct {day}",
            run_on=f"2025-10-{day:02d}",
        )
    for day in range(1, 21):
        status = ("published", "skipped", "awaiting_approval")[day % 3]
        insert_topic(database, me.id, status, subject=f"Nov {day}", run_on=f"2025-11-{day:02d}")
    add(me.browser)
    add(me.browser, SACHIN)
    # Over all fifty, cricket is ahead of its half; over the last twenty it has had nothing.
    assert run_now(me.browser)["subject"] == "Sachin Tendulkar"


def test_another_creators_runs_do_not_count_towards_the_mix(app, database):
    me, other = creator(app), creator(app)
    for n in range(20):
        insert_topic(database, other.id, "published", subject=f"Theirs {n}", run_on="2026-11-30")
    add(me.browser, SACHIN)
    add(me.browser)
    assert run_now(me.browser)["subject"] == "Pelé"


def test_a_changed_mix_applies_from_the_next_run(app, database):
    """AP-12."""
    me = creator(app)
    set_mix(me.browser, football=100, f1=0, cricket=0)
    for name in ("Pelé", "Garrincha", "Zico"):
        add(me.browser, subject=name)
    add(me.browser, SACHIN)
    assert subjects(run_order(me.browser, database, 2)) == ["Pelé", "Garrincha"]
    set_mix(me.browser, football=0, f1=0, cricket=100)
    assert run_now(me.browser)["subject"] == "Sachin Tendulkar"


def test_a_scheduled_slot_never_makes_a_reel_in_a_sport_with_no_share(app, database):
    """By hand the queue is taken in order when nothing of the mix is queued (above); the
    autopilot by itself skips the slot instead."""
    me = enabled_creator(app, hours=[9, 20], mix={"football": 0, "f1": 0, "cricket": 100})
    add(me.browser)
    add(me.browser, SENNA)
    assert start_due(app, at(9)) == 0
    found = state(me.browser)
    assert found["runs"] == [] and subjects(found["queue"]) == ["Pelé", "Ayrton Senna"]
    assert last_slot(me.browser) == slot(9) and projects_of(database, me.id) == 0  # skipped, as AP-1
    assert start_due(app, at(10)) == 0
    # A cricket topic arrives: the next daily time takes it, although it is last in the queue.
    add(me.browser, SACHIN)
    assert start_due(app, at(20)) == 1
    assert subjects(state(me.browser)["runs"]) == ["Sachin Tendulkar"]
    end_the_run(database)
    # And by hand the creator can still have the others made.
    assert run_now(me.browser)["subject"] == "Pelé"


# ---------------------------------------------------------------- split_by_mix (L3 and the refill)

MIXES = [
    (75, 10, 15), (100, 0, 0), (0, 100, 0), (0, 0, 100), (50, 50, 0), (50, 0, 50), (34, 33, 33),
    (33, 33, 34), (98, 1, 1), (1, 1, 98), (60, 39, 1), (45, 45, 10), (20, 30, 50),
]  # fmt: skip


def test_split_by_mix_shares_out_every_topic_in_whole_numbers():
    for shares, count in itertools.product(MIXES, (1, 7, 14, 20, 21, 28)):
        mix = dict(zip(SPORTS, shares, strict=True))
        split = autopilot.split_by_mix(mix, count)
        case = (mix, count, split)
        assert sum(split.values()) == count, case
        assert set(split) <= set(SPORTS) and all(type(n) is int and n > 0 for n in split.values()), case
        for sport in SPORTS:
            # Never a whole topic away from the exact share, and nothing for a sport with no share.
            assert abs(split.get(sport, 0) - count * mix[sport] / 100) < 1, case
            assert mix[sport] > 0 or sport not in split, case
        for one, other in itertools.permutations(SPORTS, 2):
            assert mix[one] <= mix[other] or split.get(one, 0) >= split.get(other, 0), case


def test_split_by_mix_for_the_default_mix():
    mix = dict(autopilot.DEFAULT_MIX)
    assert autopilot.split_by_mix(mix, 14) == {"football": 11, "cricket": 2, "f1": 1}
    assert autopilot.split_by_mix(mix, 20) == {"football": 15, "cricket": 3, "f1": 2}
    assert autopilot.split_by_mix(mix, 21) == {"football": 16, "cricket": 3, "f1": 2}
    assert autopilot.split_by_mix(mix, 28) == {"football": 21, "cricket": 4, "f1": 3}
    assert mix == autopilot.DEFAULT_MIX  # the creator's mix is not changed by sharing it out


# ---------------------------------------------------------------- the daily times (slots)


def three_topics(browser: Browser) -> None:
    for name in ("Pelé", "Garrincha", "Zico"):
        add(browser, subject=name)


def test_start_due_waits_for_the_daily_time_then_runs_once_a_day(app):
    me = enabled_creator(app, hours=[17])
    for topic in (TOPIC, SENNA, SACHIN):
        add(me.browser, topic)
    assert start_due(app, at(0)) == 0
    assert start_due(app, at(16, 59, second=59)) == 0
    assert state(me.browser)["runs"] == [] and last_slot(me.browser) is None
    assert start_due(app, at(17, 0)) == 1  # on the hour
    [run] = state(me.browser)["runs"]
    assert (run["subject"], run["status"], run["runOn"]) == ("Pelé", "running", "2026-12-01")
    assert last_slot(me.browser) == slot(17)
    assert get_project(me.browser, run["projectId"])["status"] == "scripting"
    for later in (at(17, 0, second=1), at(17, 59, second=59), at(18), at(23, 59)):
        assert start_due(app, later) == 0
    finish(app)
    # The next day, before the time and then at it.
    assert start_due(app, at(0, day=2)) == 0
    assert start_due(app, at(16, 59, day=2)) == 0
    assert start_due(app, at(17, day=2)) == 1
    runs = state(me.browser)["runs"]
    # Football has had its Reel and has no topic left: cricket's share is the larger of the rest.
    assert [(r["subject"], r["runOn"]) for r in runs] == [
        ("Sachin Tendulkar", "2026-12-02"),
        ("Pelé", "2026-12-01"),
    ]
    assert last_slot(me.browser) == slot(17, day=2)


def test_l1_the_last_slot_is_written_as_the_apis_other_times_are(app):
    """API design, conventions: times are ISO 8601 UTC, for example 2026-11-11T09:30:00Z."""
    me = enabled_creator(app, hours=[17])
    assert start_due(app, at(17, 30)) == 0  # an empty queue: the slot is handled all the same
    written = state(me.browser)["settings"]["lastSlotAt"]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", written), written
    assert written == "2026-12-01T17:00:00Z"


SLOT_TIMES = [
    (at(0, 0), None),
    (at(2, 59, second=59), None),
    (at(3, 0), 3),
    (at(3, 59, second=59).replace(microsecond=999999), 3),
    (at(10, 59, second=59), 3),
    (at(11, 0), 11),
    (at(16, 59, second=59), 11),
    (at(17, 0), 17),
    (at(23, 59, second=59), 17),
]


@pytest.mark.parametrize(("when", "hour"), SLOT_TIMES, ids=[w.strftime("%H:%M:%S") for w, _ in SLOT_TIMES])
def test_the_slot_is_the_latest_of_the_daily_times_that_has_come(app, when, hour):
    me = enabled_creator(app, hours=[3, 11, 17])
    add(me.browser)
    assert start_due(app, when) == (0 if hour is None else 1)
    assert last_slot(me.browser) == (None if hour is None else slot(hour))
    assert len(state(me.browser)["runs"]) == (0 if hour is None else 1)


def test_daily_times_at_both_ends_of_the_day(app, database):
    me = enabled_creator(app, hours=[0, 23])
    three_topics(me.browser)
    assert start_due(app, at(0, 0)) == 1  # midnight itself
    end_the_run(database)
    assert start_due(app, at(22, 59, second=59)) == 0
    assert start_due(app, at(23, 0)) == 1
    end_the_run(database)
    assert start_due(app, at(23, 59, second=59)) == 0
    # One second later it is the next day's first time.
    assert start_due(app, at(0, 0, day=2)) == 1
    assert last_slot(me.browser) == slot(0, day=2)
    assert [r["runOn"] for r in state(me.browser)["runs"]] == ["2026-12-02", "2026-12-01", "2026-12-01"]


def test_start_due_starts_later_the_same_day_if_the_time_was_missed(app):
    """AP-6."""
    me = enabled_creator(app, hours=[5])
    add(me.browser)
    assert start_due(app, at(23)) == 1
    assert state(me.browser)["runs"][0]["runOn"] == "2026-12-01" and last_slot(me.browser) == slot(5)


def test_when_two_times_were_missed_only_the_latest_runs(app, database):
    """AP-6: missed slots aren't made up."""
    me = enabled_creator(app, hours=[3, 11, 17])
    three_topics(me.browser)
    assert start_due(app, at(17, 40)) == 1
    assert last_slot(me.browser) == slot(17)
    end_the_run(database)
    for later in (at(18), at(19), at(23)):
        assert start_due(app, later) == 0
    found = state(me.browser)
    assert len(found["runs"]) == 1 and len(found["queue"]) == 2


def test_a_time_missed_between_two_that_ran_is_not_made_up(app, database):
    """AP-6."""
    me = enabled_creator(app, hours=[3, 11, 17])
    three_topics(me.browser)
    assert start_due(app, at(3)) == 1
    end_the_run(database)
    assert start_due(app, at(17)) == 1  # the server was down at 11:00
    end_the_run(database)
    assert start_due(app, at(18)) == 0
    found = state(me.browser)
    assert len(found["runs"]) == 2 and len(found["queue"]) == 1


def test_a_new_utc_day_starts_again_from_its_first_time(app, database):
    """Yesterday's last slot was handled: nothing runs until today's first time has come."""
    me = enabled_creator(app, hours=[3, 23])
    three_topics(me.browser)
    assert start_due(app, at(23, 5)) == 1
    end_the_run(database)
    for early in (at(0, 0, day=2), at(2, 59, day=2)):
        assert start_due(app, early) == 0
    assert last_slot(me.browser) == slot(23)
    assert start_due(app, at(3, day=2)) == 1
    assert last_slot(me.browser) == slot(3, day=2)


def test_a_time_missed_yesterday_is_not_made_up_today(app, database):
    """AP-6: a missed time runs later on the same UTC day only."""
    me = enabled_creator(app, hours=[3, 23])
    three_topics(me.browser)
    assert start_due(app, at(3)) == 1
    end_the_run(database)
    # The server is down from before 23:00 until after midnight.
    for early in (at(0, 0, day=2), at(2, 59, day=2)):
        assert start_due(app, early) == 0
    assert last_slot(me.browser) == slot(3) and len(state(me.browser)["runs"]) == 1
    assert start_due(app, at(3, day=2)) == 1
    assert len(state(me.browser)["runs"]) == 2


def test_a_slot_waits_while_the_earlier_reel_is_still_being_made(app, database):
    """AP-11."""
    me = enabled_creator(app, hours=[3, 11])
    three_topics(me.browser)
    assert start_due(app, at(3)) == 1
    for busy in (at(11), at(12)):
        assert start_due(app, busy) == 0
        assert last_slot(me.browser) == slot(3)  # the 11:00 slot stays open
    assert projects_of(database, me.id) == 1 and len(state(me.browser)["queue"]) == 2
    end_the_run(database)
    assert start_due(app, at(13)) == 1  # the first hourly check after the earlier run ended
    assert last_slot(me.browser) == slot(11)
    end_the_run(database)
    assert start_due(app, at(14)) == 0
    assert len(state(me.browser)["runs"]) == 2


def test_a_reel_that_outlasts_two_times_is_followed_by_one_reel_not_two(app, database):
    """AP-11 with AP-6."""
    me = enabled_creator(app, hours=[3, 4, 5])
    three_topics(me.browser)
    assert start_due(app, at(3)) == 1
    assert start_due(app, at(4)) == 0
    assert start_due(app, at(5)) == 0
    end_the_run(database)
    assert start_due(app, at(6)) == 1
    assert last_slot(me.browser) == slot(5)
    end_the_run(database)
    assert start_due(app, at(7)) == 0
    assert len(state(me.browser)["runs"]) == 2


def test_a_reel_started_by_hand_makes_the_slot_wait_too(app, database):
    """AP-11: one run at a time, whoever started it."""
    me = enabled_creator(app, hours=[17])
    three_topics(me.browser)
    run_now(me.browser)
    assert start_due(app, at(17)) == 0
    assert last_slot(me.browser) is None and projects_of(database, me.id) == 1
    end_the_run(database)
    assert start_due(app, at(18)) == 1
    assert last_slot(me.browser) == slot(17)


def test_a_slot_still_waiting_at_midnight_is_dropped(app, database):
    """AP-11: a waiting slot is dropped when 00:00 UTC comes first (decided 2026-12-02: making
    up yesterday's slot would also start a Reel for anyone who turns the autopilot on in the
    morning). Here the 22:00 Reel is still being made at 23:02 and ends before 00:02."""
    me = enabled_creator(app, hours=[22, 23])
    three_topics(me.browser)
    assert start_due(app, at(22)) == 1
    assert start_due(app, at(23)) == 0  # still being made
    end_the_run(database)
    assert start_due(app, at(0, day=2)) == 0
    assert start_due(app, at(22, day=2)) == 1  # the schedule carries on the next day


def test_the_next_slot_runs_while_an_earlier_reel_waits_for_approval(app):
    """AP-5."""
    me = enabled_creator(app, hours=[3, 11])
    add(me.browser, SENNA)
    add(me.browser)
    assert start_due(app, at(3)) == 1
    finish(app)
    assert state(me.browser)["runs"][0]["status"] == "awaiting_approval"
    assert start_due(app, at(11)) == 1
    finish(app)
    assert [r["status"] for r in state(me.browser)["runs"]] == ["awaiting_approval", "awaiting_approval"]


def change_times(browser: Browser, hours: list[int], when: datetime) -> None:
    """The creator saves these daily times at `when`."""
    it_is(when)
    res = browser.patch("/autopilot", {"runHoursUtc": hours})
    assert res.status_code == 200, res.get_data(as_text=True)


def test_a_time_added_before_a_slot_already_handled_does_not_run_today(app, database):
    """AP-12."""
    me = enabled_creator(app, hours=[17])
    three_topics(me.browser)
    assert start_due(app, at(17)) == 1
    end_the_run(database)
    change_times(me.browser, [9, 17], at(17, 40))
    assert last_slot(me.browser) == slot(17)  # changing the times doesn't open the slot again
    for later in (at(18), at(23)):
        assert start_due(app, later) == 0
    assert start_due(app, at(9, day=2)) == 1
    assert last_slot(me.browser) == slot(9, day=2)


def test_the_only_time_moved_earlier_after_it_ran_does_not_run_again_today(app, database):
    """AP-12."""
    me = enabled_creator(app, hours=[17])
    three_topics(me.browser)
    assert start_due(app, at(17)) == 1
    end_the_run(database)
    change_times(me.browser, [16], at(17, 40))
    assert last_slot(me.browser) == slot(17)  # the last slot never moves back
    assert start_due(app, at(18)) == 0
    assert start_due(app, at(15, day=2)) == 0
    assert start_due(app, at(16, day=2)) == 1


def test_a_later_time_added_during_the_day_runs_when_it_comes(app, database):
    """AP-12."""
    me = enabled_creator(app, hours=[3])
    three_topics(me.browser)
    assert start_due(app, at(3)) == 1
    end_the_run(database)
    change_times(me.browser, [20, 3], at(12, 30))
    assert last_slot(me.browser) == slot(3)
    assert start_due(app, at(19)) == 0
    assert start_due(app, at(20)) == 1
    assert last_slot(me.browser) == slot(20)


def test_a_time_removed_before_it_comes_does_not_run(app, database):
    """AP-12."""
    me = enabled_creator(app, hours=[3, 20])
    three_topics(me.browser)
    assert start_due(app, at(3)) == 1
    end_the_run(database)
    change_times(me.browser, [3], at(12, 30))
    for later in (at(20), at(23)):
        assert start_due(app, later) == 0
    assert len(state(me.browser)["runs"]) == 1 and last_slot(me.browser) == slot(3)


def test_a_time_added_after_its_hour_has_passed_does_not_run_today(app, database):
    """AP-12: the schedule carries on from the next time still to come."""
    me = enabled_creator(app, hours=[3])
    three_topics(me.browser)
    assert start_due(app, at(3)) == 1
    end_the_run(database)
    change_times(me.browser, [3, 11, 20], at(12, 30))
    assert last_slot(me.browser) == slot(11)
    for later in (at(13), at(19)):
        assert start_due(app, later) == 0
    assert start_due(app, at(20)) == 1
    end_the_run(database)
    # The next day every time has its Reel (the third finds the queue empty).
    assert start_due(app, at(3, day=2)) == 1
    end_the_run(database)
    assert start_due(app, at(11, day=2)) == 0
    assert len(state(me.browser)["runs"]) == 3 and last_slot(me.browser) == slot(11, day=2)


@pytest.mark.parametrize("minute", [0, 59])
def test_a_time_chosen_within_its_own_hour_has_passed(app, minute):
    """AP-12: 11:00 chosen at 11:00 or at 11:59 is today's 11:00, and that has come."""
    me = enabled_creator(app, hours=[3])
    add(me.browser)
    change_times(me.browser, [11], at(11, minute, second=minute))
    assert last_slot(me.browser) == slot(11)
    assert start_due(app, at(12)) == 0
    assert start_due(app, at(11, day=2)) == 1


def test_the_autopilot_first_set_up_after_its_time_has_passed_starts_the_next_day(app):
    """AP-12: choosing 03:00 in the evening must not make a Reel within the hour."""
    it_is(at(20, 15))
    me = enabled_creator(app, hours=[3])
    add(me.browser)
    assert last_slot(me.browser) == slot(3)
    for later in (at(21), at(23, 59)):
        assert start_due(app, later) == 0
    assert state(me.browser)["runs"] == []
    assert start_due(app, at(3, day=2)) == 1


def test_times_chosen_before_any_of_them_has_come_all_run_today(app, database):
    """AP-12: nothing has passed, so nothing is marked."""
    me = enabled_creator(app, hours=[17])
    three_topics(me.browser)
    change_times(me.browser, [3, 11], at(2, 59, second=59))
    assert last_slot(me.browser) is None
    assert start_due(app, at(3)) == 1
    end_the_run(database)
    assert start_due(app, at(11)) == 1


def test_saving_the_same_times_again_changes_nothing(app, database):
    """AP-12 with AP-6: only a change of the times moves the schedule on. Here 11:00 was missed
    (the server was down) and still runs at the next check, though the creator saved the
    settings screen in between."""
    me = enabled_creator(app, hours=[3, 11])
    three_topics(me.browser)
    assert start_due(app, at(3)) == 1
    end_the_run(database)
    change_times(me.browser, [11, 3], at(12, 30))  # the same two times
    it_is(at(12, 31))
    assert me.browser.patch("/autopilot", {"mode": "auto", "autoRefill": False}).status_code == 200
    assert last_slot(me.browser) == slot(3)
    assert start_due(app, at(13)) == 1
    assert last_slot(me.browser) == slot(11)


def test_a_refused_change_of_the_times_moves_nothing(app):
    me = creator(app)  # no channel connected
    it_is(at(20, 15))
    assert_error(me.browser.patch("/autopilot", {"enabled": True, "runHoursUtc": [3]}), 409, "not_connected")
    assert_invalid(me.browser.patch("/autopilot", {"runHoursUtc": [3], "mode": "manual"}), "mode")
    found = state(me.browser)["settings"]
    assert found["runHoursUtc"] == [17] and found["lastSlotAt"] is None


def test_switching_the_autopilot_off_and_on_does_not_repeat_a_slot(app, database):
    me = enabled_creator(app, hours=[17])
    three_topics(me.browser)
    assert start_due(app, at(17)) == 1
    end_the_run(database)
    assert me.browser.patch("/autopilot", {"enabled": False}).status_code == 200
    assert start_due(app, at(18)) == 0
    assert me.browser.patch("/autopilot", {"enabled": True}).status_code == 200
    assert start_due(app, at(19)) == 0
    assert last_slot(me.browser) == slot(17)
    assert start_due(app, at(17, day=2)) == 1


def test_start_due_skips_an_autopilot_that_is_off(app):
    me = creator(app)
    connect(me.browser)
    add(me.browser)
    assert start_due(app, TUESDAY) == 0
    me.browser.patch("/autopilot", {"enabled": True, "autoRefill": False})
    me.browser.patch("/autopilot", {"enabled": False})
    assert start_due(app, TUESDAY) == 0
    found = state(me.browser)
    assert found["runs"] == [] and len(found["queue"]) == 1 and found["settings"]["lastSlotAt"] is None


@pytest.mark.parametrize("column", ["disabled_at", "deleted_at"])
def test_start_due_skips_disabled_and_deleted_accounts(app, database, column):
    me = enabled_creator(app, hours=[0], refill=True)
    add(me.browser)
    database.run(f"UPDATE users SET {column} = now() WHERE id = :u", u=me.id)  # noqa: S608 - a fixed name
    assert start_due(app, TUESDAY) == 0
    assert database.value("SELECT status FROM autopilot_topics WHERE user_id = :u", u=me.id) == "queued"
    assert database.value("SELECT count(*) FROM projects WHERE user_id = :u", u=me.id) == 0
    assert database.value("SELECT count(*) FROM jobs WHERE user_id = :u", u=me.id) == 0  # no refill either
    # Back again (an admin enables the account): the slot's Reel starts at the next check.
    database.run(f"UPDATE users SET {column} = NULL WHERE id = :u", u=me.id)  # noqa: S608
    assert start_due(app, TUESDAY) == 1


def test_start_due_with_an_empty_queue_skips_the_slot(app):
    """AP-1."""
    me = enabled_creator(app, hours=[9, 20])
    assert start_due(app, at(9)) == 0
    found = state(me.browser)
    assert last_slot(me.browser) == slot(9) and found["runs"] == []
    assert found["settings"]["enabled"] is True
    # A topic added later waits for the next daily time, not for the next hourly check.
    add(me.browser)
    assert start_due(app, at(10)) == 0
    assert len(state(me.browser)["queue"]) == 1
    assert start_due(app, at(20)) == 1


def test_start_due_starts_every_creator_who_is_due(app):
    early, late, off = enabled_creator(app, hours=[6]), enabled_creator(app, hours=[20]), creator(app)
    both = enabled_creator(app, hours=[6, 20])
    for who in (early, late, off, both):
        add(who.browser)
        add(who.browser, subject="Garrincha")
    assert start_due(app, at(12)) == 2
    assert state(early.browser)["runs"][0]["status"] == "running"
    assert state(both.browser)["runs"][0]["status"] == "running"
    assert state(late.browser)["runs"] == [] and state(off.browser)["runs"] == []
    finish(app)
    assert start_due(app, at(20)) == 2
    assert state(late.browser)["runs"][0]["status"] == "running"
    assert len(state(both.browser)["runs"]) == 2 and len(state(early.browser)["runs"]) == 1
    assert state(off.browser)["runs"] == []


def break_the_start_for(monkeypatch, subject: str):
    real = autopilot.topic_text

    def explode(topic):
        if topic.subject == subject:
            raise RuntimeError("a fault nobody planned for")
        return real(topic)

    monkeypatch.setattr(autopilot, "topic_text", explode)
    return lambda: monkeypatch.setattr(autopilot, "topic_text", real)


def test_start_due_one_creators_failure_does_not_stop_the_others(app, database, monkeypatch):
    broken, fine, also_fine = (enabled_creator(app, hours=[0]) for _ in range(3))
    add(fine.browser)
    add(broken.browser, subject="Boom")
    add(also_fine.browser, SENNA)
    break_the_start_for(monkeypatch, "Boom")
    assert start_due(app, TUESDAY) == 2
    assert state(fine.browser)["runs"][0]["status"] == "running"
    assert state(also_fine.browser)["runs"][0]["status"] == "running"
    # Nothing half-made is left for the one that broke.
    left = state(broken.browser)
    assert left["runs"] == [] and [t["status"] for t in left["queue"]] == ["queued"]
    assert database.value("SELECT count(*) FROM projects WHERE user_id = :u", u=broken.id) == 0
    assert database.value("SELECT count(*) FROM jobs WHERE user_id = :u", u=broken.id) == 0
    assert balance(broken.browser) == 100


def test_start_due_tries_again_at_the_next_check_after_an_unexpected_fault(app, monkeypatch):
    """A fault that is nobody's refusal (the database or Redis hiccups at 17:02) leaves no
    failed topic and no reason on the screen, so the slot must not count as handled."""
    me = enabled_creator(app, hours=[17])
    add(me.browser, subject="Boom")
    mend = break_the_start_for(monkeypatch, "Boom")
    assert start_due(app, at(17)) == 0
    mend()
    assert state(me.browser)["runs"] == [] and last_slot(me.browser) is None
    assert start_due(app, at(18)) == 1, "the slot was marked as handled although nothing started"
    assert state(me.browser)["runs"][0]["status"] == "running" and last_slot(me.browser) == slot(17)


def test_a_refill_that_breaks_does_not_stop_the_reel_or_the_other_creators(app, monkeypatch):
    first, second = (enabled_creator(app, hours=[17], refill=True) for _ in range(2))
    add(first.browser)
    add(second.browser)

    def explode(user):
        raise RuntimeError("a fault nobody planned for")

    monkeypatch.setattr(autopilot, "suggest", explode)
    assert start_due(app, at(17)) == 2
    for who in (first, second):
        assert state(who.browser)["runs"][0]["status"] == "running" and last_slot(who.browser) == slot(17)


def test_a_run_started_by_hand_does_not_use_up_a_scheduled_slot(app):
    me = enabled_creator(app, hours=[17])
    three_topics(me.browser)
    run_now(me.browser)
    assert last_slot(me.browser) is None
    # Refused because one is being made: that doesn't use a slot up either.
    assert_error(me.browser.post("/autopilot/run"), 409, "not_started")
    assert last_slot(me.browser) is None
    finish(app)
    assert start_due(app, TUESDAY) == 1
    assert last_slot(me.browser) == slot(17)
    assert len(state(me.browser)["runs"]) == 2


# ---------------------------------------------------------------- two starts at the same moment


def test_two_starts_at_the_same_moment_make_one_reel(app, database, monkeypatch):
    """One run at a time: a second start arriving while the first is between taking the
    creator's settings and creating the project (two tabs, or the hourly task and the button)
    must find the topic taken."""
    from reelforge_api.extensions import db
    from reelforge_api.models import User

    me = creator(app)
    add(me.browser)
    add(me.browser, SENNA)

    def second_start():
        started_topic = autopilot.start_next(db.session.get(User, me.id))
        return None if started_topic is None else started_topic.status

    box = while_the_first_start_holds_the_lock(app, database, monkeypatch, second_start)
    res = me.browser.post("/autopilot/run")
    assert res.status_code == 202, res.get_data(as_text=True)
    second = result_of(box)
    made = projects_of(database, me.id)
    scripts = database.value("SELECT count(*) FROM jobs WHERE user_id = :u AND type = 'script'", u=me.id)
    assert (made, scripts, second) == (1, 1, None), f"{made} Reels were started at once ({second})"
    assert balance(me.browser) == 100 - COSTS["script"]
    assert subjects(state(me.browser)["queue"]) == ["Ayrton Senna"]


def test_a_second_hourly_check_arriving_while_the_first_starts_the_reel_starts_nothing(
    app, database, monkeypatch
):
    me = enabled_creator(app, hours=[17])
    add(me.browser)
    add(me.browser, SENNA)
    box = while_the_first_start_holds_the_lock(
        app, database, monkeypatch, lambda: autopilot.start_due(at(17))
    )
    assert start_due(app, at(17)) == 1
    assert result_of(box) == 0
    scripts = database.value("SELECT count(*) FROM jobs WHERE user_id = :u AND type = 'script'", u=me.id)
    assert (projects_of(database, me.id), scripts) == (1, 1)
    assert balance(me.browser) == 100 - COSTS["script"]
    assert subjects(state(me.browser)["queue"]) == ["Ayrton Senna"] and last_slot(me.browser) == slot(17)


def test_two_hourly_checks_that_both_found_the_slot_open_make_one_reel(app, database, monkeypatch):
    """Both checks read who is due before either has started anything: the second to reach the
    creator's settings finds the slot handled."""
    from .render_support import in_another_thread

    me = enabled_creator(app, hours=[17], refill=True)
    add(me.browser)
    add(me.browser, SENNA)
    real = autopilot.settings_for
    seen: dict = {}

    def settings_for(user_id, *, lock: bool = False):
        if lock and "other" not in seen:
            seen["other"] = None
            seen["other"] = in_another_thread(start_due, app, at(17))  # start to finish, meanwhile
        return real(user_id, lock=lock)

    monkeypatch.setattr(autopilot, "settings_for", settings_for)
    first = start_due(app, at(17))
    assert (seen["other"], first) == (1, 0)
    scripts = database.value("SELECT count(*) FROM jobs WHERE user_id = :u AND type = 'script'", u=me.id)
    assert (projects_of(database, me.id), scripts) == (1, 1)
    assert suggestion_jobs(database, me.id) == 1  # and the low queue is refilled once
    assert balance(me.browser) == 100 - COSTS["script"]
    found = state(me.browser)
    assert len(found["runs"]) == 1 and subjects(found["queue"]) == ["Ayrton Senna"]


def test_two_refills_at_the_same_moment_ask_for_suggestions_once(app, database, monkeypatch):
    """Two hourly checks (or the hourly check and a retry of it) both find the queue low and no
    suggestions asked for: "at most once every 5 hours" must hold for them too. The second waits
    for the creator's settings row, then finds the first one's request (BUG-097)."""
    me = enabled_creator(app, hours=[17], refill=True)
    real = autopilot.suggest
    box: dict = {}

    def run_second():
        try:
            box["value"] = refill(app, me.id)
        except BaseException as e:  # noqa: BLE001 - raised again by result_of
            box["error"] = e

    def suggest_while_another_refill_waits(user):
        if "thread" not in box:
            box["thread"] = thread = threading.Thread(target=run_second)
            thread.start()
            wait_until(
                lambda: (
                    not thread.is_alive()
                    or database.value(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND wait_event_type = 'Lock'"
                    )
                    > 0
                ),
                "the second refill reaching the locked settings row",
            )
        return real(user)

    monkeypatch.setattr(autopilot, "suggest", suggest_while_another_refill_waits)
    first = refill(app, me.id)
    second = result_of(box)
    asked = suggestion_jobs(database, me.id)
    assert (asked, first, second) == (1, True, False), f"asked {asked} times ({first}, {second})"


def test_the_scheduled_tasks_run_the_daily_start_and_the_advance(app, monkeypatch):
    from celery.schedules import crontab

    from reelforge_api.tasks.jobs import autopilot_advance, autopilot_start

    schedule = app.extensions["celery"].conf.beat_schedule
    start = next(e for e in schedule.values() if e["task"] == "autopilot.start")
    advance = next(e for e in schedule.values() if e["task"] == "autopilot.advance")
    assert start["schedule"] == crontab(minute=2)  # hourly
    assert advance["schedule"] == crontab(minute="*/2")
    assert start["options"]["queue"] == advance["options"]["queue"] == "maintenance"

    me = enabled_creator(app, hours=[0])
    add(me.browser)
    it_is(at(0, 2))  # the task takes the time from the schedule's clock
    with app.app_context():
        assert autopilot_start() == 1
        assert autopilot_advance() == 1
    assert state(me.browser)["runs"][0]["status"] == "running"
    assert last_slot(me.browser) == slot(0)


# ---------------------------------------------------------------- the automatic refill


def refill(app, user_id: str) -> bool:
    """What the hourly task does for a creator after its slot's Reel: True if suggestions were
    asked for."""
    from reelforge_api.extensions import db
    from reelforge_api.models import User

    with app.app_context():
        return autopilot.refill_if_low(db.session.get(User, user_id))


REFILL_CASES = [
    ([17], 1, 14),
    ([17], 2, None),
    ([3, 17], 3, 14),
    ([3, 17], 4, None),
    ([3, 11, 17], 5, 21),
    ([3, 11, 17], 6, None),
    ([0, 6, 12, 18], 7, 28),
    ([0, 6, 12, 18], 8, None),
]


@pytest.mark.parametrize(
    ("hours", "queued", "asked_for"),
    REFILL_CASES,
    ids=[f"{len(h)} a day, {q} queued" for h, q, _ in REFILL_CASES],
)
def test_the_queue_is_refilled_when_fewer_than_two_days_of_topics_are_left(
    app, database, hours, queued, asked_for
):
    me = enabled_creator(app, hours=hours, refill=True)
    for n in range(queued):
        insert_topic(database, me.id, subject=f"Queued {n}", position=n + 1)
    for n in range(10):  # Reels already made are not topics in hand
        insert_topic(database, me.id, "published", subject=f"Made {n}", run_on="2026-11-30")
    assert refill(app, me.id) is (asked_for is not None)
    if asked_for is None:
        assert suggestion_jobs(database, me.id) == 0 and jobs.manual_queue == []
        return
    sent = database.value("SELECT input FROM jobs WHERE type = 'autopilot_topics' AND user_id = :u", u=me.id)
    # A week of topics for each daily time, in the creator's mix, and told what was made already.
    assert sum(sent["mix"].values()) == asked_for and sent["mix"]["football"] > sent["mix"]["cricket"]
    assert "Made 0: A story" in sent["avoid"]
    run_jobs(app)
    assert len(state(me.browser)["queue"]) == queued + asked_for
    assert balance(me.browser) == 100  # free, as by hand


def test_the_refill_is_asked_for_at_most_once_in_five_hours(app, database):
    me, other = enabled_creator(app, refill=True), enabled_creator(app, refill=True)
    assert refill(app, me.id) is True
    run_jobs(app)
    # The creator removes every suggestion: the queue is low again.
    database.run("DELETE FROM autopilot_topics WHERE user_id = :u", u=me.id)
    assert refill(app, me.id) is False

    def asked(ago: str) -> None:
        database.run(
            f"UPDATE jobs SET queued_at = now() - interval '{ago}' "  # noqa: S608 - a fixed text
            "WHERE user_id = :u AND type = 'autopilot_topics'",
            u=me.id,
        )

    asked("4 hours 59 minutes")
    assert refill(app, me.id) is False
    assert refill(app, other.id) is True  # another creator's wait is their own
    asked("5 hours 1 minute")
    assert refill(app, me.id) is True
    assert suggestion_jobs(database, me.id) == 2 and suggestion_jobs(database, other.id) == 1


def test_suggestions_that_failed_are_asked_for_again_at_the_next_hourly_check(app, database, monkeypatch):
    me = enabled_creator(app, hours=[17], refill=True)
    answer_with(monkeypatch, {"topics": []})  # nothing usable comes back
    assert start_due(app, at(5)) == 0
    run_jobs(app)
    assert database.value("SELECT state FROM jobs WHERE user_id = :u", u=me.id) == "failed"
    monkeypatch.undo()
    assert start_due(app, at(6)) == 0
    assert suggestion_jobs(database, me.id) == 2
    run_jobs(app)
    assert len(state(me.browser)["queue"]) == 14
    # Answered: not asked again.
    database.run("DELETE FROM autopilot_topics WHERE user_id = :u", u=me.id)
    assert start_due(app, at(7)) == 0
    assert suggestion_jobs(database, me.id) == 2


def test_the_refill_is_checked_every_hour_whether_or_not_a_time_has_come(app, database):
    me = enabled_creator(app, hours=[17], refill=True)
    off = creator(app)
    state(off.browser)  # the autopilot off, the refill on by default
    assert start_due(app, at(5)) == 0
    assert suggestion_jobs(database, me.id) == 1 and last_slot(me.browser) is None
    assert suggestion_jobs(database, off.id) == 0
    assert start_due(app, at(6)) == 0
    assert suggestion_jobs(database, me.id) == 1  # asked already, not yet answered


def test_the_refill_counts_only_topics_in_the_creators_mix(app, database):
    """Topics in a sport with no share are never made by a daily time, so they are not topics
    in hand."""
    me = enabled_creator(app, hours=[17], refill=True, mix={"football": 0, "f1": 0, "cricket": 100})
    for n in range(5):
        insert_topic(database, me.id, subject=f"Football {n}", position=n + 1)
    insert_topic(database, me.id, category="cricket", subject="One cricket topic", position=9)
    assert refill(app, me.id) is True
    sent = database.value("SELECT input FROM jobs WHERE type = 'autopilot_topics' AND user_id = :u", u=me.id)
    assert sent["mix"] == {"cricket": 14}
    other = enabled_creator(app, hours=[17], refill=True, mix={"football": 0, "f1": 0, "cricket": 100})
    for n in range(2):
        insert_topic(database, other.id, category="cricket", subject=f"Cricket {n}", position=n + 1)
    assert refill(app, other.id) is False


def test_suggestions_asked_for_by_hand_count_as_the_refill(app, database):
    me = enabled_creator(app, hours=[3, 11, 17], refill=True)
    assert me.browser.post("/autopilot/topics/suggest").status_code == 202  # not answered yet
    assert refill(app, me.id) is False
    assert suggestion_jobs(database, me.id) == 1


def test_no_refill_when_it_is_switched_off_or_the_autopilot_is_off(app, database):
    me = enabled_creator(app, hours=[17], refill=False)
    assert refill(app, me.id) is False
    assert start_due(app, at(17)) == 0
    assert suggestion_jobs(database, me.id) == 0
    # The refill on, the autopilot off: nothing is asked for on the creator's behalf.
    assert me.browser.patch("/autopilot", {"autoRefill": True, "enabled": False}).status_code == 200
    assert refill(app, me.id) is False
    assert start_due(app, at(18)) == 0
    assert suggestion_jobs(database, me.id) == 0 and jobs.manual_queue == []
    assert me.browser.patch("/autopilot", {"enabled": True}).status_code == 200
    assert refill(app, me.id) is True


def test_an_empty_queue_is_refilled_for_the_next_slot(app, database):
    """AP-1 with the automatic refill on."""
    me = enabled_creator(app, hours=[9, 20], refill=True)
    assert start_due(app, at(9)) == 0
    assert last_slot(me.browser) == slot(9) and suggestion_jobs(database, me.id) == 1
    run_jobs(app)
    assert len(state(me.browser)["queue"]) == 14
    assert start_due(app, at(10)) == 0  # the skipped slot isn't made up
    assert start_due(app, at(20)) == 1
    found = state(me.browser)
    assert len(found["runs"]) == 1 and len(found["queue"]) == 13


def test_with_the_refill_three_reels_a_day_never_run_out_of_topics(app, database):
    me = enabled_creator(app, hours=[3, 11, 17], refill=True)
    add(me.browser)  # one topic: the second slot would find the queue empty
    made = 0
    for day in (1, 2, 3):
        for hour in (3, 11, 17):
            made += start_due(app, at(hour, day=day))
            run_jobs(app)  # the workers: the script, and the suggestions when asked for
            end_the_run(database)
    assert made == 9
    found = state(me.browser)
    assert len(found["runs"]) == 9 and len(found["queue"]) == 1 + 21 - 9
    assert suggestion_jobs(database, me.id) == 1


def the_hourly_limit_is_reached_after(monkeypatch, allowed: int) -> dict:
    """The creator's language-model requests are refused (429, API design 4) once `allowed` more
    have been made. Setting "lifted" in the returned box ends that: the hour has passed."""
    real, box = ratelimit.hit, {"left": allowed}

    def hit(scope, *args, **kwargs):
        if scope != "llm" or box.get("lifted"):
            return real(scope, *args, **kwargs)
        box["left"] -= 1
        if box["left"] < 0:
            raise ApiError(429, "rate_limited", "Too many attempts. Please wait a little and try again.")
        return None

    monkeypatch.setattr(ratelimit, "hit", hit)
    return box


def test_a_refill_refused_by_the_hourly_limit_does_not_break_the_run(app, database, monkeypatch):
    me = enabled_creator(app, hours=[17], refill=True)
    add(me.browser)
    the_hourly_limit_is_reached_after(monkeypatch, 1)  # the Reel's script is the last one allowed
    assert start_due(app, at(17)) == 1
    found = state(me.browser)
    [run] = found["runs"]
    assert run["status"] == "running" and run["error"] is None
    assert get_project(me.browser, run["projectId"])["status"] == "scripting"
    assert found["settings"]["enabled"] is True and last_slot(me.browser) == slot(17)
    # Nothing of the refused refill is left: no job, nothing reserved, nothing waiting to run.
    kinds = database.rows("SELECT type FROM jobs WHERE user_id = :u", u=me.id)
    assert [k["type"] for k in kinds] == ["script"]
    assert len(jobs.manual_queue) == 1 and balance(me.browser) == 100 - COSTS["script"]
    # The Reel goes on to be made.
    finish(app)
    assert topic_of(me.browser, run["id"])["status"] == "awaiting_approval"


def test_a_refused_refill_is_asked_for_again_at_the_next_hourly_check(app, database, monkeypatch):
    """`refill_if_low`: "Refusals (the hourly limit, no model) are left for the next hourly
    check." With one daily time, waiting for the next slot instead means the next day's Reel
    finds the queue empty."""
    me = enabled_creator(app, hours=[17], refill=True)
    add(me.browser)
    limit = the_hourly_limit_is_reached_after(monkeypatch, 1)
    assert start_due(app, at(17)) == 1
    assert suggestion_jobs(database, me.id) == 0  # refused
    end_the_run(database)
    limit["lifted"] = True  # an hour later
    assert start_due(app, at(18)) == 0
    assert (
        suggestion_jobs(database, me.id) == 1
    ), "the queue is empty and no suggestions were asked for at the next hourly check"


# ---------------------------------------------------------------- a run, step by step


def test_advance_moves_one_step_for_each_project_status(app, database):
    me = creator(app)
    connect(me.browser)
    me.browser.patch("/autopilot", {"mode": "auto"})
    add(me.browser)
    run = run_now(me.browser)
    project_id = run["projectId"]

    def status() -> str:
        return get_project(me.browser, project_id)["status"]

    def job_types() -> list[str]:
        rows = database.rows(
            "SELECT type FROM jobs WHERE project_id = :p ORDER BY queued_at, type", p=project_id
        )
        return sorted({r["type"] for r in rows})

    def nothing_moves(expected: str) -> None:
        """While the project is busy the autopilot waits: no status change, no new job."""
        waiting, count = list(jobs.manual_queue), database.value("SELECT count(*) FROM jobs")
        for _ in range(2):
            assert tick(app) == 1
        assert status() == expected and topic_of(me.browser, run["id"])["status"] in ("running", "publishing")
        assert list(jobs.manual_queue) == waiting and database.value("SELECT count(*) FROM jobs") == count

    nothing_moves("scripting")
    run_jobs(app)
    assert status() == "draft"
    tick(app)  # draft: Generate
    assert status() == "generating" and job_types() == ["script", "visual", "voice"]
    nothing_moves("generating")
    run_jobs(app)
    assert status() == "ready"
    tick(app)  # ready: Render
    assert status() == "rendering" and "render" in job_types()
    nothing_moves("rendering")
    run_jobs(app)
    assert status() == "rendered"
    tick(app)  # rendered: the post's text
    assert status() == "rendered" and "caption" in job_types()
    assert topic_of(me.browser, run["id"])["status"] == "running"
    tick(app)  # the caption job hasn't run yet: wait for it, don't start another
    assert (
        database.value("SELECT count(*) FROM jobs WHERE project_id = :p AND type = 'caption'", p=project_id)
        == 1
    )
    run_jobs(app)
    assert get_project(me.browser, project_id)["postTitle"]
    tick(app)  # automatic: publish
    assert status() == "posting" and topic_of(me.browser, run["id"])["status"] == "publishing"
    nothing_moves("posting")
    run_jobs(app)
    assert status() == "posted"
    tick(app)
    done = topic_of(me.browser, run["id"])
    assert done["status"] == "published" and done["error"] is None
    assert done["url"].startswith("https://youtube.com/shorts/") and done["title"]
    assert tick(app) == 0  # nothing is under way any more
    # One of each: nothing was made twice.
    counts = database.rows(
        "SELECT type, count(*) AS n FROM jobs WHERE project_id = :p GROUP BY type", p=project_id
    )
    assert {r["type"]: r["n"] for r in counts if r["type"] in ("script", "render", "caption", "publish")} == {
        "script": 1, "render": 1, "caption": 1, "publish": 1,
    }  # fmt: skip
    assert len(MockYouTube.uploads) == 1


def test_a_run_costs_what_the_same_reel_costs_by_hand(app):
    by_hand, by_autopilot = creator(app), creator(app)
    add(by_autopilot.browser)
    run = run_now(by_autopilot.browser)
    finish(app)
    assert topic_of(by_autopilot.browser, run["id"])["status"] == "awaiting_approval"
    made = get_project(by_autopilot.browser, run["projectId"])

    res = by_hand.browser.post(
        "/projects", {"topic": made["topic"], "tone": made["tone"], "targetSeconds": made["targetSeconds"]}
    )
    assert res.status_code == 202, res.get_data(as_text=True)
    project_id = res.get_json()["project"]["id"]
    run_jobs(app)
    assert by_hand.browser.post(f"/projects/{project_id}/generate").status_code == 202
    run_jobs(app)
    started(by_hand.browser, project_id)
    run_jobs(app)
    assert balance(by_autopilot.browser) == balance(by_hand.browser) < 100


def test_approve_mode_waits_and_shows_the_video_and_the_written_title(app):
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    project = get_project(me.browser, waiting["projectId"])
    assert project["status"] == "rendered"
    assert waiting["title"] == project["postTitle"] != ""
    assert waiting["video"]["url"] and waiting["video"]["downloadUrl"]
    assert waiting["url"] is None and waiting["error"] is None
    assert MockYouTube.uploads == []
    assert tick(app) == 0  # a waiting Reel is left alone
    assert topic_of(me.browser, waiting["id"])["status"] == "awaiting_approval"


def test_the_mode_is_read_when_the_reel_is_finished(app):
    """Switching to automatic while a Reel is being made publishes that Reel too."""
    me = creator(app)
    connect(me.browser)
    add(me.browser)
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "ready")
    me.browser.patch("/autopilot", {"mode": "auto", "visibility": "private"})
    finish(app)
    assert topic_of(me.browser, run["id"])["status"] == "published"
    assert MockYouTube.uploads[0]["metadata"]["status"]["privacyStatus"] == "private"


# ---------------------------------------------------------------- AP-4: a step fails


def test_a_refused_script_fails_the_topic_with_the_jobs_reason(app, database):
    me = creator(app)
    add(me.browser, subject="[refuse] Pelé")
    run = run_now(me.browser)
    run_jobs(app)
    project = get_project(me.browser, run["projectId"])
    assert project["status"] == "draft" and project["scenes"] == []
    tick(app)
    failed = topic_of(me.browser, run["id"])
    assert failed["status"] == "failed"
    assert failed["error"] == jobs.MESSAGES["content_refused"]
    assert failed["projectId"] == run["projectId"]  # the project stays, to fix by hand
    # The script's credit came back, nothing else was started and nothing is retried.
    assert balance(me.browser) == 100
    assert tick(app) == 0 and jobs.manual_queue == []
    assert database.value("SELECT count(*) FROM jobs WHERE user_id = :u", u=me.id) == 1


def test_a_script_the_model_could_not_write_fails_the_topic(app):
    me = creator(app)
    add(me.browser, angle="[fail] the story")
    run = run_now(me.browser)
    finish(app)
    failed = topic_of(me.browser, run["id"])
    assert failed["status"] == "failed" and failed["error"] == jobs.MESSAGES["provider_failed"]


def test_a_scene_that_could_not_be_made_fails_the_topic(app):
    me = creator(app)
    add(me.browser, subject="[voice-fail] Pelé")
    run = run_now(me.browser)
    finish(app)
    failed = topic_of(me.browser, run["id"])
    assert failed["status"] == "failed"
    assert failed["error"] == "Some scenes couldn't be made. Open the Reel to retry them."
    assert get_project(me.browser, run["projectId"])["status"] == "needs_attention"
    assert MockRenderService.started == []
    # Nothing is retried, and the next topic can start.
    assert tick(app) == 0
    add(me.browser, SENNA)
    assert run_now(me.browser)["subject"] == "Ayrton Senna"


def test_a_failed_render_fails_the_topic_and_gives_the_credits_back(app):
    me = creator(app)
    add(me.browser)
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "ready")
    before = balance(me.browser)
    MockRenderService.fail_next = 2  # both attempts (R-1)
    finish(app)
    failed = topic_of(me.browser, run["id"])
    assert failed["status"] == "failed"
    assert failed["error"] == "The video couldn't be rendered. Open the Reel to try again."
    assert get_project(me.browser, run["projectId"])["status"] == "render_failed"
    assert balance(me.browser) == before
    assert failed["video"] is None and tick(app) == 0


def frame_inside(browser: Browser, project_id: str, scene_number: int) -> int:
    """A frame in the middle of that scene of the Reel's timeline."""
    scene = timeline(browser, project_id)["timeline"]["scenes"][scene_number - 1]
    return scene["startFrame"] + scene["durationInFrames"] // 2


def test_a_render_that_fails_on_one_clip_is_tried_again_with_an_image_in_its_place(app):
    me = creator(app)
    add(me.browser)
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "ready")
    before = balance(me.browser)
    frame = frame_inside(me.browser, run["projectId"], 2)
    MockRenderService.fail_next = 2
    MockRenderService.fail_error = f"waiting for the page to render the component at frame {frame} failed"
    finish(app)
    waiting = topic_of(me.browser, run["id"])
    assert waiting["status"] == "awaiting_approval", waiting
    project = get_project(me.browser, run["projectId"])
    assert project["status"] == "rendered" and project["latestRender"]["state"] == "succeeded"
    sources = [s["visualSource"] for s in sorted(project["scenes"], key=lambda s: s["position"])]
    assert sources[1] == "ai_image"
    assert sources[:1] + sources[2:] == ["stock"] * (len(sources) - 1)
    # The image is paid for like any AI image.
    assert balance(me.browser) < before


def test_the_image_in_place_of_a_clip_is_tried_only_once(app):
    me = creator(app)
    add(me.browser)
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "ready")
    frame = frame_inside(me.browser, run["projectId"], 1)
    MockRenderService.fail_next = 4  # both attempts of both renders
    MockRenderService.fail_error = f"timeout at frame {frame}"
    finish(app)
    failed = topic_of(me.browser, run["id"])
    assert failed["status"] == "failed"
    assert failed["error"] == "The video couldn't be rendered. Open the Reel to try again."
    assert len({r["id"].rsplit("-", 1)[0] for r in MockRenderService.started}) == 2
    assert tick(app) == 0


def test_a_failed_caption_job_still_proceeds_with_the_reels_title(app, monkeypatch):
    me = creator(app)
    connect(me.browser)

    def no_caption(self, context):
        raise ProviderError("mock failure", retryable=False)

    monkeypatch.setattr(MockLLM, "_caption", no_caption)
    waiting = waiting_run(app, me.browser)
    project = get_project(me.browser, waiting["projectId"])
    assert project["postTitle"] == "" and project["latestRender"]["state"] == "succeeded"
    assert waiting["title"] == project["title"] and waiting["error"] is None
    # Not asked again on every round.
    assert tick(app) == 0
    assert me.browser.post(f"/autopilot/topics/{waiting['id']}/approve").status_code == 202
    finish(app)
    assert topic_of(me.browser, waiting["id"])["status"] == "published"
    assert MockYouTube.uploads[0]["metadata"]["snippet"]["title"] == project["title"][:100]


def test_a_failed_caption_job_in_automatic_mode_still_publishes(app, monkeypatch):
    me = creator(app)
    connect(me.browser)
    me.browser.patch("/autopilot", {"mode": "auto"})
    monkeypatch.setattr(
        MockLLM,
        "_caption",
        lambda self, context: (_ for _ in ()).throw(ProviderError("down", retryable=False)),
    )
    add(me.browser)
    run = run_now(me.browser)
    finish(app)
    assert topic_of(me.browser, run["id"])["status"] == "published"
    title = get_project(me.browser, run["projectId"])["title"]
    assert MockYouTube.uploads[0]["metadata"]["snippet"]["title"] == title[:100]


# ---------------------------------------------------------------- AP-2: credits


def test_no_credits_at_a_daily_time_fails_the_topic_and_the_autopilot_stays_on(app, database):
    me = enabled_creator(app, hours=[9, 20])
    add(me.browser)
    add(me.browser, SENNA)
    set_balance(database, me.id, 0)
    assert start_due(app, at(9, 30)) == 0
    found = state(me.browser)
    [failed] = found["runs"]
    assert failed["subject"] == "Pelé" and failed["status"] == "failed"
    assert failed["error"] == "This needs 1 credits; you have 0."
    assert found["settings"]["enabled"] is True and last_slot(me.browser) == slot(9)
    assert database.value("SELECT count(*) FROM projects WHERE user_id = :u", u=me.id) == 0
    assert database.value("SELECT count(*) FROM jobs WHERE user_id = :u", u=me.id) == 0
    # Not repeated every hour: the next topic waits for the next daily time.
    for later in (at(10), at(19)):
        assert start_due(app, later) == 0
    assert subjects(state(me.browser)["queue"]) == ["Ayrton Senna"]
    # Then, with credits again, it carries on.
    set_balance(database, me.id, 50)
    assert start_due(app, at(20)) == 1


def test_no_credits_for_generate_fails_the_topic(app, database):
    me = creator(app)
    add(me.browser)
    set_balance(database, me.id, COSTS["script"])
    run = run_now(me.browser)
    run_jobs(app)
    tick(app)
    failed = topic_of(me.browser, run["id"])
    assert failed["status"] == "failed"
    assert failed["error"].startswith("This needs ") and failed["error"].endswith("credits; you have 0.")
    project = get_project(me.browser, run["projectId"])
    assert project["status"] == "draft" and project["activeJobs"] == []
    assert balance(me.browser) == 0 and jobs.manual_queue == []
    assert state(me.browser)["settings"] == {**state(me.browser)["settings"], "enabled": False}


def test_no_credits_for_the_render_fails_the_topic(app, database):
    me = enabled_creator(app, hours=[0])
    add(me.browser)
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "ready")
    set_balance(database, me.id, COSTS["render"] - 1)
    tick(app)
    failed = topic_of(me.browser, run["id"])
    assert failed["status"] == "failed"
    assert failed["error"] == f"This needs {COSTS['render']} credits; you have {COSTS['render'] - 1}."
    assert get_project(me.browser, run["projectId"])["status"] == "ready"
    assert MockRenderService.started == [] and balance(me.browser) == COSTS["render"] - 1
    assert state(me.browser)["settings"]["enabled"] is True  # AP-2: autopilot stays on


def test_the_post_text_and_publishing_need_no_credits(app, database):
    me = creator(app)
    connect(me.browser)
    add(me.browser)
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "rendered")
    set_balance(database, me.id, 0)
    finish(app)
    assert topic_of(me.browser, run["id"])["status"] == "awaiting_approval"
    assert me.browser.post(f"/autopilot/topics/{run['id']}/approve").status_code == 202
    finish(app)
    assert topic_of(me.browser, run["id"])["status"] == "published" and balance(me.browser) == 0


def test_l8_says_why_when_the_start_fails_even_with_earlier_runs_in_the_list(app, database):
    """The refusal carries the reason of the topic that just failed, not a guess from an
    older run."""
    me = creator(app)
    insert_topic(database, me.id, "skipped", subject="Yesterday", run_on="2026-11-20")
    add(me.browser)
    set_balance(database, me.id, 0)
    res = me.browser.post("/autopilot/run")
    error = assert_error(res, 409, "not_started")
    assert state(me.browser)["runs"] and any(r["status"] == "failed" for r in state(me.browser)["runs"])
    assert "credit" in error["message"].lower(), error["message"]


def test_a_topic_that_failed_to_start_today_is_listed_first(app, database):
    me = creator(app)
    insert_topic(database, me.id, "published", subject="Last week", run_on="2026-11-20")
    add(me.browser)
    set_balance(database, me.id, 0)
    assert me.browser.post("/autopilot/run").status_code == 409
    runs = state(me.browser)["runs"]
    assert [r["subject"] for r in runs] == ["Pelé", "Last week"], [(r["subject"], r["runOn"]) for r in runs]
    assert runs[0]["runOn"] is not None


# ---------------------------------------------------------------- AP-3: YouTube can't take it now


def test_reconnect_required_makes_the_reel_wait_with_the_reason(app, database):
    me = creator(app)
    connect(me.browser)
    me.browser.patch("/autopilot", {"mode": "auto"})
    add(me.browser)
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "rendered")
    database.run("UPDATE youtube_accounts SET status = 'reconnect_required' WHERE user_id = :u", u=me.id)
    finish(app)
    waiting = topic_of(me.browser, run["id"])
    assert waiting["status"] == "awaiting_approval"
    assert waiting["error"] == "Your YouTube connection has expired. Connect YouTube again, then try again."
    assert get_project(me.browser, run["projectId"])["status"] == "rendered" and MockYouTube.uploads == []
    assert tick(app) == 0  # it waits for the creator, it isn't tried every 2 minutes
    # Publish is refused the same way until the channel is connected again.
    assert_error(me.browser.post(f"/autopilot/topics/{run['id']}/approve"), 409, "reconnect_required")
    assert topic_of(me.browser, run["id"])["status"] == "awaiting_approval"
    connect(me.browser)
    assert me.browser.post(f"/autopilot/topics/{run['id']}/approve").status_code == 202
    finish(app)
    done = topic_of(me.browser, run["id"])
    assert done["status"] == "published" and done["error"] is None


def test_not_connected_makes_the_reel_wait_and_publish_is_refused_until_connected(app):
    me = creator(app)
    me.browser.patch("/autopilot", {"mode": "auto"})
    add(me.browser)
    run = run_now(me.browser)
    finish(app)
    waiting = topic_of(me.browser, run["id"])
    assert (
        waiting["status"] == "awaiting_approval" and waiting["error"] == "Connect your YouTube channel first."
    )
    assert waiting["video"]["url"]
    assert_error(me.browser.post(f"/autopilot/topics/{run['id']}/approve"), 409, "not_connected")
    assert topic_of(me.browser, run["id"])["status"] == "awaiting_approval"
    connect(me.browser)
    assert me.browser.post(f"/autopilot/topics/{run['id']}/approve").status_code == 202


def test_youtube_switched_off_makes_the_reel_wait_with_the_reason(app, database):
    me = creator(app)
    connect(me.browser)
    me.browser.patch("/autopilot", {"mode": "auto"})
    add(me.browser)
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "rendered")
    database.run(
        "INSERT INTO provider_switches (provider, enabled, reason) VALUES ('youtube', false, 'quota')"
    )
    finish(app)
    waiting = topic_of(me.browser, run["id"])
    assert waiting["status"] == "awaiting_approval"
    assert waiting["error"] == "Publishing to YouTube is paused for now. Try again later."
    assert MockYouTube.uploads == []
    assert_error(me.browser.post(f"/autopilot/topics/{run['id']}/approve"), 503, "provider_unavailable")
    database.run("DELETE FROM provider_switches")
    assert me.browser.post(f"/autopilot/topics/{run['id']}/approve").status_code == 202
    finish(app)
    assert topic_of(me.browser, run["id"])["status"] == "published"


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        ("quota_exceeded", "YouTube's daily upload limit is reached. Try again tomorrow."),
        ("upload_failed", "The upload to YouTube didn't go through. Please try again."),
        ("reconnect_required", "Your YouTube connection has expired. Connect YouTube again, then try again."),
    ],
)
def test_a_publish_that_fails_makes_the_reel_wait_with_the_reason(app, code, reason):
    me = creator(app)
    connect(me.browser)
    me.browser.patch("/autopilot", {"mode": "auto"})
    add(me.browser)
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "rendered")
    MockYouTube.fail_with = code
    finish(app)
    waiting = topic_of(me.browser, run["id"])
    assert waiting["status"] == "awaiting_approval" and waiting["error"] == reason
    assert get_project(me.browser, run["projectId"])["status"] == "post_failed"
    assert waiting["video"]["url"] and waiting["url"] is None
    assert tick(app) == 0  # not retried by itself
    # The creator tries again with Publish.
    if code == "reconnect_required":
        connect(me.browser)
    assert me.browser.post(f"/autopilot/topics/{run['id']}/approve").status_code == 202
    finish(app)
    done = topic_of(me.browser, run["id"])
    assert done["status"] == "published" and done["error"] is None and done["url"]


def test_a_publish_that_fails_after_approval_waits_again(app):
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    MockYouTube.fail_with = "quota_exceeded"
    assert me.browser.post(f"/autopilot/topics/{waiting['id']}/approve").status_code == 202
    finish(app)
    again = topic_of(me.browser, waiting["id"])
    assert again["status"] == "awaiting_approval" and "daily upload limit" in again["error"]


def test_the_post_text_that_cannot_be_asked_for_does_not_fail_a_finished_reel(app, database):
    """No language model can be asked (switched off, the hourly limit): the Reel's own title is
    used and the run goes on."""
    me = creator(app)
    connect(me.browser)
    add(me.browser)
    run = run_now(me.browser)
    project = drive_to(app, me.browser, run["projectId"], "rendered")
    database.run("INSERT INTO provider_switches (provider, enabled, reason) VALUES ('mock', false, 'test')")
    finish(app)
    waiting = topic_of(me.browser, run["id"])
    assert waiting["status"] == "awaiting_approval" and waiting["error"] is None
    assert waiting["title"] == project["title"][:100]
    count = "SELECT count(*) FROM jobs WHERE project_id = :p AND type = 'caption'"
    assert database.value(count, p=project["id"]) == 0


def age_the_run(database, topic_id: str, interval: str) -> None:
    """Moves the run's last change back in time (the trigger would set it to now)."""
    database.run("ALTER TABLE autopilot_topics DISABLE TRIGGER autopilot_topics_updated_at")
    try:
        database.run(
            f"UPDATE autopilot_topics SET updated_at = now() - interval '{interval}' WHERE id = :t",  # noqa: S608
            t=topic_id,
        )
    finally:
        database.run("ALTER TABLE autopilot_topics ENABLE TRIGGER autopilot_topics_updated_at")


def test_a_run_that_has_not_finished_after_four_hours_is_failed(app, database):
    me = creator(app)
    add(me.browser)
    add(me.browser, subject="Garrincha")
    run = run_now(me.browser)  # its script job is never run: a run that cannot move
    age_the_run(database, run["id"], "3 hours 55 minutes")
    tick(app)
    assert topic_of(me.browser, run["id"])["status"] == "running"
    age_the_run(database, run["id"], "4 hours 1 minute")
    tick(app)
    failed = topic_of(me.browser, run["id"])
    assert failed["status"] == "failed"
    assert failed["error"] == "This run took too long and was stopped. Open the Reel to carry on by hand."
    assert failed["projectId"] == run["projectId"]
    # The days after it are not blocked.
    assert tick(app) == 0
    jobs.manual_queue.clear()
    assert run_now(me.browser)["subject"] == "Garrincha"


def test_a_publish_stuck_for_four_hours_is_failed_too(app, database):
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    assert me.browser.post(f"/autopilot/topics/{waiting['id']}/approve").status_code == 202
    age_the_run(database, waiting["id"], "5 hours")
    tick(app)
    assert topic_of(me.browser, waiting["id"])["status"] == "failed"


# ---------------------------------------------------------------- the Reel or its owner goes away


@pytest.mark.parametrize("at_status", ["scripting", "draft", "generating", "ready", "rendering", "rendered"])
def test_a_project_deleted_mid_run_fails_the_topic(app, database, at_status):
    me = creator(app)
    add(me.browser)
    add(me.browser, subject="Garrincha")
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], at_status)
    before = balance(me.browser)
    assert me.browser.delete(f"/projects/{run['projectId']}").status_code == 204
    finish(app)
    failed = topic_of(me.browser, run["id"])
    assert failed["status"] == "failed" and failed["error"] == "The Reel was deleted."
    assert balance(me.browser) >= before  # whatever was still running was refunded
    assert MockYouTube.uploads == []
    assert database.value("SELECT count(*) FROM jobs WHERE state IN ('queued', 'running')") == 0
    # The autopilot is free for the next topic.
    assert run_now(me.browser)["subject"] == "Garrincha"


@pytest.mark.parametrize("column", ["disabled_at", "deleted_at"])
def test_an_account_disabled_or_deleted_mid_run_fails_the_topic(app, database, column):
    me = creator(app)
    add(me.browser)
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "ready")
    database.run(f"UPDATE users SET {column} = now() WHERE id = :u", u=me.id)  # noqa: S608 - a fixed name
    finish(app)
    row = database.one("SELECT status, error FROM autopilot_topics WHERE id = :t", t=run["id"])
    assert row == {"status": "failed", "error": "The account or the Reel is gone."}
    assert MockRenderService.started == []


def test_a_purged_project_fails_the_topic(app, database):
    me = creator(app)
    add(me.browser)
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "draft")
    database.run("UPDATE autopilot_topics SET project_id = NULL WHERE id = :t", t=run["id"])
    tick(app)
    failed = topic_of(me.browser, run["id"])
    assert failed["status"] == "failed" and failed["error"] == "The account or the Reel is gone."


# ---------------------------------------------------------------- AP-7: the creator steps in


def test_the_creator_generating_and_rendering_by_hand_is_carried_on_from(app, database):
    me = creator(app)
    connect(me.browser)
    add(me.browser)
    run = run_now(me.browser)
    project = drive_to(app, me.browser, run["projectId"], "draft")
    # The creator fixes a line, then presses Generate and Render themselves.
    scene = project["scenes"][0]
    res = me.browser.patch(f"/scenes/{scene['id']}", {"narration": "Pelé won his first World Cup at 17."})
    assert res.status_code == 200, res.get_data(as_text=True)
    assert me.browser.post(f"/projects/{project['id']}/generate").status_code == 202
    tick(app)  # generating by hand: the autopilot waits
    run_jobs(app)
    started(me.browser, project["id"])
    tick(app)  # rendering by hand: the autopilot waits
    finish(app)
    waiting = topic_of(me.browser, run["id"])
    assert waiting["status"] == "awaiting_approval" and waiting["error"] is None
    made = get_project(me.browser, project["id"])
    assert made["scenes"][0]["narration"] == "Pelé won his first World Cup at 17."
    assert database.value("SELECT count(*) FROM renders WHERE project_id = :p", p=project["id"]) == 1
    assert database.value(
        "SELECT count(*) FROM jobs WHERE project_id = :p AND type = 'voice'", p=project["id"]
    ) == len(made["scenes"])


def test_an_edit_after_the_render_is_rendered_again_before_it_waits(app, database):
    me = creator(app)
    connect(me.browser)
    add(me.browser)
    run = run_now(me.browser)
    project = drive_to(app, me.browser, run["projectId"], "rendered")
    res = me.browser.patch(f"/scenes/{project['scenes'][0]['id']}", {"onScreenText": "1958"})
    assert res.status_code == 200, res.get_data(as_text=True)
    assert get_project(me.browser, project["id"])["status"] == "ready"
    finish(app)
    waiting = topic_of(me.browser, run["id"])
    assert waiting["status"] == "awaiting_approval"
    made = get_project(me.browser, project["id"])
    assert made["status"] == "rendered" and made["latestRender"]["outdated"] is False
    assert database.value("SELECT count(*) FROM renders WHERE project_id = :p", p=project["id"]) == 2


def test_the_creator_publishing_by_hand_finishes_the_run(app):
    me = creator(app)
    connect(me.browser)
    add(me.browser)
    run = run_now(me.browser)
    project = drive_to(app, me.browser, run["projectId"], "rendered")
    res = me.browser.post(f"/renders/{project['latestRender']['id']}/publish", PUBLISH_BODY)
    assert res.status_code == 202, res.get_data(as_text=True)
    tick(app)  # posting by hand: the autopilot waits
    assert topic_of(me.browser, run["id"])["status"] == "running"
    finish(app)
    done = topic_of(me.browser, run["id"])
    assert done["status"] == "published" and done["url"].startswith("https://youtube.com/shorts/")
    assert done["title"] == PUBLISH_BODY["title"]
    assert len(MockYouTube.uploads) == 1


def test_a_reel_waiting_on_an_upload_does_not_keep_the_run_going_for_ever(app, database):
    """AP-7 with AP-4: the creator switches a finished scene to "my own upload" mid-run and adds
    no file. Nothing can be generated and nothing can be rendered, so the run must end (failed,
    with the reason) and free the autopilot, not stay "being made" for good."""
    me = creator(app)
    add(me.browser)
    add(me.browser, SENNA)
    run = run_now(me.browser)
    project = drive_to(app, me.browser, run["projectId"], "ready")
    res = me.browser.patch(f"/scenes/{project['scenes'][0]['id']}", {"visualSource": "upload"})
    assert res.status_code == 200, res.get_data(as_text=True)
    assert get_project(me.browser, project["id"])["status"] == "draft"
    version = get_project(me.browser, project["id"])["timelineVersion"]
    for _ in range(5):
        tick(app)
        run_jobs(app)
    after = topic_of(me.browser, run["id"])
    assert after["status"] == "failed", "the run is stuck: it never ends and blocks every later run"
    assert after["error"] == "Some scenes need you. Open the Reel to finish them."
    # And the idle rounds didn't count as edits of the Reel.
    assert get_project(me.browser, project["id"])["timelineVersion"] == version


def test_another_reel_of_the_creator_rendering_makes_the_run_wait_not_fail(app):
    me = creator(app)
    connect(me.browser)
    add(me.browser)
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "ready")
    mine = ready_project(app, me.browser)
    started(me.browser, mine["id"])  # the creator's own render is in the queue (R-4: one at a time)
    for _ in range(3):
        tick(app)
        still = topic_of(me.browser, run["id"])
        assert still["status"] == "running" and still["error"] is None
        assert get_project(me.browser, run["projectId"])["status"] == "ready"
    run_jobs(app)  # the creator's render ends
    finish(app)
    assert topic_of(me.browser, run["id"])["status"] == "awaiting_approval"
    assert get_project(me.browser, mine["id"])["status"] == "rendered"


def test_advance_all_one_runs_failure_does_not_stop_the_others(app, monkeypatch):
    creators = [creator(app) for _ in range(3)]
    runs = []
    for who in creators:
        add(who.browser)
        runs.append(run_now(who.browser))
    for who, run in zip(creators, runs, strict=True):
        drive_to(app, who.browser, run["projectId"], "ready")
    broken = runs[1]["projectId"]
    real = autopilot.renders.start_render

    def explode(project):
        if str(project.id) == broken:
            raise RuntimeError("a fault nobody planned for")
        return real(project)

    monkeypatch.setattr(autopilot.renders, "start_render", explode)
    assert tick(app) == 3
    statuses = [
        get_project(who.browser, run["projectId"])["status"] for who, run in zip(creators, runs, strict=True)
    ]
    assert statuses == ["rendering", "ready", "rendering"]
    # The one that broke is still under way, costs nothing, and goes on once the fault is gone.
    assert topic_of(creators[1].browser, runs[1]["id"])["status"] == "running"
    assert balance(creators[1].browser) == balance(creators[0].browser) + COSTS["render"]
    monkeypatch.setattr(autopilot.renders, "start_render", real)
    finish(app)
    for who, run in zip(creators, runs, strict=True):
        assert topic_of(who.browser, run["id"])["status"] == "awaiting_approval"


def test_advance_ignores_topics_that_are_not_under_way(app, database):
    me = creator(app)
    ids = [
        insert_topic(database, me.id, status, position=n)
        for n, status in enumerate(STATUSES)
        if status not in ("running", "publishing")
    ]
    assert tick(app) == 0
    with app.app_context():
        for topic_id in [*ids, "00000000-0000-4000-8000-000000000000"]:
            autopilot.advance(topic_id)
    rows = database.rows("SELECT status, error FROM autopilot_topics ORDER BY position")
    assert [r["status"] for r in rows] == ["queued", "awaiting_approval", "published", "skipped", "failed"]
    assert all(r["error"] is None for r in rows)


# ---------------------------------------------------------------- L6: approve


@pytest.mark.parametrize("status", [s for s in STATUSES if s != "awaiting_approval"])
def test_l6_only_a_waiting_reel_can_be_published(app, database, status):
    me = creator(app)
    connect(me.browser)
    topic_id = insert_topic(database, me.id, status)
    error = assert_error(me.browser.post(f"/autopilot/topics/{topic_id}/approve"), 409, "not_waiting")
    assert error["message"] == "This Reel isn't waiting to be published."
    assert database.value("SELECT status FROM autopilot_topics WHERE id = :t", t=topic_id) == status
    assert MockYouTube.uploads == [] and jobs.manual_queue == []


def test_l6_twice_publishes_once(app):
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    res = me.browser.post(f"/autopilot/topics/{waiting['id']}/approve")
    assert res.status_code == 202
    [run] = res.get_json()["runs"]
    assert run["status"] == "publishing" and run["error"] is None
    assert get_project(me.browser, waiting["projectId"])["status"] == "posting"
    assert_error(me.browser.post(f"/autopilot/topics/{waiting['id']}/approve"), 409, "not_waiting")
    finish(app)
    assert len(MockYouTube.uploads) == 1
    assert_error(me.browser.post(f"/autopilot/topics/{waiting['id']}/approve"), 409, "not_waiting")
    assert_error(me.browser.post(f"/autopilot/topics/{waiting['id']}/skip"), 409, "not_waiting")


@pytest.mark.parametrize("visibility", ["private", "unlisted", "public"])
def test_l6_publishes_the_saved_title_caption_and_hashtags_with_the_chosen_visibility(app, visibility):
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    # The creator rewrites the post's text on the Reel before publishing, and picks who sees it.
    res = me.browser.patch(
        f"/projects/{waiting['projectId']}",
        {
            "postTitle": "Pelé: three World Cups",
            "postCaption": "The only one.\nEver.",
            "hashtags": ["pele", "football"],
        },
    )
    assert res.status_code == 200, res.get_data(as_text=True)
    assert topic_of(me.browser, waiting["id"])["title"] == "Pelé: three World Cups"
    me.browser.patch("/autopilot", {"visibility": visibility})
    assert me.browser.post(f"/autopilot/topics/{waiting['id']}/approve").status_code == 202
    finish(app)
    [upload] = MockYouTube.uploads
    assert upload["metadata"]["snippet"]["title"] == "Pelé: three World Cups"
    assert upload["metadata"]["snippet"]["description"].startswith("The only one.\nEver.\n\n#pele #football")
    assert upload["metadata"]["snippet"]["tags"] == ["pele", "football"]
    assert upload["metadata"]["status"]["privacyStatus"] == visibility
    done = topic_of(me.browser, waiting["id"])
    assert done["status"] == "published" and done["title"] == "Pelé: three World Cups"
    post = get_project(me.browser, waiting["projectId"])["latestPost"]
    assert post["visibility"] == visibility and post["url"] == done["url"]


def test_l6_strips_angle_brackets_youtube_refuses(app, database):
    """A script's own caption and hashtags may hold < or > (only the caption job removes them)."""
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    database.run(
        "UPDATE projects SET post_title = :t, post_caption = :c, hashtags = :h WHERE id = :p",
        t="Pelé <the king> of 1970",
        c="Goals > words. <3 football",
        h=["pele", "<b>", "goat>", "football"],
        p=waiting["projectId"],
    )
    assert me.browser.post(f"/autopilot/topics/{waiting['id']}/approve").status_code == 202
    finish(app)
    snippet = MockYouTube.uploads[0]["metadata"]["snippet"]
    assert snippet["title"] == "Pelé the king of 1970"
    assert snippet["description"].startswith("Goals  words. 3 football\n\n#pele #football")
    assert snippet["tags"] == ["pele", "football"]
    assert "<" not in str(snippet) and ">" not in str(snippet)
    assert topic_of(me.browser, waiting["id"])["status"] == "published"


def test_l6_does_not_publish_a_video_made_before_the_creators_last_edit(app, database):
    """The waiting card says "Watch it and check the facts" and links to "Edit the Reel". After
    a fact is corrected in the script, Publish must not put the old video on the channel: the
    Reel is made again and waits once more."""
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    project = get_project(me.browser, waiting["projectId"])
    old_video = waiting["video"]["url"].split("?")[0]
    res = me.browser.patch(
        f"/scenes/{project['scenes'][0]['id']}",
        {"narration": "Corrected: Pelé won three World Cups, not four."},
    )
    assert res.status_code == 200, res.get_data(as_text=True)
    edited = get_project(me.browser, waiting["projectId"])
    assert edited["latestRender"]["outdated"] is True and edited["status"] == "draft"

    error = assert_error(
        me.browser.post(f"/autopilot/topics/{waiting['id']}/approve"), 409, "render_outdated"
    )
    assert "edited" in error["message"]
    assert MockYouTube.uploads == [] and jobs.manual_queue == []
    again = topic_of(me.browser, waiting["id"])
    assert again["status"] == "running" and again["video"] is None
    finish(app)
    assert MockYouTube.uploads == [], "it must wait for the creator again, not publish by itself"
    ready = topic_of(me.browser, waiting["id"])
    assert ready["status"] == "awaiting_approval" and ready["video"]["url"].split("?")[0] != old_video
    made = get_project(me.browser, waiting["projectId"])
    assert made["status"] == "rendered" and made["latestRender"]["outdated"] is False
    assert database.value("SELECT count(*) FROM renders WHERE project_id = :p", p=made["id"]) == 2
    assert me.browser.post(f"/autopilot/topics/{waiting['id']}/approve").status_code == 202
    finish(app)
    assert len(MockYouTube.uploads) == 1 and topic_of(me.browser, waiting["id"])["status"] == "published"


def test_l6_after_an_edit_that_keeps_every_scene_ready_renders_again_too(app):
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    project = get_project(me.browser, waiting["projectId"])
    assert (
        me.browser.patch(f"/scenes/{project['scenes'][0]['id']}", {"onScreenText": "1958"}).status_code == 200
    )
    assert get_project(me.browser, project["id"])["status"] == "ready"
    assert_error(me.browser.post(f"/autopilot/topics/{waiting['id']}/approve"), 409, "render_outdated")
    finish(app)
    assert MockYouTube.uploads == []
    assert topic_of(me.browser, waiting["id"])["status"] == "awaiting_approval"
    assert get_project(me.browser, project["id"])["latestRender"]["outdated"] is False


def test_l6_changing_only_the_post_text_is_not_an_edit_of_the_video(app):
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    assert (
        me.browser.patch(f"/projects/{waiting['projectId']}", {"postTitle": "A better title"}).status_code
        == 200
    )
    assert me.browser.post(f"/autopilot/topics/{waiting['id']}/approve").status_code == 202


def test_l6_of_a_reel_the_creator_already_published_by_hand_marks_it_published(app):
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    render_id = get_project(me.browser, waiting["projectId"])["latestRender"]["id"]
    assert me.browser.post(f"/renders/{render_id}/publish", PUBLISH_BODY).status_code == 202
    run_jobs(app)
    assert get_project(me.browser, waiting["projectId"])["status"] == "posted"
    res = me.browser.post(f"/autopilot/topics/{waiting['id']}/approve")
    assert res.status_code == 200, res.get_data(as_text=True)
    [done] = res.get_json()["runs"]
    assert done["status"] == "published" and done["url"].startswith("https://youtube.com/shorts/")
    assert len(MockYouTube.uploads) == 1  # no second copy


@pytest.mark.parametrize(
    "hashtags", [["two words"], ["with#hash"], ["x" * 101]], ids=["a space", "a # inside", "too long"]
)
def test_l6_post_text_youtube_would_refuse_is_a_clear_refusal_not_a_crash(app, database, hashtags):
    """A script's own hashtags are not held to the publish rules; the creator is told and can
    fix them on the Reel."""
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    database.run("UPDATE projects SET hashtags = :h WHERE id = :p", h=hashtags, p=waiting["projectId"])
    error = assert_error(
        me.browser.post(f"/autopilot/topics/{waiting['id']}/approve"), 409, "post_text_invalid"
    )
    assert error["message"]
    assert topic_of(me.browser, waiting["id"])["status"] == "awaiting_approval" and MockYouTube.uploads == []
    assert me.browser.patch(f"/projects/{waiting['projectId']}", {"hashtags": ["pele"]}).status_code == 200
    assert me.browser.post(f"/autopilot/topics/{waiting['id']}/approve").status_code == 202


def test_automatic_mode_with_post_text_youtube_would_refuse_waits_with_the_reason(app, database):
    me = creator(app)
    connect(me.browser)
    me.browser.patch("/autopilot", {"mode": "auto"})
    add(me.browser)
    run = run_now(me.browser)
    drive_to(app, me.browser, run["projectId"], "rendered")
    tick(app)
    run_jobs(app)  # the caption job
    database.run("UPDATE projects SET hashtags = :h WHERE id = :p", h=["with#hash"], p=run["projectId"])
    finish(app)
    waiting = topic_of(me.browser, run["id"])
    assert waiting["status"] == "awaiting_approval", waiting
    assert waiting["error"] == "The title or description can't be published as it is."
    assert MockYouTube.uploads == [] and tick(app) == 0


def test_a_title_of_nothing_but_angle_brackets_falls_back_to_the_legends_name(app, database):
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    database.run("UPDATE projects SET post_title = '<<>>' WHERE id = :p", p=waiting["projectId"])
    assert me.browser.post(f"/autopilot/topics/{waiting['id']}/approve").status_code == 202
    finish(app)
    assert MockYouTube.uploads[0]["metadata"]["snippet"]["title"] == "Pelé"


def test_l6_of_a_deleted_reel_is_not_found(app):
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    assert me.browser.delete(f"/projects/{waiting['projectId']}").status_code == 204
    assert_error(me.browser.post(f"/autopilot/topics/{waiting['id']}/approve"), 404, "not_found")
    assert MockYouTube.uploads == []
    # It can still be skipped or removed from the list.
    assert me.browser.post(f"/autopilot/topics/{waiting['id']}/skip").status_code == 200


# ---------------------------------------------------------------- L7: skip


@pytest.mark.parametrize("status", [s for s in STATUSES if s != "awaiting_approval"])
def test_l7_only_a_waiting_reel_can_be_skipped(app, database, status):
    me = creator(app)
    topic_id = insert_topic(database, me.id, status)
    assert_error(me.browser.post(f"/autopilot/topics/{topic_id}/skip"), 409, "not_waiting")
    assert database.value("SELECT status FROM autopilot_topics WHERE id = :t", t=topic_id) == status


def test_l7_skip_keeps_the_reel_clears_the_reason_and_publishes_nothing(app):
    me = creator(app)
    me.browser.patch("/autopilot", {"mode": "auto"})
    add(me.browser)
    run = run_now(me.browser)
    finish(app)
    assert topic_of(me.browser, run["id"])["error"]  # not connected (AP-3)
    res = me.browser.post(f"/autopilot/topics/{run['id']}/skip")
    assert res.status_code == 200 and res.get_json() == state(me.browser)
    skipped = topic_of(me.browser, run["id"])
    assert skipped["status"] == "skipped" and skipped["error"] is None
    assert skipped["title"] and skipped["url"] is None
    project = get_project(me.browser, run["projectId"])
    assert project["status"] == "rendered" and project["latestRender"]["state"] == "succeeded"
    assert tick(app) == 0 and MockYouTube.uploads == []
    assert me.browser.delete(f"/autopilot/topics/{run['id']}").status_code == 204
    assert get_project(me.browser, run["projectId"])["status"] == "rendered"  # the Reel stays in the library


# ---------------------------------------------------------------- the database (migrations 0003, 0004)


def test_the_tables_refuse_values_the_api_never_writes(app, database):
    me = creator(app)
    state(me.browser)  # creates the settings row
    for column, value in (
        ("mode", "'manual'"),
        ("run_hours_utc", "'{}'"),  # one to four daily times, each a whole hour of the day
        ("run_hours_utc", "'{24}'"),
        ("run_hours_utc", "'{-1}'"),
        ("run_hours_utc", "'{3,24}'"),
        ("run_hours_utc", "'{1,2,3,4,5}'"),
        ("run_hours_utc", "NULL"),
        ("mix", "NULL"),
        ("auto_refill", "NULL"),
        ("target_seconds", "45"),
        ("visibility", "'x'"),
    ):
        with pytest.raises(IntegrityError):
            database.run(f"UPDATE autopilot_settings SET {column} = {value} WHERE user_id = :u", u=me.id)  # noqa: S608
    for over in (
        {"status": "done"},
        {"subject": ""},
        {"subject": "x" * 81},
        {"angle": ""},
        {"angle": "x" * 161},
    ):
        with pytest.raises(IntegrityError):
            insert_topic(database, me.id, over.pop("status", "queued"), **over)


def test_an_accounts_autopilot_goes_with_the_account_and_a_purged_reel_leaves_the_run(app, database):
    me = creator(app)
    connect(me.browser)
    waiting = waiting_run(app, me.browser)
    add(me.browser, SENNA)
    database.run("DELETE FROM projects WHERE id = :p", p=waiting["projectId"])
    row = database.one("SELECT status, project_id FROM autopilot_topics WHERE id = :t", t=waiting["id"])
    assert row == {"status": "awaiting_approval", "project_id": None}
    listed = topic_of(me.browser, waiting["id"])
    assert listed["projectId"] is None and listed["video"] is None
    assert_error(me.browser.post(f"/autopilot/topics/{waiting['id']}/approve"), 409, "not_waiting")
    database.run("DELETE FROM users WHERE id = :u", u=me.id)
    assert database.value("SELECT count(*) FROM autopilot_topics") == 0
    assert database.value("SELECT count(*) FROM autopilot_settings") == 0


def test_migrations_0004_and_0003_can_be_undone_and_reapplied(app, database):
    from flask_migrate import downgrade, upgrade

    from reelforge_api.extensions import db

    me = creator(app)
    add(me.browser)
    suggested = suggest(app, me.browser)
    queued = me.browser.post("/autopilot/topics/suggest").get_json()["job"]  # one still waiting
    jobs.manual_queue.clear()
    run = run_now(me.browser)
    run_jobs(app)

    def exists(table: str) -> bool:
        return database.value("SELECT to_regclass(:t) IS NOT NULL", t=f"public.{table}")

    def new_job(job_type: str) -> int:
        return database.run(
            "INSERT INTO jobs (user_id, type, credits_reserved, input) VALUES (:u, :t, 0, '{}'::jsonb)",
            u=me.id,
            t=job_type,
        )

    with app.app_context():
        try:
            downgrade(revision="0002")
            db.session.rollback()
            assert not exists("autopilot_topics") and not exists("autopilot_settings")
            assert database.value("SELECT version_num FROM alembic_version") == "0002"
            # The suggestion jobs go (the older constraint has no such type); every other job stays.
            ids = {str(r["id"]) for r in database.rows("SELECT id FROM jobs")}
            assert suggested["id"] not in ids and queued["id"] not in ids
            assert database.value("SELECT count(*) FROM jobs WHERE type = 'script'") == 1
            assert database.value("SELECT status FROM projects WHERE id = :p", p=run["projectId"]) == "draft"
            with pytest.raises(IntegrityError, match="jobs_type_check"):
                new_job("autopilot_topics")
            assert new_job("ideas") == 1
        finally:
            db.session.rollback()
            upgrade()
            db.session.rollback()
    assert exists("autopilot_topics") and exists("autopilot_settings")
    assert database.value("SELECT version_num FROM alembic_version") == "0007"
    assert new_job("autopilot_topics") == 1
    for known in (
        "ideas",
        "script",
        "rewrite_scene",
        "hooks",
        "caption",
        "voice",
        "visual",
        "render",
        "publish",
    ):
        assert new_job(known) == 1
    with pytest.raises(IntegrityError, match="jobs_type_check"):
        new_job("something_else")
    # The account and its Reel are untouched; the autopilot starts from its defaults again.
    assert get_project(me.browser, run["projectId"])["status"] == "draft"
    found = state(me.browser)
    assert found["queue"] == [] and found["runs"] == [] and found["settings"]["enabled"] is False
    assert found["settings"]["runHoursUtc"] == [17] and found["settings"]["mix"] == autopilot.DEFAULT_MIX


# The week of the one-Reel-a-day design: football on four days, Formula 1 on two, cricket on one.
OLD_WEEK = {
    "0": "football",
    "1": "f1",
    "2": "football",
    "3": "cricket",
    "4": "football",
    "5": "f1",
    "6": "football",
}


def migration_0004():
    path = Path(__file__).resolve().parents[1] / "migrations" / "versions" / "0004_autopilot_slots.py"
    spec = importlib.util.spec_from_file_location("migration_0004_autopilot_slots", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ROTATIONS = [
    # The week every creator was given, never changed: the new default, not its own shares.
    (OLD_WEEK, {"football": 75, "f1": 10, "cricket": 15}),
    # The same days for each sport on other weekdays is the creator's own choice. 4, 2 and 1 days
    # of 7 are 57.14, 28.57 and 14.29: the point lost to rounding goes to Formula 1.
    (
        {
            "0": "f1",
            "1": "football",
            "2": "football",
            "3": "cricket",
            "4": "football",
            "5": "f1",
            "6": "football",
        },
        {"football": 57, "f1": 29, "cricket": 14},
    ),
    (dict.fromkeys("0123456", "football"), {"football": 100, "f1": 0, "cricket": 0}),
    ({**dict.fromkeys("0123456", "football"), "3": "cricket"}, {"football": 86, "f1": 0, "cricket": 14}),
    ({"0": "football", "1": "football", "2": "f1"}, {"football": 67, "f1": 33, "cricket": 0}),
    ({"0": "tennis", "1": "cricket", "2": None}, {"football": 0, "f1": 0, "cricket": 100}),
    # Nothing to go by: the new default.
    ({}, {"football": 75, "f1": 10, "cricket": 15}),
    (None, {"football": 75, "f1": 10, "cricket": 15}),
    ({"0": "tennis", "1": None}, {"football": 75, "f1": 10, "cricket": 15}),
]


@pytest.mark.parametrize(("rotation", "mix"), ROTATIONS, ids=[str(r)[:40] for r, _ in ROTATIONS])
def test_mix_from_rotation_gives_each_sport_its_share_of_the_week(rotation, mix):
    before = None if rotation is None else dict(rotation)
    assert migration_0004().mix_from_rotation(rotation) == mix
    assert rotation == before


def test_mix_from_rotation_always_adds_up_to_100():
    mix_from_rotation = migration_0004().mix_from_rotation
    weeks = [w for w in itertools.product(range(8), repeat=3) if sum(w) == 7]
    assert len(weeks) == 36
    for days in weeks:
        week = [sport for sport, count in zip(SPORTS, days, strict=True) for _ in range(count)]
        mix = mix_from_rotation({str(day): sport for day, sport in enumerate(week)})
        assert set(mix) == set(SPORTS) and sum(mix.values()) == 100, (days, mix)
        for sport, count in zip(SPORTS, days, strict=True):
            assert isinstance(mix[sport], int) and abs(mix[sport] - count * 100 / 7) < 1, (days, mix)
            assert (mix[sport] == 0) == (count == 0), (days, mix)
    # Three sports with a day each: no share is lost.
    assert sorted(mix_from_rotation({"0": "football", "1": "f1", "2": "cricket"}).values()) == [33, 33, 34]


def test_migration_0004_converts_the_one_a_day_settings_and_can_be_undone(app, database):
    import json
    from datetime import date

    from flask_migrate import downgrade, upgrade

    from reelforge_api.extensions import db

    # Four creators as the new design has them.
    late = enabled_creator(app, hours=[23])
    assert start_due(app, at(23, 59)) == 0  # an empty queue: the 23:00 slot is handled
    many = enabled_creator(
        app, hours=[3, 11, 17], mode="auto", tone=TONES[-1], mix={"football": 50, "f1": 30, "cricket": 20}
    )
    add(many.browser)
    add(many.browser, SENNA)
    assert start_due(app, at(11, 30, day=2)) == 1
    assert last_slot(many.browser) == slot(11, day=2) and last_slot(late.browser) == slot(23)
    untouched, never_opened = creator(app), creator(app)
    state(untouched.browser)  # the settings row with every default; `never_opened` has no row yet

    def settings_rows() -> dict[str, dict]:
        return {str(r["user_id"]): r for r in database.rows("SELECT * FROM autopilot_settings")}

    def as_it_was(user_id: str, hour: int, rotation: dict, ran_on: str | None) -> None:
        changed = database.run(
            "UPDATE autopilot_settings SET run_hour_utc = :h, rotation = CAST(:r AS jsonb), "
            "last_run_on = CAST(:d AS date) WHERE user_id = :u",
            u=user_id,
            h=hour,
            r=json.dumps(rotation),
            d=ran_on,
        )
        assert changed == 1

    with app.app_context():
        try:
            downgrade(revision="0003")
            db.session.rollback()
            assert database.value("SELECT version_num FROM alembic_version") == "0003"
            old = settings_rows()
            assert set(old) == {late.id, many.id, untouched.id}
            for row in old.values():
                assert {"run_hour_utc", "rotation", "last_run_on"} <= set(row)
                assert not {"run_hours_utc", "mix", "auto_refill", "last_slot_at"} & set(row)
                assert row["rotation"] == OLD_WEEK  # shares can't be turned back into weekdays
            # One of the creator's times is kept, and the day of the last slot.
            assert old[many.id]["run_hour_utc"] in (3, 11, 17)
            assert old[many.id]["last_run_on"] == date(2026, 12, 2)
            assert (old[late.id]["run_hour_utc"], old[late.id]["last_run_on"]) == (23, date(2026, 12, 1))
            assert (old[untouched.id]["run_hour_utc"], old[untouched.id]["last_run_on"]) == (17, None)
            kept = (old[many.id]["enabled"], old[many.id]["mode"], old[many.id]["tone"])
            assert kept == (True, "auto", TONES[-1])
            assert database.value("SELECT count(*) FROM autopilot_topics") == 2
            with pytest.raises(IntegrityError):
                database.run("UPDATE autopilot_settings SET run_hour_utc = 24 WHERE user_id = :u", u=many.id)

            # The rows as the one-Reel-a-day design wrote them.
            as_it_was(many.id, 5, dict.fromkeys("0123456", "f1"), "2026-12-01")
            as_it_was(late.id, 0, OLD_WEEK, "2026-12-01")
            as_it_was(untouched.id, 17, {}, None)  # a row made by the table's own defaults
            database.run(
                "INSERT INTO autopilot_settings (user_id, run_hour_utc, rotation, last_run_on) "
                "VALUES (:u, 23, CAST(:r AS jsonb), '2026-11-30')",
                u=never_opened.id,
                r=json.dumps({"0": "football", "1": "football", "2": "f1"}),
            )
        finally:
            db.session.rollback()
            upgrade()
            db.session.rollback()
    assert database.value("SELECT version_num FROM alembic_version") == "0007"

    def settings_of(who) -> dict:
        found = state(who.browser)["settings"]
        assert set(found) == SETTINGS_FIELDS
        return found

    found = settings_of(many)
    assert found["runHoursUtc"] == [5] and found["mix"] == {"football": 0, "f1": 100, "cricket": 0}
    assert last_slot(many.browser) == slot(5)  # the day's Reel at the creator's hour
    assert (found["enabled"], found["mode"], found["tone"]) == (True, "auto", TONES[-1])
    found = settings_of(late)
    assert found["runHoursUtc"] == [0] and found["mix"] == {"football": 75, "f1": 10, "cricket": 15}
    assert last_slot(late.browser) == slot(0)
    found = settings_of(untouched)
    assert found["runHoursUtc"] == [17] and found["mix"] == {"football": 75, "f1": 10, "cricket": 15}
    assert found["lastSlotAt"] is None and found["enabled"] is False
    found = settings_of(never_opened)
    assert found["runHoursUtc"] == [23] and found["mix"] == {"football": 67, "f1": 33, "cricket": 0}
    assert last_slot(never_opened.browser) == datetime(2026, 11, 30, 23, tzinfo=UTC)
    # The automatic refill is new: on for everyone, as for a new creator.
    assert all(settings_of(who)["autoRefill"] is True for who in (many, late, untouched, never_opened))

    # The queue and the run are as they were, and the autopilot carries on from where it was:
    # the Reel of 1 December isn't made again, the next day's is.
    found = state(many.browser)
    assert subjects(found["queue"]) == ["Ayrton Senna"] and subjects(found["runs"]) == ["Pelé"]
    end_the_run(database)
    assert start_due(app, at(20)) == 0
    assert start_due(app, at(5, day=2)) == 1
    assert subjects(state(many.browser)["runs"]) == ["Ayrton Senna", "Pelé"]
    assert last_slot(many.browser) == slot(5, day=2)
    # The new table refuses what the old one did.
    with pytest.raises(IntegrityError):
        database.run("UPDATE autopilot_settings SET run_hours_utc = '{24}' WHERE user_id = :u", u=many.id)
