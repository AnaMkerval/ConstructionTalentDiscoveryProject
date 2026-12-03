import json
import os

from dotenv import load_dotenv
from google import genai
from google.genai import types


load_dotenv()


MODEL_NAME = os.getenv(
    "GEMINI_MODEL",
    "gemini-3.5-flash-lite"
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

    # 1. Exact and equivalent job titles

    for title in role_titles:

        add_query(
            title_queries,
            add_location(
                f"{quoted(title)} construction",
                location
            ),
            limit=6
        )

    # 2. Project type searches

    for project_type in project_types:

        for title in role_titles[:3]:

            add_query(
                project_queries,
                add_location(
                    f"{quoted(project_type)} {quoted(title)}",
                    location
                ),
                limit=10
            )

    # 3. Responsibilities and skills

    skill_terms = [
        *required_experience,
        *responsibilities,
        *technical_skills,
        *must_have,
        *preferred
    ]

    for term in skill_terms:

        for title in role_titles[:2]:

            add_query(
                skill_queries,
                add_location(
                    f"{quoted(term)} {quoted(title)}",
                    location
                ),
                limit=12
            )

    # 4. Company type searches

    for company_type in company_types:

        for title in role_titles[:3]:

            add_query(
                company_queries,
                add_location(
                    f"{quoted(company_type)} {quoted(title)}",
                    location
                ),
                limit=8
            )

    # 5. Adjacent role searches

    for title in adjacent_titles:

        add_query(
            broader_queries,
            add_location(
                f"{quoted(title)} construction",
                location
            ),
            limit=8
        )

    for term in [
        *responsibilities,
        *technical_skills,
        *search_terms
    ]:

        add_query(
            broader_queries,
            add_location(
                f"{quoted(term)} construction",
                location
            ),
            limit=8
        )

    # 6. Evidence searches designed to find named people

    evidence_terms = [
        "project team",
        "construction team",
        "leadership team",
        "staff",
        "project manager",
        "superintendent",
        "general foreman",
        "press release",
        "project award",
        "completed project"
    ]

    evidence_subjects = [
        *role_titles[:4],
        *project_types[:4]
    ]

    for subject in evidence_subjects:

        for evidence_term in evidence_terms:

            query = (
                f"{quoted(subject)} "
                f"{quoted(evidence_term)}"
            )

            query = add_location(
                query,
                location
            )

            query = (
                f"{query} "
                f"-jobs -careers -hiring -recruiter"
            )

            add_query(
                evidence_queries,
                query,
                limit=20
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

    api_key = os.getenv(
        "GEMINI_API_KEY"
    )

    if not api_key:
        raise ValueError("GEMINI_API_KEY was not found.")

    client = genai.Client(api_key=api_key)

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

    response = client.models.generate_content(
        model=MODEL_NAME,
        contents=prompt,
        config=types.GenerateContentConfig(
            temperature=0.2,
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
