#!/usr/bin/env bash
set -euo pipefail

AGE_KEY_FILE="${SOPS_AGE_KEY_FILE:-.age.key}"
OUTPUT="${1:-k8s/secrets.enc.yaml}"

for tool in age-keygen sops python3; do
  command -v "$tool" >/dev/null || {
    printf 'Missing required command: %s\n' "$tool" >&2
    exit 1
  }
done

test -f "$AGE_KEY_FILE" || {
  printf 'Age private key missing: %s\n' "$AGE_KEY_FILE" >&2
  exit 1
}
: "${SECRET_KEY:?Set SECRET_KEY in the environment}"
: "${POSTGRES_PASSWORD:?Set POSTGRES_PASSWORD in the environment}"
test "${#SECRET_KEY}" -ge 32 || {
  printf 'SECRET_KEY must be at least 32 characters.\n' >&2
  exit 1
}
[[ "$POSTGRES_PASSWORD" =~ ^[A-Za-z0-9_-]+$ ]] || {
  printf 'POSTGRES_PASSWORD must use URL-safe characters (letters, digits, _ or -).\n' >&2
  exit 1
}

recipient="$(age-keygen -y "$AGE_KEY_FILE")"
temp_file="$(mktemp)"
chmod 600 "$temp_file"
trap 'rm -f "$temp_file"' EXIT

SECRET_KEY="$SECRET_KEY" POSTGRES_PASSWORD="$POSTGRES_PASSWORD" \
  python3 - "$temp_file" <<'PY'
import json
import os
import sys

password = os.environ["POSTGRES_PASSWORD"]
data = {
    "SECRET_KEY": os.environ["SECRET_KEY"],
    "POSTGRES_PASSWORD": password,
    "DB_URL": (
        "postgresql://japp:"
        + password
        + "@postgres-0.postgres.japp.svc.cluster.local:5432/japp"
    ),
}

with open(sys.argv[1], "w", encoding="utf-8") as secret_file:
    secret_file.write(
        "apiVersion: v1\n"
        "kind: Secret\n"
        "metadata:\n"
        "  name: japp-secrets\n"
        "  namespace: japp\n"
        "type: Opaque\n"
        "stringData:\n"
    )
    for key, value in data.items():
        secret_file.write(f"  {key}: {json.dumps(value)}\n")
PY

mkdir -p "$(dirname "$OUTPUT")"
sops --encrypt --age "$recipient" --input-type yaml --output-type yaml \
  "$temp_file" > "$OUTPUT"
printf 'Wrote SOPS-encrypted Kubernetes secret manifest to %s\n' "$OUTPUT"
