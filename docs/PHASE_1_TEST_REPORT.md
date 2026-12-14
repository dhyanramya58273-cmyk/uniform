# UniTrack 2.0 — Phase 1 Acceptance Test Report

**Test Date:** 2026-12-20  
**Test Environment:** Isolated local PostgreSQL database (`uniform_distribution_test` on `localhost:5001`)  
**Command:** `pytest tests/test_phase1_acceptance.py -v`  
**Result:** **11 passed in 5.46s** (covering all 18 mandatory acceptance scenarios)

---

## Acceptance Scenario Results

| # | Scenario | Test Function | Result |
| :---: | :--- | :--- | :---: |
| 1 | Create the same product in 9 garment sizes (`XS`–`5XL`) | `test_01_nine_garment_sizes_same_product` | **PASSED** |
| 2 | Create a trouser with numeric waist sizes (`28`, `32`, `36`) | `test_02_trouser_numeric_waist_sizes` | **PASSED** |
| 3 | Create footwear with UK/India size options (`UK 7`–`UK 9`) | `test_03_footwear_uk_india_sizes` | **PASSED** |
| 4 | Add a custom size (`32x30`) | `test_04_add_custom_size` | **PASSED** |
| 5 | Prevent duplicate SKU creation | `test_05_prevent_duplicate_sku` | **PASSED** |
| 6 | Reject negative stock (creation & adjustment) | `test_06_reject_negative_stock` | **PASSED** |
| 7 | Reject zero or negative request quantity | `test_07_08_09_request_validation_guards` | **PASSED** |
| 8 | Reject requests exceeding available stock | `test_07_08_09_request_validation_guards` | **PASSED** |
| 9 | Reject requests for an inactive variant | `test_07_08_09_request_validation_guards` | **PASSED** |
| 10 | Submit a request for exact size `M` and quantity `2` | `test_10_11_12_13_14_request_issue_and_isolation` | **PASSED** |
| 11 | Approve and issue the request | `test_10_11_12_13_14_request_issue_and_isolation` | **PASSED** |
| 12 | Verify only the requested variant stock decreases | `test_10_11_12_13_14_request_issue_and_isolation` | **PASSED** |
| 13 | Verify other variants remain unchanged | `test_10_11_12_13_14_request_issue_and_isolation` | **PASSED** |
| 14 | Ensure duplicate issue cannot deduct stock twice | `test_10_11_12_13_14_request_issue_and_isolation` | **PASSED** |
| 15 | Preserve existing employee login and history | `test_15_16_legacy_login_history_and_reconciliation` | **PASSED** |
| 16 | Verify migration reconciliation and rollback plan | `test_15_16_legacy_login_history_and_reconciliation` | **PASSED** |
| 17 | Verify updated catalog & responsive mobile CSS | `test_17_catalog_desktop_and_mobile_markup` | **PASSED** |
| 18 | Verify unauthorized users cannot modify inventory | `test_18_unauthorized_users_cannot_modify_inventory` | **PASSED** |

---

## Notes
- Live Supabase (`aws-0-eu-west-1.pooler.supabase.com`) and local `uniform_distribution` were not modified during Phase 1 testing.
- `tests/test_phase1_acceptance.py` targets `uniform_distribution_test` exclusively.
