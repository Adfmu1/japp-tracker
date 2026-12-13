import hashlib
import uuid
from datetime import UTC, datetime

from flask import Blueprint, current_app, g, jsonify, request, url_for
from flask_limiter.util import get_remote_address
from limits import parse
from sqlalchemy import func

from .. import application_lifecycle
from ..application_filters import (
    DEFAULT_SORT,
    SORT_OPTIONS,
    _application_query,
    _salary_filter,
    _sort_order,
)
from ..extensions import limiter
from ..models import ApiKey, JobApplication, db

bp = Blueprint("api", __name__, url_prefix="/api/v1")


def error(message, status):
    return jsonify(error={"message": message}), status


@bp.errorhandler(413)
def request_too_large(_error):
    return error("Request body is too large.", 413)


def limited(bucket, identifier):
    if not current_app.config.get("RATELIMIT_ENABLED", True):
        return False
    if (
        "memory://" in str(current_app.config.get("RATELIMIT_STORAGE_URI", ""))
        and not current_app.testing
        and not current_app.debug
    ):
        raise RuntimeError("Shared rate-limit storage is required")
    return not limiter.limiter.hit(parse("60 per minute"), bucket, str(identifier))


@bp.before_request
def authenticate():
    authorization = request.headers.get("Authorization", "")
    parts = authorization.split()
    token = parts[1] if len(parts) == 2 and parts[0].lower() == "bearer" else ""
    digest = hashlib.sha256(token.encode()).hexdigest() if token else ""
    try:
        key = (
            db.session.execute(
                db.select(ApiKey).filter_by(secret_hash=digest)
            ).scalar_one_or_none()
            if digest
            else None
        )
        now = datetime.now(UTC)
        expiry = key.expires_at.replace(tzinfo=UTC) if key else now
        if key is None or key.revoked_at is not None or expiry <= now:
            if limited("api-ip", get_remote_address()):
                return error("Rate limit exceeded.", 429)
            return error("Invalid or missing API key.", 401)
        if limited("api-key", key.secret_hash):
            return error("Rate limit exceeded.", 429)
    except Exception:
        current_app.logger.exception("API rate-limit or authentication failure")
        return error("Service temporarily unavailable.", 503)
    g.api_user_id = key.user_id
    key.last_used_at = now
    db.session.commit()
    return None


def serialize(application):
    return {
        "id": str(application.id),
        "name": application.name,
        "company": application.company,
        "description": application.description,
        "salary_min": application.salary_min,
        "salary_max": application.salary_max,
        "stage": application.stage,
        "archived": application.archived,
        "created_at": application.created_at.isoformat(),
        "updated_at": application.updated_at.isoformat(),
    }


@bp.post("/applications")
def create_application():
    try:
        item = application_lifecycle.create_application(
            g.api_user_id, request.get_json(silent=True)
        )
    except application_lifecycle.InvalidApplication:
        return error("Invalid application data.", 400)
    return (
        jsonify(data=serialize(item)),
        201,
        {"Location": url_for("api.application", application_id=item.id)},
    )


@bp.get("/applications")
def applications():
    try:
        page = int(request.args.get("page", "1"))
        per_page = int(request.args.get("per_page", "20"))
    except ValueError:
        return error("Invalid pagination.", 400)
    if page < 1 or not 1 <= per_page <= 100:
        return error("Invalid pagination.", 400)
    archived_filter = request.args.get("archived")
    if archived_filter not in (None, "true", "false"):
        return error("Archived must be true or false.", 400)
    minimum, min_error = _salary_filter(request.args.get("salary_min", ""), "minimum")
    maximum, max_error = _salary_filter(request.args.get("salary_max", ""), "maximum")
    if (
        min_error
        or max_error
        or (minimum is not None and maximum is not None and minimum > maximum)
    ):
        return error("Invalid salary range.", 400)
    sort = request.args.get("sort", DEFAULT_SORT)
    if sort not in SORT_OPTIONS:
        sort = DEFAULT_SORT
    query = _application_query(
        request.args.get("q", ""),
        request.args.get("stage", ""),
        minimum,
        maximum,
        g.api_user_id,
        archived=None if archived_filter is None else archived_filter == "true",
    )
    total = db.session.scalar(db.select(func.count()).select_from(query.subquery()))
    items = db.session.scalars(
        query.order_by(*_sort_order(sort), JobApplication.id)
        .offset((page - 1) * per_page)
        .limit(per_page)
    ).all()
    return jsonify(
        data=[serialize(item) for item in items],
        meta={"page": page, "per_page": per_page, "total": total},
    )


@bp.get("/applications/<uuid:application_id>")
def application(application_id: uuid.UUID):
    item = application_lifecycle.get_owned_application(g.api_user_id, application_id)
    if item is None:
        return error("Not found.", 404)
    return jsonify(data=serialize(item))


def owned_application(application_id):
    return application_lifecycle.get_owned_application(g.api_user_id, application_id)


@bp.patch("/applications/<uuid:application_id>")
def update_application(application_id: uuid.UUID):
    try:
        item = application_lifecycle.update_application(
            g.api_user_id,
            application_id,
            request.get_json(silent=True),
            partial=True,
        )
    except application_lifecycle.ApplicationNotFound:
        return error("Not found.", 404)
    except application_lifecycle.InvalidApplication:
        return error("Invalid application data.", 400)
    return jsonify(data=serialize(item))


@bp.delete("/applications/<uuid:application_id>")
def delete_application(application_id: uuid.UUID):
    try:
        application_lifecycle.delete_application(g.api_user_id, application_id)
    except application_lifecycle.ApplicationNotFound:
        return error("Not found.", 404)
    return "", 204
