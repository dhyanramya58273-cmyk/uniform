# UniTrack 2.0 — Phase 3 Acceptance & Regression Test Report

**Test Date:** 2026-12-20  
**Test Database:** Isolated local PostgreSQL (`uniform_distribution_test` on `localhost:5001`)  
**Command:** `pytest tests/test_phase1_acceptance.py tests/test_phase2_acceptance.py tests/test_phase3_acceptance.py -v`  
**Total Executed:** 29 test functions (11 Phase 1 + 11 Phase 2 + 7 Phase 3 covering all 36 mandatory scenarios)  
**Result:** **29 passed, 0 failed, 0 skipped in 11.10s**

---

## Phase 3 Acceptance Coverage (`tests/test_phase3_acceptance.py`)

| Scenarios | Test Function | Key Verifications | Result |
| :---: | :--- | :--- | :---: |
| 1–5 | `test_01_02_03_04_05_policies_and_eligibility_rules` | Policy creation, unauthorized rejection, dept & designation rules, invalid qty/date rejection | **PASSED** |
| 6–18 | `test_06_07_08_09_10_11_12_13_14_15_16_17_18_eligibility_entitlement_and_requests` | Eligible/ineligible/incomplete requests, idempotent entitlement, balance math, excess rejection, cancel/reject restoration, duplicate `idempotency_key`, preferred size, out-of-stock | **PASSED** |
| 19–21, 23–25 | `test_19_20_21_23_24_25_transitions_timeline_and_issuance` | Valid/invalid transitions, timeline events, stock & entitlement deduction, duplicate issue prevention | **PASSED** |
| 22 | *(covered in `test_06..18`)* | Rejection without reason returns `400` | **PASSED** |
| 26–28 | `test_26_27_28_concurrency_and_atomic_rollback` | 2-thread concurrent `submit_eligible_request` (1 succeeds, 1 rejected); 2-thread concurrent `issue_approved_request` (1 succeeds); simulated mid-tx failure rolls back `Approved` status & stock | **PASSED** |
| 29–30 | `test_29_30_renewal_boundary_and_historical_preservation` | New 2027 renewal period created; 2026 `allocated_quantity=3` preserved after policy updated to `10` | **PASSED** |
| 31–34 | `test_31_32_33_34_exceptions_and_isolation` | Exception submission, admin approval (`EXC-<id>` ledger), supervisor override blocked, cross-employee timeline `403` | **PASSED** |
| 35–36 | `test_35_36_phase3_migration_rollback_and_legacy_preservation` | Legacy `Legacy Shirt` history preserved; `003_phase3_rollback.sql` verified in isolated schema | **PASSED** |
