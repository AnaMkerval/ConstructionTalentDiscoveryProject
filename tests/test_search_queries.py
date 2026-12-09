from services.gemini_service import default_adjacent_project_types, generate_search_queries
from services.search_service import build_tasks

ROLE = {
    "role_family": "Superintendent",
    "alternative_titles": ["General Superintendent", "Field Superintendent"],
    "project_types": ["Hospital construction"],
    "location": "San Diego, CA",
}


def searched(role, category):
    return [query for cat, query in build_tasks(generate_search_queries(role)) if cat == category]


def test_adjacent_project_types_are_searched_within_limits():
    role = {**ROLE, "adjacent_project_types": ["medical office building", "laboratory"]}
    titles = searched(role, "title_queries")
    projects = searched(role, "project_queries")

    assert any("medical office building" in q for q in titles)
    assert any("laboratory" in q for q in titles)
    assert any("medical office building" in q for q in projects)
    # The main project type still comes first.
    assert "Hospital construction" in titles[0]


def test_adjacent_falls_back_to_sector_map():
    assert default_adjacent_project_types(["Hospital construction"])[:2] == ["life sciences", "senior living"]
    titles = searched(ROLE, "title_queries")
    assert any("life sciences" in q for q in titles)


def test_no_adjacent_searches_without_project_types():
    role = {**ROLE, "project_types": [], "adjacent_project_types": ["laboratory"]}
    queries = build_tasks(generate_search_queries(role))
    assert not any("laboratory" in q for _, q in queries)
