import os
import re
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
    if [[ "${DEPLOYMENT_LOOKUP_STATUS:-0}" != 0 ]]; then
      exit "$DEPLOYMENT_LOOKUP_STATUS"
    fi
    if [[ "${DEPLOYMENT_MISSING:-0}" == 1 ]]; then
      if [[ "$*" != *'--ignore-not-found'* ]]; then
        printf 'Error from server (NotFound): deployment japp not found\\n' >&2
        exit 1
      fi
      exit 0
    fi
    if [[ "$*" == *'--ignore-not-found'* ]]; then
      printf '%s\\n' "${PREFLIGHT_IMAGE:-japp-tracker:old}"
      exit 0
    fi
    if [[ -f "$IMAGE_CALLS_FILE" ]]; then
      image_calls="$(cat "$IMAGE_CALLS_FILE")"
    else
      image_calls=0
    fi
    image_calls=$((image_calls + 1))
    printf '%s' "$image_calls" >"$IMAGE_CALLS_FILE"
    if ((image_calls == 1)); then
      printf '%s\\n' "${PREVIOUS_IMAGE:-japp-tracker:old}"
    else
      printf '%s\\n' "${RESTORED_IMAGE:-${PREVIOUS_IMAGE:-japp-tracker:old}}"
    fi
    ;;
  *'create -f - -o name'*)
    printf 'job.batch/japp-migrate-test'
    ;;
  *'condition=complete'*)
    exit "${MIGRATION_STATUS:-0}"
    ;;
  *'mktemp -d'*) printf '/tmp/japp-release.test1234\\n' ;;
  *'kubectl apply -f -'*)
    if images="$(grep -F 'image: japp-tracker:')"; then
      printf 'applied %s\\n' "$images" >>"$COMMAND_LOG"
      touch "$APP_APPLIED_FILE"
      exit "${APPLY_STATUS:-0}"
    fi
    ;;
  *'ctr images export'*)
    exit "${EXPORT_STATUS:-0}"
    ;;
  *'ctr images import --platform'*)
    exit "${ROLLBACK_IMPORT_STATUS:-0}"
    ;;
  *'get pods -l batch.kubernetes.io/job-name='*)
    printf 'sha256:release'
    ;;
  *'rollout status'*)
    exit "${ROLLBACK_STATUS:-${ROLLOUT_STATUS:-0}}"
    ;;
  *'set image deployment/japp app=japp-tracker:old'*)
    touch "$ROLLBACK_FILE"
    exit "${ROLLBACK_SET_STATUS:-0}"
    ;;
  *'get pods'*)
    if [[ -f "$ROLLBACK_FILE" ]]; then
      image="${RESTORED_POD_IMAGE:-japp-tracker:old}"
      image_id="${RESTORED_POD_ID:-sha256:old}"
    elif [[ -f "$APP_APPLIED_FILE" ]]; then
      image="${RELEASE_POD_IMAGE:-japp-tracker:aws-111111111111111111111111}"
      image_id="${RELEASE_POD_ID:-sha256:release}"
    else
      image="${PREVIOUS_IMAGE:-japp-tracker:old}"
      image_id="sha256:old"
    fi
    printf '{"items":[{"metadata":{},"spec":{"containers":[{"name":"app","image":"%s"}]},"status":{"containerStatuses":[{"name":"app","ready":true,"imageID":"%s","state":{"running":{}}}]}}]}\\n' "$image" "$image_id"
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
  'kustomize '*) printf '        image: japp-tracker:aws\\n' ;;
  *'create secret generic'*)
    for argument in "$@"; do
      case "$argument" in
        --from-env-file=*) secret_file="${argument#--from-env-file=}" ;;
      esac
    done
    if [[ -n "${secret_file:-}" ]]; then
      grep '^CONTRACT_MIGRATION_APPROVED=' "$secret_file" >>"$COMMAND_LOG"
      if grep -q '^DB_URL=postgresql://japp_user:p%40ss%3Aword@db.example.invalid:5432/japp$' "$secret_file"; then
        printf 'DB_URL_ENCODED=true\\n' >>"$COMMAND_LOG"
      fi
    fi
    printf secret-yaml
    ;;
esac
""",
        "curl": """
printf 'curl %s\\n' "$*" >>"$COMMAND_LOG"
case "$*" in
  *'duckdns.org/update'*) exit "${DUCKDNS_STATUS:-0}" ;;
  *'healthz'*)
    if [[ -f "$HEALTH_CALLS_FILE" ]]; then
      health_calls="$(cat "$HEALTH_CALLS_FILE")"
    else
      health_calls=0
    fi
    health_calls=$((health_calls + 1))
    printf '%s' "$health_calls" >"$HEALTH_CALLS_FILE"
    if ((health_calls == 1)); then
      printf '%s' "${HEALTH_HTTP_CODE:-200}"
      exit "${HEALTH_STATUS:-0}"
    fi
    printf '200'
    exit "${ROLLBACK_HEALTH_STATUS:-0}"
    ;;
  *'readyz'*) printf '%s' "${READY_HTTP_CODE:-200}" ;;
esac
""",
        "openssl": """
if [[ "$*" == "rand -hex 12" ]]; then
  printf '111111111111111111111111\\n'
else
  printf '%064d\\n' 0
fi
""",
        "getent": "printf '%s STREAM test\\n' \"${PUBLIC_DNS_IP:-192.0.2.10}\"",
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
        "IMAGE_CALLS_FILE": str(tmp_path / "image-calls"),
        "HEALTH_CALLS_FILE": str(tmp_path / "health-calls"),
        "ROLLBACK_FILE": str(tmp_path / "rollback"),
        "APP_APPLIED_FILE": str(tmp_path / "app-applied"),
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


@pytest.mark.parametrize(
    ("failure", "message"),
    [
        ({"DEPLOYMENT_MISSING": "1"}, "Prepare a fresh cluster"),
        ({"DEPLOYMENT_LOOKUP_STATUS": "1"}, "Check SSH and Kubernetes access"),
    ],
)
def test_release_preflight_stops_before_credentials_or_changes(
    tmp_path, failure, message
):
    result, commands = _run_deploy(tmp_path, **failure)

    assert result.returncode != 0
    assert message in result.stderr
    key_lookup, ip_lookup, deployment_lookup = commands
    assert key_lookup.endswith("output -raw ssh_private_key_path")
    assert ip_lookup.endswith("output -raw public_ip")
    assert "get deployment japp" in deployment_lookup


def test_release_orders_migration_rollout_dns_and_https_health(tmp_path):
    result, commands = _run_deploy(tmp_path)

    assert result.returncode == 0, result.stderr
    joined = "\n".join(commands)
    image = "japp-tracker:aws-111111111111111111111111"
    assert f"--tag {image} " in joined
    assert f"docker save {image}\n" in joined
    assert f"image: {image}\n" in joined
    assert any(
        image in command and "migration-job.yaml" in command for command in commands
    )
    migration_manifest = (ROOT / "k8s/base/migration-job.yaml").read_text()
    assert "deploy-migrate" in migration_manifest
    assert "kubectl apply -f -" in joined
    assert "rollout status deployment/japp" in joined
    assert "duckdns.org/update" in joined
    assert "https://japp-tracker.duckdns.org/healthz" in joined
    assert "https://japp-tracker.duckdns.org/readyz" in joined
    assert "condition=complete job.batch/japp-migrate-test --timeout=5m" in joined
    assert joined.index("condition=complete") < joined.index("ctr images export")
    assert joined.index("ctr images export") < joined.index("kubectl kustomize")
    assert joined.index("kubectl kustomize") < joined.index(
        "rollout status deployment/japp"
    )
    assert joined.rindex("get pods") < joined.index("duckdns.org/update")
    assert "--resolve japp-tracker.duckdns.org:443:192.0.2.10" in joined
    assert joined.index("duckdns.org/update") < joined.index("healthz")
    assert "private-token" not in result.stdout + result.stderr
    assert "p@ss:word" not in result.stdout + result.stderr
    assert "DB_URL_ENCODED=true" in joined


def test_aws_kustomize_overlay_keeps_the_bootstrap_image():
    overlay = (ROOT / "k8s/aws/kustomization.yaml").read_text()

    assert re.search(r"(?m)^\s+newTag: aws$", overlay)
    assert "deploy-migrate" in (ROOT / "k8s/base/migration-job.yaml").read_text()


def test_aws_overlay_uses_production_cookie_configuration():
    app_config_patch = (ROOT / "k8s/aws/app-config-patch.yaml").read_text()

    assert re.search(r"(?m)^\s+APP_ENV: production$", app_config_patch)
    assert re.search(r'(?m)^\s+TRUSTED_PROXY_COUNT: "1"$', app_config_patch)


@pytest.mark.parametrize(
    ("failure", "expected"),
    [
        ({"MIGRATION_STATUS": "1"}, "condition=complete"),
        (
            {"APPLY_STATUS": "1"},
            "set image deployment/japp app=japp-tracker:old",
        ),
        ({"ROLLOUT_STATUS": "1"}, "set image deployment/japp app=japp-tracker:old"),
        ({"HEALTH_STATUS": "1"}, "set image deployment/japp app=japp-tracker:old"),
        ({"HEALTH_HTTP_CODE": "308"}, "set image deployment/japp app=japp-tracker:old"),
        ({"READY_HTTP_CODE": "503"}, "set image deployment/japp app=japp-tracker:old"),
        (
            {"RELEASE_POD_ID": "sha256:unexpected"},
            "set image deployment/japp app=japp-tracker:old",
        ),
        (
            {"PUBLIC_DNS_IP": "192.0.2.11"},
            "set image deployment/japp app=japp-tracker:old",
        ),
        (
            {"RELEASE_POD_IMAGE": "japp-tracker:old"},
            "set image deployment/japp app=japp-tracker:old",
        ),
        ({"DUCKDNS_STATUS": "1"}, "set image deployment/japp app=japp-tracker:old"),
        ({"DOCKER_BUILD_STATUS": "1"}, "docker build"),
        ({"EXPORT_STATUS": "1"}, "ctr images export"),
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
        assert "expansion revisions may already have been applied" in result.stderr
        assert "kubectl kustomize" not in joined
    if "ctr images export" in expected:
        assert "kubectl kustomize" not in joined
        assert "Deployment was not updated" in result.stderr
    if "set image deployment" in expected:
        assert "rollout status deployment/japp" in joined


def test_failed_app_recovery_is_reported(tmp_path):
    result, _ = _run_deploy(
        tmp_path,
        ROLLOUT_STATUS="1",
        ROLLBACK_SET_STATUS="1",
    )

    assert result.returncode != 0
    assert "Previous application image restoration failed" in result.stderr


def test_health_failure_restores_old_image_but_still_fails_release(tmp_path):
    result, commands = _run_deploy(
        tmp_path, HEALTH_STATUS="1", PREFLIGHT_IMAGE="japp-tracker:before-migration"
    )

    assert result.returncode != 0
    assert "Previous application image restored and verified" in result.stderr
    assert "set image deployment/japp app=japp-tracker:old" in "\n".join(commands)
    rollback_lookup = next(
        index
        for index, command in enumerate(commands)
        if "get deployment japp" in command and "--ignore-not-found" not in command
    )
    migration_complete = next(
        index
        for index, command in enumerate(commands)
        if "condition=complete" in command
    )
    assert migration_complete < rollback_lookup


def test_recovery_reports_if_restored_image_does_not_match_previous(tmp_path):
    result, _ = _run_deploy(
        tmp_path,
        ROLLOUT_STATUS="1",
        RESTORED_IMAGE="japp-tracker:unexpected",
    )

    assert result.returncode != 0
    assert "Previous application image restoration failed" in result.stderr


@pytest.mark.parametrize(
    "failure",
    [
        {"RESTORED_POD_IMAGE": "japp-tracker:unexpected"},
        {"RESTORED_POD_ID": "sha256:unexpected"},
        {"ROLLBACK_IMPORT_STATUS": "1"},
    ],
)
def test_recovery_reports_if_running_pods_cannot_be_verified(tmp_path, failure):
    result, _ = _run_deploy(tmp_path, HEALTH_STATUS="1", **failure)

    assert result.returncode != 0
    assert "Previous application image restoration failed" in result.stderr
    assert "Rollback archive retained on the node" in result.stderr


def test_contract_migration_is_not_approved_by_default(tmp_path):
    result, commands = _run_deploy(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "CONTRACT_MIGRATION_APPROVED=false" in "\n".join(commands)


def test_deployment_flag_is_passed_to_migration_job(tmp_path):
    result, commands = _run_deploy(
        tmp_path,
        "--approve-contract-migrations",
    )

    assert result.returncode == 0, result.stderr
    joined = "\n".join(commands)
    assert "CONTRACT_MIGRATION_APPROVED=true" in joined
