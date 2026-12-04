import pytest

from services.auth import AccessPolicy, check_access
from services.storage import Storage


TENANT = "11111111-2222-3333-4444-555555555555"
OTHER_TENANT = "99999999-8888-7777-6666-555555555555"
DOMAIN = "brightsky.example"


def google(email="jane@brightsky.example", hd=DOMAIN, verified=True, sub="g-123"):
    claims = {"iss": "https://accounts.google.com", "sub": sub, "email": email,
              "email_verified": verified, "is_logged_in": True}
    if hd is not None:
        claims["hd"] = hd
    return claims


def microsoft(email="jane@brightsky.example", tenant=TENANT, tid=None, oid="m-123"):
    return {"iss": f"https://login.microsoftonline.com/{tenant}/v2.0", "tid": tid or tenant,
            "oid": oid, "sub": "pairwise", "preferred_username": email, "is_logged_in": True}


def policy(**overrides):
    config = {"allowed_emails": ["Jane@BrightSky.example"], "google_hosted_domain": DOMAIN,
              "microsoft_tenant_id": TENANT}
    config.update(overrides)
    return AccessPolicy.from_config(config)


# ------------------------------------------------------------ Google

def test_google_workspace_user_on_allowlist_is_allowed():
    decision = check_access(google(), policy())
    assert decision.allowed
    assert decision.email == "jane@brightsky.example"
    assert decision.subject == "g-123"


@pytest.mark.parametrize("claims", [
    google(verified=False),
    google(verified="false"),
    google(hd=None),                 # personal Google account using the work address
    google(hd="evil.example"),
])
def test_google_refuses_unverified_or_non_workspace_accounts(claims):
    assert not check_access(claims, policy()).allowed


def test_google_requires_hosted_domain_unless_explicitly_relaxed():
    assert not check_access(google(hd=None), policy(google_hosted_domain="")).allowed
    relaxed = policy(google_hosted_domain="", allow_personal_google_accounts=True)
    assert check_access(google(hd=None), relaxed).allowed


# ------------------------------------------------------------ Microsoft

def test_microsoft_user_in_our_tenant_is_allowed():
    decision = check_access(microsoft(), policy())
    assert decision.allowed
    assert decision.subject == "m-123"   # oid, not the per-app sub


def test_microsoft_refuses_other_tenants_claiming_our_email():
    """The nOAuth case: someone's own tenant sets their email to ours."""
    assert not check_access(microsoft(tenant=OTHER_TENANT), policy()).allowed
    assert not check_access(microsoft(tid=OTHER_TENANT), policy()).allowed


def test_microsoft_refused_when_tenant_not_configured():
    assert not check_access(microsoft(), policy(microsoft_tenant_id="")).allowed


# ------------------------------------------------------------ allowlist and shape

def test_email_not_on_allowlist_is_refused():
    assert not check_access(google(email="bob@brightsky.example"), policy()).allowed


def test_domain_allowlist():
    by_domain = policy(allowed_emails=[], allowed_domains=["@brightsky.example"])
    assert check_access(google(email="bob@brightsky.example"), by_domain).allowed


def test_nobody_gets_in_without_an_allowlist():
    assert not check_access(google(), policy(allowed_emails=[])).allowed


@pytest.mark.parametrize("claims", [
    {},
    {"iss": "https://evil.example", "sub": "x", "email": "jane@brightsky.example"},
    google(sub=""),
    google(email=""),
])
def test_unknown_issuer_or_missing_identity_is_refused(claims):
    assert not check_access(claims, policy()).allowed


# ------------------------------------------------------------ account binding

def test_email_stays_bound_to_the_first_account(tmp_path):
    storage = Storage(f"sqlite:///{tmp_path / 'auth.db'}")
    iss = "https://accounts.google.com"

    assert storage.record_sign_in("Jane@brightsky.example", issuer=iss, subject="g-1")
    assert storage.record_sign_in("jane@brightsky.example", issuer=iss, subject="g-1")
    assert not storage.record_sign_in("jane@brightsky.example", issuer=iss, subject="g-2")

    storage.forget_user("jane@brightsky.example")
    assert storage.record_sign_in("jane@brightsky.example", issuer=iss, subject="g-2")
