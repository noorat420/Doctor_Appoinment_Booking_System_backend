import os

from flask import Flask
from flask_cors import CORS
from werkzeug.middleware.proxy_fix import ProxyFix

from cli import register_cli
from config import validate_config
from extensions import create_limiter, init_extensions
from routes import register_routes
from utils.errors import register_error_handlers
from utils.validation import register_validation_handler


LOCAL_DEV_ORIGINS = [
    "http://localhost:5173",
    "http://127.0.0.1:5173",
    "http://localhost:3000",
]


def cors_origins() -> list[str]:
    """Allowed frontend origins. Set CORS_ORIGINS (comma-separated) when deploying,
    e.g. "https://www.example.com,https://example.com"; defaults to local dev."""
    raw = os.getenv("CORS_ORIGINS", "")
    origins = [o.strip().rstrip("/") for o in raw.split(",") if o.strip()]
    return origins or LOCAL_DEV_ORIGINS


def create_app(config_overrides: dict | None = None) -> Flask:
    """Build the Flask app. Env loading (.env) is the caller's job, so tests stay isolated."""
    app = Flask(__name__)
    app.config.from_object("config.Config")
    if config_overrides:
        app.config.update(config_overrides)
    validate_config(app)

    hops = app.config.get("TRUSTED_PROXY_HOPS", 0)
    if hops:
        # Trust exactly `hops` proxies' X-Forwarded-* headers (never more — clients can forge them).
        app.wsgi_app = ProxyFix(app.wsgi_app, x_for=hops, x_proto=hops)

    CORS(app, origins=cors_origins(), supports_credentials=True)

    init_extensions(app)
    register_routes(app, create_limiter(app))
    register_validation_handler(app)
    register_error_handlers(app)
    register_cli(app)
    return app
