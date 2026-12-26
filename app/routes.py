from decimal import Decimal, InvalidOperation
import secrets
import json
from urllib.parse import urlparse, parse_qs, unquote
from flask import Blueprint, render_template, request, redirect, url_for, session, flash, jsonify
from .db import db_cursor
from .auth import login_required, authenticate

bp = Blueprint("main", __name__)


def D(value, default="0"):
    try:
        return Decimal(str(value if value not in (None, "") else default))
    except (InvalidOperation, TypeError):
        raise ValueError(f"Invalid numeric value: {value}")


def _record_money_tx(c, payment_id, mode, amount, direction, narration):
    mode = _payment_mode(mode)
    account = "CASH" if mode == "CASH" else ("BANK" if mode in {"UPI", "CARD", "BANK", "CHEQUE"} else "CASH")
    c.execute("INSERT INTO account_transactions(payment_id,account_name,txn_type,amount,narration,created_by) VALUES(%s,%s,%s,%s,%s,%s)",
              (payment_id, account, direction, amount, narration, session.get("user_id")))


def _payment_mode(value):
    value = (value or "CASH").upper()
    if value not in {"CASH", "UPI", "CARD", "BANK", "CHEQUE", "OTHER"}:
        raise ValueError("Select a valid payment mode")
    return value


@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        u = authenticate(request.form.get("username", "").strip(), request.form.get("password", ""))
        if u:
            session.clear()
            session.update(user_id=u["id"], username=u["username"], full_name=u["full_name"], role=u["role"])
            return redirect(url_for("main.dashboard"))
        flash("Invalid username or password", "danger")
    return render_template("login.html")


@bp.get("/logout")
def logout():
    session.clear()
    return redirect(url_for("main.login"))


@bp.get("/dashboard")
@login_required
def dashboard():
    with db_cursor() as c:
        c.execute("SELECT COUNT(*) n FROM products WHERE is_active=true")
        products = c.fetchone()["n"]
        c.execute("SELECT COALESCE(SUM(grand_total),0) n FROM sales WHERE invoice_date::date=CURRENT_DATE AND status='POSTED'")
        sales_today = c.fetchone()["n"]
        c.execute("SELECT COUNT(*) n FROM customers WHERE is_active=true")
        customers = c.fetchone()["n"]
        c.execute("SELECT COUNT(*) n FROM products WHERE is_active=true AND stock_qty<=reorder_level")
        low = c.fetchone()["n"]
        c.execute("SELECT COALESCE(SUM(grand_total-paid_total),0) n FROM sales WHERE status='POSTED'")
        customer_due = c.fetchone()["n"]
        c.execute("SELECT COALESCE(SUM(grand_total-paid_total),0) n FROM purchases WHERE status='POSTED'")
        supplier_due = c.fetchone()["n"]
    return render_template("dashboard.html", products=products, sales=sales_today, customers=customers,
                           low_stock=low, customer_due=customer_due, supplier_due=supplier_due)


@bp.route("/products", methods=["GET", "POST"])
@login_required
def products():
    if request.method == "POST":
        f = request.form
        try:
            barcode = f.get("barcode", "").strip()
            name = f.get("product_name", "").strip()
            if not barcode or not name:
                raise ValueError("Barcode and product name are required")
            opening_qty = D(f.get("opening_stock"))
            if opening_qty < 0:
                raise ValueError("Opening stock cannot be negative")
            values = (name, f.get("sku") or None, f.get("brand") or None, f.get("category") or None,
                      f.get("hsn_code") or None, D(f.get("gst_rate")), D(f.get("purchase_price")),
                      D(f.get("mrp")), D(f.get("selling_price")), D(f.get("discount_percent")),
                      D(f.get("reorder_level")))
            with db_cursor() as c:
                c.execute("SELECT id, stock_qty FROM products WHERE barcode=%s FOR UPDATE", (barcode,))
                old = c.fetchone()
                if old:
                    c.execute("""UPDATE products SET product_name=%s,sku=%s,brand=%s,category=%s,hsn_code=%s,
                               gst_rate=%s,purchase_price=%s,mrp=%s,selling_price=%s,discount_percent=%s,reorder_level=%s
                               WHERE id=%s""", values + (old["id"],))
                    if opening_qty > 0:
                        c.execute("UPDATE products SET stock_qty=stock_qty+%s WHERE id=%s", (opening_qty, old["id"]))
                        c.execute("""INSERT INTO stock_movements(product_id,movement_type,reference_type,reference_id,
                                   qty_in,created_by,notes) VALUES(%s,'ADJUSTMENT','PRODUCT',%s,%s,%s,'Manual stock addition from Product Master')""",
                                  (old["id"], old["id"], opening_qty, session["user_id"]))
                        flash(f"Product updated and {opening_qty} stock units added", "success")
                    else:
                        flash("Product updated", "success")
                else:
                    c.execute("""INSERT INTO products(barcode,product_name,sku,brand,category,hsn_code,gst_rate,
                               purchase_price,mrp,selling_price,discount_percent,reorder_level,stock_qty)
                               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id""",
                              (barcode,) + values + (opening_qty,))
                    product_id = c.fetchone()["id"]
                    if opening_qty > 0:
                        c.execute("""INSERT INTO stock_movements(product_id,movement_type,reference_type,reference_id,
                                   qty_in,created_by,notes) VALUES(%s,'OPENING','PRODUCT',%s,%s,%s,'Opening stock at product creation')""",
                                  (product_id, product_id, opening_qty, session["user_id"]))
                    flash("Product saved with opening stock", "success")
        except Exception as e:
            flash("Could not save product: " + str(e), "danger")
        return redirect(url_for("main.products"))
    with db_cursor() as c:
        c.execute("SELECT * FROM products ORDER BY product_name LIMIT 500")
        rows = c.fetchall()
    return render_template("products.html", products=rows)


def _product_lookup_by_code(raw_code):
    """Resolve plain barcode/SKU, numeric product ID, or QR payload containing one."""
    raw = (raw_code or "").strip()
    if not raw:
        return None
    candidates, ids = [raw], []
    try:
        payload = json.loads(raw)
        if isinstance(payload, dict):
            for key in ("barcode", "code", "sku", "product_code", "productId", "product_id", "id"):
                value = payload.get(key)
                if value is not None:
                    candidates.append(str(value).strip())
    except (ValueError, TypeError):
        pass
    if "://" in raw or "/" in raw or "?" in raw or "#" in raw:
        parsed = urlparse(raw)
        query = parse_qs(parsed.query)
        for key in ("barcode", "code", "sku", "product", "product_code", "productId", "product_id", "id"):
            candidates.extend(str(v).strip() for v in query.get(key, []))
        parts = [unquote(p).strip() for p in parsed.path.split("/") if p.strip()]
        if parts:
            candidates.append(parts[-1])
        if parsed.fragment:
            candidates.append(parsed.fragment.strip())
    candidates = list(dict.fromkeys(v for v in candidates if v))
    with db_cursor() as c:
        for value in candidates:
            c.execute("""SELECT id,barcode,sku,product_name,mrp,selling_price,discount_percent,gst_rate,
                               purchase_price,stock_qty
                        FROM products WHERE is_active=true AND
                        (barcode=%s OR COALESCE(sku,'')=%s OR (id::text=%s AND %s ~ '^[0-9]+$')) LIMIT 1""",
                      (value, value, value, value))
            product = c.fetchone()
            if product:
                return product
    return None


@bp.get("/api/product-lookup")
@login_required
def product_lookup_api():
    code = request.args.get("code", "")
    product = _product_lookup_by_code(code)
    if product:
        return jsonify(product), 200
    return jsonify(error="Is QR/barcode se matching product nahi mila. QR mein product barcode, SKU ya product ID hona chahiye.", scanned_code=code), 404


@bp.get("/api/product/<path:barcode>")
@login_required
def product_lookup(barcode):
    product = _product_lookup_by_code(barcode)
    return (jsonify(product), 200) if product else (jsonify(error="Product not found"), 404)


@bp.post("/api/barcode/generate")
@login_required
def generate_barcode():
    def check_digit(first12):
        total = sum(int(d) * (1 if i % 2 == 0 else 3) for i, d in enumerate(first12))
        return str((10 - total % 10) % 10)
    with db_cursor() as c:
        for _ in range(30):
            first12 = "200" + f"{secrets.randbelow(1_000_000_000):09d}"
            code = first12 + check_digit(first12)
            c.execute("SELECT 1 FROM products WHERE barcode=%s", (code,))
            if not c.fetchone():
                return jsonify(barcode=code)
    return jsonify(error="Could not generate unique barcode"), 503


@bp.route("/customers", methods=["GET", "POST"])
@login_required
def customers():
    if request.method == "POST":
        f = request.form
        with db_cursor() as c:
            c.execute("INSERT INTO customers(customer_name,mobile,email,address,opening_balance) VALUES(%s,%s,%s,%s,%s)",
                      (f["customer_name"].strip(), f.get("mobile"), f.get("email"), f.get("address"), D(f.get("opening_balance"))))
        flash("Customer saved", "success")
        return redirect(url_for("main.customers"))
    with db_cursor() as c:
        c.execute("SELECT * FROM customers WHERE is_active=true ORDER BY customer_name LIMIT 500")
        rows = c.fetchall()
    return render_template("customers.html", customers=rows)


@bp.route("/sales", methods=["GET", "POST"])
@login_required
def sales():
    if request.method == "POST":
        f = request.form
        sale_id = None
        saved = False
        try:
            codes = request.form.getlist("barcode[]")
            quantities = request.form.getlist("qty[]")
            discounts = request.form.getlist("discount[]") or ["0"] * len(codes)
            if not codes:
                raise ValueError("Scan at least one product")
            if len(codes) != len(quantities) or len(codes) != len(discounts):
                raise ValueError("Product and quantity rows do not match")
            with db_cursor() as c:
                c.execute("SELECT next_invoice_no('SALE') invoice_no")
                invoice = c.fetchone()["invoice_no"]
                c.execute("INSERT INTO sales(invoice_no,customer_id,bill_type,created_by) VALUES(%s,%s,%s,%s) RETURNING id",
                          (invoice, f.get("customer_id") or None, f.get("bill_type", "GST"), session["user_id"]))
                sale_id = c.fetchone()["id"]
                subtotal = tax_total = grand_total = Decimal("0")
                for code, qraw, discraw in zip(codes, quantities, discounts):
                    qty = D(qraw)
                    if qty <= 0:
                        raise ValueError("Quantity must be positive")
                    p = _product_lookup_by_code(code)
                    if not p:
                        raise ValueError("Product not found for scanned QR/barcode: " + code)
                    c.execute("SELECT * FROM products WHERE id=%s AND is_active=true FOR UPDATE", (p["id"],))
                    p = c.fetchone()
                    if p["stock_qty"] < qty:
                        raise ValueError(f"Insufficient stock for {p['product_name']}. Available: {p['stock_qty']}")
                    price, disc = D(p["selling_price"]), D(discraw)
                    if disc < 0 or disc > 100: raise ValueError("Sale discount must be between 0 and 100 percent")
                    taxable = price * (Decimal("1") - disc / Decimal("100")) * qty
                    rate = D(p["gst_rate"]) if f.get("bill_type") == "GST" else Decimal("0")
                    tax = taxable * rate / Decimal("100")
                    line_total = taxable + tax
                    c.execute("""INSERT INTO sale_items(sale_id,product_id,barcode,product_name,qty,unit_price,
                               discount_percent,gst_rate,taxable_amount,tax_amount,line_total)
                               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                              (sale_id, p["id"], p["barcode"], p["product_name"], qty, price, disc, rate, taxable, tax, line_total))
                    c.execute("UPDATE products SET stock_qty=stock_qty-%s WHERE id=%s", (qty, p["id"]))
                    c.execute("""INSERT INTO stock_movements(product_id,movement_type,reference_type,reference_id,
                               qty_out,created_by) VALUES(%s,'SALE','SALE',%s,%s,%s)""",
                              (p["id"], sale_id, qty, session["user_id"]))
                    subtotal += taxable
                    tax_total += tax
                    grand_total += line_total
                paid = D(f.get("paid_amount"))
                if paid < 0 or paid > grand_total:
                    raise ValueError("Received amount must be between 0 and bill total")
                c.execute("UPDATE sales SET subtotal=%s,tax_total=%s,grand_total=%s,paid_total=%s,payment_status=%s WHERE id=%s",
                          (subtotal, tax_total, grand_total, paid,
                           "PAID" if paid == grand_total else ("PARTIAL" if paid > 0 else "UNPAID"), sale_id))
                if paid > 0:
                    mode = _payment_mode(f.get("payment_mode"))
                    c.execute("""INSERT INTO payments(party_type,customer_id,payment_date,amount,payment_mode,reference_no,notes,received_by)
                               VALUES('CUSTOMER',%s,now(),%s,%s,%s,%s,%s) RETURNING id""",
                              (f.get("customer_id") or None, paid, mode, f.get("payment_reference") or None,
                               "Receipt against " + invoice, session["user_id"]))
                    payment_id = c.fetchone()["id"]
                    _record_money_tx(c, payment_id, mode, paid, "IN", "Customer receipt " + invoice)
                    c.execute("INSERT INTO payment_allocations(payment_id,sale_id,amount) VALUES(%s,%s,%s)",
                              (payment_id, sale_id, paid))
            flash(f"Invoice {invoice} saved. Total ₹{grand_total}; received ₹{paid}; due ₹{grand_total-paid}", "success")
            session["last_sale_invoice"] = invoice
            saved = True
        except Exception as e:
            flash("Sale not saved: " + str(e), "danger")
        return redirect(url_for("main.sale_bill", sale_id=sale_id)) if saved else redirect(url_for("main.sales"))
    with db_cursor() as c:
        c.execute("SELECT id,customer_name,mobile FROM customers WHERE is_active=true ORDER BY customer_name")
        cust = c.fetchall()
    return render_template("sales.html", customers=cust)


@bp.route("/suppliers", methods=["GET", "POST"])
@login_required
def suppliers():
    if request.method == "POST":
        f = request.form
        with db_cursor() as c:
            c.execute("INSERT INTO suppliers(supplier_name,mobile,gstin,address,opening_balance) VALUES(%s,%s,%s,%s,%s)",
                      (f["supplier_name"].strip(), f.get("mobile"), f.get("gstin"), f.get("address"), D(f.get("opening_balance"))))
        flash("Supplier saved", "success")
        return redirect(url_for("main.suppliers"))
    with db_cursor() as c:
        c.execute("SELECT * FROM suppliers WHERE is_active=true ORDER BY supplier_name")
        rows = c.fetchall()
    return render_template("suppliers.html", suppliers=rows)


@bp.route("/purchases", methods=["GET", "POST"])
@login_required
def purchases():
    if request.method == "POST":
        f = request.form
        try:
            codes, quantities, costs = request.form.getlist("barcode[]"), request.form.getlist("qty[]"), request.form.getlist("cost[]")
            discounts = request.form.getlist("discount[]") or ["0"] * len(codes)
            if not codes or len(codes) != len(quantities) or len(codes) != len(costs) or len(codes) != len(discounts):
                raise ValueError("Add at least one valid product row")
            supplier_id = int(f.get("supplier_id") or 0)
            with db_cursor() as c:
                c.execute("SELECT id FROM suppliers WHERE id=%s AND is_active=true", (supplier_id,))
                if not c.fetchone():
                    raise ValueError("Select a valid supplier")
                c.execute("SELECT next_invoice_no('PURCHASE') invoice_no")
                invoice = c.fetchone()["invoice_no"]
                c.execute("""INSERT INTO purchases(invoice_no,supplier_id,supplier_invoice_no,created_by)
                           VALUES(%s,%s,%s,%s) RETURNING id""",
                          (invoice, supplier_id, f.get("supplier_invoice_no") or None, session["user_id"]))
                purchase_id = c.fetchone()["id"]
                subtotal = tax_total = total = Decimal("0")
                for code, qraw, craw, discraw in zip(codes, quantities, costs, discounts):
                    qty, cost, disc = D(qraw), D(craw), D(discraw)
                    if disc < 0 or disc > 100: raise ValueError("Purchase discount must be between 0 and 100 percent")
                    if qty <= 0 or cost < 0:
                        raise ValueError("Quantity must be positive and cost cannot be negative")
                    product = _product_lookup_by_code(code)
                    if not product:
                        raise ValueError("Product not found for QR/barcode: " + code)
                    c.execute("SELECT * FROM products WHERE id=%s FOR UPDATE", (product["id"],))
                    product = c.fetchone()
                    rate = D(product["gst_rate"])
                    taxable = qty * cost * (Decimal("1") - disc / Decimal("100"))
                    tax = taxable * rate / Decimal("100")
                    line = taxable + tax
                    c.execute("""INSERT INTO purchase_items(purchase_id,product_id,qty,unit_cost,discount_percent,gst_rate,taxable_amount,tax_amount,line_total)
                               VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                              (purchase_id, product["id"], qty, cost, disc, rate, taxable, tax, line))
                    c.execute("UPDATE products SET stock_qty=stock_qty+%s,purchase_price=%s WHERE id=%s", (qty, cost * (Decimal("1") - disc / Decimal("100")), product["id"]))
                    c.execute("""INSERT INTO stock_movements(product_id,movement_type,reference_type,reference_id,qty_in,created_by)
                               VALUES(%s,'PURCHASE','PURCHASE',%s,%s,%s)""",
                              (product["id"], purchase_id, qty, session["user_id"]))
                    subtotal += taxable
                    tax_total += tax
                    total += line
                paid = D(f.get("paid_amount"))
                if paid < 0 or paid > total:
                    raise ValueError("Paid amount must be between 0 and purchase total")
                c.execute("UPDATE purchases SET subtotal=%s,tax_total=%s,grand_total=%s,paid_total=%s WHERE id=%s",
                          (subtotal, tax_total, total, paid, purchase_id))
                if paid > 0:
                    c.execute("""INSERT INTO payments(party_type,supplier_id,amount,payment_mode,reference_no,notes,received_by)
                               VALUES('SUPPLIER',%s,%s,%s,%s,%s,%s) RETURNING id""",
                              (supplier_id, paid, _payment_mode(f.get("payment_mode")), f.get("payment_reference") or None,
                               "Payment against " + invoice, session["user_id"]))
                    payment_id = c.fetchone()["id"]
                    _record_money_tx(c, payment_id, f.get("payment_mode"), paid, "OUT", "Supplier payment " + invoice)
                    c.execute("INSERT INTO payment_allocations(payment_id,purchase_id,amount) VALUES(%s,%s,%s)",
                              (payment_id, purchase_id, paid))
            flash(f"Purchase {invoice} saved. Total ₹{total}; paid ₹{paid}; balance ₹{total-paid}", "success")
        except Exception as e:
            flash("Purchase not saved: " + str(e), "danger")
        return redirect(url_for("main.purchases"))
    with db_cursor() as c:
        c.execute("SELECT id,supplier_name FROM suppliers WHERE is_active=true ORDER BY supplier_name")
        supplier_rows = c.fetchall()
    return render_template("purchases.html", suppliers=supplier_rows)


@bp.route("/payments", methods=["GET", "POST"])
@login_required
def party_payments():
    if request.method == "POST":
        f = request.form
        try:
            party_type = (f.get("party_type") or "CUSTOMER").upper()
            party_id = int(f.get("party_id") or 0)
            amount = D(f.get("amount"))
            if party_type not in {"CUSTOMER", "SUPPLIER"} or party_id <= 0 or amount <= 0:
                raise ValueError("Select party and enter a payment amount greater than zero")
            mode = _payment_mode(f.get("payment_mode"))
            with db_cursor() as c:
                if party_type == "CUSTOMER":
                    c.execute("SELECT id,opening_balance FROM customers WHERE id=%s AND is_active=true FOR UPDATE", (party_id,))
                    party = c.fetchone()
                    if not party:
                        raise ValueError("Customer not found")
                    c.execute("SELECT id,grand_total,paid_total FROM sales WHERE customer_id=%s AND status='POSTED' AND grand_total>paid_total ORDER BY invoice_date,id FOR UPDATE", (party_id,))
                else:
                    c.execute("SELECT id,opening_balance FROM suppliers WHERE id=%s AND is_active=true FOR UPDATE", (party_id,))
                    party = c.fetchone()
                    if not party:
                        raise ValueError("Supplier not found")
                    c.execute("SELECT id,grand_total,paid_total FROM purchases WHERE supplier_id=%s AND status='POSTED' AND grand_total>paid_total ORDER BY invoice_date,id FOR UPDATE", (party_id,))
                invoices = c.fetchall()
                if party_type == "CUSTOMER":
                    c.execute("SELECT COALESCE(SUM(grand_total),0) total,COALESCE(SUM(paid_total),0) paid FROM sales WHERE customer_id=%s AND status='POSTED'", (party_id,))
                else:
                    c.execute("SELECT COALESCE(SUM(grand_total),0) total,COALESCE(SUM(paid_total),0) paid FROM purchases WHERE supplier_id=%s AND status='POSTED'", (party_id,))
                totals = c.fetchone()
                c.execute("""SELECT COALESCE(SUM(p.amount-COALESCE(a.allocated,0)),0) amount
                           FROM payments p LEFT JOIN (SELECT payment_id,SUM(amount) allocated FROM payment_allocations GROUP BY payment_id) a ON a.payment_id=p.id
                           WHERE p.party_type=%s AND """ + ("p.customer_id=%s" if party_type == "CUSTOMER" else "p.supplier_id=%s"), (party_type, party_id))
                on_account_paid = c.fetchone()["amount"]
                due = D(party["opening_balance"]) + D(totals["total"]) - D(totals["paid"]) - D(on_account_paid)
                if amount > due:
                    raise ValueError(f"Payment ₹{amount} due se zyada hai. Current outstanding ₹{due}")
                if party_type == "CUSTOMER":
                    c.execute("""INSERT INTO payments(party_type,customer_id,amount,payment_mode,reference_no,notes,received_by)
                               VALUES('CUSTOMER',%s,%s,%s,%s,%s,%s) RETURNING id""",
                              (party_id, amount, mode, f.get("reference_no") or None, f.get("notes") or "Customer receipt", session["user_id"]))
                else:
                    c.execute("""INSERT INTO payments(party_type,supplier_id,amount,payment_mode,reference_no,notes,received_by)
                               VALUES('SUPPLIER',%s,%s,%s,%s,%s,%s) RETURNING id""",
                              (party_id, amount, mode, f.get("reference_no") or None, f.get("notes") or "Supplier payment", session["user_id"]))
                payment_id = c.fetchone()["id"]
                _record_money_tx(c, payment_id, mode, amount, "IN" if party_type == "CUSTOMER" else "OUT", ("Customer receipt " if party_type == "CUSTOMER" else "Supplier payment ") + str(party_id))
                remaining = amount
                for inv in invoices:
                    if remaining <= 0:
                        break
                    outstanding = D(inv["grand_total"]) - D(inv["paid_total"])
                    allocated = min(remaining, outstanding)
                    if allocated <= 0:
                        continue
                    if party_type == "CUSTOMER":
                        c.execute("UPDATE sales SET paid_total=paid_total+%s,payment_status=CASE WHEN paid_total+%s>=grand_total THEN 'PAID' ELSE 'PARTIAL' END WHERE id=%s", (allocated, allocated, inv["id"]))
                        c.execute("INSERT INTO payment_allocations(payment_id,sale_id,amount) VALUES(%s,%s,%s)", (payment_id, inv["id"], allocated))
                    else:
                        c.execute("UPDATE purchases SET paid_total=paid_total+%s WHERE id=%s", (allocated, inv["id"]))
                        c.execute("INSERT INTO payment_allocations(payment_id,purchase_id,amount) VALUES(%s,%s,%s)", (payment_id, inv["id"], allocated))
                    remaining -= allocated
            flash(f"Payment saved: ₹{amount}. Remaining outstanding: ₹{due-amount}", "success")
        except Exception as e:
            flash("Payment not saved: " + str(e), "danger")
        return redirect(url_for("main.party_payments"))
    with db_cursor() as c:
        c.execute("SELECT id,customer_name AS name FROM customers WHERE is_active=true ORDER BY customer_name")
        customers = c.fetchall()
        c.execute("SELECT id,supplier_name AS name FROM suppliers WHERE is_active=true ORDER BY supplier_name")
        suppliers = c.fetchall()
    return render_template("payments.html", customers=customers, suppliers=suppliers)


@bp.get("/ledger")
@login_required
def ledger():
    with db_cursor() as c:
        c.execute("""SELECT c.id,c.customer_name,c.mobile,
                   c.opening_balance+COALESCE(s.billed,0) billed,
                   COALESCE(s.paid,0)+COALESCE(p.unallocated,0) paid,
                   c.opening_balance+COALESCE(s.billed,0)-COALESCE(s.paid,0)-COALESCE(p.unallocated,0) due
                   FROM customers c
                   LEFT JOIN (SELECT customer_id,SUM(grand_total) billed,SUM(paid_total) paid FROM sales WHERE status='POSTED' GROUP BY customer_id) s ON s.customer_id=c.id
                   LEFT JOIN (SELECT x.customer_id,SUM(x.amount-COALESCE(a.allocated,0)) unallocated FROM payments x
                              LEFT JOIN (SELECT payment_id,SUM(amount) allocated FROM payment_allocations GROUP BY payment_id) a ON a.payment_id=x.id
                              WHERE x.party_type='CUSTOMER' GROUP BY x.customer_id) p ON p.customer_id=c.id
                   ORDER BY c.customer_name""")
        rows = c.fetchall()
        c.execute("""SELECT s.id,s.supplier_name,s.mobile,
                   s.opening_balance+COALESCE(pu.purchased,0) purchased,
                   COALESCE(pu.paid,0)+COALESCE(pay.unallocated,0) paid,
                   s.opening_balance+COALESCE(pu.purchased,0)-COALESCE(pu.paid,0)-COALESCE(pay.unallocated,0) due
                   FROM suppliers s
                   LEFT JOIN (SELECT supplier_id,SUM(grand_total) purchased,SUM(paid_total) paid FROM purchases WHERE status='POSTED' GROUP BY supplier_id) pu ON pu.supplier_id=s.id
                   LEFT JOIN (SELECT x.supplier_id,SUM(x.amount-COALESCE(a.allocated,0)) unallocated FROM payments x
                              LEFT JOIN (SELECT payment_id,SUM(amount) allocated FROM payment_allocations GROUP BY payment_id) a ON a.payment_id=x.id
                              WHERE x.party_type='SUPPLIER' GROUP BY x.supplier_id) pay ON pay.supplier_id=s.id
                   ORDER BY s.supplier_name""")
        supplier_rows = c.fetchall()
        c.execute("""SELECT pu.invoice_no,pu.invoice_date,sp.supplier_name,pr.product_name,pr.barcode,
                   pi.qty,pi.unit_cost,pi.discount_percent,pi.line_total,pu.grand_total,pu.paid_total,
                   (pu.grand_total-pu.paid_total) due
                   FROM purchases pu JOIN suppliers sp ON sp.id=pu.supplier_id
                   JOIN purchase_items pi ON pi.purchase_id=pu.id
                   JOIN products pr ON pr.id=pi.product_id
                   WHERE pu.status='POSTED' ORDER BY pu.invoice_date DESC,pu.id DESC,pi.id""")
        purchase_rows = c.fetchall()
    return render_template("ledger.html", rows=rows, supplier_rows=supplier_rows, purchase_rows=purchase_rows)


@bp.get("/customer-ledger/<int:customer_id>")
@login_required
def customer_ledger(customer_id):
    with db_cursor() as c:
        c.execute("SELECT * FROM customers WHERE id=%s", (customer_id,)); customer=c.fetchone()
        if not customer: flash("Customer not found", "danger"); return redirect(url_for("main.ledger"))
        c.execute("SELECT id,invoice_no,invoice_date,grand_total,paid_total,payment_status FROM sales WHERE customer_id=%s AND status='POSTED' ORDER BY invoice_date,id", (customer_id,)); invoices=c.fetchall()
        c.execute("SELECT p.id,p.payment_date,p.amount,p.payment_mode,p.reference_no,COALESCE(p.receipt_no,'') receipt_no FROM payments p WHERE p.customer_id=%s ORDER BY p.payment_date,p.id", (customer_id,)); receipts=c.fetchall()
    return render_template("customer_ledger.html", customer=customer, invoices=invoices, receipts=receipts)


@bp.get("/bill/<int:sale_id>")
@login_required
def sale_bill(sale_id):
    with db_cursor() as c:
        c.execute("SELECT s.*,c.customer_name,c.mobile,c.address FROM sales s LEFT JOIN customers c ON c.id=s.customer_id WHERE s.id=%s", (sale_id,)); sale=c.fetchone()
        if not sale: return "Bill not found",404
        c.execute("SELECT * FROM sale_items WHERE sale_id=%s ORDER BY id", (sale_id,)); items=c.fetchall()
        c.execute("""SELECT p.receipt_no,p.payment_date,a.amount,p.payment_mode,p.reference_no
                   FROM payment_allocations a JOIN payments p ON p.id=a.payment_id
                   WHERE a.sale_id=%s ORDER BY p.payment_date,p.id""", (sale_id,)); receipts=c.fetchall()
    return render_template("bill.html", sale=sale, items=items, receipts=receipts)


@bp.get("/day-book")
@login_required
def day_book():
    date_from=request.args.get("from") or __import__('datetime').date.today().isoformat()
    date_to=request.args.get("to") or date_from
    with db_cursor() as c:
        
        c.execute("""SELECT txn_date,txn_type,reference,party,amount,details FROM (
          SELECT s.invoice_date::date AS txn_date,
                 'SALE' AS txn_type,
                 s.invoice_no AS reference,
                 COALESCE(c.customer_name,'Walk-in') AS party,
                 s.grand_total AS amount,
                 'Bill total' AS details
          FROM sales s
          LEFT JOIN customers c ON c.id=s.customer_id
          WHERE s.status='POSTED'
            AND s.invoice_date::date BETWEEN %s AND %s

          UNION ALL

          SELECT p.invoice_date::date,
                 'PURCHASE',
                 p.invoice_no,
                 COALESCE(sp.supplier_name,'Supplier'),
                 p.grand_total,
                 'Purchase total'
          FROM purchases p
          LEFT JOIN suppliers sp ON sp.id=p.supplier_id
          WHERE p.status='POSTED'
            AND p.invoice_date::date BETWEEN %s AND %s

          UNION ALL

          SELECT pay.payment_date::date,
                 CASE WHEN pay.party_type='CUSTOMER'
                      THEN 'RECEIPT' ELSE 'PAYMENT' END,
                 COALESCE(pay.receipt_no,'PAY-'||pay.id::text),
                 COALESCE(c.customer_name,sp.supplier_name,'Party'),
                 pay.amount,
                 pay.payment_mode||' '||COALESCE(pay.reference_no,'')
          FROM payments pay
          LEFT JOIN customers c ON c.id=pay.customer_id
          LEFT JOIN suppliers sp ON sp.id=pay.supplier_id
          WHERE pay.payment_date::date BETWEEN %s AND %s

        ) x ORDER BY txn_date,txn_type,reference""",
        (date_from,date_to,date_from,date_to,date_from,date_to))
        rows=c.fetchall()

    return render_template("day_book.html", rows=rows, date_from=date_from, date_to=date_to)


@bp.get("/receipts")
@login_required
def receipts():
    with db_cursor() as c:
        c.execute("""SELECT p.*,COALESCE(c.customer_name,sp.supplier_name,'') party_name FROM payments p LEFT JOIN customers c ON c.id=p.customer_id LEFT JOIN suppliers sp ON sp.id=p.supplier_id ORDER BY payment_date DESC,p.id DESC LIMIT 500"""); rows=c.fetchall()
    return render_template("receipts.html", rows=rows)


@bp.route("/cash-bank", methods=["GET", "POST"])
@login_required
def cash_bank():
    if request.method == "POST":
        try:
            amount = D(request.form.get("amount"))
            with db_cursor() as c:
                if request.form.get("action") == "adjustment":
                    account, direction = request.form.get("account"), request.form.get("direction")
                    if account not in {"CASH", "BANK"} or direction not in {"IN", "OUT"} or amount <= 0:
                        raise ValueError("Select account/direction and enter a valid amount")
                    c.execute("INSERT INTO account_transactions(account_name,txn_type,amount,narration,created_by) VALUES(%s,%s,%s,%s,%s)", (account, direction, amount, request.form.get("narration") or "Opening balance / adjustment", session["user_id"]))
                    flash("Cash/Bank entry recorded", "success")
                else:
                    source, target = request.form.get("source"), request.form.get("target")
                    if source not in {"CASH", "BANK"} or target not in {"CASH", "BANK"} or source == target or amount <= 0:
                        raise ValueError("Select different accounts and enter a valid amount")
                    c.execute("INSERT INTO account_transactions(account_name,txn_type,amount,narration,created_by) VALUES(%s,'OUT',%s,%s,%s)", (source, amount, "Transfer to " + target, session["user_id"]))
                    c.execute("INSERT INTO account_transactions(account_name,txn_type,amount,narration,created_by) VALUES(%s,'IN',%s,%s,%s)", (target, amount, "Transfer from " + source, session["user_id"]))
                    flash("Cash/Bank transfer recorded", "success")
        except Exception as e: flash("Transfer not saved: " + str(e), "danger")
        return redirect(url_for("main.cash_bank"))
    with db_cursor() as c:
        c.execute("""SELECT account_name,COALESCE(SUM(CASE WHEN txn_type='IN' THEN amount ELSE -amount END),0) balance FROM account_transactions GROUP BY account_name ORDER BY account_name"""); balances=c.fetchall()
        c.execute("SELECT * FROM account_transactions ORDER BY txn_date DESC,id DESC LIMIT 500"); rows=c.fetchall()
    return render_template("cash_bank.html", balances=balances, rows=rows)


@bp.get("/supplier-ledger/<int:supplier_id>")
@login_required
def supplier_ledger(supplier_id):
    with db_cursor() as c:
        c.execute("SELECT * FROM suppliers WHERE id=%s", (supplier_id,)); supplier=c.fetchone()
        if not supplier: return "Supplier not found",404
        c.execute("SELECT id,invoice_no,invoice_date,grand_total,paid_total,(grand_total-paid_total) due FROM purchases WHERE supplier_id=%s AND status='POSTED' ORDER BY invoice_date,id", (supplier_id,)); invoices=c.fetchall()
        c.execute("SELECT receipt_no,payment_date,amount,payment_mode,reference_no FROM payments WHERE supplier_id=%s ORDER BY payment_date,id", (supplier_id,)); payments=c.fetchall()
    return render_template("supplier_ledger.html", supplier=supplier, invoices=invoices, payments=payments)


@bp.get("/receipt/<int:payment_id>")
@login_required
def payment_receipt(payment_id):
    with db_cursor() as c:
        c.execute("SELECT p.*,COALESCE(c.customer_name,sp.supplier_name,'') party_name,COALESCE(c.mobile,sp.mobile,'') mobile FROM payments p LEFT JOIN customers c ON c.id=p.customer_id LEFT JOIN suppliers sp ON sp.id=p.supplier_id WHERE p.id=%s", (payment_id,)); payment=c.fetchone()
    if not payment: return "Receipt not found",404
    return render_template("payment_receipt.html", payment=payment)


@bp.get("/sales-register")
@login_required
def sales_register():
    with db_cursor() as c:
        c.execute("SELECT s.id,s.invoice_no,s.invoice_date,s.grand_total,s.paid_total,s.payment_status,COALESCE(c.customer_name,'Walk-in') customer_name,COALESCE(c.mobile,'') mobile FROM sales s LEFT JOIN customers c ON c.id=s.customer_id WHERE s.status='POSTED' ORDER BY s.invoice_date DESC,s.id DESC LIMIT 1000")
        rows=c.fetchall()
    return render_template("sales_register.html", rows=rows)
