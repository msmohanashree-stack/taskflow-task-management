"""Task Manager - Flask backend (auth + CRUD + real-time updates via SSE)."""
import json
import queue
from functools import wraps

from flask import (Flask, Response, g, jsonify, render_template, request,
                   session, stream_with_context)
from werkzeug.security import check_password_hash, generate_password_hash

import models
from config import Config
from events import EventBroker


def create_app(config_overrides=None):
    app = Flask(__name__)
    app.config.from_object(Config)
    if config_overrides:
        app.config.update(config_overrides)

    models.init_db(app.config["DATABASE"])
    broker = EventBroker()
    app.extensions["broker"] = broker

    # ------------------------------------------------------------------ helpers
    def get_db():
        if "db" not in g:
            g.db = models.connect(app.config["DATABASE"])
        return g.db

    @app.teardown_appcontext
    def close_db(_exc):
        db = g.pop("db", None)
        if db is not None:
            db.close()

    def error(message, status=400, details=None):
        body = {"error": message}
        if details:
            body["details"] = details
        return jsonify(body), status

    def current_user():
        uid = session.get("user_id")
        if uid is None:
            return None
        return get_db().execute(
            "SELECT id, username, role FROM users WHERE id = ?", (uid,)
        ).fetchone()

    def login_required(view):
        @wraps(view)
        def wrapper(*args, **kwargs):
            user = current_user()
            if user is None:
                session.clear()
                return error("Authentication required.", 401)
            g.user = user
            return view(*args, **kwargs)
        return wrapper

    def json_body():
        data = request.get_json(silent=True)
        return data if isinstance(data, dict) else None

    def find_task(task_id):
        """Authorization: owners see their tasks, admins see all."""
        row = get_db().execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            return None
        if g.user["role"] != "admin" and row["user_id"] != g.user["id"]:
            return None  # 404 instead of 403 so task ids are not leaked
        return row

    def notify(owner_id, action, task_id):
        broker.publish(owner_id, "task", {"action": action, "id": task_id})

    # -------------------------------------------------------------------- pages
    @app.get("/")
    def index():
        return render_template("index.html")

    # --------------------------------------------------------------------- auth
    @app.post("/api/auth/register")
    def register():
        data = json_body()
        if data is None:
            return error("Expected a JSON body.")
        username, password, errors = models.validate_credentials(data)
        if errors:
            return error("Validation failed.", 422, errors)
        db = get_db()
        if db.execute("SELECT 1 FROM users WHERE username = ?", (username,)).fetchone():
            return error("Validation failed.", 422, {"username": "Username already taken."})
        is_first = db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0
        cur = db.execute(
            "INSERT INTO users (username, password_hash, role, created_at) VALUES (?, ?, ?, ?)",
            (username, generate_password_hash(password),
             "admin" if is_first else "user", models.utcnow()),
        )
        db.commit()
        session.clear()
        session["user_id"] = cur.lastrowid
        user = db.execute("SELECT id, username, role FROM users WHERE id = ?",
                          (cur.lastrowid,)).fetchone()
        return jsonify(dict(user)), 201

    @app.post("/api/auth/login")
    def login():
        data = json_body()
        if data is None:
            return error("Expected a JSON body.")
        username = data.get("username")
        password = data.get("password")
        if not isinstance(username, str) or not isinstance(password, str):
            return error("Username and password are required.", 422)
        row = get_db().execute(
            "SELECT * FROM users WHERE username = ?", (username.strip(),)
        ).fetchone()
        if row is None or not check_password_hash(row["password_hash"], password):
            return error("Invalid username or password.", 401)
        session.clear()
        session["user_id"] = row["id"]
        return jsonify({"id": row["id"], "username": row["username"], "role": row["role"]})

    @app.post("/api/auth/logout")
    def logout():
        session.clear()
        return jsonify({"message": "Logged out."})

    @app.get("/api/auth/me")
    @login_required
    def me():
        return jsonify(dict(g.user))

    # -------------------------------------------------------------------- tasks
    @app.get("/api/tasks")
    @login_required
    def list_tasks():
        clauses, params = [], []
        if not (g.user["role"] == "admin" and request.args.get("scope") == "all"):
            clauses.append("t.user_id = ?")
            params.append(g.user["id"])

        status = request.args.get("status")
        if status:
            if status not in models.STATUSES:
                return error("Invalid status filter.", 422)
            clauses.append("t.status = ?")
            params.append(status)

        priority = request.args.get("priority")
        if priority:
            if priority not in models.PRIORITIES:
                return error("Invalid priority filter.", 422)
            clauses.append("t.priority = ?")
            params.append(priority)

        q = (request.args.get("q") or "").strip()
        if q:
            clauses.append("(t.title LIKE ? OR t.description LIKE ?)")
            params += [f"%{q}%", f"%{q}%"]

        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = get_db().execute(
            f"""SELECT t.*, u.username AS owner FROM tasks t
                JOIN users u ON u.id = t.user_id {where}
                ORDER BY
                  CASE t.priority WHEN 'high' THEN 0 WHEN 'medium' THEN 1 ELSE 2 END,
                  t.due_date IS NULL, t.due_date, t.id DESC""",
            params,
        ).fetchall()
        return jsonify([dict(r) for r in rows])

    @app.post("/api/tasks")
    @login_required
    def create_task():
        data = json_body()
        if data is None:
            return error("Expected a JSON body.")
        clean, errors = models.validate_task(data)
        if errors:
            return error("Validation failed.", 422, errors)
        now = models.utcnow()
        db = get_db()
        cur = db.execute(
            """INSERT INTO tasks (user_id, title, description, status, priority,
                                  due_date, created_at, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (g.user["id"], clean["title"], clean.get("description", ""),
             clean.get("status", "todo"), clean.get("priority", "medium"),
             clean.get("due_date"), now, now),
        )
        db.commit()
        notify(g.user["id"], "created", cur.lastrowid)
        row = db.execute("SELECT * FROM tasks WHERE id = ?", (cur.lastrowid,)).fetchone()
        return jsonify(dict(row)), 201

    @app.get("/api/tasks/<int:task_id>")
    @login_required
    def get_task(task_id):
        row = find_task(task_id)
        if row is None:
            return error("Task not found.", 404)
        return jsonify(dict(row))

    def update_task(task_id, partial):
        row = find_task(task_id)
        if row is None:
            return error("Task not found.", 404)
        data = json_body()
        if data is None:
            return error("Expected a JSON body.")
        clean, errors = models.validate_task(data, partial=partial)
        if errors:
            return error("Validation failed.", 422, errors)
        if not clean:
            return error("No valid fields to update.", 422)
        clean["updated_at"] = models.utcnow()
        sets = ", ".join(f"{col} = ?" for col in clean)
        db = get_db()
        db.execute(f"UPDATE tasks SET {sets} WHERE id = ?", (*clean.values(), task_id))
        db.commit()
        notify(row["user_id"], "updated", task_id)
        return jsonify(dict(db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,)).fetchone()))

    @app.put("/api/tasks/<int:task_id>")
    @login_required
    def replace_task(task_id):
        return update_task(task_id, partial=False)

    @app.patch("/api/tasks/<int:task_id>")
    @login_required
    def patch_task(task_id):
        return update_task(task_id, partial=True)

    @app.delete("/api/tasks/<int:task_id>")
    @login_required
    def delete_task(task_id):
        row = find_task(task_id)
        if row is None:
            return error("Task not found.", 404)
        db = get_db()
        db.execute("DELETE FROM tasks WHERE id = ?", (task_id,))
        db.commit()
        notify(row["user_id"], "deleted", task_id)
        return jsonify({"message": "Task deleted.", "id": task_id})

    @app.get("/api/stats")
    @login_required
    def stats():
        rows = get_db().execute(
            "SELECT status, COUNT(*) AS n FROM tasks WHERE user_id = ? GROUP BY status",
            (g.user["id"],),
        ).fetchall()
        counts = {s: 0 for s in models.STATUSES}
        counts.update({r["status"]: r["n"] for r in rows})
        counts["total"] = sum(counts[s] for s in models.STATUSES)
        return jsonify(counts)

    # ----------------------------------------------- real-time updates (SSE)
    @app.get("/api/stream")
    @login_required
    def stream():
        user_id = g.user["id"]
        q = broker.subscribe(user_id)

        @stream_with_context
        def gen():
            try:
                yield "retry: 3000\nevent: ready\ndata: {}\n\n"
                while True:
                    try:
                        event, data = q.get(timeout=20)
                        yield f"event: {event}\ndata: {json.dumps(data)}\n\n"
                    except queue.Empty:
                        yield ": keep-alive\n\n"
            finally:
                broker.unsubscribe(user_id, q)

        return Response(gen(), mimetype="text/event-stream",
                        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})

    @app.errorhandler(404)
    def not_found(_e):
        if request.path.startswith("/api/"):
            return error("Not found.", 404)
        return render_template("index.html"), 200

    @app.errorhandler(405)
    def method_not_allowed(_e):
        return error("Method not allowed.", 405)

    return app


if __name__ == "__main__":
    # threaded=True is required so SSE connections don't block other requests.
    create_app().run(host="0.0.0.0", port=5000, debug=True, threaded=True)
