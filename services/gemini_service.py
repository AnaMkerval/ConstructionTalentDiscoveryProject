import json
import os

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

from services.api_keys import require_gemini_key


load_dotenv()


MODEL_NAME = os.getenv(
    "GEMINI_MODEL",
    "gemini-3.5-flash-lite"
)


# Gemini often answers 503 "high demand" or 429 for a few seconds at a time.
# Retry those with backoff (about 2s, then 4s) instead of failing the search.
GEMINI_RETRY = types.HttpRetryOptions(
    attempts=3,
    initial_delay=2,
    max_delay=20,
    http_status_codes=[429, 500, 502, 503, 504]
)


# Models to try, in order, when the main model stays overloaded after retries.
FALLBACK_MODELS = [
    model.strip()
    for model in os.getenv(
        "GEMINI_FALLBACK_MODELS",
        "gemini-3.1-flash-lite,gemini-2.5-flash"
    ).split(",")
    if model.strip() and model.strip() != MODEL_NAME
]

TEMPORARY_ERROR_CODES = {429, 500, 502, 503, 504}


def generate(client: genai.Client, contents, config):
    """generate_content with the main model, then each fallback model if
    Gemini is overloaded. Other errors (bad key, bad request) raise at once."""

    models = [MODEL_NAME, *FALLBACK_MODELS]

    for index, model in enumerate(models):
        try:
            return client.models.generate_content(
                model=model,
                contents=contents,
                config=config
            )
        except errors.APIError as error:
            if (
                error.code not in TEMPORARY_ERROR_CODES
                or index == len(models) - 1
            ):
                raise
            print(f"Gemini model {model} unavailable ({error.code}), trying {models[index + 1]}")


JSON_ATTEMPTS = 2


def generate_json(
    client: genai.Client,
    prompt: str,
    temperature: float,
    schema=None
) -> dict:
    """Ask Gemini for a JSON object and parse it.

    schema (a Pydantic model) makes Gemini follow that exact structure, which
    also keeps the JSON valid. If the answer still can't be parsed, ask again
    once instead of failing the search.
    """

    config = types.GenerateContentConfig(
        temperature=temperature,
        response_mime_type="application/json",
        response_schema=schema,
        max_output_tokens=16384
    )

    for attempt in range(JSON_ATTEMPTS):

        response = generate(client, prompt, config)
        text = response.text or ""

        try:
            result = json.loads(text)
        except json.JSONDecodeError as error:
            print(
                f"Gemini returned invalid JSON (attempt {attempt + 1}): {error}"
            )
            if attempt == JSON_ATTEMPTS - 1:
                raise ValueError(
                    "Gemini returned invalid JSON twice. "
                    f"Last error: {error}"
                ) from error
            continue

        if not isinstance(result, dict):
            raise ValueError("Gemini returned JSON that is not an object.")

        return result


def gemini_client(api_key: str) -> genai.Client:
    """A Gemini client that retries temporary errors."""

    return genai.Client(
        api_key=api_key,
        http_options=types.HttpOptions(retry_options=GEMINI_RETRY)
    )


LIST_FIELDS = [
    "alternative_titles",
    "adjacent_titles",
    "required_experience",
    "preferred_experience",
    "project_types",
    "responsibilities",
    "technical_skills",
    "company_types",
    "certifications",
    "exclusions",
    "evidence_sources",
    "search_terms"
]


def get_list(
    requirements: dict,
    field_name: str
) -> list[str]:

    value = requirements.get(
        field_name,
        []
    )

    if isinstance(value, str):
        value = [value]

    if not isinstance(value, list):
        return []

    result = []

    for item in value:

        if isinstance(item, dict):

            values = [
                item.get(
                    "requirement",
                    ""
                )
            ]

            search_terms = item.get(
                "search_terms",
                []
            )

            if isinstance(search_terms, str):
                search_terms = [
                    search_terms
                ]

            if isinstance(search_terms, list):
                values.extend(
                    search_terms
                )

        else:

            values = [
                item
            ]

        for current_value in values:

            current_value = str(
                current_value
            ).strip()

            if current_value:
                result.append(
                    current_value
                )

    unique_items = []
    seen = set()

    for item in result:

        key = item.lower()

        if key not in seen:
            seen.add(key)
            unique_items.append(item)

    return unique_items


def add_query(
    query_list: list[str],
    query: str,
    limit: int
) -> None:

    if len(query_list) >= limit:
        return

    query = " ".join(
        str(query).split()
    ).strip()

    if not query:
        return

    existing = {
        item.lower()
        for item in query_list
    }

    if query.lower() not in existing:
        query_list.append(query)


def add_location(
    query: str,
    location: str
) -> str:

    if location:
        return f"{query} {location}"

    return query


def quoted(term: str) -> str:

    term = str(term).strip()

    if not term:
        return ""

    return f'"{term}"'


def generate_search_queries(
    role_requirements: dict
) -> dict:

    if not isinstance(role_requirements, dict):
        role_requirements = {}

    role_family = str(
        role_requirements.get(
            "role_family",
            ""
        )
    ).strip()

    location = str(
        role_requirements.get(
            "location",
            ""
        )
    ).strip()

    role_titles = []

    for title in [
        role_family,
        *get_list(
            role_requirements,
            "alternative_titles"
        )
    ]:

        if title and title.lower() not in {
            item.lower()
            for item in role_titles
        }:
            role_titles.append(title)

    adjacent_titles = get_list(
        role_requirements,
        "adjacent_titles"
    )

    project_types = get_list(
        role_requirements,
        "project_types"
    )

    responsibilities = get_list(
        role_requirements,
        "responsibilities"
    )

    required_experience = get_list(
        role_requirements,
        "required_experience"
    )

    technical_skills = get_list(
        role_requirements,
        "technical_skills"
    )

    company_types = get_list(
        role_requirements,
        "company_types"
    )

    search_terms = get_list(
        role_requirements,
        "search_terms"
    )

    must_have = get_list(
        role_requirements,
        "must_have"
    )

    preferred = get_list(
        role_requirements,
        "preferred"
    )

    title_queries = []
    project_queries = []
    skill_queries = []
    company_queries = []
    broader_queries = []
    evidence_queries = []

    # Searches look for people, not job ads. title, skill and broader
    # queries run on LinkedIn profiles (see search_service.CATEGORY_SETTINGS);
    # the rest run on the open web, with job sites filtered out.

    lead_titles = role_titles[:4]
    main_title = lead_titles[0] if lead_titles else "construction"

    # Short phrases make better search terms than full requirement sentences.
    def short_terms(terms, max_words=4):
        return [term for term in terms if len(term.split()) <= max_words]

    focus_projects = short_terms(project_types)[:3]

    # 1. LinkedIn profiles: each title, with each project type when given.

    for title in lead_titles:

        for project_type in focus_projects or [""]:

            add_query(
                title_queries,
                add_location(
                    f"{quoted(title)} {project_type} construction",
                    location
                ),
                limit=8
            )

    # 2. Project pages and news that name the people who ran the work.

    for project_type in focus_projects or ["commercial"]:

        for title in lead_titles[:2]:

            add_query(
                project_queries,
                add_location(
                    f"{project_type} construction project {quoted(title)}",
                    location
                ),
                limit=6
            )

    # 3. LinkedIn profiles that mention a required skill or experience.

    skill_terms = short_terms([
        *must_have,
        *required_experience,
        *technical_skills,
        *responsibilities,
        *preferred
    ])

    for term in skill_terms:

        add_query(
            skill_queries,
            add_location(
                f"{quoted(main_title)} {quoted(term)}",
                location
            ),
            limit=6
        )

    # 4. Company team and leadership pages.

    for company_type in short_terms(company_types)[:3] or ["general contractor"]:

        add_query(
            company_queries,
            add_location(
                f"{company_type} {quoted(main_title)} \"our team\"",
                location
            ),
            limit=4
        )

    # 5. LinkedIn profiles for adjacent titles (people a title search misses).

    for title in adjacent_titles:

        add_query(
            broader_queries,
            add_location(
                f"{quoted(title)} {focus_projects[0] if focus_projects else ''} construction",
                location
            ),
            limit=6
        )

    # 6. News and press releases: promotions, hires, project milestones, awards.

    for title in lead_titles[:2]:

        add_query(
            evidence_queries,
            add_location(
                f"{quoted(title)} construction promoted OR named OR joins",
                location
            ),
            limit=8
        )

    for project_type in focus_projects or ["construction"]:

        add_query(
            evidence_queries,
            add_location(
                f"{project_type} groundbreaking OR \"topping out\" OR completed "
                f"{quoted(main_title)}",
                location
            ),
            limit=8
        )

        add_query(
            evidence_queries,
            add_location(
                f"{project_type} construction award {quoted(main_title)}",
                location
            ),
            limit=8
        )

    return {
        "title_queries": title_queries,
        "project_queries": project_queries,
        "skill_queries": skill_queries,
        "company_queries": company_queries,
        "broader_queries": broader_queries,
        "evidence_queries": evidence_queries
    }


def analyze_role(
    role_description: str,
    location: str
) -> dict:

    api_key = require_gemini_key()

    client = gemini_client(api_key)

    prompt = f"""
You are a construction recruiting research assistant.

Analyze the following construction recruiting request:

Role description:
{role_description}

Location:
{location}

Return only valid JSON with exactly these fields:

{{
  "role_family": "",
  "seniority": "",
  "alternative_titles": [],
  "adjacent_titles": [],
  "must_have": [],
  "preferred": [],
  "required_experience": [],
  "preferred_experience": [],
  "project_types": [],
  "responsibilities": [],
  "technical_skills": [],
  "company_types": [],
  "certifications": [],
  "exclusions": [],
  "evidence_sources": [],
  "search_terms": [],
  "location": "{location}"
}}

Rules:

1. Identify the main construction role.
2. Include equivalent titles with similar responsibilities.
3. Put less equivalent but potentially relevant roles in adjacent_titles.
4. Put explicit required qualifications in must_have.
5. Put optional qualifications in preferred.
6. Keep required_experience and preferred_experience concise.
7. Extract project types only when the recruiter mentions them.
8. Extract responsibilities from the role description.
9. Do not assume healthcare, wet utilities, commercial, residential,
   or any other project type unless it is stated.
10. Do not assume certifications or company types.
11. Add search terms that could help find real people and project evidence.
12. Add exclusions for clearly unrelated roles.
13. Return an empty list when information is missing.
14. If the Location above is blank, set location to the job site,
    city, or region stated in the role description, or "" if none.
15. Return JSON only.
"""

    result = generate_json(client, prompt, temperature=0.2)

    # A typed location wins. Otherwise keep the one Gemini found in the
    # role description (for example, from an uploaded job PDF).
    if location.strip():
        result["location"] = location.strip()
    else:
        result["location"] = str(
            result.get("location") or ""
        ).strip()

    for field_name in LIST_FIELDS:

        value = result.get(
            field_name,
            []
        )

        if isinstance(value, str):
            result[field_name] = [value]

        elif not isinstance(value, list):
            result[field_name] = []

    if not isinstance(
        result.get("must_have", []),
        list
    ):
        result["must_have"] = []

    if not isinstance(
        result.get("preferred", []),
        list
    ):
        result["preferred"] = []

    if not isinstance(
        result.get("seniority", ""),
        str
    ):
        result["seniority"] = ""

    if not isinstance(
        result.get("role_family", ""),
        str
    ):
        result["role_family"] = ""

    return result
