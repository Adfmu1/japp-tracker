import uuid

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
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError
from werkzeug.datastructures import MultiDict

from ..forms import DeleteApplicationForm, JobApplicationForm
from ..models import JobApplication, db
from ..observability import mark_request_failure

bp = Blueprint("applications", __name__)
FILTER_PARAMETERS = ("q", "stage", "salary_min", "salary_max")


@bp.get("/applications")
@login_required
def index() -> str:
    search = request.args.get("q", "")
    selected_stage = request.args.get("stage", "")
    salary_min, minimum_error = _salary_filter("salary_min", "minimum")
    salary_max, maximum_error = _salary_filter("salary_max", "maximum")
    salary_error = minimum_error or maximum_error
    if salary_min is not None and salary_max is not None and salary_min > salary_max:
        salary_min = salary_max = None
        salary_error = "Minimum salary cannot exceed maximum salary."

    owned_applications = (
        db.session.execute(db.select(JobApplication).filter_by(user_id=current_user.id))
        .scalars()
        .all()
    )
    stages = sorted({application.stage for application in owned_applications})

    query = db.select(JobApplication).filter_by(user_id=current_user.id)
    if search:
        escaped_search = search.strip().replace("%", r"\%").replace("_", r"\_")
        search_pattern = f"%{escaped_search}%"
        query = query.filter(
            db.or_(
                JobApplication.name.ilike(search_pattern, escape="\\"),
                JobApplication.company.ilike(search_pattern, escape="\\"),
                JobApplication.description.ilike(search_pattern, escape="\\"),
            )
        )
    if selected_stage:
        query = query.filter_by(stage=selected_stage)
    if salary_min is not None or salary_max is not None:
        query = query.filter(
            (JobApplication.salary_min.is_not(None))
            | (JobApplication.salary_max.is_not(None))
        )
        if salary_min is not None:
            query = query.filter(
                (JobApplication.salary_max.is_(None))
                | (JobApplication.salary_max >= salary_min)
            )
        if salary_max is not None:
            query = query.filter(
                (JobApplication.salary_min.is_(None))
                | (JobApplication.salary_min <= salary_max)
            )

    applications = (
        db.session.execute(query.order_by(JobApplication.created_at.desc()))
        .scalars()
        .all()
    )

    return render_template(
        "applications.html",
        applications=applications,
        stages=stages,
        selected_stage=selected_stage,
        search=search,
        search_active=bool(search),
        result_count=len(applications),
        salary_min=salary_min,
        salary_max=salary_max,
        salary_min_input=request.args.get("salary_min", ""),
        salary_max_input=request.args.get("salary_max", ""),
        salary_error=salary_error,
        filter_query=_filter_query(),
    )


def _salary_filter(parameter: str, label: str) -> tuple[int | None, str | None]:
    value = request.args.get(parameter, "")
    if not value:
        return None, None
    try:
        parsed = int(value)
    except ValueError:
        return None, f"Enter a valid {label} salary."
    if parsed < 0:
        return None, f"Enter a valid {label} salary."
    return parsed, None


def _filter_query() -> MultiDict:
    return MultiDict(
        (parameter, value)
        for parameter in FILTER_PARAMETERS
        for value in request.args.getlist(parameter)
    )


def _applications_url() -> str:
    return url_for("applications.index", **_filter_query().to_dict())


@bp.route("/applications/new", methods=["GET", "POST"])
@login_required
def create() -> str | Response:
    form = JobApplicationForm()
    if form.validate_on_submit():
        application = JobApplication(
            user_id=current_user.id,
            name=form.name.data.strip(),
            company=form.company.data.strip(),
            description=(form.description.data or "").strip(),
            salary_min=form.salary_min.data,
            salary_max=form.salary_max.data,
            stage=form.stage.data.strip(),
        )
        db.session.add(application)
        try:
            db.session.commit()
        except IntegrityError as error:
            db.session.rollback()
            mark_request_failure(
                "application_create_failed",
                exception_type=type(error).__name__,
            )
            flash("Could not save the application. Please try again.", "error")
        else:
            flash("Application added.", "success")
            return redirect(_applications_url())

    return render_template(
        "application_form.html",
        form=form,
        is_edit=False,
        delete_form=None,
        filter_query=_filter_query(),
    )


def _get_owned_application(application_id: uuid.UUID) -> JobApplication:
    application = db.session.execute(
        db.select(JobApplication).filter_by(
            id=application_id,
            user_id=current_user.id,
        )
    ).scalar_one_or_none()
    if application is None:
        abort(404)
    return application


@bp.route("/applications/<uuid:application_id>/edit", methods=["GET", "POST"])
@login_required
def edit(application_id: uuid.UUID) -> str | Response:
    application = _get_owned_application(application_id)
    form = JobApplicationForm(obj=application)
    form.submit.label.text = "Save changes"

    if form.validate_on_submit():
        application.name = form.name.data.strip()
        application.company = form.company.data.strip()
        application.description = (form.description.data or "").strip()
        application.salary_min = form.salary_min.data
        application.salary_max = form.salary_max.data
        application.stage = form.stage.data.strip()
        try:
            db.session.commit()
        except IntegrityError as error:
            db.session.rollback()
            mark_request_failure(
                "application_update_failed",
                exception_type=type(error).__name__,
            )
            flash("Could not save the application. Please try again.", "error")
        else:
            flash("Application updated.", "success")
            return redirect(_applications_url())

    return render_template(
        "application_form.html",
        form=form,
        is_edit=True,
        delete_form=DeleteApplicationForm(),
        filter_query=_filter_query(),
    )


@bp.post("/applications/<uuid:application_id>/delete")
@login_required
def delete(application_id: uuid.UUID) -> Response:
    application = _get_owned_application(application_id)
    db.session.delete(application)
    try:
        db.session.commit()
    except IntegrityError as error:
        db.session.rollback()
        mark_request_failure(
            "application_delete_failed",
            exception_type=type(error).__name__,
        )
        flash("Could not delete the application. Please try again.", "error")
    else:
        flash("Application deleted.", "success")
    return redirect(_applications_url())
