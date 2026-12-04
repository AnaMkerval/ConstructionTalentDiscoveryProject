"""Stable IDs for candidates, so the same person gets the same ID in every search.

Extraction returns no structured employer field, so the ID uses the person's
normalized name plus their most stable source URL:

1. A LinkedIn profile URL (linkedin.com/in/...) if one is listed, since it
   names the person directly.
2. Otherwise the first source URL in sorted order. Sorting makes the ID
   independent of the order the model happened to list sources in.

Limits: if two searches find the same person through completely different
pages, they get different IDs. Two different people with the same name and
the same main source would share an ID, which is unlikely in practice.
"""

import hashlib
import re
import unicodedata
from urllib.parse import urlsplit


ID_LENGTH = 16


def normalize_name(name) -> str:
    text = unicodedata.normalize("NFKD", str(name or ""))
    text = text.encode("ascii", "ignore").decode("ascii").lower()
    text = re.sub(r"[^a-z0-9]+", " ", text)
    return " ".join(text.split())


def normalize_url(url) -> str:
    """Lowercase host, no scheme, no www, query, fragment or trailing slash."""

    parts = urlsplit(str(url or "").strip())
    host = parts.netloc.lower().removeprefix("www.")
    if not host:
        return ""
    return host + parts.path.rstrip("/").lower()


def primary_source(candidate: dict) -> str:

    sources = [
        normalize_url(url)
        for url in candidate.get("sources", []) or []
    ]
    sources = sorted(url for url in sources if url)

    for url in sources:
        if re.match(r"^([a-z]{2,3}\.)?linkedin\.com/in/", url):
            return url

    return sources[0] if sources else ""


def candidate_id(candidate: dict) -> str:

    key = normalize_name(candidate.get("name")) + "|" + primary_source(candidate)
    return hashlib.sha256(key.encode("utf-8")).hexdigest()[:ID_LENGTH]


def assign_candidate_ids(candidates: list[dict]) -> list[dict]:
    """Return copies with an "id" field, dropping later duplicates.

    Candidates arrive ranked, so the first copy kept is the best-scored one.
    """

    seen = set()
    result = []

    for candidate in candidates:
        cid = candidate_id(candidate)
        if cid in seen:
            continue
        seen.add(cid)
        result.append({**candidate, "id": cid})

    return result
