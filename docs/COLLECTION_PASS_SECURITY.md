# UniTrack 2.0 — Collection Pass Security

## 1. Cryptographic Token & Storage Design

- **Entropy:** Each collection pass generates a fresh `UT2-<256-bit urlsafe token>` using `secrets.token_urlsafe(32)`.
- **Digest-Only Storage:** Only the SHA-256 hex digest (`token_hash`) is stored in `collection_passes`. Raw credentials are never stored in PostgreSQL, `audit_logs`, or server logs (`fn_audit_trigger` explicitly strips `password` and `token_hash`).
- **No Sensitive Payload:** The QR payload contains **only** the opaque `UT2-...` credential—never employee passwords, contact details, DB credentials, entitlement data, session cookies, or admin tokens.
- **Local QR Rendering:** QR PNGs are generated in-memory via `qrcode` + `Pillow`. No third-party QR APIs receive collection credentials.

## 2. Server-Side Verification & Rate Limiting

- Scanning a QR code performs a **read-only** verification (`POST /supervisor/qr-distribution/verify`) and never issues stock automatically.
- Verification checks all 11 invariants: active pass, unexpired pass, active employee (`users.is_active` and `employees.employment_status = 'Active'`), `Approved` request, `Active` unexpired reservation, matching employee ownership, and matching variant + quantity.
- Failed verification attempts are rate-limited (20 failed attempts per minute per supervisor session/user, returning HTTP `429`).

## 3. Security Limitations

- Possession of a QR code alone is **not** proof of employee identity; the Supervisor must verify the employee's physical identity against the verification card before clicking **Confirm Physical Issuance**.
- Because raw tokens are not stored on the server, if a pass is lost or needs re-display, the employee uses **Regenerate Pass**, which atomically revokes the previous `Active` pass before issuing a replacement.
