from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import sqlite3
import os
import time
from functools import wraps

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "moe-store-secret-key-2026-change-me")
DB_PATH = "moe_store.db"

UPLOAD_FOLDER = os.path.join("static", "receipts")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024  # حد أقصى 5 ميجابايت للصورة


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db()
    c = conn.cursor()

    c.execute("""
        CREATE TABLE IF NOT EXISTS products (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            price TEXT NOT NULL,
            badge TEXT,
            icon TEXT
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            phone TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE,
            password_hash TEXT NOT NULL,
            wallet_balance INTEGER DEFAULT 0,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    """)

    cols = [row["name"] for row in c.execute("PRAGMA table_info(users)").fetchall()]
    if "email" not in cols:
        c.execute("ALTER TABLE users ADD COLUMN email TEXT")

    c.execute("""
        CREATE TABLE IF NOT EXISTS wallet_transactions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            tx_type TEXT NOT NULL,
            amount INTEGER NOT NULL,
            note TEXT,
            receipt TEXT,
            status TEXT DEFAULT 'قيد المراجعة',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    """)

    tx_cols = [row["name"] for row in c.execute("PRAGMA table_info(wallet_transactions)").fetchall()]
    if "receipt" not in tx_cols:
        c.execute("ALTER TABLE wallet_transactions ADD COLUMN receipt TEXT")

    count = c.execute("SELECT COUNT(*) FROM products").fetchone()[0]
    if count == 0:
        sample_products = [
            ("شحن شدات ببجي - 60 UC", "شحن الألعاب", "1,200 SDG", "فوري", "🎮"),
            ("شحن شدات ببجي - 325 UC", "شحن الألعاب", "6,000 SDG", "الأكثر طلباً", "🔥"),
            ("جواهر فري فاير - 100 جوهرة", "شحن الألعاب", "1,100 SDG", "فوري", "💎"),
            ("عملات تيك توك - 70 عملة", "شحن الألعاب", "1,500 SDG", "فوري", "🎵"),
            ("اشتراك ChatGPT Plus (شهر)", "اشتراكات رقمية", "25,000 SDG", "ضمان كامل", "🤖"),
            ("اشتراك Gemini Pro / AI Plus", "اشتراكات رقمية", "22,000 SDG", "جديد", "✨"),
            ("بطاقة جوجل بلاي 10$", "البطاقات الرقمية", "24,000 SDG", "فوري", "🎁"),
            ("خدمات زيادة متابعين SMM", "خدمات إلكترونية", "تبدأ من 500 SDG", "سريع", "🚀"),
        ]
        c.executemany(
            "INSERT INTO products (name, category, price, badge, icon) VALUES (?, ?, ?, ?, ?)",
            sample_products,
        )

    conn.commit()
    conn.close()


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if "user_id" not in session:
            flash("يرجى تسجيل الدخول أولاً", "error")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated


def get_current_user():
    if "user_id" not in session:
        return None
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    conn.close()
    return user


@app.route("/")
def home():
    init_db()
    conn = get_db()
    products = conn.execute("SELECT * FROM products").fetchall()
    conn.close()
    return render_template("index.html", products=products, user=get_current_user())


@app.route("/register", methods=["GET", "POST"])
def register():
    init_db()
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        phone = request.form.get("phone", "").strip()
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        if not full_name or (not phone and not email) or len(password) < 4:
            flash("تأكد من إدخال الاسم ورقم الهاتف أو البريد الإلكتروني وكلمة مرور (4 أحرف على الأقل)", "error")
            return render_template("auth.html", mode="register")

        conn = get_db()
        if phone and conn.execute("SELECT id FROM users WHERE phone = ?", (phone,)).fetchone():
            conn.close()
            flash("رقم الهاتف مسجل مسبقاً، يمكنك تسجيل الدخول", "error")
            return redirect(url_for("login"))

        if email and conn.execute("SELECT id FROM users WHERE lower(email) = ?", (email,)).fetchone():
            conn.close()
            flash("البريد الإلكتروني مسجل مسبقاً، يمكنك تسجيل الدخول", "error")
            return redirect(url_for("login"))

        phone_value = phone if phone else f"email_{email}"
        email_value = email if email else None
        pw_hash = generate_password_hash(password)

        cur = conn.execute(
            "INSERT INTO users (full_name, phone, email, password_hash, wallet_balance) VALUES (?, ?, ?, ?, 0)",
            (full_name, phone_value, email_value, pw_hash),
        )
        conn.commit()
        session["user_id"] = cur.lastrowid
        conn.close()
        flash("تم إنشاء حسابك بنجاح!", "success")
        return redirect(url_for("account"))

    return render_template("auth.html", mode="register")


@app.route("/login", methods=["GET", "POST"])
def login():
    init_db()
    if request.method == "POST":
        identifier = request.form.get("identifier", "").strip()
        password = request.form.get("password", "")

        conn = get_db()
        user = conn.execute(
            "SELECT * FROM users WHERE phone = ? OR lower(email) = ?",
            (identifier, identifier.lower()),
        ).fetchone()
        conn.close()

        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            flash("مرحباً بعودتك!", "success")
            return redirect(url_for("account"))

        flash("البريد الإلكتروني/رقم الهاتف أو كلمة المرور غير صحيحة", "error")

    return render_template("auth.html", mode="login")


@app.route("/logout")
def logout():
    session.clear()
    flash("تم تسجيل الخروج بنجاح", "success")
    return redirect(url_for("home"))


@app.route("/account")
@login_required
def account():
    init_db()
    return render_template("account.html", user=get_current_user())


@app.route("/wallet", methods=["GET", "POST"])
@login_required
def wallet():
    init_db()
    user = get_current_user()
    conn = get_db()

    if request.method == "POST":
        try:
            amount = int(request.form.get("amount", "0"))
        except ValueError:
            amount = 0
        method = request.form.get("method", "بنكك / فوري").strip()
        ref = request.form.get("ref", "").strip()

        receipt_filename = None
        file = request.files.get("receipt")
        if file and file.filename != "":
            if allowed_file(file.filename):
                safe_name = secure_filename(file.filename)
                receipt_filename = f"u{user['id']}_{int(time.time())}_{safe_name}"
                file.save(os.path.join(app.config["UPLOAD_FOLDER"], receipt_filename))
            else:
                flash("صيغة الصورة غير مدعومة (يرجى رفع JPG أو PNG أو WEBP)", "error")
                transactions = conn.execute(
                    "SELECT * FROM wallet_transactions WHERE user_id = ? ORDER BY id DESC LIMIT 20",
                    (user["id"],),
                ).fetchall()
                conn.close()
                return render_template("wallet.html", user=user, transactions=transactions)

        if amount < 500:
            flash("الحد الأدنى لطلب الشحن هو 500 SDG", "error")
        else:
            note = f"طلب شحن عبر {method}" + (f" - مرجع: {ref}" if ref else "")
            conn.execute(
                "INSERT INTO wallet_transactions (user_id, tx_type, amount, note, receipt, status) VALUES (?, 'deposit', ?, ?, ?, 'قيد المراجعة')",
                (user["id"], amount, note, receipt_filename),
            )
            conn.commit()
            flash("تم إرسال طلب الشحن وإرفاق الإشعار بنجاح! سيتم مراجعته وإضافة الرصيد قريباً.", "success")

    transactions = conn.execute(
        "SELECT * FROM wallet_transactions WHERE user_id = ? ORDER BY id DESC LIMIT 20",
        (user["id"],),
    ).fetchall()
    conn.close()
    return render_template("wallet.html", user=user, transactions=transactions)


@app.route("/api/products")
def api_products():
    conn = get_db()
    products = [dict(row) for row in conn.execute("SELECT * FROM products").fetchall()]
    conn.close()
    return jsonify(products)


if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
