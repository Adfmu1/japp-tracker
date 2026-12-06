from flask import request

from app import create_app


class TrustedIngressConfig:
    SECRET_KEY = "test-secret-key-that-is-at-least-32-characters"
    SQLALCHEMY_DATABASE_URI = "sqlite:///:memory:"
    TESTING = True
    WTF_CSRF_ENABLED = False
    RATELIMIT_ENABLED = True
    RATELIMIT_STORAGE_URI = "memory://"
    TRUSTED_PROXY_COUNT = 1


def test_registration_rate_limit_uses_client_ip_from_trusted_ingress():
    app = create_app(TrustedIngressConfig)
    client = app.test_client()
    ingress_address = "10.244.0.12"

    def submit_registration(client_ip):
        return client.post(
            "/register",
            headers={"X-Forwarded-For": client_ip},
            environ_overrides={"REMOTE_ADDR": ingress_address},
            data={
                "username": "ab",
                "email": "invalid",
                "password": "short",
                "confirm_password": "different",
            },
        )

    first_client_responses = [submit_registration("198.51.100.10") for _ in range(4)]
    other_client_response = submit_registration("203.0.113.20")

    assert [response.status_code for response in first_client_responses] == [
        200,
        200,
        200,
        429,
    ]
    assert other_client_response.status_code == 200


def test_forwarded_ip_is_ignored_when_no_proxy_is_trusted():
    class DirectConfig(TrustedIngressConfig):
        TRUSTED_PROXY_COUNT = 0

    app = create_app(DirectConfig)

    @app.get("/test-client-address")
    def test_client_address():
        return request.remote_addr or ""

    response = app.test_client().get(
        "/test-client-address",
        headers={"X-Forwarded-For": "198.51.100.10"},
        environ_overrides={"REMOTE_ADDR": "10.244.0.12"},
    )

    assert response.get_data(as_text=True) == "10.244.0.12"
