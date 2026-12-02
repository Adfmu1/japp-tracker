import io
import json
import logging
import uuid

from flask import abort
from sqlalchemy.exc import IntegrityError

from app import create_app
from app.models import User, db
from app.observability import JsonLogFormatter


class TestConfig:
    SECRET_KEY = "test-secret-key-that-is-at-least-32-characters"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    TESTING = True
    PROPAGATE_EXCEPTIONS = False
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = False
    RATELIMIT_STORAGE_URI = "memory://"


class LogRecordCapture(logging.Handler):
    def __init__(self):
        super().__init__()
        self.records = []

    def emit(self, record):
        self.records.append(record)


def test_unhandled_error_logs_json_with_request_context_and_returns_request_id():
    app = create_app(TestConfig)

    @app.get("/test-failure")
    def test_failure():
        raise RuntimeError("private exception detail")

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonLogFormatter())
    app.logger.addHandler(handler)
    records = LogRecordCapture()
    app.logger.addHandler(records)

    try:
        with app.test_client() as client:
            response = client.get("/test-failure")
    finally:
        app.logger.removeHandler(handler)
        app.logger.removeHandler(records)

    assert response.status_code == 500
    request_id = response.headers["X-Request-ID"]
    record = next(
        entry
        for entry in records.records
        if getattr(entry, "request_event", None) == "server_error"
    )
    assert record.user_id == "anonymous"
    assert record.method == "GET"
    assert record.endpoint == "test_failure"
    assert record.status_code == 500
    assert record.request_id == request_id
    assert record.exception_type == "RuntimeError"
    assert record.exc_info is None

    entry = json.loads(stream.getvalue())
    assert entry["request_event"] == "server_error"
    assert entry["exception_type"] == "RuntimeError"
    assert "private exception detail" not in stream.getvalue()


def test_successful_request_has_request_id_without_failure_log():
    app = create_app(TestConfig)
    assert app.logger.propagate is False
    assert app.logger.handlers
    assert all(
        isinstance(handler.formatter, JsonLogFormatter)
        for handler in app.logger.handlers
    )
    records = LogRecordCapture()
    app.logger.addHandler(records)

    try:
        with app.test_client() as client:
            first_response = client.get("/healthz")
            second_response = client.get("/healthz")
    finally:
        app.logger.removeHandler(records)

    first_id = uuid.UUID(first_response.headers["X-Request-ID"])
    second_id = uuid.UUID(second_response.headers["X-Request-ID"])
    assert first_response.status_code == 200
    assert second_response.status_code == 200
    assert first_id != second_id
    assert not any(getattr(record, "request_event", None) for record in records.records)


def test_rate_limit_logs_warning_with_request_context():
    app = create_app(TestConfig)

    @app.get("/test-rate-limit")
    def test_rate_limit():
        abort(429)

    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonLogFormatter())
    app.logger.addHandler(handler)
    records = LogRecordCapture()
    app.logger.addHandler(records)

    try:
        with app.test_client() as client:
            response = client.get("/test-rate-limit")
    finally:
        app.logger.removeHandler(handler)
        app.logger.removeHandler(records)

    record = next(
        entry
        for entry in records.records
        if getattr(entry, "request_event", None) == "rate_limit_exceeded"
    )
    assert response.status_code == 429
    assert record.user_id == "anonymous"
    assert record.method == "GET"
    assert record.endpoint == "test_rate_limit"
    assert record.status_code == 429
    assert record.request_id == response.headers["X-Request-ID"]

    entry = json.loads(stream.getvalue())
    assert entry["request_event"] == "rate_limit_exceeded"
    assert "remote_addr" not in entry


def test_database_write_failure_logs_event_and_authenticated_user(monkeypatch):
    app = create_app(TestConfig)
    with app.app_context():
        db.create_all()
        user = User(
            id=uuid.uuid4(),
            username="test-user",
            email="test@example.com",
            password_hash="not-used",
        )
        db.session.add(user)
        db.session.commit()
        user_id = str(user.id)

    def fail_commit():
        raise IntegrityError("insert statement", {}, Exception("private detail"))

    monkeypatch.setattr(db.session, "commit", fail_commit)
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonLogFormatter())
    app.logger.addHandler(handler)
    records = LogRecordCapture()
    app.logger.addHandler(records)

    try:
        with app.test_client() as client:
            with client.session_transaction() as session:
                session["_user_id"] = user_id
                session["_fresh"] = True
            response = client.post(
                "/applications/new",
                data={
                    "name": "Engineer",
                    "company": "Example",
                    "description": "",
                    "salary_min": "",
                    "salary_max": "",
                    "stage": "0. Draft",
                },
            )
    finally:
        app.logger.removeHandler(handler)
        app.logger.removeHandler(records)
        with app.app_context():
            db.session.rollback()
            db.drop_all()

    record = next(
        entry
        for entry in records.records
        if getattr(entry, "request_event", None) == "application_create_failed"
    )
    assert response.status_code == 200
    assert record.user_id == user_id
    assert record.method == "POST"
    assert record.endpoint == "applications.create"
    assert record.status_code == 200
    assert record.exception_type == "IntegrityError"
    assert record.exc_info is None

    entry = json.loads(stream.getvalue())
    assert entry["request_event"] == "application_create_failed"
    assert entry["request_id"] == response.headers["X-Request-ID"]
    assert "private detail" not in stream.getvalue()
