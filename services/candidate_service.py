import json
from concurrent.futures import ThreadPoolExecutor
import os
from urllib.parse import urlsplit, urlunsplit

from dotenv import load_dotenv
from pydantic import BaseModel

from services.api_keys import require_gemini_key
from services.gemini_service import gemini_client, generate_json


# The exact structure Gemini must return (structured output). This keeps the
# answer valid JSON with every field present.
class VerifiedFact(BaseModel):
    claim: str
    evidence: str
    source_url: str


class Inference(BaseModel):
    claim: str
    reasoning: str
    source_url: str


class Role(BaseModel):
    title: str
    employer: str
    start: str
    end: str
    source_url: str


class UnmetRequirement(BaseModel):
    requirement: str
    evidence: str
    source_url: str


class CandidateResult(BaseModel):
    name: str
    professional_identity: str
    location: str
    location_verified: bool
    confidence: str
    match_summary: str
    match_reasons: list[str]
    concerns: list[str]
    verified_facts: list[VerifiedFact]
    reasonable_inferences: list[Inference]
    experience: list[Role]
    requirements_not_met: list[UnmetRequirement]
    unknowns: list[str]
    sources: list[str]


class CandidateList(BaseModel):
    candidates: list[CandidateResult]


load_dotenv()


# How many pages from each kind of search Gemini reads (40 in total). LinkedIn
# profile searches (title, skill, broader) name a real person on nearly every
# page, so they get the largest share.
SOURCES_PER_CATEGORY = {
    "title_queries": 16,
    "project_queries": 5,
    "skill_queries": 6,
    "company_queries": 3,
    "broader_queries": 5,
    "evidence_queries": 5
}

SOURCE_CATEGORIES = list(SOURCES_PER_CATEGORY)

# Candidates shown after ranking.
MAX_CANDIDATES = 12

# Gemini reads the sources in this many parallel batches (see extract_candidates).
EXTRACTION_BATCHES = 4
CANDIDATES_PER_BATCH = 5


def normalize_source_url(url: str) -> str:
    """Normalize harmless URL differences for source validation."""

    parts = urlsplit(str(url).strip())

    return urlunsplit(
        (
            parts.scheme.lower(),
            parts.netloc.lower(),
            parts.path.rstrip("/"),
            parts.query,
            ""
        )
    )


def select_sources(
    web_results: list[dict],
    max_sources: int = 40
) -> list[dict]:

    if not isinstance(web_results, list):
        return []

    selected = []
    seen_urls = set()

    for category in SOURCE_CATEGORIES:

        category_results = [
            result
            for result in web_results
            if isinstance(result, dict)
            and (
                result.get("category") == category
                or (
                    isinstance(result.get("categories"), list)
                    and category in result.get("categories", [])
                )
            )
        ]

        for result in category_results[:SOURCES_PER_CATEGORY[category]]:

            url = str(
                result.get("url", "")
            ).strip()

            if not url or url in seen_urls:
                continue

            seen_urls.add(url)
            selected.append(result)

            if len(selected) >= max_sources:
                return selected

    if not selected:

        for result in web_results[:max_sources]:

            if not isinstance(result, dict):
                continue

            url = str(
                result.get("url", "")
            ).strip()

            if not url or url in seen_urls:
                continue

            seen_urls.add(url)
            selected.append(result)

    return selected


def extract_from_batch(
    role_requirements: dict,
    selected_sources: list[dict],
    api_key: str,
    max_candidates: int
) -> list[dict]:
    """Ask Gemini for candidates found in one batch of sources."""

    allowed_source_urls = {
        normalize_source_url(result.get("url", "")): str(
            result.get("url", "")
        ).strip()
        for result in selected_sources
        if isinstance(result, dict)
        and str(result.get("url", "")).strip()
    }

    source_text = []

    for index, result in enumerate(
        selected_sources,
        start=1
    ):

        source_text.append(
            f"""
SOURCE {index}
Title: {result.get("title", "")}
URL: {result.get("url", "")}
Category: {result.get("category", "")}
Search query: {result.get("query", "")}

Content:
{str(result.get("content", "") or "")[:1800]}
"""
        )

    sources = "\n".join(source_text)

    prompt = f"""
You are a construction recruiting research assistant.

Recruiting requirements:
{json.dumps(role_requirements, indent=2)}

Public sources:
{sources}

Identify possible real construction candidates from the sources.

Return only valid JSON using this format:

{{
  "candidates": [
    {{
      "name": "",
      "professional_identity": "",
      "location": "",
      "location_verified": false,
      "confidence": "high, medium, or low",
      "match_summary": "",
      "match_reasons": [],
      "concerns": [],
      "verified_facts": [
        {{
          "claim": "",
          "evidence": "",
          "source_url": ""
        }}
      ],
      "reasonable_inferences": [
        {{
          "claim": "",
          "reasoning": "",
          "source_url": ""
        }}
      ],
      "experience": [
        {{
          "title": "",
          "employer": "",
          "start": "",
          "end": "",
          "source_url": ""
        }}
      ],
      "requirements_not_met": [
        {{
          "requirement": "",
          "evidence": "",
          "source_url": ""
        }}
      ],
      "unknowns": [],
      "sources": []
    }}
  ]
}}

Important rules:

1. Include real people only.
2. Include a person when the source provides a real name and at
   least one credible construction-related fact.
3. The person does not need to satisfy every recruiting requirement.
4. Accept exact, equivalent, and adjacent construction job titles.
5. Keep partial matches as possible leads.
6. If project type, location, management scope, or responsibilities
   are not confirmed, list them under unknowns.
7. Use reasonable_inferences only for conclusions that are not directly
   proven by the source.
8. Do not invent names, experience, or project involvement.
9. Do not include companies as candidates.
10. Do not include unnamed people.
11. Do not include generic job listings unless the page identifies
    a specific real person.
12. Exclude school administrators, teachers, recruiters, and unrelated
    administrators.
13. Every verified fact must include evidence and an exact source URL
    copied from the sources above.
14. Use only URLs provided above.
15. Set location to where the person lives or works. Set
    location_verified to true only when a source states it (for
    example, a profile location). If you inferred it, or it is only
    where a project was built, set location_verified to false.
16. List each job the sources show in experience, with title,
    employer, and start and end exactly as written (for example,
    "Jan 2009", "2015" or "Present"). Leave start or end empty when
    the source gives no date. Never guess dates. Use the URL of the
    source that shows the job.
17. List a requirement in requirements_not_met only when a source shows
    the person does NOT meet it (for example, a source says they have
    no driver's license, or are still in high school). Copy the
    requirement's wording, quote the evidence and give the source URL.
    A requirement the sources don't mention is not unmet: list it
    under unknowns instead.
18. Return up to {max_candidates} possible candidates, strongest matches first.
19. Return JSON only.
"""

    client = gemini_client(api_key)

    result = generate_json(
        client,
        prompt,
        temperature=0.3,
        schema=CandidateList
    )

    candidates = result.get(
        "candidates",
        []
    )

    if not isinstance(candidates, list):
        candidates = []

    print(
        f"Raw candidates returned by Gemini: "
        f"{len(candidates)}"
    )

    cleaned_candidates = []
    seen_names = set()

    for candidate in candidates:

        if not isinstance(candidate, dict):
            continue

        name = str(
            candidate.get("name", "")
        ).strip()

        verified_facts = candidate.get(
            "verified_facts",
            []
        )

        if not name:
            continue

        if not isinstance(verified_facts, list):
            continue

        cleaned_facts = []

        for fact in verified_facts:
            if not isinstance(fact, dict):
                continue

            source_url = str(fact.get("source_url", "")).strip()
            normalized_url = normalize_source_url(source_url)

            if (
                not str(fact.get("claim", "")).strip()
                or not str(fact.get("evidence", "")).strip()
                or normalized_url not in allowed_source_urls
            ):
                continue

            cleaned_fact = dict(fact)
            cleaned_fact["source_url"] = allowed_source_urls[
                normalized_url
            ]
            cleaned_facts.append(cleaned_fact)

        verified_facts = cleaned_facts

        if not verified_facts:
            continue

        candidate["verified_facts"] = verified_facts

        experience = candidate.get("experience", [])
        candidate["experience"] = [
            {
                **role,
                "source_url": allowed_source_urls[
                    normalize_source_url(role.get("source_url", ""))
                ]
            }
            for role in (experience if isinstance(experience, list) else [])
            if isinstance(role, dict)
            and str(role.get("title", "")).strip()
            and normalize_source_url(role.get("source_url", ""))
            in allowed_source_urls
        ]

        unmet = candidate.get("requirements_not_met", [])
        candidate["requirements_not_met"] = [
            {
                **item,
                "source_url": allowed_source_urls[
                    normalize_source_url(item.get("source_url", ""))
                ]
            }
            for item in (unmet if isinstance(unmet, list) else [])
            if isinstance(item, dict)
            and str(item.get("requirement", "")).strip()
            and str(item.get("evidence", "")).strip()
            and normalize_source_url(item.get("source_url", ""))
            in allowed_source_urls
        ]

        name_key = " ".join(
            name.lower().split()
        )

        if name_key in seen_names:
            continue

        source_urls = []

        for fact in verified_facts:

            if not isinstance(fact, dict):
                continue

            source_url = str(
                fact.get("source_url", "")
            ).strip()

            if source_url and source_url not in source_urls:
                source_urls.append(source_url)

        candidate_sources = candidate.get(
            "sources",
            []
        )

        if isinstance(candidate_sources, list):

            for source in candidate_sources:

                source = str(source).strip()
                normalized_source = normalize_source_url(source)

                if (
                    normalized_source in allowed_source_urls
                    and allowed_source_urls[normalized_source]
                    not in source_urls
                ):
                    source_urls.append(
                        allowed_source_urls[normalized_source]
                    )

        candidate["sources"] = source_urls

        inferences = candidate.get(
            "reasonable_inferences",
            []
        )

        if isinstance(inferences, list):
            candidate["reasonable_inferences"] = [
                inference
                for inference in inferences
                if isinstance(inference, dict)
                and (
                    not str(inference.get("source_url", "")).strip()
                    or normalize_source_url(
                        inference.get("source_url", "")
                    ) in allowed_source_urls
                )
            ]

        seen_names.add(name_key)
        cleaned_candidates.append(candidate)

    print(
        f"Candidates kept after cleaning: "
        f"{len(cleaned_candidates)}"
    )

    return cleaned_candidates[:max_candidates]


def merge_candidate(existing: dict, duplicate: dict) -> None:
    """Add facts and sources from a duplicate of the same person."""

    known_claims = {
        str(fact.get("claim", "")).strip().lower()
        for fact in existing.get("verified_facts", [])
    }

    for fact in duplicate.get("verified_facts", []):
        claim = str(fact.get("claim", "")).strip().lower()
        if claim and claim not in known_claims:
            known_claims.add(claim)
            existing.setdefault("verified_facts", []).append(fact)

    known_roles = {
        (
            str(role.get("title", "")).strip().lower(),
            str(role.get("employer", "")).strip().lower()
        )
        for role in existing.get("experience", [])
    }

    for role in duplicate.get("experience", []):
        key = (
            str(role.get("title", "")).strip().lower(),
            str(role.get("employer", "")).strip().lower()
        )
        if key not in known_roles:
            known_roles.add(key)
            existing.setdefault("experience", []).append(role)

    known_unmet = {
        str(item.get("requirement", "")).strip().lower()
        for item in existing.get("requirements_not_met", [])
    }
    for item in duplicate.get("requirements_not_met", []):
        key = str(item.get("requirement", "")).strip().lower()
        if key and key not in known_unmet:
            known_unmet.add(key)
            existing.setdefault("requirements_not_met", []).append(item)

    if duplicate.get("location_verified") and not existing.get("location_verified"):
        existing["location"] = duplicate.get("location", existing.get("location"))
        existing["location_verified"] = True

    for source in duplicate.get("sources", []):
        if source not in existing.setdefault("sources", []):
            existing["sources"].append(source)


def extract_candidates(
    role_requirements: dict,
    web_results: list[dict]
) -> list[dict]:
    """Find candidates in the web results.

    The sources are split into batches that Gemini reads at the same time.
    One long answer for all sources took 20-45 seconds; parallel batches
    take a few seconds. People found in more than one batch are merged.
    """

    api_key = require_gemini_key()

    selected_sources = select_sources(web_results)

    if not selected_sources:
        return []

    batch_count = min(EXTRACTION_BATCHES, len(selected_sources))
    batches = [
        selected_sources[index::batch_count]
        for index in range(batch_count)
    ]

    results = []
    errors = []

    # Slow Gemini calls get a backup request inside generate_json, so no
    # batch holds up the others for long.
    with ThreadPoolExecutor(max_workers=batch_count) as executor:
        futures = [
            executor.submit(
                extract_from_batch,
                role_requirements,
                batch,
                api_key,
                CANDIDATES_PER_BATCH
            )
            for batch in batches
        ]

        for future in futures:
            try:
                results.append(future.result())
            except Exception as error:
                errors.append(error)

    # If every batch failed (bad key, Gemini down), report it. If only some
    # failed, keep what the others found.
    if errors and not results:
        raise errors[0]

    if errors:
        print(f"{len(errors)} of {batch_count} extraction batches failed.")

    merged = {}

    for batch_candidates in results:
        for candidate in batch_candidates:
            name_key = " ".join(str(candidate.get("name", "")).lower().split())

            if name_key in merged:
                merge_candidate(merged[name_key], candidate)
            else:
                merged[name_key] = candidate

    return list(merged.values())
