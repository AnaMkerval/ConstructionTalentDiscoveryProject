import json
import os
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from dotenv import load_dotenv
from google import genai
from google.genai import errors, types

from services import ranking_config
from services.api_keys import require_gemini_key
from services.ranking_service import corrected_location


load_dotenv()


MODEL_NAME = os.getenv(
    "GEMINI_MODEL",
    "gemini-3.5-flash-lite"
)


# Gemini often answers 503 "high demand" or 429. Retry once after a short
# pause, then move on to a fallback model rather than waiting longer.
GEMINI_RETRY = types.HttpRetryOptions(
    attempts=2,
    initial_delay=1,
    max_delay=5,
    http_status_codes=[429, 500, 502, 503, 504]
)

# A model that was overloaded is skipped for this long, so later calls go
# straight to a model that works instead of waiting through retries again.
OVERLOADED_SKIP_SECONDS = 300
GEMINI_TIMEOUT_MS = 30_000
overloaded_until: dict[str, float] = {}


# Models to try, in order, when the main model stays overloaded after retries.
FALLBACK_MODELS = [
    model.strip()
    for model in os.getenv(
        "GEMINI_FALLBACK_MODELS",
        "gemini-3.1-flash-lite,gemini-3.5-flash"
    ).split(",")
    if model.strip() and model.strip() != MODEL_NAME
]

TEMPORARY_ERROR_CODES = {429, 500, 502, 503, 504}

# 404 means Google retired or doesn't offer that model to this key. Move on
# to the next model rather than failing the search.
SKIP_MODEL_ERROR_CODES = TEMPORARY_ERROR_CODES | {404}


def available_models() -> list[str]:
    """Models to try, in order, leaving out ones that were recently overloaded."""

    all_models = [MODEL_NAME, *FALLBACK_MODELS]
    now = time.time()

    return [
        model for model in all_models
        if overloaded_until.get(model, 0) <= now
    ] or all_models


def generate(
    client: genai.Client,
    contents,
    config,
    models: list[str] | None = None
):
    """generate_content with each model in turn until one answers.

    Overloaded (429/5xx), timed-out or dropped requests move on to the next
    model. Other errors (bad key, bad request) raise at once.
    """

    models = models or available_models()

    for index, model in enumerate(models):
        try:
            return client.models.generate_content(
                model=model,
                contents=contents,
                config=config
            )
        except Exception as error:
            if (
                isinstance(error, errors.APIError)
                and error.code not in SKIP_MODEL_ERROR_CODES
            ):
                raise
            overloaded_until[model] = time.time() + OVERLOADED_SKIP_SECONDS
            if index == len(models) - 1:
                raise
            print(f"Gemini model {model} unavailable ({type(error).__name__}), trying {models[index + 1]}")


# Most Gemini calls answer in 2-8 seconds, but an overloaded model can take
# 15-20+ seconds, or fail after that long. If a call hasn't answered by then,
# send the same request to a fallback model and use whichever answers first.
BACKUP_REQUEST_AFTER_SECONDS = 8

# Shared threads for these calls. A slow request that lost the race keeps
# running here in the background instead of holding up the search.
gemini_pool = ThreadPoolExecutor(max_workers=32)


def first_success(futures: list):
    """Result of the first future to succeed, or the last error if all fail."""

    pending = set(futures)
    last_error = None

    while pending:
        done, pending = wait(pending, return_when=FIRST_COMPLETED)

        for future in done:
            try:
                return future.result()
            except Exception as error:
                last_error = error

    raise last_error


def generate_with_backup(client: genai.Client, contents, config):
    """generate(), plus a backup request to a different model if it's slow."""

    models = available_models()
    primary = gemini_pool.submit(generate, client, contents, config, models)

    if len(models) < 2:
        return primary.result()

    done, _ = wait([primary], timeout=BACKUP_REQUEST_AFTER_SECONDS)

    if done:
        return primary.result()

    # That model is struggling: skip it for a while, like an error would, and
    # ask the next model in line.
    print(f"Gemini model {models[0]} is slow, sending a backup request to {models[1]}.")
    overloaded_until[models[0]] = time.time() + OVERLOADED_SKIP_SECONDS
    backup = gemini_pool.submit(generate, client, contents, config, models[1:])

    return first_success([primary, backup])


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

        response = generate_with_backup(client, prompt, config)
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
        http_options=types.HttpOptions(
            retry_options=GEMINI_RETRY,
            # Give up on a hung request after 30 seconds (value is in ms).
            timeout=GEMINI_TIMEOUT_MS
        )
    )


LIST_FIELDS = [
    "alternative_titles",
    "adjacent_titles",
    "required_experience",
    "preferred_experience",
    "project_types",
    "adjacent_project_types",
    "responsibilities",
    "technical_skills",
    "company_types",
    "certifications",
    "screening",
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


def default_adjacent_project_types(project_types: list[str]) -> list[str]:
    """Adjacent sectors from ranking_config, for roles analyzed before
    adjacent_project_types existed or when the model left it empty."""

    found = []
    for project_type in project_types:
        text = f" {' '.join(str(project_type).lower().split())} "
        for sector, terms in ranking_config.SECTOR_SYNONYMS.items():
            if any(f" {term} " in text for term in terms):
                for neighbour in ranking_config.ADJACENT_SECTORS.get(sector, []):
                    if neighbour not in found:
                        found.append(neighbour)
    return found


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

    adjacent_project_types = get_list(
        role_requirements,
        "adjacent_project_types"
    ) or default_adjacent_project_types(project_types)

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

    # Related project types whose experience carries over. Only used when
    # the role names project types.
    adjacent_projects = [
        term for term in short_terms(adjacent_project_types)
        if term.lower() not in {item.lower() for item in focus_projects}
    ][:2] if focus_projects else []

    # 1. LinkedIn profiles: each title, with each project type when given.
    # The main title also runs with adjacent project types, before the
    # other titles, so they fit within the category's query limit.

    for index, title in enumerate(lead_titles):

        title_projects = focus_projects or [""]
        if index == 0:
            title_projects = title_projects + adjacent_projects

        for project_type in title_projects:

            add_query(
                title_queries,
                add_location(
                    f"{quoted(title)} {project_type} construction",
                    location
                ),
                limit=8
            )

    # 2. Project pages and news that name the people who ran the work.

    # The main title with each project type and the first adjacent one,
    # then the second title.

    project_pairs = [
        (project_type, main_title)
        for project_type in (focus_projects or ["commercial"]) + adjacent_projects[:1]
    ] + [
        (project_type, title)
        for title in lead_titles[1:2]
        for project_type in focus_projects or ["commercial"]
    ]

    for project_type, title in project_pairs:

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
  "adjacent_project_types": [],
  "responsibilities": [],
  "technical_skills": [],
  "company_types": [],
  "certifications": [],
  "screening": [],
  "exclusions": [],
  "evidence_sources": [],
  "search_terms": [],
  "location": "{location}"
}}

Rules:

1. Identify the main construction role.
2. Include equivalent titles with similar responsibilities.
3. Put less equivalent but potentially relevant roles in adjacent_titles.
4. Put explicit required qualifications in must_have. Requirements that
   a public profile can't show and a recruiter checks on a call go in
   screening instead of must_have, preferred or technical_skills:
   education such as a high school diploma or GED, physical abilities
   (lifting, standing, physical labor), teamwork, attitude and work
   ethic, willingness to learn or take direction, schedule and
   availability, background checks, drug tests, driver's license,
   reliable transportation, work authorization and basic computer
   skills.
5. Put optional qualifications in preferred.
6. Keep required_experience and preferred_experience concise.
7. Extract project types only when the recruiter mentions them.
8. Extract responsibilities from the role description.
9. Do not assume healthcare, wet utilities, commercial, residential,
   or any other project type unless it is stated.
   When project_types is not empty, put 2 to 4 closely related project
   types in adjacent_project_types: work whose experience carries over
   (for example, hospital -> medical office building, laboratory,
   senior living; data center -> industrial, laboratory; multifamily ->
   hotel, senior living). Use short phrases. Leave it empty when
   project_types is empty.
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

    # Fix a misspelled city ("Los Angles") so searches and the distance
    # score use the real place.
    result["location"] = corrected_location(result["location"])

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
