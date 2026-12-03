
import os
from flask import Flask, render_template
from flask_wtf.csrf import CSRFProtect

from config import Config
from db import init_db, get_connection

from routes_visitor import visitor_bp
from routes_staff_auth import staff_auth_bp
from routes_staff import staff_bp
from routes_api import api_bp


def create_app():
    app = Flask(__name__)
    app.config.from_object(Config)

    # Initialize CSRF protection
    csrf = CSRFProtect(app)

    # Register blueprints
    app.register_blueprint(visitor_bp)
    app.register_blueprint(staff_auth_bp)
    app.register_blueprint(staff_bp)
    app.register_blueprint(api_bp)

    # Exempt read-only API blueprint from CSRF
    csrf.exempt(api_bp)

    @app.context_processor
    def inject_globals():
        from config import Config as C
        return {"STATUS_COLORS": C.STATUS_COLORS}

    @app.errorhandler(403)
    def forbidden(e):
        return render_template(
            "errors/403.html",
            description=getattr(e, "description", None)
        ), 403

    @app.errorhandler(404)
    def not_found(e):
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def server_error(e):
        return render_template("errors/500.html"), 500

    with app.app_context():
        init_db()
        _print_setup_hints()

    return app


def _print_setup_hints():
    """Print setup links for departments without staff accounts."""

    conn = get_connection()

    depts = conn.execute(
        "SELECT * FROM departments WHERE is_active = 1 ORDER BY id"
    ).fetchall()

    pending = []

    for d in depts:
        count = conn.execute(
            "SELECT COUNT(*) c FROM staff WHERE department_id = ?",
            (d["id"],)
        ).fetchone()["c"]

        if count == 0:
            pending.append(d["department_code"])

    if pending:
        print("[smart_queue] The following department staff portals have no account yet.")
        print("[smart_queue] Visit /staff/<department_code>/setup once for each:")

        for code in pending:
            print(f"[smart_queue] /staff/{code}/setup")


app = create_app()


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)
