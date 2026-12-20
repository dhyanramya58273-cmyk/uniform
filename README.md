# UniTrack 2.0 — Industrial Uniform Inventory & Distribution Management

A Flask + PostgreSQL (Supabase) application for managing employee workwear: catalog and stock,
policy-based eligibility, request approval with stock reservation, QR collection passes,
procurement, returns and exchanges — with database-enforced integrity and full audit trails.

## Features

- **Workspaces** — Administrator, Store Manager (Supervisor) and Staff Member, with a unified
  administrator workspace that can act on behalf of an employee (attributed in the audit log).
- **Employee management** — departments, designations, employment status history, size profiles.
- **Catalog & inventory** — products, size/colour variants, on-hand vs reserved stock, ledgered
  adjustments, reorder levels and low-stock alerts.
- **Eligibility & entitlements** — department/designation/product policies with deterministic
  precedence, renewal periods, allowance balances and exception requests.
- **Requests & reservation** — submit, review, approve (reserves stock), reject, cancel; idempotent
  submission; reservation expiry.
- **QR distribution** — one-time collection passes (QR or manual code), supervisor verification,
  atomic issuance, duplicate-issuance prevention, printable receipts.
- **Procurement** — suppliers, purchase orders and goods receipt into inventory.
- **Returns & exchanges** — quarantine, restock or write-off, size exchanges.
- **Notifications & audit** — per-user notifications and trigger-based audit logging.

## Roles

| Role | Signs in with | Responsibilities |
|---|---|---|
| **Administrator** | Email + password | Add and manage employees, departments, designations and users; monitor the dashboard, reports, stock health and audit logs |
| **Store Manager** | Employee ID | Approve uniform requests, reservations and QR distribution; inventory and stock changes; suppliers, purchase orders and PO approval; exception approvals; allocation and return/exchange policies |
| **Staff Member** | Employee ID | Browse eligible uniforms, submit and track requests, collection passes, returns/exchanges, size profile |

There is no public self-registration: administrators create every account. Employee ID entry
(`/enter/manager`, `/enter/staff`) is controlled by `LOCAL_EMPLOYEE_ID_ACCESS` (see below); where it
is not enabled, those cards go to Administrator sign-in instead.

## Technology stack

| Layer | Technology |
|---|---|
| Backend | Python 3, Flask 3, Flask-SQLAlchemy / SQLAlchemy 2 (raw SQL via `text()`) |
| Database | PostgreSQL (Supabase in production, local PostgreSQL for tests) via psycopg 3 |
| Frontend | Jinja2 templates, custom CSS design system, minimal vanilla JS |
| QR | `qrcode` + Pillow (OpenCV optional, only for decoding uploaded QR images) |
| Server | Gunicorn (Render free tier, 512 MB) |
| Tests | pytest against an isolated local database |

## Advanced database concepts

- **Triggers & PL/pgSQL functions** — audit logging, status history, inventory ledger,
  stock-alert maintenance and QR pass invalidation run inside the database.
- **Session context for auditing** — each transaction sets `app.actor_user_id`,
  `app.correlation_id`, `app.effective_workspace` and `app.on_behalf_of_user_id` via
  `set_config(..., TRUE)` so triggers attribute every change.
- **Concurrency control** — `SELECT ... FOR UPDATE` row locks for approvals, reservations, issuance,
  goods receipt and returns; tested with concurrent workers.
- **Integrity constraints** — CHECK constraints (non-negative stock, `reserved <= on_hand`, valid
  statuses), foreign keys, unique and **partial unique indexes** (e.g. one active request per
  employee/variant, idempotency keys).
- **Reporting views** — `v_inventory_availability`, `v_low_stock_variants`,
  `v_employee_entitlement_summary`, `v_active_reservations`, `v_daily_distribution_counts` and more.
- **Transactional, reversible migrations** — `database/migrations/001`–`008`, each with a rollback script.
- **Performance** — batched/aggregated queries (JSON aggregation, `LATERAL` joins, `FILTER`
  counts), no N+1 lookups on catalog eligibility, connection pool recycling tuned for a remote pooler.

## Setup

1. **Install**
   ```bash
   python -m venv .venv
   .venv\Scripts\activate        # Windows  (source .venv/bin/activate on macOS/Linux)
   pip install -r requirements.txt
   ```
2. **Configure** — copy `.env.example` to `.env` and set either `DATABASE_URL` (Supabase/Postgres)
   or the `POSTGRES_*` variables, plus `SECRET_KEY`. Never commit `.env`.
3. **Database** — on a new database run `database/schema.sql`, then migrations `001`→`008` in order.
   (Already applied on the existing Supabase project — do not re-run them there.)
4. **Accounts** — `python create_admin.py` and `python create_supervisor.py` (passwords are prompted).
   Maintenance: `python manage_reservations.py expire` releases expired stock reservations
   (`--dry-run` to preview).
5. **Run**
   ```bash
   python app.py                 # http://localhost:5000
   gunicorn app:app              # production
   ```

### Optional settings

| Variable | Default | Purpose |
|---|---|---|
| `DEMO_MODE` | `true` | Workspace selection page (Administrator / Store Manager / Staff Member cards) |
| `LOCAL_EMPLOYEE_ID_ACCESS` | `false` | **Local only**: Store Managers and Staff Members enter a real Employee ID without a password. Works only with `DEMO_MODE`, on a loopback request, and never on Render; elsewhere those cards go to Administrator sign-in. |
| `DB_POOL_PRE_PING` | `false` | Re-enable per-checkout connection pings |
| `DB_POOL_RECYCLE` | `280` | Seconds before pooled connections are recycled |

## Recent changes

- **Role split** — operational work (stock, approvals, suppliers, purchase-order approval, exception
  approvals, allocation and return policies) moved to the Store Manager workspace; the Administrator
  workspace focuses on people and monitoring. Old `/admin/...` links for moved pages forward there.
- **Employee ID entry** — Store Managers and Staff open their real workspace by Employee ID, no password.
- **Demo sandbox removed** — no sample data or `/demo/...` pages; public self-registration removed.
- **UI polish** — consistent buttons, mobile-friendly scrolling tables, keyboard focus outlines,
  plain-language text, static files versioned so browsers pick up updates.

## Tests

Tests rebuild an **isolated** local database named `uniform_distribution_test` (they never use
`DATABASE_URL`). Create that database on your local PostgreSQL, then:

```bash
pip install pytest
python -m pytest tests -q
```

The suite covers each phase (catalog, employees, eligibility, active database, reservation,
QR distribution, procurement/returns, frontend, unified workspace) plus an end-to-end HTTP
integration test (`tests/test_phase10_integration.py`).
