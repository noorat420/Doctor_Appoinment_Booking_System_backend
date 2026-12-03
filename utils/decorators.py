from functools import wraps

from flask import jsonify
from flask_jwt_extended import get_jwt, get_jwt_identity, verify_jwt_in_request

VALID_ROLES = ("patient", "doctor", "manager")


def roles_required(*roles: str):
    """Require a valid JWT whose `role` claim is one of `roles`.

    Includes verify_jwt_in_request(), so @jwt_required() is never needed alongside it.
    Missing/invalid/expired token -> 401 (via JWT error loaders); wrong role -> 403.
    """
    if not roles or any(r not in VALID_ROLES for r in roles):
        raise ValueError(f"roles_required needs one or more of {VALID_ROLES}, got {roles}")

    def wrapper(fn):
        @wraps(fn)
        def decorator(*args, **kwargs):
            verify_jwt_in_request()
            if get_jwt().get("role") not in roles:
                return jsonify({"error": "Forbidden"}), 403
            return fn(*args, **kwargs)
        return decorator
    return wrapper


# One guard per role. A route takes exactly one of these, or roles_required(...) when it is
# genuinely shared (only /auth/me).
require_patient = roles_required("patient")
require_doctor = roles_required("doctor")
require_manager = roles_required("manager")


def current_user_id() -> int:
    """User id from the verified JWT identity (stored as str(user.id))."""
    return int(get_jwt_identity())


def current_role() -> str | None:
    return get_jwt().get("role")


def register_jwt_error_handlers(jwt) -> None:
    """Consistent 401 JSON for every token failure."""

    @jwt.unauthorized_loader
    def _missing_token(reason: str):
        return jsonify({"error": "Authentication required"}), 401

    @jwt.invalid_token_loader
    def _invalid_token(reason: str):
        return jsonify({"error": "Invalid token"}), 401

    @jwt.expired_token_loader
    def _expired_token(jwt_header, jwt_payload):
        return jsonify({"error": "Session expired, please log in again"}), 401

    @jwt.revoked_token_loader
    def _revoked_token(jwt_header, jwt_payload):
        return jsonify({"error": "Token has been revoked"}), 401

    @jwt.needs_fresh_token_loader
    def _needs_fresh(jwt_header, jwt_payload):
        return jsonify({"error": "Fresh login required"}), 401

    @jwt.user_lookup_error_loader
    def _user_lookup_error(jwt_header, jwt_payload):
        return jsonify({"error": "Authentication required"}), 401
