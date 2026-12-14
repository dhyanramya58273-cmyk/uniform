# UniTrack 2.0 — Updated Database Schema (Phase 1)

**Migration:** `database/migrations/001_phase1_catalog_variants_inventory.sql`

---

## 1. Entity-Relationship Overview

```
categories (1) ──< (N) size_options
    │                     │
    │ (1)                 │ (1)
    ▼ (N)                 ▼ (N)
uniform_products (1) ──< (N) uniform_variants (1) ──── (1) inventory
                                  │                        │
                                  ├──< (N) inventory_transactions
                                  └──< (N) uniform_requests >── (N) users
```

---

## 2. Table Definitions

### `categories`
- `id` (`INTEGER IDENTITY PRIMARY KEY`)
- `name` (`VARCHAR(100) NOT NULL UNIQUE`)
- `description` (`TEXT`)
- `active` (`BOOLEAN NOT NULL DEFAULT TRUE`)
- `created_at` (`TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP`)

### `size_options`
- `id` (`INTEGER IDENTITY PRIMARY KEY`)
- `category_id` (`INTEGER NOT NULL REFERENCES categories(id)`)
- `size_label` (`VARCHAR(50) NOT NULL`)
- `sizing_system` (`VARCHAR(50) NOT NULL DEFAULT 'Standard'`)
- `sort_order` (`INTEGER NOT NULL DEFAULT 0`)
- `active` (`BOOLEAN NOT NULL DEFAULT TRUE`)
- `is_custom` (`BOOLEAN NOT NULL DEFAULT FALSE`)
- **Constraint:** `UNIQUE (category_id, size_label)`

### `uniform_products`
- `id` (`INTEGER IDENTITY PRIMARY KEY`)
- `product_code` (`VARCHAR(50) NOT NULL UNIQUE`)
- `product_name` (`VARCHAR(150) NOT NULL`)
- `category_id` (`INTEGER NOT NULL REFERENCES categories(id)`)
- `description` (`TEXT`)
- `image_url` (`VARCHAR(500)`)
- `active` (`BOOLEAN NOT NULL DEFAULT TRUE`)
- `legacy_uniform_id` (`INTEGER`)
- `created_at`, `updated_at` (`TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP`)

### `uniform_variants`
- `id` (`INTEGER IDENTITY PRIMARY KEY`)
- `product_id` (`INTEGER NOT NULL REFERENCES uniform_products(id)`)
- `size_option_id` (`INTEGER NOT NULL REFERENCES size_options(id)`)
- `sku` (`VARCHAR(80) NOT NULL UNIQUE`)
- `colour` (`VARCHAR(60) NOT NULL DEFAULT 'Standard'`)
- `measurement_info` (`VARCHAR(255)`)
- `active` (`BOOLEAN NOT NULL DEFAULT TRUE`)
- `legacy_uniform_id` (`INTEGER UNIQUE`)
- **Constraint:** `UNIQUE (product_id, size_option_id, colour)`

### `inventory`
- `id` (`INTEGER IDENTITY PRIMARY KEY`)
- `variant_id` (`INTEGER NOT NULL UNIQUE REFERENCES uniform_variants(id)`)
- `on_hand_quantity` (`INTEGER NOT NULL DEFAULT 0 CHECK (on_hand_quantity >= 0)`)
- `reserved_quantity` (`INTEGER NOT NULL DEFAULT 0 CHECK (reserved_quantity >= 0)`)
- `reorder_level` (`INTEGER NOT NULL DEFAULT 5 CHECK (reorder_level >= 0)`)
- `updated_at` (`TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP`)
- **Constraint:** `CHECK (reserved_quantity <= on_hand_quantity)`
- **Derived Available Quantity:** `on_hand_quantity - reserved_quantity`

### `inventory_transactions`
- `id` (`INTEGER IDENTITY PRIMARY KEY`)
- `variant_id` (`INTEGER NOT NULL REFERENCES uniform_variants(id)`)
- `request_id` (`INTEGER REFERENCES uniform_requests(id)`)
- `delta` (`INTEGER NOT NULL`)
- `quantity_before`, `quantity_after` (`INTEGER NOT NULL CHECK >= 0`)
- `transaction_type` (`VARCHAR(30) CHECK IN ('INITIAL','RESTOCK','ADJUSTMENT','ISSUE','RETURN')`)
- `reason` (`TEXT`)
- `performed_by` (`INTEGER REFERENCES users(id)`)
- `created_at` (`TIMESTAMPTZ NOT NULL DEFAULT CURRENT_TIMESTAMP`)

### `uniform_requests` (Extended)
- Preserves existing columns (`id`, `user_id`, `uniform_id` now nullable, `request_date`, `request_reason`, `status`, `issued_date`).
- Added:
  - `variant_id` (`INTEGER REFERENCES uniform_variants(id)`)
  - `quantity_requested` (`INTEGER NOT NULL DEFAULT 1 CHECK (quantity_requested >= 1)`)
  - `requested_product_name` (`VARCHAR(150)`)
  - `requested_size_label` (`VARCHAR(50)`)
  - `requested_sku` (`VARCHAR(80)`)
- **Partial Unique Index:** `uq_active_user_variant_request` on `(user_id, variant_id)` where `status IN ('Pending', 'Under Review', 'Approved', 'Issued')`.
