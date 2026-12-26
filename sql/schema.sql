CREATE TABLE IF NOT EXISTS app_users(id BIGSERIAL PRIMARY KEY,username VARCHAR(60) UNIQUE NOT NULL,full_name VARCHAR(120) NOT NULL,password_hash TEXT NOT NULL,role VARCHAR(20) NOT NULL CHECK(role IN('ADMIN','BILLING','INVENTORY','ACCOUNTS')),is_active BOOLEAN DEFAULT TRUE,created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS customers(id BIGSERIAL PRIMARY KEY,customer_name VARCHAR(160) NOT NULL,mobile VARCHAR(20),email VARCHAR(160),address TEXT,opening_balance NUMERIC(14,2) DEFAULT 0,is_active BOOLEAN DEFAULT TRUE,created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS suppliers(id BIGSERIAL PRIMARY KEY,supplier_name VARCHAR(160) NOT NULL,mobile VARCHAR(20),gstin VARCHAR(15),address TEXT,opening_balance NUMERIC(14,2) DEFAULT 0,is_active BOOLEAN DEFAULT TRUE);
CREATE TABLE IF NOT EXISTS products(id BIGSERIAL PRIMARY KEY,sku VARCHAR(60) UNIQUE,barcode VARCHAR(80) UNIQUE NOT NULL,product_name VARCHAR(200) NOT NULL,brand VARCHAR(120),category VARCHAR(120),hsn_code VARCHAR(20),gst_rate NUMERIC(5,2) DEFAULT 0 CHECK(gst_rate BETWEEN 0 AND 100),purchase_price NUMERIC(14,2) DEFAULT 0,mrp NUMERIC(14,2) DEFAULT 0,selling_price NUMERIC(14,2) DEFAULT 0,discount_percent NUMERIC(5,2) DEFAULT 0,stock_qty NUMERIC(14,3) DEFAULT 0,reorder_level NUMERIC(14,3) DEFAULT 0,is_active BOOLEAN DEFAULT TRUE,created_at TIMESTAMPTZ DEFAULT now());
CREATE TABLE IF NOT EXISTS purchases(id BIGSERIAL PRIMARY KEY,invoice_no VARCHAR(40) UNIQUE NOT NULL,supplier_id BIGINT REFERENCES suppliers(id),supplier_invoice_no VARCHAR(80),invoice_date TIMESTAMPTZ DEFAULT now(),subtotal NUMERIC(14,2) DEFAULT 0,tax_total NUMERIC(14,2) DEFAULT 0,grand_total NUMERIC(14,2) DEFAULT 0,paid_total NUMERIC(14,2) DEFAULT 0,status VARCHAR(20) DEFAULT 'POSTED',created_by BIGINT REFERENCES app_users(id));
CREATE TABLE IF NOT EXISTS purchase_items(id BIGSERIAL PRIMARY KEY,purchase_id BIGINT REFERENCES purchases(id),product_id BIGINT REFERENCES products(id),qty NUMERIC(14,3) CHECK(qty>0),unit_cost NUMERIC(14,2),gst_rate NUMERIC(5,2) DEFAULT 0,taxable_amount NUMERIC(14,2),tax_amount NUMERIC(14,2),line_total NUMERIC(14,2));
CREATE TABLE IF NOT EXISTS sales(id BIGSERIAL PRIMARY KEY,invoice_no VARCHAR(40) UNIQUE NOT NULL,customer_id BIGINT REFERENCES customers(id),invoice_date TIMESTAMPTZ DEFAULT now(),bill_type VARCHAR(10) CHECK(bill_type IN('GST','NON-GST')),subtotal NUMERIC(14,2) DEFAULT 0,tax_total NUMERIC(14,2) DEFAULT 0,grand_total NUMERIC(14,2) DEFAULT 0,paid_total NUMERIC(14,2) DEFAULT 0,payment_status VARCHAR(20) DEFAULT 'UNPAID',status VARCHAR(20) DEFAULT 'POSTED',created_by BIGINT REFERENCES app_users(id));
CREATE TABLE IF NOT EXISTS sale_items(id BIGSERIAL PRIMARY KEY,sale_id BIGINT REFERENCES sales(id),product_id BIGINT REFERENCES products(id),barcode VARCHAR(80),product_name VARCHAR(200),qty NUMERIC(14,3) CHECK(qty>0),unit_price NUMERIC(14,2),discount_percent NUMERIC(5,2) DEFAULT 0,gst_rate NUMERIC(5,2) DEFAULT 0,taxable_amount NUMERIC(14,2),tax_amount NUMERIC(14,2),line_total NUMERIC(14,2));
CREATE TABLE IF NOT EXISTS payments(id BIGSERIAL PRIMARY KEY,party_type VARCHAR(12) CHECK(party_type IN('CUSTOMER','SUPPLIER')),customer_id BIGINT REFERENCES customers(id),supplier_id BIGINT REFERENCES suppliers(id),payment_date TIMESTAMPTZ DEFAULT now(),amount NUMERIC(14,2) CHECK(amount>0),payment_mode VARCHAR(20) CHECK(payment_mode IN('CASH','UPI','CARD','BANK','CHEQUE','OTHER')),reference_no VARCHAR(100),notes TEXT,received_by BIGINT REFERENCES app_users(id));
CREATE TABLE IF NOT EXISTS payment_allocations(id BIGSERIAL PRIMARY KEY,payment_id BIGINT REFERENCES payments(id),sale_id BIGINT REFERENCES sales(id),purchase_id BIGINT REFERENCES purchases(id),amount NUMERIC(14,2) CHECK(amount>0),CHECK((sale_id IS NOT NULL AND purchase_id IS NULL) OR (sale_id IS NULL AND purchase_id IS NOT NULL)));
CREATE TABLE IF NOT EXISTS stock_movements(id BIGSERIAL PRIMARY KEY,product_id BIGINT REFERENCES products(id),movement_type VARCHAR(20) CHECK(movement_type IN('OPENING','PURCHASE','SALE','SALE_RETURN','PURCHASE_RETURN','ADJUSTMENT')),reference_type VARCHAR(30),reference_id BIGINT,qty_in NUMERIC(14,3) DEFAULT 0,qty_out NUMERIC(14,3) DEFAULT 0,movement_at TIMESTAMPTZ DEFAULT now(),created_by BIGINT REFERENCES app_users(id),notes TEXT);
CREATE TABLE IF NOT EXISTS audit_log(id BIGSERIAL PRIMARY KEY,user_id BIGINT REFERENCES app_users(id),action VARCHAR(80),table_name VARCHAR(80),record_id BIGINT,details JSONB,created_at TIMESTAMPTZ DEFAULT now());
CREATE SEQUENCE IF NOT EXISTS sale_invoice_seq START 1;
CREATE SEQUENCE IF NOT EXISTS purchase_invoice_seq START 1;
CREATE OR REPLACE FUNCTION next_invoice_no(prefix TEXT) RETURNS TEXT LANGUAGE plpgsql AS $$
DECLARE n BIGINT;
BEGIN
 IF prefix='SALE' THEN n:=nextval('sale_invoice_seq'); ELSIF prefix='PURCHASE' THEN n:=nextval('purchase_invoice_seq'); ELSE RAISE EXCEPTION 'Unknown prefix'; END IF;
 RETURN prefix||'-'||to_char(CURRENT_DATE,'YYYYMMDD')||'-'||lpad(n::text,6,'0');
END $$;
CREATE INDEX IF NOT EXISTS idx_products_name ON products(product_name);
CREATE INDEX IF NOT EXISTS idx_sales_customer_date ON sales(customer_id,invoice_date);
CREATE INDEX IF NOT EXISTS idx_payments_customer_date ON payments(customer_id,payment_date);
CREATE INDEX IF NOT EXISTS idx_stock_product_date ON stock_movements(product_id,movement_at);

-- V3 accounting additions for a fresh installation
ALTER TABLE purchase_items ADD COLUMN IF NOT EXISTS discount_percent NUMERIC(5,2) NOT NULL DEFAULT 0;
ALTER TABLE payments ADD COLUMN IF NOT EXISTS receipt_no VARCHAR(50);
CREATE SEQUENCE IF NOT EXISTS receipt_seq START 1;
ALTER TABLE payments ALTER COLUMN receipt_no SET DEFAULT ('RCT-'||to_char(now(),'YYYYMMDD')||'-'||lpad(nextval('receipt_seq')::text,6,'0'));
UPDATE payments SET receipt_no='RCT-'||to_char(payment_date,'YYYYMMDD')||'-'||lpad(id::text,6,'0') WHERE receipt_no IS NULL;
CREATE UNIQUE INDEX IF NOT EXISTS uq_payments_receipt_no ON payments(receipt_no);
CREATE TABLE IF NOT EXISTS account_transactions (
 id BIGSERIAL PRIMARY KEY, payment_id BIGINT UNIQUE REFERENCES payments(id),
 account_name VARCHAR(10) NOT NULL CHECK(account_name IN ('CASH','BANK')),
 txn_type VARCHAR(3) NOT NULL CHECK(txn_type IN ('IN','OUT')),
 amount NUMERIC(14,2) NOT NULL CHECK(amount>0), narration TEXT,
 txn_date TIMESTAMPTZ NOT NULL DEFAULT now(), created_by BIGINT REFERENCES app_users(id)
);
CREATE INDEX IF NOT EXISTS idx_account_txn_date ON account_transactions(txn_date,account_name);

