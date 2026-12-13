import hashlib
import secrets
from datetime import UTC, datetime, timedelta
from typing import Final

from flask import (
    Blueprint,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import current_user, login_required, logout_user
from flask_wtf import FlaskForm
from sqlalchemy.exc import IntegrityError
from werkzeug.wrappers import Response as WerkzeugResponse

from ..extensions import limiter, user_rate_limit_key
from ..forms import (
    ApiKeyForm,
    ChangeEmailForm,
    ChangePasswordForm,
    ChangeUsernameForm,
    DeleteAccountForm,
    RevokeApiKeyForm,
)
from ..models import ApiKey, JobApplication, db
from ..observability import mark_request_failure

bp = Blueprint("account", __name__)

AccountEditForm = ChangeUsernameForm | ChangeEmailForm | ChangePasswordForm

# Maps the URL field to (form class, heading, editable attribute).
# A None attribute marks the password form, which has no single value field.
FIELDS: Final[dict[str, tuple[type[AccountEditForm], str, str | None]]] = {
    "username": (ChangeUsernameForm, "Change username", "username"),
    "email": (ChangeEmailForm, "Change email", "email"),
    "password": (ChangePasswordForm, "Change password", None),
}


def _render_edit(field: str, heading: str, form: FlaskForm) -> str:
    return render_template(
        "account_edit.html",
        form=form,
        field=field,
        heading=heading,
    )


@bp.get("/account")
@login_required
def index() -> str:
    return render_template("account.html", delete_form=DeleteAccountForm())


@bp.route("/account/api-key", methods=["GET", "POST"])
@login_required
@limiter.limit("5 per minute", key_func=user_rate_limit_key, methods=["POST"])
def api_key() -> Response:
    form = ApiKeyForm()
    key = db.session.get(ApiKey, current_user.id)
    secret = None
    name = form.name.data
    password = form.password.data
    if form.validate_on_submit() and name is not None:
        if password is None or not current_user.check_password(password):
            flash("Incorrect password.", "error")
        elif (
            key is not None
            and key.revoked_at is None
            and request.form.get("replace") != "yes"
        ):
            flash("Confirm replacement of the existing key.", "error")
        else:
            secret, key = _replace_api_key(key, name.strip())
    response = Response(
        render_template(
            "api_key.html",
            form=form,
            revoke_form=RevokeApiKeyForm(),
            key=key,
            secret=secret,
            now=datetime.now(UTC).replace(tzinfo=None),
        )
    )
    response.headers["Cache-Control"] = "no-store"
    return response


def _replace_api_key(key: ApiKey | None, name: str) -> tuple[str | None, ApiKey | None]:
    secret = "japp_" + secrets.token_urlsafe(32)
    now = datetime.now(UTC)
    if key is None:
        key = ApiKey(user_id=current_user.id)
        db.session.add(key)
    key.name = name
    key.secret_hash = hashlib.sha256(secret.encode()).hexdigest()
    key.identifier = secret[:13]
    key.created_at = now
    key.expires_at = now + timedelta(days=90)
    key.last_used_at = None
    key.revoked_at = None
    try:
        db.session.commit()
    except IntegrityError:
        db.session.rollback()
        flash("Could not save the API key. Please try again.", "error")
        return None, db.session.get(ApiKey, current_user.id)
    return secret, key


@bp.post("/account/api-key/revoke")
@login_required
@limiter.limit("5 per minute", key_func=user_rate_limit_key, methods=["POST"])
def revoke_api_key() -> WerkzeugResponse:
    form = RevokeApiKeyForm()
    if not form.validate_on_submit():
        flash("Current password is required.", "error")
    elif not current_user.check_password(form.password.data):
        flash("Incorrect password.", "error")
    else:
        key = db.session.get(ApiKey, current_user.id)
        if key is not None:
            key.revoked_at = datetime.now(UTC)
            db.session.commit()
        flash("API key revoked.", "success")
    return redirect(url_for("account.api_key"))


@bp.post("/account/delete")
@login_required
@limiter.limit("5 per minute", key_func=user_rate_limit_key, methods=["POST"])
def delete() -> WerkzeugResponse:
    form = DeleteAccountForm()
    if not form.validate_on_submit():
        flash("Current password is required.", "error")
        return redirect(url_for("account.index"))

    if not current_user.check_password(form.password.data):
        flash("Incorrect password.", "error")
        return redirect(url_for("account.index"))

    user = current_user._get_current_object()
    if user is None:
        abort(401)
    try:
        db.session.execute(
            db.delete(JobApplication).where(JobApplication.user_id == user.id)
        )
        db.session.execute(db.delete(ApiKey).where(ApiKey.user_id == user.id))
        db.session.delete(user)
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        mark_request_failure(
            "account_delete_failed",
            exception_type=type(error).__name__,
        )
        flash("Could not delete your account. Please try again.", "error")
        return redirect(url_for("account.index"))

    logout_user()
    flash("Account deleted.", "success")
    return redirect(url_for("main.index"))


@bp.route("/account/edit/<field>", methods=["GET", "POST"])
@login_required
@limiter.limit("10 per minute", key_func=user_rate_limit_key, methods=["POST"])
def edit(field: str) -> str | WerkzeugResponse:
    config = FIELDS.get(field)
    if config is None:
        abort(404)

    form_class, heading, value_attr = config
    form = form_class()

    if form.is_submitted():
        if not form.validate():
            return _render_edit(field, heading, form)

        if isinstance(form, ChangePasswordForm):
            confirmation = form.current_password.data
        else:
            confirmation = form.password.data

        if confirmation is None or not current_user.check_password(confirmation):
            flash("Incorrect password.", "error")
            return _render_edit(field, heading, form)

        if isinstance(form, ChangePasswordForm):
            password = form.password.data
            if password is None:
                return _render_edit(field, heading, form)
            if current_user.check_password(password):
                flash(
                    "New password must be different from the current one.",
                    "error",
                )
                return _render_edit(field, heading, form)
            current_user.set_password(password)
        elif value_attr is not None:
            new_value = getattr(form, value_attr).data.strip()
            if field == "email":
                new_value = new_value.lower()
            if new_value == getattr(current_user, value_attr):
                flash(f"Your {field} was not changed.", "info")
                return redirect(url_for("account.index"))
            setattr(current_user, value_attr, new_value)

        try:
            db.session.commit()
        except IntegrityError as error:
            db.session.rollback()
            mark_request_failure(
                "account_update_failed",
                exception_type=type(error).__name__,
            )
            if value_attr is None:
                flash("Could not update your password. Please try again.", "error")
            else:
                flash(f"That {field} is already in use.", "error")
            return _render_edit(field, heading, form)

        flash(f"{field.capitalize()} updated.", "success")
        return redirect(url_for("account.index"))

    if value_attr is not None:
        getattr(form, value_attr).data = getattr(current_user, value_attr)

    return _render_edit(field, heading, form)
