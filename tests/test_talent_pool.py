from app.data import seed
from app.talent_pool.search import TalentFilters, TalentPool

pool = TalentPool(seed.CANDIDATES, seed.AREAS)


def test_only_consented_candidates_are_searchable():
    ids = {r["candidate_id"] for r in pool.search(TalentFilters(city="Bengaluru"))}
    assert "cand_004" not in ids  # did not consent
    assert "cand_001" in ids


def test_filters_by_language_shift_and_distance():
    f = TalentFilters(city="Bengaluru", near_area="Koramangala", radius_km=5, languages=["Kannada"], shifts=["evening"], role_family="store")
    results = pool.search(f, "retail floor sales")
    # Koramangala itself, BTM Layout (~2.6 km), Jayanagar (~3.5 km): nearest first.
    assert [r["candidate_id"] for r in results] == ["cand_001", "cand_002", "cand_006"]
    assert results[0]["distance_km"] == 0.0
    assert any("Kannada" in reason for reason in results[0]["match_reasons"])


def test_other_city_returns_nothing():
    assert pool.search(TalentFilters(city="Mumbai")) == []
