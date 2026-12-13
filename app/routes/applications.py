import uuid

from flask import (
    Blueprint,
    Response,
    abort,
    flash,
    redirect,
    render_template,
    url_for,
)
from flask_login import current_user, login_required
from sqlalchemy.exc import IntegrityError

from ..application_filters import application_filters, filter_query
from ..forms import DeleteApplicationForm, JobApplicationForm
from ..models import JobApplication, db
from ..observability import mark_request_failure

bp = Blueprint("applications", __name__)


@bp.get("/applications")
@login_required
def index() -> str:
    filters = application_filters()

    return render_template(
        "applications.html",
        applications=filters.applications,
        stages=filters.stages,
        selected_stage=filters.selected_stage,
        search=filters.search,
        search_active=bool(filters.search),
        result_count=len(filters.applications),
        salary_min=filters.salary_min,
        salary_max=filters.salary_max,
        salary_min_input=filters.salary_min_input,
        salary_max_input=filters.salary_max_input,
        salary_error=filters.salary_error,
        selected_sort=filters.selected_sort,
        filter_query=filters.filter_query,
    )


def _applications_url() -> str:
    return url_for("applications.index", **filter_query().to_dict())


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
        filter_query=filter_query(),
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
        filter_query=filter_query(),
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
