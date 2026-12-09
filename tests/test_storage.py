import os
from datetime import datetime, timedelta, timezone

import pytest

from services.candidate_identity import assign_candidate_ids, candidate_id
from services.storage import Storage, feedback, metadata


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
    storage.save(ALICE, search_id, ranked[0]["id"])

    run_search(storage, ALICE, [person("Someone Else", "https://b.example")])

    restarted = Storage(db_url)
    saved = restarted.saved_by_search(ALICE)
    assert [c["candidate"]["name"] for group in saved for c in group["candidates"]] == ["Dana Lee"]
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


def test_rating_again_updates_instead_of_duplicating(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    cid = ranked[0]["id"]

    storage.set_feedback(ALICE, search_id, cid, "relevant")
    storage.set_feedback(ALICE, search_id, cid, "not_relevant")
    assert storage.feedback_for_search(ALICE, search_id) == {cid: "not_relevant"}

    storage.clear_feedback(ALICE, search_id, cid)
    assert storage.feedback_for_search(ALICE, search_id) == {}


def test_rating_a_saved_candidate_keeps_them_saved(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    cid = ranked[0]["id"]

    storage.save(ALICE, search_id, cid)
    storage.set_feedback(ALICE, search_id, cid, "relevant")
    storage.set_feedback(ALICE, search_id, cid, "not_relevant", reason="duplicate")
    storage.clear_feedback(ALICE, search_id, cid)

    assert storage.saved_for_search(ALICE, search_id) == {cid}
    assert storage.saved_count(ALICE) == 1


def test_saving_and_unsaving_keeps_the_rating(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    cid = ranked[0]["id"]

    storage.set_feedback(ALICE, search_id, cid, "relevant")
    storage.save(ALICE, search_id, cid)
    storage.save(ALICE, search_id, cid)                      # saving twice is harmless
    assert storage.saved_count(ALICE) == 1

    storage.unsave_from_search(ALICE, search_id, cid)
    assert storage.saved_for_search(ALICE, search_id) == set()
    assert storage.feedback_for_search(ALICE, search_id) == {cid: "relevant"}

    storage.save(ALICE, search_id, cid)
    storage.unsave(ALICE, cid)
    assert storage.feedback_for_search(ALICE, search_id) == {cid: "relevant"}


def test_old_saved_decisions_move_to_saves_on_start(db_url):
    storage = Storage(db_url)
    search_id, ranked = run_search(
        storage, ALICE,
        [person("Dana Lee", "https://a.example"), person("Sam Ortiz", "https://b.example")],
    )
    saved_cid, rated_cid = ranked[0]["id"], ranked[1]["id"]
    storage.set_feedback(ALICE, search_id, rated_cid, "relevant")
    old_time = datetime(2026, 11, 1, tzinfo=timezone.utc)
    with storage.engine.begin() as connection:          # a row written by the old code
        connection.execute(feedback.insert().values(
            user_email=ALICE, search_id=search_id, candidate_id=saved_cid,
            decision="saved", created_at=old_time, updated_at=old_time,
        ))

    restarted = Storage(db_url)
    Storage(db_url)                                      # running it again changes nothing

    assert restarted.saved_for_search(ALICE, search_id) == {saved_cid}
    assert restarted.saved_count(ALICE) == 1
    assert restarted.feedback_for_search(ALICE, search_id) == {rated_cid: "relevant"}
    saved_at = restarted.saved_by_search(ALICE)[0]["candidates"][0]["saved_at"]
    assert saved_at.replace(tzinfo=timezone.utc) == old_time


def test_saves_are_filed_under_the_search_they_were_saved_for(storage):
    first, ranked1 = run_search(
        storage, ALICE,
        [person("Dana Lee", "https://a.example"), person("Sam Ortiz", "https://b.example")],
        role="Role A",
    )
    second, ranked2 = run_search(storage, ALICE, [person("Kim Park", "https://c.example")], role="Role B")
    run_search(storage, ALICE, [person("Nobody Saved", "https://d.example")], role="Role C")

    storage.save(ALICE, first, ranked1[0]["id"])
    storage.save(ALICE, second, ranked2[0]["id"])
    storage.save(ALICE, first, ranked1[1]["id"])            # most recent save: Role A first

    saved = storage.saved_by_search(ALICE)
    assert [group["search"]["title"] for group in saved] == ["Role A", "Role B"]
    assert [c["candidate"]["name"] for c in saved[0]["candidates"]] == ["Sam Ortiz", "Dana Lee"]
    assert [c["candidate"]["name"] for c in saved[1]["candidates"]] == ["Kim Park"]

    storage.unsave_from_search(ALICE, second, ranked2[0]["id"])
    assert [group["search"]["title"] for group in storage.saved_by_search(ALICE)] == ["Role A"]


def test_same_person_saved_from_two_searches_is_filed_under_both(storage):
    first, ranked1 = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")], role="Role A")
    second, ranked2 = run_search(storage, ALICE, [person("DANA LEE", "https://a.example/")], role="Role B")
    assert ranked1[0]["id"] == ranked2[0]["id"]

    storage.save(ALICE, first, ranked1[0]["id"])
    storage.save(ALICE, second, ranked2[0]["id"])

    saved = storage.saved_by_search(ALICE)
    assert {group["search"]["title"] for group in saved} == {"Role A", "Role B"}
    assert storage.saved_count(ALICE) == 1

    storage.unsave_from_search(ALICE, first, ranked1[0]["id"])
    assert [group["search"]["title"] for group in storage.saved_by_search(ALICE)] == ["Role B"]

    storage.unsave(ALICE, ranked1[0]["id"])
    assert storage.saved_by_search(ALICE) == []


# ------------------------------------------------------------ isolation between users

def test_users_only_see_their_own_saves_and_searches(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    storage.save(ALICE, search_id, ranked[0]["id"])

    assert storage.saved_by_search(BOB) == []
    assert storage.saved_count(BOB) == 0
    assert storage.latest_search(BOB) is None
    assert storage.feedback_for_search(BOB, search_id) == {}


def test_user_cannot_write_feedback_on_someone_elses_search(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])

    with pytest.raises(LookupError):
        storage.save(BOB, search_id, ranked[0]["id"])

    assert storage.saved_count(BOB) == 0


def test_clear_and_unsave_only_touch_the_callers_rows(storage):
    a_search, a_ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    b_search, b_ranked = run_search(storage, BOB, [person("Dana Lee", "https://a.example")])
    cid = a_ranked[0]["id"]
    storage.save(ALICE, a_search, cid)
    storage.save(BOB, b_search, cid)

    storage.clear_feedback(BOB, a_search, cid)
    storage.unsave(BOB, cid)

    assert storage.saved_count(ALICE) == 1
    assert storage.saved_count(BOB) == 0


def test_email_is_case_insensitive_and_required(storage):
    search_id, ranked = run_search(storage, ALICE.upper(), [person("Dana Lee", "https://a.example")])
    storage.save(ALICE, search_id, ranked[0]["id"])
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
    storage.save(ALICE, a_search, cid)
    storage.save(BOB, b_search, cid)

    assert storage.delete_candidate(cid) == 2

    assert storage.saved_count(ALICE) == storage.saved_count(BOB) == 0
    assert [c["name"] for c in storage.latest_search(ALICE)["candidates"]] == ["Kept"]
    assert storage.latest_search(BOB)["candidates"] == []


def test_delete_searches_before_cutoff(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    storage.save(ALICE, search_id, ranked[0]["id"])

    assert storage.delete_searches_before(datetime.now(timezone.utc) - timedelta(days=1)) == 0
    assert storage.delete_searches_before(datetime.now(timezone.utc) + timedelta(seconds=1)) == 1

    assert storage.latest_search(ALICE) is None
    assert storage.saved_count(ALICE) == 0


# ------------------------------------------------------------ not relevant reasons

def test_not_relevant_reason_is_stored_and_read_back(storage):
    search_id, ranked = run_search(
        storage, ALICE,
        [person("Dana Lee", "https://a.example"), person("Sam Ortiz", "https://b.example")],
    )
    first, second = ranked[0]["id"], ranked[1]["id"]

    storage.set_feedback(ALICE, search_id, first, "not_relevant", reason="wrong_location")
    storage.set_feedback(ALICE, search_id, second, "not_relevant")

    assert storage.feedback_for_search(ALICE, search_id) == {first: "not_relevant", second: "not_relevant"}
    assert storage.feedback_details_for_search(ALICE, search_id) == {
        first: {"reason": "wrong_location", "note": None},
    }


def test_changing_or_clearing_the_rating_drops_the_reason_and_note(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    cid = ranked[0]["id"]

    storage.set_feedback(ALICE, search_id, cid, "not_relevant", reason="duplicate", note="Twice")
    storage.set_feedback(ALICE, search_id, cid, "relevant")
    assert storage.feedback_details_for_search(ALICE, search_id) == {}

    storage.set_feedback(ALICE, search_id, cid, "not_relevant", reason="duplicate")
    storage.clear_feedback(ALICE, search_id, cid)
    assert storage.feedback_details_for_search(ALICE, search_id) == {}


def test_rejects_unknown_reason_or_reason_on_other_decisions(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    cid = ranked[0]["id"]

    with pytest.raises(ValueError):
        storage.set_feedback(ALICE, search_id, cid, "not_relevant", reason="too_expensive")
    with pytest.raises(ValueError):
        storage.set_feedback(ALICE, search_id, cid, "relevant", reason="wrong_location")
    with pytest.raises(ValueError):
        storage.set_feedback(ALICE, search_id, cid, "relevant", note="Great fit")
    assert storage.feedback_for_search(ALICE, search_id) == {}


def test_reasons_are_private_to_each_recruiter(storage):
    search_id, ranked = run_search(storage, ALICE, [person("Dana Lee", "https://a.example")])
    storage.set_feedback(ALICE, search_id, ranked[0]["id"], "not_relevant", reason="wrong_role")

    assert storage.feedback_details_for_search(BOB, search_id) == {}


def test_note_is_stored_trimmed_and_capped(storage):
    search_id, ranked = run_search(
        storage, ALICE,
        [person("Dana Lee", "https://a.example"), person("Sam Ortiz", "https://b.example"),
         person("Kim Park", "https://c.example")],
    )
    a, b, c = (r["id"] for r in ranked)

    storage.set_feedback(ALICE, search_id, a, "not_relevant", note="  Retired in 2023  ")
    storage.set_feedback(ALICE, search_id, b, "not_relevant", reason="other", note="x" * 5000)
    storage.set_feedback(ALICE, search_id, c, "not_relevant", note="   ")

    details = storage.feedback_details_for_search(ALICE, search_id)
    assert details[a] == {"reason": None, "note": "Retired in 2023"}
    assert details[b]["reason"] == "other" and len(details[b]["note"]) == 1000
    assert c not in details
