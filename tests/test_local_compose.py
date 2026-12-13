from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_compose_runs_the_app_with_flask_settings_and_live_source_mounts():
    compose = (ROOT / "compose.yaml").read_text()

    assert "env_file: .flaskenv" in compose
    assert "      - ./app:/app/app" in compose
    assert "      - ./migrations:/app/migrations" in compose
    assert "      - ./japp.py:/app/japp.py" in compose


def test_environment_example_provides_compose_database_values():
    example = (ROOT / ".env.example").read_text()
    values = dict(
        line.split("=", maxsplit=1)
        for line in example.splitlines()
        if line and not line.startswith("#")
    )

    assert values["DB_URL"].startswith("postgresql://")
    assert "@db:" in values["DB_URL"]
    assert values["POSTGRES_DB"]
    assert values["POSTGRES_USER"]
    assert values["POSTGRES_PASSWORD"]
    assert values["SECRET_KEY"]
