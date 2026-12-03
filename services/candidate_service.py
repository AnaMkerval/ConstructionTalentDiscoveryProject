import json
import os
from urllib.parse import urlsplit, urlunsplit

from dotenv import load_dotenv
from google import genai
from google.genai import types

from services.gemini_service import MODEL_NAME


load_dotenv()


SOURCE_CATEGORIES = [
    "title_queries",
    "project_queries",
    "skill_queries",
    "company_queries",
    "broader_queries",
    "evidence_queries"
]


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
    per_category: int = 8,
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

        for result in category_results[:per_category]:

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


def extract_candidates(
    role_requirements: dict,
    web_results: list[dict]
) -> list[dict]:

    api_key = os.getenv("GEMINI_API_KEY")

    if not api_key:
        raise ValueError("GEMINI_API_KEY was not found.")

    selected_sources = select_sources(
        web_results
    )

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
15. Return up to 8 possible candidates.
16. Return JSON only.
"""

    client = genai.Client(
        api_key=api_key
    )

    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0.3,
            response_mime_type="application/json"
        )
    )

    try:
        result = json.loads(response.text)
    except json.JSONDecodeError as error:
        raise ValueError(
            f"Gemini returned invalid JSON: {response.text}"
        ) from error

    if not isinstance(result, dict):
        raise ValueError(
            "Gemini returned JSON that is not an object."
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

    return cleaned_candidates[:8]
