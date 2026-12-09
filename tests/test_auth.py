import pytest

from services.auth import check_identity, email_set, issuer_from_metadata_url
from services.storage import Storage


ISSUER = "https://brightsky-test.us.auth0.com/"


def auth0(email="jane@brightsky.example", verified=True, sub="auth0|jane", iss=ISSUER):
    return {"iss": iss, "sub": sub, "email": email, "email_verified": verified, "is_logged_in": True}


def test_issuer_from_metadata_url():
    assert issuer_from_metadata_url(
        "https://brightsky-test.us.auth0.com/.well-known/openid-configuration"
    ) == "https://brightsky-test.us.auth0.com"
    for bad in ["", None, "http://x.auth0.com/.well-known/openid-configuration",
                "https://x.auth0.com/", "not a url"]:
        assert issuer_from_metadata_url(bad) == ""


def test_verified_auth0_user_is_identified():
    identity = check_identity(auth0(email=" Jane@BrightSky.example "), {ISSUER})
    assert identity.ok
    assert identity.email == "jane@brightsky.example"
    assert identity.subject == "auth0|jane"


def test_trailing_slash_and_case_in_issuer_dont_matter():
    assert check_identity(auth0(iss="https://BrightSky-test.us.auth0.com"), ISSUER).ok


def test_unverified_email_needs_verification():
    identity = check_identity(auth0(verified=False), {ISSUER})
    assert not identity.ok and identity.needs_verification
    assert not check_identity(auth0(verified="false"), {ISSUER}).ok


@pytest.mark.parametrize("claims", [
    auth0(iss="https://evil.us.auth0.com/"),
    auth0(iss="https://accounts.google.com"),
    auth0(sub=""),
    auth0(email=""),
    auth0(email="not-an-email"),
    {},
])
def test_other_tenants_and_incomplete_tokens_are_refused(claims):
    identity = check_identity(claims, {ISSUER})
    assert not identity.ok and not identity.needs_verification


def test_nothing_is_accepted_without_a_configured_issuer():
    assert not check_identity(auth0(), set()).ok


def test_email_set():
    assert email_set([" A@x.com", "b@x.com", "", "nope"]) == {"a@x.com", "b@x.com"}
    assert email_set("a@x.com") == {"a@x.com"}
    assert email_set(None) == frozenset()


# ------------------------------------------------------------ recruiter list

@pytest.fixture
def storage(tmp_path):
    return Storage(f"sqlite:///{tmp_path / 'auth.db'}")


def test_only_listed_recruiters_can_sign_in(storage):
    assert not storage.record_sign_in("jane@brightsky.example", issuer=ISSUER, subject="auth0|1")

    assert storage.add_recruiter("Jane@brightsky.example", added_by="admin@brightsky.example")
    assert not storage.add_recruiter("jane@brightsky.example")
    assert storage.record_sign_in("jane@brightsky.example", issuer=ISSUER, subject="auth0|1")

    row = storage.get_recruiter("jane@brightsky.example")
    assert row["is_admin"] is False and row["last_seen_at"] is not None

    storage.remove_recruiter("jane@brightsky.example")
    assert storage.get_recruiter("jane@brightsky.example") is None
    assert not storage.record_sign_in("jane@brightsky.example", issuer=ISSUER, subject="auth0|1")


def test_email_stays_bound_to_the_first_account_until_reset(storage):
    storage.add_recruiter("jane@brightsky.example")
    assert storage.record_sign_in("jane@brightsky.example", issuer=ISSUER, subject="auth0|1")
    assert not storage.record_sign_in("jane@brightsky.example", issuer=ISSUER, subject="auth0|2")

    storage.reset_sign_in("jane@brightsky.example")
    assert storage.record_sign_in("jane@brightsky.example", issuer=ISSUER, subject="auth0|2")
    assert not storage.record_sign_in("jane@brightsky.example", issuer=ISSUER, subject="auth0|1")


def test_admin_flag_and_listing(storage):
    storage.add_recruiter("bob@brightsky.example")
    storage.add_recruiter("amy@brightsky.example", is_admin=True)
    assert [r["email"] for r in storage.list_recruiters()] == [
        "amy@brightsky.example", "bob@brightsky.example"]

    storage.set_admin("bob@brightsky.example", True)
    assert storage.get_recruiter("bob@brightsky.example")["is_admin"] is True


def test_add_recruiter_needs_an_email(storage):
    with pytest.raises(ValueError):
        storage.add_recruiter("not-an-email")
