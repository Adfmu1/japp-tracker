import re

import pytest
from flask.testing import FlaskClient

from app import create_app
from app.config import Config
from app.models import db

APPLICATIONS = "/api/v1/applications"
KEY_SETTINGS = "/account/api-key"
PASSWORD = "local-integration-test-password"


class IntegrationConfig(Config):
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True
    WTF_CSRF_ENABLED = True
    RATELIMIT_ENABLED = True
    RATELIMIT_STORAGE_URI = "memory://"


def submit_form(
    browser: FlaskClient, page: str, *, action: str | None = None, **fields: str
):
    form = browser.get(page)
    assert form.status_code == 200
    token = re.search(r'name="csrf_token"[^>]*value="([^"]+)"', form.text)
    assert token is not None
    return browser.post(
        action or page,
        data={"csrf_token": token.group(1), **fields},
        follow_redirects=True,
    )


@pytest.fixture
def clients():
    app = create_app(IntegrationConfig)
    with app.app_context():
        db.create_all()

    browser = app.test_client()
    registration = submit_form(
        browser,
        "/register",
        username="integration_user",
        email="integration@example.com",
        password=PASSWORD,
        confirm_password=PASSWORD,
    )
    assert registration.request.path == "/login"
    login = submit_form(
        browser, "/login", username="integration_user", password=PASSWORD
    )
    assert login.request.path == "/applications"
    return browser, app.test_client(use_cookies=False)


def issue_key(browser: FlaskClient, **fields: str) -> str:
    response = submit_form(browser, KEY_SETTINGS, password=PASSWORD, **fields)
    assert response.status_code == 200
    secret = re.search(r"<code\b[^>]*>(japp_[A-Za-z0-9_-]+)</code>", response.text)
    assert secret is not None
    return secret.group(1)


def test_browser_key_allows_integration_to_manage_applications(clients):
    browser, integration = clients
    secret = issue_key(browser, name="Integration")
    assert secret not in browser.get(KEY_SETTINGS).text
    headers = {"Authorization": f"Bearer {secret}"}

    created = integration.post(
        APPLICATIONS,
        headers=headers,
        json={"name": "Systems Engineer", "company": "Example", "salary_min": 90000},
    )
    assert created.status_code == 201
    item = created.json["data"]
    assert item["stage"] == "0. Draft"
    location = created.headers["Location"]
    assert location == f"{APPLICATIONS}/{item['id']}"
    assert integration.get(location, headers=headers).json == {"data": item}

    updated = integration.patch(location, headers=headers, json={"stage": "Interview"})
    assert updated.status_code == 200
    assert updated.json["data"]["salary_min"] == 90000
    listed = integration.get(
        APPLICATIONS,
        headers=headers,
        query_string={"stage": "Interview", "per_page": 1},
    )
    assert listed.status_code == 200
    assert listed.json == {
        "data": [updated.json["data"]],
        "meta": {"page": 1, "per_page": 1, "total": 1},
    }
    assert "Systems Engineer" in browser.get("/applications").text

    deleted = integration.delete(location, headers=headers)
    assert deleted.status_code == 204
    assert deleted.data == b""
    assert integration.get(location, headers=headers).status_code == 404
    assert "Systems Engineer" not in browser.get("/applications").text


def test_replacing_and_revoking_a_key_cuts_off_integration_access(clients):
    browser, integration = clients
    first = issue_key(browser, name="First key")
    first_headers = {"Authorization": f"Bearer {first}"}
    for _ in range(60):
        assert integration.get(APPLICATIONS, headers=first_headers).status_code == 200
    assert integration.get(APPLICATIONS, headers=first_headers).status_code == 429

    replacement = issue_key(browser, name="Replacement key", replace="yes")
    replacement_headers = {"Authorization": f"Bearer {replacement}"}
    assert integration.get(APPLICATIONS, headers=first_headers).status_code == 401
    assert integration.get(APPLICATIONS, headers=replacement_headers).status_code == 200

    revoked = submit_form(
        browser, KEY_SETTINGS, action=f"{KEY_SETTINGS}/revoke", password=PASSWORD
    )
    assert revoked.status_code == 200
    assert "Revoked" in revoked.text
    assert integration.get(APPLICATIONS, headers=replacement_headers).status_code == 401


def test_search_matches_literal_backslashes_in_browser_and_api(clients):
    browser, integration = clients
    secret = issue_key(browser, name="Integration")
    headers = {"Authorization": f"Bearer {secret}"}
    for name in (r"Team\Platform", "TeamPlatform"):
        created = integration.post(
            APPLICATIONS, headers=headers, json={"name": name, "company": "Example"}
        )
        assert created.status_code == 201

    query = {"q": r"team\platform"}
    listed = integration.get(APPLICATIONS, headers=headers, query_string=query)
    assert listed.status_code == 200
    assert [item["name"] for item in listed.json["data"]] == [r"Team\Platform"]
    page = browser.get("/applications", query_string=query)
    assert r"Team\Platform" in page.text
    assert "TeamPlatform" not in page.text


def test_list_filters_salary_and_paginates_in_sorted_order(clients):
    browser, integration = clients
    secret = issue_key(browser, name="Integration")
    headers = {"Authorization": f"Bearer {secret}"}
    for name, minimum, maximum in (
        ("Lowest match", 80000, 115000),
        ("Highest match", 100000, 120000),
        ("Outside range", 40000, 50000),
        ("Unknown salary", None, None),
    ):
        created = integration.post(
            APPLICATIONS,
            headers=headers,
            json={
                "name": name,
                "company": "Example",
                "salary_min": minimum,
                "salary_max": maximum,
            },
        )
        assert created.status_code == 201

    filters = {"salary_min": 110000, "sort": "salary_desc", "per_page": 1}
    for page, name in [(1, "Highest match"), (2, "Lowest match")]:
        listed = integration.get(
            APPLICATIONS, headers=headers, query_string={**filters, "page": page}
        )
        assert listed.status_code == 200
        assert listed.json["meta"] == {"page": page, "per_page": 1, "total": 2}
        assert [item["name"] for item in listed.json["data"]] == [name]


def test_key_survives_password_change_but_not_account_deletion(clients):
    browser, integration = clients
    secret = issue_key(browser, name="Integration")
    headers = {"Authorization": f"Bearer {secret}"}
    new_password = "new-integration-test-password"
    changed = submit_form(
        browser,
        "/account/edit/password",
        current_password=PASSWORD,
        password=new_password,
        confirm_password=new_password,
    )
    assert "Password updated." in changed.text
    assert integration.get(APPLICATIONS, headers=headers).status_code == 200

    deleted = submit_form(
        browser, "/account", action="/account/delete", password=new_password
    )
    assert "Account deleted." in deleted.text
    assert integration.get(APPLICATIONS, headers=headers).status_code == 401
