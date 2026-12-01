"""Database schema, helpers and validation for the task manager."""
import re
import sqlite3
from datetime import datetime, timezone

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id            INTEGER PRIMARY KEY AUTOINCREMENT,
    username      TEXT    NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT    NOT NULL,
    role          TEXT    NOT NULL DEFAULT 'user' CHECK (role IN ('user', 'admin')),
    created_at    TEXT    NOT NULL
);

CREATE TABLE IF NOT EXISTS tasks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id     INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    title       TEXT    NOT NULL,
    description TEXT    NOT NULL DEFAULT '',
    status      TEXT    NOT NULL DEFAULT 'todo'
                CHECK (status IN ('todo', 'in_progress', 'done')),
    priority    TEXT    NOT NULL DEFAULT 'medium'
                CHECK (priority IN ('low', 'medium', 'high')),
    due_date    TEXT,
    created_at  TEXT    NOT NULL,
    updated_at  TEXT    NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_tasks_user ON tasks(user_id);
"""

STATUSES = ("todo", "in_progress", "done")
PRIORITIES = ("low", "medium", "high")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_]{3,30}$")


def utcnow():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(path):
    conn = connect(path)
    conn.executescript(SCHEMA)
    conn.commit()
    conn.close()


def validate_credentials(data):
    """Return (username, password, errors)."""
    errors = {}
    username = data.get("username")
    password = data.get("password")
    if not isinstance(username, str) or not USERNAME_RE.match(username.strip()):
        errors["username"] = "3-30 characters: letters, numbers, underscore only."
    if not isinstance(password, str) or len(password) < 6:
        errors["password"] = "Password must be at least 6 characters."
    return (username or "").strip(), password, errors


def validate_task(data, partial=False):
    """Validate task payload. Returns (clean_dict, errors_dict)."""
    clean, errors = {}, {}

    if not partial or "title" in data:
        title = data.get("title")
        if not isinstance(title, str) or not title.strip():
            errors["title"] = "Title is required."
        elif len(title.strip()) > 120:
            errors["title"] = "Title must be 120 characters or fewer."
        else:
            clean["title"] = title.strip()

    if "description" in data:
        desc = data.get("description")
        if desc is None:
            desc = ""
        if not isinstance(desc, str) or len(desc) > 2000:
            errors["description"] = "Description must be text up to 2000 characters."
        else:
            clean["description"] = desc.strip()

    if "status" in data:
        if data["status"] not in STATUSES:
            errors["status"] = f"Status must be one of: {', '.join(STATUSES)}."
        else:
            clean["status"] = data["status"]

    if "priority" in data:
        if data["priority"] not in PRIORITIES:
            errors["priority"] = f"Priority must be one of: {', '.join(PRIORITIES)}."
        else:
            clean["priority"] = data["priority"]

    if "due_date" in data:
        due = data["due_date"]
        if due in (None, ""):
            clean["due_date"] = None
        else:
            try:
                datetime.strptime(due, "%Y-%m-%d")
                clean["due_date"] = due
            except (TypeError, ValueError):
                errors["due_date"] = "Due date must be in YYYY-MM-DD format."

    return clean, errors
