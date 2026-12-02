"""JSON error responses for everything that isn't a ValidationError / JWT error.

Every error the API returns has the same shape: {"error": "<human message>"}
(+ "fields" for validation errors). Internal details (str(e), tracebacks) are
logged, never returned.
"""
from flask import jsonify
from werkzeug.exceptions import HTTPException

HTTP_MESSAGES = {
    400: "Bad request",
    404: "Not found",
    405: "Method not allowed",
    413: "Request is too large",
    415: "Request body must be JSON",
    429: "Too many attempts. Please wait a minute and try again.",
}


def register_error_handlers(app) -> None:
    @app.errorhandler(HTTPException)
    def _http_error(err: HTTPException):
        response = jsonify({"error": HTTP_MESSAGES.get(err.code, err.name)})
        response.status_code = err.code or 500
        # Keep headers the exception carries (e.g. Allow on 405, Retry-After on 429).
        headers = err.get_headers() if err.response is None else list(err.response.headers.items())
        for key, value in headers:
            if key.lower() != "content-type":
                response.headers.setdefault(key, value)
        return response

    @app.errorhandler(Exception)
    def _unexpected_error(err: Exception):
        if isinstance(err, HTTPException):
            return _http_error(err)
        app.logger.exception("Unhandled error")
        return jsonify({"error": "Something went wrong, please try again"}), 500
