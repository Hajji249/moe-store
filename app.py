from flask import Flask, render_template, jsonify
import sqlite3
import os

app = Flask(__name__)
DB_PATH = "moe_store.db"

def init_db():
    if os.path.exists(DB_PATH):
        return
    conn = sqlite3.connect(DB_PATH)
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

@app.route("/")
def home():
    init_db()
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    products = conn.execute("SELECT * FROM products").fetchall()
    conn.close()
    return render_template("index.html", products=products)

@app.route("/api/products")
def api_products():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    products = [dict(row) for row in conn.execute("SELECT * FROM products").fetchall()]
    conn.close()
    return jsonify(products)

if __name__ == "__main__":
    init_db()
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=False)
