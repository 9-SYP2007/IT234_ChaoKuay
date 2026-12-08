import sqlite3
from datetime import date
from flask import Flask, render_template, request, redirect, url_for, flash

app = Flask(__name__)
app.secret_key = 'chaokuay_cafe_secret_key'
DB_PATH = 'database.db'

def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn

# -------------------- 1. DASHBOARD --------------------
@app.route('/')
def dashboard():
    conn = get_db()
    
    # สรุปจำนวนออเดอร์และยอดขายรวม (เฉพาะออเดอร์ที่ไม่ได้ยกเลิก)
    summary = conn.execute("""
        SELECT 
            COUNT(DISTINCT o.order_id) AS total_orders,
            COALESCE(SUM(oi.quantity * oi.unit_price), 0) AS total_revenue
        FROM orders o
        LEFT JOIN order_items oi ON o.order_id = oi.order_id
        WHERE o.status != 'Cancelled'
    """).fetchone()

    total_customers = conn.execute("SELECT COUNT(*) FROM customers").fetchone()[0]
    total_menus = conn.execute("SELECT COUNT(*) FROM menu_items WHERE is_available = 1").fetchone()[0]

    # เมนูขายดี Top 5 (INNER JOIN 3 ตาราง)
    top_menus = conn.execute("""
        SELECT m.item_name, c.category_name, 
               SUM(oi.quantity) AS total_qty, 
               SUM(oi.quantity * oi.unit_price) AS total_sales
        FROM order_items oi
        INNER JOIN menu_items m ON oi.item_id = m.item_id
        INNER JOIN categories c ON m.category_id = c.category_id
        INNER JOIN orders o ON oi.order_id = o.order_id
        WHERE o.status != 'Cancelled'
        GROUP BY m.item_id, m.item_name, c.category_name
        ORDER BY total_qty DESC
        LIMIT 5
    """).fetchall()

    # ยอดขายแยกตามหมวดหมู่
    sales_by_category = conn.execute("""
        SELECT c.category_name, 
               COALESCE(SUM(oi.quantity * oi.unit_price), 0) AS cat_sales
        FROM categories c
        LEFT JOIN menu_items m ON c.category_id = m.category_id
        LEFT JOIN order_items oi ON m.item_id = oi.item_id
        LEFT JOIN orders o ON oi.order_id = o.order_id AND o.status != 'Cancelled'
        GROUP BY c.category_id, c.category_name
        ORDER BY cat_sales DESC
    """).fetchall()

    # ออเดอร์ล่าสุด 5 รายการ
    recent_orders = conn.execute("""
        SELECT o.order_id, c.full_name, o.order_date, o.status, o.payment_method,
               COALESCE(SUM(oi.quantity * oi.unit_price), 0) AS order_total
        FROM orders o
        INNER JOIN customers c ON o.customer_id = c.customer_id
        LEFT JOIN order_items oi ON o.order_id = oi.order_id
        GROUP BY o.order_id
        ORDER BY o.order_date DESC, o.order_id DESC
        LIMIT 5
    """).fetchall()

    conn.close()
    return render_template('dashboard.html', summary=summary, total_customers=total_customers,
                           total_menus=total_menus, top_menus=top_menus,
                           sales_by_category=sales_by_category, recent_orders=recent_orders)

# -------------------- 2. ORDERS (CRUD) --------------------
@app.route('/orders', methods=['GET', 'POST'])
def orders():
    conn = get_db()
    if request.method == 'POST':
        customer_id = request.form['customer_id']
        order_date = request.form['order_date'] or str(date.today())
        payment_method = request.form['payment_method']
        item_ids = request.form.getlist('item_id[]')
        quantities = request.form.getlist('quantity[]')

        try:
            cur = conn.cursor()
            cur.execute("""
                INSERT INTO orders (customer_id, order_date, status, payment_method)
                VALUES (?, ?, 'Pending', ?)
            """, (customer_id, order_date, payment_method))
            new_order_id = cur.lastrowid

            # รวมจำนวนหากเลือกรายการเมนูซ้ำกันในบิลเดียว
            merged_items = {}
            for i_id, qty in zip(item_ids, quantities):
                if i_id and int(qty) > 0:
                    merged_items[int(i_id)] = merged_items.get(int(i_id), 0) + int(qty)

            if not merged_items:
                raise ValueError("กรุณาเลือกเมนูอย่างน้อย 1 รายการ")

            for i_id, total_qty in merged_items.items():
                menu_row = cur.execute("SELECT price FROM menu_items WHERE item_id = ?", (i_id,)).fetchone()
                cur.execute("""
                    INSERT INTO order_items (order_id, item_id, quantity, unit_price)
                    VALUES (?, ?, ?, ?)
                """, (new_order_id, i_id, total_qty, menu_row['price']))

            conn.commit()
            flash('สร้างคำสั่งซื้อเรียบร้อยแล้ว', 'success')
        except Exception as e:
            conn.rollback()
            flash(f'เกิดข้อผิดพลาด: {e}', 'error')

    # ดึงรายการออเดอร์ทั้งหมดพร้อมยอดรวม
    order_list = conn.execute("""
        SELECT o.order_id, c.full_name, c.phone, o.order_date, o.status, o.payment_method,
               COALESCE(SUM(oi.quantity * oi.unit_price), 0) AS total_amount
        FROM orders o
        INNER JOIN customers c ON o.customer_id = c.customer_id
        LEFT JOIN order_items oi ON o.order_id = oi.order_id
        GROUP BY o.order_id
        ORDER BY o.order_id DESC
    """).fetchall()

    # ดึงรายละเอียดเมนูย่อยในแต่ละออเดอร์
    items_raw = conn.execute("""
        SELECT oi.order_id, m.item_name, oi.quantity, oi.unit_price
        FROM order_items oi
        INNER JOIN menu_items m ON oi.item_id = m.item_id
    """).fetchall()
    order_details = {}
    for row in items_raw:
        order_details.setdefault(row['order_id'], []).append(row)

    customers_list = conn.execute("SELECT * FROM customers ORDER BY full_name").fetchall()
    available_menus = conn.execute("SELECT * FROM menu_items WHERE is_available = 1 ORDER BY item_name").fetchall()
    conn.close()
    return render_template('orders.html', orders=order_list, order_details=order_details,
                           customers=customers_list, menus=available_menus, today=str(date.today()))

@app.route('/orders/update/<int:order_id>', methods=['POST'])
def update_order(order_id):
    conn = get_db()
    new_status = request.form['status']
    new_payment = request.form['payment_method']
    conn.execute("UPDATE orders SET status = ?, payment_method = ? WHERE order_id = ?",
                 (new_status, new_payment, order_id))
    conn.commit()
    conn.close()
    flash(f'อัปเดตสถานะออเดอร์ #{order_id} สำเร็จ', 'success')
    return redirect(url_for('orders'))

@app.route('/orders/delete/<int:order_id>', methods=['POST'])
def delete_order(order_id):
    conn = get_db()
    # ON DELETE CASCADE จะลบรายการใน order_items ให้อัตโนมัติ
    conn.execute("DELETE FROM orders WHERE order_id = ?", (order_id,))
    conn.commit()
    conn.close()
    flash(f'ลบออเดอร์ #{order_id} เรียบร้อยแล้ว', 'success')
    return redirect(url_for('orders'))

# -------------------- 3. MENU ITEMS (CRUD) --------------------
@app.route('/menu', methods=['GET', 'POST'])
def menu():
    conn = get_db()
    if request.method == 'POST':
        try:
            conn.execute("""
                INSERT INTO menu_items (item_name, category_id, price, is_available)
                VALUES (?, ?, ?, ?)
            """, (request.form['item_name'], request.form['category_id'],
                  float(request.form['price']), int(request.form.get('is_available', 1))))
            conn.commit()
            flash('เพิ่มเมนูใหม่สำเร็จ', 'success')
        except sqlite3.IntegrityError:
            flash('ไม่สามารถเพิ่มได้: ชื่อเมนูซ้ำหรือข้อมูลไม่ถูกต้อง', 'error')

    menus = conn.execute("""
        SELECT m.*, c.category_name
        FROM menu_items m
        INNER JOIN categories c ON m.category_id = c.category_id
        ORDER BY c.category_id, m.item_id
    """).fetchall()
    categories = conn.execute("SELECT * FROM categories ORDER BY category_id").fetchall()
    conn.close()
    return render_template('menu.html', menus=menus, categories=categories)

@app.route('/menu/update/<int:item_id>', methods=['POST'])
def update_menu(item_id):
    conn = get_db()
    try:
        conn.execute("""
            UPDATE menu_items 
            SET item_name = ?, category_id = ?, price = ?, is_available = ?
            WHERE item_id = ?
        """, (request.form['item_name'], request.form['category_id'],
              float(request.form['price']), int(request.form['is_available']), item_id))
        conn.commit()
        flash('แก้ไขข้อมูลเมนูสำเร็จ', 'success')
    except sqlite3.IntegrityError:
        flash('แก้ไขไม่สำเร็จ: ชื่อเมนูซ้ำในระบบ', 'error')
    conn.close()
    return redirect(url_for('menu'))

@app.route('/menu/delete/<int:item_id>', methods=['POST'])
def delete_menu(item_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM menu_items WHERE item_id = ?", (item_id,))
        conn.commit()
        flash('ลบเมนูสำเร็จ', 'success')
    except sqlite3.IntegrityError:
        flash('ลบไม่ได้: เมนูนี้มีประวัติการสั่งซื้ออยู่ในระบบ (ติด Foreign Key)', 'error')
    conn.close()
    return redirect(url_for('menu'))

# -------------------- 4. CATEGORIES (CRUD) --------------------
@app.route('/categories', methods=['GET', 'POST'])
def categories():
    conn = get_db()
    if request.method == 'POST':
        try:
            conn.execute("INSERT INTO categories (category_name) VALUES (?)", (request.form['category_name'],))
            conn.commit()
            flash('เพิ่มหมวดหมู่สำเร็จ', 'success')
        except sqlite3.IntegrityError:
            flash('ชื่อหมวดหมู่นี้มีอยู่แล้ว', 'error')

    cats = conn.execute("""
        SELECT c.*, COUNT(m.item_id) AS item_count
        FROM categories c
        LEFT JOIN menu_items m ON c.category_id = m.category_id
        GROUP BY c.category_id
    """).fetchall()
    conn.close()
    return render_template('categories.html', categories=cats)

@app.route('/categories/update/<int:cat_id>', methods=['POST'])
def update_category(cat_id):
    conn = get_db()
    try:
        conn.execute("UPDATE categories SET category_name = ? WHERE category_id = ?",
                     (request.form['category_name'], cat_id))
        conn.commit()
        flash('แก้ไขชื่อหมวดหมู่สำเร็จ', 'success')
    except sqlite3.IntegrityError:
        flash('ชื่อหมวดหมู่ซ้ำ', 'error')
    conn.close()
    return redirect(url_for('categories'))

@app.route('/categories/delete/<int:cat_id>', methods=['POST'])
def delete_category(cat_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM categories WHERE category_id = ?", (cat_id,))
        conn.commit()
        flash('ลบหมวดหมู่สำเร็จ', 'success')
    except sqlite3.IntegrityError:
        flash('ลบไม่ได้: ยังมีรายการเมนูอยู่ในหมวดหมู่นี้ (ON DELETE RESTRICT)', 'error')
    conn.close()
    return redirect(url_for('categories'))

# -------------------- 5. CUSTOMERS (CRUD) --------------------
@app.route('/customers', methods=['GET', 'POST'])
def customers():
    conn = get_db()
    if request.method == 'POST':
        email_val = request.form['email'].strip() or None  # อนุญาตให้เป็น NULL ได้
        try:
            conn.execute("""
                INSERT INTO customers (full_name, phone, email, joined_date)
                VALUES (?, ?, ?, ?)
            """, (request.form['full_name'], request.form['phone'], email_val, str(date.today())))
            conn.commit()
            flash('เพิ่มข้อมูลลูกค้าสำเร็จ', 'success')
        except sqlite3.IntegrityError:
            flash('เพิ่มไม่สำเร็จ: เบอร์โทรศัพท์หรืออีเมลซ้ำในระบบ', 'error')

    custs = conn.execute("""
        SELECT c.*, COUNT(o.order_id) AS order_count
        FROM customers c
        LEFT JOIN orders o ON c.customer_id = o.customer_id
        GROUP BY c.customer_id
        ORDER BY c.customer_id DESC
    """).fetchall()
    conn.close()
    return render_template('customers.html', customers=custs)

@app.route('/customers/update/<int:cus_id>', methods=['POST'])
def update_customer(cus_id):
    conn = get_db()
    email_val = request.form['email'].strip() or None
    try:
        conn.execute("""
            UPDATE customers SET full_name = ?, phone = ?, email = ? WHERE customer_id = ?
        """, (request.form['full_name'], request.form['phone'], email_val, cus_id))
        conn.commit()
        flash('แก้ไขข้อมูลลูกค้าสำเร็จ', 'success')
    except sqlite3.IntegrityError:
        flash('เบอร์โทรศัพท์หรืออีเมลซ้ำในระบบ', 'error')
    conn.close()
    return redirect(url_for('customers'))

@app.route('/customers/delete/<int:cus_id>', methods=['POST'])
def delete_customer(cus_id):
    conn = get_db()
    try:
        conn.execute("DELETE FROM customers WHERE customer_id = ?", (cus_id,))
        conn.commit()
        flash('ลบข้อมูลลูกค้าสำเร็จ', 'success')
    except sqlite3.IntegrityError:
        flash('ลบไม่ได้: ลูกค้ารายนี้มีประวัติออเดอร์อยู่ในระบบ (ON DELETE RESTRICT)', 'error')
    conn.close()
    return redirect(url_for('customers'))

if __name__ == '__main__':
    app.run(debug=True)