# UniTrack 2.0 — Employee & Department Management Guide

## 1. Bootstrapping the First Administrator
Run the interactive CLI script (never hardcode passwords):
```powershell
python create_admin.py
```

## 2. Managing Departments & Designations
1. Log in as **Administrator** and open **Departments** (`/admin/departments`).
2. Add departments with a unique code (e.g., `LOG`) and name (e.g., `Logistics`).
3. Deactivate unused departments rather than deleting any department with linked employees.
4. Open **Designations** (`/admin/designations`) to add job titles under each department.

## 3. Managing Employees & Account Status
1. Open **Employees → + Add Employee** (`/admin/employees/add`) to create an employee and assign their role, active department, and matching designation.
2. Use the directory filters (search by name/code, department, designation, status, type, pagination) to locate staff.
3. Open **Details** (`/admin/employees/<id>/details`) to **Activate**, **Suspend**, or **Deactivate** an account. Suspending or deactivating requires a written reason, logs to `employee_status_history`, and immediately invalidates any active browser session for that user.
4. The system prevents deactivating, suspending, or demoting the **last active Administrator**.

## 4. Employee Size Preferences
1. Employees open **My Profile** (`/staff/profile`) to update their name/phone and set their preferred size for each uniform category (loaded dynamically from `size_options`).
2. On **Browse Uniforms** (`/staff/browse-uniforms`), the catalog recommends and preselects the employee's preferred size when in stock, or warns when it is unavailable without auto-substituting another size.
