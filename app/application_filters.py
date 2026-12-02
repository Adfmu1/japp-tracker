from dataclasses import dataclass

from flask import request
from flask_login import current_user
from sqlalchemy import Select
from werkzeug.datastructures import MultiDict

from .models import JobApplication, db

FILTER_PARAMETERS = ("q", "stage", "salary_min", "salary_max")


@dataclass(frozen=True)
class ApplicationFilters:
    search: str
    selected_stage: str
    salary_min: int | None
    salary_max: int | None
    salary_min_input: str
    salary_max_input: str
    salary_error: str | None
    stages: list[str]
    applications: list[JobApplication]
    filter_query: MultiDict


def application_filters() -> ApplicationFilters:
    search = request.args.get("q", "")
    selected_stage = request.args.get("stage", "")
    salary_min_input = request.args.get("salary_min", "")
    salary_max_input = request.args.get("salary_max", "")
    salary_min, minimum_error = _salary_filter(salary_min_input, "minimum")
    salary_max, maximum_error = _salary_filter(salary_max_input, "maximum")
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

    query = _application_query(search, selected_stage, salary_min, salary_max)
    applications = (
        db.session.execute(query.order_by(JobApplication.created_at.desc()))
        .scalars()
        .all()
    )
    return ApplicationFilters(
        search=search,
        selected_stage=selected_stage,
        salary_min=salary_min,
        salary_max=salary_max,
        salary_min_input=salary_min_input,
        salary_max_input=salary_max_input,
        salary_error=salary_error,
        stages=stages,
        applications=applications,
        filter_query=filter_query(),
    )


def filter_query() -> MultiDict:
    return MultiDict(
        (parameter, value)
        for parameter in FILTER_PARAMETERS
        for value in request.args.getlist(parameter)
    )


def _salary_filter(value: str, label: str) -> tuple[int | None, str | None]:
    if not value:
        return None, None
    try:
        parsed = int(value)
    except ValueError:
        return None, f"Enter a valid {label} salary."
    if parsed < 0:
        return None, f"Enter a valid {label} salary."
    return parsed, None


def _application_query(
    search: str,
    selected_stage: str,
    salary_min: int | None,
    salary_max: int | None,
) -> Select[tuple[JobApplication]]:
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
    return query
