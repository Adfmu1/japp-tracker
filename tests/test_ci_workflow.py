import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_ci_runs_quality_and_security_checks_for_pull_requests_and_main_pushes():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()

    assert re.search(r"(?m)^  pull_request:\n    branches:\n      - main$", workflow)
    assert re.search(r"(?m)^  push:\n    branches:\n      - main$", workflow)
    assert "name: Tests, lint, and types" in workflow
    assert "name: Code and dependency security" in workflow
    assert "scripts/deploy-aws.sh" not in workflow
