import os
from datetime import datetime, timedelta, timezone

import pytest

from services.candidate_identity import assign_candidate_ids, candidate_id
from services.storage import Storage, metadata


ALICE = "alice@brightsky.example"
BOB = "bob@brightsky.example"


def person(name, *sources, score=50):
    return {"name": name, "sources": list(sources), "match_score": score}


@pytest.fixture
def db_url(tmp_path):
    """SQLite by default. Set TEST_DATABASE_URL to run against Postgres.

    Never point TEST_DATABASE_URL at a database with real data: every test
    starts by dropping the app's tables.
    """

    url = os.getenv("TEST_DATABASE_URL", "").strip()
    if not url:
        return f"sqlite:///{tmp_path / 'test.db'}"

    engine = Storage(url).engine
    metadata.drop_all(engine)
    engine.dispose()
    return url


@pytest.fixture
def storage(db_url):
    return Storage(db_url)


def run_search(storage, user, people, role="Superintendent"):
    ranked = assign_candidate_ids(people)
    search_id = storage.create_search(
        user,
        title=role,
        role_description=role,
        location="San Diego",
        requirements={"title": role},
        ranked_candidates=ranked,
    )
    return search_id, ranked


# ------------------------------------------------------------ candidate IDs

def test_id_ignores_case_accents_source_order_and_url_noise():
    a = person("José Ramírez", "https://Example.com/team/", "https://news.example.org/a?x=1")
    b = person("jose  ramirez", "http://news.example.org/a", "https://www.example.com/team")
    assert candidate_id(a) == candidate_id(b)


def test_id_prefers_linkedin_profile():
    a = person("Dana Lee", "https://zzz.example.com/p", "https://www.linkedin.com/in/danalee/")
    b = person("Dana Lee", "https://aaa.example.com/q", "https://linkedin.com/in/danalee")
    assert candidate_id(a) == candidate_id(b)


def test_different_people_get_different_ids():
    assert candidate_id(person("Dana Lee", "https://a.example")) != candidate_id(
        person("Dana Li", "https://a.example")
    )


def test_assign_ids_drops_later_duplicates():
    ranked = assign_candidate_ids([
        person("Dana Lee", "https://a.example", score=90),
        person("dana lee", "https://a.example/", score=40),
    ])
    assert len(ranked) == 1
    assert ranked[0]["match_score"] == 90


# ------------------------------------------------------------ persistence

def test_saved_candidate_survives_restart_and_new_search(db_url):
    storage = Storage(db_url)
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    storage.set_feedback(ALICE, search_id, ranked[0]["id"], "saved")

    run_search(storage, ALICE, [person("Someone Else", "https://b.example")])

    restarted = Storage(db_url)
    saved = restarted.saved_candidates(ALICE)
    assert [entry["candidate"]["name"] for entry in saved] == ["Dana Lee"]
    assert restarted.saved_count(ALICE) == 1


def test_latest_search_reloads_ranked_candidates_and_feedback(storage):
    run_search(storage, ALICE, [person("Old", "https://old.example")], role="Old role")
    search_id, ranked = run_search(
        storage, ALICE,
        [person("First", "https://1.example"), person("Second", "https://2.example")],
        role="New role",
    )
    storage.set_feedback(ALICE, search_id, ranked[1]["id"], "relevant")

    latest = storage.latest_search(ALICE)
    assert latest["role_description"] == "New role"
    assert [c["name"] for c in latest["candidates"]] == ["First", "Second"]
    assert storage.feedback_for_search(ALICE, search_id) == {ranked[1]["id"]: "relevant"}


def test_clicking_again_updates_instead_of_duplicating(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    cid = ranked[0]["id"]

    storage.set_feedback(ALICE, search_id, cid, "saved")
    storage.set_feedback(ALICE, search_id, cid, "not_relevant")
    assert storage.feedback_for_search(ALICE, search_id) == {cid: "not_relevant"}
    assert storage.saved_count(ALICE) == 0

    storage.set_feedback(ALICE, search_id, cid, "saved")
    storage.clear_feedback(ALICE, search_id, cid)
    assert storage.feedback_for_search(ALICE, search_id) == {}


def test_same_person_saved_from_two_searches_is_listed_once(storage):
    first, ranked1 = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")], role="Role A")
    second, ranked2 = run_search(storage, ALICE, [person("DANA LEE", "https://a.example/")], role="Role B")
    assert ranked1[0]["id"] == ranked2[0]["id"]

    storage.set_feedback(ALICE, first, ranked1[0]["id"], "saved")
    storage.set_feedback(ALICE, second, ranked2[0]["id"], "saved")

    saved = storage.saved_candidates(ALICE)
    assert len(saved) == 1
    assert {s["title"] for s in saved[0]["saved_from"]} == {"Role A", "Role B"}
    assert storage.saved_count(ALICE) == 1

    storage.unsave(ALICE, ranked1[0]["id"])
    assert storage.saved_candidates(ALICE) == []


# ------------------------------------------------------------ isolation between users

def test_users_only_see_their_own_saves_and_searches(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    storage.set_feedback(ALICE, search_id, ranked[0]["id"], "saved")

    assert storage.saved_candidates(BOB) == []
    assert storage.saved_count(BOB) == 0
    assert storage.latest_search(BOB) is None
    assert storage.feedback_for_search(BOB, search_id) == {}


def test_user_cannot_write_feedback_on_someone_elses_search(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])

    with pytest.raises(LookupError):
        storage.set_feedback(BOB, search_id, ranked[0]["id"], "saved")

    assert storage.saved_count(BOB) == 0


def test_clear_and_unsave_only_touch_the_callers_rows(storage):
    a_search, a_ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    b_search, b_ranked = run_search(storage, BOB, [person("Dana Lee", "https://a.example")])
    cid = a_ranked[0]["id"]
    storage.set_feedback(ALICE, a_search, cid, "saved")
    storage.set_feedback(BOB, b_search, cid, "saved")

    storage.clear_feedback(BOB, a_search, cid)
    storage.unsave(BOB, cid)

    assert storage.saved_count(ALICE) == 1
    assert storage.saved_count(BOB) == 0


def test_email_is_case_insensitive_and_required(storage):
    search_id, ranked = run_search(storage, ALICE.upper(), [person("Dana Lee", "https://a.example")])
    storage.set_feedback(ALICE, search_id, ranked[0]["id"], "saved")
    assert storage.saved_count(" " + ALICE.upper()) == 1

    for missing in ("", "  ", None):
        with pytest.raises(ValueError):
            storage.saved_count(missing)


def test_rejects_unknown_decision(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    with pytest.raises(ValueError):
        storage.set_feedback(ALICE, search_id, ranked[0]["id"], "hired")


# ------------------------------------------------------------ deletion

def test_delete_candidate_erases_them_for_everyone(storage):
    a_search, a_ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example"),
                                                     person("Kept", "https://k.example")])
    b_search, _ = run_search(storage, BOB, [person("Dana Lee", "https://a.example")])
    cid = a_ranked[0]["id"]
    storage.set_feedback(ALICE, a_search, cid, "saved")
    storage.set_feedback(BOB, b_search, cid, "saved")

    assert storage.delete_candidate(cid) == 2

    assert storage.saved_count(ALICE) == storage.saved_count(BOB) == 0
    assert [c["name"] for c in storage.latest_search(ALICE)["candidates"]] == ["Kept"]
    assert storage.latest_search(BOB)["candidates"] == []


def test_delete_searches_before_cutoff(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    storage.set_feedback(ALICE, search_id, ranked[0]["id"], "saved")

    assert storage.delete_searches_before(datetime.now(timezone.utc) - timedelta(days=1)) == 0
    assert storage.delete_searches_before(datetime.now(timezone.utc) + timedelta(seconds=1)) == 1

    assert storage.latest_search(ALICE) is None
    assert storage.saved_count(ALICE) == 0
