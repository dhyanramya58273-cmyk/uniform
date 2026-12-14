# UniTrack 2.0 — College Demonstration Guide (Unified Administrator Workspace)

This guide walks through the complete 14-step demonstration using a single **Administrator** login.

---

## Prerequisites

1. Ensure an Administrator account exists in Supabase (`python create_admin.py`).
2. Ensure `DEMO_MODE=true` (the default when `DEMO_MODE` is unset at runtime).
3. Optional (recommended for full workspace/on-behalf-of columns in `audit_logs`): apply [006_unified_workspace_audit.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/migrations/006_unified_workspace_audit.sql) in Supabase SQL Editor.

---

## 14-Step Demonstration Walkthrough

1. **Sign In as Administrator:** Open `/login` and sign in with your Administrator email and password. (Public registration and direct Staff/Supervisor logins are disabled in demonstration mode.)
2. **Create or Select an Employee:** In the **Administrator** workspace, open **Employees** (`/admin/employees`) and create or verify an active employee.
3. **Assign a Department & Designation:** Assign the employee to a department (e.g., `Production`) and matching designation.
4. **Configure Uniform Allowances:** Open **Allocation Policies** (`/admin/policies`), create/verify an active policy (e.g., `Shirt`, max quantity `2`, `12` months), and assign eligibility to the employee's department.
5. **Switch to Employee Workspace:** In the top navigation header, change **Switch Workspace** to **Employee**.
6. **Select the Employee:** In the **Acting Employee** dropdown in the header, select the target employee. Verify their department, entitlement balance, and size preferences load.
7. **Choose Uniform, Size & Submit Request:** Open **Browse Uniforms** (`/staff/browse-uniforms`), select an eligible product/size with available stock, and submit a request.
8. **Switch to Supervisor Workspace:** In the top header, change **Switch Workspace** to **Store Supervisor**.
9. **Approve Request (Reserves Stock):** Open **Requests** (`/supervisor/requests`) and click **Approve** on the submitted request.
10. **Verify Stock Reservation:** Open **Reservations** (`/supervisor/reservations`) to confirm an `Active` reservation exists and available stock decreased while physical stock remained unchanged.
11. **Issue the Uniform:** Click **Issue** on the approved request to atomically deduct physical + reserved stock, consume employee entitlement, and mark the reservation `Consumed`.
12. **Return to Employee Workspace:** Switch back to **Employee** in the header and open **My Requests** (`/staff/my-requests`) and **Dashboard** (`/staff/dashboard`) to verify the `Issued` status, updated entitlement balance, and notification.
13. **Return to Administrator Workspace:** Click **Return to Administrator** in the header.
14. **Inspect the Audit Trail:** Open **Audit Trail** (`/admin/audit-logs`) to verify that every action records the actual acting **Administrator**, the **Effective Workspace** (`Employee` vs. `Store Supervisor`), and the **On Behalf Of** employee when acting in the Employee workspace.
