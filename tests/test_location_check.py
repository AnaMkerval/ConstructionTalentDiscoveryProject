"""A typed city that isn't in the city table stops the search before Gemini runs."""

from pathlib import Path

import pytest
import streamlit as st
from streamlit.testing.v1 import AppTest

import services.gemini_service as gemini_service
from services.ranking_service import unrecognized_city


APP = str(Path(__file__).resolve().parent.parent / "app.py")


@pytest.mark.parametrize("raw, expected", [
    ("Atlantis, CA", "atlantis"),
    ("Springfield, IL", "springfield"),  # real, but not in the city table
    ("Irvin", "irvin"),  # Irvine, CA or Irving, TX: ambiguous
    ("Los Angles, CA", None),  # small misspelling: corrected, not flagged
    ("San Deigo", None),
    ("Los Angeles, CA", None),
    ("Chula Vista", None),
    ("Greater San Diego Area", None),
    ("Inland Empire", None),
    ("Texas", None),
    ("CA", None),
    ("", None),
])
def test_unrecognized_city(raw, expected):
    assert unrecognized_city(raw) == expected


@pytest.fixture
def dev_app(tmp_path, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", f"sqlite:///{tmp_path / 'app.db'}")
    monkeypatch.setenv("DEV_USER_EMAIL", "dev@localhost")
    monkeypatch.setenv("GEMINI_API_KEY", "test-key-not-real")
    monkeypatch.chdir(tmp_path)
    calls = []
    monkeypatch.setattr(gemini_service, "analyze_role", lambda *args, **kwargs: calls.append(args) or {})
    st.cache_resource.clear()
    yield calls
    st.cache_resource.clear()


def search(location):
    at = AppTest.from_file(APP, default_timeout=30)
    at.run()
    next(w for w in at.text_area if w.label == "Role requirements").input("General laborer, one year of experience")
    next(w for w in at.text_input if w.label == "Location").input(location)
    next(b for b in at.button if b.label == "Find candidates").click()
    at.run()
    assert not at.exception, at.exception
    return at


def test_unknown_city_is_flagged_before_gemini_runs(dev_app):
    at = search("Atlantis, CA")
    warnings = [w.value for w in at.warning]
    assert any("couldn't find the city in \"Atlantis, CA\"" in w for w in warnings), warnings
    assert dev_app == []  # analyze_role never called


def test_misspelled_city_is_corrected_and_searched(dev_app):
    at = search("Los Angles, CA")
    assert not any("couldn't find" in w.value for w in at.warning)
    assert len(dev_app) == 1
    shown = " ".join(str(m.value) for m in at.markdown)
    assert "Searching near \"Los Angeles, CA\" (you typed \"Los Angles, CA\")" in shown


def test_known_city_goes_ahead(dev_app):
    search("Los Angeles, CA")
    assert len(dev_app) == 1
