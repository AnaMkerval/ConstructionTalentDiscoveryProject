"""Who is signed in, decided from the claims in Auth0's ID token.

Recruiters sign in through Streamlit's st.login with Auth0 (OpenID Connect).
Streamlit verifies the ID token (signature, issuer, audience, nonce) and keeps
its claims in a signed, HTTP-only cookie for up to 30 days. This module checks
that those claims came from our own Auth0 tenant and carry a verified email.

Whether that email may use the app is decided separately, by the recruiters
table in the database (services/storage.py) and [access].admin_emails in the
secrets. The app checks both on every rerun, so removing someone takes effect
immediately, even though their login cookie lasts 30 days.

Rules:
- The token's issuer must be the Auth0 tenant in the provider's
  server_metadata_url. Tokens from anywhere else are refused.
- email_verified must be true. Anyone can sign up on the Auth0 page with any
  address; verifying it proves they own the inbox.
- The token must have a subject (the Auth0 user ID) and an email.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlparse


DISCOVERY_PATH = "/.well-known/openid-configuration"


def normalize_email(email) -> str:
    return str(email or "").strip().lower()


def email_set(values) -> frozenset[str]:
    if isinstance(values, str):
        values = [values]
    return frozenset(email for email in (normalize_email(v) for v in values or []) if "@" in email)


def _is_true(value) -> bool:
    return value is True or str(value).strip().lower() == "true"


def _normalize_issuer(issuer) -> str:
    return str(issuer or "").strip().rstrip("/").lower()


def issuer_from_metadata_url(url) -> str:
    """https://x.us.auth0.com/.well-known/openid-configuration -> https://x.us.auth0.com"""

    url = str(url or "").strip()
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc or not parsed.path.endswith(DISCOVERY_PATH):
        return ""
    return _normalize_issuer(url[: -len(DISCOVERY_PATH)])


@dataclass(frozen=True)
class Identity:
    ok: bool
    email: str = ""
    issuer: str = ""
    subject: str = ""
    # Set when the only problem is an unverified email: the person can fix it.
    needs_verification: bool = False
    # For server logs, not shown to the user.
    reason: str = ""


def check_identity(claims: Mapping, expected_issuers) -> Identity:
    """expected_issuers: the Auth0 tenant URL(s) tokens may come from."""

    issuer = str(claims.get("iss") or "").strip()
    email = normalize_email(claims.get("email"))
    subject = str(claims.get("sub") or "").strip()

    def refuse(reason, **extra):
        return Identity(False, email, issuer, subject, reason=reason, **extra)

    if isinstance(expected_issuers, str):
        expected_issuers = [expected_issuers]
    expected = {_normalize_issuer(i) for i in expected_issuers or []} - {""}

    if not expected:
        return refuse("auth0 issuer is not configured")

    if _normalize_issuer(issuer) not in expected:
        return refuse(f"token from unexpected issuer {issuer!r}")

    if not subject:
        return refuse("token has no subject")

    if "@" not in email:
        return refuse("token has no usable email")

    if not _is_true(claims.get("email_verified")):
        return refuse("email not verified", needs_verification=True)

    return Identity(True, email, issuer, subject, reason="verified")
