from sqlalchemy.exc import OperationalError

from app import create_app
from app.config import get_database_url
from app.models import db


class TestConfig:
    SECRET_KEY = "test-secret-key-that-is-at-least-32-characters"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    TESTING = True
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    RATELIMIT_STORAGE_URI = "memory://"


def test_readyz_returns_success_when_database_is_available():
    app = create_app(TestConfig)

    with app.test_client() as client:
        response = client.get("/readyz")

    assert response.status_code == 200
    assert response.get_data(as_text=True) == "ready"


def test_readyz_returns_service_unavailable_when_database_is_unavailable(
    monkeypatch,
):
    app = create_app(TestConfig)

    def fail_connect():
        raise OperationalError("SELECT 1", {}, Exception("database unavailable"))

    with app.app_context():
        monkeypatch.setattr(db.engine, "connect", fail_connect)

    with app.test_client() as client:
        response = client.get("/readyz")

    assert response.status_code == 503
    assert response.get_data(as_text=True) == "not ready"


def test_healthz_remains_independent_of_database():
    app = create_app(TestConfig)

    with app.test_client() as client:
        response = client.get("/healthz")

    assert response.status_code == 200


def test_postgresql_urls_use_installed_psycopg2_driver(monkeypatch):
    monkeypatch.setenv("DB_URL", "postgresql://user:password@db:5432/app")

    assert get_database_url() == ("postgresql+psycopg2://user:password@db:5432/app")
