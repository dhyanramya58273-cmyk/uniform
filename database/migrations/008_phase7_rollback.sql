-- UniTrack 2.0 — Phase 7 Rollback

BEGIN;

DROP PROCEDURE IF EXISTS public.sp_issue_exchange(INTEGER, INTEGER);
DROP PROCEDURE IF EXISTS public.sp_approve_exchange(INTEGER, INTEGER);
DROP PROCEDURE IF EXISTS public.sp_quarantine_disposition(INTEGER, VARCHAR, INTEGER, TEXT, INTEGER);
DROP PROCEDURE IF EXISTS public.sp_complete_return_inspection(INTEGER, VARCHAR, TEXT, INTEGER);
DROP PROCEDURE IF EXISTS public.sp_receive_purchase_order_item(INTEGER, INTEGER, INTEGER, INTEGER, INTEGER, TEXT, INTEGER);

DROP INDEX IF EXISTS uq_one_active_res_per_exchange;
ALTER TABLE stock_reservations DROP CONSTRAINT IF EXISTS chk_res_request_or_exchange;
ALTER TABLE stock_reservations DROP COLUMN IF EXISTS exchange_id;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM public.stock_reservations WHERE request_id IS NULL) THEN
        ALTER TABLE public.stock_reservations ALTER COLUMN request_id SET NOT NULL;
    END IF;
END $$;

ALTER TABLE inventory_transactions
    DROP COLUMN IF EXISTS exchange_id,
    DROP COLUMN IF EXISTS return_id,
    DROP COLUMN IF EXISTS goods_receipt_id,
    DROP COLUMN IF EXISTS purchase_order_id;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM public.inventory_transactions
        WHERE transaction_type IN (
            'PROCUREMENT_RECEIPT', 'EMPLOYEE_RETURN', 'EXCHANGE_RESERVE',
            'EXCHANGE_ISSUE', 'EXCHANGE_RELEASE', 'QUARANTINE_IN', 'QUARANTINE_RELEASE', 'DISPOSAL'
        )
    ) THEN
        ALTER TABLE public.inventory_transactions DROP CONSTRAINT IF EXISTS chk_inventory_tx_type;
        ALTER TABLE public.inventory_transactions
            ADD CONSTRAINT chk_inventory_tx_type CHECK (
                transaction_type IN (
                    'INITIAL', 'INITIAL_STOCK', 'RESTOCK', 'RESERVE', 'RELEASE', 'ISSUE', 'ADJUSTMENT', 'RETURN'
                )
            );
    END IF;
END $$;

DROP TABLE IF EXISTS uniform_exchanges;
DROP TABLE IF EXISTS inventory_quarantine;
DROP TABLE IF EXISTS uniform_returns;
DROP TABLE IF EXISTS return_exchange_policies;
DROP TABLE IF EXISTS goods_receipt_items;
DROP TABLE IF EXISTS goods_receipts;
DROP TABLE IF EXISTS purchase_order_items;
DROP TABLE IF EXISTS purchase_orders;
DROP TABLE IF EXISTS supplier_products;
DROP TABLE IF EXISTS suppliers;

DELETE FROM public.schema_migrations WHERE version = '008';

COMMIT;
