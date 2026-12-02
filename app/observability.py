import json
import logging
from datetime import UTC, datetime
from typing import Any

from flask import Flask, Response, current_app, g, has_request_context, request
from flask.logging import default_handler
from flask_login import current_user
from sqlalchemy.exc import SQLAlchemyError


class JsonLogFormatter(logging.Formatter):
    """Format application log records as JSON without exception details."""

    def format(self, record: logging.LogRecord) -> str:
        message = "Application error" if record.exc_info else record.getMessage()
        exception_type = getattr(record, "exception_type", None)
        if record.exc_info and record.exc_info[0] is not None:
            exception_type = record.exc_info[0].__name__

        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": message,
        }
        if exception_type:
            payload["exception_type"] = exception_type
        request_event = getattr(record, "request_event", None)
        if request_event:
            payload["request_event"] = request_event

        if has_request_context():
            payload.update(request_log_context())
            payload["status_code"] = getattr(record, "status_code", None)
        return json.dumps(payload, separators=(",", ":"), sort_keys=True)


def configure_json_logging(app: Flask) -> None:
    formatter = JsonLogFormatter()
    if not app.logger.handlers:
        app.logger.addHandler(default_handler)
    for handler in app.logger.handlers:
        handler.setFormatter(formatter)
    app.logger.propagate = False


def mark_request_failure(
    event: str,
    *,
    level: int = logging.ERROR,
    exception_type: str | None = None,
) -> None:
    g.request_failure = {
        "event": event,
        "level": level,
        "exception_type": exception_type,
    }


def log_request_failure(response: Response) -> Response:
    failure = g.get("request_failure")
    if failure is None and response.status_code >= 500:
        failure = {
            "event": "server_error",
            "level": logging.ERROR,
            "exception_type": g.get("unhandled_exception_type"),
        }

    if failure is not None:
        current_app.logger.log(
            failure["level"],
            failure["event"],
            extra={
                "request_event": failure["event"],
                "exception_type": failure["exception_type"],
                "status_code": response.status_code,
                **request_log_context(),
            },
        )
    return response


def request_log_context() -> dict[str, str | None]:
    if not has_request_context():
        return {}
    return {
        "request_id": g.get("request_id"),
        "user_id": _request_user_id(),
        "method": request.method,
        "endpoint": request.endpoint,
    }


def _request_user_id() -> str:
    try:
        if current_user.is_authenticated:
            return str(current_user.get_id())
    except (SQLAlchemyError, RuntimeError):
        # Logging must not turn a response into an error if auth lookup fails.
        return "anonymous"
    return "anonymous"
