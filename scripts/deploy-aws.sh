#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
TF_DIR="$ROOT/infra/aws"
KEY_PATH="$(terraform -chdir="$TF_DIR" output -raw ssh_private_key_path)"
PUBLIC_IP="$(terraform -chdir="$TF_DIR" output -raw public_ip)"
DB_ENDPOINT="$(terraform -chdir="$TF_DIR" output -raw db_endpoint)"
DB_PASSWORD="$(terraform -chdir="$TF_DIR" output -raw db_password)"
DB_USERNAME="$(terraform -chdir="$TF_DIR" output -raw db_username)"
DB_NAME="$(terraform -chdir="$TF_DIR" output -raw db_name)"

: "${DUCKDNS_TOKEN:?Set DUCKDNS_TOKEN in the environment; it is never stored by this script}"

SSH=(ssh -i "$KEY_PATH" -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new "ubuntu@$PUBLIC_IP")
SECRET_KEY="$(openssl rand -hex 32)"
DB_URL="postgresql://${DB_USERNAME}:${DB_PASSWORD}@${DB_ENDPOINT}:5432/${DB_NAME}"

docker build --tag japp-tracker:aws "$ROOT"
docker save japp-tracker:aws | "${SSH[@]}" 'sudo k0s ctr images import -'

tar -C "$ROOT" -cf - k8s/base k8s/aws | "${SSH[@]}" 'sudo mkdir -p /tmp/japp-tracker && sudo tar -xf - -C /tmp/japp-tracker'
"${SSH[@]}" 'sudo k0s kubectl apply -f /tmp/japp-tracker/k8s/base/namespace.yaml'

kubectl_secret="$(
  kubectl create secret generic japp-secrets \
    --namespace japp \
    --from-literal=SECRET_KEY="$SECRET_KEY" \
    --from-literal=DB_URL="$DB_URL" \
    --dry-run=client \
    --output=yaml
)"
printf '%s\n' "$kubectl_secret" | "${SSH[@]}" 'sudo k0s kubectl apply -f -'
"${SSH[@]}" 'sudo k0s kubectl apply -f /tmp/japp-tracker/k8s/base/app-config.yaml'
MIGRATION_JOB="$("${SSH[@]}" \
  "sed 's#japp-tracker:0.1.0#japp-tracker:aws#g' /tmp/japp-tracker/k8s/base/migration-job.yaml | sudo k0s kubectl create -f - -o name")"
"${SSH[@]}" "sudo k0s kubectl -n japp wait --for=condition=complete ${MIGRATION_JOB#job/} --timeout=5m"
"${SSH[@]}" 'sudo k0s kubectl apply -k /tmp/japp-tracker/k8s/aws'

curl --fail --silent --show-error \
  "https://www.duckdns.org/update?domains=japp-tracker&token=${DUCKDNS_TOKEN}&ip=${PUBLIC_IP}" \
  --output /dev/null

printf 'Application deployed at http://japp-tracker.duckdns.org\n'
