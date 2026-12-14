# UniTrack 2.0 — Current Architecture

**Audit Date:** 2026-12-20  
**Application:** Industrial Uniform Inventory and Distribution Management System

---

## 1. High-Level Architecture

The application follows a **Flask Blueprint MVC-style** architecture:

```
Browser (HTML/CSS/Jinja2)
   │
   ▼
Gunicorn / Flask WSGI (app.py -> create_app())
   │
   ├── Blueprints (controllers/*.py)
   │     ├── main_bp        -> /
   │     ├── db_bp          -> /test-db
   │     ├── auth_bp        -> /login, /register, /logout
   │     ├── dashboard_bp   -> (empty, unused)
   │     ├── staff_bp       -> /staff/*
   │     └── supervisor_bp  -> /supervisor/*
   │
   ├── Data Access / Business Logic (models/*.py)
   │     └── db_helpers.py (SQLAlchemy text() raw SQL wrappers)
   │
   └── PostgreSQL via SQLAlchemy 2.1 + Psycopg 3 (postgresql+psycopg://)
```

---

## 2. Entry Point & Startup Commands

- **Application Factory:** `app.py` defines `create_app()` and module-level `app = create_app()`.
- **Local Development:**
  ```powershell
  python app.py
  ```
  Binds to `0.0.0.0` on `PORT` or `APP_PORT` (default `5000`), `debug=False` unless `FLASK_DEBUG=true`.
- **Production (Render):**
  ```bash
  gunicorn app:app --bind 0.0.0.0:$PORT --workers 1 --threads 2 --timeout 120
  ```
- **Admin CLI:**
  ```powershell
  python create_supervisor.py
  ```
  Creates a `Store Supervisor` account interactively using `getpass` and `generate_password_hash()`.

---

## 3. Repository File Inventory

| Path | Role |
| :--- | :--- |
| `app.py` | Flask app factory, DB URI builder (`DATABASE_URL` or `POSTGRES_*`), pool config, blueprint registration |
| `create_supervisor.py` | Interactive CLI for creating `Store Supervisor` users |
| `requirements.txt` | Python dependencies (`Flask`, `Flask-SQLAlchemy`, `SQLAlchemy`, `psycopg[binary]`, `python-dotenv`, `Werkzeug`, `gunicorn`) |
| `.env.example` / `.gitignore` | Env template and Git ignore rules (`.env` excluded from Git) |
| `database/schema.sql` | PostgreSQL DDL for `users`, `uniforms`, `uniform_requests`, `uniform_history` |
| `controllers/main_controller.py` | `/` redirect to `/login` |
| `controllers/db_controller.py` | `/test-db` health check (`SELECT 1`) |
| `controllers/auth_controller.py` | `/register`, `/login`, `/logout` |
| `controllers/auth_helpers.py` | `supervisor_required`, `staff_required` session decorators |
| `controllers/dashboard_controller.py` | **Unused** empty blueprint (`dashboard_bp`) |
| `controllers/staff_controller.py` | Staff dashboard, browse uniforms, submit request, my requests, history |
| `controllers/supervisor_controller.py` | Supervisor dashboard, uniform CRUD, request review/approve/reject, issuance/completion, history |
| `models/__init__.py` | `db = SQLAlchemy()` and exports from `db_helpers.py` |
| `models/db_helpers.py` | `execute_query`, `insert_record`, `update_record`, `delete_record`, `fetch_records` |
| `models/user_model.py` | Registration validation, `get_user_by_email`, `authenticate_user` |
| `models/uniform_model.py` | Uniform validation and CRUD (`uniforms` table) |
| `models/staff_model.py` | Staff stats, requestable uniform options, request creation, staff history |
| `models/supervisor_model.py` | Supervisor stats, request lifecycle transitions, atomic issuance, supervisor history |
| `templates/*.html` | 16 Jinja2 templates (`login`, `register`, `staff_*`, `supervisor_*`) |
| `static/css/*.css` | 15 CSS files (`dashboard.css` unused) |

---

## 4. Complete Route & Template Map

| Route | Methods | Auth Guard | Template / Action |
| :--- | :--- | :--- | :--- |
| `/` | `GET` | Public | Redirects to `/login` |
| `/test-db` | `GET` | Public | JSON `SELECT 1` health check |
| `/login` | `GET, POST` | Public | `login.html` → sets `session["user_id", "user_name", "role"]` |
| `/register` | `GET, POST` | Public | `register.html` → inserts `'Staff Member'` |
| `/logout` | `GET` | Public | Clears session → `/login` |
| `/staff/dashboard` | `GET` | `staff_required` | `staff_dashboard.html` |
| `/staff/browse-uniforms` | `GET` | `staff_required` | `staff_browse_uniforms.html` |
| `/staff/uniforms/<id>/request` | `GET, POST` | `staff_required` | `staff_request_uniform.html` |
| `/staff/my-requests` | `GET` | `staff_required` | `staff_my_requests.html` |
| `/staff/history` | `GET` | `staff_required` | `staff_history.html` |
| `/supervisor/dashboard` | `GET` | `supervisor_required` | `supervisor_dashboard.html` |
| `/supervisor/uniforms` | `GET` | `supervisor_required` | `supervisor_uniforms.html` |
| `/supervisor/uniforms/add` | `GET, POST` | `supervisor_required` | `supervisor_add_uniform.html` |
| `/supervisor/uniforms/<id>/edit` | `GET, POST` | `supervisor_required` | `supervisor_edit_uniform.html` |
| `/supervisor/uniforms/<id>/delete` | `POST` | `supervisor_required` | Deletes uniform if no non-rejected requests |
| `/supervisor/requests` | `GET` | `supervisor_required` | `supervisor_requests.html` |
| `/supervisor/requests/<id>/review` | `POST` | `supervisor_required` | `Pending` → `Under Review` |
| `/supervisor/requests/<id>/approve` | `POST` | `supervisor_required` | `Pending`/`Under Review` → `Approved` |
| `/supervisor/requests/<id>/reject` | `POST` | `supervisor_required` | `Pending`/`Under Review` → `Rejected` |
| `/supervisor/uniform-processing` | `GET` | `supervisor_required` | `supervisor_uniform_processing.html` |
| `/supervisor/uniform-processing/<id>/issue` | `POST` | `supervisor_required` | `Approved` → `Issued` + `quantity - 1` (atomic `FOR UPDATE`) |
| `/supervisor/uniform-processing/<id>/complete` | `POST` | `supervisor_required` | `Issued` → `Completed` |
| `/supervisor/history` | `GET` | `supervisor_required` | `supervisor_history.html` |

---

## 5. Uniform Request Lifecycle

```
[Staff Submits Request]
         │
         ▼
     (Pending) ──────────────────────┐
         │                           │
         ▼                           ▼
  (Under Review) ──► (Rejected)   (Rejected)
         │
         ▼
     (Approved)
         │  [Supervisor Issues: FOR UPDATE + quantity > 0 -> quantity - 1]
         ▼
      (Issued)
         │
         ▼
    (Completed)
```
