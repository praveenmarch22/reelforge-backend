"""The quiz autopilot and the autopilot playlists (docs/AUTOPILOT_QUIZ.md: L9 to L11, Q-1 to Q-6).

Everything runs with the offline mocks, driven as in `test_autopilot_full.py`.
"""

from __future__ import annotations

import pytest

from reelforge_api import quiz
from reelforge_api.job_types import Unusable, check_quiz, checked_questions, shuffled
from reelforge_api.providers.llm import MockLLM
from reelforge_api.providers.publish import MockYouTube

from .projects_support import balance, creator, get_project, run_jobs
from .support import assert_error, assert_invalid
from .test_autopilot_full import (
    TOPIC,
    add,
    at,
    finish,
    fresh,  # noqa: F401 - autouse fixture
    it_is,
    run_now,
    start_due,
    state,
)
from .test_generate_and_timeline import timeline
from .test_publishing import connect
from .voice_support import no_real_voice_services  # noqa: F401 - autouse fixture


@pytest.fixture(autouse=True)
def no_playlists():
    MockYouTube.playlists.clear()
    MockYouTube.playlist_fail_with = None
    yield
    MockYouTube.playlists.clear()
    MockYouTube.playlist_fail_with = None


def quiz_state(browser) -> dict:
    res = browser.get("/autopilot/quiz")
    assert res.status_code == 200, res.get_data(as_text=True)
    return res.get_json()


def run_quiz(browser) -> dict:
    res = browser.post("/autopilot/quiz/run")
    assert res.status_code == 202, res.get_data(as_text=True)
    return next(r for r in res.get_json()["runs"] if r["status"] == "running")


def quiz_run(browser, run_id: str) -> dict:
    return next(r for r in quiz_state(browser)["runs"] if r["id"] == run_id)


def quiz_creator(app, **settings):
    me = creator(app)
    connect(me.browser)
    res = me.browser.patch("/autopilot/quiz", {"enabled": True, **settings})
    assert res.status_code == 200, res.get_data(as_text=True)
    return me


# ---------------------------------------------------------------- L9, L10


def test_l9_the_defaults(app):
    me = creator(app)
    found = quiz_state(me.browser)
    assert set(found) == {"settings", "runs"}
    assert found["runs"] == []
    settings = found["settings"]
    assert settings["enabled"] is False and settings["mode"] == "approve"
    assert settings["runHoursUtc"] == [14]
    assert settings["mix"] == {"football": 100, "f1": 0, "cricket": 0}
    assert settings["playlistTitle"] == "Sports Quiz" and settings["playlist"] is None
    assert settings["playlistAllowed"] is False
    # The legends autopilot keeps its own settings.
    assert state(me.browser)["settings"]["playlistTitle"] == "Sports Legends"
    assert state(me.browser)["settings"]["runHoursUtc"] == [17]


def test_l10_saves_the_quiz_settings_apart_from_the_legends_ones(app):
    me = creator(app)
    connect(me.browser)
    body = {
        "enabled": True,
        "mode": "auto",
        "runHoursUtc": [20, 9],
        "mix": {"football": 50, "f1": 0, "cricket": 50},
        "visibility": "unlisted",
        "playlistTitle": "  Football Quiz  ",
    }
    res = me.browser.patch("/autopilot/quiz", body)
    assert res.status_code == 200, res.get_data(as_text=True)
    settings = res.get_json()["settings"]
    assert settings["enabled"] is True and settings["mode"] == "auto"
    assert settings["runHoursUtc"] == [9, 20] and settings["visibility"] == "unlisted"
    assert settings["mix"] == {"football": 50, "f1": 0, "cricket": 50}
    assert settings["playlistTitle"] == "Football Quiz" and settings["playlistAllowed"] is True
    legends = state(me.browser)["settings"]
    assert legends["enabled"] is False and legends["mode"] == "approve" and legends["runHoursUtc"] == [17]


def test_l10_has_the_same_rules_as_l2(app):
    me = creator(app)
    assert_error(me.browser.patch("/autopilot/quiz", {"enabled": True}), 409, "not_connected")
    assert_invalid(me.browser.patch("/autopilot/quiz", {"runHoursUtc": [9, 9]}), "runHoursUtc")
    assert_invalid(me.browser.patch("/autopilot/quiz", {"runHoursUtc": []}), "runHoursUtc")
    assert_invalid(me.browser.patch("/autopilot/quiz", {"mix": {"football": 90}}), "mix")
    assert_invalid(me.browser.patch("/autopilot/quiz", {"playlistTitle": "x" * 61}), "playlistTitle")
    # Settings only the legends autopilot has are refused.
    assert_invalid(me.browser.patch("/autopilot/quiz", {"autoRefill": True}), "autoRefill")
    # An empty name means no playlist.
    assert (
        me.browser.patch("/autopilot/quiz", {"playlistTitle": ""}).get_json()["settings"]["playlistTitle"]
        == ""
    )


def test_the_quiz_endpoints_need_a_signed_in_verified_user(app):
    from .support import Browser

    anonymous = Browser(app)
    assert_error(anonymous.get("/autopilot/quiz"), 401, "not_authenticated")
    assert_error(anonymous.patch("/autopilot/quiz", {}), 401, "not_authenticated")
    assert_error(anonymous.post("/autopilot/quiz/run"), 401, "not_authenticated")


# ---------------------------------------------------------------- L11 and a whole run


def test_l11_makes_a_checked_three_question_quiz(app):
    me = creator(app)
    before = balance(me.browser)
    run = run_quiz(me.browser)
    assert run["category"] == "football" and run["subject"] == "Football quiz"
    assert_error(me.browser.post("/autopilot/quiz/run"), 409, "not_started")  # one at a time
    run_jobs(app)
    project = get_project(me.browser, run["projectId"])
    assert project["title"] == "Football legends quiz"
    scenes = project["scenes"]
    assert len(scenes) == 8
    assert all(s["visualSource"] == "stock" for s in scenes)
    queries = [s["stockQuery"] for s in scenes]
    assert queries[0] != queries[1] != queries[2] and queries[1] == queries[3]
    assert scenes[1]["narration"].startswith("Question one. Which football legend set record number 1?")
    first = project["settings"]["quiz"]["questions"][0]
    o, right = first["options"], first["answer"]
    assert sorted(o) == ["Legend 1A", "Legend 1B", "Legend 1C"]
    assert o[right] == "Legend 1B"  # the mock's right option (1 % 3), moved by the shuffle
    assert f"Is it A, {o[0]}; B, {o[1]}; or C, {o[2]}?" in scenes[1]["narration"]
    assert scenes[2]["narration"] == f"It's {'ABC'[right]}, Legend 1B! Record number 1 still stands."
    # The right answers aren't all on one letter.
    assert len({q["answer"] for q in project["settings"]["quiz"]["questions"]}) > 1
    assert project["settings"]["showCaptions"] is False
    assert len(project["settings"]["quiz"]["questions"]) == 3
    assert balance(me.browser) == before - autopilot_quiz_cost()
    assert quiz_run(me.browser, run["id"])["angle"] == "Which football legend set record number 1?"
    # Quiz runs aren't shown on the legends tab.
    assert state(me.browser)["runs"] == []


def autopilot_quiz_cost() -> int:
    from reelforge_api.script_rules import JOB_COSTS

    return JOB_COSTS["quiz"]


def test_the_timeline_gives_each_scene_its_part_of_the_quiz_card(app):
    me = creator(app)
    run = run_quiz(me.browser)
    run_jobs(app)
    found = timeline(me.browser, run["projectId"])["timeline"]
    parts = [s.get("quiz") for s in found["scenes"]]
    assert [p["kind"] for p in parts] == ["intro", *["question", "answer"] * 3, "outro"]
    question, answer = parts[1], parts[2]
    assert question["title"] == "FOOTBALL LEGENDS QUIZ"
    assert (question["number"], question["total"], question["countdownSeconds"]) == (
        1,
        3,
        quiz.COUNTDOWN_SECONDS,
    )
    assert sorted(question["options"]) == ["Legend 1A", "Legend 1B", "Legend 1C"]
    assert question["options"][question["answer"]] == "Legend 1B"
    assert answer["countdownSeconds"] == 0 and answer["fact"] == "Record number 1 still stands."
    # A question scene lasts its voice plus the countdown.
    fps = found["fps"]
    assert found["scenes"][1]["durationInFrames"] >= quiz.COUNTDOWN_SECONDS * fps
    assert sum(s["durationInFrames"] for s in found["scenes"]) == found["durationInFrames"]


def test_q5_reordered_scenes_end_the_quiz_layout(app):
    me = creator(app)
    run = run_quiz(me.browser)
    run_jobs(app)
    project = get_project(me.browser, run["projectId"])
    ids = [s["id"] for s in project["scenes"]]
    res = me.browser.post(
        f"/projects/{project['id']}/scenes/reorder", {"sceneIds": [ids[0], ids[2], ids[1], *ids[3:]]}
    )
    assert res.status_code == 200, res.get_data(as_text=True)
    assert all("quiz" not in s for s in timeline(me.browser, project["id"])["timeline"]["scenes"])


def test_q5_an_edited_quiz_renders_as_an_ordinary_reel(app):
    me = creator(app)
    run = run_quiz(me.browser)
    run_jobs(app)
    project = get_project(me.browser, run["projectId"])
    res = me.browser.delete(f"/scenes/{project['scenes'][-1]['id']}")
    assert res.status_code in (200, 204), res.get_data(as_text=True)
    assert all("quiz" not in s for s in timeline(me.browser, project["id"])["timeline"]["scenes"])


def test_a_quiz_run_goes_all_the_way_and_waits_for_approval(app):
    me = quiz_creator(app)
    run = run_quiz(me.browser)
    finish(app)
    assert quiz_run(me.browser, run["id"])["status"] == "awaiting_approval"
    res = me.browser.post(f"/autopilot/topics/{run['id']}/approve")
    assert res.status_code in (200, 202), res.get_data(as_text=True)
    finish(app)
    done = quiz_run(me.browser, run["id"])
    assert done["status"] == "published", done
    # Added to the quiz playlist, made on first use.
    settings = quiz_state(me.browser)["settings"]
    assert settings["playlist"]["id"] == "PLmock1"
    assert settings["playlist"]["url"].endswith("list=PLmock1")
    assert len(MockYouTube.playlists["PLmock1"]) == 1


def test_the_daily_quiz_starts_at_its_time_and_each_kind_has_its_own_playlist(app):
    me = quiz_creator(app, mode="auto")
    res = me.browser.patch("/autopilot", {"enabled": True, "mode": "auto", "autoRefill": False})
    assert res.status_code == 200
    add(me.browser, TOPIC)
    assert start_due(app, at(13)) == 0
    assert start_due(app, at(14)) == 1  # the quiz
    assert start_due(app, at(14, 30)) == 0  # its slot is handled
    assert start_due(app, at(17)) == 1  # the legends Reel, while the quiz is still being made
    finish(app, rounds=30)
    assert [r["status"] for r in quiz_state(me.browser)["runs"]] == ["published"]
    assert [r["status"] for r in state(me.browser)["runs"]] == ["published"]
    legends = state(me.browser)["settings"]["playlist"]["id"]
    quizzes = quiz_state(me.browser)["settings"]["playlist"]["id"]
    assert legends != quizzes
    assert len(MockYouTube.playlists[legends]) == 1 and len(MockYouTube.playlists[quizzes]) == 1


def test_the_quiz_doesnt_run_while_it_is_off(app):
    me = creator(app)
    connect(me.browser)
    assert start_due(app, at(14)) == 0
    assert quiz_state(me.browser)["runs"] == []


def test_q6_the_next_quiz_is_told_the_questions_already_asked(app, database):
    me = quiz_creator(app)
    run_quiz(me.browser)
    run_jobs(app)
    database.run("UPDATE autopilot_topics SET status = 'published' WHERE status = 'running'")
    second = run_quiz(me.browser)
    avoid = database.value(
        "SELECT input->'avoid' FROM jobs WHERE type = 'quiz' AND project_id = :p", p=second["projectId"]
    )
    assert len(avoid) == 3 and avoid[0] == "Which football legend set record number 1?"
    run_jobs(app)
    project = get_project(me.browser, second["projectId"])
    assert "record number 4" in project["scenes"][1]["narration"]


# ---------------------------------------------------------------- the answer check (Q-1)


def test_q1_a_question_the_second_opinion_answers_differently_is_dropped(app, monkeypatch):
    real = MockLLM._quiz

    def some_wrong(self, c):
        found = real(self, c)
        found["questions"][0]["question"] += " [disagree]"
        found["questions"][2]["question"] += " [unsure]"
        return found

    monkeypatch.setattr(MockLLM, "_quiz", some_wrong)
    me = creator(app)
    run = run_quiz(me.browser)
    run_jobs(app)
    questions = get_project(me.browser, run["projectId"])["settings"]["quiz"]["questions"]
    assert [q["question"] for q in questions] == [
        "Which football legend set record number 2?",
        "Which football legend set record number 4?",
        "Which football legend set record number 5?",
    ]


def test_q1_too_few_checked_questions_fail_the_run_and_refund(app, monkeypatch):
    real = MockLLM._quiz

    def mostly_unsure(self, c):
        found = real(self, c)
        for q in found["questions"][1:]:
            q["question"] += " [unsure]"
        return found

    monkeypatch.setattr(MockLLM, "_quiz", mostly_unsure)
    me = creator(app)
    before = balance(me.browser)
    run = run_quiz(me.browser)
    finish(app)
    failed = quiz_run(me.browser, run["id"])
    assert failed["status"] == "failed"
    assert "Not enough quiz questions" in failed["error"]
    assert balance(me.browser) == before
    # The next quiz can start.
    assert run_quiz(me.browser)["status"] == "running"


def test_check_quiz_keeps_only_well_formed_questions():
    good = {"question": "Who?", "options": ["A", "B", "C"], "answer": 2, "fact": "So."}
    answer = {
        "questions": [
            good,
            {**good, "options": ["A", "a", "C"]},  # two options the same
            {**good, "options": ["A", "B"]},
            {**good, "answer": 3},
            {**good, "answer": True},
            {**good, "answer": "1"},
            {**good, "question": " "},
            "not a question",
        ]
    }
    assert check_quiz(answer) == [good]
    with pytest.raises(Unusable):
        check_quiz({"questions": [{**good, "answer": -1}]})


def test_check_quiz_drops_questions_too_long_to_read_in_time():
    from reelforge_api.job_types import FACT_MAX, OPTION_MAX, QUESTION_MAX, QUIZ_CHARS_MAX

    good = {"question": "Who?", "options": ["A", "B", "C"], "answer": 0, "fact": "So."}
    assert check_quiz({"questions": [{**good, "question": "Q" * QUESTION_MAX}]})
    for long in (
        {"question": "Q" * (QUESTION_MAX + 1)},
        {"options": ["A" * (OPTION_MAX + 1), "B", "C"]},
        {"fact": "F" * (FACT_MAX + 1)},
        {
            "question": "Q" * 100,
            "options": ["A" * 30, "B" * 30, "C" * 30],
            "fact": "F" * (QUIZ_CHARS_MAX - 189),
        },
    ):
        with pytest.raises(Unusable):
            check_quiz({"questions": [{**good, **long}]})


def test_q1_a_question_whose_fact_is_wrong_is_dropped(app, monkeypatch):
    real = MockLLM._quiz

    def one_false(self, c):
        found = real(self, c)
        found["questions"][1]["fact"] += " [false]"
        return found

    monkeypatch.setattr(MockLLM, "_quiz", one_false)
    me = creator(app)
    run = run_quiz(me.browser)
    run_jobs(app)
    questions = get_project(me.browser, run["projectId"])["settings"]["quiz"]["questions"]
    assert [q["question"].rsplit(" ", 1)[1] for q in questions] == ["1?", "3?", "4?"]


def test_shuffled_moves_each_right_option_to_its_own_letter():
    import random

    qs = [
        {
            "question": f"Q{n}",
            "options": [f"right {n}", f"wrong {n}a", f"wrong {n}b"],
            "answer": 0,
            "fact": "",
        }
        for n in range(3)
    ]
    for seed in range(20):
        out = shuffled(qs, random.Random(seed))  # noqa: S311
        assert len({q["answer"] for q in out}) > 1
        for n, q in enumerate(out):
            assert q["options"][q["answer"]] == f"right {n}"
            assert sorted(q["options"]) == sorted(qs[n]["options"])
    assert qs[0]["answer"] == 0  # the input is left alone


def test_checked_questions_keeps_sure_matching_answers():
    qs = [{"answer": 0}, {"answer": 1}, {"answer": 2}]
    answers = [{"answer": 0, "sure": True}, {"answer": 1, "sure": False}, {"answer": 0, "sure": True}]
    assert checked_questions(qs, answers) == [qs[0]]


# ---------------------------------------------------------------- playlists (Q-3, Q-4)


def published_legends_run(app, me) -> dict:
    res = me.browser.patch("/autopilot", {"mode": "auto"})
    assert res.status_code == 200
    add(me.browser, TOPIC)
    run = run_now(me.browser)
    finish(app)
    return next(r for r in state(me.browser)["runs"] if r["id"] == run["id"])


def test_q3_without_the_playlist_permission_the_short_is_still_published(app, database):
    me = creator(app)
    connect(me.browser)
    database.run(
        "UPDATE youtube_accounts SET scopes = ARRAY['https://www.googleapis.com/auth/youtube.upload']"
    )
    assert state(me.browser)["settings"]["playlistAllowed"] is False
    run = published_legends_run(app, me)
    assert run["status"] == "published"
    assert "reconnect YouTube" in run["error"]
    assert MockYouTube.playlists == {}


def test_an_empty_playlist_name_means_no_playlist(app):
    me = creator(app)
    connect(me.browser)
    assert me.browser.patch("/autopilot", {"playlistTitle": ""}).status_code == 200
    run = published_legends_run(app, me)
    assert run["status"] == "published" and run["error"] is None
    assert MockYouTube.playlists == {}


def test_q4_a_deleted_playlist_is_made_again_and_a_failure_is_noted(app, database):
    me = creator(app)
    connect(me.browser)
    first = published_legends_run(app, me)
    assert first["error"] is None
    assert list(MockYouTube.playlists) == ["PLmock1"]
    MockYouTube.playlists.clear()  # deleted on YouTube
    second = published_legends_run(app, me)
    assert second["error"] is None
    assert state(me.browser)["settings"]["playlist"]["id"] == "PLmock1"  # made again
    MockYouTube.playlist_fail_with = "quota_exceeded"
    third = published_legends_run(app, me)
    assert third["status"] == "published"
    assert third["error"].startswith("Not added to the playlist:")


def test_renaming_the_playlist_starts_a_new_one(app):
    me = creator(app)
    connect(me.browser)
    published_legends_run(app, me)
    assert state(me.browser)["settings"]["playlist"]["id"] == "PLmock1"
    found = me.browser.patch("/autopilot", {"playlistTitle": "Legends of Sport"}).get_json()["settings"]
    assert found["playlist"] is None
    # The same name again keeps the playlist.
    published_legends_run(app, me)
    kept = state(me.browser)["settings"]["playlist"]["id"]
    me.browser.patch("/autopilot", {"playlistTitle": "Legends of Sport"})
    assert state(me.browser)["settings"]["playlist"]["id"] == kept == "PLmock2"


def test_each_creator_has_their_own_quiz(app):
    me, other = quiz_creator(app), creator(app)
    run_quiz(me.browser)
    assert quiz_state(other.browser)["runs"] == []
    assert_error(
        other.browser.post(f"/autopilot/topics/{quiz_state(me.browser)['runs'][0]['id']}/skip"),
        404,
        "not_found",
    )


def test_slot_handling_follows_it_is(app):
    """The quiz's daily time moved to an hour already passed doesn't run today (AP-12)."""
    me = quiz_creator(app)
    it_is(at(15))
    me.browser.patch("/autopilot/quiz", {"runHoursUtc": [15]})
    assert start_due(app, at(15, 30)) == 0
    assert start_due(app, at(15, day=2)) == 1
    assert quiz_state(me.browser)["settings"]["lastSlotAt"].startswith("2026-12-02T15:00")


# ---------------------------------------------------------------- QA fixes (QAQ-001 to QAQ-009)


def test_qaq001_a_question_that_makes_the_quiz_too_long_is_left_out(app, monkeypatch):
    real = MockLLM._quiz

    def wordy(self, c):
        found = real(self, c)
        for q in found["questions"][:2]:  # long, but within each field's limit
            q["question"] = q["question"][:-1] + " " + "and then some more words " * 3 + "?"
            q["fact"] = "A long fact that keeps going for a while, " * 2
        return found

    monkeypatch.setattr(MockLLM, "_quiz", wordy)
    me = creator(app)
    run = run_quiz(me.browser)
    run_jobs(app)
    questions = get_project(me.browser, run["projectId"])["settings"]["quiz"]["questions"]
    assert len(questions) == 3
    assert quiz.estimated_length("football", questions) <= quiz.QUIZ_SECONDS_MAX


def test_the_estimated_length_counts_every_line_and_the_countdowns():
    q = {"question": "Who won it?", "options": ["A", "B", "C"], "answer": 0, "fact": ""}
    one, three = quiz.estimated_length("football", [q]), quiz.estimated_length("football", [q] * 3)
    assert three - one > 2 * quiz.COUNTDOWN_SECONDS


def test_qaq004_and_005_questions_asked_once_and_rejected_ones_are_not_asked_again(
    app, database, monkeypatch
):
    real = MockLLM._quiz

    def repeats(self, c):
        found = real(self, c)
        found["questions"][1] = dict(found["questions"][0])  # the same question twice
        found["questions"][2]["question"] += " [unsure]"
        return found

    monkeypatch.setattr(MockLLM, "_quiz", repeats)
    me = creator(app)
    run = run_quiz(me.browser)
    run_jobs(app)
    questions = get_project(me.browser, run["projectId"])["settings"]["quiz"]["questions"]
    texts = [q["question"] for q in questions]
    assert len(set(texts)) == 3
    assert not any("[unsure]" in t for t in texts)


def test_qaq007_quiz_backgrounds_name_no_one(app):
    from reelforge_api import autopilot

    me = creator(app)
    run = run_quiz(me.browser)
    with app.app_context():
        cleaned, rule = autopilot.image_prompt_for(run["projectId"], "football stadium lights")
    assert cleaned == "football stadium lights" and rule


def test_qaq006_another_channel_gets_new_playlists(app, database):
    me = creator(app)
    connect(me.browser)
    published = published_legends_run(app, me)
    assert published["error"] is None
    assert state(me.browser)["settings"]["playlist"]["id"] == "PLmock1"
    database.run("UPDATE youtube_accounts SET channel_id = 'UColdchannel'")
    connect(me.browser)  # the mock's channel differs from the one saved
    assert state(me.browser)["settings"]["playlist"] is None
    # Reconnecting the same channel keeps it.
    published_legends_run(app, me)
    kept = state(me.browser)["settings"]["playlist"]["id"]
    connect(me.browser)
    assert state(me.browser)["settings"]["playlist"]["id"] == kept


def test_the_playlist_is_as_visible_as_the_shorts(app, monkeypatch):
    made = []
    real = MockYouTube.create_playlist

    def remember(self, token, title, privacy):
        made.append(privacy)
        return real(self, token, title, privacy)

    monkeypatch.setattr(MockYouTube, "create_playlist", remember)
    me = creator(app)
    connect(me.browser)
    me.browser.patch("/autopilot", {"visibility": "unlisted"})
    published_legends_run(app, me)
    assert made == ["unlisted"]


def test_qaq009_approving_a_reel_published_by_hand_adds_it_to_the_playlist(app, database):
    me = quiz_creator(app)
    run = run_quiz(me.browser)
    finish(app)
    assert quiz_run(me.browser, run["id"])["status"] == "awaiting_approval"
    project = get_project(me.browser, run["projectId"])
    database.run("UPDATE projects SET status = 'posted' WHERE id = :p", p=project["id"])
    database.run(
        "INSERT INTO posts (project_id, render_id, platform, caption, state, media_id, title) "
        "VALUES (:p, (SELECT id FROM renders WHERE project_id = :p ORDER BY created_at DESC LIMIT 1), "
        "'youtube', '', 'published', 'vid-by-hand', 'x')",
        p=project["id"],
    )
    res = me.browser.post(f"/autopilot/topics/{run['id']}/approve")
    assert res.status_code == 200, res.get_data(as_text=True)
    assert quiz_run(me.browser, run["id"])["status"] == "published"
    assert MockYouTube.playlists["PLmock1"] == ["vid-by-hand"]


def test_a_quiz_has_fixed_post_text_and_needs_no_caption_job(app, database):
    me = quiz_creator(app)
    run = run_quiz(me.browser)
    finish(app)
    row = database.rows(
        "SELECT post_title, post_caption, hashtags FROM projects WHERE id = :p", p=run["projectId"]
    )[0]
    assert row["post_title"] == "Which football legend set record number 1? | Football quiz"
    assert "Legend" not in row["post_caption"]
    assert row["hashtags"] == ["shorts", "quiz", "football"]
    assert database.value("SELECT count(*) FROM jobs WHERE type = 'caption'") == 0


def test_quiz_jobs_run_on_the_language_model_queue():
    from reelforge_api import jobs

    assert jobs.QUEUES["quiz"] == "llm"


def test_autopilot_shorts_are_uploaded_as_sports_in_english(app):
    me = quiz_creator(app, mode="auto")
    run = run_quiz(me.browser)
    finish(app)
    assert quiz_run(me.browser, run["id"])["status"] == "published"
    snippet = MockYouTube.uploads[-1]["metadata"]["snippet"]
    assert snippet["categoryId"] == "17"
    assert (snippet["defaultLanguage"], snippet["defaultAudioLanguage"]) == ("en", "en")


def test_each_quiz_title_is_its_first_question_and_fits_youtube():
    q = {
        "question": "Who scored the winning goal in the 2010 World Cup Final?",
        "options": ["A", "B", "C"],
        "answer": 0,
    }
    assert (
        quiz.post_title("football", [q])
        == "Who scored the winning goal in the 2010 World Cup Final? | Football quiz"
    )
    long = {**q, "question": "Which " + "very " * 30 + "long question is this?"}
    title = quiz.post_title("f1", [long])
    assert len(title) <= 100 and title.endswith("… | Formula 1 quiz")
    assert quiz.post_title("cricket", []) == "Cricket legends quiz"
