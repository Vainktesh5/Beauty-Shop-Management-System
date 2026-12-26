-- Safe, repeatable V3 compatibility patch for Beauty Cosmetics Management.
-- Run against beauty_cosmetics_db. Does not delete or overwrite business records.

-- Columns required by receipt, purchase discount and account-book screens.
ALTER TABLE IF EXISTS purchase_items
  ADD COLUMN IF NOT EXISTS discount_percent NUMERIC(5,2) NOT NULL DEFAULT 0;

ALTER TABLE IF EXISTS payments
  ADD COLUMN IF NOT EXISTS receipt_no VARCHAR(50);

CREATE SEQUENCE IF NOT EXISTS receipt_seq START 1;
UPDATE payments
SET receipt_no = 'RCT-' || to_char(payment_date, 'YYYYMMDD') || '-' || lpad(id::text, 6, '0')
WHERE receipt_no IS NULL;
ALTER TABLE payments
  ALTER COLUMN receipt_no SET DEFAULT ('RCT-' || to_char(now(), 'YYYYMMDD') || '-' || lpad(nextval('receipt_seq')::text, 6, '0'));
CREATE UNIQUE INDEX IF NOT EXISTS uq_payments_receipt_no ON payments(receipt_no);

CREATE TABLE IF NOT EXISTS account_transactions (
  id BIGSERIAL PRIMARY KEY,
  payment_id BIGINT UNIQUE REFERENCES payments(id),
  account_name VARCHAR(10) NOT NULL CHECK (account_name IN ('CASH','BANK')),
  txn_type VARCHAR(3) NOT NULL CHECK (txn_type IN ('IN','OUT')),
  amount NUMERIC(14,2) NOT NULL CHECK (amount > 0),
  narration TEXT,
  txn_date TIMESTAMPTZ NOT NULL DEFAULT now(),
  created_by BIGINT REFERENCES app_users(id)
);
CREATE INDEX IF NOT EXISTS idx_account_txn_date ON account_transactions(txn_date, account_name);

-- Backfill historical payments once; payment_id uniqueness prevents duplicate posting.
INSERT INTO account_transactions(payment_id, account_name, txn_type, amount, narration, created_by)
SELECT p.id,
       CASE WHEN p.payment_mode IN ('CASH','OTHER') THEN 'CASH' ELSE 'BANK' END,
       CASE WHEN p.party_type='CUSTOMER' THEN 'IN' ELSE 'OUT' END,
       p.amount, COALESCE(p.notes, 'Historical payment'), p.received_by
FROM payments p
WHERE NOT EXISTS (SELECT 1 FROM account_transactions a WHERE a.payment_id=p.id);

