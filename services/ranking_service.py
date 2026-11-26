import re


STOP_WORDS = {
    "and",
    "or",
    "the",
    "with",
    "for",
    "in",
    "of",
    "a",
    "an",
    "experience"
}


def normalize(value) -> str:
    if value is None:
        return ""

    text = str(value).lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\s+", " ", text)

    return text.strip()


def requirement_values(value) -> list[str]:
    """Flatten string and structured requirement values."""

    if isinstance(value, str):
        return [value]

    if isinstance(value, dict):
        values = []
        requirement = value.get("requirement", "")
        if requirement:
            values.append(str(requirement))

        search_terms = value.get("search_terms", [])
        values.extend(requirement_values(search_terms))
        return values

    if isinstance(value, list):
        values = []
        for item in value:
            values.extend(requirement_values(item))
        return values

    if value is None:
        return []

    return [str(value)]


def requirement_matches(
    requirement: str,
    candidate_text: str
) -> bool:

    requirement = normalize(requirement)
    candidate_text = normalize(candidate_text)

    if not requirement or not candidate_text:
        return False

    aliases = {
        "hospital construction experience": [
            "hospital",
            "healthcare",
            "medical center",
            "health care"
        ],
        "hospital construction": [
            "hospital",
            "healthcare",
            "medical center",
            "health care"
        ],
        "healthcare construction": [
            "healthcare",
            "health care",
            "hospital",
            "medical center"
        ],
        "commercial construction": [
            "commercial construction",
            "commercial projects",
            "commercial building",
            "commercial"
        ],
        "subcontractor coordination": [
            "subcontractor",
            "subcontractors",
            "trade contractor",
            "trade contractors",
            "contractor coordination"
        ],
        "reading construction documents and blueprints": [
            "blueprint",
            "blueprints",
            "construction drawings",
            "construction documents",
            "plans and specifications",
            "specifications"
        ],
        "reading construction documents": [
            "construction documents",
            "construction drawings",
            "blueprints",
            "plans and specifications",
            "specifications"
        ],
        "blueprint reading": [
            "blueprint",
            "blueprints",
            "construction drawings",
            "plans and specifications"
        ]
    }

    if requirement in aliases:
        return any(
            alias in candidate_text
            for alias in aliases[requirement]
        )

    if requirement in candidate_text:
        return True

    words = [
        word
        for word in requirement.split()
        if word not in STOP_WORDS and len(word) > 3
    ]

    if not words:
        return False

    matched_words = [
        word
        for word in words
        if word in candidate_text
    ]

    return len(matched_words) / len(words) >= 0.75


def rank_candidates(
    candidates: list[dict],
    role_requirements: dict
) -> list[dict]:

    if not isinstance(candidates, list):
        return []

    if not isinstance(role_requirements, dict):
        role_requirements = {}

    role_family = normalize(
        role_requirements.get(
            "role_family",
            ""
        )
    )

    alternative_titles = [
        normalize(title)
        for title in requirement_values(
            role_requirements.get("alternative_titles", [])
        )
        if normalize(title)
    ]

    possible_role_titles = [
        role_family,
        *alternative_titles
    ]

    required_experience = requirement_values(
        role_requirements.get("required_experience", [])
    )

    must_have = requirement_values(
        role_requirements.get("must_have", [])
    )

    required_criteria = []
    seen_criteria = set()

    for criterion in [
        *required_experience,
        *must_have
    ]:
        criterion_key = normalize(criterion)
        if criterion_key and criterion_key not in seen_criteria:
            seen_criteria.add(criterion_key)
            required_criteria.append(criterion)

    exclusions = requirement_values(
        role_requirements.get("exclusions", [])
    )

    project_types = requirement_values(
        role_requirements.get("project_types", [])
    )

    raw_location = str(
        role_requirements.get(
            "location",
            ""
        )
    )

    # Preserve city/region components before normalize() removes commas.
    location_parts = [
        normalize(part)
        for part in raw_location.split(",")
        if len(normalize(part)) > 2
    ]

    state_aliases = {
        "alabama": "al", "alaska": "ak", "arizona": "az",
        "arkansas": "ar", "california": "ca", "colorado": "co",
        "connecticut": "ct", "florida": "fl", "georgia": "ga",
        "illinois": "il", "massachusetts": "ma", "michigan": "mi",
        "new jersey": "nj", "new york": "ny", "north carolina": "nc",
        "ohio": "oh", "oregon": "or", "pennsylvania": "pa",
        "texas": "tx", "virginia": "va", "washington": "wa"
    }

    location_parts.extend(
        state_aliases[part]
        for part in list(location_parts)
        if part in state_aliases
    )

    valid_candidates = []

    for candidate in candidates:

        if not isinstance(candidate, dict):
            continue

        professional_identity = normalize(
            candidate.get(
                "professional_identity",
                ""
            )
        )

        candidate_location = normalize(
            candidate.get(
                "location",
                ""
            )
        )

        verified_facts = candidate.get(
            "verified_facts",
            []
        )

        if not isinstance(verified_facts, list):
            verified_facts = []

        verified_text_parts = []

        for fact in verified_facts:
            if isinstance(fact, dict):
                verified_text_parts.append(
                    str(fact.get("claim", ""))
                )
                verified_text_parts.append(
                    str(fact.get("evidence", ""))
                )

        verified_text = normalize(
            " ".join(verified_text_parts)
        )

        candidate_text = (
            professional_identity
            + " "
            + verified_text
        )

        if any(
            requirement_matches(exclusion, candidate_text)
            for exclusion in exclusions
            if str(exclusion).strip()
        ):
            continue

        role_score = 0

        if any(
            title in candidate_text
            for title in possible_role_titles
            if title
        ):
            role_score = 25
        elif "superintendent" in candidate_text:
            role_score = 18
        elif (
            "construction manager" in candidate_text
            or "field manager" in candidate_text
        ):
            role_score = 12

        matched_experience = [
            requirement
            for requirement in required_criteria
            if requirement_matches(
                requirement,
                verified_text
            )
        ]

        experience_score = 0

        if required_criteria:
            experience_score = round(
                35
                * len(matched_experience)
                / len(required_criteria)
            )

        matched_projects = [
            project
            for project in project_types
            if requirement_matches(
                project,
                verified_text
            )
        ]

        project_score = 0

        if project_types:
            project_score = round(
                20
                * len(matched_projects)
                / len(project_types)
            )

        location_score = 0

        if any(
            re.search(rf"\b{re.escape(part)}\b", candidate_location)
            or re.search(rf"\b{re.escape(part)}\b", verified_text)
            for part in location_parts
        ):
            location_score = 10

        source_urls = set()

        for fact in verified_facts:
            if isinstance(fact, dict):
                source_url = fact.get(
                    "source_url",
                    ""
                )

                if source_url:
                    source_urls.add(
                        str(source_url)
                    )

        evidence_score = min(
            10,
            len(source_urls) * 3
        )

        total_score = min(
            100,
            role_score
            + experience_score
            + project_score
            + location_score
            + evidence_score
        )

        candidate["match_score"] = total_score

        candidate["score_explanation"] = {
            "role_match": role_score,
            "required_experience": experience_score,
            "project_type": project_score,
            "location": location_score,
            "public_evidence": evidence_score
        }

        candidate["matched_experience"] = matched_experience
        candidate["matched_projects"] = matched_projects

        valid_candidates.append(candidate)

    return sorted(
        valid_candidates,
        key=lambda candidate: candidate.get(
            "match_score",
            0
        ),
        reverse=True
    )
