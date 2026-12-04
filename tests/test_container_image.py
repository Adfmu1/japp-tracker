from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_container_uses_gunicorn_in_production_mode():
    dockerfile = (ROOT / "Dockerfile").read_text()

    assert "APP_ENV=production" in dockerfile
    assert "USER 10001:10001" in dockerfile
    assert 'CMD ["gunicorn"' in dockerfile
    assert "flask run" not in dockerfile


def test_gunicorn_is_a_pinned_runtime_dependency():
    requirements = (ROOT / "requirements.txt").read_text()

    assert "gunicorn==" in requirements


def test_redis_client_is_pinned_for_shared_rate_limiting():
    requirements = (ROOT / "requirements.txt").read_text()

    assert "redis==" in requirements


def test_kubernetes_defines_single_persistent_postgres_and_headless_service():
    database = (ROOT / "k8s/base/database.yaml").read_text()

    assert "kind: StatefulSet" in database
    assert "replicas: 1" in database
    assert "clusterIP: None" in database
    assert "storage: 10Gi" in database
    assert "image: postgres:17-alpine" in database
    assert "pg_isready" in database


def test_app_hpa_scales_between_one_and_two_on_cpu_and_memory():
    app_manifest = (ROOT / "k8s/base/app.yaml").read_text()

    assert "minReplicas: 1" in app_manifest
    assert "maxReplicas: 2" in app_manifest
    assert "name: cpu" in app_manifest
    assert "name: memory" in app_manifest
    assert "averageUtilization: 70" in app_manifest


def test_deployment_waits_for_migrations_before_app_rollout():
    deploy_script = (ROOT / "k8s/deploy-k3d.sh").read_text()

    assert "rollout status statefulset/postgres" in deploy_script
    assert "kubectl create -f k8s/base/migration-job.yaml" in deploy_script
    assert "kubectl apply -k k8s/k3d" in deploy_script
    assert deploy_script.index("kubectl -n japp wait --for=condition=complete") < (
        deploy_script.index("kubectl apply -k k8s/k3d")
    )


def test_private_age_key_is_ignored():
    gitignore = (ROOT / ".gitignore").read_text()

    assert ".age.key" in gitignore
