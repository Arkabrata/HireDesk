"""Shared test setup: connect job boards in Practice mode and fill in the company profile."""

ADMIN = {"X-User-Id": "admin_1", "X-User-Role": "hr_admin"}
COMPANY = {"name": "Saffron Street", "website": "https://www.example.com", "careers_url": "https://careers.example.com"}


def connect_practice(client, boards=("naukri", "linkedin", "indeed")):
    assert client.put("/hr/settings/company", json=COMPANY, headers=ADMIN).status_code == 200
    for b in boards:
        r = client.put(f"/hr/settings/boards/{b}", json={"mode": "practice"}, headers=ADMIN)
        assert r.status_code == 200, r.text
        client.post(f"/hr/settings/boards/{b}/default", json={"on": True}, headers=ADMIN)


def practice_boards(services, boards=("naukri", "linkedin", "indeed")):
    """Same, for tests that use Services directly."""
    from app.boards.connections import CompanyIn
    services.boards.save_company(CompanyIn(**COMPANY))
    for b in boards:
        services.boards.save(b, {"mode": "practice"}, by="test")
        services.boards.set_default(b, True)
