import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app import create_app
from app.extensions import limiter
from app.models import ApiKey, JobApplication, User, db


class TestConfig:
    SECRET_KEY = "test-secret-key-that-is-at-least-32-characters"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    TESTING = True
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    RATELIMIT_STORAGE_URI = "memory://"


@pytest.fixture
def client():
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        yield app.test_client()
        db.drop_all()


def test_key_lists_only_owners_applications(client):
    with client.application.app_context():
        user = User(id=uuid.uuid4(), username="apiuser", email="api@example.com")
        user.set_password("correct-password")
        other = User(id=uuid.uuid4(), username="other", email="other@example.com")
        other.set_password("correct-password")
        db.session.add_all([user, other])
        private_id = uuid.uuid4()
        db.session.add_all(
            [
                JobApplication(
                    id=uuid.uuid4(),
                    user_id=user.id,
                    name="Mine",
                    company="A",
                    stage="Draft",
                ),
                JobApplication(
                    id=private_id,
                    user_id=other.id,
                    name="Private",
                    company="B",
                    stage="Draft",
                ),
            ]
        )
        db.session.commit()
        user_id = str(user.id)
    with client.session_transaction() as session:
        session["_user_id"] = user_id
        session["_fresh"] = True
    response = client.post(
        "/account/api-key", data={"name": "Agent", "password": "correct-password"}
    )
    match = re.search(r"japp_[A-Za-z0-9_-]{30,}", response.text)
    assert match is not None
    secret = match.group()
    result = client.get(
        "/api/v1/applications", headers={"Authorization": f"Bearer {secret}"}
    )
    assert result.status_code == 200
    assert [item["name"] for item in result.json["data"]] == ["Mine"]
    own_id = result.json["data"][0]["id"]
    headers = {"Authorization": f"Bearer {secret}"}
    assert (
        client.get(f"/api/v1/applications/{own_id}", headers=headers).status_code == 200
    )
    assert (
        client.get(f"/api/v1/applications/{private_id}", headers=headers).status_code
        == 404
    )
    assert result.json["meta"] == {"page": 1, "per_page": 20, "total": 1}
    assert (
        client.get(
            "/api/v1/applications",
            headers={"Authorization": f"Bearer {secret}"},
            query_string={"q": "Private"},
        ).json["data"]
        == []
    )
    assert (
        client.get(
            "/api/v1/applications",
            headers={"Authorization": f"Bearer {secret}"},
            query_string={"per_page": 101},
        ).status_code
        == 400
    )
    assert (
        client.get(
            "/api/v1/applications", headers={"Authorization": "Bearer invalid"}
        ).status_code
        == 401
    )
    with client.application.app_context():
        key = db.session.get_one(ApiKey, uuid.UUID(user_id))
        original_expiry = key.expires_at
        key.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.session.commit()
    assert (
        client.get(
            "/api/v1/applications", headers={"Authorization": f"Bearer {secret}"}
        ).status_code
        == 401
    )
    with client.application.app_context():
        key = db.session.get_one(ApiKey, uuid.UUID(user_id))
        key.expires_at = original_expiry
        db.session.commit()
    assert (
        client.post(
            "/account/api-key/revoke", data={"password": "correct-password"}
        ).status_code
        == 302
    )
    assert (
        client.get(
            "/api/v1/applications", headers={"Authorization": f"Bearer {secret}"}
        ).status_code
        == 401
    )


def test_missing_key_returns_json_unauthorized(client):
    response = client.get("/api/v1/applications")
    assert response.status_code == 401
    assert response.is_json


def test_invalid_key_requests_are_rate_limited():
    class LimitedConfig(TestConfig):
        RATELIMIT_ENABLED = True

    app = create_app(LimitedConfig)
    with app.app_context():
        db.create_all()
        client = app.test_client()
        for _ in range(60):
            assert client.get("/api/v1/applications").status_code == 401
        response = client.get("/api/v1/applications")
        assert response.status_code == 429
        assert response.is_json
        db.drop_all()


def test_unavailable_rate_limiter_fails_closed(monkeypatch):
    class LimitedConfig(TestConfig):
        RATELIMIT_ENABLED = True

    app = create_app(LimitedConfig)
    with app.app_context():
        db.create_all()

        def unavailable(*args, **kwargs):
            raise ConnectionError("limiter unavailable")

        monkeypatch.setattr(limiter.limiter, "hit", unavailable)
        response = app.test_client().get("/api/v1/applications")
        assert response.status_code == 503
        assert response.is_json
        db.drop_all()


def test_valid_key_has_shared_limit_across_read_endpoints():
    class LimitedConfig(TestConfig):
        RATELIMIT_ENABLED = True

    app = create_app(LimitedConfig)
    with app.app_context():
        db.create_all()
        user = User(id=uuid.uuid4(), username="limited", email="limited@example.com")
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
        headers = {"Authorization": f"Bearer {secret}"}
        for _ in range(60):
            assert (
                client.get("/api/v1/applications", headers=headers).status_code == 200
            )
        assert (
            client.get(
                f"/api/v1/applications/{uuid.uuid4()}", headers=headers
            ).status_code
            == 429
        )
        db.drop_all()
