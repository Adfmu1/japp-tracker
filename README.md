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
- Add, edit, search, and delete job applications.
- Track the company, position, notes, salary range, and application stage.
- Filter your list by stage and salary range.
- Manage account details and delete your account.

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

## Tests and checks

Run the test suite and lint checks locally:

```sh
python -m pip install -r requirements.txt pytest
SECRET_KEY='local-test-secret-change-me' DB_URL='sqlite:///:memory:' python -m pytest
ruff check .
ruff format --check .
```

CI runs tests and Ruff checks on pushes and pull requests targeting `main`; a separate job runs Bandit and `pip-audit`. The badge reports the workflow’s latest status, not a guarantee about every commit or deployment.
