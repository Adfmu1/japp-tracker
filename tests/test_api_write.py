import re
import uuid

import pytest

from app import create_app
from app.models import JobApplication, User, db


class TestConfig:
    SECRET_KEY = "test-secret-key-that-is-at-least-32-characters"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    TESTING = True
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    RATELIMIT_STORAGE_URI = "memory://"


@pytest.fixture
def api():
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        user = User(id=uuid.uuid4(), username="apiwriter", email="writer@example.com")
        user.set_password("correct-password")
        db.session.add(user)
        db.session.commit()
        client = app.test_client()
        with client.session_transaction() as session:
            session["_user_id"] = str(user.id)
            session["_fresh"] = True
        response = client.post(
            "/account/api-key", data={"name": "Agent", "password": "correct-password"}
        )
        match = re.search(r"japp_[A-Za-z0-9_-]{30,}", response.text)
        assert match is not None
        secret = match.group()
        yield client, {"Authorization": f"Bearer {secret}"}
        db.drop_all()


def test_create_application(api):
    client, headers = api
    response = client.post(
        "/api/v1/applications",
        headers=headers,
        json={"name": "Engineer", "company": "Example"},
    )
    assert response.status_code == 201
    assert response.json["data"]["stage"] == "0. Draft"
    assert response.json["data"]["archived"] is False
    assert client.get(response.headers["Location"], headers=headers).status_code == 200


def test_update_and_delete_application(api):
    client, headers = api
    created = client.post(
        "/api/v1/applications",
        headers=headers,
        json={"name": "Engineer", "company": "Example", "salary_min": 100},
    )
    location = created.headers["Location"]
    updated = client.patch(location, headers=headers, json={"stage": "Interview"})
    assert updated.status_code == 200
    assert updated.json["data"]["stage"] == "Interview"
    assert updated.json["data"]["salary_min"] == 100
    assert client.delete(location, headers=headers).status_code == 204
    assert client.get(location, headers=headers).status_code == 404


def test_api_can_archive_restore_and_filter_applications(api):
    client, headers = api
    endpoint = "/api/v1/applications"
    created = client.post(
        endpoint,
        headers=headers,
        json={"name": "Engineer", "company": "Example", "archived": True},
    )
    assert created.status_code == 201
    assert created.json["data"]["archived"] is True
    location = created.headers["Location"]
    other = client.post(
        endpoint, headers=headers, json={"name": "Designer", "company": "Example"}
    )
    assert other.status_code == 201

    for query, expected in (
        ("", {"Engineer": True, "Designer": False}),
        ("?archived=true", {"Engineer": True}),
        ("?archived=false", {"Designer": False}),
        ("?archived=true&q=Designer", {}),
    ):
        response = client.get(endpoint + query, headers=headers)
        assert response.status_code == 200
        assert {
            item["name"]: item["archived"] for item in response.json["data"]
        } == expected
        assert response.json["meta"]["total"] == len(expected)
    assert client.get(endpoint + "?archived=maybe", headers=headers).status_code == 400

    assert client.get(location, headers=headers).json["data"]["archived"] is True
    updated = client.patch(location, headers=headers, json={"stage": "Interview"})
    assert updated.json["data"]["archived"] is True
    for invalid in ("false", 0, None):
        response = client.patch(location, headers=headers, json={"archived": invalid})
        assert response.status_code == 400
    restored = client.patch(location, headers=headers, json={"archived": False})
    assert restored.json["data"]["archived"] is False
    assert restored.json["data"]["stage"] == "Interview"
    assert (
        client.patch(location, headers=headers, json={"archived": True}).status_code
        == 200
    )
    assert client.delete(location, headers=headers).status_code == 204
    assert client.get(location, headers=headers).status_code == 404


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"name": "", "company": "Example"},
        {"name": "x" * 121, "company": "Example"},
        {"name": "Engineer", "company": "Example", "salary_min": -1},
        {"name": "Engineer", "company": "Example", "salary_min": 2**31},
        {"name": "Engineer", "company": "Example", "salary_min": True},
        {"name": "Engineer", "company": "Example", "archived": "true"},
        {"name": "Engineer", "company": "Example", "salary_min": 100, "salary_max": 50},
        {"name": "Engineer", "company": "Example", "user_id": "someone"},
        [],
    ],
)
def test_create_rejects_invalid_data(api, payload):
    client, headers = api
    response = client.post("/api/v1/applications", headers=headers, json=payload)
    assert response.status_code == 400
    assert response.is_json


def test_invalid_json_and_invalid_partial_update(api):
    client, headers = api
    response = client.post(
        "/api/v1/applications",
        headers=headers,
        data="{",
        content_type="application/json",
    )
    assert response.status_code == 400
    created = client.post(
        "/api/v1/applications",
        headers=headers,
        json={"name": "Engineer", "company": "Example", "salary_min": 100},
    )
    location = created.headers["Location"]
    assert (
        client.patch(location, headers=headers, json={"salary_max": 50}).status_code
        == 400
    )
    assert client.get(location, headers=headers).json["data"]["salary_min"] == 100


def test_cannot_modify_another_users_application(api):
    client, headers = api
    with client.application.app_context():
        other = User(id=uuid.uuid4(), username="other", email="other@example.com")
        other.set_password("correct-password")
        item = JobApplication(
            id=uuid.uuid4(),
            user_id=other.id,
            name="Private",
            company="Example",
            stage="Draft",
        )
        db.session.add_all([other, item])
        db.session.commit()
        item_id = item.id
    location = f"/api/v1/applications/{item_id}"
    assert (
        client.patch(location, headers=headers, json={"stage": "Rejected"}).status_code
        == 404
    )
    assert client.delete(location, headers=headers).status_code == 404


def test_api_accepts_bearer_without_csrf_but_not_session_alone(api):
    client, headers = api
    client.application.config["WTF_CSRF_ENABLED"] = True
    response = client.post(
        "/api/v1/applications",
        headers=headers,
        json={"name": "Engineer", "company": "Example"},
    )
    assert response.status_code == 201
    assert (
        client.post(
            "/api/v1/applications", json={"name": "Engineer", "company": "Example"}
        ).status_code
        == 401
    )


@pytest.mark.parametrize("method", ["post", "patch"])
def test_oversized_api_body_returns_json(api, method):
    client, headers = api
    client.application.config["MAX_CONTENT_LENGTH"] = 1024 * 1024
    created = client.post(
        "/api/v1/applications",
        headers=headers,
        json={"name": "Engineer", "company": "Example"},
    )
    location = (
        "/api/v1/applications" if method == "post" else created.headers["Location"]
    )
    response = getattr(client, method)(
        location, headers=headers, json={"description": "x" * (1024 * 1024)}
    )
    assert response.status_code == 413
    assert response.is_json


@pytest.mark.parametrize("field", ["name", "company", "description", "stage"])
@pytest.mark.parametrize("method", ["post", "patch"])
def test_nul_characters_are_rejected(api, field, method):
    client, headers = api
    created = client.post(
        "/api/v1/applications",
        headers=headers,
        json={"name": "Engineer", "company": "Example"},
    )
    location = (
        "/api/v1/applications" if method == "post" else created.headers["Location"]
    )
    data = {"name": "Engineer", "company": "Example", field: "invalid\0value"}
    response = getattr(client, method)(location, headers=headers, json=data)
    assert response.status_code == 400
    assert response.is_json
