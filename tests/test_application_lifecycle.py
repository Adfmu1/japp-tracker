import uuid

import pytest
from sqlalchemy.exc import SQLAlchemyError

from app.application_lifecycle import (
    ApplicationNotFound,
    InvalidApplication,
    archive_application,
    create_application,
    delete_application,
    update_application,
)
from app.models import JobApplication, User, db


@pytest.fixture
def owner(app):
    with app.app_context():
        user = User(
            id=uuid.uuid4(),
            username=f"user-{uuid.uuid4()}",
            email=f"{uuid.uuid4()}@example.com",
            password_hash="unused",
        )
        db.session.add(user)
        db.session.commit()
        yield user.id


@pytest.fixture
def app():
    from app import create_app

    class TestConfig:
        SECRET_KEY = "test-secret-key-that-is-at-least-32-characters"
        SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
        SQLALCHEMY_TRACK_MODIFICATIONS = False
        TESTING = True
        WTF_CSRF_ENABLED = False
        RATELIMIT_ENABLED = False
        RATELIMIT_STORAGE_URI = "memory://"

    application = create_app(TestConfig)
    with application.app_context():
        db.create_all()
        yield application
        db.session.remove()
        db.drop_all()


def test_create_normalizes_fields_and_applies_defaults(app, owner):
    with app.app_context():
        application = create_application(
            owner,
            {"name": "  Engineer  ", "company": " Example ", "stage": " Interview "},
        )

        assert application.name == "Engineer"
        assert application.company == "Example"
        assert application.stage == "Interview"
        assert application.description == ""
        assert application.archived is False
        assert db.session.get_one(JobApplication, application.id) is application


def test_create_rejects_invalid_values_without_saving(app, owner):
    with app.app_context():
        with pytest.raises(InvalidApplication):
            create_application(
                owner, {"name": "Engineer", "company": "Example", "salary_min": -1}
            )

        assert (
            db.session.scalar(db.select(db.func.count()).select_from(JobApplication))
            == 0
        )


def test_failed_save_rolls_back_the_database_session(app, owner, monkeypatch):
    with app.app_context():
        rollback = db.session.rollback
        rollback_called = False

        def fail_commit():
            raise SQLAlchemyError("write failed")

        def record_rollback():
            nonlocal rollback_called
            rollback_called = True
            rollback()

        monkeypatch.setattr(db.session, "commit", fail_commit)
        monkeypatch.setattr(db.session, "rollback", record_rollback)

        with pytest.raises(SQLAlchemyError, match="write failed"):
            create_application(owner, {"name": "Engineer", "company": "Example"})

        assert rollback_called


def test_partial_update_preserves_omitted_values_and_normalizes_input(app, owner):
    with app.app_context():
        application = create_application(
            owner,
            {
                "name": "Engineer",
                "company": "Example",
                "description": "Original",
                "salary_min": 100,
                "salary_max": 200,
                "stage": "Draft",
            },
        )

        updated = update_application(
            owner, application.id, {"stage": " Interview "}, partial=True
        )

        assert updated is application
        assert updated.stage == "Interview"
        assert updated.salary_min == 100
        assert updated.salary_max == 200
        assert updated.description == "Original"


def test_update_rejects_an_application_owned_by_another_user(app, owner):
    with app.app_context():
        other = User(
            id=uuid.uuid4(),
            username=f"user-{uuid.uuid4()}",
            email=f"{uuid.uuid4()}@example.com",
            password_hash="unused",
        )
        db.session.add(other)
        db.session.commit()
        application = create_application(
            other.id, {"name": "Engineer", "company": "Example"}
        )

        with pytest.raises(ApplicationNotFound):
            update_application(
                owner, application.id, {"stage": "Rejected"}, partial=True
            )


def test_archive_restore_preserves_application_data_and_delete_is_permanent(app, owner):
    with app.app_context():
        application = create_application(
            owner,
            {
                "name": "Engineer",
                "company": "Example",
                "description": "Keep these details",
                "salary_min": 100,
                "stage": "Interview",
            },
        )
        application_id = application.id

        archived = archive_application(owner, application_id, True)
        assert archived.archived is True
        assert archived.stage == "Interview"
        assert archived.description == "Keep these details"
        assert archived.salary_min == 100

        restored = archive_application(owner, application_id, False)
        assert restored.archived is False
        assert restored.stage == "Interview"

        delete_application(owner, application_id)
        assert db.session.get(JobApplication, application_id) is None
