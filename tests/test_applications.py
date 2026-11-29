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
def client():
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        yield app.test_client()
        db.drop_all()


def create_application(
    client,
    *,
    owner_id=None,
    stage="0. Draft",
    name="Developer",
    company="Example",
    description="Build things",
):
    with client.application.app_context():
        owner = db.session.get(User, owner_id) if owner_id else None
        if owner is None:
            owner = User(
                id=uuid.uuid4(),
                username=f"user-{uuid.uuid4()}",
                email=f"{uuid.uuid4()}@example.com",
                password_hash="unused",
            )
            db.session.add(owner)
            db.session.flush()
        application = JobApplication(
            id=uuid.uuid4(),
            user_id=owner.id,
            name=name,
            company=company,
            description=description,
            stage=stage,
        )
        db.session.add(application)
        db.session.commit()
        return owner.id, application.id


def login(client, user_id):
    with client.session_transaction() as session:
        session["_user_id"] = str(user_id)
        session["_fresh"] = True


def test_applications_include_edit_link(client):
    user_id, application_id = create_application(client)
    login(client, user_id)

    response = client.get("/applications")

    assert response.status_code == 200
    assert f"/applications/{application_id}/edit" in response.text


def test_applications_stage_filter_lists_and_filters_owned_stages(client):
    user_id, draft_id = create_application(client, stage="0. Draft")
    _, applied_id = create_application(client, owner_id=user_id, stage="1. Applied")
    other_user_id, _ = create_application(client, stage="2. Interview")
    login(client, user_id)

    response = client.get("/applications?stage=1.%20Applied")

    assert response.status_code == 200
    assert f"/applications/{draft_id}/edit" not in response.text
    assert f"/applications/{applied_id}/edit" in response.text
    assert "0. Draft" in response.text
    assert "1. Applied" in response.text
    assert "2. Interview" not in response.text
    assert 'name="stage"' in response.text
    assert 'value="1. Applied" selected' in response.text
    assert f"user_id={other_user_id}" not in response.text


def test_applications_unknown_stage_has_empty_state_and_clear_filter(client):
    user_id, _ = create_application(client)
    login(client, user_id)

    response = client.get("/applications?stage=Never%20used")

    assert response.status_code == 200
    assert "No applications match this stage." in response.text
    assert 'href="/applications"' in response.text
    assert "No applications yet." not in response.text


def test_edit_updates_owned_application(client):
    user_id, application_id = create_application(client)
    login(client, user_id)

    response = client.post(
        f"/applications/{application_id}/edit",
        data={
            "name": "Senior Developer",
            "company": "New Example",
            "description": "Lead a team",
            "salary_min": "100000",
            "salary_max": "130000",
            "stage": "1. Applied",
        },
    )

    assert response.status_code == 302
    with client.application.app_context():
        application = db.session.get(JobApplication, application_id)
        assert application.name == "Senior Developer"
        assert application.stage == "1. Applied"


def test_edit_form_is_prefilled_for_owned_application(client):
    user_id, application_id = create_application(client)
    login(client, user_id)

    response = client.get(f"/applications/{application_id}/edit")

    assert response.status_code == 200
    assert 'value="Developer"' in response.text
    assert "Save changes" in response.text


def test_edit_rejects_application_owned_by_another_user(client):
    owner_id, application_id = create_application(client)
    other_user_id, _ = create_application(client)
    login(client, other_user_id)

    response = client.post(
        f"/applications/{application_id}/edit",
        data={
            "name": "Tampered",
            "company": "Example",
            "stage": "0. Draft",
        },
    )

    assert response.status_code == 404
    with client.application.app_context():
        application = db.session.get(JobApplication, application_id)
        assert application.user_id == owner_id
        assert application.name == "Developer"


def test_delete_removes_owned_application(client):
    user_id, application_id = create_application(client)
    login(client, user_id)

    response = client.post(f"/applications/{application_id}/delete")

    assert response.status_code == 302
    with client.application.app_context():
        assert db.session.get(JobApplication, application_id) is None


def test_delete_rejects_application_owned_by_another_user(client):
    owner_id, application_id = create_application(client)
    other_user_id, _ = create_application(client)
    login(client, other_user_id)

    response = client.post(f"/applications/{application_id}/delete")

    assert response.status_code == 404
    with client.application.app_context():
        application = db.session.get(JobApplication, application_id)
        assert application.user_id == owner_id


def test_search_matches_case_insensitive_partial_text_in_all_fields(client):
    user_id, _ = create_application(
        client,
        name="Principal Engineer",
        company="Acme Systems",
        description="Build distributed tools",
    )
    login(client, user_id)

    for query in ("ncipal eng", "ACME sys", "DISTRIBUTED"):
        response = client.get("/applications", query_string={"q": query})
        assert response.status_code == 200
        assert "Principal Engineer" in response.text
        assert 'name="q"' in response.text
        assert query in response.text


def test_search_shows_result_count_and_clear_action(client):
    user_id, _ = create_application(client)
    create_application(client, name="Designer", company="Studio")
    login(client, user_id)

    response = client.get("/applications", query_string={"q": "develop"})

    assert response.status_code == 200
    assert "1 application found" in response.text
    assert 'href="/applications"' in response.text
    assert "Developer" in response.text
    assert "Designer" not in response.text


def test_search_no_matches_has_distinct_message_and_clear_action(client):
    user_id, _ = create_application(client)
    login(client, user_id)

    response = client.get("/applications", query_string={"q": "missing"})

    assert response.status_code == 200
    assert "No applications match your search." in response.text
    assert "No applications yet." not in response.text
    assert 'href="/applications"' in response.text


def test_search_only_returns_signed_in_users_applications(client):
    user_id, _ = create_application(client, name="Private Engineer")
    create_application(client, name="Private Engineer")
    login(client, user_id)

    response = client.get("/applications", query_string={"q": "private"})

    assert response.status_code == 200
    assert response.text.count("Private Engineer") == 1


def test_search_treats_sql_wildcard_characters_as_literal_text(client):
    user_id, _ = create_application(client, name="100% Remote")
    create_application(client, name="1000 Remote")
    login(client, user_id)

    response = client.get("/applications", query_string={"q": "%"})

    assert response.status_code == 200
    assert "100% Remote" in response.text
    assert "1000 Remote" not in response.text
