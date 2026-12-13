import re
import uuid
from datetime import UTC, datetime, timedelta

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


def test_application_card_shows_dates_and_links_to_details(client):
    user_id, application_id = create_application(client)
    with client.application.app_context():
        application = db.session.get_one(JobApplication, application_id)
        application.created_at = datetime(2026, 1, 1, tzinfo=UTC)
        application.updated_at = datetime(2026, 2, 1, tzinfo=UTC)
        db.session.commit()
    login(client, user_id)

    response = client.get("/applications")

    assert response.status_code == 200
    assert f'href="/applications/{application_id}"' in response.text
    assert "View application" in response.text
    assert "Created" in response.text and "2026-01-01" in response.text
    assert "Last updated" in response.text and "2026-02-01" in response.text
    assert f"/applications/{application_id}/edit" not in response.text
    assert f"/applications/{application_id}/delete" not in response.text


def test_archive_checkbox_moves_the_application_and_preserves_list_context(
    client, monkeypatch
):
    user_id, application_id = create_application(
        client, name="Platform Engineer", stage="Interview"
    )
    _, unarchived_id = create_application(client, owner_id=user_id, stage="Draft")
    with client.application.app_context():
        application = db.session.get_one(JobApplication, application_id)
        application.salary_min = 75000
        application.created_at = datetime(2026, 1, 1, tzinfo=UTC)
        application.updated_at = datetime(2026, 1, 2, tzinfo=UTC)
        db.session.commit()
    login(client, user_id)
    monkeypatch.setitem(client.application.config, "WTF_CSRF_ENABLED", True)
    path = f"/applications/{application_id}"
    filters = "q=Platform&stage=Interview&salary_min=50000&sort=updated_desc"
    detail = client.get(f"{path}?{filters}")
    form = detail.text.split(f'action="{path}/archive?', 1)[1].split("</form>", 1)[0]
    token = re.search(r'name="csrf_token" type="hidden" value="([^"]+)"', form)
    assert token is not None
    assert 'type="checkbox"' in form
    assert "checked" not in form

    assert client.post(f"{path}/archive", data={"archived": "true"}).status_code == 400
    assert client.get(f"{path}/archive").status_code == 405
    assert (
        client.post(
            f"{path}/archive",
            data={"csrf_token": token.group(1), "archived": "invalid"},
        ).status_code
        == 400
    )
    response = client.post(
        f"{path}/archive?{filters}",
        data={"csrf_token": token.group(1), "archived": "true"},
    )
    assert response.headers["Location"] == f"{path}?{filters}"
    detail = client.get(response.headers["Location"])
    assert "Application archived." in detail.text
    assert f'href="/applications?{filters.replace("&", "&amp;")}"' in detail.text
    assert re.search(r'<input[^>]*\bchecked\b[^>]*name="archived"', detail.text)
    with client.application.app_context():
        application = db.session.get_one(JobApplication, application_id)
        assert application.updated_at.date() > datetime(2026, 1, 2).date()

    normal_list = client.get("/applications")
    assert f"application-{application_id}-title" not in normal_list.text
    assert f"application-{unarchived_id}-title" in normal_list.text
    assert 'value="Interview"' not in normal_list.text
    assert 'name="archived" value="true"' in normal_list.text

    archived_list = client.get(f"/applications?{filters}&archived=true")
    assert f"application-{application_id}-title" in archived_list.text
    assert f"application-{unarchived_id}-title" not in archived_list.text
    assert 'value="Draft"' not in archived_list.text
    assert 'name="archived" value="false"' in archived_list.text
    assert 'href="/applications?archived=true">Clear filters' in archived_list.text

    archived_context = f"{filters}&archived=true"
    response = client.post(
        f"{path}/archive?{archived_context}", data={"csrf_token": token.group(1)}
    )
    assert response.headers["Location"] == f"{path}?{archived_context}"
    assert "Application unarchived." in client.get(response.headers["Location"]).text
    assert f"application-{application_id}-title" in client.get("/applications").text
    with client.application.app_context():
        application = db.session.get_one(JobApplication, application_id)
        assert application.archived is False
        assert application.stage == "Interview"
        assert application.salary_min == 75000
        assert application.created_at.date().isoformat() == "2026-01-01"
        assert application.updated_at.date() > application.created_at.date()


def test_cannot_archive_another_users_application(client):
    _, application_id = create_application(client)
    other_user_id, _ = create_application(client)
    login(client, other_user_id)

    response = client.post(
        f"/applications/{application_id}/archive", data={"archived": "true"}
    )

    assert response.status_code == 404
    with client.application.app_context():
        assert db.session.get_one(JobApplication, application_id).archived is False


@pytest.mark.parametrize(
    ("sort", "expected_order"),
    [
        ("salary_desc", ["Earlier update", "Oldest created", "Recently updated"]),
        ("salary_asc", ["Oldest created", "Earlier update", "Recently updated"]),
        ("updated_desc", ["Recently updated", "Oldest created", "Earlier update"]),
        ("updated_asc", ["Earlier update", "Oldest created", "Recently updated"]),
        ("created_desc", ["Recently updated", "Earlier update", "Oldest created"]),
        ("created_asc", ["Oldest created", "Earlier update", "Recently updated"]),
    ],
)
def test_applications_sort_options(client, sort, expected_order):
    user_id, oldest_id = create_application(client, name="Oldest created")
    _, earlier_id = create_application(client, owner_id=user_id, name="Earlier update")
    _, recent_id = create_application(client, owner_id=user_id, name="Recently updated")
    base_time = datetime(2026, 1, 1, tzinfo=UTC)
    with client.application.app_context():
        db.session.get_one(JobApplication, oldest_id).salary_min = 50000
        db.session.get_one(JobApplication, earlier_id).salary_min = 150000
        for application_id, created_days_ago, updated_days_ago in (
            (oldest_id, 3, 2),
            (earlier_id, 2, 3),
            (recent_id, 1, 1),
        ):
            application = db.session.get_one(JobApplication, application_id)
            application.created_at = base_time - timedelta(days=created_days_ago)
            application.updated_at = base_time - timedelta(days=updated_days_ago)
        db.session.commit()
    login(client, user_id)

    response = client.get(f"/applications?sort={sort}")

    assert response.status_code == 200
    positions = [response.text.index(name) for name in expected_order]
    assert positions == sorted(positions)
    assert f'value="{sort}" selected' in response.text


def test_applications_default_to_newest_created_first(client):
    user_id, oldest_id = create_application(client, name="Oldest")
    _, newest_id = create_application(client, owner_id=user_id, name="Newest")
    with client.application.app_context():
        db.session.get_one(JobApplication, oldest_id).created_at = datetime(
            2026, 1, 1, tzinfo=UTC
        )
        db.session.get_one(JobApplication, newest_id).created_at = datetime(
            2026, 1, 2, tzinfo=UTC
        )
        db.session.commit()
    login(client, user_id)

    response = client.get("/applications")

    assert response.text.index("Newest") < response.text.index("Oldest")
    assert 'value="created_desc" selected' in response.text


def test_sort_ties_fall_back_to_newest_created_first(client):
    user_id, oldest_id = create_application(client, name="Older application")
    _, newest_id = create_application(
        client, owner_id=user_id, name="Newer application"
    )
    matching_update = datetime(2026, 1, 1, tzinfo=UTC)
    with client.application.app_context():
        db.session.get_one(JobApplication, oldest_id).updated_at = matching_update
        db.session.get_one(JobApplication, newest_id).updated_at = matching_update
        db.session.get_one(JobApplication, oldest_id).created_at = datetime(
            2025, 1, 1, tzinfo=UTC
        )
        db.session.get_one(JobApplication, newest_id).created_at = datetime(
            2025, 1, 2, tzinfo=UTC
        )
        db.session.commit()
    login(client, user_id)

    response = client.get("/applications?sort=updated_desc")

    assert response.text.index("Newer application") < response.text.index(
        "Older application"
    )


def test_sort_preserves_existing_filters_and_is_carried_to_application_links(client):
    user_id, application_id = create_application(client)
    with client.application.app_context():
        application = db.session.get_one(JobApplication, application_id)
        application.salary_min = 75000
        application.salary_max = 100000
        db.session.commit()
    login(client, user_id)

    response = client.get(
        "/applications?q=Developer&stage=0.%20Draft&salary_min=50000"
        "&salary_max=150000&sort=salary_asc"
    )

    assert response.status_code == 200
    assert 'value="Developer"' in response.text
    assert 'value="0. Draft" selected' in response.text
    assert 'value="50000"' in response.text
    assert 'value="150000"' in response.text
    assert (
        f'href="/applications/{application_id}?q=Developer&amp;stage=0.+Draft'
        '&amp;salary_min=50000&amp;salary_max=150000&amp;sort=salary_asc"'
    ) in response.text


def test_invalid_sort_falls_back_to_default(client):
    user_id, _ = create_application(client)
    login(client, user_id)

    response = client.get("/applications?sort=salary_column")

    assert response.status_code == 200
    assert 'value="created_desc" selected' in response.text
    assert "salary_column" not in response.text


def test_applications_stage_filter_lists_and_filters_owned_stages(client):
    user_id, draft_id = create_application(client, stage="0. Draft")
    _, applied_id = create_application(client, owner_id=user_id, stage="1. Applied")
    other_user_id, _ = create_application(client, stage="2. Interview")
    login(client, user_id)

    response = client.get("/applications?stage=1.%20Applied")

    assert response.status_code == 200
    assert f"/applications/{draft_id}" not in response.text
    assert f'href="/applications/{applied_id}?stage=1.+Applied"' in response.text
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


@pytest.mark.parametrize(
    ("salary_min", "salary_max", "query", "expected"),
    [
        (100000, 120000, "?salary_min=120000", True),
        (100000, 120000, "?salary_min=120001", False),
        (100000, 120000, "?salary_max=100000", True),
        (100000, 120000, "?salary_max=99999", False),
        (None, 120000, "?salary_min=110000", True),
        (100000, None, "?salary_max=110000", True),
        (None, None, "?salary_min=0", False),
    ],
)
def test_salary_filter_returns_overlapping_applications(
    client, salary_min, salary_max, query, expected
):
    user_id, application_id = create_application(client)
    with client.application.app_context():
        application = db.session.get_one(JobApplication, application_id)
        application.salary_min = salary_min
        application.salary_max = salary_max
        application.name = f"Salary case {salary_min} {salary_max}"
        db.session.commit()
    login(client, user_id)

    response = client.get(f"/applications{query}")

    assert response.status_code == 200
    assert (f"Salary case {salary_min} {salary_max}" in response.text) is expected


def test_malformed_salary_filter_keeps_other_valid_salary_filter(client):
    user_id, application_id = create_application(client)
    with client.application.app_context():
        application = db.session.get_one(JobApplication, application_id)
        application.salary_min = 100000
        application.salary_max = 120000
        db.session.commit()
    login(client, user_id)

    response = client.get("/applications?salary_min=not-a-number&salary_max=110000")

    assert response.status_code == 200
    assert "Developer" in response.text
    assert "Enter a valid minimum salary." in response.text


def test_reversed_salary_filter_is_ignored_and_reports_validation(client):
    user_id, matching_id = create_application(client)
    with client.application.app_context():
        matching = db.session.get_one(JobApplication, matching_id)
        matching.name = "Platform Engineer"
        matching.salary_min = 100000
        matching.salary_max = 130000
        db.session.commit()
        _, other_id = create_application(client, owner_id=user_id)
        other = db.session.get_one(JobApplication, other_id)
        other.name = "Designer"
        other.salary_min = 100000
        other.salary_max = 130000
        db.session.commit()
    login(client, user_id)

    response = client.get("/applications?salary_min=140000&salary_max=120000")

    assert response.status_code == 200
    assert "Platform Engineer" in response.text
    assert "Designer" in response.text
    assert "Minimum salary cannot exceed maximum salary." in response.text


def test_salary_filter_never_returns_another_users_applications(client):
    user_id, own_id = create_application(client)
    other_user_id, other_id = create_application(client)
    with client.application.app_context():
        own = db.session.get_one(JobApplication, own_id)
        own.salary_min = 90000
        own.salary_max = 120000
        other = db.session.get_one(JobApplication, other_id)
        other.user_id = other_user_id
        other.salary_min = 90000
        other.salary_max = 120000
        other.name = "Private role"
        db.session.commit()
    login(client, user_id)

    response = client.get("/applications?salary_min=100000")

    assert response.status_code == 200
    assert "Developer" in response.text
    assert "Private role" not in response.text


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
        application = db.session.get_one(JobApplication, application_id)
        assert application.name == "Senior Developer"
    assert application.stage == "1. Applied"


@pytest.mark.parametrize("salary_field", ["salary_min", "salary_max"])
def test_create_rejects_salary_above_database_integer_range(
    client, monkeypatch, salary_field
):
    user_id, _ = create_application(client)
    login(client, user_id)
    monkeypatch.setattr(db.session, "commit", lambda: None)
    form_data = {
        "name": "Platform Engineer",
        "company": "Acme",
        "description": "Build platforms",
        "salary_min": "",
        "salary_max": "",
        "stage": "1. Applied",
    }
    form_data[salary_field] = "2147483648"

    response = client.post("/applications/new", data=form_data)

    assert response.status_code == 200
    assert "Number must be between 0 and 2147483647." in response.text
    assert response.text.count('max="2147483647"') == 2
    with client.application.app_context():
        assert (
            db.session.execute(
                db.select(JobApplication).filter_by(
                    user_id=user_id,
                    name="Platform Engineer",
                )
            ).scalar_one_or_none()
            is None
        )


@pytest.mark.parametrize("salary_field", ["salary_min", "salary_max"])
def test_edit_rejects_salary_above_database_integer_range(
    client, monkeypatch, salary_field
):
    user_id, application_id = create_application(client)
    login(client, user_id)
    monkeypatch.setattr(db.session, "commit", lambda: None)
    form_data = {
        "name": "Platform Engineer",
        "company": "Acme",
        "description": "Build platforms",
        "salary_min": "",
        "salary_max": "",
        "stage": "1. Applied",
    }
    form_data[salary_field] = "2147483648"

    response = client.post(f"/applications/{application_id}/edit", data=form_data)

    assert response.status_code == 200
    assert "Number must be between 0 and 2147483647." in response.text
    assert response.text.count('max="2147483647"') == 2
    with client.application.app_context():
        application = db.session.get_one(JobApplication, application_id)
        assert application.name == "Developer"
        assert application.salary_min is None
        assert application.salary_max is None


def test_edit_form_is_prefilled_for_owned_application(client):
    user_id, application_id = create_application(client)
    login(client, user_id)

    response = client.get(f"/applications/{application_id}/edit")

    assert response.status_code == 200
    assert 'value="Developer"' in response.text
    assert "Save changes" in response.text
    assert "Delete application" not in response.text


def test_application_details_show_saved_fields_and_delete_confirmation(client):
    user_id, application_id = create_application(client)
    with client.application.app_context():
        application = db.session.get_one(JobApplication, application_id)
        application.salary_min = 75000
        application.salary_max = 100000
        db.session.commit()
    login(client, user_id)

    response = client.get(f"/applications/{application_id}")

    assert response.status_code == 200
    assert response.mimetype == "text/html"
    for text in (
        "Developer",
        "Example",
        "0. Draft",
        "Build things",
        "$75000 – $100000",
        "Created",
        "Last updated",
        "Edit application",
    ):
        assert text in response.text
    assert f'href="/applications/{application_id}/edit"' in response.text
    assert "Delete application" in response.text
    assert "<details" in response.text
    assert "<summary" in response.text
    assert f'action="/applications/{application_id}/delete"' in response.text
    assert "Confirm deletion" in response.text


def test_details_edit_cancel_and_delete_preserve_list_filters(client):
    user_id, application_id = create_application(client)
    login(client, user_id)
    filters = (
        "q=Engineer&stage=0.+Draft&salary_min=50000&salary_max=150000&sort=salary_asc"
    )
    html_filters = filters.replace("&", "&amp;")
    detail_path = f"/applications/{application_id}"

    detail_response = client.get(f"{detail_path}?{filters}")
    assert detail_response.status_code == 200
    assert "Back to applications" in detail_response.text
    assert f'href="/applications?{html_filters}"' in detail_response.text
    assert f'href="{detail_path}/edit?{html_filters}"' in detail_response.text
    assert f'action="{detail_path}/delete?{html_filters}"' in detail_response.text

    edit_response = client.get(f"{detail_path}/edit?{filters}")
    assert edit_response.status_code == 200
    assert f'href="{detail_path}?{html_filters}"' in edit_response.text

    delete_response = client.post(f"{detail_path}/delete?{filters}")

    assert delete_response.status_code == 302
    assert delete_response.headers["Location"] == f"/applications?{filters}"
    list_response = client.get(delete_response.headers["Location"])
    assert 'value="0. Draft" selected' in list_response.text
    assert client.get(detail_path).status_code == 404
    with client.application.app_context():
        assert db.session.get(JobApplication, application_id) is None


@pytest.mark.parametrize(("authenticated", "status"), [(False, 302), (True, 404)])
def test_application_details_require_login_and_ownership(client, authenticated, status):
    _, application_id = create_application(client)
    if authenticated:
        other_user_id, _ = create_application(client)
        login(client, other_user_id)

    assert client.get(f"/applications/{application_id}").status_code == status


def test_delete_confirmation_submits_a_valid_csrf_token(client, monkeypatch):
    user_id, application_id = create_application(client)
    login(client, user_id)
    monkeypatch.setitem(client.application.config, "WTF_CSRF_ENABLED", True)
    detail_path = f"/applications/{application_id}"

    detail = client.get(detail_path)
    assert detail.cache_control.no_store
    delete_form = detail.text.split(f'action="{detail_path}/delete"', 1)[1]
    token = re.search(
        r'name="csrf_token" type="hidden" value="([^"]+)"',
        delete_form.split("</form>", 1)[0],
    )
    assert token is not None
    assert client.post(f"{detail_path}/delete").status_code == 400
    assert client.get(detail_path).status_code == 200
    response = client.post(f"{detail_path}/delete", data={"csrf_token": token.group(1)})
    assert response.status_code == 302
    assert client.get(detail_path).status_code == 404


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
        application = db.session.get_one(JobApplication, application_id)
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
        application = db.session.get_one(JobApplication, application_id)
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


def test_combined_filters_narrow_applications_with_and_semantics(client):
    user_id, match_id = create_application(
        client, name="Platform Engineer", company="Acme", stage="1. Applied"
    )
    with client.application.app_context():
        matching = db.session.get_one(JobApplication, match_id)
        matching.salary_min = 100000
        matching.salary_max = 120000
        db.session.commit()
    create_application(client, name="Platform Engineer", stage="0. Draft")
    create_application(client, name="Designer", stage="1. Applied")
    login(client, user_id)

    response = client.get(
        "/applications?q=platform&stage=1.%20Applied&salary_min=90000&salary_max=130000"
    )

    assert response.status_code == 200
    assert "1 matching application" in response.text
    assert 'value="platform"' in response.text
    assert 'value="90000"' in response.text
    assert 'value="130000"' in response.text
    assert (
        'href="/applications/new?q=platform&amp;stage=1.+Applied&amp;salary_min=90000&amp;salary_max=130000"'
        in response.text
    )
    assert (
        f'href="/applications/{match_id}?q=platform&amp;stage=1.+Applied&amp;salary_min=90000&amp;salary_max=130000"'
        in response.text
    )


def test_combined_filter_no_matches_have_clear_filters_action(client):
    user_id, _ = create_application(client)
    login(client, user_id)

    response = client.get("/applications?q=missing&stage=Never")

    assert response.status_code == 200
    assert "No applications match your search and stage." in response.text
    assert 'href="/applications"' in response.text


def test_clear_filters_removes_every_filter_parameter(client):
    user_id, _ = create_application(client)
    login(client, user_id)

    response = client.get(
        "/applications?q=missing&stage=Never&salary_min=90000&salary_max=120000"
    )

    assert response.status_code == 200
    assert 'href="/applications"' in response.text


def test_salary_only_zero_result_has_distinct_state_and_clear_action(client):
    user_id, _ = create_application(client)
    login(client, user_id)

    response = client.get("/applications?salary_min=90000")

    assert response.status_code == 200
    assert "No applications match these filters." in response.text
    assert "No applications yet." not in response.text
    assert 'href="/applications"' in response.text


def test_successful_create_preserves_list_query_context(client, monkeypatch):
    user_id, _ = create_application(client)
    login(client, user_id)
    monkeypatch.setattr(db.session, "commit", lambda: None)

    response = client.post(
        "/applications/new?q=platform&stage=1.%20Applied&salary_min=90000&salary_max=130000",
        data={
            "name": "Platform Engineer",
            "company": "Acme",
            "description": "Build platforms",
            "salary_min": "90000",
            "salary_max": "130000",
            "stage": "1. Applied",
        },
        follow_redirects=False,
    )

    assert response.status_code == 302
    assert response.headers["Location"] == (
        "/applications?q=platform&stage=1.+Applied&salary_min=90000&salary_max=130000"
    )


def test_successful_edit_returns_to_details_with_list_query_context(client):
    user_id, application_id = create_application(client)
    login(client, user_id)

    response = client.post(
        f"/applications/{application_id}/edit?q=platform&stage=1.%20Applied&salary_min=90000&salary_max=130000",
        data={
            "name": "Platform Engineer",
            "company": "Acme",
            "description": "Build platforms",
            "salary_min": "90000",
            "salary_max": "130000",
            "stage": "1. Applied",
        },
    )

    assert response.status_code == 302
    assert response.headers["Location"] == (
        f"/applications/{application_id}?q=platform&stage=1.+Applied"
        "&salary_min=90000&salary_max=130000"
    )
    assert "Platform Engineer" in client.get(response.headers["Location"]).text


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
