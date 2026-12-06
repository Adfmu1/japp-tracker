import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/deploy-aws.sh"


def _fake_commands(tmp_path):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    command_log = tmp_path / "commands.log"
    terraform_key = tmp_path / "ssh-key"
    terraform_key.write_text("test-key")
    terraform_key.chmod(0o600)
    terraform_script = """
printf 'terraform %s\\n' "$*" >>"$COMMAND_LOG"
case "$*" in
  *'output -raw ssh_private_key_path'*) printf '%s\\n' "$TF_KEY_PATH" ;;
  *'output -raw public_ip'*) printf '192.0.2.10\\n' ;;
  *'output -raw db_endpoint'*) printf 'db.example.invalid\\n' ;;
  *'output -raw db_password'*) printf 'p@ss:word\\n' ;;
  *'output -raw db_username'*) printf 'japp_user\\n' ;;
  *'output -raw db_name'*) printf 'japp\\n' ;;
  *) exit 1 ;;
esac
"""
    scripts = {
        "terraform": terraform_script,
        "docker": """
printf 'docker %s\\n' "$*" >>"$COMMAND_LOG"
case "$*" in
  'build '*) exit "${DOCKER_BUILD_STATUS:-0}" ;;
  'save '*) printf image ;;
esac
""",
        "ssh": """
printf 'ssh %s\\n' "$*" >>"$COMMAND_LOG"
case "$*" in
  *'get deployment japp'*)
    printf '%s\\n' "${RESTORED_IMAGE:-japp-tracker:old}"
    ;;
  *'create -f - -o name'*)
    printf 'job/japp-migrate-test'
    ;;
  *'condition=complete'*)
    exit "${MIGRATION_STATUS:-0}"
    ;;
  *'rollout status'*)
    exit "${ROLLBACK_STATUS:-${ROLLOUT_STATUS:-0}}"
    ;;
  *'set image deployment/japp app=japp-tracker:old'*)
    exit "${ROLLBACK_SET_STATUS:-0}"
    ;;
esac
cat >/dev/null
""",
        "tar": """
printf 'tar %s\\n' "$*" >>"$COMMAND_LOG"
case "$*" in *' -cf - '*) printf archive ;; esac
""",
        "kubectl": """
printf 'kubectl %s\\n' "$*" >>"$COMMAND_LOG"
case "$*" in
  *'create secret generic'*) printf secret-yaml ;;
esac
""",
        "curl": """
printf 'curl %s\\n' "$*" >>"$COMMAND_LOG"
case "$*" in
  *'duckdns.org/update'*) exit "${DUCKDNS_STATUS:-0}" ;;
  *'healthz'*) exit "${HEALTH_STATUS:-0}" ;;
esac
""",
        "openssl": "printf '%064d\\n' 0",
    }
    for name, script in scripts.items():
        executable = bin_dir / name
        executable.write_text(f"#!/usr/bin/env bash\n{script}")
        executable.chmod(0o755)
    return bin_dir, command_log, terraform_key


def _run_deploy(tmp_path, *arguments, **overrides):
    bin_dir, command_log, terraform_key = _fake_commands(tmp_path)
    environment = {
        **os.environ,
        "PATH": f"{bin_dir}:{os.environ['PATH']}",
        "COMMAND_LOG": str(command_log),
        "TF_KEY_PATH": str(terraform_key),
        "DUCKDNS_TOKEN": "private-token",
    }
    environment.update(overrides)
    result = subprocess.run(
        [str(SCRIPT), *arguments],
        cwd=ROOT,
        env=environment,
        capture_output=True,
        text=True,
        check=False,
    )
    commands = command_log.read_text().splitlines() if command_log.exists() else []
    return result, commands


def test_missing_duckdns_token_stops_before_terraform_or_cluster_changes(tmp_path):
    result, commands = _run_deploy(tmp_path, DUCKDNS_TOKEN="")

    assert result.returncode != 0
    assert commands == []


def test_release_orders_migration_rollout_dns_and_https_health(tmp_path):
    result, commands = _run_deploy(tmp_path)

    assert result.returncode == 0, result.stderr
    joined = "\n".join(commands)
    assert "docker build --tag japp-tracker:aws" in joined
    assert "japp-tracker:aws" in joined
    assert "deploy-migrate" in joined
    assert "kubectl apply -k" in joined
    assert "rollout status deployment/japp" in joined
    assert "duckdns.org/update" in joined
    assert "https://japp-tracker.duckdns.org/healthz" in joined
    assert joined.index("condition=complete") < joined.index("kubectl apply -k")
    assert joined.index("kubectl apply -k") < joined.index(
        "rollout status deployment/japp"
    )
    assert joined.index("rollout status deployment/japp") < joined.index(
        "duckdns.org/update"
    )
    assert joined.index("duckdns.org/update") < joined.index("healthz")
    assert "private-token" not in result.stdout + result.stderr
    assert "p@ss:word" not in result.stdout + result.stderr


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ({"MIGRATION_STATUS": "1"}, "condition=complete"),
        ({"ROLLOUT_STATUS": "1"}, "set image deployment/japp app=japp-tracker:old"),
        ({"HEALTH_STATUS": "1"}, "set image deployment/japp app=japp-tracker:old"),
        ({"DUCKDNS_STATUS": "1"}, "set image deployment/japp app=japp-tracker:old"),
        ({"DOCKER_BUILD_STATUS": "1"}, "docker build"),
    ],
)
def test_failure_stops_or_restores_app_without_database_rollback(
    tmp_path, failure, expected
):
    result, commands = _run_deploy(tmp_path, **failure)

    assert result.returncode != 0
    joined = "\n".join(commands)
    assert expected in joined
    assert "database rollback" not in joined.lower()
    if "condition=complete" in expected:
        assert "kubectl apply -k" not in joined
    if "set image deployment" in expected:
        assert "rollout status deployment/japp" in joined


def test_failed_app_recovery_is_reported(tmp_path):
    result, _ = _run_deploy(
        tmp_path,
        ROLLOUT_STATUS="1",
        ROLLBACK_SET_STATUS="1",
    )

    assert result.returncode != 0
    assert "Application rollback failed" in result.stderr


def test_contract_migration_requires_explicit_deployment_flag(tmp_path):
    result, commands = _run_deploy(
        tmp_path,
        PENDING_MIGRATION_CLASS="contract",
    )

    assert result.returncode != 0
    assert "CONTRACT_MIGRATION_APPROVED" in "\n".join(commands)


def test_deployment_flag_is_passed_to_migration_job(tmp_path):
    result, commands = _run_deploy(
        tmp_path,
        "--approve-contract-migrations",
    )

    assert result.returncode == 0, result.stderr
    joined = "\n".join(commands)
    assert "CONTRACT_MIGRATION_APPROVED=true" in joined
    assert "deploy-migrate" in joined
