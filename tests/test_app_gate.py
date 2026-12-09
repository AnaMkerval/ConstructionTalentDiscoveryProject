"""Drive the real app.py with Streamlit's AppTest to check the sign-in gate."""

from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

from services.candidate_identity import assign_candidate_ids
from services.storage import Storage


APP = str(Path(__file__).resolve().parent.parent / "app.py")
ISSUER = "https://brightsky-test.us.auth0.com/"

AUTH = {
    "redirect_uri": "http://localhost:8501/oauth2callback",
    "cookie_secret": "test-secret-not-real",
    "auth0": {
        "client_id": "test-client",
        "client_secret": "test-secret",
        "server_metadata_url": "https://brightsky-test.us.auth0.com/.well-known/openid-configuration",
    },
}
ACCESS = {"admin_emails": ["admin@brightsky.example"]}
SECRETS = {"auth": AUTH, "access": ACCESS}
SIGNED_OUT = {"is_logged_in": False}


def auth0_user(email="jane@brightsky.example", sub="auth0|jane", verified=True, iss=ISSUER):
    return {"is_logged_in": True, "iss": iss, "sub": sub, "email": email,
            "email_verified": verified}


@pytest.fixture
def db_url(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'app.db'}"
    monkeypatch.setenv("DATABASE_URL", url)
    # Set (even empty) so a developer's .env can't switch on dev mode here.
    monkeypatch.setenv("DEV_USER_EMAIL", "")
    # Run from an empty folder so a developer's .streamlit/secrets.toml isn't loaded.
    monkeypatch.chdir(tmp_path)
    st.cache_resource.clear()
    yield url
    st.cache_resource.clear()


def run(user=None, secrets=None):
    at = AppTest.from_file(APP, default_timeout=30)
    if secrets is not None:
        for key, value in secrets.items():
            at.secrets[key] = value
    if user is not None:
        at.user = user
    at.run()
    assert not at.exception, at.exception
    return at


def page_text(at):
    return " ".join(str(element.proto) for element in at.get("html"))


def labels(at):
    return [button.label for button in at.button]


def seed_saved(db_url, email, name="Dana Lee"):
    storage = Storage(db_url)
    ranked = assign_candidate_ids([{"name": name, "sources": [f"https://example.com/{name}"]}])
    search_id = storage.create_search(email, role_description="super", location="San Diego",
                                      requirements={}, ranked_candidates=ranked)
    storage.save(email, search_id, ranked[0]["id"])


def add(db_url, *emails, is_admin=False):
    storage = Storage(db_url)
    for email in emails:
        storage.add_recruiter(email, is_admin=is_admin)


def test_without_auth_or_dev_user_shows_setup_page(db_url):
    at = run(secrets={})
    assert "set up yet" in page_text(at)
    assert "Find candidates" not in labels(at)


def test_signed_out_user_sees_only_sign_in(db_url):
    at = run(user=SIGNED_OUT, secrets=SECRETS)
    assert labels(at) == ["Sign in"]


def test_listed_recruiter_gets_the_app_and_only_their_saves(db_url):
    add(db_url, "jane@brightsky.example", "bob@brightsky.example")
    seed_saved(db_url, "jane@brightsky.example", "Dana Lee")
    seed_saved(db_url, "bob@brightsky.example", "Sam Ortiz")

    at = run(user=auth0_user(), secrets=SECRETS)
    assert "Find candidates" in labels(at)
    assert "Saved (1)" in labels(at)
    assert "Manage recruiters" not in labels(at)
    assert "Dana Lee" in page_text(at)       # Jane's last search reopened
    assert "Sam Ortiz" not in page_text(at)


@pytest.mark.parametrize("user", [
    auth0_user(email="mallory@brightsky.example"),       # not on the list
    auth0_user(iss="https://evil.us.auth0.com/"),        # another Auth0 tenant
])
def test_refused_users_see_access_denied(db_url, user):
    add(db_url, "jane@brightsky.example")
    at = run(user=user, secrets=SECRETS)
    assert "Access denied" in page_text(at)
    assert "Find candidates" not in labels(at)


def test_unverified_email_is_asked_to_verify(db_url):
    add(db_url, "jane@brightsky.example")
    at = run(user=auth0_user(verified=False), secrets=SECRETS)
    assert "verify your email" in page_text(at)
    assert "Find candidates" not in labels(at)


def test_a_different_account_with_the_same_email_is_refused(db_url):
    add(db_url, "jane@brightsky.example")
    Storage(db_url).record_sign_in("jane@brightsky.example", issuer=ISSUER, subject="auth0|original")

    at = run(user=auth0_user(sub="auth0|impostor"), secrets=SECRETS)
    assert "Access denied" in page_text(at)


def test_removing_a_recruiter_locks_them_out_on_the_next_rerun(db_url):
    add(db_url, "jane@brightsky.example")
    at = run(user=auth0_user(), secrets=SECRETS)
    assert "Find candidates" in labels(at)

    Storage(db_url).remove_recruiter("jane@brightsky.example")
    at.run()
    assert "Access denied" in page_text(at)


def test_secrets_admin_gets_in_and_can_manage_recruiters(db_url):
    at = run(user=auth0_user(email="admin@brightsky.example", sub="auth0|admin"), secrets=SECRETS)
    assert "Find candidates" in labels(at)
    assert "Manage recruiters" in labels(at)
    assert Storage(db_url).get_recruiter("admin@brightsky.example")["is_admin"]


def test_admin_adds_a_recruiter_who_can_then_sign_in(db_url):
    at = run(user=auth0_user(email="admin@brightsky.example", sub="auth0|admin"), secrets=SECRETS)
    next(b for b in at.button if b.label == "Manage recruiters").click().run()
    email_box = next(t for t in at.text_input if t.label == "Email")
    email_box.input("New.Person@brightsky.example")
    next(b for b in at.button if b.label == "Add recruiter").click().run()
    assert not at.exception, at.exception
    assert Storage(db_url).get_recruiter("new.person@brightsky.example") is not None

    at = run(user=auth0_user(email="new.person@brightsky.example", sub="auth0|new"), secrets=SECRETS)
    assert "Find candidates" in labels(at)


def test_dev_user_works_only_without_auth(db_url, monkeypatch):
    monkeypatch.setenv("DEV_USER_EMAIL", "dev@localhost")
    seed_saved(db_url, "dev@localhost")

    at = run(secrets={})
    assert "Saved (1)" in labels(at)

    # With [auth] configured, DEV_USER_EMAIL is ignored.
    at = run(user=SIGNED_OUT, secrets=SECRETS)
    assert labels(at) == ["Sign in"]


def test_privacy_notice_is_shown_before_sign_in(db_url):
    at = run(user=SIGNED_OUT, secrets=SECRETS)
    text = page_text(at)
    assert "bs-privacy" in text
    assert "One sign-in cookie" in text
    assert "Gemini" in text


def test_saved_candidates_are_filed_under_their_search(db_url):
    add(db_url, "jane@brightsky.example")
    seed_saved(db_url, "jane@brightsky.example", "Dana Lee")
    storage = Storage(db_url)
    storage.create_search("jane@brightsky.example", role_description="Project manager",
                          location="Austin", requirements={}, ranked_candidates=[])

    at = run(user=auth0_user(), secrets=SECRETS)
    next(b for b in at.button if b.label == "Saved (1)").click().run()
    assert not at.exception, at.exception
    assert "1 saved candidate" in page_text(at)
    assert "Dana Lee" not in page_text(at)           # collapsed until the card is clicked

    next(b for b in at.button if b.label.startswith("Show saved candidates for super")).click().run()
    assert not at.exception, at.exception
    assert "Dana Lee" in page_text(at)
    assert "Remove from this search" in labels(at)
