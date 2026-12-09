"""Settings for ranking_service: weights, synonyms, states and source types.

Edit this file to tune ranking without touching the scoring code.
"""


# Points for each part of the match score. Parts that don't apply to a role
# (for example, no project types given) are left out and the total is
# rescaled, so every search is scored out of 100.
WEIGHTS = {
    "role_match": 25,
    "required_experience": 30,
    "skills": 10,
    "project_type": 15,
    "location": 10,
    "public_evidence": 10,
}

LABELS = {
    "role_match": "Role match",
    "required_experience": "Required experience",
    "skills": "Skills and certifications",
    "project_type": "Project type",
    "location": "Location",
    "public_evidence": "Public evidence",
}


# Synonym groups. When a requirement mentions any phrase in a group, a
# candidate matches it by mentioning any phrase in the same group. Covers
# common construction market sectors (DESIGN.md 7.1 item 5) and skills.
# Bright Sky hasn't yet confirmed its sectors (DESIGN.md 12, question 1).
SECTOR_SYNONYMS = {
    "healthcare": [
        "healthcare", "health care", "hospital", "hospitals", "medical center",
        "medical office", "clinic", "surgical", "acute care",
    ],
    "commercial": [
        "commercial", "office building", "office buildings", "corporate office",
        "tenant improvement", "tenant improvements",
    ],
    "retail": ["retail", "shopping center", "grocery", "restaurant"],
    "hospitality": ["hospitality", "hotel", "hotels", "resort", "casino"],
    "multifamily": [
        "multifamily", "multi family", "apartment", "apartments",
        "condominium", "condo", "mixed use",
    ],
    "residential": [
        "residential", "single family", "homebuilding", "custom homes",
        "home builder", "homebuilder",
    ],
    "education": [
        "education", "k 12", "school", "schools", "university", "college",
        "campus", "higher education",
    ],
    "industrial": [
        "industrial", "manufacturing", "factory", "warehouse",
        "distribution center", "logistics",
    ],
    "mission critical": [
        "mission critical", "data center", "data centers", "critical facilities",
    ],
    "life sciences": [
        "life sciences", "laboratory", "laboratories", "lab", "pharmaceutical",
        "biotech", "cleanroom",
    ],
    "infrastructure": [
        "infrastructure", "heavy civil", "civil", "highway", "highways",
        "bridge", "bridges", "roadway", "transportation", "transit", "rail",
    ],
    "wet utilities": [
        "wet utilities", "water", "wastewater", "sewer", "storm drain",
        "pipeline", "underground utilities", "water treatment",
    ],
    "energy": [
        "energy", "power", "solar", "wind", "renewable", "renewables",
        "substation", "utility scale", "battery storage",
    ],
    "oil and gas": ["oil and gas", "refinery", "petrochemical", "midstream"],
    "government": [
        "government", "federal", "military", "municipal", "public works",
        "courthouse", "corrections",
    ],
    "aviation": ["aviation", "airport", "airports", "hangar", "terminal"],
    "sports and entertainment": [
        "sports", "stadium", "arena", "entertainment", "theater",
    ],
    "parking": ["parking structure", "parking garage", "parking structures"],
    "interiors": ["interiors", "interior build out", "fit out", "buildout"],
    "senior living": [
        "senior living", "assisted living", "skilled nursing", "memory care",
        "continuing care", "independent living",
    ],
}

# Market sectors close enough that experience in one carries over to the
# other: similar systems, owners, codes or pace. A candidate who hasn't done
# the searched project type but has done an adjacent one gets
# ADJACENT_PROJECT_CREDIT. Keys and values are SECTOR_SYNONYMS names.
ADJACENT_SECTORS = {
    "healthcare": ["life sciences", "senior living", "mission critical", "education"],
    "life sciences": ["healthcare", "mission critical", "industrial"],
    "mission critical": ["industrial", "life sciences", "healthcare", "energy"],
    "industrial": ["mission critical", "commercial", "energy"],
    "commercial": ["retail", "hospitality", "interiors", "multifamily", "parking"],
    "retail": ["commercial", "interiors", "hospitality"],
    "hospitality": ["multifamily", "commercial", "retail", "senior living"],
    "multifamily": ["residential", "hospitality", "senior living", "commercial"],
    "residential": ["multifamily"],
    "senior living": ["healthcare", "multifamily", "hospitality"],
    "education": ["government", "healthcare", "commercial"],
    "government": ["education", "aviation", "infrastructure"],
    "infrastructure": ["wet utilities", "aviation", "energy", "government"],
    "wet utilities": ["infrastructure", "energy"],
    "energy": ["oil and gas", "infrastructure", "industrial"],
    "oil and gas": ["energy", "industrial"],
    "aviation": ["infrastructure", "government"],
    "sports and entertainment": ["hospitality", "commercial"],
    "parking": ["commercial", "multifamily"],
    "interiors": ["commercial", "retail"],
}

SKILL_SYNONYMS = {
    "subcontractor coordination": [
        "subcontractor", "subcontractors", "trade contractor",
        "trade contractors", "trade partners", "contractor coordination",
    ],
    "blueprints": [
        "blueprint", "blueprints", "construction drawings",
        "construction documents", "plans and specifications", "specifications",
        "shop drawings",
    ],
    "concrete finishing": [
        "concrete finishing", "concrete finisher", "cement mason",
        "cement finisher", "flatwork", "finishing concrete", "troweling",
    ],
    "concrete placement": [
        "concrete placement", "placing concrete", "concrete pour",
        "concrete pours", "pouring concrete", "concrete laying",
        "laying concrete",
    ],
    "scheduling": [
        "scheduling", "schedule", "primavera", "p6", "microsoft project",
        "ms project", "look ahead",
    ],
    "safety": [
        "safety", "osha", "osha 30", "osha 10", "jobsite safety",
        "site safety",
    ],
    "estimating": ["estimating", "estimate", "estimates", "takeoff", "takeoffs"],
    "budget": ["budget", "budgets", "cost control", "cost management"],
    "procore": ["procore"],
    "bim": ["bim", "revit", "navisworks"],
}

# Every group is tried for every requirement.
SYNONYM_GROUPS = {**SECTOR_SYNONYMS, **SKILL_SYNONYMS}


# Years of experience to expect for a seniority, used only when the role
# description gives no explicit years. Only the minimum is used: a maximum
# counts only when the job posting states one.
SENIORITY_YEARS = {
    "entry": (0, 3),
    "junior": (0, 3),
    "apprentice": (0, 4),
    "mid": (3, 10),
    "intermediate": (3, 10),
    "senior": (8, None),
    "lead": (8, None),
    "principal": (12, None),
    "executive": (15, None),
}


STATES = {
    "alabama": "al", "alaska": "ak", "arizona": "az", "arkansas": "ar",
    "california": "ca", "colorado": "co", "connecticut": "ct",
    "delaware": "de", "district of columbia": "dc", "florida": "fl",
    "georgia": "ga", "hawaii": "hi", "idaho": "id", "illinois": "il",
    "indiana": "in", "iowa": "ia", "kansas": "ks", "kentucky": "ky",
    "louisiana": "la", "maine": "me", "maryland": "md",
    "massachusetts": "ma", "michigan": "mi", "minnesota": "mn",
    "mississippi": "ms", "missouri": "mo", "montana": "mt", "nebraska": "ne",
    "nevada": "nv", "new hampshire": "nh", "new jersey": "nj",
    "new mexico": "nm", "new york": "ny", "north carolina": "nc",
    "north dakota": "nd", "ohio": "oh", "oklahoma": "ok", "oregon": "or",
    "pennsylvania": "pa", "rhode island": "ri", "south carolina": "sc",
    "south dakota": "sd", "tennessee": "tn", "texas": "tx", "utah": "ut",
    "vermont": "vt", "virginia": "va", "washington": "wa",
    "west virginia": "wv", "wisconsin": "wi", "wyoming": "wy",
}

STATE_CODES = set(STATES.values())


# Profile and people-directory sites. One of these counts as a single source
# about the person. Pages on other sites (company project pages, news, press
# releases) are independent evidence and count for more.
PROFILE_DOMAINS = {
    "linkedin.com", "zoominfo.com", "rocketreach.co", "signalhire.com",
    "contactout.com", "theorg.com", "apollo.io", "crunchbase.com",
    "facebook.com", "instagram.com", "x.com", "twitter.com", "indeed.com",
    "glassdoor.com", "ziprecruiter.com", "lusha.com", "peoplefinders.com",
}

PROFILE_SOURCE_WEIGHT = 1.0
INDEPENDENT_SOURCE_WEIGHT = 1.5
# Government sites, such as state licensing boards.
OFFICIAL_SOURCE_WEIGHT = 2.0

# Evidence part = 1 - EVIDENCE_DECAY ** (sum of source weights). One profile
# gives 40%, a profile plus a company page about 72%, three good sources ~90%.
EVIDENCE_DECAY = 0.6


# Credit for a requirement found only in reasonable_inferences.
INFERENCE_CREDIT = 0.5

# Screening requirements: things a public profile rarely shows and a
# recruiter confirms on a call (diploma, lifting, teamwork, background
# check, ...). Graded met / not met / unknown, instead of found / missing:
# a verified fact showing it is met gets full credit, a source showing it is
# not met gets 0, and anything else gets SCREENING_UNKNOWN_CREDIT.
SCREENING_UNKNOWN_CREDIT = 0.5
# Phrases (normalized) that mark a requirement as screening, for roles
# analyzed before the role's own "screening" list existed, or when the model
# left a screening item in must_have.
SCREENING_TERMS = [
    "high school", "diploma", "ged", "physical", "physically", "lift",
    "lifting", "stand for", "standing for", "team environment", "team player",
    "teamwork", "work ethic", "reliable", "reliability", "dependable",
    "punctual", "attendance", "willing", "willingness", "take direction",
    "follow instructions", "follow directions", "attitude", "fast paced",
    "background check", "drug test", "drug screen", "driver s license",
    "drivers license", "driving record", "transportation", "authorized to work",
    "work authorization", "eligible to work", "overtime", "weekends",
    "flexible schedule", "basic computer", "computer proficiency",
    "communication skills",
]
# Credit for a project type the candidate hasn't done when they have done an
# adjacent one (ADJACENT_SECTORS, or the role's adjacent_project_types).
ADJACENT_PROJECT_CREDIT = 0.5
# Credit for a location the model marked unverified or inferred.
UNVERIFIED_LOCATION_CREDIT = 0.5
# Location credit by straight-line miles from the job, when both cities are in
# places.CITY_COORDINATES: (up to this many miles, credit). Out of state is
# always 0.
DISTANCE_BANDS = [
    (15, 1.0),   # Chula Vista, National City, El Cajon, Otay Mesa from San Diego
    (40, 0.8),   # Escondido, Oceanside, Carlsbad
    (75, 0.5),   # Temecula, Murrieta
    (125, 0.2),  # Irvine, Los Angeles, Riverside
]
# Same state, farther than the last band.
FAR_IN_STATE_CREDIT = 0.1
# Same state, but the candidate's city isn't in the table, so the distance
# is unknown.
SAME_STATE_CREDIT = 0.3
# Credit for more years than the maximum the job posting states (e.g. "2-5
# years"). A seniority default never sets a maximum.
OVER_MAX_YEARS_CREDIT = 0.6
# Role-match credit by kind of title, and for a title found only in past roles.
TITLE_CREDIT = {"role_family": 1.0, "alternative": 0.9, "adjacent": 0.5}
PAST_TITLE_CREDIT = 0.8
