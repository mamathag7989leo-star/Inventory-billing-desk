"""
Inventory and Billing Desk - a small shop's point-of-sale in a browser.
Python Hackathon A.Y. 2026-27

Features
1. Product master (price, GST, stock) stored in SQLite
2. Billing page with cart and discount
3. PDF bill with an ever-increasing bill number
4. Stock reduces after every sale, low-stock list
5. Daily sales report with a chart
6. Search products and past bills
+ Level up: barcode entry box so a scanner can add items

Run:  streamlit run app.py
"""
import io
import sqlite3
from datetime import date, datetime

import pandas as pd
import streamlit as st
from reportlab.lib import colors
from reportlab.lib.pagesizes import A5
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

DB_FILE = "shop.db"
SHOP_NAME = "My Mini Mart"
FIRST_BILL_NO = 1001


# ---------------------------------------------------------------- database
def get_con():
    con = sqlite3.connect(DB_FILE)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    """Create tables and add a few sample products the first time."""
    con = get_con()
    con.executescript(
        """
        CREATE TABLE IF NOT EXISTS products (
            id      INTEGER PRIMARY KEY AUTOINCREMENT,
            barcode TEXT UNIQUE,
            name    TEXT NOT NULL,
            price   REAL NOT NULL CHECK (price >= 0),
            gst     REAL NOT NULL CHECK (gst >= 0),
            stock   INTEGER NOT NULL CHECK (stock >= 0)
        );
        CREATE TABLE IF NOT EXISTS bills (
            bill_no  INTEGER PRIMARY KEY,
            bill_time TEXT NOT NULL,
            customer TEXT,
            subtotal REAL NOT NULL,
            gst      REAL NOT NULL,
            discount_pct REAL NOT NULL,
            total    REAL NOT NULL
        );
        CREATE TABLE IF NOT EXISTS bill_items (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            bill_no    INTEGER NOT NULL REFERENCES bills(bill_no),
            product_id INTEGER NOT NULL,
            name       TEXT NOT NULL,
            price      REAL NOT NULL,
            gst        REAL NOT NULL,
            qty        INTEGER NOT NULL
        );
        """
    )
    if con.execute("SELECT COUNT(*) FROM products").fetchone()[0] == 0:
        samples = [
            ("8901234500011", "Basmati Rice 1kg", 95.0, 5, 40),
            ("8901234500028", "Sugar 1kg", 45.0, 5, 60),
            ("8901234500035", "Toor Dal 1kg", 140.0, 5, 8),
            ("8901234500042", "Notebook 200 pages", 55.0, 12, 30),
            ("8901234500059", "Ball Pen (blue)", 10.0, 12, 5),
            ("8901234500066", "Bath Soap", 38.0, 18, 25),
        ]
        con.executemany(
            "INSERT INTO products (barcode, name, price, gst, stock) VALUES (?,?,?,?,?)",
            samples,
        )
    con.commit()
    con.close()


def query_df(sql, params=()):
    con = get_con()
    df = pd.read_sql_query(sql, con, params=params)
    con.close()
    return df


def find_by_barcode(code):
    con = get_con()
    row = con.execute("SELECT * FROM products WHERE barcode = ?", (code.strip(),)).fetchone()
    con.close()
    return row


# ---------------------------------------------------------------- billing logic
def compute_totals(cart, discount_pct):
    """Return subtotal, gst, discount amount and grand total for the cart."""
    subtotal = sum(i["price"] * i["qty"] for i in cart.values())
    gst = sum(i["price"] * i["qty"] * i["gst"] / 100 for i in cart.values())
    discount_amt = (subtotal + gst) * discount_pct / 100
    total = round(subtotal + gst - discount_amt, 2)
    return round(subtotal, 2), round(gst, 2), round(discount_amt, 2), total


def save_sale(cart, discount_pct, customer):
    """Save the bill, give it the next bill number and reduce the stock.

    Everything happens in one transaction, so a failed sale changes nothing.
    Returns (bill_no, bill_time, subtotal, gst, discount_amt, total).
    """
    con = get_con()
    try:
        con.execute("BEGIN IMMEDIATE")
        # check stock first
        for item in cart.values():
            row = con.execute("SELECT stock, name FROM products WHERE id = ?", (item["id"],)).fetchone()
            if row is None:
                raise ValueError(f"{item['name']} no longer exists.")
            if row["stock"] < item["qty"]:
                raise ValueError(f"Only {row['stock']} of {row['name']} left in stock.")

        bill_no = con.execute(
            "SELECT COALESCE(MAX(bill_no), ?) + 1 FROM bills", (FIRST_BILL_NO - 1,)
        ).fetchone()[0]
        subtotal, gst, discount_amt, total = compute_totals(cart, discount_pct)
        bill_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        con.execute(
            "INSERT INTO bills VALUES (?,?,?,?,?,?,?)",
            (bill_no, bill_time, customer, subtotal, gst, discount_pct, total),
        )
        for item in cart.values():
            con.execute(
                "INSERT INTO bill_items (bill_no, product_id, name, price, gst, qty) VALUES (?,?,?,?,?,?)",
                (bill_no, item["id"], item["name"], item["price"], item["gst"], item["qty"]),
            )
            con.execute(
                "UPDATE products SET stock = stock - ? WHERE id = ?", (item["qty"], item["id"])
            )
        con.commit()
        return bill_no, bill_time, subtotal, gst, discount_amt, total
    except Exception:
        con.rollback()
        raise
    finally:
        con.close()


def make_pdf(bill_no, bill_time, customer, cart, discount_pct, subtotal, gst, discount_amt, total):
    """Build the PDF bill in memory and return the bytes."""
    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A5, leftMargin=12 * mm, rightMargin=12 * mm,
                            topMargin=12 * mm, bottomMargin=12 * mm)
    styles = getSampleStyleSheet()
    story = [
        Paragraph(f"<b>{SHOP_NAME}</b>", styles["Title"]),
        Paragraph(f"Bill No: <b>{bill_no}</b> &nbsp;&nbsp; Date: {bill_time}", styles["Normal"]),
        Paragraph(f"Customer: {customer or 'Walk-in'}", styles["Normal"]),
        Spacer(1, 6 * mm),
    ]
    rows = [["Item", "Qty", "Price", "GST%", "Amount"]]
    for i in cart.values():
        rows.append([i["name"], i["qty"], f"{i['price']:.2f}", f"{i['gst']:g}",
                     f"{i['price'] * i['qty']:.2f}"])
    table = Table(rows, colWidths=[52 * mm, 12 * mm, 20 * mm, 14 * mm, 22 * mm], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1F3A6B")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.grey),
        ("ALIGN", (1, 0), (-1, -1), "RIGHT"),
        ("FONTSIZE", (0, 0), (-1, -1), 9),
    ]))
    story += [table, Spacer(1, 5 * mm)]
    totals = [
        ["Subtotal", f"{subtotal:.2f}"],
        ["GST", f"{gst:.2f}"],
        [f"Discount ({discount_pct:g}%)", f"-{discount_amt:.2f}" if discount_amt else "0.00"],
        ["TOTAL (Rs.)", f"{total:.2f}"],
    ]
    t2 = Table(totals, colWidths=[40 * mm, 30 * mm], hAlign="RIGHT")
    t2.setStyle(TableStyle([
        ("ALIGN", (1, 0), (1, -1), "RIGHT"),
        ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
        ("LINEABOVE", (0, -1), (-1, -1), 0.5, colors.black),
        ("FONTSIZE", (0, 0), (-1, -1), 10),
    ]))
    story += [t2, Spacer(1, 8 * mm), Paragraph("Thank you! Visit again.", styles["Italic"])]
    doc.build(story)
    return buf.getvalue()


# ---------------------------------------------------------------- cart helpers
def add_to_cart(product, qty=1):
    """Add a product row (sqlite Row) to the cart, never above available stock."""
    cart = st.session_state.cart
    pid = product["id"]
    current = cart[pid]["qty"] if pid in cart else 0
    if current + qty > product["stock"]:
        return False, f"Only {product['stock']} of {product['name']} in stock."
    if pid in cart:
        cart[pid]["qty"] += qty
    else:
        cart[pid] = {"id": pid, "name": product["name"], "price": product["price"],
                     "gst": product["gst"], "qty": qty, "stock": product["stock"]}
    st.session_state[f"qty_{pid}"] = cart[pid]["qty"]  # keep the cart's qty box in sync
    return True, f"Added {product['name']}."


def set_qty(pid):
    """Called when the cashier edits a quantity box in the cart."""
    if pid in st.session_state.cart:
        st.session_state.cart[pid]["qty"] = int(st.session_state[f"qty_{pid}"])


def on_barcode_scan():
    """Called when a scanner (which types the code + Enter) fills the barcode box."""
    code = st.session_state.barcode_input.strip()
    st.session_state.barcode_input = ""
    if not code:
        return
    product = find_by_barcode(code)
    if product is None:
        st.session_state.scan_msg = ("error", f"No product with barcode {code}.")
        return
    ok, msg = add_to_cart(product)
    st.session_state.scan_msg = ("success" if ok else "error", msg)


# ---------------------------------------------------------------- pages
def page_billing():
    st.header("🧾 Billing")
    left, right = st.columns([1, 1.2], gap="large")

    with left:
        st.subheader("Add items")
        st.text_input("📷 Scan barcode (click here, then scan)", key="barcode_input",
                      on_change=on_barcode_scan)
        if "scan_msg" in st.session_state:
            kind, text = st.session_state.pop("scan_msg")
            (st.success if kind == "success" else st.error)(text)

        products = query_df("SELECT * FROM products WHERE stock > 0 ORDER BY name")
        if products.empty:
            st.warning("No products in stock. Add products in the Products page.")
        else:
            labels = {f"{r['name']}  (Rs.{r['price']:.2f}, stock {r['stock']})": r["id"]
                      for _, r in products.iterrows()}
            choice = st.selectbox("Or pick a product", list(labels))
            qty = st.number_input("Quantity", min_value=1, value=1, step=1)
            if st.button("➕ Add to cart"):
                con = get_con()
                row = con.execute("SELECT * FROM products WHERE id = ?", (labels[choice],)).fetchone()
                con.close()
                ok, msg = add_to_cart(row, int(qty))
                (st.success if ok else st.error)(msg)

    with right:
        st.subheader("Cart")
        cart = st.session_state.cart
        if not cart:
            st.info("Cart is empty.")
        for pid in list(cart):
            item = cart[pid]
            c1, c2, c3, c4 = st.columns([3, 1.4, 1.4, 0.8])
            c1.write(f"**{item['name']}**  \nRs.{item['price']:.2f} + {item['gst']:g}% GST")
            c2.number_input("Qty", min_value=1, max_value=int(item["stock"]),
                            key=f"qty_{pid}", on_change=set_qty, args=(pid,),
                            label_visibility="collapsed")
            c3.write(f"Rs.{item['price'] * item['qty']:.2f}")
            if c4.button("✖", key=f"del_{pid}"):
                del cart[pid]
                st.rerun()

        customer = st.text_input("Customer name (optional)")
        discount = st.number_input("Discount %", min_value=0.0, max_value=100.0, value=0.0, step=1.0)
        subtotal, gst, discount_amt, total = compute_totals(cart, discount)
        m1, m2, m3 = st.columns(3)
        m1.metric("Subtotal", f"Rs.{subtotal:.2f}")
        m2.metric("GST", f"Rs.{gst:.2f}")
        m3.metric("Total", f"Rs.{total:.2f}", delta=f"-{discount_amt:.2f}" if discount_amt else None)

        b1, b2 = st.columns(2)
        if b1.button("✅ Generate bill", type="primary", disabled=not cart):
            try:
                bill_no, bill_time, subtotal, gst, discount_amt, total = save_sale(
                    cart, discount, customer.strip())
                pdf = make_pdf(bill_no, bill_time, customer.strip(), cart, discount,
                               subtotal, gst, discount_amt, total)
                st.session_state.last_bill = (bill_no, pdf)
                st.session_state.cart = {}
                st.rerun()
            except ValueError as err:
                st.error(str(err))
        if b2.button("🗑 Clear cart", disabled=not cart):
            st.session_state.cart = {}
            st.rerun()

    if "last_bill" in st.session_state:
        bill_no, pdf = st.session_state.last_bill
        st.success(f"Bill #{bill_no} saved and stock updated.")
        st.download_button(f"⬇ Download bill #{bill_no} (PDF)", pdf,
                           file_name=f"bill_{bill_no}.pdf", mime="application/pdf")


def page_products():
    st.header("📦 Product master")
    with st.form("add_product", clear_on_submit=True):
        st.subheader("Add a product")
        c1, c2 = st.columns(2)
        name = c1.text_input("Name")
        barcode = c2.text_input("Barcode (optional)")
        c3, c4, c5 = st.columns(3)
        price = c3.number_input("Price (Rs.)", min_value=0.0, step=1.0)
        gst = c4.selectbox("GST %", [0, 5, 12, 18, 28], index=1)
        stock = c5.number_input("Opening stock", min_value=0, step=1)
        if st.form_submit_button("Save product"):
            if not name.strip():
                st.error("Name is required.")
            else:
                try:
                    con = get_con()
                    con.execute(
                        "INSERT INTO products (barcode, name, price, gst, stock) VALUES (?,?,?,?,?)",
                        (barcode.strip() or None, name.strip(), price, gst, int(stock)))
                    con.commit()
                    con.close()
                    st.success(f"Added {name}.")
                except sqlite3.IntegrityError:
                    st.error("That barcode already exists.")

    st.subheader("Edit products")
    df = query_df("SELECT id, barcode, name, price, gst, stock FROM products ORDER BY name")
    edited = st.data_editor(df, hide_index=True, disabled=["id"], num_rows="fixed",
                            width="stretch", key="product_editor")
    c1, c2 = st.columns(2)
    if c1.button("💾 Save changes"):
        try:
            con = get_con()
            for _, r in edited.iterrows():
                con.execute(
                    "UPDATE products SET barcode=?, name=?, price=?, gst=?, stock=? WHERE id=?",
                    (r["barcode"] or None, r["name"], float(r["price"]), float(r["gst"]),
                     int(r["stock"]), int(r["id"])))
            con.commit()
            con.close()
            st.success("Changes saved.")
        except (sqlite3.IntegrityError, ValueError, TypeError) as err:
            st.error(f"Could not save: {err}")
    with c2:
        del_name = st.selectbox("Delete a product", [""] + df["name"].tolist(),
                                label_visibility="collapsed")
        if del_name and st.button(f"Delete '{del_name}'"):
            con = get_con()
            con.execute("DELETE FROM products WHERE name = ?", (del_name,))
            con.commit()
            con.close()
            st.rerun()


def page_low_stock():
    st.header("⚠️ Low stock")
    limit = st.slider("Show products with stock at or below", 0, 50, 10)
    df = query_df("SELECT name, barcode, stock FROM products WHERE stock <= ? ORDER BY stock",
                  (limit,))
    if df.empty:
        st.success("Nothing is running low.")
    else:
        st.warning(f"{len(df)} product(s) need restocking.")
        st.dataframe(df, hide_index=True, width="stretch")


def page_report():
    st.header("📊 Daily sales report")
    day = st.date_input("Day", value=date.today())
    day_s = day.strftime("%Y-%m-%d")
    bills = query_df(
        "SELECT bill_no, substr(bill_time, 12) AS time, customer, subtotal, gst, "
        "discount_pct, total FROM bills WHERE substr(bill_time,1,10) = ? ORDER BY bill_no", (day_s,))
    c1, c2, c3 = st.columns(3)
    c1.metric("Bills", len(bills))
    c2.metric("Sales (Rs.)", f"{bills['total'].sum():.2f}" if not bills.empty else "0.00")
    items = query_df(
        "SELECT COALESCE(SUM(qty),0) AS n FROM bill_items WHERE bill_no IN "
        "(SELECT bill_no FROM bills WHERE substr(bill_time,1,10) = ?)", (day_s,))
    c3.metric("Items sold", int(items["n"][0]))

    if bills.empty:
        st.info("No bills on this day.")
    else:
        st.dataframe(bills, hide_index=True, width="stretch")

    st.subheader("Sales per day")
    daily = query_df(
        "SELECT substr(bill_time,1,10) AS day, ROUND(SUM(total),2) AS sales FROM bills "
        "GROUP BY day ORDER BY day DESC LIMIT 30")
    if daily.empty:
        st.info("The chart appears after the first bill.")
    else:
        st.bar_chart(daily.sort_values("day").set_index("day")["sales"])


def page_search():
    st.header("🔍 Search")
    tab1, tab2 = st.tabs(["Products", "Past bills"])
    with tab1:
        q = st.text_input("Product name or barcode", key="q_product")
        df = query_df(
            "SELECT name, barcode, price, gst, stock FROM products "
            "WHERE name LIKE ? OR barcode LIKE ? ORDER BY name", (f"%{q}%", f"%{q}%"))
        st.dataframe(df, hide_index=True, width="stretch")
    with tab2:
        q = st.text_input("Bill number, customer name or date (YYYY-MM-DD)", key="q_bill")
        df = query_df(
            "SELECT bill_no, bill_time, customer, total FROM bills "
            "WHERE CAST(bill_no AS TEXT) LIKE ? OR customer LIKE ? OR bill_time LIKE ? "
            "ORDER BY bill_no DESC LIMIT 200", (f"%{q}%", f"%{q}%", f"%{q}%"))
        st.dataframe(df, hide_index=True, width="stretch")
        if not df.empty:
            pick = st.selectbox("View bill items", df["bill_no"].tolist())
            st.dataframe(
                query_df("SELECT name, qty, price, gst FROM bill_items WHERE bill_no = ?", (int(pick),)),
                hide_index=True, width="stretch")


# ---------------------------------------------------------------- main
def main():
    st.set_page_config(page_title="Inventory and Billing Desk", page_icon="🧾", layout="wide")
    init_db()
    if "cart" not in st.session_state:
        st.session_state.cart = {}

    st.sidebar.title(f"🏪 {SHOP_NAME}")
    page = st.sidebar.radio("Go to", ["Billing", "Products", "Low stock", "Daily report", "Search"])
    low = query_df("SELECT COUNT(*) AS n FROM products WHERE stock <= 10")["n"][0]
    if low:
        st.sidebar.warning(f"{low} product(s) low on stock")

    {"Billing": page_billing, "Products": page_products, "Low stock": page_low_stock,
     "Daily report": page_report, "Search": page_search}[page]()


main()
