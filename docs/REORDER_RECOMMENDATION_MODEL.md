# UniTrack 2.0 — Reorder Recommendation Model

**Implementation:** `services/reorder_service.py:calculate_reorder_recommendations()`

## 1. Deterministic Formula (Non-ML)
$$\text{Average Daily Consumption} = \frac{\sum \text{ISSUE units in observation window}}{\text{Observed Days (including zero-demand days)}}$$
$$\text{Reorder Point} = (\text{Average Daily Consumption} \times \text{Lead Time Days}) + \text{Safety Stock}$$

## 2. Accounting & Fallback Rules
- **Included:** Only verified `inventory_transactions` with `transaction_type = 'ISSUE'` within `lookback_days`.
- **Excluded:** `RESERVE`, `RELEASE`, `ADJUSTMENT`, `RESTOCK`, failed issuances, and cancelled/rejected requests.
- **Insufficient-History Fallback:** When `issue_events == 0` or `observed_days < 7`, the service falls back to the configured static `inventory.reorder_level` and displays an explicit insufficient-history explanation.
- **Replenishment Suggestion:** Calculated as `max(target_stock_level - available_quantity, 0)` only when `target_stock_level` is configured and `available_quantity <= reorder_point`. Never auto-creates purchase orders.
