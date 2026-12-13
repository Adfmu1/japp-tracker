# Japp

[![Tests and lint](https://github.com/Adfmu1/japp-tracker/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/Adfmu1/japp-tracker/actions/workflows/ci.yml)

Japp is a small Flask web app for keeping a job search organized. Create an account, track applications and companies in one place, and update each opportunity as it moves through your process.

[Live demo](https://japp-tracker.duckdns.org/)

## Branches

- **`main`** is for local development: application code, schema and migrations, Docker Compose, local database tooling, and shared Kubernetes manifests.
- **`aws-deployment`** is the AWS release branch: Terraform (`infra/aws/`), the AWS Kubernetes overlay (`k8s/aws/`), and AWS deploy script behavior. Merge the intended application changes from `main` before releasing. Bring shared application and schema fixes back to `main` without copying AWS-only changes.

See the [AWS deployment README on `aws-deployment`](https://github.com/Adfmu1/japp-tracker/blob/aws-deployment/README.md) for infrastructure setup and release instructions. A merge or push does not authorize or trigger an AWS deployment; run the deploy script only after explicit approval and confirmation of the release commit.

## What you can do

- Register and sign in to a personal account.
- Add and edit applications from the list or a dedicated details page; permanently delete them after confirming.
- Track the company, position, notes, salary range, and application stage.
- Archive and restore applications without changing their stage or other details. The application list defaults to unarchived applications and switches to an Archived view; archived cards have a subtle gray treatment.
- Search and filter either list by stage and salary range, and sort by creation date, last update, or salary.
- Manage account details and delete your account.
- Manage applications from an integration using the [JSON API](#application-api).
- Read the interactive API guide at `/api-docs`.

## Tech stack and architecture

- **Application:** Python 3.12, Flask, Jinja templates, and WTForms.
- **Data:** SQLAlchemy and Flask-Migrate/Alembic; PostgreSQL for Docker Compose development.
- **Authentication and security:** Flask-Login, Flask-WTF/CSRF, Argon2 password hashing, and Flask-Limiter.
- **Production serving:** Gunicorn.
- **Packaging and deployment:** Docker; Kubernetes manifests and AWS infrastructure are also present.
- **Quality checks:** pytest and Ruff, with GitHub Actions CI.

The app factory in `app/__init__.py` configures extensions and registers route blueprints. Routes live in `app/routes/`, shared models and forms in `app/models.py` and `app/forms.py`, and HTML templates in `app/templates/`. Database schema changes are managed in `migrations/`.

## Getting started with Docker Compose

Requirements: Docker Engine and Docker Compose.

```sh
git clone https://github.com/Adfmu1/japp-tracker.git
cd japp-tracker
cp .env.example .env
docker compose up --build
```

Open [http://localhost:5000](http://localhost:5000), create an account, then add your applications. Compose waits for PostgreSQL, runs database migrations, and starts Flask in debug mode with the source mounted for reload.

If port 5000 is already in use, change `APP_PORT` in your local `.env`.

Stop the app with `Ctrl+C`, or run `docker compose down`. The named PostgreSQL volume is kept when containers stop. To intentionally remove the local database too, run `docker compose down --volumes`.

### Run without Docker

You’ll need Python 3.12 and a reachable PostgreSQL database. Set `SECRET_KEY` (at least 32 characters) and `DB_URL`, then install the dependencies:

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
export SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')"
export DB_URL='postgresql://<user>:<password>@localhost:5432/<database>'
flask --app japp db upgrade
flask --app japp run
```

The checked-in `.flaskenv` selects `japp.py` and enables Flask debug mode for local development.

### Update styles

The built stylesheet is checked in. If you change Tailwind styles or add classes in templates, use Node.js and npm to rebuild it:

```sh
npm ci
npm run build:css
```

Use `npm run watch:css` to rebuild while you edit.

## Application API

### Set up an API key

1. Sign in, open **Account → API key**, enter a recognizable name, and confirm with your current password.
2. Copy the full key when it appears. Japp displays it only once. Store it in your integration's secret manager or inject it as an environment variable. Keep it out of source code, URLs, and logs.
3. Use your Japp instance's **HTTPS** URL and send the key as `Authorization: Bearer <key>` on every API request. A browser session cookie does not authenticate API requests.

An account has one active key at a time, and each key expires 90 days after it is issued. Replacement requires your current password and explicit confirmation; it invalidates the old key immediately. Revocation also requires your current password and takes effect immediately. Changing your account password does not revoke the key. Deleting your account removes the key and your applications.

### Endpoints

| Method and path | Success | Result |
|---|---|---|
| `GET /api/v1/applications` | `200` | List your applications as `{"data": [...], "meta": {"page": 1, "per_page": 20, "total": 0}}`. `total` counts all matches before pagination. |
| `POST /api/v1/applications` | `201` | Create an application. Returns `{"data": {...}}` and a `Location` header with the new application's path. |
| `GET /api/v1/applications/{id}` | `200` | Get one of your applications as `{"data": {...}}`. |
| `PATCH /api/v1/applications/{id}` | `200` | Update only the supplied fields. Returns the updated application as `{"data": {...}}`. |
| `DELETE /api/v1/applications/{id}` | `204` | Permanently delete the application. The response has no body. |

Send a JSON object with `Content-Type: application/json` for `POST` and `PATCH`. The response also includes the application UUID (`id`) and ISO 8601 timestamps (`created_at`, `updated_at`); those fields are read-only.

| Writable field | Validation |
|---|---|
| `name`, `company` | Required on create. Each must be a nonblank string of at most 120 characters. |
| `description` | Optional text. Omit on create or send `null` to store an empty string. |
| `salary_min`, `salary_max` | Optional integers from `0` to `2147483647`. Use `null` to clear either bound. If both are set, `salary_max` must be at least `salary_min`. |
| `stage` | Nonblank string of at most 120 characters. Defaults to `0. Draft` when omitted on create. |
| `archived` | JSON boolean. Defaults to `false` on create; omitting it on PATCH preserves the stored value. Set it to `true` to archive or `false` to unarchive. |

Unknown fields are rejected. A partial update validates the resulting salary range against any bound already stored. Archiving preserves the application’s stage and details, and its item URL remains available.

### List filters and pagination

| Parameter | Effect |
|---|---|
| `q` | Case-insensitive substring search across name, company, and description. |
| `stage` | Exact stage match. URL-encode spaces and other special characters. |
| `archived` | `true` for archived applications or `false` for unarchived applications. Omit to include both. |
| `salary_min`, `salary_max` | Nonnegative integer bounds. Matches applications whose stored salary range overlaps the requested one. A missing bound is open-ended; applications with no salary information are excluded when filtering by salary. |
| `sort` | `created_desc` (default), `created_asc`, `updated_desc`, `updated_asc`, `salary_desc`, or `salary_asc`. Salary sorting uses `salary_min` and places missing minimums last. Unsupported values fall back to `created_desc`. |
| `page`, `per_page` | Pages start at `1`. The default page size is `20`, with an allowed range of `1`–`100`. |

The browser list opens in **Unarchived** mode. Its **Show archived** / **Show unarchived** control preserves the current search, stage, salary filters, and sort. The API behaves differently for compatibility: omitting `archived` returns both archived and unarchived applications.

### Errors and limits

API handlers use the JSON error shape `{"error": {"message": "..."}}`. Check the status code and content type before reading the body; Flask or an upstream proxy can return its own error response.

| Status | Meaning |
|---|---|
| `400` | Invalid JSON, application fields, salary filter, or pagination. |
| `401` | Missing, invalid, expired, replaced, or revoked API key. |
| `404` | The application does not exist or is owned by someone else. |
| `413` | Request body exceeds Japp's 1 MiB limit. |
| `429` | Rate limit reached. Valid keys get 60 requests per minute; missing and invalid credentials are limited to 60 attempts per minute per client IP. |
| `503` | Authentication or rate limiting is temporarily unavailable. |

**Create is not idempotent.** If a `POST` times out or the response is lost, check whether the application was created before trying again. A blind retry can create a duplicate.

### Python examples

These examples use only the Python standard library. Set `JAPP_URL` to your instance's HTTPS origin and `JAPP_API_KEY` in your environment, or the script will prompt for the key without displaying it.

```python
import getpass
import json
import os
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

origin = os.environ.get("JAPP_URL", "https://japp.example.com").rstrip("/")
if not origin.startswith("https://"):
    raise ValueError("JAPP_URL must use HTTPS")

base_url = f"{origin}/api/v1/applications"
api_key = os.environ.get("JAPP_API_KEY") or getpass.getpass("Japp API key: ")


def api_request(method, path="", *, params=None, data=None):
    url = f"{base_url}{path}"
    if params:
        url = f"{url}?{urlencode(params)}"

    body = json.dumps(data).encode("utf-8") if data is not None else None
    request = Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method=method,
    )
    try:
        with urlopen(request, timeout=20) as response:
            if response.status == 204:
                return None
            return json.loads(response.read())
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Japp returned HTTP {error.code}: {details}") from error
```

List matching applications:

```python
result = api_request("GET", params={"q": "Example", "per_page": 20})
print(json.dumps(result["data"], indent=2))
```

Create an application and copy its UUID from the response:

```python
created = api_request(
    "POST",
    data={
        "name": "Systems Engineer",
        "company": "Example",
        "salary_min": 90000,
    },
)
application_id = created["data"]["id"]
print(application_id)
```

Use the UUID to get, update, or permanently delete that application:

```python
application_path = f"/{application_id}"

application = api_request("GET", application_path)
updated = api_request(
    "PATCH",
    application_path,
    data={"stage": "Interview"},
)
# Permanent deletion; this cannot be undone.
api_request("DELETE", application_path)
```

`POST` is not idempotent: if a request times out, check whether the application was created before retrying. A blind retry can create a duplicate.

## Tests and checks

Run the test suite and lint checks locally:

```sh
python -m pip install -r requirements.txt pytest
SECRET_KEY='local-test-secret-key-at-least-32-characters' DB_URL='sqlite:///:memory:' python -m pytest
ruff check .
ruff format --check .
python -m pyright --pythonpath "$(command -v python)"
```

CI runs tests, Ruff lint and format checks, and Pyright on pushes and pull requests targeting `main`; a separate job runs Bandit and `pip-audit`. The badge reports the workflow’s latest status, not a guarantee about every commit or deployment.
