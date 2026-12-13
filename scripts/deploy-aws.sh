#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
TF_DIR="$ROOT/infra/aws"
CONTRACT_APPROVED=false
if [[ "${1:-}" == "--approve-contract-migrations" && $# -eq 1 ]]; then
  CONTRACT_APPROVED=true
elif (($# > 0)); then
  printf 'Usage: %s [--approve-contract-migrations]\n' "$0" >&2
  exit 2
fi

: "${DUCKDNS_TOKEN:?Set DUCKDNS_TOKEN in the environment; it is never stored by this script}"

KEY_PATH="$(terraform -chdir="$TF_DIR" output -raw ssh_private_key_path)"
PUBLIC_IP="$(terraform -chdir="$TF_DIR" output -raw public_ip)"
SSH=(ssh -i "$KEY_PATH" -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new "ubuntu@$PUBLIC_IP")

if ! deployed_image="$("${SSH[@]}" \
  "sudo k0s kubectl -n japp get deployment japp --ignore-not-found -o jsonpath='{.spec.template.spec.containers[?(@.name==\"app\")].image}'")"; then
  printf 'Unable to inspect the japp Deployment. Check SSH and Kubernetes access before retrying.\n' >&2
  exit 1
fi
if [[ -z "$deployed_image" ]]; then
  printf 'No deployed japp app image found. See "Prepare a fresh cluster" in README.md before running a release.\n' >&2
  exit 1
fi

DB_ENDPOINT="$(terraform -chdir="$TF_DIR" output -raw db_endpoint)"
DB_PASSWORD="$(terraform -chdir="$TF_DIR" output -raw db_password)"
DB_USERNAME="$(terraform -chdir="$TF_DIR" output -raw db_username)"
DB_NAME="$(terraform -chdir="$TF_DIR" output -raw db_name)"

SECRET_FILE="$(mktemp)"
TOKEN_FILE="$(mktemp)"
remote_dir=""
keep_rollback_archive=false
chmod 600 "$SECRET_FILE"
chmod 600 "$TOKEN_FILE"
printf '%s' "$DUCKDNS_TOKEN" >"$TOKEN_FILE"
cleanup() {
  rm -f "$SECRET_FILE" "$TOKEN_FILE"
  if [[ -n "$remote_dir" && "$keep_rollback_archive" == false ]]; then
    "${SSH[@]}" "sudo rm -r -- $remote_dir" ||
      printf 'Unable to remove the temporary release directory on the node: %s\n' "$remote_dir" >&2
  fi
}
trap cleanup EXIT

DB_URL="$(
  DB_USERNAME="$DB_USERNAME" \
    DB_PASSWORD="$DB_PASSWORD" \
    DB_ENDPOINT="$DB_ENDPOINT" \
    DB_NAME="$DB_NAME" \
    python3 -c '
from os import environ
from urllib.parse import quote

username = quote(environ["DB_USERNAME"], safe="")
password = quote(environ["DB_PASSWORD"], safe="")
endpoint = environ["DB_ENDPOINT"]
database = quote(environ["DB_NAME"], safe="")
print(f"postgresql://{username}:{password}@{endpoint}:5432/{database}")
'
)"

release_id="$(openssl rand -hex 12)"
release_image="japp-tracker:aws-${release_id}"
docker build --platform linux/amd64 --tag "$release_image" "$ROOT"
docker save "$release_image" | "${SSH[@]}" 'sudo k0s ctr images import -'

remote_dir="$("${SSH[@]}" 'mktemp -d /tmp/japp-release.XXXXXXXX')"
if [[ ! "$remote_dir" =~ ^/tmp/japp-release\.[a-zA-Z0-9]{8}$ ]]; then
  remote_dir=""
  printf 'Unable to create a private release directory on the node.\n' >&2
  exit 1
fi
tar -C "$ROOT" -cf - k8s/base | "${SSH[@]}" "tar -xf - -C $remote_dir"
"${SSH[@]}" "sudo k0s kubectl apply -f $remote_dir/k8s/base/namespace.yaml"

SECRET_KEY_B64="$("${SSH[@]}" \
  "sudo k0s kubectl -n japp get secret japp-secrets --ignore-not-found -o jsonpath='{.data.SECRET_KEY}'")"
if [[ -n "$SECRET_KEY_B64" ]]; then
  SECRET_KEY="$(printf '%s' "$SECRET_KEY_B64" | base64 --decode)"
else
  SECRET_KEY="$(openssl rand -hex 32)"
fi

printf 'SECRET_KEY=%s\nDB_URL=%s\nCONTRACT_MIGRATION_APPROVED=%s\n' \
  "$SECRET_KEY" "$DB_URL" "$CONTRACT_APPROVED" >"$SECRET_FILE"
kubectl_secret="$(
  kubectl create secret generic japp-secrets \
    --namespace japp \
    --from-env-file="$SECRET_FILE" \
    --dry-run=client \
    --output=yaml
)"
printf '%s\n' "$kubectl_secret" | "${SSH[@]}" 'sudo k0s kubectl apply -f -'
unset DB_URL DB_PASSWORD DB_USERNAME SECRET_KEY SECRET_KEY_B64 kubectl_secret
"${SSH[@]}" "sudo k0s kubectl apply -f $remote_dir/k8s/base/app-config.yaml"
MIGRATION_JOB="$("${SSH[@]}" \
  "bash -o pipefail -c 'sed \"s#japp-tracker:0.1.0#${release_image}#g\" $remote_dir/k8s/base/migration-job.yaml | sudo k0s kubectl create -f - -o name'")"
if ! "${SSH[@]}" \
  "sudo k0s kubectl -n japp wait --for=condition=complete $(printf '%q' "$MIGRATION_JOB") --timeout=5m"; then
  printf 'Migration job failed. Permitted expansion revisions may already have been applied; database changes are never automatically reversed. Check the job output securely before retrying.\n' >&2
  exit 1
fi
migration_image_id="$("${SSH[@]}" \
  "sudo k0s kubectl -n japp get pods -l batch.kubernetes.io/job-name=$(printf '%q' "${MIGRATION_JOB#*/}") --field-selector=status.phase=Succeeded -o jsonpath='{.items[*].status.containerStatuses[?(@.name==\"migrate\")].imageID}'")"
if [[ -z "$migration_image_id" || "$migration_image_id" == *[[:space:]]* ]]; then
  printf 'Unable to identify the image used by the completed migration job.\n' >&2
  exit 1
fi

running_image_id() {
  local expected_image="$1"
  if ! "${SSH[@]}" 'sudo k0s kubectl -n japp get pods -l app=japp -o json' |
    python3 -c '
import json
import sys

expected = sys.argv[1]
pods = [
    pod for pod in json.load(sys.stdin)["items"]
    if not pod["metadata"].get("deletionTimestamp")
]
if not pods or not all(
    any(container["name"] == "app" and container["image"] == expected
        for container in pod["spec"]["containers"])
    and any(status["name"] == "app" and status.get("ready")
            and status.get("imageID") and "running" in status.get("state", {})
            for status in pod.get("status", {}).get("containerStatuses", []))
    for pod in pods
):
    sys.exit(1)
image_ids = {
    status["imageID"] for pod in pods for status in pod["status"]["containerStatuses"]
    if status["name"] == "app"
}
if len(image_ids) != 1:
    sys.exit(1)
print(next(iter(image_ids)))
' "$expected_image"; then
    printf 'Unable to verify ready application pods for image %s.\n' "$expected_image" >&2
    return 1
  fi
}

verify_public_endpoints() {
  local endpoint http_code
  local host=japp-tracker.duckdns.org resolved_ips
  if ! resolved_ips="$(getent ahostsv4 "$host" | awk '{print $1}' | sort -u)" ||
    [[ "$resolved_ips" != "$PUBLIC_IP" ]]; then
    printf 'Public DNS for %s does not resolve to the release node (%s).\n' "$host" "$PUBLIC_IP" >&2
    return 1
  fi
  for endpoint in healthz readyz; do
    if ! http_code="$(curl --fail --silent --show-error \
      --retry 5 --retry-delay 2 --retry-max-time 30 --max-time 10 \
      --noproxy "$host" --resolve "$host:443:$PUBLIC_IP" \
      --output /dev/null --write-out '%{http_code}' "https://$host/$endpoint")" ||
      [[ "$http_code" != 200 ]]; then
      printf 'Public HTTPS /%s check failed (HTTP %s).\n' "$endpoint" "${http_code:-unknown}" >&2
      return 1
    fi
  done
}

restore_previous_image() {
  local restore_failed=0
  printf 'Application rollout or public health check failed; restoring previous app image.\n' >&2
  if ! "${SSH[@]}" "sudo k0s ctr images import --platform linux/amd64 $remote_dir/rollback.tar" >&2; then
    restore_failed=1
  fi
  if ! "${SSH[@]}" \
    "sudo k0s kubectl -n japp set image deployment/japp $(printf '%q' "app=$PREVIOUS_IMAGE")" >&2; then
    restore_failed=1
  fi
  if ! "${SSH[@]}" \
    'sudo k0s kubectl -n japp rollout status deployment/japp --timeout=5m' >&2; then
    restore_failed=1
  fi
  local restored_image
  if ! restored_image="$("${SSH[@]}" \
    "sudo k0s kubectl -n japp get deployment japp -o jsonpath='{.spec.template.spec.containers[?(@.name==\"app\")].image}'")" ||
    [[ "$restored_image" != "$PREVIOUS_IMAGE" ]]; then
    restore_failed=1
  fi
  local restored_image_id
  if ! restored_image_id="$(running_image_id "$PREVIOUS_IMAGE")" ||
    [[ -z "$PREVIOUS_IMAGE_ID" || "$restored_image_id" != "$PREVIOUS_IMAGE_ID" ]] ||
    ! verify_public_endpoints; then
    restore_failed=1
  fi
  if ((restore_failed)); then
    keep_rollback_archive=true
    printf 'Previous application image restoration failed; manual recovery is required.\n' >&2
    printf 'Rollback archive retained on the node: %s/rollback.tar\n' "$remote_dir" >&2
  else
    printf 'Previous application image restored and verified.\n' >&2
  fi
  return 1
}

if ! PREVIOUS_IMAGE="$("${SSH[@]}" \
  "sudo k0s kubectl -n japp get deployment japp -o jsonpath='{.spec.template.spec.containers[?(@.name==\"app\")].image}'")" ||
  [[ -z "$PREVIOUS_IMAGE" ]]; then
  printf 'Unable to determine deployed application image for rollback. Review the completed migration job before retrying.\n' >&2
  exit 1
fi

PREVIOUS_IMAGE_ID="$(running_image_id "$PREVIOUS_IMAGE")" || PREVIOUS_IMAGE_ID=""
rollback_image="$PREVIOUS_IMAGE"
if [[ "$rollback_image" == japp-tracker:* ]]; then
  rollback_image="docker.io/library/$rollback_image"
fi
if ! "${SSH[@]}" \
  "sudo k0s ctr images export --platform linux/amd64 $remote_dir/rollback.tar $(printf '%q' "$rollback_image")"; then
  printf 'Unable to retain the previous image for rollback; the Deployment was not updated.\n' >&2
  exit 1
fi

if ! (kubectl kustomize "$ROOT/k8s/aws" |
  sed "s#^\([[:space:]]*image: \)japp-tracker:aws\$#\1${release_image}#" |
  "${SSH[@]}" 'sudo k0s kubectl apply -f -'); then
  restore_previous_image
fi

if ! "${SSH[@]}" 'sudo k0s kubectl -n japp rollout status deployment/japp --timeout=5m'; then
  restore_previous_image
fi
if ! active_image_id="$(running_image_id "$release_image")" ||
  [[ "$active_image_id" != "$migration_image_id" ]]; then
  printf 'Application pods do not match the migration job image ID.\n' >&2
  restore_previous_image
fi

if ! curl --fail --silent \
  --get \
  --data-urlencode "domains=japp-tracker" \
  --data-urlencode "token@${TOKEN_FILE}" \
  --data-urlencode "ip=${PUBLIC_IP}" \
  "https://www.duckdns.org/update" \
  --output /dev/null; then
  restore_previous_image
fi

if ! verify_public_endpoints; then
  restore_previous_image
fi

printf 'Application image %s deployed at https://japp-tracker.duckdns.org\n' "$release_image"
