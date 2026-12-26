# Beauty Cosmetics Shop Management System (BCSMS)

## Starter functionality
- Flask app served by Waitress for Windows server
- PostgreSQL schema for users, products, customers, suppliers, purchases, sales, payments, stock movements and audit log
- Product master with scanner-friendly barcode field and barcode lookup API
- Barcode-based sales entry with GST / Non-GST selection
- Basic customer master and ledger summary

**Important:** this is a starter development release, not a production-ready accounting system. Purchase posting, customer payment receipt/allocation, supplier ledger, tax invoice layouts, returns, barcode label generation/printing, full role authorization, backup automation and reports still need implementation and testing. Do not use for live accounts until these are complete.

## Setup
1. Install Python 3.11+ and PostgreSQL 15+ on the server.
2. In PostgreSQL:
   `CREATE USER beauty_app WITH PASSWORD 'use-a-strong-password';`
   `CREATE DATABASE beauty_shop OWNER beauty_app;`
3. Run `sql/schema.sql` against `beauty_shop` using pgAdmin.
4. PowerShell in project folder:
   `py -m venv .venv`
   `.venv\\Scripts\\activate`
   `pip install -r requirements.txt`
   `copy .env.example .env`
5. Edit `.env` with a strong secret and the database password.
6. Generate password hash:
   `py -c "from werkzeug.security import generate_password_hash; print(generate_password_hash('ChangeMe-Immediately!'))"`
7. Insert admin:
   `INSERT INTO app_users(username,full_name,password_hash,role) VALUES('admin','Shop Admin','PASTE_HASH_HERE','ADMIN');`
8. Start: `py run.py`; open `http://127.0.0.1:5000`.

## Multiple computers
- Reserve a static LAN IP for the server, e.g. `192.168.1.10`.
- Allow inbound TCP 5000 in Windows Firewall for Private network only.
- Client computers open `http://192.168.1.10:5000`.
- For internet access, use a VPN (recommended) or properly hardened HTTPS reverse proxy. Never expose PostgreSQL or the raw app port directly to the public internet.
- Database stays only on central server. Use UPS and daily off-machine backups.

## Next build milestones
1. Purchase workflow + stock-in posting.
2. Customer/supplier payment collection, bill allocation and ledgers.
3. GST invoice configuration, invoice print templates (thermal/A4), returns.
4. Permissions on every route, audit logging, password reset.
5. Barcode label generation and print, batch/expiry tracking.
6. Reports, backup/restore, concurrency and tax calculation tests.
7. Optional Windows desktop shell after workflows stabilize.
