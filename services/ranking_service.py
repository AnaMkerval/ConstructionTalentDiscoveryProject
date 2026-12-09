"""Score and rank candidates against a role's requirements.

The match score has six parts (weights in ranking_config.WEIGHTS):

- Role match: the searched title, an alternative title or an adjacent title
  in the candidate's professional identity (or, for less, a past role).
- Required experience: years in relevant dated roles against the required
  range, plus each other required criterion found in the evidence.
  Screening requirements (checked on a call: diploma, lifting, teamwork, ...)
  score 1 when met, 0 when a source shows they're not, and 0.5 when unknown.
- Skills and certifications: technical skills and certifications, with
  preferred qualifications counting half.
- Project type: each project type found in the evidence; work in an adjacent
  project type (ranking_config.ADJACENT_SECTORS) gets partial credit.
- Location: by distance from the job (city table in places.py); out of state
  scores 0, and an inferred location gets partial credit.
- Public evidence: distinct sites with verified facts; company pages, news
  and licensing boards count for more than a profile.

A part that doesn't apply to the role (for example, no project types given)
is left out, and the total is rescaled so every search is scored out of 100.
"""

import re
from datetime import date
from functools import lru_cache
from typing import NamedTuple
from urllib.parse import urlsplit

from services import ranking_config as config
from services import places


STOP_WORDS = {
    "a", "an", "and", "or", "the", "with", "for", "in", "of", "on", "at",
    "as", "by", "to", "is", "are", "be", "has", "have", "must", "using",
    "experience", "experienced", "years", "year", "yrs", "yr", "plus",
    "minimum", "least", "including", "related", "strong", "ability",
    "knowledge", "proven", "work", "working", "relevant", "similar",
}

# Title words too general to show two titles are the same job.
GENERIC_TITLE_WORDS = {
    "construction", "senior", "sr", "junior", "jr", "assistant", "associate",
    "lead", "head", "chief", "general", "field", "site", "project", "manager",
    "management", "director", "specialist", "worker", "technician", "level",
    "mid", "entry", "foreman", "supervisor", "i", "ii", "iii", "iv",
}

CONFIDENCE_ORDER = {"high": 2, "medium": 1, "low": 0}

PRESENT_WORDS = {"present", "current", "currently", "now", "today", "ongoing"}

HEDGE_WORDS = (
    "infer", "likely", "probabl", "possibl", "presum", "assum", "unknown",
    "unverified", "not specified", "not stated", "unclear", "based on",
)

MONTHS = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}


# ----------------------------------------------------------------- text

def normalize(value) -> str:
    if value is None:
        return ""

    text = str(value).lower()
    text = re.sub(r"[^a-z0-9\s]", " ", text)
    text = re.sub(r"\s+", " ", text)

    return text.strip()


def stem(word: str) -> str:
    """A light stemmer, so "finisher", "finishers" and "finishing" match."""

    if word.endswith("s") and not word.endswith("ss") and len(word) > 3:
        word = word[:-1]

    for suffix in ("ation", "ating", "ment", "ing", "ate", "er", "ed"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 3:
            word = word[:-len(suffix)]
            break

    if word.endswith("e") and len(word) > 3:
        word = word[:-1]

    return word


@lru_cache(maxsize=4096)
def stems(text: str, ignore: frozenset = frozenset()) -> frozenset:
    """Stems of the meaningful words in text."""

    return frozenset(
        stem(word)
        for word in normalize(text).split()
        if word not in STOP_WORDS
        and word not in ignore
        and len(word) > 1
        and not word.isdigit()
    )


def has_phrase(text: str, phrase: str) -> bool:
    """Whole-word phrase search; both arguments already normalized."""

    return bool(phrase) and f" {phrase} " in f" {text} "


SYNONYM_GROUPS = {
    name: [normalize(term) for term in terms]
    for name, terms in config.SYNONYM_GROUPS.items()
}


def requirement_matches(requirement: str, candidate_text: str) -> bool:
    """Whether candidate_text shows a requirement.

    True when the whole phrase appears; when every synonym group the
    requirement mentions (a sector or skill) also appears in the text; or
    when at least 75% of the requirement's meaningful words appear.
    """

    requirement = normalize(requirement)
    candidate_text = normalize(candidate_text)

    if not requirement or not candidate_text:
        return False

    if has_phrase(candidate_text, requirement):
        return True

    groups = [
        terms
        for terms in SYNONYM_GROUPS.values()
        if any(has_phrase(requirement, term) for term in terms)
    ]

    if groups and all(
        any(has_phrase(candidate_text, term) for term in terms)
        for terms in groups
    ):
        return True

    wanted = stems(requirement)

    if not wanted:
        return False

    return len(wanted & stems(candidate_text)) / len(wanted) >= 0.75


def title_matches(title: str, text: str) -> bool:
    """Whether a job title appears in text, allowing word-form changes."""

    title = normalize(title)
    text = normalize(text)

    if not title or not text:
        return False

    if has_phrase(text, title):
        return True

    wanted = stems(title)

    return bool(wanted) and wanted <= stems(text)


def criterion_key(text: str) -> frozenset:
    """Loose key so "4 to 15 years of X" and "4-15 years X" count once."""

    return stems(text)


def is_duplicate(key: frozenset, seen: list[frozenset]) -> bool:
    for other in seen:
        if key == other:
            return True
        smaller, larger = sorted((key, other), key=len)
        if len(smaller) >= 2 and smaller <= larger:
            return True
    return False


def requirement_values(value) -> list[str]:
    """Flatten string and structured requirement values."""

    if isinstance(value, str):
        return [value] if value.strip() else []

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


# ----------------------------------------------------------------- years

YEARS_WORD = r"(?:years?|yrs?)"
YEAR_PATTERNS = [
    (re.compile(rf"(\d{{1,2}})\s*(?:-|–|—|to)\s*(\d{{1,2}})\s*\+?\s*{YEARS_WORD}"), "range"),
    (re.compile(rf"(\d{{1,2}})\s*\+\s*{YEARS_WORD}"), "min"),
    (re.compile(rf"(?:at least|minimum(?: of)?|min\.?|over|more than)\s*(\d{{1,2}})\s*{YEARS_WORD}"), "min"),
    (re.compile(rf"(?:up to|less than|under|no more than|max(?:imum)?(?: of)?)\s*(\d{{1,2}})\s*{YEARS_WORD}"), "max"),
    (re.compile(rf"(\d{{1,2}})\s*{YEARS_WORD}"), "min"),
]


NUMBER_WORDS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11,
    "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15,
    "sixteen": 16, "seventeen": 17, "eighteen": 18, "nineteen": 19,
    "twenty": 20, "twenty five": 25, "thirty": 30,
}
NUMBER_WORD_PATTERN = re.compile(
    r"\b(" + "|".join(sorted((word.replace(" ", "[ -]") for word in NUMBER_WORDS), key=len, reverse=True)) + r")\b"
)


def years_in_digits(text: str) -> str:
    """Rewrite spelled-out years as digits, so YEAR_PATTERNS can read them:
    "one year" -> "1 year", "two (2) years" -> "2 years", "a year" -> "1 year",
    "five-year" -> "5 year"."""

    text = NUMBER_WORD_PATTERN.sub(
        lambda match: str(NUMBER_WORDS[match.group(1).replace("-", " ")]), text
    )
    # "2 (2) years" -> "2 years"
    text = re.sub(r"(\d{1,2})\s*\(\s*\1\s*\)", r"\1", text)
    # "a year", "an year" -> "1 year"
    text = re.sub(rf"\ban?\s+{YEARS_WORD}", "1 year", text)
    # "5-year" -> "5 year"
    text = re.sub(rf"(\d{{1,2}})\s*-\s*(?={YEARS_WORD})", r"\1 ", text)
    return text


def years_required(text: str) -> tuple[int, int | None] | None:
    """The years range a requirement asks for, e.g. "4-15 years" -> (4, 15),
    "One year of experience" -> (1, None)."""

    text = years_in_digits(str(text).lower())

    for pattern, kind in YEAR_PATTERNS:
        match = pattern.search(text)
        if not match:
            continue
        if kind == "range":
            low, high = sorted((int(match.group(1)), int(match.group(2))))
            return low, high
        if kind == "max":
            return 0, int(match.group(1))
        return int(match.group(1)), None

    return None


def seniority_years(seniority: str) -> tuple[int, int | None] | None:
    words = normalize(seniority).split()
    for word in words:
        if word in config.SENIORITY_YEARS:
            return config.SENIORITY_YEARS[word]
    return None


DATE_TEXT = (
    r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?\s+"
    r"|\d{1,2}/)?(?:19|20)\d{2}"
)
DATE_RANGE = re.compile(
    rf"({DATE_TEXT})\s*(?:-|–|—|to|until|through)\s*"
    rf"({DATE_TEXT}|present|current|currently|now|today)",
    re.IGNORECASE
)
STATED_YEARS = re.compile(
    r"(?:over |more than )?(\d{1,2})\+?\s*(?:years?|yrs?)(?: of)?\s+"
    r"(?:[a-z]+\s+){0,4}?experience",
    re.IGNORECASE
)


def month_index(text, today: date) -> int | None:
    """Months since year 0 for "Jan 2009", "01/2009", "2009" or "Present"."""

    text = str(text or "").strip().lower()

    if not text:
        return None

    if text in PRESENT_WORDS:
        return today.year * 12 + today.month - 1

    iso = re.fullmatch(r"((?:19|20)\d{2})-(\d{1,2})(?:-\d{1,2})?", text)
    if iso:
        return int(iso.group(1)) * 12 + min(12, max(1, int(iso.group(2)))) - 1

    match = re.search(
        r"(?:([a-z]{3})[a-z]*\.?\s+|(\d{1,2})/)?((?:19|20)\d{2})", text
    )
    if not match:
        return None

    year = int(match.group(3))
    month = 1
    if match.group(1) in MONTHS:
        month = MONTHS[match.group(1)]
    elif match.group(2):
        month = min(12, max(1, int(match.group(2))))

    return year * 12 + month - 1


def total_years(intervals: list[tuple[int, int]]) -> float:
    """Years covered by month intervals, counting overlaps once."""

    months = 0
    current_start = current_end = None

    for start, end in sorted(intervals):
        if current_end is None or start > current_end:
            if current_end is not None:
                months += current_end - current_start
            current_start, current_end = start, end
        else:
            current_end = max(current_end, end)

    if current_end is not None:
        months += current_end - current_start

    return round(months / 12, 1)


def interval(start, end, today: date) -> tuple[int, int] | None:
    now = today.year * 12 + today.month - 1
    start = month_index(start, today)
    end = month_index(end, today) if str(end or "").strip() else None

    if start is None or end is None:
        return None

    end = min(end, now)
    if end <= start:
        return None

    return start, end


def experience_roles(candidate: dict) -> list[dict]:
    roles = candidate.get("experience", [])
    if not isinstance(roles, list):
        return []
    return [role for role in roles if isinstance(role, dict)]


def candidate_years(
    candidate: dict,
    is_relevant_title,
    today: date
) -> tuple[float | None, str]:
    """Years of relevant experience, and where the number came from."""

    intervals = [
        span
        for role in experience_roles(candidate)
        if is_relevant_title(role.get("title", ""))
        for span in [interval(role.get("start"), role.get("end"), today)]
        if span
    ]

    if intervals:
        return total_years(intervals), "dated relevant roles"

    fact_text = " ".join(
        f"{fact.get('claim', '')} {fact.get('evidence', '')}"
        for fact in candidate.get("verified_facts", []) or []
        if isinstance(fact, dict)
    )

    intervals = [
        span
        for start, end in DATE_RANGE.findall(fact_text)
        for span in [interval(start, end, today)]
        if span
    ]

    if intervals:
        return total_years(intervals), "dates in the evidence"

    stated = [int(years) for years in STATED_YEARS.findall(fact_text)]

    if stated:
        return float(max(stated)), "years stated in the evidence"

    return None, ""


def years_credit(years: float | None, low: int, high: int | None) -> float:
    if years is None:
        return 0.0
    if low and years < low:
        return max(0.0, years / low)
    if high is not None and years > high:
        return config.OVER_MAX_YEARS_CREDIT
    return 1.0


def describe_range(low: int, high: int | None) -> str:
    if high is None:
        return f"{low}+ years"
    if low == 0:
        return f"up to {high} years"
    return f"{low}–{high} years"


# -------------------------------------------------------------- location

def strip_hedges(location: str) -> str:
    return re.sub(r"\([^)]*\)", " ", str(location or ""))


def state_of(part: str, allow_code: bool) -> str | None:
    if part in config.STATES:
        return config.STATES[part]
    if allow_code and part in config.STATE_CODES:
        return part
    for name, code in config.STATES.items():
        if part.startswith(name + " "):
            return code
    words = part.split()
    if allow_code and words and words[0] in config.STATE_CODES:
        # "CA 92101"
        return words[0]
    return None


def parse_place(raw: str) -> tuple[str, str | None]:
    """(city, state code) from "San Diego, California" or "San Diego, CA"."""

    parts = [
        normalize(part)
        for part in strip_hedges(raw).split(",")
        if normalize(part)
    ]
    parts = [
        part for part in parts
        if part not in {"usa", "us", "united states", "united states of america"}
    ]

    city = ""
    state = None

    for index, part in enumerate(parts):
        # Two-letter codes are words too ("or", "in"), so only read one
        # after a comma, or when it's the whole location ("TX").
        found = state_of(part, allow_code=index > 0 or len(parts) == 1)
        if found and not state:
            state = found
        elif not city and not found:
            city = part

    if not state:
        text = " ".join(parts)
        for name, code in config.STATES.items():
            if has_phrase(text, name):
                state = code
                break

    return city, state


def distance_credit(miles: float) -> float:
    for limit, credit in config.DISTANCE_BANDS:
        if miles <= limit:
            return credit
    return config.FAR_IN_STATE_CREDIT


def location_credit(place, city, state, search_city, search_state, job_place):
    """(credit, detail) for a candidate's location against the job's.

    Out of state is always 0. When both cities are in the places table the
    credit comes from the distance between them; otherwise it falls back to
    matching the city and state names.
    """

    found = places.find_city(city, state, prefer_state=search_state) if city else None
    state = state or (found[1] if found else None)

    if search_state and state and state != search_state:
        return 0.0, "Out of state"

    if found and job_place:
        miles = places.miles_between(found[2], job_place[2])
        where = found[0].title()
        if found[0] == job_place[0]:
            return 1.0, f"Same city ({where})"
        return distance_credit(miles), f"{where}: about {miles:.0f} miles from the job"

    if search_city and has_phrase(place, search_city):
        return 1.0, "Same city"
    if search_state and state == search_state:
        if not search_city:
            return 1.0, "Same state"
        return config.SAME_STATE_CREDIT, "Same state, distance unknown"
    return 0.0, "Outside the search area"


def unrecognized_city(raw: str) -> str | None:
    """The city part of a typed search location when it can't be found in
    the city table (places.CITY_COORDINATES), else None. Checked before a
    search runs, so the recruiter re-enters it instead of every candidate
    scoring "distance unknown". A small misspelling of a listed city ("Los
    Angles") is found, and corrected_location fixes it; a state alone
    ("Texas"), a region ("Inland Empire") or a blank location passes."""

    city, state = parse_place(raw)
    if not city or places.find_city(city, state):
        return None
    return city


def corrected_location(raw: str) -> str:
    """The search location with a misspelled city fixed ("Los Angles, CA" ->
    "Los Angeles, CA"), so searches and scoring use the real name. Anything
    the city table can't confirm is returned unchanged."""

    raw = str(raw or "").strip()
    city, state = parse_place(raw)
    if not city:
        return raw

    found = places.find_city(city, state)
    if not found or found[0] == city or has_phrase(city, found[0]):
        return raw

    return f"{found[0].title()}, {found[1].upper()}"


def location_is_verified(candidate: dict) -> bool:
    flag = candidate.get("location_verified")
    if isinstance(flag, bool) and not flag:
        return False

    text = str(candidate.get("location") or "").lower()
    return not any(word in text for word in HEDGE_WORDS)


# -------------------------------------------------------------- evidence

def site_of(url: str) -> str:
    host = urlsplit(str(url).strip()).netloc.lower().split(":")[0]
    labels = [label for label in host.split(".") if label]
    while labels and labels[0] in {"www", "m"}:
        labels = labels[1:]
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in {"co", "com", "org", "gov", "net"}:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def source_weight(site: str) -> float:
    if site in config.PROFILE_DOMAINS:
        return config.PROFILE_SOURCE_WEIGHT
    if site.endswith(".gov") or ".gov." in site or site.endswith(".us"):
        return config.OFFICIAL_SOURCE_WEIGHT
    return config.INDEPENDENT_SOURCE_WEIGHT


# --------------------------------------------------------------- ranking

class RankingResult(NamedTuple):
    candidates: list[dict]
    # [{"name", "professional_identity", "reason"}] for candidates hidden
    # because their title matched an exclusion.
    excluded: list[dict]


def part(key: str, credit: float | None, detail: str) -> dict:
    """One part of the score explanation. credit None means not applicable."""

    weight = config.WEIGHTS[key]
    applicable = credit is not None
    return {
        "label": config.LABELS[key],
        "points": round(weight * credit, 1) if applicable else None,
        "max": weight,
        "applicable": applicable,
        "detail": detail,
    }


def checklist_credit(items, verified_text, inference_text):
    """Credit for a weighted list of requirements, and which were found."""

    total = earned = 0.0
    found, partly = [], []

    for text, weight in items:
        total += weight
        if requirement_matches(text, verified_text):
            earned += weight
            found.append(text)
        elif requirement_matches(text, inference_text):
            earned += weight * config.INFERENCE_CREDIT
            partly.append(text)

    return (earned / total if total else 0.0), found, partly


def sectors_in(text: str) -> list[str]:
    """Market sectors (ranking_config.SECTOR_SYNONYMS) a phrase mentions."""

    text = normalize(text)
    return [
        name for name in config.SECTOR_SYNONYMS
        if any(has_phrase(text, term) for term in SYNONYM_GROUPS[name])
    ]


def adjacent_work(project_type: str, role_adjacent: list[str], candidate_text: str) -> str | None:
    """An adjacent project type found in candidate_text, or None.

    Adjacent means a sector next to the project type's sector in
    ranking_config.ADJACENT_SECTORS, or one of the role's own
    adjacent_project_types.
    """

    text = normalize(candidate_text)
    if not text:
        return None

    for sector in sectors_in(project_type):
        for neighbour in config.ADJACENT_SECTORS.get(sector, []):
            if any(has_phrase(text, term) for term in SYNONYM_GROUPS[neighbour]):
                return neighbour

    for adjacent in role_adjacent:
        if requirement_matches(adjacent, text):
            return adjacent

    return None


def project_type_credit(project_types, role_adjacent, verified_text, inference_text):
    """Like checklist_credit, plus partial credit for adjacent project types.

    Returns (credit, found, inferred, adjacent), where adjacent lists
    (wanted project type, adjacent work found) pairs.
    """

    earned = 0.0
    found, partly, adjacent = [], [], []

    for text in project_types:
        if requirement_matches(text, verified_text):
            earned += 1.0
            found.append(text)
        elif requirement_matches(text, inference_text):
            earned += config.INFERENCE_CREDIT
            partly.append(text)
        elif work := adjacent_work(text, role_adjacent, verified_text):
            earned += config.ADJACENT_PROJECT_CREDIT
            adjacent.append((text, work))
        elif work := adjacent_work(text, role_adjacent, inference_text):
            earned += config.ADJACENT_PROJECT_CREDIT * config.INFERENCE_CREDIT
            adjacent.append((text, f"{work} (inferred)"))

    return (earned / len(project_types) if project_types else 0.0), found, partly, adjacent


SCREENING_TERMS = [normalize(term) for term in config.SCREENING_TERMS]


def is_screening(text: str) -> bool:
    """Whether a requirement is something checked on a call, not in a profile."""

    text = normalize(text)
    return any(has_phrase(text, term) for term in SCREENING_TERMS)


def screening_credit(items, verified_text, unmet):
    """Grade screening requirements: met 1, not met 0, unknown in between.

    items is a list of (text, weight); unmet is the candidate's
    requirements_not_met. Returns (credits as (credit, weight) pairs, met,
    unknown, not_met).
    """

    unmet_requirements = [
        str(item.get("requirement", ""))
        for item in unmet
        if isinstance(item, dict) and str(item.get("requirement", "")).strip()
    ]
    credits, met, unknown, not_met = [], [], [], []

    for text, weight in items:
        if any(
            requirement_matches(text, other) or requirement_matches(other, text)
            for other in unmet_requirements
        ):
            credits.append((0.0, weight))
            not_met.append(text)
        elif requirement_matches(text, verified_text):
            credits.append((1.0, weight))
            met.append(text)
        else:
            credits.append((config.SCREENING_UNKNOWN_CREDIT, weight))
            unknown.append(text)

    return credits, met, unknown, not_met


def screening_detail(met, unknown, not_met) -> str:
    parts = []
    if met:
        parts.append("Screening met: " + "; ".join(met))
    if unknown:
        parts.append("Screening to ask on the call (half credit): " + "; ".join(unknown))
    if not_met:
        parts.append("Screening not met: " + "; ".join(not_met))
    return ". ".join(parts)


def checklist_detail(found, partly, count) -> str:
    detail = f"{len(found)} of {count} found in verified facts"
    if found:
        detail += ": " + "; ".join(found)
    if partly:
        detail += f". Inferred only (half credit): {'; '.join(partly)}"
    return detail


def score_and_rank(
    candidates: list[dict],
    role_requirements: dict,
    today: date | None = None
) -> RankingResult:

    today = today or date.today()

    if not isinstance(candidates, list):
        return RankingResult([], [])

    if not isinstance(role_requirements, dict):
        role_requirements = {}

    # ---- the role

    role_family = str(role_requirements.get("role_family") or "").strip()
    titles = []
    if role_family:
        titles.append(("role_family", role_family))
    titles += [
        ("alternative", title)
        for title in requirement_values(role_requirements.get("alternative_titles", []))
    ]
    titles += [
        ("adjacent", title)
        for title in requirement_values(role_requirements.get("adjacent_titles", []))
    ]
    titles = [(kind, title) for kind, title in titles if normalize(title)]

    role_title_words = frozenset().union(*(
        stems(title, frozenset(GENERIC_TITLE_WORDS))
        for _, title in titles
    )) if titles else frozenset()

    def is_relevant_title(title) -> bool:
        if not titles:
            return True
        if any(title_matches(role_title, title) for _, role_title in titles):
            return True
        return bool(stems(title, frozenset(GENERIC_TITLE_WORDS)) & role_title_words)

    # Required criteria: a years range, plus every other criterion once.
    # Screening requirements (checked on a call) are kept apart and graded
    # met / not met / unknown; preferred ones count half.
    years_range = None
    criteria = []
    criteria_keys = []
    screening = []

    for text in requirement_values(role_requirements.get("screening", [])):
        key = criterion_key(text)
        if key and not is_duplicate(key, criteria_keys):
            criteria_keys.append(key)
            screening.append((text, 1.0))

    for text in [
        *requirement_values(role_requirements.get("must_have", [])),
        *requirement_values(role_requirements.get("required_experience", [])),
    ]:
        found_range = years_required(text)
        if found_range:
            years_range = years_range or found_range
            continue
        key = criterion_key(text)
        if key and not is_duplicate(key, criteria_keys):
            criteria_keys.append(key)
            if is_screening(text):
                screening.append((text, 1.0))
            else:
                criteria.append(text)

    if years_range is None:
        # Seniority alone only sets a minimum. A maximum counts against a
        # candidate only when the job posting states one ("2-5 years").
        default = seniority_years(str(role_requirements.get("seniority") or ""))
        if default and default[0] > 0:
            years_range = (default[0], None)

    skills = []
    for field, weight in [
        ("technical_skills", 1.0),
        ("certifications", 1.0),
        ("preferred", 0.5),
        ("preferred_experience", 0.5),
    ]:
        for text in requirement_values(role_requirements.get(field, [])):
            key = criterion_key(text)
            if not key or years_required(text) or is_duplicate(key, criteria_keys):
                continue
            criteria_keys.append(key)
            if is_screening(text):
                screening.append((text, weight))
            else:
                skills.append((text, weight))

    project_types = []
    project_keys = []
    for text in requirement_values(role_requirements.get("project_types", [])):
        key = criterion_key(text)
        if key and not is_duplicate(key, project_keys):
            project_keys.append(key)
            project_types.append(text)

    adjacent_project_types = [
        text for text in requirement_values(role_requirements.get("adjacent_project_types", []))
        if normalize(text)
    ]

    exclusions = [
        text for text in requirement_values(role_requirements.get("exclusions", []))
        if normalize(text)
    ]

    search_city, search_state = parse_place(role_requirements.get("location", ""))
    job_place = places.find_city(search_city, search_state) if search_city else None
    if job_place and not search_state:
        search_state = job_place[1]

    # ---- each candidate

    ranked = []
    excluded = []

    for order, candidate in enumerate(candidates):

        if not isinstance(candidate, dict):
            continue

        identity = str(candidate.get("professional_identity") or "")
        roles = experience_roles(candidate)
        past_titles = " | ".join(str(role.get("title", "")) for role in roles)

        current_titles = [
            str(role.get("title", ""))
            for role in roles
            if not str(role.get("end") or "").strip()
            or str(role.get("end")).strip().lower() in PRESENT_WORDS
        ][:1]

        verified_facts = [
            fact for fact in candidate.get("verified_facts", []) or []
            if isinstance(fact, dict)
        ]
        inferences = [
            item for item in candidate.get("reasonable_inferences", []) or []
            if isinstance(item, dict)
        ]

        verified_text = " ".join([
            identity,
            past_titles,
            " ".join(str(role.get("employer", "")) for role in roles),
            *(f"{fact.get('claim', '')} {fact.get('evidence', '')}" for fact in verified_facts),
        ])
        inference_text = " ".join(
            f"{item.get('claim', '')} {item.get('reasoning', '')}"
            for item in inferences
        )

        # Exclusions apply to the person's title, not to everything their
        # evidence mentions, and never to someone holding the searched title.
        holds_title = any(
            kind != "adjacent" and title_matches(title, identity)
            for kind, title in titles
        )
        excluded_by = next(
            (
                exclusion for exclusion in exclusions
                if title_matches(exclusion, " ".join([identity, *current_titles]))
            ),
            None
        )
        if excluded_by and not holds_title:
            excluded.append({
                "name": candidate.get("name", ""),
                "professional_identity": identity,
                "reason": f'Title matches the exclusion "{excluded_by}"',
            })
            continue

        parts = {}

        # Role match.
        if titles:
            best, best_detail = 0.0, "No searched, alternative or adjacent title found"
            kind_names = {
                "role_family": "searched title",
                "alternative": "alternative title",
                "adjacent": "adjacent title",
            }
            for kind, title in titles:
                credit = config.TITLE_CREDIT[kind]
                if title_matches(title, identity):
                    found = (credit, f'Current {kind_names[kind]}: "{title}"')
                elif title_matches(title, past_titles):
                    found = (
                        credit * config.PAST_TITLE_CREDIT,
                        f'{kind_names[kind].capitalize()} in a past role: "{title}"'
                    )
                else:
                    continue
                if found[0] > best:
                    best, best_detail = found
            parts["role_match"] = part("role_match", best, best_detail)
        else:
            parts["role_match"] = part("role_match", None, "Not applicable: no title in the role")

        # Required experience.
        candidate["experience_years"] = None
        matched_experience = []

        if years_range or criteria or screening:
            credits = []
            details = []

            if years_range:
                years, how = candidate_years(candidate, is_relevant_title, today)
                candidate["experience_years"] = years
                credits.append((years_credit(years, *years_range), 1.0))
                wanted = describe_range(*years_range)
                if years is None:
                    details.append(f"Needs {wanted}; no dated experience found")
                else:
                    details.append(f"About {years:g} years from {how} (needs {wanted})")

            if criteria:
                credit, found, partly = checklist_credit(
                    [(text, 1.0) for text in criteria], verified_text, inference_text
                )
                matched_experience = found
                credits.extend([(1.0, 1.0)] * len(found))
                credits.extend([(config.INFERENCE_CREDIT, 1.0)] * len(partly))
                credits.extend([(0.0, 1.0)] * (len(criteria) - len(found) - len(partly)))
                details.append(checklist_detail(found, partly, len(criteria)))

            if screening:
                screen_credits, met, unknown, not_met = screening_credit(
                    screening, verified_text, candidate.get("requirements_not_met") or []
                )
                credits.extend(screen_credits)
                matched_experience = matched_experience + met
                details.append(screening_detail(met, unknown, not_met))

            parts["required_experience"] = part(
                "required_experience",
                sum(credit * weight for credit, weight in credits)
                / sum(weight for _, weight in credits),
                ". ".join(details)
            )
        else:
            parts["required_experience"] = part(
                "required_experience", None, "Not applicable: no required experience in the role"
            )

        # Skills and certifications.
        matched_skills = []
        if skills:
            credit, matched_skills, partly = checklist_credit(skills, verified_text, inference_text)
            parts["skills"] = part(
                "skills", credit, checklist_detail(matched_skills, partly, len(skills))
            )
        else:
            parts["skills"] = part("skills", None, "Not applicable: no skills or certifications in the role")

        # Project type.
        matched_projects = []
        if project_types:
            credit, matched_projects, partly, adjacent = project_type_credit(
                project_types, adjacent_project_types, verified_text, inference_text
            )
            detail = checklist_detail(matched_projects, partly, len(project_types))
            if adjacent:
                detail += ". Adjacent work (partial credit): " + "; ".join(
                    f"{work} for {wanted}" for wanted, work in adjacent
                )
            parts["project_type"] = part("project_type", credit, detail)
        else:
            parts["project_type"] = part("project_type", None, "Not applicable: no project types in the role")

        # Location: the candidate's own location only, not places their
        # projects were in.
        if search_city or search_state:
            raw_location = str(candidate.get("location") or "")
            city, state = parse_place(raw_location)
            place = normalize(strip_hedges(raw_location))

            if not place:
                credit, detail = 0.0, "Location unknown"
            else:
                credit, detail = location_credit(
                    place, city, state, search_city, search_state, job_place
                )

            if credit and not location_is_verified(candidate):
                credit *= config.UNVERIFIED_LOCATION_CREDIT
                detail += " (inferred, not verified: partial credit)"

            parts["location"] = part("location", credit, detail)
        else:
            parts["location"] = part("location", None, "Not applicable: no location in the search")

        # Public evidence.
        sites = sorted({
            site_of(fact.get("source_url", ""))
            for fact in verified_facts
            if site_of(fact.get("source_url", ""))
        })
        weight = sum(source_weight(site) for site in sites)
        parts["public_evidence"] = part(
            "public_evidence",
            1 - config.EVIDENCE_DECAY ** weight,
            (
                f"Verified facts from {len(sites)} site{'s' if len(sites) != 1 else ''}: "
                + ", ".join(sites)
            ) if sites else "No verified sources"
        )

        applicable = [value for value in parts.values() if value["applicable"]]
        possible = sum(value["max"] for value in applicable)
        earned = sum(value["points"] for value in applicable)

        candidate["match_score"] = round(100 * earned / possible) if possible else 0
        candidate["score_explanation"] = parts
        candidate["matched_experience"] = matched_experience
        candidate["matched_projects"] = matched_projects
        candidate["matched_skills"] = matched_skills

        confidence = CONFIDENCE_ORDER.get(str(candidate.get("confidence") or "").lower().strip(), -1)
        ranked.append(((-candidate["match_score"], -len(verified_facts), -confidence, order), candidate))

    ranked.sort(key=lambda pair: pair[0])

    return RankingResult([candidate for _, candidate in ranked], excluded)


def rank_candidates(
    candidates: list[dict],
    role_requirements: dict,
    today: date | None = None
) -> list[dict]:
    """Ranked candidates, best first. See score_and_rank for exclusions."""

    return score_and_rank(candidates, role_requirements, today).candidates
