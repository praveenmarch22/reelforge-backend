"""Watch numbers of the autopilot Shorts (docs/AUTOPILOT_IDENTITY.md, I-7).

Driven with the offline YouTube mock (`MockYouTube`), as the publishing tests are.
"""

from __future__ import annotations

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest
import requests

from reelforge_api import stats
from reelforge_api.providers import publish
from reelforge_api.providers.publish import (
    ANALYTICS_METRICS,
    ANALYTICS_SCOPE,
    ANALYTICS_URL,
    SCOPES,
    Channel,
    MockYouTube,
    PublishError,
    YouTube,
)
from reelforge_api.sessions import now

from .projects_support import creator, run_jobs, start_project
from .test_autopilot_full import (
    add,
    enabled_creator,
    finish,
    fresh,  # noqa: F401 - autouse fixture
    run_now,
    state,
    topic_of,
)
from .test_autopilot_quiz_more import (
    no_playlists,  # noqa: F401 - autouse fixture
    published_quiz,
    quiz_creator,
    quiz_state,
)
from .test_publishing import BODY as HAND_BODY
from .test_publishing import connect, rendered_project
from .voice_support import no_real_voice_services  # noqa: F401 - autouse fixture


@pytest.fixture(autouse=True)
def mock_stats():
    MockYouTube.statistics, MockYouTube.analytics = {}, {}
    MockYouTube.stats_fail_with = MockYouTube.analytics_fail_with = None
    MockYouTube.no_analytics = False
    MockYouTube.stats_calls = []
    yield
    MockYouTube.stats_fail_with = MockYouTube.analytics_fail_with = None
    MockYouTube.no_analytics = False


def refresh(app, at=None) -> int:
    with app.app_context():
        return stats.refresh_all(at)


def run_of(me, run_id: str) -> dict:
    return next(r for r in quiz_state(me.browser)["runs"] if r["id"] == run_id)


def video_of(database, run: dict) -> str:
    return database.value(
        "SELECT media_id FROM posts WHERE project_id = :p AND state = 'published'", p=run["projectId"]
    )


def test_the_permission_is_asked_when_connecting():
    assert ANALYTICS_SCOPE in SCOPES


def test_a_published_short_gets_its_numbers(app, database):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    assert run["status"] == "published" and run["stats"] is None  # not fetched yet
    assert quiz_state(me.browser)["settings"]["statsAllowed"] is True
    assert refresh(app) == 1
    numbers = run_of(me, run["id"])["stats"]
    assert numbers["views"] == 1000 and numbers["likes"] == 50 and numbers["comments"] == 5
    assert numbers["engagedPercent"] == 70  # 630 of 900
    assert numbers["watchedPercent"] == 70 or numbers["watchedPercent"] == 71  # 70.5 rounded
    assert numbers["watchedSeconds"] == 21
    assert numbers["shares"] == 3 and numbers["subscribersGained"] == 2
    assert numbers["through"] == stats.pacific_day(now()).isoformat()  # YouTube counts days in PT
    assert numbers["refreshedAt"]


def test_numbers_are_not_fetched_again_within_five_hours(app):
    me = quiz_creator(app)
    published_quiz(app, me)
    assert refresh(app) == 1
    assert refresh(app) == 0
    assert refresh(app, now() + timedelta(hours=5, minutes=1)) == 1


def test_shorts_older_than_28_days_are_fetched_once_a_week(app):
    me = quiz_creator(app)
    published_quiz(app, me)
    assert refresh(app) == 1
    day29 = now() + timedelta(days=29)
    assert refresh(app, day29) == 1  # the last fetch is more than 7 days old
    assert refresh(app, day29 + timedelta(days=6)) == 0
    assert refresh(app, day29 + timedelta(days=7, minutes=1)) == 1


def test_without_the_analytics_permission_only_views_likes_and_comments(app, database):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    old = [s for s in SCOPES if s != ANALYTICS_SCOPE]
    database.run("UPDATE youtube_accounts SET scopes = :s", s=old)
    assert quiz_state(me.browser)["settings"]["statsAllowed"] is False
    assert refresh(app) == 1
    numbers = run_of(me, run["id"])["stats"]
    assert numbers["views"] == 1000
    assert (
        numbers["engagedPercent"] is None and numbers["watchedPercent"] is None and numbers["through"] is None
    )
    assert not any(c.startswith("analytics:") for c in MockYouTube.stats_calls)


def test_analytics_not_in_yet_leaves_those_numbers_empty(app):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    MockYouTube.no_analytics = True
    refresh(app)
    numbers = run_of(me, run["id"])["stats"]
    assert numbers["views"] == 1000 and numbers["watchedPercent"] is None


def test_a_withdrawn_analytics_permission_still_saves_the_views(app):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    MockYouTube.analytics_fail_with = "no_permission"
    assert refresh(app) == 1
    assert run_of(me, run["id"])["stats"]["views"] == 1000


def test_a_refused_token_marks_the_channel_reconnect(app, database):
    me = quiz_creator(app)
    published_quiz(app, me)
    MockYouTube.analytics_fail_with = "reconnect_required"
    assert refresh(app) == 0
    assert database.value("SELECT status FROM youtube_accounts") == "reconnect_required"


def test_a_failed_statistics_call_keeps_the_old_numbers_and_tries_again(app):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    refresh(app)
    MockYouTube.stats_fail_with = "upload_failed"
    later = now() + timedelta(hours=6)
    assert refresh(app, later) == 0
    assert run_of(me, run["id"])["stats"]["views"] == 1000
    MockYouTube.stats_fail_with = None
    MockYouTube.statistics = {}
    assert refresh(app, later) == 1


def test_a_short_deleted_on_youtube_keeps_its_last_numbers(app, database):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    refresh(app)
    video = video_of(database, run)
    MockYouTube.statistics = {}
    original = MockYouTube.video_statistics

    def without(self, token, ids):
        return {k: v for k, v in original(self, token, ids).items() if k != video}

    MockYouTube.video_statistics = without
    try:
        assert refresh(app, now() + timedelta(hours=6)) == 0
    finally:
        MockYouTube.video_statistics = original
    assert run_of(me, run["id"])["stats"]["views"] == 1000


def test_numbers_update_on_the_next_fetch(app, database):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    refresh(app)
    video = video_of(database, run)
    MockYouTube.statistics = {video: {"view": 2500, "like": None, "comment": 9}}
    refresh(app, now() + timedelta(hours=6))
    numbers = run_of(me, run["id"])["stats"]
    assert numbers["views"] == 2500 and numbers["likes"] is None and numbers["comments"] == 9


def test_a_reel_posted_by_hand_is_not_fetched(app):
    me = quiz_creator(app)
    start_project(me.browser)  # not published, and not an autopilot run
    assert refresh(app) == 0
    assert MockYouTube.stats_calls == []


def test_one_channel_in_trouble_doesnt_stop_the_others(app, monkeypatch):
    first, second = quiz_creator(app), quiz_creator(app)
    published_quiz(app, first)
    published_quiz(app, second)
    calls = {"n": 0}
    real = stats.refresh_account

    def flaky(account_id, at=None):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("boom")
        return real(account_id, at)

    monkeypatch.setattr(stats, "refresh_account", flaky)
    assert refresh(app) == 1


def test_stats_json_handles_missing_numbers():
    row = stats.PostStats(views=10, likes=None, comments=None, refreshed_at=now())
    out = stats.stats_json(row)
    assert out["views"] == 10 and out["engagedPercent"] is None and out["through"] is None
    assert stats.stats_json(None) is None
    zero = stats.PostStats(views=0, analytics_views=0, engaged_views=0, refreshed_at=now())
    assert stats.stats_json(zero)["engagedPercent"] is None  # no division by zero


# ================================================================ added by the Tester
# Edge cases of I-7 (docs/AUTOPILOT_IDENTITY.md, "How I-7 works"). Made-up channel and video ids only.


def account_of(database, user_id: str):
    return database.value("SELECT id FROM youtube_accounts WHERE user_id = :u", u=user_id)


def saved_rows(database) -> int:
    return database.value("SELECT count(*) FROM post_stats")


def published_post(database, run: dict) -> dict:
    return database.one(
        "SELECT * FROM posts WHERE project_id = :p AND state = 'published' ORDER BY created_at DESC LIMIT 1",
        p=run["projectId"],
    )


def more_posts(database, run: dict, n: int, published_at=None) -> list[str]:
    """`n` more published YouTube posts of the run's project (each from an older render of it, as
    one post per render is allowed), so that many Shorts are due without making many Reels.
    Returns their video ids."""
    post = published_post(database, run)
    ids = []
    for i in range(n):
        video = f"extra-video-{i}"
        render = database.value(
            "INSERT INTO renders (project_id, timeline_version, timeline, state, created_at) "
            "SELECT project_id, timeline_version, timeline, 'succeeded', created_at - interval '1 hour' "
            "FROM renders WHERE id = :r RETURNING id",
            r=post["render_id"],
        )
        database.run(
            "INSERT INTO posts (project_id, render_id, platform, youtube_account_id, caption, state, "
            "media_id, published_at, created_at) VALUES (:p, :r, 'youtube', :a, '', 'published', :m, :at, "
            ":created)",
            p=post["project_id"],
            r=render,
            a=post["youtube_account_id"],
            m=video,
            at=published_at or post["published_at"],
            created=post["created_at"] - timedelta(seconds=i + 1),  # the run still shows its own post
        )
        ids.append(video)
    return ids


def first_video(database, run: dict) -> str:
    return database.value(
        "SELECT media_id FROM posts WHERE project_id = :p AND media_id NOT LIKE 'extra-video-%'",
        p=run["projectId"],
    )


def published_legend(app):
    me = enabled_creator(app, mode="auto")
    add(me.browser)
    run = run_now(me.browser)
    finish(app)
    found = topic_of(me.browser, run["id"])
    assert found["status"] == "published", found
    return me, found


def statistics_calls() -> list[str]:
    return [c for c in MockYouTube.stats_calls if c.startswith("statistics:")]


def analytics_calls() -> list[str]:
    return [c.removeprefix("analytics:") for c in MockYouTube.stats_calls if c.startswith("analytics:")]


# ---------------------------------------------------------------- which Shorts are fetched


def test_tester_each_channel_is_fetched_with_its_own_shorts_and_numbers(app, database):
    first, second = quiz_creator(app), quiz_creator(app)
    run1, run2 = published_quiz(app, first), published_quiz(app, second)
    video1, video2 = video_of(database, run1), video_of(database, run2)
    MockYouTube.statistics = {
        video1: {"view": 11, "like": 1, "comment": 0},
        video2: {"view": 22, "like": 2, "comment": 0},
    }
    with app.app_context():
        assert stats.refresh_account(account_of(database, first.id)) == 1
    assert analytics_calls() == [video1]  # the other creator's Short is not asked for
    assert run_of(first, run1["id"])["stats"]["views"] == 11
    assert run_of(second, run2["id"])["stats"] is None
    assert refresh(app) == 1  # only the second is due now
    assert run_of(second, run2["id"])["stats"]["views"] == 22
    assert run_of(first, run1["id"])["stats"]["views"] == 11


def test_tester_a_channel_waiting_to_be_reconnected_is_not_fetched(app, database):
    me = quiz_creator(app)
    published_quiz(app, me)
    database.run("UPDATE youtube_accounts SET status = 'reconnect_required'")
    assert refresh(app) == 0
    assert MockYouTube.stats_calls == []


def test_tester_a_reel_published_to_youtube_by_hand_is_not_fetched(app, database):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    _project, render_id = rendered_project(app, me.browser)
    res = me.browser.post(f"/renders/{render_id}/publish", HAND_BODY)
    assert res.status_code == 202, res.get_data(as_text=True)
    run_jobs(app)
    published = "SELECT count(*) FROM posts WHERE state = 'published' AND platform = 'youtube'"
    assert database.value(published) == 2
    assert refresh(app) == 1
    assert statistics_calls() == ["statistics:1"]
    assert analytics_calls() == [video_of(database, run)]


def test_tester_a_legends_run_gets_its_numbers_on_the_legends_page(app):
    me, run = published_legend(app)
    assert run["stats"] is None
    assert state(me.browser)["settings"]["statsAllowed"] is True
    assert refresh(app) == 1
    numbers = topic_of(me.browser, run["id"])["stats"]
    assert numbers["views"] == 1000 and numbers["engagedPercent"] == 70 and numbers["watchedSeconds"] == 21


def test_tester_a_short_published_exactly_28_days_ago_is_refreshed_one_a_second_older_is_not(app, database):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    at = now()
    database.run("UPDATE posts SET published_at = :t WHERE state = 'published'", t=at - timedelta(days=28))
    more_posts(database, run, 1, published_at=at - timedelta(days=28, seconds=1))
    assert refresh(app, at - timedelta(hours=6)) == 2  # never fetched: both get their numbers once
    MockYouTube.stats_calls.clear()
    assert refresh(app, at) == 1  # 6 hours later only the one still inside the 28 days
    assert statistics_calls() == ["statistics:1"]
    assert analytics_calls() == [first_video(database, run)]


def test_tester_a_short_older_than_28_days_is_fetched_once_then_weekly(app, database):
    me = quiz_creator(app)
    published_quiz(app, me)
    at = now()
    database.run("UPDATE posts SET published_at = :t WHERE state = 'published'", t=at - timedelta(days=40))
    assert refresh(app, at) == 1  # no numbers yet: fetched whatever its age
    assert refresh(app, at + timedelta(hours=6)) == 0
    assert refresh(app, at + timedelta(days=6, hours=23)) == 0
    assert refresh(app, at + timedelta(days=7, minutes=1)) == 1


def test_tester_the_analytics_days_are_youtubes_pacific_days(app, database, monkeypatch):
    """A Short published at 03:00 UTC was published the evening before in Pacific Time."""
    from datetime import UTC, datetime

    me = quiz_creator(app)
    published_quiz(app, me)
    database.run(
        "UPDATE posts SET published_at = :t WHERE state = 'published'",
        t=datetime(2026, 12, 3, 3, 0, tzinfo=UTC),
    )
    asked = []

    def record(self, token, video_id, start, end):
        asked.append((start, end))

    monkeypatch.setattr(MockYouTube, "video_analytics", record)
    refresh(app, datetime(2026, 12, 7, 6, 35, tzinfo=UTC))  # 22:35 on the 6th in Pacific Time
    assert asked == [("2026-12-02", "2026-12-06")]


def test_tester_more_than_50_due_shorts_are_asked_for_50_at_a_time(app, database):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    more_posts(database, run, 50)
    MockYouTube.no_analytics = True
    assert refresh(app) == 51
    assert statistics_calls() == ["statistics:50", "statistics:1"]
    assert database.value("SELECT count(*) FROM post_stats WHERE views = 1000") == 51


def test_tester_a_failed_second_batch_keeps_the_first_batch(app, database, monkeypatch):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    more_posts(database, run, 50)
    MockYouTube.no_analytics = True
    original = MockYouTube.video_statistics
    calls = {"n": 0}

    def second_fails(self, token, ids):
        calls["n"] += 1
        if calls["n"] == 2:
            raise PublishError("quota_exceeded")
        return original(self, token, ids)

    monkeypatch.setattr(MockYouTube, "video_statistics", second_fails)
    assert refresh(app) == 50
    assert saved_rows(database) == 50
    monkeypatch.setattr(MockYouTube, "video_statistics", original)
    assert refresh(app) == 1  # the one left is tried again next time


# ---------------------------------------------------------------- Analytics answers


def test_tester_zero_views_and_missing_analytics_columns(app, database):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    video = video_of(database, run)
    MockYouTube.statistics = {video: {"view": 0, "like": 0, "comment": 0}}
    MockYouTube.analytics = {video: {"views": 0.0, "engagedViews": 0.0}}
    refresh(app)
    numbers = run_of(me, run["id"])["stats"]
    assert (numbers["views"], numbers["likes"], numbers["comments"]) == (0, 0, 0)
    assert numbers["engagedPercent"] is None  # no division by zero
    assert numbers["watchedPercent"] is None and numbers["watchedSeconds"] is None
    assert numbers["shares"] is None and numbers["subscribersGained"] is None

    MockYouTube.analytics = {video: {"views": 900.0, "averageViewPercentage": 55.4}}
    refresh(app, now() + timedelta(hours=6))
    numbers = run_of(me, run["id"])["stats"]
    assert numbers["watchedPercent"] == 55 and numbers["watchedSeconds"] is None
    assert numbers["engagedPercent"] is None


def test_tester_analytics_numbers_once_in_are_not_wiped_by_an_empty_answer(app):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    MockYouTube.no_analytics = True
    refresh(app)
    assert run_of(me, run["id"])["stats"]["through"] is None
    MockYouTube.no_analytics = False
    refresh(app, now() + timedelta(hours=6))
    assert run_of(me, run["id"])["stats"]["watchedPercent"] in (70, 71)
    MockYouTube.no_analytics = True
    refresh(app, now() + timedelta(hours=12))
    numbers = run_of(me, run["id"])["stats"]
    assert numbers["watchedPercent"] in (70, 71) and numbers["through"] is not None


def test_tester_analytics_failing_for_other_reasons_keeps_the_views_and_asks_every_short(app, database):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    more_posts(database, run, 2)
    MockYouTube.analytics_fail_with = "upload_failed"
    assert refresh(app) == 3
    assert len(analytics_calls()) == 3  # not taken for a missing permission
    assert run_of(me, run["id"])["stats"]["views"] == 1000


def test_tester_a_missing_permission_stops_analytics_calls_for_the_rest_of_the_run(app, database):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    more_posts(database, run, 2)
    MockYouTube.analytics_fail_with = "no_permission"
    assert refresh(app) == 3
    assert len(analytics_calls()) == 1


def test_tester_a_refused_token_on_the_statistics_call_marks_the_channel_reconnect(app, database):
    """Design: "A refused token marks the channel 'reconnect' as uploads do." Without the
    Analytics permission the statistics call is the only call that can be refused."""
    me = quiz_creator(app)
    published_quiz(app, me)
    MockYouTube.stats_fail_with = "reconnect_required"
    assert refresh(app) == 0
    assert database.value("SELECT status FROM youtube_accounts") == "reconnect_required"


def test_tester_the_count_returned_matches_what_was_saved_when_analytics_refuses_the_token(
    app, database, monkeypatch
):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    second = more_posts(database, run, 1, published_at=now())[0]  # after the first: asked second
    original = MockYouTube.video_analytics

    def refused_for_second(self, token, video_id, start, end):
        if video_id == second:
            raise PublishError("reconnect_required")
        return original(self, token, video_id, start, end)

    monkeypatch.setattr(MockYouTube, "video_analytics", refused_for_second)
    returned = refresh(app)
    assert database.value("SELECT status FROM youtube_accounts") == "reconnect_required"
    assert returned == saved_rows(database), f"returned {returned}, saved {saved_rows(database)}"


# ---------------------------------------------------------------- reconnecting


def test_tester_reconnecting_an_older_connection_turns_the_watch_numbers_on(app, database):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    database.run("UPDATE youtube_accounts SET scopes = :s", s=[s for s in SCOPES if s != ANALYTICS_SCOPE])
    before = account_of(database, me.id)
    assert quiz_state(me.browser)["settings"]["statsAllowed"] is False
    refresh(app)
    assert run_of(me, run["id"])["stats"]["watchedPercent"] is None
    connect(me.browser)  # Change channel, the same channel
    assert account_of(database, me.id) == before
    assert quiz_state(me.browser)["settings"]["statsAllowed"] is True
    refresh(app, now() + timedelta(hours=6))
    assert run_of(me, run["id"])["stats"]["watchedPercent"] in (70, 71)


def test_tester_disconnecting_deletes_the_numbers_of_that_channel_only(app, database):
    """F3 deletes the account row and, with it, the numbers read with its permission (QAT Q-4).
    Another creator's numbers stay."""
    me, other = quiz_creator(app), quiz_creator(app)
    run, kept = published_quiz(app, me), published_quiz(app, other)
    refresh(app)
    assert saved_rows(database) == 2
    res = me.browser.delete("/connections/youtube")
    assert res.status_code in (200, 204), res.get_data(as_text=True)
    assert run_of(me, run["id"])["stats"] is None
    assert run_of(other, kept["id"])["stats"]["views"] == 1000
    assert saved_rows(database) == 1


def test_tester_after_changing_to_another_channel_the_new_channels_shorts_still_get_watch_numbers(
    app, database, monkeypatch
):
    """Change channel to a different channel keeps the account row, so the old channel's Shorts
    are still asked for, with the new channel's token. The Analytics API refuses a video of
    another channel (403 forbidden, which the client now maps to `upload_failed`); that must not
    stop the new channel's Shorts from getting their watch numbers (QAT-003)."""
    me = quiz_creator(app)
    old = published_quiz(app, me)
    old_video = video_of(database, old)
    database.run(
        "UPDATE posts SET published_at = published_at - interval '1 day' WHERE media_id = :m", m=old_video
    )
    monkeypatch.setattr(
        MockYouTube,
        "channel",
        lambda self, token: Channel(id="UCmockotherchannel", title="Other", picture_url=""),
    )
    connect(me.browser)
    new_video = more_posts(database, old, 1, published_at=now())[0]  # a Short on the new channel
    original = MockYouTube.video_analytics

    def not_mine(self, token, video_id, start, end):
        if video_id == old_video:
            raise PublishError("upload_failed", "YouTube refused the request (403 forbidden)")
        return original(self, token, video_id, start, end)

    monkeypatch.setattr(MockYouTube, "video_analytics", not_mine)
    refresh(app)
    assert new_video in analytics_calls(), MockYouTube.stats_calls


# ---------------------------------------------------------------- settings answer, schedule, table


def test_tester_stats_allowed_is_false_without_a_channel(app):
    me = creator(app)
    assert quiz_state(me.browser)["settings"]["statsAllowed"] is False
    assert state(me.browser)["settings"]["statsAllowed"] is False


def test_tester_the_task_runs_every_6_hours_at_minute_35_on_the_maintenance_queue(app):
    from celery.schedules import crontab

    from reelforge_api.tasks.jobs import autopilot_stats

    celery = app.extensions["celery"]
    entries = [e for e in celery.conf.beat_schedule.values() if e["task"] == "autopilot.stats"]
    assert len(entries) == 1
    assert entries[0]["schedule"] == crontab(hour="*/6", minute=35)
    assert entries[0]["schedule"].hour == {0, 6, 12, 18} and entries[0]["schedule"].minute == {35}
    assert entries[0]["options"]["queue"] == "maintenance"
    assert "autopilot.stats" in celery.tasks
    me = quiz_creator(app)
    published_quiz(app, me)
    with app.app_context():
        assert autopilot_stats() == 1


def test_tester_deleting_a_post_deletes_its_numbers(app, database):
    me = quiz_creator(app)
    run = published_quiz(app, me)
    refresh(app)
    assert saved_rows(database) == 1
    database.run("DELETE FROM posts WHERE project_id = :p", p=run["projectId"])
    assert saved_rows(database) == 0


def test_tester_migration_0007_can_be_undone_and_reapplied(app, database):
    from flask_migrate import downgrade, upgrade

    from reelforge_api.extensions import db

    me = quiz_creator(app)
    published_quiz(app, me)
    refresh(app)
    assert saved_rows(database) == 1
    posts_before = database.value("SELECT count(*) FROM posts")

    def table() -> bool:
        found = "SELECT count(*) FROM information_schema.tables WHERE table_name = 'post_stats'"
        return bool(database.value(found))

    with app.app_context():
        try:
            downgrade(revision="0006")
            db.session.rollback()
            assert database.value("SELECT version_num FROM alembic_version") == "0006"
            assert not table()
            assert database.value("SELECT count(*) FROM posts") == posts_before
        finally:
            db.session.rollback()
            upgrade()
            db.session.rollback()
    assert database.value("SELECT version_num FROM alembic_version") == "0007"
    assert table() and saved_rows(database) == 0
    assert refresh(app, now() + timedelta(hours=6)) == 1  # works again on the new table


# ---------------------------------------------------------------- the real YouTube client (requests mocked)


SETTINGS = SimpleNamespace(
    youtube_client_id="client", youtube_client_secret="secret", youtube_redirect_uri="http://x", env="test"
)


def answer(status: int, body) -> requests.Response:
    res = requests.Response()
    res.status_code = status
    res._content = json.dumps(body).encode()
    res.headers["Content-Type"] = "application/json"
    return res


@pytest.fixture
def google(monkeypatch):
    """Stands in for `requests.get` in the YouTube client: answers in turn (the last one again
    when they run out) and records the calls."""
    box = {"answers": [], "calls": []}

    def fake(url, params=None, headers=None, timeout=None):
        box["calls"].append({"url": url, "params": params, "headers": headers, "timeout": timeout})
        return box["answers"].pop(0) if len(box["answers"]) > 1 else box["answers"][0]

    monkeypatch.setattr(publish.requests, "get", fake)
    return box


def test_tester_statistics_asks_videos_list_and_reads_the_counts(google):
    items = [
        {"id": "vidA", "statistics": {"viewCount": "1200", "likeCount": "30", "commentCount": "4"}},
        {"id": "vidB", "statistics": {"viewCount": "7", "commentCount": "0"}},  # likes hidden
        {"id": "vidC", "statistics": {"viewCount": "5", "likeCount": "1"}},  # comments off
    ]
    google["answers"] = [answer(200, {"items": items})]
    out = YouTube(SETTINGS).video_statistics("tok", ["vidA", "vidB", "vidC", "vidGone"])
    call = google["calls"][0]
    assert call["url"] == "https://www.googleapis.com/youtube/v3/videos"
    assert call["params"]["part"] == "statistics" and call["params"]["id"] == "vidA,vidB,vidC,vidGone"
    assert call["headers"]["Authorization"] == "Bearer tok"
    assert call["timeout"]
    assert out["vidA"] == {"view": 1200, "like": 30, "comment": 4}
    assert out["vidB"] == {"view": 7, "like": None, "comment": 0}
    assert out["vidC"] == {"view": 5, "like": 1, "comment": None}
    assert "vidGone" not in out  # deleted on YouTube


def test_tester_analytics_asks_one_video_between_two_days(google):
    headers = [{"name": n} for n in ANALYTICS_METRICS]
    google["answers"] = [answer(200, {"columnHeaders": headers, "rows": [[900, 630, 21, 70.5, 3, 2]]})]
    out = YouTube(SETTINGS).video_analytics("tok", "vidA", "2026-12-01", "2026-12-07")
    call = google["calls"][0]
    assert call["url"] == ANALYTICS_URL == "https://youtubeanalytics.googleapis.com/v2/reports"
    assert call["params"]["ids"] == "channel==MINE"
    assert call["params"]["filters"] == "video==vidA"
    assert (call["params"]["startDate"], call["params"]["endDate"]) == ("2026-12-01", "2026-12-07")
    assert set(call["params"]["metrics"].split(",")) == {
        "views", "engagedViews", "averageViewDuration", "averageViewPercentage", "shares",
        "subscribersGained",
    }  # fmt: skip
    assert call["headers"]["Authorization"] == "Bearer tok"
    assert out == {
        "views": 900.0, "engagedViews": 630.0, "averageViewDuration": 21.0, "averageViewPercentage": 70.5,
        "shares": 3.0, "subscribersGained": 2.0,
    }  # fmt: skip


def test_tester_analytics_with_no_rows_yet_is_none(google):
    headers = [{"name": n} for n in ANALYTICS_METRICS]
    google["answers"] = [answer(200, {"columnHeaders": headers, "rows": []})]
    assert YouTube(SETTINGS).video_analytics("tok", "vidA", "2026-12-06", "2026-12-07") is None
    google["answers"] = [answer(200, {"columnHeaders": headers})]
    assert YouTube(SETTINGS).video_analytics("tok", "vidA", "2026-12-06", "2026-12-07") is None


def test_tester_analytics_with_a_row_of_zeros_is_none(google):
    """Before YouTube has processed a day it may answer one row of zeros (QAT Q-2)."""
    headers = [{"name": n} for n in ANALYTICS_METRICS]
    google["answers"] = [answer(200, {"columnHeaders": headers, "rows": [[0, 0, 0, 0, 0, 0]]})]
    assert YouTube(SETTINGS).video_analytics("tok", "vidA", "2026-12-06", "2026-12-07") is None


SCOPE_INFO = {
    "@type": "type.googleapis.com/google.rpc.ErrorInfo",
    "reason": "ACCESS_TOKEN_SCOPE_INSUFFICIENT",
    "domain": "googleapis.com",
}


def test_tester_analytics_keeps_only_the_columns_it_asked_for(google):
    body = {"columnHeaders": [{"name": "views"}, {"name": "somethingElse"}], "rows": [[12, 99]]}
    google["answers"] = [answer(200, body)]
    assert YouTube(SETTINGS).video_analytics("tok", "vidA", "2026-12-06", "2026-12-07") == {"views": 12.0}


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (403, {"error": {"code": 403, "errors": [{"reason": "insufficientPermissions"}]}}, "no_permission"),
        # Google's newer error format: the reason only in `details` (ErrorInfo).
        (
            403,
            {"error": {"code": 403, "status": "PERMISSION_DENIED", "details": [SCOPE_INFO]}},
            "no_permission",
        ),
        # A 403 that isn't about the scope (another channel's video, the API switched off) (QAT-003).
        (403, {"error": {"code": 403, "status": "PERMISSION_DENIED"}}, "upload_failed"),
        (403, {"error": {"code": 403, "errors": [{"reason": "forbidden"}]}}, "upload_failed"),
        (401, {"error": {"code": 401, "status": "UNAUTHENTICATED"}}, "reconnect_required"),
        (403, {"error": {"code": 403, "errors": [{"reason": "quotaExceeded"}]}}, "quota_exceeded"),
        (500, {"error": {"code": 500}}, "upload_failed"),
    ],
    ids=[
        "403 insufficientPermissions",
        "403 ACCESS_TOKEN_SCOPE_INSUFFICIENT in details",
        "403 PERMISSION_DENIED alone",
        "403 forbidden",
        "401",
        "403 quotaExceeded",
        "500",
    ],
)
def test_tester_analytics_errors_are_mapped(google, status, body, code):
    google["answers"] = [answer(status, body)]
    with pytest.raises(PublishError) as raised:
        YouTube(SETTINGS).video_analytics("tok", "vidA", "2026-12-06", "2026-12-07")
    assert raised.value.code == code


@pytest.mark.parametrize(
    ("status", "body", "code"),
    [
        (401, {"error": {"code": 401, "status": "UNAUTHENTICATED"}}, "reconnect_required"),
        (403, {"error": {"code": 403, "errors": [{"reason": "quotaExceeded"}]}}, "quota_exceeded"),
    ],
    ids=["401", "403 quotaExceeded"],
)
def test_tester_statistics_errors_are_mapped(google, status, body, code):
    google["answers"] = [answer(status, body)]
    with pytest.raises(PublishError) as raised:
        YouTube(SETTINGS).video_statistics("tok", ["vidA"])
    assert raised.value.code == code


def test_tester_a_5xx_on_statistics_is_tried_again(google):
    ok = answer(200, {"items": [{"id": "vidA", "statistics": {"viewCount": "3"}}]})
    google["answers"] = [answer(503, {}), ok]
    assert YouTube(SETTINGS).video_statistics("tok", ["vidA"])["vidA"]["view"] == 3
    assert len(google["calls"]) == 2
