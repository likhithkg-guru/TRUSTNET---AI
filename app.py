"""TRUSTNET AI - Flask application factory.  Run:  python app.py"""
import os
import secrets

from flask import Flask, jsonify, render_template, request, session
from flask_wtf.csrf import CSRFProtect, CSRFError
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

from config import Config
from database.db import db

csrf = CSRFProtect()


def create_app(test_config=None):
    app = Flask(__name__)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)
    for key in ("UPLOAD_FOLDER", "REPORT_FOLDER"):
        os.makedirs(app.config[key], exist_ok=True)
    os.makedirs(os.path.join(os.path.dirname(os.path.abspath(__file__)), "instance"), exist_ok=True)

    db.init_app(app)
    csrf.init_app(app)

    from routes.main_routes import bp as main_bp
    from routes.before_routes import bp as before_bp
    from routes.after_routes import bp as after_bp
    from routes.graph_routes import bp as graph_bp
    from routes.media_routes import bp as media_bp
    for bp in (main_bp, before_bp, after_bp, graph_bp, media_bp):
        app.register_blueprint(bp)

    with app.app_context():
        import database.models  # noqa: F401
        from database.migrate import ensure_schema
        ensure_schema()

    @app.before_request
    def ensure_session():
        if "sid" not in session:
            session["sid"] = secrets.token_hex(16)
            session.permanent = True

    import time
    from collections import defaultdict, deque
    hits = defaultdict(deque)

    @app.before_request
    def rate_limit():
        """Simple in-memory sliding-window limiter (prototype). Use Redis-backed limits in production."""
        if app.config.get("TESTING") or request.method not in ("POST", "PUT", "PATCH", "DELETE") \
                or not request.path.startswith("/api/"):
            return None
        heavy = "/evidence" in request.path or "deepfake" in request.path or "package" in request.path
        limit = app.config["RATE_LIMIT_UPLOADS_PER_MIN"] if heavy else app.config["RATE_LIMIT_PER_MIN"]
        key = (session.get("sid") or request.remote_addr, heavy)
        q, now = hits[key], time.time()
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= limit:
            return jsonify(ok=False, error="Too many requests. Please wait a minute and try again."), 429
        q.append(now)
        return None

    @app.after_request
    def security_headers(resp):
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        resp.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "frame-ancestors 'none'; form-action 'self'; media-src 'self'")
        return resp

    def wants_json():
        return request.path.startswith("/api/") or request.accept_mimetypes.best == "application/json"

    def error_response(code, message):
        if wants_json():
            return jsonify(ok=False, error=message), code
        return render_template("about.html", error_code=code, error_message=message, page="about"), code

    @app.errorhandler(CSRFError)
    def _csrf(e):
        return error_response(400, "Security token missing or expired. Reload the page and try again.")

    @app.errorhandler(RequestEntityTooLarge)
    def _large(e):
        return error_response(413, "Upload too large. The request limit is 25 MB.")

    @app.errorhandler(HTTPException)
    def _http(e):
        return error_response(e.code or 500, e.description)

    @app.errorhandler(Exception)
    def _unhandled(e):
        app.logger.error("Unhandled %s", e.__class__.__name__)  # class only: never log user content
        db.session.rollback()
        return error_response(500, "Something went wrong on the server. Please try again.")

    return app


app = create_app()

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=5000, debug=os.getenv("FLASK_DEBUG") == "1")
