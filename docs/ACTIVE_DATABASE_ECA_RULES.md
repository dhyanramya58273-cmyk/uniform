# UniTrack 2.0 — Active Database ECA Rules

| Rule | Trigger Name | Table & Timing | Event / Condition | Action |
| :--- | :--- | :--- | :--- | :--- |
| **ECA 1** | `trg_eca_inventory_alert_and_history` | `inventory` (`AFTER INSERT OR UPDATE`) | `available <= reorder_level` (`<=0` = `OUT_OF_STOCK`, else `LOW_STOCK`); `available > reorder_level` | Upserts single `ACTIVE` alert in `inventory_alerts`; auto-resolves active alert when restocked; maintains half-open `[valid_from, valid_to)` versions in `inventory_history`. |
| **ECA 2** | `trg_eca_request_status` | `uniform_requests` (`AFTER INSERT OR UPDATE OF status`) | `INSERT` or `OLD.status IS DISTINCT FROM NEW.status` | Inserts `request_status_history`; creates deduplicated `notifications` row (`event_key = 'REQ-<id>-<status>'`) for `Under Review`, `Approved`, `Rejected`, `Issued`, `Completed`. |
| **ECA 2b** | `trg_eca_exception_notify` | `uniform_exception_requests` (`AFTER UPDATE OF status`) | `NEW.status IN ('Approved', 'Rejected')` | Creates employee notification (`event_key = 'EXC-<id>-<status>'`). |
| **ECA 3** | `trg_eca_employee_status` | `employees` (`AFTER INSERT OR UPDATE OF employment_status`) | `INSERT` or `OLD.employment_status IS DISTINCT FROM NEW.employment_status` | Inserts `employee_status_history` using `app.actor_user_id` and `app.change_reason`. |
| **ECA 4** | `trg_eca_policy_version` | `uniform_policies` (`AFTER UPDATE`) | Any policy rule/date/active field changed | Archives `OLD` policy snapshot into `uniform_policy_history` with incrementing `version_number`. |
| **Audit** | `trg_audit_<table>` | 9 core tables (`AFTER INSERT OR UPDATE OR DELETE`) | Any row change (skips no-op updates) | Inserts diff/snapshot into `audit_logs` excluding `password`. |
