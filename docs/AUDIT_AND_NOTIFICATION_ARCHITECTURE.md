# UniTrack 2.0 — Audit & Notification Architecture

## 1. Transaction-Local Actor Context
- In `app.py`, SQLAlchemy's `Session` `after_begin` listener runs inside every request transaction:
  `SELECT set_config('app.actor_user_id', :uid, TRUE), set_config('app.correlation_id', :cid, TRUE)`
- Triggers read `public.fn_actor_user_id()` and `current_setting('app.correlation_id', TRUE)`.
- Direct SQL connections without `app.actor_user_id` automatically record `actor_user_id = NULL`, `actor_database_role = current_user`, and `source = 'DATABASE'`.

## 2. Audit Immutability & Privacy
- `trg_audit_logs_immutable` raises an exception on any `UPDATE` or `DELETE` against `audit_logs`.
- `fn_audit_trigger()` strips `'password'` from `to_jsonb(OLD)` and `to_jsonb(NEW)` so password hashes are never stored in `audit_logs`.
- `/admin/audit-logs` is restricted via `@admin_required`.

## 3. Employee Notifications (`notifications`)
- Populated automatically by ECA triggers (`trg_eca_request_status` and `trg_eca_exception_notify`) using unique `event_key` values (`REQ-<id>-<status>`, `EXC-<id>-<status>`) to prevent duplicates.
- `/staff/notifications` is strictly scoped to `recipient_user_id = session["user_id"]`, supports read/unread filtering, mark-as-read, mark-all-as-read, and pagination.
- Because triggers execute inside the modifying transaction, rolled-back operations leave zero `audit_logs` or `notifications`.
