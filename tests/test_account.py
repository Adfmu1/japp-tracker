import re
import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app import create_app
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


def create_user(client):
    with client.application.app_context():
        user = User(
            id=uuid.uuid4(),
            username=f"user-{uuid.uuid4()}",
            email=f"{uuid.uuid4()}@example.com",
        )
        user.set_password("correct-password")
        db.session.add(user)
        db.session.commit()
        return user.id


def login(client, user_id):
    with client.session_transaction() as session:
        session["_user_id"] = str(user_id)
        session["_fresh"] = True


def add_application(client, user_id):
    with client.application.app_context():
        application = JobApplication(
            id=uuid.uuid4(),
            user_id=user_id,
            name="Developer",
            company="Example",
            description="Build things",
            stage="0. Draft",
        )
        db.session.add(application)
        db.session.commit()


def test_account_page_shows_delete_form(client):
    user_id = create_user(client)
    login(client, user_id)

    response = client.get("/account")

    assert response.status_code == 200
    assert 'name="password"' in response.text
    assert "Delete account" in response.text
    assert "<details" in response.text
    assert "<summary" in response.text
    assert 'onclick="return confirm(' not in response.text
    assert "<details" in response.text
    assert "<summary" in response.text
    assert 'onclick="return confirm(' not in response.text


def test_account_links_to_api_key_management(client):
    user_id = create_user(client)
    login(client, user_id)

    response = client.get("/account")

    assert 'href="/account/api-key"' in response.text
    assert client.get("/account/api-key").status_code == 200


def test_api_documentation_page_is_public_and_includes_agent_examples(client):
    response = client.get("/api-docs")

    assert response.status_code == 200
    assert response.mimetype == "text/html"
    assert '<h1 class="page-heading">API docs</h1>' in response.text
    assert '<h2 class="section-title">Commands</h2>' in response.text
    assert "Authentication" not in response.text
    assert "Base URL:" not in response.text
    assert "Authorization" in response.text
    assert "Bearer" in response.text
    assert "https://japp-tracker.duckdns.org/" in response.text
    assert 'api_request("POST"' in response.text
    assert 'api_request("PATCH"' in response.text
    assert 'api_request("DELETE"' in response.text
    assert "AI agents" in response.text


def test_api_key_documentation_link_appears_only_in_the_intro_paragraph(client):
    user_id = create_user(client)
    login(client, user_id)

    response = client.get("/account/api-key")

    assert "Learn how to use API" in response.text
    assert '<a href="/api-docs">here</a>' in response.text
    assert response.text.count('href="/api-docs"') == 1


def test_api_key_page_groups_key_details_and_form_fields(client):
    user_id = create_user(client)
    login(client, user_id)
    client.post(
        "/account/api-key", data={"name": "Agent", "password": "correct-password"}
    )

    response = client.get("/account/api-key")

    assert '<section class="panel panel-spacious"' in response.text
    assert 'aria-labelledby="api-key-details-heading"' in response.text
    assert 'id="api-key-details-heading"' in response.text
    assert 'class="api-key-detail"' in response.text
    assert 'class="form-field api-key-form-field"' in response.text
    assert 'class="button button-primary mt-5"' in response.text


def test_create_api_key_is_shown_once(client):
    user_id = create_user(client)
    login(client, user_id)
    response = client.post(
        "/account/api-key",
        data={"name": "Agent", "password": "correct-password"},
    )
    assert response.status_code == 200
    assert "Copy this key" in response.text
    match = re.search(r"japp_[A-Za-z0-9_-]{30,}", response.text)
    assert match is not None
    secret = match.group()
    later = client.get("/account/api-key")
    assert secret not in later.text
    assert "Agent" in later.text


def test_replace_key_requires_confirmation_and_password(client):
    user_id = create_user(client)
    login(client, user_id)
    first = client.post(
        "/account/api-key", data={"name": "First", "password": "correct-password"}
    )
    match = re.search(r"japp_[A-Za-z0-9_-]{30,}", first.text)
    assert match is not None
    secret = match.group()
    denied = client.post(
        "/account/api-key",
        data={"name": "Second", "password": "wrong", "replace": "yes"},
    )
    assert "Incorrect password." in denied.text
    unconfirmed = client.post(
        "/account/api-key", data={"name": "Second", "password": "correct-password"}
    )
    assert "Confirm replacement" in unconfirmed.text
    replaced = client.post(
        "/account/api-key",
        data={"name": "Second", "password": "correct-password", "replace": "yes"},
    )
    assert "Copy this key" in replaced.text
    assert secret not in replaced.text
    assert "Second" in client.get("/account/api-key").text


def test_revoke_key_requires_password(client):
    user_id = create_user(client)
    login(client, user_id)
    client.post(
        "/account/api-key", data={"name": "Agent", "password": "correct-password"}
    )
    wrong = client.post(
        "/account/api-key/revoke", data={"password": "wrong"}, follow_redirects=True
    )
    assert "Incorrect password." in wrong.text
    assert "Active" in wrong.text
    revoked = client.post(
        "/account/api-key/revoke",
        data={"password": "correct-password"},
        follow_redirects=True,
    )
    assert "Revoked" in revoked.text


def test_key_expires_after_90_days_and_is_hashed(client):
    user_id = create_user(client)
    login(client, user_id)
    response = client.post(
        "/account/api-key", data={"name": "Agent", "password": "correct-password"}
    )
    match = re.search(r"japp_[A-Za-z0-9_-]{30,}", response.text)
    assert match is not None
    secret = match.group()
    assert response.headers["Cache-Control"] == "no-store"
    with client.application.app_context():
        key = db.session.get_one(ApiKey, user_id)
        assert key.secret_hash != secret
        assert key.expires_at - key.created_at == timedelta(days=90)
        key.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        db.session.commit()
    assert "Expired" in client.get("/account/api-key").text


def test_delete_account_removes_api_key(client):
    user_id = create_user(client)
    login(client, user_id)
    client.post(
        "/account/api-key", data={"name": "Agent", "password": "correct-password"}
    )
    client.post("/account/delete", data={"password": "correct-password"})
    with client.application.app_context():
        assert db.session.get(ApiKey, user_id) is None


def test_key_actions_require_csrf():
    class CsrfConfig(TestConfig):
        WTF_CSRF_ENABLED = True

    app = create_app(CsrfConfig)
    with app.app_context():
        db.create_all()
        client = app.test_client()
        user_id = create_user(client)
        login(client, user_id)
        for path, data in (
            ("/account/api-key", {"name": "Agent", "password": "correct-password"}),
            ("/account/api-key/revoke", {"password": "correct-password"}),
        ):
            assert client.post(path, data=data).status_code == 400
        db.drop_all()


def test_delete_account_rejects_incorrect_password(client):
    user_id = create_user(client)
    login(client, user_id)

    response = client.post(
        "/account/delete",
        data={"password": "wrong-password"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert "Incorrect password." in response.text
    assert 'role="alert"' in response.text
    with client.application.app_context():
        assert db.session.get(User, user_id) is not None


def test_delete_account_removes_user_and_applications(client):
    user_id = create_user(client)
    add_application(client, user_id)
    login(client, user_id)

    response = client.post(
        "/account/delete",
        data={"password": "correct-password"},
        follow_redirects=True,
    )

    assert response.status_code == 200
    assert "Account deleted." in response.text
    with client.application.app_context():
        assert db.session.get(User, user_id) is None
        assert (
            db.session.execute(
                db.select(JobApplication).filter_by(user_id=user_id)
            ).scalar_one_or_none()
            is None
        )


def test_delete_account_logs_user_out(client):
    user_id = create_user(client)
    login(client, user_id)

    client.post(
        "/account/delete",
        data={"password": "correct-password"},
    )

    response = client.get("/account")

    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_delete_account_requires_authentication(client):
    response = client.post(
        "/account/delete",
        data={"password": "correct-password"},
    )

    assert response.status_code == 302
    assert "/login" in response.headers["Location"]
