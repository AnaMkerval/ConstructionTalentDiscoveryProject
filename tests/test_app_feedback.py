"""Drive the real app.py to check the Not relevant reason flow."""

from services.candidate_identity import assign_candidate_ids
from services.storage import Storage

from tests.test_app_gate import SECRETS, add, auth0_user, db_url, page_text, run  # noqa: F401


JANE = "jane@brightsky.example"


def seed_search(db_url, email=JANE, name="Dana Lee"):
    storage = Storage(db_url)
    ranked = assign_candidate_ids([{"name": name, "sources": [f"https://example.com/{name}"]}])
    search_id = storage.create_search(email, role_description="super", location="San Diego",
                                      requirements={}, ranked_candidates=ranked)
    return storage, search_id, ranked[0]["id"]


def test_reopened_search_shows_the_reason_on_the_tag(db_url):
    add(db_url, JANE)
    storage, search_id, cid = seed_search(db_url)
    storage.save(JANE, search_id, cid)
    storage.set_feedback(JANE, search_id, cid, "not_relevant", reason="wrong_location",
                         note="Moved to Denver")

    at = run(user=auth0_user(), secrets=SECRETS)
    assert "Not relevant · Wrong location" in page_text(at)
    assert "Moved to Denver" in page_text(at)
    assert at.button(key=f"save_{cid}").label == "Saved"


def test_not_relevant_asks_why_and_stores_the_reason(db_url):
    add(db_url, JANE)
    storage, search_id, cid = seed_search(db_url)

    at = run(user=auth0_user(), secrets=SECRETS)
    at.button(key=f"irrelevant_{cid}").click().run()
    assert "a fit for this search" in page_text(at)
    assert storage.feedback_for_search(JANE, search_id) == {}   # nothing stored until confirmed

    at.button_group(key=f"reason_{cid}").set_value("wrong_project_types").run()
    at.text_area(key=f"note_{cid}").input("Only does <b>residential</b> work").run()
    next(b for b in at.button if b.label == "Mark not relevant").click().run()
    assert not at.exception, at.exception

    assert storage.feedback_for_search(JANE, search_id) == {cid: "not_relevant"}
    assert storage.feedback_details_for_search(JANE, search_id) == {
        cid: {"reason": "wrong_project_types", "note": "Only does <b>residential</b> work"},
    }
    assert "Not relevant · Wrong project types" in page_text(at)
    assert "Only does &lt;b&gt;residential&lt;/b&gt; work" in page_text(at)   # escaped


def test_rating_a_saved_candidate_keeps_them_saved(db_url):
    add(db_url, JANE)
    storage, search_id, cid = seed_search(db_url)

    at = run(user=auth0_user(), secrets=SECRETS)
    at.button(key=f"save_{cid}").click().run()
    at.button(key=f"relevant_{cid}").click().run()
    assert not at.exception, at.exception

    assert storage.saved_for_search(JANE, search_id) == {cid}
    assert storage.feedback_for_search(JANE, search_id) == {cid: "relevant"}
    assert at.button(key=f"save_{cid}").label == "Saved"
    assert "Saved (1)" in [b.label for b in at.button]

    at.button(key=f"save_{cid}").click().run()             # unsave keeps the rating
    assert storage.saved_for_search(JANE, search_id) == set()
    assert storage.feedback_for_search(JANE, search_id) == {cid: "relevant"}
