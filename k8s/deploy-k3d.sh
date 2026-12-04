#!/usr/bin/env bash
set -euo pipefail

IMAGE="${IMAGE:-japp-tracker:0.1.0}"
SECRET_FILE="${SECRET_FILE:-k8s/secrets.enc.yaml}"
AGE_KEY_FILE="${SOPS_AGE_KEY_FILE:-.age.key}"
INGRESS_NGINX_CHART_VERSION="${INGRESS_NGINX_CHART_VERSION:-4.15.1}"

for tool in k3d kubectl sops helm docker; do
  command -v "$tool" >/dev/null || {
    printf 'Missing required command: %s\n' "$tool" >&2
    exit 1
  }
done

test -f "$AGE_KEY_FILE" || {
  printf 'Age private key missing: %s\n' "$AGE_KEY_FILE" >&2
  exit 1
}
test -f "$SECRET_FILE" || {
  printf 'Encrypted secret manifest missing: %s\n' "$SECRET_FILE" >&2
  exit 1
}

if ! k3d cluster list | awk 'NR > 1 && $1 == "japp" { found=1 } END { exit !found }'; then
  k3d cluster create --config k8s/k3d/cluster.yaml
fi
kubectl config use-context k3d-japp

docker image inspect "$IMAGE" >/dev/null
k3d image import "$IMAGE" --cluster japp

helm upgrade --install ingress-nginx ingress-nginx \
  --repo https://kubernetes.github.io/ingress-nginx \
  --version "$INGRESS_NGINX_CHART_VERSION" \
  --namespace ingress-nginx --create-namespace \
  --set controller.service.type=NodePort \
  --set controller.service.nodePorts.http=30080 \
  --set controller.service.nodePorts.https=30443
kubectl -n ingress-nginx rollout status deployment/ingress-nginx-controller \
  --timeout=180s

kubectl apply -f k8s/base/namespace.yaml
SOPS_AGE_KEY_FILE="$AGE_KEY_FILE" sops --decrypt "$SECRET_FILE" |
  kubectl apply -f -
kubectl apply -f k8s/base/app-config.yaml

kubectl apply -f k8s/base/database.yaml -f k8s/base/redis.yaml
kubectl -n japp rollout status statefulset/postgres --timeout=180s
kubectl -n japp rollout status deployment/redis --timeout=120s

JOB="$(
  kubectl create -f k8s/base/migration-job.yaml -o name
)"
kubectl -n japp wait --for=condition=complete "$JOB" --timeout=300s

kubectl apply -k k8s/k3d
kubectl apply -f k8s/base/ingress.yaml
kubectl -n japp rollout status deployment/japp --timeout=180s
