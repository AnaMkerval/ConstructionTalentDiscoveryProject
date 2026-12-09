from datetime import date

import pytest

from services.ranking_service import (
    corrected_location,
    is_screening,
    candidate_years,
    parse_place,
    rank_candidates,
    requirement_matches,
    score_and_rank,
    site_of,
    years_required,
)


TODAY = date(2026, 12, 1)
LINKEDIN = "https://www.linkedin.com/in/"

# Requirements as analyze_role returned them for the search in issue #15:
# a mid-level concrete finisher in San Diego with 4-15 years' experience.
CONCRETE_FINISHER = {
    "role_family": "Concrete Finisher",
    "seniority": "Mid-Level",
    "alternative_titles": ["Cement Mason", "Concrete Mason"],
    "adjacent_titles": ["Concrete Laborer", "Concrete Foreman"],
    "must_have": ["4 to 15 years of concrete laying experience"],
    "preferred": [],
    "required_experience": ["4-15 years of concrete laying experience"],
    "preferred_experience": [],
    "project_types": [],
    "responsibilities": ["Finish concrete surfaces"],
    "technical_skills": ["Concrete finishing"],
    "company_types": [],
    "certifications": [],
    "exclusions": ["Superintendent", "Project Manager"],
    "location": "San Diego, California",
}

SUPERINTENDENT = {
    "role_family": "Superintendent",
    "seniority": "Senior",
    "alternative_titles": ["Construction Superintendent", "General Superintendent"],
    "adjacent_titles": ["Assistant Superintendent", "Project Manager"],
    "must_have": ["10+ years of commercial construction experience"],
    "required_experience": ["Subcontractor coordination"],
    "project_types": ["Hospital construction", "Commercial construction"],
    "technical_skills": ["Procore"],
    "certifications": ["OSHA 30"],
    "exclusions": ["Teacher"],
    "location": "Dallas, TX",
}


def candidate(name, identity, facts, location="San Diego, CA", **extra):
    return {
        "name": name,
        "professional_identity": identity,
        "location": location,
        "location_verified": True,
        "confidence": "medium",
        "verified_facts": [
            {"claim": claim, "evidence": evidence, "source_url": url}
            for claim, evidence, url in facts
        ],
        "reasonable_inferences": [],
        **extra,
    }


@pytest.fixture
def finishers():
    """The three candidates the issue names, as extracted before this fix."""

    return [
        candidate(
            "No Dates",
            "Concrete Finisher",
            [("Works as a concrete finisher", "Concrete Finisher at Acme Concrete", LINKEDIN + "nodates")],
        ),
        candidate(
            "Five Years",
            "Cement Mason",
            [(
                "Worked as a cement mason",
                "Cement Mason, Pacific Concrete, Jan 2009 to Jan 2014. Concrete finishing on slabs.",
                LINKEDIN + "fiveyears",
            )],
        ),
        candidate(
            "Four Years",
            "Concrete Finisher",
            [(
                "Concrete finisher at Coastal Builders",
                "Concrete Finisher, Coastal Builders, 2019 - 2023",
                LINKEDIN + "fouryears",
            )],
        ),
    ]


def test_concrete_finisher_scores_differ_and_dated_years_rank_first(finishers):
    ranked = rank_candidates(finishers, CONCRETE_FINISHER, today=TODAY)
    names = [person["name"] for person in ranked]
    scores = {person["name"]: person["match_score"] for person in ranked}

    assert len(set(scores.values())) > 1
    assert names.index("Five Years") < names.index("No Dates")
    assert names.index("Four Years") < names.index("No Dates")
    by_name = {person["name"]: person for person in ranked}
    assert by_name["Five Years"]["experience_years"] == 5.0
    assert by_name["Four Years"]["experience_years"] == 4.0
    assert by_name["No Dates"]["experience_years"] is None


def test_duplicate_years_requirements_count_once(finishers):
    ranked = rank_candidates(finishers, CONCRETE_FINISHER, today=TODAY)
    detail = ranked[0]["score_explanation"]["required_experience"]["detail"]

    assert "4–15 years" in detail
    # Only the years criterion: "concrete laying" isn't a second criterion.
    assert "of 1 found" not in detail and "of 2 found" not in detail


def test_role_with_no_project_types_can_reach_100():
    person = candidate(
        "Full Marks",
        "Concrete Finisher",
        [
            ("Concrete finisher", "Concrete Finisher at Acme, 2016 - Present. Concrete finishing.", LINKEDIN + "full"),
            ("Featured on a project", "Acme's crew placed the slab", "https://acmeconcrete.com/projects/slab"),
            ("Licensed", "License record", "https://www.cslb.ca.gov/lookup?id=1"),
        ],
    )

    ranked = rank_candidates([person], CONCRETE_FINISHER, today=TODAY)
    parts = ranked[0]["score_explanation"]

    assert parts["project_type"]["applicable"] is False
    assert parts["project_type"]["points"] is None
    assert "Not applicable" in parts["project_type"]["detail"]
    assert ranked[0]["match_score"] >= 95

    perfect = dict(person, verified_facts=person["verified_facts"] * 1)
    perfect["verified_facts"] += [
        {"claim": "Award", "evidence": "x", "source_url": f"https://news{index}.com/a"}
        for index in range(10)
    ]
    assert rank_candidates([perfect], CONCRETE_FINISHER, today=TODAY)[0]["match_score"] == 100


def test_every_part_not_applicable_when_role_is_empty():
    person = candidate("Anyone", "Carpenter", [("Carpenter", "x", LINKEDIN + "a")])
    parts = rank_candidates([person], {}, today=TODAY)[0]["score_explanation"]

    for key in ("role_match", "required_experience", "skills", "project_type", "location"):
        assert parts[key]["applicable"] is False
    assert parts["public_evidence"]["applicable"] is True


def test_location_tiers():
    def location_points(location, verified=True):
        person = candidate("P", "Concrete Finisher", [("x", "y", LINKEDIN + "p")], location=location)
        person["location_verified"] = verified
        return rank_candidates([person], CONCRETE_FINISHER, today=TODAY)[0]["score_explanation"]["location"]["points"]

    same_city = location_points("San Diego, CA")
    same_state = location_points("San Francisco, California")
    inferred = location_points("San Diego, CA", verified=False)

    assert same_city == 10
    assert same_state < same_city
    assert 0 < inferred < same_city
    assert location_points("Phoenix, AZ") == 0
    assert location_points("") == 0
    assert location_points("Greater San Diego Area") == 10
    # A hedge in the text counts as unverified even without the flag.
    person = candidate("P", "Concrete Finisher", [("x", "y", LINKEDIN + "p")],
                       location="San Diego, CA (inferred from employer)")
    del person["location_verified"]
    hedged = rank_candidates([person], CONCRETE_FINISHER, today=TODAY)[0]["score_explanation"]["location"]
    assert hedged["points"] < 10 and "inferred" in hedged["detail"]


@pytest.mark.parametrize("location, points", [
    ("San Diego, CA", 10),
    ("Chula Vista, CA", 10),          # ~7 miles
    ("Chula Vista", 10),              # no state: the job's state is assumed
    ("Otay Mesa, San Diego, CA", 10),
    ("El Cajon, California", 10),     # ~13 miles
    ("Escondido, CA", 8),             # ~28 miles
    ("Oceanside, CA", 8),             # ~36 miles
    ("Temecula, CA", 5),              # ~54 miles
    ("Irvine, CA", 2),                # ~77 miles
    ("Los Angeles, CA", 2),           # ~111 miles
    ("Sacramento, CA", 1),            # ~470 miles, same state
    ("Fairyville, CA", 3),            # not in the table: same state, distance unknown
    ("Inland Empire", 2),             # region measured from Riverside
    ("San Diego County, California", 10),
    ("Yuma, AZ", 0),                  # closer than Sacramento, but out of state
    ("Phoenix, Arizona", 0),
    ("Nevada", 0),
])
def test_location_by_distance(location, points):
    person = candidate("P", "Concrete Finisher", [("x", "y", LINKEDIN + "p")], location=location)
    parts = rank_candidates([person], CONCRETE_FINISHER, today=TODAY)[0]["score_explanation"]
    assert parts["location"]["points"] == points, parts["location"]["detail"]


def test_location_detail_gives_miles():
    person = candidate("P", "Concrete Finisher", [("x", "y", LINKEDIN + "p")], location="Chula Vista, CA")
    detail = rank_candidates([person], CONCRETE_FINISHER, today=TODAY)[0]["score_explanation"]["location"]["detail"]
    assert detail == "Chula Vista: about 7 miles from the job"


def test_inferred_nearby_location_gets_half():
    person = candidate("P", "Concrete Finisher", [("x", "y", LINKEDIN + "p")], location="Escondido, CA")
    person["location_verified"] = False
    parts = rank_candidates([person], CONCRETE_FINISHER, today=TODAY)[0]["score_explanation"]
    assert parts["location"]["points"] == 4


def test_project_in_search_city_does_not_count_as_location():
    person = candidate(
        "Elsewhere",
        "Concrete Finisher",
        [("Poured slabs in San Diego", "Project in San Diego, California", LINKEDIN + "e")],
        location="Phoenix, AZ",
    )
    parts = rank_candidates([person], CONCRETE_FINISHER, today=TODAY)[0]["score_explanation"]
    assert parts["location"]["points"] == 0


def test_superintendent_in_evidence_does_not_exclude_finisher():
    person = candidate(
        "Reports Up",
        "Concrete Finisher",
        [("Concrete finisher", "Reported to the superintendent and project manager", LINKEDIN + "r")],
    )
    result = score_and_rank([person], CONCRETE_FINISHER, today=TODAY)

    assert [p["name"] for p in result.candidates] == ["Reports Up"]
    assert result.excluded == []


def test_excluded_title_is_reported_not_silently_dropped():
    person = candidate("The Super", "Superintendent at Big GC", [("Super", "x", LINKEDIN + "s")])
    result = score_and_rank([person], CONCRETE_FINISHER, today=TODAY)

    assert result.candidates == []
    assert result.excluded[0]["name"] == "The Super"
    assert "Superintendent" in result.excluded[0]["reason"]


def test_role_match_tiers():
    def role_points(identity, experience=None):
        person = candidate("P", identity, [("x", "y", LINKEDIN + "p")], experience=experience or [])
        return rank_candidates([person], CONCRETE_FINISHER, today=TODAY)[0]["score_explanation"]["role_match"]["points"]

    exact = role_points("Concrete Finisher at Acme")
    alternative = role_points("Cement Mason")
    adjacent = role_points("Concrete Laborer")
    past = role_points(
        "Carpenter",
        [{"title": "Concrete Finisher", "employer": "Acme", "start": "2010", "end": "2015"}],
    )
    none = role_points("Electrician")

    assert exact > alternative > adjacent > none == 0
    assert exact > past > 0


def test_no_hard_coded_superintendent_bonus():
    person = candidate("P", "Superintendent", [("x", "y", LINKEDIN + "p")])
    role = {**CONCRETE_FINISHER, "exclusions": []}
    parts = rank_candidates([person], role, today=TODAY)[0]["score_explanation"]
    assert parts["role_match"]["points"] == 0


def test_superintendent_search():
    strong = candidate(
        "Strong Super",
        "Construction Superintendent",
        [
            ("Superintendent on a hospital", "Led a new hospital tower; managed subcontractors", "https://gc.example.com/team"),
            ("Uses Procore and holds OSHA 30", "Procore; OSHA 30", LINKEDIN + "strong"),
        ],
        location="Dallas, Texas",
        experience=[
            {"title": "Superintendent", "employer": "GC", "start": "Mar 2012", "end": "Present"},
        ],
    )
    weak = candidate(
        "Weak Lead",
        "Assistant Superintendent",
        [("Assistant super", "Retail work", LINKEDIN + "weak")],
        location="Austin, TX",
        experience=[
            {"title": "Assistant Superintendent", "employer": "GC", "start": "2022", "end": "Present"},
        ],
    )

    ranked = rank_candidates([weak, strong], SUPERINTENDENT, today=TODAY)
    top = ranked[0]
    parts = top["score_explanation"]

    assert top["name"] == "Strong Super"
    assert top["experience_years"] == 14.8  # Mar 2012 to Dec 2026
    assert parts["project_type"]["points"] > 0
    assert "Hospital construction" in top["matched_projects"]
    assert parts["skills"]["points"] == 10
    assert parts["location"]["points"] == 10
    # Austin is about 180 miles from Dallas: same state, past the last band.
    assert ranked[1]["score_explanation"]["location"]["points"] == 1


def test_public_evidence_counts_sites_not_pages():
    one_site = candidate("A", "Concrete Finisher", [
        ("a", "b", LINKEDIN + "a"),
        ("c", "d", "https://ca.linkedin.com/in/a"),
    ])
    two_sites = candidate("B", "Concrete Finisher", [
        ("a", "b", LINKEDIN + "b"),
        ("c", "d", "https://www.acmeconcrete.com/news/promotion"),
    ])
    profiles_only = candidate("C", "Concrete Finisher", [
        ("a", "b", LINKEDIN + "c"),
        ("c", "d", "https://www.zoominfo.com/p/c"),
    ])

    points = {
        person["name"]: person["score_explanation"]["public_evidence"]["points"]
        for person in rank_candidates([one_site, two_sites, profiles_only], {}, today=TODAY)
    }

    assert 0 < points["A"] < points["C"] < points["B"] < 10


def test_ties_break_by_verified_facts_then_confidence():
    base = [("Concrete finisher", "x", LINKEDIN + "t")]
    fewer = candidate("Fewer", "Concrete Finisher", base)
    more = candidate("More", "Concrete Finisher", base + [("Another", "y", LINKEDIN + "t")])
    confident = candidate("Confident", "Concrete Finisher", base, confidence="high")

    names = [p["name"] for p in rank_candidates([fewer, confident, more], CONCRETE_FINISHER, today=TODAY)]
    assert names == ["More", "Confident", "Fewer"]


def test_inferred_requirement_gets_partial_credit():
    role = {"project_types": ["Healthcare construction"]}
    verified = candidate("V", "Superintendent", [("Built a hospital", "Hospital tower", LINKEDIN + "v")])
    inferred = candidate("I", "Superintendent", [("Superintendent", "x", LINKEDIN + "i")])
    inferred["reasonable_inferences"] = [
        {"claim": "Likely has hospital experience", "reasoning": "Employer builds hospitals", "source_url": ""}
    ]
    none = candidate("N", "Superintendent", [("Superintendent", "x", LINKEDIN + "n")])

    points = {
        p["name"]: p["score_explanation"]["project_type"]["points"]
        for p in rank_candidates([verified, inferred, none], role, today=TODAY)
    }
    assert points["V"] == 15
    assert points["I"] == 7.5
    assert points["N"] == 0


@pytest.mark.parametrize("text, expected", [
    ("4-15 years of concrete laying experience", (4, 15)),
    ("4 to 15 years of concrete laying experience", (4, 15)),
    ("10+ years as a superintendent", (10, None)),
    ("Minimum of 5 years experience", (5, None)),
    ("Up to 3 years", (0, 3)),
    ("Concrete finishing", None),
    ("One year work experience", (1, None)),
    ("Two (2) years of experience", (2, None)),
    ("A year in a metal shop", (1, None)),
    ("Minimum of three years", (3, None)),
    ("Five-year minimum", (5, None)),
    ("One to three years", (1, 3)),
    ("Twenty-five years in the trades", (25, None)),
    ("Someone who works well with anyone", None),
])
def test_years_required(text, expected):
    assert years_required(text) == expected


def test_candidate_years_merges_overlaps_and_skips_unrelated_roles():
    person = {
        "experience": [
            {"title": "Concrete Finisher", "start": "Jan 2010", "end": "Jan 2014"},
            {"title": "Cement Mason", "start": "Jan 2012", "end": "Jan 2016"},
            {"title": "Barista", "start": "2000", "end": "2009"},
        ]
    }

    def relevant(title):
        return "barista" not in title.lower()

    years, how = candidate_years(person, relevant, TODAY)
    assert years == 6.0
    assert how == "dated relevant roles"

    stated = {"verified_facts": [{"claim": "Has 12 years of concrete experience", "evidence": ""}]}
    assert candidate_years(stated, relevant, TODAY) == (12.0, "years stated in the evidence")
    assert candidate_years({"verified_facts": []}, relevant, TODAY) == (None, "")


@pytest.mark.parametrize("raw, expected", [
    ("San Diego, California", ("san diego", "ca")),
    ("San Diego, CA 92101", ("san diego", "ca")),
    ("Las Vegas, NV", ("las vegas", "nv")),
    ("Texas", ("", "tx")),
    ("TX", ("", "tx")),
    ("Portland, OR, USA", ("portland", "or")),
])
def test_parse_place(raw, expected):
    assert parse_place(raw) == expected


def test_requirement_matches_synonyms_and_word_forms():
    assert requirement_matches("Healthcare construction", "built a new hospital tower")
    assert requirement_matches("Data center projects", "mission critical facilities")
    assert requirement_matches("Concrete finishing", "worked as a cement mason")
    assert requirement_matches("Subcontractor coordination", "coordinating subcontractors on site")
    assert not requirement_matches("Healthcare construction", "built schools")


def test_site_of():
    assert site_of("https://www.linkedin.com/in/x") == "linkedin.com"
    assert site_of("https://ca.linkedin.com/in/x") == "linkedin.com"
    assert site_of("https://news.bbc.co.uk/x") == "bbc.co.uk"


def test_adjacent_project_type_gets_partial_credit():
    role = {"project_types": ["Hospital construction"]}
    hospital = candidate("H", "Superintendent", [("Built a hospital", "Hospital tower", LINKEDIN + "h")])
    lab = candidate("L", "Superintendent", [("Built a lab", "Biotech laboratory building", LINKEDIN + "l")])
    lab_inferred = candidate("LI", "Superintendent", [("Superintendent", "x", LINKEDIN + "li")])
    lab_inferred["reasonable_inferences"] = [
        {"claim": "Likely built laboratories", "reasoning": "Employer builds labs", "source_url": ""}
    ]
    retail = candidate("R", "Superintendent", [("Built a mall", "Shopping center", LINKEDIN + "r")])

    ranked = {p["name"]: p for p in rank_candidates([hospital, lab, lab_inferred, retail], role, today=TODAY)}
    points = {name: p["score_explanation"]["project_type"]["points"] for name, p in ranked.items()}

    assert points["H"] == 15
    assert points["L"] == 7.5
    assert points["LI"] == 3.8  # half of half, rounded
    assert points["R"] == 0
    assert "life sciences for Hospital construction" in ranked["L"]["score_explanation"]["project_type"]["detail"]


def test_role_adjacent_project_types_count():
    role = {"project_types": ["Data center"], "adjacent_project_types": ["Semiconductor fab"]}
    fab = candidate("F", "Superintendent", [("Built a semiconductor fab", "Semiconductor fab", LINKEDIN + "f")])
    parts = rank_candidates([fab], role, today=TODAY)[0]["score_explanation"]
    assert parts["project_type"]["points"] == 7.5


def test_exact_project_type_beats_adjacent():
    role = {"project_types": ["Hospital construction"]}
    both = candidate("B", "Superintendent", [("Hospital and lab work", "Hospital; laboratory", LINKEDIN + "b")])
    parts = rank_candidates([both], role, today=TODAY)[0]["score_explanation"]
    assert parts["project_type"]["points"] == 15
    assert "Adjacent" not in parts["project_type"]["detail"]


def laborer(years_text=None, seniority="Entry-level"):
    role = {"role_family": "General Laborer", "seniority": seniority}
    if years_text:
        role["required_experience"] = [years_text]
    person = candidate(
        "C", "General Laborer",
        [("General Laborer", "General Laborer (Jan 2017 to Present)", LINKEDIN + "c")],
        experience=[{"title": "General Laborer", "employer": "Shop", "start": "Jan 2017", "end": "Present"}],
    )
    return rank_candidates([person], role, today=TODAY)[0]["score_explanation"]["required_experience"]


def test_seniority_alone_sets_no_maximum():
    # Entry-level with ~10 years: no penalty, the posting gave no maximum.
    assert laborer()["applicable"] is False
    assert laborer(seniority="Senior")["points"] == 30  # 8+ years minimum, met


def test_spelled_out_minimum_is_met_by_more_years():
    part = laborer("One year work experience")
    assert part["points"] == 30
    assert "1+ years" in part["detail"]


def test_stated_maximum_still_applies():
    part = laborer("Up to 3 years of experience")
    assert part["points"] < 30
    assert "up to 3 years" in part["detail"]


@pytest.mark.parametrize("text, expected", [
    ("High school diploma or equivalent", True),
    ("Ability to lift 50 lbs", True),
    ("Ability to work in a team environment", True),
    ("Willingness to learn and take direction", True),
    ("Valid driver's license", True),
    ("Must pass a background check", True),
    ("Basic computer proficiency", True),
    ("Familiarity with hand and power tools", False),
    ("Ability to read blueprints", False),
    ("OSHA 30", False),
])
def test_is_screening(text, expected):
    assert is_screening(text) is expected


SCREENED_ROLE = {
    "role_family": "General Laborer",
    "must_have": ["High school diploma or equivalent", "Ability to lift heavy objects"],
}


def screened(person):
    return rank_candidates([person], SCREENED_ROLE, today=TODAY)[0]["score_explanation"]["required_experience"]


def test_unknown_screening_gets_half():
    part = screened(candidate("U", "General Laborer", [("Laborer", "General Laborer", LINKEDIN + "u")]))
    assert part["points"] == 15
    assert "ask on the call" in part["detail"]


def test_known_met_screening_gets_full_credit():
    person = candidate("M", "General Laborer", [
        ("Graduated high school", "High school diploma, 2015", LINKEDIN + "m"),
        ("Lifts heavy objects daily", "Ability to lift heavy objects", LINKEDIN + "m"),
    ])
    part = screened(person)
    assert part["points"] == 30
    assert "Screening met" in part["detail"]


def test_known_unmet_screening_gets_zero():
    person = candidate("N", "General Laborer", [("Laborer", "General Laborer", LINKEDIN + "n")])
    person["requirements_not_met"] = [
        {"requirement": "High school diploma", "evidence": "Currently a high school junior", "source_url": LINKEDIN + "n"},
    ]
    part = screened(person)
    assert part["points"] == 7.5  # diploma 0, lifting unknown 0.5
    assert "Screening not met: High school diploma or equivalent" in part["detail"]


def test_role_screening_list_and_preferred_screening_weight():
    role = {
        "role_family": "General Laborer",
        "screening": ["Drug test"],
        "preferred": ["Basic computer proficiency"],
        "technical_skills": ["Power tools"],
    }
    person = candidate("P", "General Laborer", [("Uses power tools", "Power tools daily", LINKEDIN + "p")])
    parts = rank_candidates([person], role, today=TODAY)[0]["score_explanation"]
    # Drug test (1.0) and computer (0.5) both unknown: half credit either way.
    assert parts["required_experience"]["points"] == 15
    # Screening items don't count as missing skills.
    assert parts["skills"]["points"] == 10


@pytest.mark.parametrize("raw, expected", [
    ("Los Angles, CA", "Los Angeles, CA"),
    ("San Deigo", "San Diego, CA"),
    ("Escondito, CA", "Escondido, CA"),
    ("Los Angeles, CA", "Los Angeles, CA"),
    ("Greater San Diego Area", "Greater San Diego Area"),
    ("Springfield, IL", "Springfield, IL"),
    ("Irvin", "Irvin"),  # Irvine, CA or Irving, TX: too ambiguous to change
    ("", ""),
])
def test_corrected_location(raw, expected):
    assert corrected_location(raw) == expected


def test_misspelled_job_city_still_scores_by_distance():
    role = {**CONCRETE_FINISHER, "location": "Los Angles, CA"}
    for location, points in [("Los Angeles, CA", 10), ("Los Angeles Metropolitan Area", 10),
                             ("Long Beach, CA", 8), ("San Diego, CA", 2), ("Phoenix, AZ", 0)]:
        person = candidate("P", "Concrete Finisher", [("x", "y", LINKEDIN + "p")], location=location)
        part = rank_candidates([person], role, today=TODAY)[0]["score_explanation"]["location"]
        assert part["points"] == points, (location, part["detail"])
