"""Who may use the app, decided from the claims in the sign-in provider's ID token.

Streamlit's st.login verifies the ID token (signature, issuer, audience, nonce)
and keeps its claims in a signed, HTTP-only cookie. This module decides
whether those claims belong to an allowed Bright Sky recruiter. The app calls
it on every rerun, so removing someone from the allowlist takes effect
immediately, even though their login cookie lasts 30 days.

Rules (see issue #8):
- Google: email_verified must be true, and the hd (Workspace domain) claim must
  match [access].google_hosted_domain. This refuses personal Google accounts
  created with a work address.
- Microsoft: the token must come from Bright Sky's own tenant
  ([access].microsoft_tenant_id). Microsoft doesn't verify the email claim, so a
  token from any other tenant could claim any address ("nOAuth").
- The email must be on [access].allowed_emails or in [access].allowed_domains.
  With neither set, nobody gets in.
- Any other provider is refused.
"""

from collections.abc import Mapping
from dataclasses import dataclass


GOOGLE_ISSUERS = frozenset({"https://accounts.google.com", "accounts.google.com"})
MICROSOFT_ISSUER_PREFIX = "https://login.microsoftonline.com/"


def _lower_set(values) -> frozenset[str]:
    if isinstance(values, str):
        values = [values]
    return frozenset(
        str(value).strip().lower()
        for value in values or []
        if str(value).strip()
    )


def _is_true(value) -> bool:
    return value is True or str(value).strip().lower() == "true"


@dataclass(frozen=True)
class AccessPolicy:
    allowed_emails: frozenset[str] = frozenset()
    allowed_domains: frozenset[str] = frozenset()
    google_hosted_domain: str = ""
    allow_personal_google_accounts: bool = False
    microsoft_tenant_id: str = ""

    @classmethod
    def from_config(cls, section: Mapping | None) -> "AccessPolicy":
        section = section or {}
        return cls(
            allowed_emails=_lower_set(section.get("allowed_emails")),
            allowed_domains=_lower_set(
                domain.lstrip("@") for domain in _lower_set(section.get("allowed_domains"))
            ),
            google_hosted_domain=str(section.get("google_hosted_domain") or "").strip().lower(),
            allow_personal_google_accounts=_is_true(section.get("allow_personal_google_accounts")),
            microsoft_tenant_id=str(section.get("microsoft_tenant_id") or "").strip().lower(),
        )


@dataclass(frozen=True)
class AccessDecision:
    allowed: bool
    email: str = ""
    issuer: str = ""
    subject: str = ""
    # For server logs, not shown to the user.
    reason: str = ""


def _deny(reason, email="", issuer="", subject="") -> AccessDecision:
    return AccessDecision(False, email, issuer, subject, reason)


def check_access(claims: Mapping, policy: AccessPolicy) -> AccessDecision:

    issuer = str(claims.get("iss") or "").strip()

    if issuer in GOOGLE_ISSUERS:
        email = str(claims.get("email") or "").strip().lower()
        subject = str(claims.get("sub") or "").strip()

        if not _is_true(claims.get("email_verified")):
            return _deny("google: email not verified", email, issuer, subject)

        if policy.google_hosted_domain:
            if str(claims.get("hd") or "").strip().lower() != policy.google_hosted_domain:
                return _deny("google: wrong or missing hosted domain (hd)", email, issuer, subject)
        elif not policy.allow_personal_google_accounts:
            return _deny("google: google_hosted_domain is not configured", email, issuer, subject)

    elif issuer.lower().startswith(MICROSOFT_ISSUER_PREFIX):
        email = str(claims.get("email") or claims.get("preferred_username") or "").strip().lower()
        # oid is the user's ID across the whole tenant; sub is per app.
        subject = str(claims.get("oid") or claims.get("sub") or "").strip()
        tenant = policy.microsoft_tenant_id

        if not tenant:
            return _deny("microsoft: microsoft_tenant_id is not configured", email, issuer, subject)

        expected_issuer = f"{MICROSOFT_ISSUER_PREFIX}{tenant}/v2.0"
        if issuer.lower() != expected_issuer or str(claims.get("tid") or "").strip().lower() != tenant:
            return _deny("microsoft: token from another tenant", email, issuer, subject)

    else:
        return _deny(f"unsupported issuer {issuer!r}", issuer=issuer)

    if not subject:
        return _deny("token has no subject", email, issuer)

    if "@" not in email:
        return _deny("token has no usable email", email, issuer, subject)

    if not (policy.allowed_emails or policy.allowed_domains):
        return _deny("no allowlist configured", email, issuer, subject)

    domain = email.rsplit("@", 1)[1]
    if email not in policy.allowed_emails and domain not in policy.allowed_domains:
        return _deny("not on the allowlist", email, issuer, subject)

    return AccessDecision(True, email, issuer, subject, "allowed")
