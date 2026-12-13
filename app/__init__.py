import logging
import uuid

from flask import Flask, Response, g, render_template
from flask_login import LoginManager
from flask_migrate import Migrate
from flask_wtf import CSRFProtect
from werkzeug.middleware.proxy_fix import ProxyFix

from .config import get_config
from .deploy_migrations import register_deploy_migrations_command
from .extensions import limiter
from .models import User, db
from .observability import (
    configure_json_logging,
    log_request_failure,
    mark_request_failure,
)
from .routes.account import bp as account_bp
from .routes.api import bp as api_bp
from .routes.applications import bp as applications_bp
from .routes.auth import bp as auth_bp
from .routes.main import bp as main_bp

login_manager = LoginManager()
csrf = CSRFProtect()


class RequestAwareFlask(Flask):
    def log_exception(self, exc_info: tuple) -> None:
        """Defer safe exception logging until the response status is known."""
        g.unhandled_exception_type = exc_info[0].__name__


@login_manager.user_loader
def load_user(user_id: str) -> User | None:
    try:
        return db.session.get(User, uuid.UUID(user_id))
    except (ValueError, TypeError):
        return None


def create_app(config_object: type | None = None) -> Flask:
    app = RequestAwareFlask(__name__)
    app.config.from_object(config_object or get_config())
    trusted_proxy_count = app.config.get("TRUSTED_PROXY_COUNT", 0)
    if trusted_proxy_count:
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=trusted_proxy_count,
            x_proto=trusted_proxy_count,
        )
    configure_json_logging(app)

    @app.before_request
    def assign_request_id() -> None:
        g.request_id = uuid.uuid4().hex

    @app.after_request
    def add_request_id_and_log_failure(response: Response) -> Response:
        response.headers["X-Request-ID"] = g.request_id
        return log_request_failure(response)

    db.init_app(app)
    Migrate(app, db)
    register_deploy_migrations_command(app)
    csrf.init_app(app)
    csrf.exempt(api_bp)
    limiter.init_app(app)
    login_manager.init_app(app)
    # Flask-Login initializes this to None but expects an endpoint name here.
    login_manager.login_view = "auth.login"  # pyright: ignore[reportAttributeAccessIssue]

    @app.errorhandler(429)
    def ratelimit_handler(error: Exception) -> tuple[str, int]:
        mark_request_failure("rate_limit_exceeded", level=logging.WARNING)
        return render_template("ratelimit.html"), 429

    # A process-local store cannot enforce limits across workers or survive a
    # restart, so flag any memory-backed scheme outside local development.
    if (
        "memory://" in str(app.config["RATELIMIT_STORAGE_URI"])
        and not app.debug
        and not app.testing
    ):
        app.logger.warning(
            "Rate limits use in-memory storage; set RATELIMIT_STORAGE_URI to a "
            "shared backend in production so limits span workers and restarts."
        )

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(account_bp)
    app.register_blueprint(applications_bp)
    app.register_blueprint(api_bp)

    return app
