from collections.abc import Sequence
from dataclasses import dataclass

from flask import request
from flask_login import current_user
from sqlalchemy import Select, case
from werkzeug.datastructures import MultiDict

from .models import JobApplication, db

FILTER_PARAMETERS = ("q", "stage", "salary_min", "salary_max")
DEFAULT_SORT = "created_desc"
SORT_OPTIONS = {
    "salary_desc": (JobApplication.salary_min.desc(),),
    "salary_asc": (JobApplication.salary_min.asc(),),
    "updated_desc": (JobApplication.updated_at.desc(),),
    "updated_asc": (JobApplication.updated_at.asc(),),
    "created_desc": (JobApplication.created_at.desc(),),
    "created_asc": (JobApplication.created_at.asc(),),
}


@dataclass(frozen=True)
class ApplicationFilters:
    search: str
    selected_stage: str
    salary_min: int | None
    salary_max: int | None
    salary_min_input: str
    salary_max_input: str
    salary_error: str | None
    selected_sort: str
    show_archived: bool
    stages: list[str]
    applications: Sequence[JobApplication]
    filter_query: MultiDict


def application_filters() -> ApplicationFilters:
    search = request.args.get("q", "")
    selected_stage = request.args.get("stage", "")
    salary_min_input = request.args.get("salary_min", "")
    salary_max_input = request.args.get("salary_max", "")
    selected_sort = request.args.get("sort", DEFAULT_SORT)
    if selected_sort not in SORT_OPTIONS:
        selected_sort = DEFAULT_SORT
    salary_min, minimum_error = _salary_filter(salary_min_input, "minimum")
    salary_max, maximum_error = _salary_filter(salary_max_input, "maximum")
    salary_error = minimum_error or maximum_error

    if salary_min is not None and salary_max is not None and salary_min > salary_max:
        salary_min = salary_max = None
        salary_error = "Minimum salary cannot exceed maximum salary."

    context = filter_query()
    show_archived = "archived" in context
    stages = db.session.scalars(
        db.select(JobApplication.stage)
        .filter_by(user_id=current_user.id, archived=show_archived)
        .distinct()
    )

    query = _application_query(
        search, selected_stage, salary_min, salary_max, archived=show_archived
    )
    applications = db.session.scalars(query.order_by(*_sort_order(selected_sort))).all()
    return ApplicationFilters(
        search=search,
        selected_stage=selected_stage,
        salary_min=salary_min,
        salary_max=salary_max,
        salary_min_input=salary_min_input,
        salary_max_input=salary_max_input,
        salary_error=salary_error,
        selected_sort=selected_sort,
        show_archived=show_archived,
        stages=sorted(stages),
        applications=applications,
        filter_query=context,
    )


def filter_query() -> MultiDict:
    parameters = [
        (parameter, value)
        for parameter in FILTER_PARAMETERS
        for value in request.args.getlist(parameter)
    ]
    selected_sort = request.args.get("sort")
    if selected_sort in SORT_OPTIONS:
        parameters.append(("sort", selected_sort))
    if request.args.get("archived") == "true":
        parameters.append(("archived", "true"))
    return MultiDict(parameters)


def _sort_order(sort: str):
    order = SORT_OPTIONS[sort]
    if sort.startswith("salary_"):
        return (
            case((JobApplication.salary_min.is_(None), 1), else_=0),
            *order,
            JobApplication.created_at.desc(),
        )
    return (*order, JobApplication.created_at.desc())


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
    user_id=None,
    *,
    archived: bool | None = None,
) -> Select[JobApplication]:
    query = db.select(JobApplication).filter_by(
        user_id=user_id if user_id is not None else current_user.id
    )
    if archived is not None:
        query = query.filter_by(archived=archived)
    if search:
        term = search.strip()
        query = query.filter(
            db.or_(
                JobApplication.name.icontains(term, autoescape=True),
                JobApplication.company.icontains(term, autoescape=True),
                JobApplication.description.icontains(term, autoescape=True),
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
