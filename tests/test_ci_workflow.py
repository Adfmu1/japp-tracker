from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_ci_runs_for_pull_requests_and_pushes_to_main():
    workflow = (ROOT / ".github/workflows/ci.yml").read_text()

    assert "pull_request:" in workflow
    assert "push:" in workflow
    assert workflow.count("      - main") >= 2
