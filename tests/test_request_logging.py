import json
import logging

from flask import current_app

from app import create_app
from app.models import db


class TestConfig:
    SECRET_KEY = "test-secret-key-that-is-at-least-32-characters"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    TESTING = True
    PROPAGATE_EXCEPTIONS = False
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    RATELIMIT_STORAGE_URI = "memory://"


def test_unhandled_error_logs_json_with_request_context_and_returns_request_id(
    caplog,
):
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()

    @app.get("/test-failure")
    def test_failure():
        raise RuntimeError("private exception detail")

    caplog.set_level(logging.ERROR, logger="app")

    with app.test_client() as client:
        response = client.get("/test-failure")

    assert response.status_code == 500
    request_id = response.headers["X-Request-ID"]
    record = next(
        entry
        for entry in caplog.records
        if getattr(entry, "request_event", None) == "server_error"
    )
    assert record.user_id == "anonymous"
    assert record.method == "GET"
    assert record.endpoint == "test_failure"
    assert record.status_code == 500
    assert record.request_id == request_id
    assert record.exception_type == "RuntimeError"
    assert record.exc_info is None

    with app.app_context():
        formatter = next(
            handler.formatter
            for handler in current_app.logger.handlers
            if handler.formatter is not None
        )
    entry = json.loads(formatter.format(record))
    assert entry["request_event"] == "server_error"
    assert entry["exception_type"] == "RuntimeError"
    assert "private exception detail" not in formatter.format(record)

    with app.app_context():
        db.drop_all()
