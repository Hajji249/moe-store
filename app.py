from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, Response
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
import sqlite3
import os
import re
import time
import urllib.request
import urllib.parse
import json
from functools import wraps

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY", "moe-store-secret-key-2026-change-me")
ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "admin2026")
TELEGRAM_BOT_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
DB_PATH = "moe_store.db"

# إعدادات حماية تسجيل الدخول
MAX_LOGIN_ATTEMPTS = 5
LOCK_SECONDS = 10 * 60  # 10 دقائق

UPLOAD_FOLDER = os.path.join("static", "receipts")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
os.makedirs(UPLOAD_FOLDER, exist_ok=True)
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 5 * 1024 * 1024

LOGO_FOLDER = os.path.join("static", "logos")
ALLOWED_LOGO_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "svg"}
os.makedirs(LOGO_FOLDER, exist_ok=True)
app.config["LOGO_FOLDER"] = LOGO_FOLDER


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def allowed_logo(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_LOGO_EXTENSIONS


def parse_price(price_text):
    """استخراج القيمة الرقمية الصحيحة من نص السعر مثل '1,200 SDG' -> 1200"""
    digits = re.sub(r"[^\d]", "", str(price_text or ""))
    return int(digits) if digits else 0


def send_telegram_alert(message):
    """إرسال إشعار فوري إلى تليجرام بدون التأثير على عمل المتجر في حال تعذر الاتصال"""
    if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
        return
    try:
        url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
        payload = {
            "chat_id": TELEGRAM_CHAT_ID,
            "text": message,
            "parse_mode": "HTML",
        }
        data = urllib.parse.urlencode(payload).encode("utf-8")
        req = urllib.request.Request(url, data=data, method="POST")
        with urllib.request.urlopen(req, timeout=5):
            pass
    except Exception:
        pass


def get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def get_setting(key, default=""):
    conn = get_db()
    row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    conn.close()
    return row["value"] if row else default


def init_db():
    conn = get_db()
    c = conn.cursor()

    c.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    """)
    default_settings = [
        ("airtime_active", "1"),
        ("airtime_min", "5000"),
        ("airtime_max", "100000"),
        ("airtime_logo", ""),
        ("airtime_zain", "1"),
        ("airtime_sudani", "1"),
        ("airtime_mtn", "1"),
    ]
    c.executemany(
        "INSERT OR IGNORE INTO settings (key, value) VALUES (?, ?)",
        default_settings,
    )

    c.execute("""
        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            icon TEXT DEFAULT '📁',
            is_active INTEGER DEFAULT 1
        )
    """)

    cat_cols = [row["name"] for row in c.execute("PRAGMA table_info(categories)").fetchall()]
    if "is_active" not in cat_cols:
        c.execute("ALTER TABLE categories ADD COLUMN is_active INTEGER DEFAULT 1")

    c.execute("""
        CREATE TABLE IF NOT EXISTS services (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            icon TEXT DEFAULT '🎮',
            badge TEXT,
            logo TEXT,
            is_active INTEGER DEFAULT 1,
            FOREIGN KEY (category_id) REFERENCES categories (id)
        )
    """)

    srv_cols = [row["name"] for row in c.execute("PRAGMA table_info(services)").fetchall()]
    if "logo" not in srv_cols:
        c.execute("ALTER TABLE services ADD COLUMN logo TEXT")
    if "is_active" not in srv_cols:
        c.execute("ALTER TABLE services ADD COLUMN is_active INTEGER DEFAULT 1")

    c.execute("""
        CREATE TABLE IF NOT EXISTS packages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            service_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            price TEXT NOT NULL,
            badge TEXT,
            FOREIGN KEY (service_id) REFERENCES services (id)
        )
    """)

    c.execute("""
        CREATE TABLE IF NOT EXISTS payment_methods (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            account_name TEXT NOT NULL,
            account_number TEXT NOT NULL,
            instructions TEXT,
            min_amount INTEGER DEFAULT 500,
            is_active INTEGER DEFAULT 1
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

    c.execute("""
        CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            service_name TEXT NOT NULL,
            package_name TEXT NOT NULL,
            price_amount INTEGER NOT NULL,
            target_info TEXT NOT NULL,
            status TEXT DEFAULT 'قيد التنفيذ',
            admin_note TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    """)

    if c.execute("SELECT COUNT(*) FROM payment_methods").fetchone()[0] == 0:
        default_methods = [
            ("بنكك (Bankak)", "محمد الحاج بدوي", "0000000", "قم بالتحويل ثم ارفع صورة الإشعار وأدخل رقم العملية.", 500, 1),
            ("فوري (Fawry)", "محمد الحاج بدوي", "0000000", "أرسل المبلغ عبر فوري ثم أرفق الإشعار.", 500, 1),
            ("أوكاش (O-Cash)", "محمد الحاج بدوي", "0000000", "أرسل المبلغ عبر أوكاش وأرفق إثبات الدفع.", 500, 1),
            ("USDT (TRC20 / Binance)", "Moe Store Wallet", "TXXXXXXXXXXXXXXXXXXXX", "تأكد من اختيار الشبكة الصحيحة قبل التحويل.", 1000, 1),
        ]
        c.executemany(
            "INSERT INTO payment_methods (name, account_name, account_number, instructions, min_amount, is_active) VALUES (?, ?, ?, ?, ?, ?)",
            default_methods,
        )

    if c.execute("SELECT COUNT(*) FROM categories").fetchone()[0] == 0:
        c.execute("INSERT INTO categories (name, icon, is_active) VALUES ('شحن الألعاب', '🎮', 1)")
        cat_games = c.lastrowid
        c.execute("INSERT INTO categories (name, icon, is_active) VALUES ('الاشتراكات الرقمية', '🤖', 1)")
        cat_subs = c.lastrowid
        c.execute("INSERT INTO categories (name, icon, is_active) VALUES ('البطاقات الرقمية', '💳', 1)")
        cat_cards = c.lastrowid

        c.execute("INSERT INTO services (category_id, name, icon, badge, is_active) VALUES (?, 'ببجي موبايل', '🔥', 'الأكثر طلباً', 1)", (cat_games,))
        srv_pubg = c.lastrowid
        c.execute("INSERT INTO services (category_id, name, icon, badge, is_active) VALUES (?, 'فري فاير', '💎', 'شحن فوري', 1)", (cat_games,))
        srv_ff = c.lastrowid
        c.execute("INSERT INTO services (category_id, name, icon, badge, is_active) VALUES (?, 'تيك توك كوينز', '🎵', 'فوري', 1)", (cat_games,))
        srv_tt = c.lastrowid

        c.execute("INSERT INTO services (category_id, name, icon, badge, is_active) VALUES (?, 'ChatGPT Plus', '🤖', 'ضمان كامل', 1)", (cat_subs,))
        srv_gpt = c.lastrowid
        c.execute("INSERT INTO services (category_id, name, icon, badge, is_active) VALUES (?, 'Gemini Pro / AI Plus', '✨', 'جديد', 1)", (cat_subs,))
        srv_gem = c.lastrowid

        c.execute("INSERT INTO services (category_id, name, icon, badge, is_active) VALUES (?, 'بطاقات جوجل بلاي', '🎁', 'فوري', 1)", (cat_cards,))
        srv_gp = c.lastrowid

        sample_packages = [
            (srv_pubg, "60 شدة (UC)", "1,200 SDG", "فوري"),
            (srv_pubg, "325 شدة (UC)", "6,000 SDG", "الأكثر طلباً"),
            (srv_pubg, "660 شدة (UC)", "12,000 SDG", "عرض مميز"),
            (srv_pubg, "1,800 شدة (UC)", "31,000 SDG", "توفير"),
            (srv_ff, "100 جوهرة", "1,100 SDG", "فوري"),
            (srv_ff, "310 جوهرة", "3,200 SDG", "فوري"),
            (srv_ff, "520 جوهرة", "5,400 SDG", "الأكثر طلباً"),
            (srv_tt, "70 عملة", "1,500 SDG", "فوري"),
            (srv_tt, "350 عملة", "7,200 SDG", "فوري"),
            (srv_gpt, "اشتراك شهر واحد (حساب مشترك)", "15,000 SDG", "ضمان"),
            (srv_gpt, "اشتراك شهر واحد (حساب خاص)", "25,000 SDG", "الأكثر طلباً"),
            (srv_gem, "اشتراك شهر واحد", "22,000 SDG", "جديد"),
            (srv_gp, "بطاقة 5$", "12,000 SDG", "فوري"),
            (srv_gp, "بطاقة 10$", "24,000 SDG", "فوري"),
        ]
        c.executemany(
            "INSERT INTO packages (service_id, name, price, badge) VALUES (?, ?, ?, ?)",
            sample_packages,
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


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get("is_admin"):
            return redirect(url_for("admin_login"))
        return f(*args, **kwargs)
    return decorated


def get_current_user():
    if "user_id" not in session:
        return None
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    conn.close()
    return user


# ========================
# صفحات المتجر للعملاء
# ========================
@app.route("/")
def home():
    init_db()
    conn = get_db()
    categories = conn.execute("SELECT * FROM categories WHERE is_active = 1").fetchall()
    services = conn.execute("""
        SELECT s.*, c.name AS category_name
        FROM services s
        JOIN categories c ON s.category_id = c.id
        WHERE s.is_active = 1 AND c.is_active = 1
        ORDER BY s.id ASC
    """).fetchall()
    conn.close()
    airtime_active = get_setting("airtime_active", "1") == "1"
    airtime_logo = get_setting("airtime_logo", "")
    return render_template(
        "index.html",
        categories=categories,
        services=services,
        user=get_current_user(),
        airtime_active=airtime_active,
        airtime_logo=airtime_logo,
    )


@app.route("/category/<int:cat_id>")
def category_view(cat_id):
    init_db()
    conn = get_db()
    category = conn.execute("SELECT * FROM categories WHERE id = ? AND is_active = 1", (cat_id,)).fetchone()
    if not category:
        conn.close()
        return redirect(url_for("home"))
    services = conn.execute("SELECT * FROM services WHERE category_id = ? AND is_active = 1", (cat_id,)).fetchall()
    conn.close()
    return render_template("category.html", category=category, services=services, user=get_current_user())


@app.route("/service/<int:srv_id>")
def service_view(srv_id):
    init_db()
    conn = get_db()
    service = conn.execute("""
        SELECT s.*, c.name AS category_name
        FROM services s
        JOIN categories c ON s.category_id = c.id
        WHERE s.id = ?
    """, (srv_id,)).fetchone()
    if not service:
        conn.close()
        return redirect(url_for("home"))
    packages = conn.execute("SELECT * FROM packages WHERE service_id = ?", (srv_id,)).fetchall()
    conn.close()
    return render_template("service.html", service=service, packages=packages, user=get_current_user())


# ========================
# شحن الرصيد المفتوح (زين - سوداني - MTN)
# ========================
@app.route("/airtime", methods=["GET", "POST"])
@login_required
def airtime():
    init_db()
    if get_setting("airtime_active", "1") != "1":
        flash("خدمة شحن الرصيد متوقفة مؤقتاً للصيانة", "error")
        return redirect(url_for("home"))

    min_amount = int(get_setting("airtime_min", "5000"))
    max_amount = int(get_setting("airtime_max", "100000"))
    enabled_networks = []
    if get_setting("airtime_zain", "1") == "1":
        enabled_networks.append("زين")
    if get_setting("airtime_sudani", "1") == "1":
        enabled_networks.append("سوداني")
    if get_setting("airtime_mtn", "1") == "1":
        enabled_networks.append("MTN")

    if not enabled_networks:
        flash("جميع شبكات الرصيد متوقفة مؤقتاً", "error")
        return redirect(url_for("home"))

    if request.method == "POST":
        network = request.form.get("network", "").strip()
        phone_target = request.form.get("phone_target", "").strip()
        try:
            amount = int(request.form.get("amount", "0"))
        except ValueError:
            amount = 0

        if network not in enabled_networks:
            flash("الشبكة المختارة غير متاحة حالياً", "error")
            return render_template("airtime.html", user=get_current_user(), min_amount=min_amount, max_amount=max_amount, enabled_networks=enabled_networks)

        if len(phone_target) < 9:
            flash("يرجى إدخال رقم هاتف صحيح", "error")
            return render_template("airtime.html", user=get_current_user(), min_amount=min_amount, max_amount=max_amount, enabled_networks=enabled_networks)

        if amount < min_amount or amount > max_amount:
            flash(f"المبلغ يجب أن يكون بين {min_amount:,} و {max_amount:,} SDG", "error")
            return render_template("airtime.html", user=get_current_user(), min_amount=min_amount, max_amount=max_amount, enabled_networks=enabled_networks)

        conn = get_db()
        user = conn.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()

        cur = conn.execute(
            "UPDATE users SET wallet_balance = wallet_balance - ? WHERE id = ? AND wallet_balance >= ?",
            (amount, user["id"], amount),
        )
        if cur.rowcount == 0:
            conn.close()
            flash(f"رصيدك غير كافٍ! المطلوب {amount:,} SDG ورصيدك الحالي {user['wallet_balance']:,} SDG.", "error")
            return redirect(url_for("wallet"))

        service_name = f"رصيد {network}"
        package_name = f"شحن رصيد حر ({amount:,} SDG)"
        cur = conn.execute(
            "INSERT INTO orders (user_id, service_name, package_name, price_amount, target_info, status) VALUES (?, ?, ?, ?, ?, 'قيد التنفيذ')",
            (user["id"], service_name, package_name, amount, phone_target),
        )
        order_id = cur.lastrowid
        conn.execute(
            "INSERT INTO wallet_transactions (user_id, tx_type, amount, note, status) VALUES (?, 'purchase', ?, ?, 'مكتمل')",
            (user["id"], -amount, f"طلب رصيد #{order_id}: {network} - {phone_target}"),
        )
        conn.commit()
        conn.close()

        send_telegram_alert(
            f"📱 <b>طلب شحن رصيد #{order_id}</b>\n"
            f"العميل: {user['full_name']} ({user['phone']})\n"
            f"الشبكة: <b>{network}</b>\n"
            f"الرقم: <code>{phone_target}</code>\n"
            f"المبلغ: {amount:,} SDG"
        )

        flash(f"تم تأكيد طلب شحن {amount:,} SDG لشبكة {network} بنجاح!", "success")
        return redirect(url_for("my_orders"))

    return render_template("airtime.html", user=get_current_user(), min_amount=min_amount, max_amount=max_amount, enabled_networks=enabled_networks)


# ========================
# الطلبات المباشرة (خصم من المحفظة)
# ========================
@app.route("/order/create/<int:pkg_id>", methods=["POST"])
@login_required
def create_order(pkg_id):
    init_db()
    target_info = request.form.get("target_info", "").strip()
    if not target_info:
        flash("يرجى إدخال معرف اللاعب (ID) أو الحساب المطلوب للشحن", "error")
        return redirect(request.referrer or url_for("home"))

    conn = get_db()
    pkg = conn.execute("""
        SELECT p.*, s.name AS service_name
        FROM packages p
        JOIN services s ON p.service_id = s.id
        WHERE p.id = ?
    """, (pkg_id,)).fetchone()

    if not pkg:
        conn.close()
        flash("الباقة غير موجودة", "error")
        return redirect(url_for("home"))

    user = conn.execute("SELECT * FROM users WHERE id = ?", (session["user_id"],)).fetchone()
    amount = parse_price(pkg["price"])

    if amount <= 0:
        conn.close()
        flash("سعر هذه الباقة غير محدد رقمياً، يرجى مراجعة الإدارة", "error")
        return redirect(url_for("service_view", srv_id=pkg["service_id"]))

    cur = conn.execute(
        "UPDATE users SET wallet_balance = wallet_balance - ? WHERE id = ? AND wallet_balance >= ?",
        (amount, user["id"], amount),
    )
    if cur.rowcount == 0:
        conn.close()
        flash(f"رصيدك غير كافٍ! المطلوب {amount:,} SDG ورصيدك الحالي {user['wallet_balance']:,} SDG. قم بشحن محفظتك أولاً.", "error")
        return redirect(url_for("wallet"))

    cur = conn.execute(
        "INSERT INTO orders (user_id, service_name, package_name, price_amount, target_info, status) VALUES (?, ?, ?, ?, ?, 'قيد التنفيذ')",
        (user["id"], pkg["service_name"], pkg["name"], amount, target_info),
    )
    order_id = cur.lastrowid
    conn.execute(
        "INSERT INTO wallet_transactions (user_id, tx_type, amount, note, status) VALUES (?, 'purchase', ?, ?, 'مكتمل')",
        (user["id"], -amount, f"شراء طلب #{order_id}: {pkg['service_name']} - {pkg['name']}"),
    )
    conn.commit()
    conn.close()

    send_telegram_alert(
        f"🛒 <b>طلب جديد #{order_id}</b>\n"
        f"العميل: {user['full_name']} ({user['phone']})\n"
        f"الخدمة: {pkg['service_name']}\n"
        f"الباقة: {pkg['name']}\n"
        f"المبلغ: {amount:,} SDG\n"
        f"المعرف/الحساب: <code>{target_info}</code>"
    )

    flash(f"تم تأكيد الطلب #{order_id} وخصم {amount:,} SDG من محفظتك بنجاح!", "success")
    return redirect(url_for("my_orders"))


@app.route("/orders")
@login_required
def my_orders():
    init_db()
    conn = get_db()
    orders = conn.execute(
        "SELECT * FROM orders WHERE user_id = ? ORDER BY id DESC LIMIT 50",
        (session["user_id"],),
    ).fetchall()
    conn.close()
    return render_template("orders.html", orders=orders, user=get_current_user())


# ========================
# الحسابات والمحفظة
# ========================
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
    now = time.time()
    lock_until = session.get("login_lock_until", 0)

    if now < lock_until:
        wait_minutes = max(1, int((lock_until - now + 59) // 60))
        return render_template("auth.html", mode="login", locked=True, wait_minutes=wait_minutes)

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
            session.pop("login_attempts", None)
            session.pop("login_lock_until", None)
            session["user_id"] = user["id"]
            flash("مرحباً بعودتك!", "success")
            return redirect(url_for("account"))

        attempts = session.get("login_attempts", 0) + 1
        session["login_attempts"] = attempts

        if attempts >= MAX_LOGIN_ATTEMPTS:
            session["login_lock_until"] = now + LOCK_SECONDS
            session["login_attempts"] = 0
            flash("تم إيقاف محاولات الدخول مؤقتاً لمدة 10 دقائق بسبب تكرار المحاولات الخاطئة.", "error")
            return render_template("auth.html", mode="login", locked=True, wait_minutes=10)

        remaining = MAX_LOGIN_ATTEMPTS - attempts
        flash(f"البريد الإلكتروني/رقم الهاتف أو كلمة المرور غير صحيحة. المتبقي لديك {remaining} محاولات.", "error")

    return render_template("auth.html", mode="login", locked=False, wait_minutes=0)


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


@app.route("/account/password", methods=["POST"])
@login_required
def change_password():
    current_pw = request.form.get("current_password", "")
    new_pw = request.form.get("new_password", "").strip()
    confirm_pw = request.form.get("confirm_password", "").strip()

    user = get_current_user()
    if not check_password_hash(user["password_hash"], current_pw):
        flash("كلمة المرور الحالية غير صحيحة", "error")
        return redirect(url_for("account"))

    if len(new_pw) < 4:
        flash("كلمة المرور الجديدة يجب أن تكون 4 أحرف على الأقل", "error")
        return redirect(url_for("account"))

    if new_pw != confirm_pw:
        flash("كلمة المرور الجديدة وتأكيدها غير متطابقتين", "error")
        return redirect(url_for("account"))

    conn = get_db()
    conn.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?",
        (generate_password_hash(new_pw), user["id"]),
    )
    conn.commit()
    conn.close()
    flash("تم تغيير كلمة المرور بنجاح!", "success")
    return redirect(url_for("account"))


@app.route("/wallet", methods=["GET", "POST"])
@login_required
def wallet():
    init_db()
    user = get_current_user()
    conn = get_db()
    payment_methods = conn.execute("SELECT * FROM payment_methods WHERE is_active = 1 ORDER BY id ASC").fetchall()

    if request.method == "POST":
        try:
            amount = int(request.form.get("amount", "0"))
        except ValueError:
            amount = 0
        method_id = request.form.get("method_id")
        ref = request.form.get("ref", "").strip()

        method_row = conn.execute("SELECT * FROM payment_methods WHERE id = ?", (method_id,)).fetchone()
        method_name = method_row["name"] if method_row else request.form.get("method", "دفع يدوي").strip()
        min_required = method_row["min_amount"] if method_row else 500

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
                    "SELECT * FROM wallet_transactions WHERE user_id = ? ORDER BY id DESC LIMIT 30",
                    (user["id"],),
                ).fetchall()
                conn.close()
                return render_template("wallet.html", user=user, transactions=transactions, payment_methods=payment_methods)

        if amount < min_required:
            flash(f"الحد الأدنى للإيداع عبر {method_name} هو {min_required:,} SDG", "error")
        else:
            note = f"إيداع عبر {method_name}" + (f" • مرجع: {ref}" if ref else "")
            conn.execute(
                "INSERT INTO wallet_transactions (user_id, tx_type, amount, note, receipt, status) VALUES (?, 'deposit', ?, ?, ?, 'قيد المراجعة')",
                (user["id"], amount, note, receipt_filename),
            )
            conn.commit()
            send_telegram_alert(
                f"💳 <b>طلب إيداع جديد</b>\n"
                f"العميل: {user['full_name']} ({user['phone']})\n"
                f"الطريقة: {method_name}\n"
                f"المبلغ: {amount:,} SDG\n"
                + (f"المرجع: <code>{ref}</code>\n" if ref else "")
                + "📎 مرفق صورة إشعار في لوحة التحكم."
            )
            flash("تم إرسال طلب الإيداع بنجاح! سيتم مراجعته وإضافة الرصيد لمحفظتك قريباً.", "success")
            return redirect(url_for("wallet"))

    transactions = conn.execute(
        "SELECT * FROM wallet_transactions WHERE user_id = ? ORDER BY id DESC LIMIT 30",
        (user["id"],),
    ).fetchall()
    conn.close()
    return render_template("wallet.html", user=user, transactions=transactions, payment_methods=payment_methods)


# ========================
# لوحة تحكم الأدمن (ADMIN)
# ========================
@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        if username == ADMIN_USERNAME and password == ADMIN_PASSWORD:
            session["is_admin"] = True
            return redirect(url_for("admin_dashboard"))
        flash("اسم المستخدم أو كلمة المرور غير صحيحة", "error")
    return render_template("admin_login.html")


@app.route("/admin/logout")
def admin_logout():
    session.pop("is_admin", None)
    return redirect(url_for("home"))


@app.route("/admin")
@admin_required
def admin_dashboard():
    init_db()
    conn = get_db()
    transactions = conn.execute("""
        SELECT t.*, u.full_name, u.phone
        FROM wallet_transactions t
        JOIN users u ON t.user_id = u.id
        WHERE t.tx_type = 'deposit'
        ORDER BY t.id DESC LIMIT 50
    """).fetchall()
    orders = conn.execute("""
        SELECT o.*, u.full_name, u.phone
        FROM orders o
        JOIN users u ON o.user_id = u.id
        ORDER BY o.id DESC LIMIT 50
    """).fetchall()
    categories = conn.execute("SELECT * FROM categories ORDER BY id DESC").fetchall()
    services = conn.execute("""
        SELECT s.*, c.name AS category_name
        FROM services s
        JOIN categories c ON s.category_id = c.id
        ORDER BY s.id DESC
    """).fetchall()
    packages = conn.execute("""
        SELECT p.*, s.name AS service_name
        FROM packages p
        JOIN services s ON p.service_id = s.id
        ORDER BY p.id DESC
    """).fetchall()
    users = conn.execute("SELECT id, full_name, phone, email, wallet_balance FROM users ORDER BY id DESC").fetchall()
    payment_methods = conn.execute("SELECT * FROM payment_methods ORDER BY id ASC").fetchall()
    conn.close()
    airtime_settings = {
        "active": get_setting("airtime_active", "1") == "1",
        "min": get_setting("airtime_min", "5000"),
        "max": get_setting("airtime_max", "100000"),
        "logo": get_setting("airtime_logo", ""),
        "zain": get_setting("airtime_zain", "1") == "1",
        "sudani": get_setting("airtime_sudani", "1") == "1",
        "mtn": get_setting("airtime_mtn", "1") == "1",
    }
    active_tab = request.args.get("tab", "product_orders")
    return render_template(
        "admin.html",
        transactions=transactions,
        orders=orders,
        categories=categories,
        services=services,
        packages=packages,
        users=users,
        payment_methods=payment_methods,
        airtime_settings=airtime_settings,
        active_tab=active_tab,
    )


@app.route("/admin/airtime/settings", methods=["POST"])
@admin_required
def admin_airtime_settings():
    active = "1" if request.form.get("airtime_active") == "1" else "0"
    min_val = request.form.get("airtime_min", "5000").strip()
    max_val = request.form.get("airtime_max", "100000").strip()
    zain = "1" if request.form.get("airtime_zain") == "1" else "0"
    sudani = "1" if request.form.get("airtime_sudani") == "1" else "0"
    mtn = "1" if request.form.get("airtime_mtn") == "1" else "0"

    if not min_val.isdigit():
        min_val = "5000"
    if not max_val.isdigit():
        max_val = "100000"

    updates = [
        ("airtime_active", active),
        ("airtime_min", min_val),
        ("airtime_max", max_val),
        ("airtime_zain", zain),
        ("airtime_sudani", sudani),
        ("airtime_mtn", mtn),
    ]

    file = request.files.get("airtime_logo")
    if file and file.filename != "" and allowed_logo(file.filename):
        safe_name = secure_filename(file.filename)
        logo_filename = f"airtime_{int(time.time())}_{safe_name}"
        file.save(os.path.join(app.config["LOGO_FOLDER"], logo_filename))
        updates.append(("airtime_logo", logo_filename))

    conn = get_db()
    conn.executemany("INSERT OR REPLACE INTO settings (key, value) VALUES (?, ?)", updates)
    conn.commit()
    conn.close()
    flash("تم تحديث إعدادات رصيد كل الشبكات بنجاح", "success")
    return redirect(url_for("admin_dashboard", tab="services"))


@app.route("/admin/order/<int:order_id>/<action>", methods=["POST"])
@admin_required
def admin_order_action(order_id, action):
    conn = get_db()
    order = conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone()
    if order and order["status"] == "قيد التنفيذ":
        if action == "complete":
            conn.execute("UPDATE orders SET status = 'مكتمل' WHERE id = ?", (order_id,))
            flash(f"تم إكمال الطلب #{order_id} بنجاح", "success")
        elif action == "refund":
            conn.execute("UPDATE orders SET status = 'مرفوض (مُسترد)' WHERE id = ?", (order_id,))
            conn.execute("UPDATE users SET wallet_balance = wallet_balance + ? WHERE id = ?", (order["price_amount"], order["user_id"]))
            conn.execute(
                "INSERT INTO wallet_transactions (user_id, tx_type, amount, note, status) VALUES (?, 'refund', ?, ?, 'مقبول')",
                (order["user_id"], order["price_amount"], f"استرداد قيمة الطلب #{order_id}"),
            )
            flash(f"تم رفض الطلب #{order_id} وإرجاع {order['price_amount']:,} SDG لمحفظة العميل", "error")
        conn.commit()
    conn.close()
    return redirect(url_for("admin_dashboard", tab="product_orders"))


@app.route("/admin/tx/<int:tx_id>/<action>", methods=["POST"])
@admin_required
def admin_tx_action(tx_id, action):
    conn = get_db()
    tx = conn.execute("SELECT * FROM wallet_transactions WHERE id = ?", (tx_id,)).fetchone()
    if tx and tx["status"] == "قيد المراجعة":
        if action == "approve":
            conn.execute("UPDATE users SET wallet_balance = wallet_balance + ? WHERE id = ?", (tx["amount"], tx["user_id"]))
            conn.execute("UPDATE wallet_transactions SET status = 'مقبول' WHERE id = ?", (tx_id,))
            flash(f"تم قبول الإيداع وإضافة {tx['amount']:,} SDG لمحفظة العميل", "success")
        elif action == "reject":
            conn.execute("UPDATE wallet_transactions SET status = 'مرفوض' WHERE id = ?", (tx_id,))
            flash("تم رفض طلب الإيداع", "error")
        conn.commit()
    conn.close()
    return redirect(url_for("admin_dashboard", tab="orders"))


# --- طرق الدفع اليدوية ---
@app.route("/admin/payment/add", methods=["POST"])
@admin_required
def admin_add_payment():
    name = request.form.get("name", "").strip()
    account_name = request.form.get("account_name", "").strip()
    account_number = request.form.get("account_number", "").strip()
    instructions = request.form.get("instructions", "").strip()
    try:
        min_amount = int(request.form.get("min_amount", "500"))
    except ValueError:
        min_amount = 500
    if name and account_name and account_number:
        conn = get_db()
        conn.execute(
            "INSERT INTO payment_methods (name, account_name, account_number, instructions, min_amount, is_active) VALUES (?, ?, ?, ?, ?, 1)",
            (name, account_name, account_number, instructions, min_amount),
        )
        conn.commit()
        conn.close()
        flash("تمت إضافة طريقة الدفع بنجاح", "success")
    return redirect(url_for("admin_dashboard", tab="payments"))


@app.route("/admin/payment/edit/<int:mid>", methods=["POST"])
@admin_required
def admin_edit_payment(mid):
    name = request.form.get("name", "").strip()
    account_name = request.form.get("account_name", "").strip()
    account_number = request.form.get("account_number", "").strip()
    instructions = request.form.get("instructions", "").strip()
    is_active = 1 if request.form.get("is_active") == "1" else 0
    try:
        min_amount = int(request.form.get("min_amount", "500"))
    except ValueError:
        min_amount = 500
    if name and account_name and account_number:
        conn = get_db()
        conn.execute(
            "UPDATE payment_methods SET name = ?, account_name = ?, account_number = ?, instructions = ?, min_amount = ?, is_active = ? WHERE id = ?",
            (name, account_name, account_number, instructions, min_amount, is_active, mid),
        )
        conn.commit()
        conn.close()
        flash("تم تحديث طريقة الدفع بنجاح", "success")
    return redirect(url_for("admin_dashboard", tab="payments"))


@app.route("/admin/payment/toggle/<int:mid>", methods=["POST"])
@admin_required
def admin_toggle_payment(mid):
    conn = get_db()
    method = conn.execute("SELECT is_active FROM payment_methods WHERE id = ?", (mid,)).fetchone()
    if method:
        new_status = 0 if method["is_active"] else 1
        conn.execute("UPDATE payment_methods SET is_active = ? WHERE id = ?", (new_status, mid))
        conn.commit()
        flash("تم تفعيل وإظهار طريقة الدفع للعملاء" if new_status else "تم تعطيل وإخفاء طريقة الدفع مؤقتاً", "success")
    conn.close()
    return redirect(url_for("admin_dashboard", tab="payments"))


@app.route("/admin/payment/delete/<int:mid>", methods=["POST"])
@admin_required
def admin_delete_payment(mid):
    conn = get_db()
    conn.execute("DELETE FROM payment_methods WHERE id = ?", (mid,))
    conn.commit()
    conn.close()
    flash("تم حذف طريقة الدفع", "success")
    return redirect(url_for("admin_dashboard", tab="payments"))


# --- الأقسام ---
@app.route("/admin/category/add", methods=["POST"])
@admin_required
def admin_add_category():
    name = request.form.get("name", "").strip()
    icon = request.form.get("icon", "📁").strip() or "📁"
    if name:
        conn = get_db()
        conn.execute("INSERT INTO categories (name, icon, is_active) VALUES (?, ?, 1)", (name, icon))
        conn.commit()
        conn.close()
        flash("تمت إضافة القسم الرئيسي بنجاح", "success")
    return redirect(url_for("admin_dashboard", tab="categories"))


@app.route("/admin/category/edit/<int:cid>", methods=["POST"])
@admin_required
def admin_edit_category(cid):
    name = request.form.get("name", "").strip()
    icon = request.form.get("icon", "📁").strip() or "📁"
    if name:
        conn = get_db()
        conn.execute("UPDATE categories SET name = ?, icon = ? WHERE id = ?", (name, icon, cid))
        conn.commit()
        conn.close()
        flash("تم تحديث بيانات القسم بنجاح", "success")
    return redirect(url_for("admin_dashboard", tab="categories"))


@app.route("/admin/category/toggle/<int:cid>", methods=["POST"])
@admin_required
def admin_toggle_category(cid):
    conn = get_db()
    cat = conn.execute("SELECT is_active FROM categories WHERE id = ?", (cid,)).fetchone()
    if cat:
        new_status = 0 if cat["is_active"] else 1
        conn.execute("UPDATE categories SET is_active = ? WHERE id = ?", (new_status, cid))
        conn.commit()
        flash("تم إظهار القسم للعملاء" if new_status else "تم إخفاء القسم مؤقتاً عن العملاء", "success")
    conn.close()
    return redirect(url_for("admin_dashboard", tab="categories"))


@app.route("/admin/category/delete/<int:cid>", methods=["POST"])
@admin_required
def admin_delete_category(cid):
    conn = get_db()
    srv_ids = [r["id"] for r in conn.execute("SELECT id FROM services WHERE category_id = ?", (cid,)).fetchall()]
    for sid in srv_ids:
        conn.execute("DELETE FROM packages WHERE service_id = ?", (sid,))
    conn.execute("DELETE FROM services WHERE category_id = ?", (cid,))
    conn.execute("DELETE FROM categories WHERE id = ?", (cid,))
    conn.commit()
    conn.close()
    flash("تم حذف القسم وجميع محتوياته", "success")
    return redirect(url_for("admin_dashboard", tab="categories"))


# --- الألعاب والخدمات ---
@app.route("/admin/service/add", methods=["POST"])
@admin_required
def admin_add_service():
    category_id = request.form.get("category_id")
    name = request.form.get("name", "").strip()
    icon = request.form.get("icon", "🎮").strip() or "🎮"
    badge = request.form.get("badge", "").strip()
    logo_filename = None
    file = request.files.get("logo")
    if file and file.filename != "" and allowed_logo(file.filename):
        safe_name = secure_filename(file.filename)
        logo_filename = f"srv_{int(time.time())}_{safe_name}"
        file.save(os.path.join(app.config["LOGO_FOLDER"], logo_filename))
    if category_id and name:
        conn = get_db()
        conn.execute(
            "INSERT INTO services (category_id, name, icon, badge, logo, is_active) VALUES (?, ?, ?, ?, ?, 1)",
            (category_id, name, icon, badge, logo_filename),
        )
        conn.commit()
        conn.close()
        flash("تمت إضافة اللعبة/الخدمة بنجاح", "success")
    return redirect(url_for("admin_dashboard", tab="services"))


@app.route("/admin/service/edit/<int:sid>", methods=["POST"])
@admin_required
def admin_edit_service(sid):
    category_id = request.form.get("category_id")
    name = request.form.get("name", "").strip()
    icon = request.form.get("icon", "🎮").strip() or "🎮"
    badge = request.form.get("badge", "").strip()
    file = request.files.get("logo")
    if category_id and name:
        conn = get_db()
        if file and file.filename != "" and allowed_logo(file.filename):
            safe_name = secure_filename(file.filename)
            logo_filename = f"srv_{sid}_{int(time.time())}_{safe_name}"
            file.save(os.path.join(app.config["LOGO_FOLDER"], logo_filename))
            conn.execute(
                "UPDATE services SET category_id = ?, name = ?, icon = ?, badge = ?, logo = ? WHERE id = ?",
                (category_id, name, icon, badge, logo_filename, sid),
            )
        else:
            conn.execute(
                "UPDATE services SET category_id = ?, name = ?, icon = ?, badge = ? WHERE id = ?",
                (category_id, name, icon, badge, sid),
            )
        conn.commit()
        conn.close()
        flash("تم تعديل ونقل الخدمة بنجاح", "success")
    return redirect(url_for("admin_dashboard", tab="services"))


@app.route("/admin/service/toggle/<int:sid>", methods=["POST"])
@admin_required
def admin_toggle_service(sid):
    conn = get_db()
    srv = conn.execute("SELECT is_active FROM services WHERE id = ?", (sid,)).fetchone()
    if srv:
        new_status = 0 if srv["is_active"] else 1
        conn.execute("UPDATE services SET is_active = ? WHERE id = ?", (new_status, sid))
        conn.commit()
        flash("تم إظهار الخدمة للعملاء" if new_status else "تم إخفاء الخدمة مؤقتاً عن العملاء", "success")
    conn.close()
    return redirect(url_for("admin_dashboard", tab="services"))


@app.route("/admin/service/delete/<int:sid>", methods=["POST"])
@admin_required
def admin_delete_service(sid):
    conn = get_db()
    conn.execute("DELETE FROM packages WHERE service_id = ?", (sid,))
    conn.execute("DELETE FROM services WHERE id = ?", (sid,))
    conn.commit()
    conn.close()
    flash("تم حذف اللعبة/الخدمة وباقاتها", "success")
    return redirect(url_for("admin_dashboard", tab="services"))


# --- الباقات وعروض الشحن ---
@app.route("/admin/package/add", methods=["POST"])
@admin_required
def admin_add_package():
    service_id = request.form.get("service_id")
    name = request.form.get("name", "").strip()
    price = request.form.get("price", "").strip()
    badge = request.form.get("badge", "").strip()
    if service_id and name and price:
        conn = get_db()
        conn.execute("INSERT INTO packages (service_id, name, price, badge) VALUES (?, ?, ?, ?)", (service_id, name, price, badge))
        conn.commit()
        conn.close()
        flash("تمت إضافة الباقة بنجاح", "success")
    return redirect(url_for("admin_dashboard", tab="packages"))


@app.route("/admin/package/edit/<int:pid>", methods=["POST"])
@admin_required
def admin_edit_package(pid):
    service_id = request.form.get("service_id")
    name = request.form.get("name", "").strip()
    price = request.form.get("price", "").strip()
    badge = request.form.get("badge", "").strip()
    if service_id and name and price:
        conn = get_db()
        conn.execute(
            "UPDATE packages SET service_id = ?, name = ?, price = ?, badge = ? WHERE id = ?",
            (service_id, name, price, badge, pid),
        )
        conn.commit()
        conn.close()
        flash("تم تعديل ونقل الباقة بنجاح", "success")
    return redirect(url_for("admin_dashboard", tab="packages"))


@app.route("/admin/package/delete/<int:pid>", methods=["POST"])
@admin_required
def admin_delete_package(pid):
    conn = get_db()
    conn.execute("DELETE FROM packages WHERE id = ?", (pid,))
    conn.commit()
    conn.close()
    flash("تم حذف الباقة", "success")
    return redirect(url_for("admin_dashboard", tab="packages"))


# --- تعديل رصيد المستخدمين يدوياً ---
@app.route("/admin/user/balance/<int:uid>", methods=["POST"])
@admin_required
def admin_user_balance(uid):
    try:
        amount = int(request.form.get("amount", "0"))
    except ValueError:
        amount = 0
    op = request.form.get("op", "add")
    if amount > 0:
        conn = get_db()
        if op == "add":
            conn.execute("UPDATE users SET wallet_balance = wallet_balance + ? WHERE id = ?", (amount, uid))
            flash(f"تمت إضافة {amount:,} SDG إلى رصيد المستخدم", "success")
        elif op == "sub":
            conn.execute("UPDATE users SET wallet_balance = MAX(0, wallet_balance - ?) WHERE id = ?", (amount, uid))
            flash(f"تم خصم {amount:,} SDG من رصيد المستخدم", "success")
        conn.commit()
        conn.close()
    return redirect(url_for("admin_dashboard", tab="users"))


# --- إعادة تعيين كلمة مرور مستخدم من لوحة التحكم ---
@app.route("/admin/user/password/<int:uid>", methods=["POST"])
@admin_required
def admin_user_password(uid):
    new_pw = request.form.get("new_password", "").strip()
    if len(new_pw) < 4:
        flash("كلمة المرور الجديدة يجب أن تكون 4 أحرف على الأقل", "error")
        return redirect(url_for("admin_dashboard", tab="users"))
    conn = get_db()
    conn.execute(
        "UPDATE users SET password_hash = ? WHERE id = ?",
        (generate_password_hash(new_pw), uid),
    )
    conn.commit()
    conn.close()
    flash("تم تحديث كلمة مرور المستخدم بنجاح", "success")
    return redirect(url_for("admin_dashboard", tab="users"))


# ========================
# ملفات محركات البحث (SEO)
# ========================
@app.route("/robots.txt")
def robots_txt():
    content = """User-agent: *
Allow: /
Disallow: /admin
Disallow: /account
Disallow: /wallet
Disallow: /orders
Sitemap: https://moestore24.com/sitemap.xml
"""
    return Response(content, mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap_xml():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
  <url><loc>https://moestore24.com/</loc><priority>1.0</priority></url>
  <url><loc>https://moestore24.com/airtime</loc><priority>0.8</priority></url>
</urlset>"""
    return Response(xml, mimetype="application/xml")


if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
