"""Rate-limit helpers (task 9.3). Limits themselves live in config (RATELIMIT_*)."""
from flask import current_app
from flask_jwt_extended import get_jwt_identity, verify_jwt_in_request
from flask_limiter.util import get_remote_address


def user_or_ip() -> str:
    """Key authenticated requests by user (so patients behind one NAT don't share a budget),
    anonymous / bad-token requests by client IP."""
    try:
        verify_jwt_in_request(optional=True)
        identity = get_jwt_identity()
    except Exception:  # expired / malformed token → the route itself will answer 401
        identity = None
    return f"user:{identity}" if identity else get_remote_address()


def config_limit(key: str):
    """Lazy limit string, read per request so tests/env can change it."""
    return lambda: current_app.config[key]


def failed_response(response) -> bool:
    """For login: only count failed attempts, so normal sign-ins never hit the limit."""
    return response.status_code >= 400
