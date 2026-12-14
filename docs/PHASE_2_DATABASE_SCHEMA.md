# UniTrack 2.0 — Phase 2 Database Schema

**Migration:** `database/migrations/002_phase2_employee_management.sql`  
**Rollback:** `database/migrations/002_phase2_rollback.sql`

---

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    users ||--o| employees : "1:1 user_id"
    departments ||--o{ designations : "has"
    departments ||--o{ employees : "assigns"
    designations ||--o{ employees : "composite (designation_id, department_id)"
    employees ||--o{ employee_status_history : "logs"
    employees ||--o{ employee_size_profiles : "prefers"
    categories ||--o{ employee_size_profiles : "for category"
    size_options ||--o{ employee_size_profiles : "composite (size_option_id, category_id)"
```

---

## 2. Table Specifications

### `departments`
- `id` (`INTEGER IDENTITY PRIMARY KEY`)
- `department_code` (`VARCHAR(30) NOT NULL`), `UNIQUE INDEX (LOWER(department_code))`
- `department_name` (`VARCHAR(100) NOT NULL`), `UNIQUE INDEX (LOWER(department_name))`
- `description` (`TEXT`), `is_active` (`BOOLEAN NOT NULL DEFAULT TRUE`), `created_at`, `updated_at`

### `designations`
- `id` (`INTEGER IDENTITY PRIMARY KEY`)
- `designation_name` (`VARCHAR(100) NOT NULL`)
- `department_id` (`INTEGER NOT NULL REFERENCES departments(id)`)
- `is_active` (`BOOLEAN NOT NULL DEFAULT TRUE`), `created_at`, `updated_at`
- **Constraints:** `UNIQUE (id, department_id)` (`uq_designations_id_dept`), `UNIQUE INDEX (department_id, LOWER(designation_name))`

### `employees`
- `id` (`INTEGER IDENTITY PRIMARY KEY`)
- `user_id` (`INTEGER UNIQUE REFERENCES users(id)`)
- `employee_code` (`VARCHAR(50) NOT NULL`), `UNIQUE INDEX (LOWER(employee_code))`
- `full_name` (`VARCHAR(120) NOT NULL`)
- `department_id` (`INTEGER REFERENCES departments(id)` — nullable for incomplete legacy profiles)
- `designation_id` (`INTEGER REFERENCES designations(id)` — nullable)
- `phone_number` (`VARCHAR(30)`), `joining_date` (`DATE`)
- `employment_type` (`VARCHAR(30) CHECK IN ('Permanent', 'Contract', 'Temporary')`)
- `employment_status` (`VARCHAR(30) CHECK IN ('Active', 'Inactive', 'Suspended')`)
- `created_at`, `updated_at`
- **Composite FK:** `FOREIGN KEY (designation_id, department_id) REFERENCES designations(id, department_id)` + `CHECK (designation_id IS NULL OR department_id IS NOT NULL)`

### `employee_size_profiles`
- `id` (`INTEGER IDENTITY PRIMARY KEY`)
- `employee_id` (`INTEGER NOT NULL REFERENCES employees(id)`)
- `category_id` (`INTEGER NOT NULL REFERENCES categories(id)`)
- `size_option_id` (`INTEGER NOT NULL REFERENCES size_options(id)`)
- `measurements` (`VARCHAR(255)`), `updated_at`
- **Constraints:** `UNIQUE (employee_id, category_id)` and composite `FOREIGN KEY (size_option_id, category_id) REFERENCES size_options(id, category_id)`

### `employee_status_history`
- `id` (`INTEGER IDENTITY PRIMARY KEY`)
- `employee_id` (`INTEGER NOT NULL REFERENCES employees(id)`)
- `previous_status` (`VARCHAR(30) NOT NULL`), `new_status` (`VARCHAR(30) CHECK IN ('Active', 'Inactive', 'Suspended')`)
- `changed_by_user_id` (`INTEGER REFERENCES users(id)`), `reason` (`TEXT NOT NULL`), `changed_at`

---

## 3. Migration Instructions & Rollback Limitations

### Applying Phase 1 + Phase 2 to a Target Database
1. Back up the database (`pg_dump`).
2. Apply `001_phase1_catalog_variants_inventory.sql` first (Phase 2 depends on `categories` and `size_options`).
3. Apply `002_phase2_employee_management.sql`:
   ```powershell
   psql "<DATABASE_URL>" -v ON_ERROR_STOP=1 -f database/migrations/002_phase2_employee_management.sql
   ```
4. Legacy `users` are backfilled into `employees` with their existing `employee_id` and `department_id = NULL` / `designation_id = NULL` so admins can complete departments later without inventing data.

### Rollback Limitations
- Running `002_phase2_rollback.sql` cleanly removes Phase 2 tables (`employee_status_history`, `employee_size_profiles`, `employees`, `designations`, `departments`) and `users.is_active` while preserving `users`, Phase 1 catalog tables, and `uniform_requests`.
- **Limitation:** Any *new* department/designation assignments, employee status history, or size preferences created after Phase 2 deployment will be lost upon rollback; take a `pg_dump` snapshot before rolling back if that data must be retained.
