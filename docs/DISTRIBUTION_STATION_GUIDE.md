# UniTrack 2.0 — Distribution Station & Deployment Guide

## 1. Supervisor QR Distribution Station

Navigate to **QR Distribution** (`/supervisor/qr-distribution`):
1. **Camera Scanner:** Click **Start Camera** (requires `HTTPS` or `localhost` camera permission). When a QR code is detected via browser `BarcodeDetector`, it submits to `/supervisor/qr-distribution/verify` without auto-issuing.
2. **QR Image Upload (Fallback):** Upload a downloaded QR PNG/JPEG pass; decoded locally on the server.
3. **Manual Credential Entry (Fallback):** Paste the `UT2-...` credential shown on the employee's pass.
4. **Explicit Confirmation:** Inspect the green **Verification Card** (employee name/code, department, product, SKU, size, quantity) and click **Confirm Physical Issuance**.
5. **Printable Receipt:** After issuance, open the **Distribution Receipt** (`/supervisor/receipts/<request_id>`) and click **Print Receipt**.

## 2. Camera Testing Requirements

- Browser camera scanning (`navigator.mediaDevices.getUserMedia` + `BarcodeDetector`) requires a physical webcam/mobile camera over `HTTPS` or `localhost` and manual operator verification in a real browser. Automated tests verify local QR PNG generation, OpenCV image decoding, HTTP upload verification, manual credential entry, and confirmed issuance.

## 3. Supabase Production Deployment (Migrations 006 & 007)

Live Supabase has **not** been modified automatically. When ready to deploy Phase 6 to live Supabase:
1. Ensure [006_unified_workspace_audit.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/migrations/006_unified_workspace_audit.sql) is applied first in Supabase SQL Editor.
2. Apply [007_phase6_qr_distribution.sql](file:///c:/Users/Bv/Downloads/uniform%20distribution%20%20system/uniform%20distribution%20%20system/database/migrations/007_phase6_qr_distribution.sql) in Supabase SQL Editor.
3. Re-run `REVOKE ALL ON ALL TABLES IN SCHEMA public FROM anon, authenticated;` and `ALTER TABLE public.collection_passes ENABLE ROW LEVEL SECURITY; ALTER TABLE public.distribution_receipts ENABLE ROW LEVEL SECURITY;` so the two new tables are protected from direct PostgREST access.
