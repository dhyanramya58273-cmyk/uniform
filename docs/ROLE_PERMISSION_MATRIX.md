# UniTrack 2.0 — Role Permission Matrix

| Capability / Resource | Administrator | Store Supervisor | Staff / Employee (`Staff Member` / `Employee`) |
| :--- | :---: | :---: | :---: |
| Admin Dashboard (`/admin/dashboard`) | **Allow** | Deny (redirect) | Deny (redirect) |
| Manage Departments (`/admin/departments`) | **Allow** | Deny | Deny |
| Manage Designations (`/admin/designations`) | **Allow** | Deny | Deny |
| Create / Edit Employees & Assign Roles (`/admin/employees/*`) | **Allow** | Deny | Deny |
| Suspend / Deactivate / Activate Employees (`/admin/employees/<id>/status`) | **Allow** (last admin protected) | Deny | Deny |
| View All Users & Roles (`/admin/users`) | **Allow** | Deny | Deny |
| Supervisor Dashboard (`/supervisor/dashboard`) | Deny | **Allow** | Deny |
| Manage Products, Variants, Stock & Sizes (`/supervisor/uniforms*`, `/supervisor/sizes*`) | Deny | **Allow** | Deny |
| Review / Approve / Reject / Issue / Complete Requests (`/supervisor/requests*`, `/supervisor/uniform-processing*`) | Deny | **Allow** | Deny |
| View Organization Distribution History (`/supervisor/history`) | Deny | **Allow** | Deny |
| Staff Dashboard & Catalog (`/staff/dashboard`, `/staff/browse-uniforms`) | Deny | Deny | **Allow** |
| Submit Uniform Requests (`/staff/request`, `/staff/uniforms/<id>/request`) | Deny | Deny | **Allow** |
| View Own Requests & History (`/staff/my-requests`, `/staff/history`) | Deny | Deny | **Allow** (scoped to `session["user_id"]`) |
| Manage Own Profile & Size Preferences (`/staff/profile*`) | Deny | Deny | **Allow** (scoped to `session["user_id"]`) |
| Public Registration (`/register`) | N/A | N/A | Creates `Staff Member` only |
