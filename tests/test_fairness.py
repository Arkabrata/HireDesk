import pytest

from app.guards.fairness import protected_traits_in


@pytest.mark.parametrize("text, trait", [
    ("only women for this store", "gender"),
    ("candidates under 25", "age"),
    ("unmarried preferred", "marital status"),
    ("Hindu candidates", "religion"),
    ("fair-skinned staff", "appearance"),
])
def test_flags_protected_traits(text, trait):
    assert trait in protected_traits_in(text)


@pytest.mark.parametrize("text", [
    "within 10 km of Koramangala",
    "over 10 years of experience in retail",
    "speaks Kannada, evening shifts, store manager experience",
    "",
])
def test_allows_ordinary_requests(text):
    assert protected_traits_in(text) == []


@pytest.mark.parametrize("text", ["Salesman", "Sales Girl", "salesmen needed", "Office boy", "Store man", "Delivery boy"])
def test_gendered_job_titles_are_flagged(text):
    assert "gender" in protected_traits_in(text)


@pytest.mark.parametrize("text", ["Store Manager", "Sales Associate", "Human resources", "Mandatory weekend shifts", "Manages the team"])
def test_ordinary_titles_are_not_flagged(text):
    assert "gender" not in protected_traits_in(text)
