import uuid
from collections.abc import Mapping

from sqlalchemy.exc import SQLAlchemyError
from werkzeug.datastructures import MultiDict

from .forms import JobApplicationForm
from .models import JobApplication, db

APPLICATION_FIELDS = (
    "name",
    "company",
    "description",
    "salary_min",
    "salary_max",
    "stage",
    "archived",
)


class ApplicationNotFound(LookupError):
    """Raised when an application is not owned by the requested user."""


class InvalidApplication(ValueError):
    """Raised when application data does not satisfy the shared rules."""


def _commit() -> None:
    try:
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        raise


def get_owned_application(
    owner_id: uuid.UUID, application_id: uuid.UUID
) -> JobApplication | None:
    return db.session.execute(
        db.select(JobApplication).filter_by(id=application_id, user_id=owner_id)
    ).scalar_one_or_none()


def _validated_values(
    data: object, application: JobApplication | None = None, *, partial: bool = False
) -> dict[str, object] | None:
    if not isinstance(data, Mapping) or set(data) - set(APPLICATION_FIELDS):
        return None

    for field, value in data.items():
        if isinstance(value, str) and "\0" in value:
            return None
        if field == "archived":
            if not isinstance(value, bool):
                return None
        elif field in ("salary_min", "salary_max"):
            if value is not None and (
                not isinstance(value, int) or isinstance(value, bool)
            ):
                return None
        elif value is not None and not isinstance(value, str):
            return None

    values = {
        field: getattr(application, field) if application else None
        for field in APPLICATION_FIELDS
    }
    if application is None:
        values.update(stage="0. Draft", description="", archived=False)
    values.update(data)

    form = JobApplicationForm(
        formdata=MultiDict(
            (field, "" if value is None else str(value))
            for field, value in values.items()
            if field != "archived"
        ),
        meta={"csrf": False},
    )
    if not form.validate():
        return None

    name, company, stage = form.name.data, form.company.data, form.stage.data
    if name is None or company is None or stage is None:
        return None
    normalized: dict[str, object] = {
        "name": name.strip(),
        "company": company.strip(),
        "description": (form.description.data or "").strip(),
        "salary_min": form.salary_min.data,
        "salary_max": form.salary_max.data,
        "stage": stage.strip(),
        "archived": values["archived"],
    }
    if application is not None and partial:
        return {field: normalized[field] for field in data}
    return normalized


def create_application(owner_id: uuid.UUID, data: object) -> JobApplication:
    values = _validated_values(data)
    if values is None:
        raise InvalidApplication("Invalid application data.")
    application = JobApplication(id=uuid.uuid4(), user_id=owner_id, **values)
    db.session.add(application)
    _commit()
    return application


def update_application(
    owner_id: uuid.UUID,
    application_id: uuid.UUID,
    data: object,
    *,
    partial: bool,
) -> JobApplication:
    application = get_owned_application(owner_id, application_id)
    if application is None:
        raise ApplicationNotFound
    values = _validated_values(data, application, partial=partial)
    if values is None:
        raise InvalidApplication("Invalid application data.")
    for field, value in values.items():
        setattr(application, field, value)
    _commit()
    return application


def archive_application(
    owner_id: uuid.UUID, application_id: uuid.UUID, archived: bool
) -> JobApplication:
    return update_application(
        owner_id, application_id, {"archived": archived}, partial=True
    )


def delete_application(owner_id: uuid.UUID, application_id: uuid.UUID) -> None:
    application = get_owned_application(owner_id, application_id)
    if application is None:
        raise ApplicationNotFound
    db.session.delete(application)
    _commit()
