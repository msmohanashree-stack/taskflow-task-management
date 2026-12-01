# TaskFlow - Task Management Web Application

A full-stack task manager: create, update, track and delete tasks with user accounts,
live updates and a responsive UI.

## Features
| Requirement | Implementation |
|---|---|
| Authentication & authorization | Register / login / logout with hashed passwords (Werkzeug) and secure session cookies. Users only see their own tasks; the first registered user is an **admin** who can view/edit all tasks. |
| CRUD for tasks | `POST/GET/PUT/PATCH/DELETE /api/tasks` with server-side validation, search and filters. |
| Real-time updates (optional) | Server-Sent Events (`/api/stream`). Open the app in two tabs - changes appear instantly. Falls back to 10 s polling if the stream drops. |
| Responsive design | CSS grid board: 3 columns on desktop, 1 column on tablet/mobile; dark mode supported. |

## Tech stack
- **Backend:** Python 3, Flask, SQLite (`sqlite3`)
- **Frontend:** HTML, CSS, vanilla JavaScript (no build step)
- **Tests:** `unittest` (25 tests)

## Project structure
```
task_manager/
├── app.py              # Flask app factory, routes (auth, tasks, stats, SSE)
├── config.py           # Configuration (env-based secrets)
├── models.py           # DB schema + validation helpers
├── events.py           # In-memory pub/sub for real-time updates
├── requirements.txt
├── templates/index.html
├── static/
│   ├── css/style.css
│   └── js/app.js
└── tests/test_app.py
```

## Run locally
```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
python app.py                   # http://localhost:5000
```
Register an account on the first screen - the first account becomes admin.

## Run the tests
```bash
python -m unittest discover -v
```

## API reference
All endpoints (except register/login) need a logged-in session. Bodies are JSON.

| Method | Endpoint | Description |
|---|---|---|
| POST | `/api/auth/register` | `{username, password}` -> creates account + logs in |
| POST | `/api/auth/login` | `{username, password}` |
| POST | `/api/auth/logout` | End session |
| GET | `/api/auth/me` | Current user |
| GET | `/api/tasks` | List. Query: `status`, `priority`, `q`, `scope=all` (admin only) |
| POST | `/api/tasks` | Create `{title, description?, status?, priority?, due_date?}` |
| GET | `/api/tasks/<id>` | Read one |
| PUT | `/api/tasks/<id>` | Full update (title required) |
| PATCH | `/api/tasks/<id>` | Partial update |
| DELETE | `/api/tasks/<id>` | Delete |
| GET | `/api/stats` | Counts per status |
| GET | `/api/stream` | SSE stream of task events |

Task fields: `status` = `todo | in_progress | done`, `priority` = `low | medium | high`,
`due_date` = `YYYY-MM-DD`.

## Security notes
- Passwords hashed with PBKDF2 (Werkzeug); never stored in plain text.
- Parameterised SQL everywhere (no SQL injection); UI renders text via `textContent` (no XSS).
- Other users' tasks return 404, so IDs are not leaked.
- Cookies are `HttpOnly` + `SameSite=Lax`.
- For production set `SECRET_KEY` and `SESSION_COOKIE_SECURE=1` (HTTPS) as environment variables.

## Deployment
SSE keeps connections open, so use threads:
```bash
pip install gunicorn
SECRET_KEY=change-me gunicorn -w 1 --threads 16 -b 0.0.0.0:8000 "app:create_app()"
```
(The in-memory broker is per-process; for multiple workers swap `events.py` for Redis pub/sub.)
