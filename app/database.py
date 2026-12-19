import datetime
import hashlib
import json
import os
import re
import secrets
import sqlite3
import ssl
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

BASE_DIR = Path(__file__).resolve().parent.parent
DB_PATH = Path(os.environ.get("BACHATBITE_DB_PATH", str(BASE_DIR / "bachatbite.db")))


def _get_postgres_url() -> str | None:
    if os.environ.get("BACHATBITE_DB_PATH"):
        return None
    for key in ("POSTGRES_URL", "DATABASE_URL", "POSTGRES_URL_NON_POOLING"):
        val = os.environ.get(key)
        if val and val.startswith(("postgres://", "postgresql://")):
            return val
    return None


class _DictRow(dict):
    """Row supporting both dict['col'] and index row[0] access like sqlite3.Row."""

    def __init__(self, columns: list[str], values: tuple):
        norm = [
            v.isoformat(sep=" ", timespec="seconds") if isinstance(v, (datetime.datetime, datetime.date)) else v
            for v in values
        ]
        super().__init__(zip(columns, norm))
        self._values = tuple(norm)

    def __getitem__(self, key):
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


def _translate_sql_for_postgres(sql: str) -> tuple[str, bool]:
    """Translate SQLite-flavored SQL into PostgreSQL-compatible SQL."""
    s = sql.strip()
    is_insert_ignore = False
    if re.search(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", s, flags=re.IGNORECASE):
        s = re.sub(r"\bINSERT\s+OR\s+IGNORE\s+INTO\b", "INSERT INTO", s, flags=re.IGNORECASE)
        is_insert_ignore = True

    # Replace ? placeholders outside single-quoted string literals with %s
    out = []
    in_quote = False
    i = 0
    while i < len(s):
        ch = s[i]
        if ch == "'":
            out.append(ch)
            if in_quote and i + 1 < len(s) and s[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_quote = not in_quote
        elif ch == "?" and not in_quote:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    s = "".join(out)

    if is_insert_ignore and "ON CONFLICT" not in s.upper():
        s = s.rstrip(";") + " ON CONFLICT DO NOTHING"

    wants_returning = False
    if re.match(r"^\s*INSERT\s+INTO\s+(users|cafes|menu_items|recommendation_history|favorite_items|saved_cafes|contact_messages)\b", s, flags=re.IGNORECASE):
        if "RETURNING" not in s.upper() and "ON CONFLICT" not in s.upper():
            s = s.rstrip(";") + " RETURNING id"
            wants_returning = True

    return s, wants_returning


class _PgCursorWrapper:
    def __init__(self, cur, lastrowid: int | None = None, columns: list[str] | None = None, rows: list | None = None):
        self._cur = cur
        self.lastrowid = lastrowid
        self._columns = columns or []
        self._rows = rows

    def _wrap_row(self, row):
        if row is None:
            return None
        return _DictRow(self._columns, row)

    def fetchone(self):
        if self._rows is not None:
            return self._wrap_row(self._rows[0]) if self._rows else None
        row = self._cur.fetchone()
        return self._wrap_row(row)

    def fetchall(self):
        if self._rows is not None:
            return [self._wrap_row(r) for r in self._rows]
        return [self._wrap_row(r) for r in self._cur.fetchall()]


class _PgConnectionWrapper:
    def __init__(self, raw_conn):
        self._conn = raw_conn

    def execute(self, sql: str, params=None):
        pg_sql, wants_returning = _translate_sql_for_postgres(sql)
        cur = self._conn.cursor()
        cur.execute(pg_sql, tuple(params) if params is not None else ())
        lastrowid = None
        rows = None
        cols = [d[0] for d in cur.description] if cur.description else []
        if wants_returning and cols:
            fetched = cur.fetchall()
            rows = fetched
            if fetched:
                lastrowid = fetched[0][0]
        return _PgCursorWrapper(cur, lastrowid=lastrowid, columns=cols, rows=rows)

    def executemany(self, sql: str, seq_of_params):
        pg_sql, _ = _translate_sql_for_postgres(sql)
        pg_sql = re.sub(r"\s+RETURNING\s+id$", "", pg_sql, flags=re.IGNORECASE)
        cur = self._conn.cursor()
        cur.executemany(pg_sql, [tuple(p) for p in seq_of_params])
        return _PgCursorWrapper(cur)

    def executescript(self, script: str):
        cur = self._conn.cursor()
        for stmt in script.split(";"):
            clean = stmt.strip()
            if clean:
                cur.execute(clean)

    def commit(self):
        self._conn.commit()

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


def _connect_postgres(db_url: str) -> _PgConnectionWrapper:
    import pg8000.dbapi

    parsed = urlparse(db_url)
    qs = parse_qs(parsed.query)
    sslmode = (qs.get("sslmode", ["require"])[0] or "require").lower()
    ssl_ctx = None
    if sslmode != "disable":
        ssl_ctx = ssl.create_default_context()

    conn = pg8000.dbapi.connect(
        user=unquote(parsed.username or ""),
        password=unquote(parsed.password or ""),
        host=parsed.hostname or "localhost",
        port=parsed.port or 5432,
        database=(parsed.path or "/neondb").lstrip("/"),
        ssl_context=ssl_ctx,
    )
    return _PgConnectionWrapper(conn)


def get_connection():
    pg_url = _get_postgres_url()
    if pg_url:
        return _connect_postgres(pg_url)
    conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


@contextmanager
def db_session():
    conn = get_connection()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def hash_password(password: str, salt: str | None = None) -> str:
    if salt is None:
        salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 120_000)
    return f"{salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        salt, hex_digest = stored_hash.split("$", 1)
        candidate = hash_password(password, salt)
        return secrets.compare_digest(candidate, f"{salt}${hex_digest}")
    except ValueError:
        return False


def init_db() -> None:
    is_pg = _get_postgres_url() is not None
    pk_col = "SERIAL PRIMARY KEY" if is_pg else "INTEGER PRIMARY KEY AUTOINCREMENT"
    real_col = "DOUBLE PRECISION" if is_pg else "REAL"
    ts_col = "TIMESTAMP DEFAULT CURRENT_TIMESTAMP" if is_pg else "TEXT DEFAULT CURRENT_TIMESTAMP"

    with db_session() as conn:
        conn.executescript(
            f"""
            CREATE TABLE IF NOT EXISTS users (
                id {pk_col},
                full_name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                department TEXT DEFAULT 'Computer Science',
                default_budget INTEGER DEFAULT 500,
                created_at {ts_col}
            );

            CREATE TABLE IF NOT EXISTS cafes (
                id {pk_col},
                slug TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                location_hint TEXT NOT NULL,
                description TEXT NOT NULL,
                categories_json TEXT NOT NULL,
                image_url TEXT NOT NULL,
                price_range_label TEXT NOT NULL,
                open_hours TEXT NOT NULL,
                rating_demo {real_col} DEFAULT 4.5,
                is_featured INTEGER DEFAULT 0
            );

            CREATE TABLE IF NOT EXISTS menu_items (
                id {pk_col},
                cafe_id INTEGER NOT NULL,
                name TEXT NOT NULL,
                category TEXT NOT NULL,
                price_pkr INTEGER NOT NULL,
                serving_info TEXT NOT NULL,
                servings_count INTEGER NOT NULL DEFAULT 1,
                description TEXT NOT NULL,
                image_url TEXT NOT NULL,
                dietary_tags_json TEXT NOT NULL,
                taste_tags_json TEXT NOT NULL,
                spice_level INTEGER NOT NULL DEFAULT 1,
                satiety_score INTEGER NOT NULL DEFAULT 6,
                is_available INTEGER NOT NULL DEFAULT 1,
                is_demo_price INTEGER NOT NULL DEFAULT 1,
                FOREIGN KEY (cafe_id) REFERENCES cafes(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS recommendation_history (
                id {pk_col},
                user_id INTEGER,
                budget_pkr INTEGER NOT NULL,
                students_count INTEGER NOT NULL,
                category_filter TEXT,
                preferences_json TEXT,
                dietary_json TEXT,
                mood_prompt TEXT,
                total_cost_pkr INTEGER NOT NULL,
                remaining_pkr INTEGER NOT NULL,
                savings_pkr INTEGER NOT NULL,
                plan_title TEXT NOT NULL,
                items_json TEXT NOT NULL,
                summary_text TEXT NOT NULL,
                created_at {ts_col},
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS favorite_items (
                id {pk_col},
                user_id INTEGER NOT NULL,
                menu_item_id INTEGER NOT NULL,
                created_at {ts_col},
                UNIQUE(user_id, menu_item_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (menu_item_id) REFERENCES menu_items(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS saved_cafes (
                id {pk_col},
                user_id INTEGER NOT NULL,
                cafe_id INTEGER NOT NULL,
                created_at {ts_col},
                UNIQUE(user_id, cafe_id),
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (cafe_id) REFERENCES cafes(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS contact_messages (
                id {pk_col},
                name TEXT NOT NULL,
                email TEXT NOT NULL,
                topic TEXT NOT NULL,
                message TEXT NOT NULL,
                created_at {ts_col}
            );
            """
        )
    seed_data()
    ensure_extra_cafes()
    sync_media_urls()


def ensure_extra_cafes() -> None:
    """Ensure verified UOL campus outlets like Gloria Jean's Coffees are present."""
    with db_session() as conn:
        exists = conn.execute("SELECT id FROM cafes WHERE slug = ?", ("gloria-jeans-uol",)).fetchone()
        if exists:
            return
        conn.execute(
            """
            INSERT INTO cafes (slug, name, location_hint, description, categories_json, image_url, price_range_label, open_hours, rating_demo, is_featured)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                "gloria-jeans-uol",
                "Gloria Jean's Coffees (UOL)",
                "UOL Main Campus, Defence Road",
                "Verified on-campus specialty coffee house serving espresso drinks, chillers, toasted paninis, and bakery desserts for students and faculty.",
                json.dumps(["Beverages & Chai", "Desserts & Bakery", "Healthy & Bowls", "Fast Food"]),
                "/static/images/cafe-garden-study.webp",
                "Rs. 260 – Rs. 600",
                "9:00 AM – 8:00 PM",
                4.7,
                0,
            ),
        )
        cafe_id = conn.execute("SELECT id FROM cafes WHERE slug = ?", ("gloria-jeans-uol",)).fetchone()["id"]
        extra_items = [
            (cafe_id, "Classic Cappuccino (Regular)", "Beverages & Chai", 390, "1 Regular Cup", 1, "Freshly pulled espresso topped with velvety steamed milk foam.", "/static/images/food-drinks.webp", json.dumps(["Halal", "Vegetarian", "Low Spice"]), json.dumps(["warm", "comfort", "sweet"]), 0, 3, 1, 1),
            (cafe_id, "Voltage Iced Coffee Chiller", "Beverages & Chai", 480, "1 Tall Chiller", 1, "Blended iced espresso chiller with creamy mocha finish.", "/static/images/food-drinks.webp", json.dumps(["Halal", "Vegetarian", "Low Spice"]), json.dumps(["sweet", "light"]), 0, 4, 1, 1),
            (cafe_id, "Smoked Chicken & Cheese Panini", "Healthy & Bowls", 540, "1 Pressed Panini", 1, "Warm artisan panini pressed with smoked chicken, cheddar, and herb mayo.", "/static/images/food-sandwich.webp", json.dumps(["Halal", "High Protein", "Low Spice"]), json.dumps(["cheesy", "warm", "filling"]), 1, 8, 1, 1),
            (cafe_id, "Belgian Chocolate Brownie", "Desserts & Bakery", 320, "1 Slice", 1, "Warm dark-chocolate fudge brownie ideal with afternoon coffee.", "/static/images/food-dessert.webp", json.dumps(["Halal", "Vegetarian", "Low Spice"]), json.dumps(["sweet", "comfort"]), 0, 4, 1, 1),
        ]
        conn.executemany(
            """
            INSERT INTO menu_items (
                cafe_id, name, category, price_pkr, serving_info, servings_count,
                description, image_url, dietary_tags_json, taste_tags_json,
                spice_level, satiety_score, is_available, is_demo_price
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            extra_items,
        )


def sync_media_urls() -> None:
    """Keep cafe and menu item image URLs synchronized with optimized assets."""
    with db_session() as conn:
        sample = conn.execute(
            "SELECT image_url FROM menu_items WHERE name = ?", ("Special Chicken Biryani",)
        ).fetchone()
        if sample and sample["image_url"] == "/static/images/food-biryani.webp":
            return

    cafe_images = {
        "main-cafeteria": "/static/images/cafe-modern-campus.webp",
        "ee2-basement-cafe": "/static/images/cafe-basement-lounge.webp",
        "fahs-cafeteria": "/static/images/cafe-garden-study.webp",
        "soca-basement-cafe": "/static/images/cafe-basement-lounge.webp",
        "x2-cafe": "/static/images/cafe-outdoor-lounge.webp",
        "ulth-cafe": "/static/images/cafe-modern-campus.webp",
        "lavender-cafe": "/static/images/cafe-garden-study.webp",
        "cafe-upstairs": "/static/images/cafe-outdoor-lounge.webp",
    }
    item_images = {
        "Special Chicken Biryani": "/static/images/food-biryani.webp",
        "Half Chicken Biryani": "/static/images/food-biryani.webp",
        "Classic Chicken Zinger Burger": "/static/images/food-burger.webp",
        "Chicken Seekh Paratha Roll": "/static/images/food-roll.webp",
        "Aloo Samosa Duo": "/static/images/food-samosa.webp",
        "Doodh Patti Karak Chai": "/static/images/food-chai.webp",
        "Spicy Chicken Tikka Paratha Roll": "/static/images/food-roll.webp",
        "Anday Wala Bun Kebab": "/static/images/food-burger.webp",
        "Masala Fries Cup": "/static/images/food-fries.webp",
        "Chana Chaat Bowl": "/static/images/food-samosa.webp",
        "Chicken Macaroni Plate": "/static/images/food-pasta.webp",
        "Cardamom Elaichi Chai": "/static/images/food-chai.webp",
        "Grilled Chicken Herb Rice Bowl": "/static/images/food-biryani.webp",
        "Crispy Chicken Club Sandwich": "/static/images/food-sandwich.webp",
        "Grilled Chicken Tortilla Wrap": "/static/images/food-roll.webp",
        "Fresh Mint Lemonade": "/static/images/food-drinks.webp",
        "Veggie & Cheese Panini": "/static/images/food-sandwich.webp",
        "Oatmeal Walnut Muffin": "/static/images/food-dessert.webp",
        "Loaded Jalapeno Cheese Fries": "/static/images/food-fries.webp",
        "Spicy Arrabbiata Chicken Pasta": "/static/images/food-pasta.webp",
        "Creamy Garlic Mayo Fries": "/static/images/food-fries.webp",
        "Iced Caramel Cold Coffee": "/static/images/food-drinks.webp",
        "Warm Fudge Chocolate Brownie": "/static/images/food-dessert.webp",
        "Peri Peri Chicken Bites": "/static/images/food-wings.webp",
        "X2 Crunch Mighty Zinger": "/static/images/food-burger.webp",
        "Fiery Garlic Chicken Shawarma": "/static/images/food-roll.webp",
        "X2 Squad Fries Platter": "/static/images/food-fries.webp",
        "Classic Chicken Patty Burger": "/static/images/food-burger.webp",
        "Peach Iced Tea": "/static/images/food-drinks.webp",
        "Cheese Pizza Paratha": "/static/images/food-roll.webp",
        "Lahori Chicken Yakhni Pulao": "/static/images/food-biryani.webp",
        "Grilled Chicken Tikka Panini": "/static/images/food-sandwich.webp",
        "Vegetable Masala Pulao": "/static/images/food-biryani.webp",
        "Crispy Chicken Nuggets (6 pcs)": "/static/images/food-wings.webp",
        "Peshawari Kahwa / Green Tea": "/static/images/food-chai.webp",
        "Daal Chawal Comfort Plate": "/static/images/food-biryani.webp",
        "Creamy Chicken Alfredo Pasta": "/static/images/food-pasta.webp",
        "Toasted Chicken Pesto Sandwich": "/static/images/food-sandwich.webp",
        "Classic Iced Mocha": "/static/images/food-drinks.webp",
        "Lotus Biscoff Tres Leches Cup": "/static/images/food-dessert.webp",
        "Veggie Avocado & Corn Bowl": "/static/images/food-pasta.webp",
        "Cinnamon Sugar Donut": "/static/images/food-dessert.webp",
        "Matka Chicken Biryani Platter": "/static/images/food-biryani.webp",
        "Spicy Buffalo Chicken Wings": "/static/images/food-wings.webp",
        "Smash Beef & Cheese Burger": "/static/images/food-burger.webp",
        "Single Serve Chicken Biryani": "/static/images/food-biryani.webp",
        "Mint Margarita Pitcher": "/static/images/food-drinks.webp",
        "Crispy Chicken Strips Wrap": "/static/images/food-roll.webp",
    }
    with db_session() as conn:
        for slug, url in cafe_images.items():
            conn.execute("UPDATE cafes SET image_url = ? WHERE slug = ?", (url, slug))
        for name, url in item_images.items():
            conn.execute("UPDATE menu_items SET image_url = ? WHERE name = ?", (url, name))


def seed_data() -> None:
    with db_session() as conn:
        existing_cafes = conn.execute("SELECT COUNT(*) FROM cafes").fetchone()[0]
        if existing_cafes > 0:
            return

        cafes = [
            (
                "main-cafeteria",
                "Main Cafeteria",
                "Central Academic Quad",
                "High-volume central campus dining hall serving hearty desi rice plates, paratha rolls, burgers, and classic chai for solo lunches and large friend groups.",
                json.dumps(["Desi & Rice", "Fast Food", "Wraps & Rolls", "Beverages & Chai"]),
                "/static/images/cafe-modern-campus.png",
                "Rs. 80 – Rs. 480",
                "8:00 AM – 6:30 PM",
                4.6,
                1,
            ),
            (
                "ee2-basement-cafe",
                "EE2 Basement Cafe",
                "Engineering Wing (Lower Level)",
                "Quick grab-and-go spot between lectures and lab sessions, loved for crisp paratha rolls, samosas, bun kebabs, and piping hot karak chai.",
                json.dumps(["Wraps & Rolls", "Snacks & Sides", "Beverages & Chai", "Desi & Rice"]),
                "/static/images/cafe-outdoor-lounge.png",
                "Rs. 70 – Rs. 360",
                "8:30 AM – 5:30 PM",
                4.5,
                1,
            ),
            (
                "fahs-cafeteria",
                "FAHS Cafeteria",
                "Allied Health Sciences Block",
                "Clean, balanced campus kitchen offering grilled chicken wraps, fresh club sandwiches, protein rice bowls, and refreshing fruit drinks.",
                json.dumps(["Healthy & Bowls", "Wraps & Rolls", "Beverages & Chai", "Desserts & Bakery"]),
                "/static/images/cafe-modern-campus.png",
                "Rs. 120 – Rs. 450",
                "8:30 AM – 5:00 PM",
                4.5,
                0,
            ),
            (
                "soca-basement-cafe",
                "SOCA Basement Cafe",
                "School of Creative Arts Lower Lounge",
                "Cozy studio-adjacent hangout popular for loaded masala fries, creamy penne pasta, iced coffee, and late-afternoon snack platters.",
                json.dumps(["Snacks & Sides", "Fast Food", "Beverages & Chai", "Desserts & Bakery"]),
                "/static/images/cafe-outdoor-lounge.png",
                "Rs. 110 – Rs. 440",
                "9:00 AM – 6:00 PM",
                4.7,
                1,
            ),
            (
                "x2-cafe",
                "X2 Cafe",
                "Student Courtyard Plaza",
                "Lively courtyard favourite famous for crunchy zinger burgers, spicy garlic shawarmas, loaded fries, and value group sharing combos.",
                json.dumps(["Fast Food", "Wraps & Rolls", "Snacks & Sides", "Beverages & Chai"]),
                "/static/images/cafe-outdoor-lounge.png",
                "Rs. 130 – Rs. 520",
                "9:00 AM – 7:00 PM",
                4.6,
                1,
            ),
            (
                "ulth-cafe",
                "ULTH Cafe",
                "Medical & Hospital Wing",
                "Fast, hygienic hot meals including chicken pulao, toasted paninis, grilled tikka plates, and energizing tea for busy clinical days.",
                json.dumps(["Desi & Rice", "Healthy & Bowls", "Snacks & Sides", "Beverages & Chai"]),
                "/static/images/cafe-modern-campus.png",
                "Rs. 90 – Rs. 430",
                "8:00 AM – 6:00 PM",
                4.4,
                0,
            ),
            (
                "lavender-cafe",
                "Lavender Cafe",
                "Garden Study Corner",
                "Calm study-friendly cafe serving specialty cold coffee, fudge brownies, pesto chicken sandwiches, and creamy pasta bowls.",
                json.dumps(["Desserts & Bakery", "Beverages & Chai", "Fast Food", "Healthy & Bowls"]),
                "/static/images/cafe-outdoor-lounge.png",
                "Rs. 140 – Rs. 490",
                "9:00 AM – 6:30 PM",
                4.7,
                0,
            ),
            (
                "cafe-upstairs",
                "Cafe Upstairs",
                "Upper Terrace Dining",
                "Social terrace spot overlooking campus walkways with sizzling biryani platters, crispy chicken wings, burgers, and chilled mint margaritas.",
                json.dumps(["Desi & Rice", "Fast Food", "Snacks & Sides", "Beverages & Chai"]),
                "/static/images/cafe-modern-campus.png",
                "Rs. 120 – Rs. 550",
                "9:30 AM – 7:00 PM",
                4.6,
                0,
            ),
        ]

        conn.executemany(
            """
            INSERT INTO cafes (slug, name, location_hint, description, categories_json, image_url, price_range_label, open_hours, rating_demo, is_featured)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            cafes,
        )

        cafe_map = {
            row["slug"]: row["id"]
            for row in conn.execute("SELECT id, slug FROM cafes").fetchall()
        }

        # Columns: cafe_slug, name, category, price_pkr, serving_info, servings_count, description, image_url, dietary_tags, taste_tags, spice_level, satiety_score
        items = [
            # Main Cafeteria
            ("main-cafeteria", "Special Chicken Biryani", "Desi & Rice", 280, "1 Full Plate with Raita", 1, "Fragrant basmati rice layered with spiced chicken, caramelized onions, and cooling mint raita.", "/static/images/food-biryani.png", ["Halal", "High Protein"], ["spicy", "filling", "desi", "warm", "comfort"], 3, 9),
            ("main-cafeteria", "Half Chicken Biryani", "Desi & Rice", 190, "1 Regular Bowl", 1, "Student-sized portion of classic spicy chicken biryani ideal for tight daily budgets.", "/static/images/food-biryani.png", ["Halal"], ["spicy", "desi", "budget-saver", "warm"], 3, 7),
            ("main-cafeteria", "Classic Chicken Zinger Burger", "Fast Food", 340, "1 Burger", 1, "Crunchy fried chicken fillet with iceberg lettuce and tangy burger sauce in a toasted bun.", "/static/images/food-burger.png", ["Halal", "High Protein"], ["crispy", "filling", "savory"], 2, 8),
            ("main-cafeteria", "Chicken Seekh Paratha Roll", "Wraps & Rolls", 220, "1 Roll", 1, "Chargrilled chicken seekh kebab wrapped in flaky paratha with green chutney and onions.", "/static/images/food-roll.png", ["Halal"], ["spicy", "filling", "desi", "warm"], 3, 7),
            ("main-cafeteria", "Aloo Samosa Duo", "Snacks & Sides", 90, "2 Crispy Samosas", 1, "Golden triangular pastries stuffed with spiced potato and coriander, served with tamarind chutney.", "/static/images/food-fries.png", ["Halal", "Vegetarian"], ["crispy", "spicy", "budget-saver", "light"], 2, 4),
            ("main-cafeteria", "Doodh Patti Karak Chai", "Beverages & Chai", 80, "1 Cup (250ml)", 1, "Slow-brewed rich Pakistani milk tea infused with cardamom.", "/static/images/food-chai.png", ["Halal", "Vegetarian"], ["warm", "comfort", "sweet", "budget-saver"], 0, 2),

            # EE2 Basement Cafe
            ("ee2-basement-cafe", "Spicy Chicken Tikka Paratha Roll", "Wraps & Rolls", 240, "1 Large Roll", 1, "Smoky tikka chunks, spicy garlic sauce, and crisp onions rolled inside a golden paratha.", "/static/images/food-roll.png", ["Halal", "High Protein"], ["spicy", "filling", "crispy", "warm"], 3, 8),
            ("ee2-basement-cafe", "Anday Wala Bun Kebab", "Fast Food", 170, "1 Bun Kebab", 1, "Crispy lentil-chicken shami patty topped with egg omelette, onions, and green chutney.", "/static/images/food-burger.png", ["Halal"], ["spicy", "budget-saver", "desi", "filling"], 2, 7),
            ("ee2-basement-cafe", "Masala Fries Cup", "Snacks & Sides", 140, "1 Regular Cup", 1, "Hot crinkle-cut fries tossed in tangy chaat masala with ketchup and mayo.", "/static/images/food-fries.png", ["Halal", "Vegetarian", "No Dairy"], ["crispy", "spicy", "budget-saver", "light"], 2, 5),
            ("ee2-basement-cafe", "Chana Chaat Bowl", "Snacks & Sides", 150, "1 Bowl", 1, "Chickpeas, diced potatoes, tomatoes, and fresh coriander tossed in tangy tamarind dressing.", "/static/images/food-biryani.png", ["Halal", "Vegetarian", "No Dairy"], ["spicy", "light", "budget-saver", "desi"], 2, 6),
            ("ee2-basement-cafe", "Chicken Macaroni Plate", "Desi & Rice", 230, "1 Full Plate", 1, "Desi-style stir-fried macaroni with shredded chicken, capsicum, and black pepper sauce.", "/static/images/food-pasta.png", ["Halal"], ["filling", "warm", "comfort", "spicy"], 2, 7),
            ("ee2-basement-cafe", "Cardamom Elaichi Chai", "Beverages & Chai", 70, "1 Cup (220ml)", 1, "Quick-pick-me-up milky tea brewed fresh between engineering labs.", "/static/images/food-chai.png", ["Halal", "Vegetarian"], ["warm", "comfort", "budget-saver"], 0, 2),

            # FAHS Cafeteria
            ("fahs-cafeteria", "Grilled Chicken Herb Rice Bowl", "Healthy & Bowls", 380, "1 Bowl", 1, "Steamed basmati rice topped with herb-grilled chicken breast, corn, and sauteed veggies.", "/static/images/food-pasta.png", ["Halal", "High Protein", "No Dairy", "Low Spice"], ["light", "filling", "warm"], 1, 9),
            ("fahs-cafeteria", "Crispy Chicken Club Sandwich", "Fast Food", 290, "4 Triangles + Coleslaw", 1, "Triple-decker toasted sandwich layered with pulled chicken, egg, cheese, and fresh veggies.", "/static/images/food-dessert.png", ["Halal", "High Protein"], ["filling", "light", "crispy"], 1, 8),
            ("fahs-cafeteria", "Grilled Chicken Tortilla Wrap", "Wraps & Rolls", 260, "1 Wrap", 1, "Soft tortilla filled with grilled chicken strips, crisp lettuce, and yogurt garlic dressing.", "/static/images/food-roll.png", ["Halal", "High Protein", "Low Spice"], ["light", "filling"], 1, 7),
            ("fahs-cafeteria", "Fresh Mint Lemonade", "Beverages & Chai", 120, "1 Chilled Glass (350ml)", 1, "Crushed mint leaves, fresh lemon juice, and sparkling chill for hot campus afternoons.", "/static/images/food-chai.png", ["Halal", "Vegetarian", "No Dairy", "Low Spice"], ["light", "budget-saver"], 0, 2),
            ("fahs-cafeteria", "Veggie & Cheese Panini", "Healthy & Bowls", 250, "1 Pressed Panini", 1, "Warm pressed ciabatta with bell peppers, olives, sweet corn, and melted mozzarella.", "/static/images/food-dessert.png", ["Halal", "Vegetarian", "Low Spice"], ["cheesy", "warm", "light", "comfort"], 0, 7),
            ("fahs-cafeteria", "Oatmeal Walnut Muffin", "Desserts & Bakery", 150, "1 Muffin", 1, "Soft baked whole-wheat muffin studded with roasted walnuts and light honey glaze.", "/static/images/food-dessert.png", ["Halal", "Vegetarian", "Low Spice"], ["sweet", "light", "comfort"], 0, 4),

            # SOCA Basement Cafe
            ("soca-basement-cafe", "Loaded Jalapeno Cheese Fries", "Snacks & Sides", 280, "1 Sharing Tray (Serves 2)", 2, "Golden fries smothered in warm cheddar sauce, jalapenos, and smoky chipotle mayo.", "/static/images/food-fries.png", ["Halal", "Vegetarian"], ["cheesy", "spicy", "crispy", "filling"], 3, 7),
            ("soca-basement-cafe", "Spicy Arrabbiata Chicken Pasta", "Fast Food", 390, "1 Deep Bowl", 1, "Penne pasta tossed in rich chili-garlic tomato sauce with tender grilled chicken and herbs.", "/static/images/food-pasta.png", ["Halal", "High Protein"], ["spicy", "filling", "warm", "cheesy"], 3, 9),
            ("soca-basement-cafe", "Creamy Garlic Mayo Fries", "Snacks & Sides", 190, "1 Large Bowl", 1, "Crispy salted fries topped with signature SOCA garlic mayo and oregano.", "/static/images/food-fries.png", ["Halal", "Vegetarian", "Low Spice"], ["crispy", "budget-saver", "comfort"], 0, 5),
            ("soca-basement-cafe", "Iced Caramel Cold Coffee", "Beverages & Chai", 210, "1 Tall Cup (400ml)", 1, "Chilled espresso blended with milk, caramel drizzle, and ice.", "/static/images/food-chai.png", ["Halal", "Vegetarian", "Low Spice"], ["sweet", "light"], 0, 3),
            ("soca-basement-cafe", "Warm Fudge Chocolate Brownie", "Desserts & Bakery", 180, "1 Square Slice", 1, "Rich dark chocolate brownie with a crisp crinkle top.", "/static/images/food-dessert.png", ["Halal", "Vegetarian", "Low Spice"], ["sweet", "comfort"], 0, 4),
            ("soca-basement-cafe", "Peri Peri Chicken Bites", "Snacks & Sides", 270, "8 Pieces + Dip", 1, "Crunchy bite-sized chicken tenders dusted with fiery peri peri spice.", "/static/images/food-fries.png", ["Halal", "High Protein"], ["spicy", "crispy", "filling"], 3, 7),

            # X2 Cafe
            ("x2-cafe", "X2 Crunch Mighty Zinger", "Fast Food", 410, "1 Double Fillet Burger", 1, "Signature spicy double-crunch fried chicken breast with cheddar slice and firecracker sauce.", "/static/images/food-burger.png", ["Halal", "High Protein"], ["spicy", "crispy", "filling", "cheesy"], 3, 10),
            ("x2-cafe", "Fiery Garlic Chicken Shawarma", "Wraps & Rolls", 230, "1 Full Shawarma", 1, "Rotisserie-spiced chicken strips, pickles, chili paste, and creamy tahini garlic in warm pita.", "/static/images/food-roll.png", ["Halal", "High Protein"], ["spicy", "filling", "budget-saver", "warm"], 3, 8),
            ("x2-cafe", "X2 Squad Fries Platter", "Snacks & Sides", 380, "1 Mega Tray (Serves 3)", 3, "Extra-large sharing platter of masala fries, chicken chunks, jalapenos, and dual sauces.", "/static/images/food-fries.png", ["Halal"], ["spicy", "cheesy", "crispy", "filling"], 3, 8),
            ("x2-cafe", "Classic Chicken Patty Burger", "Fast Food", 250, "1 Burger", 1, "Crisp golden chicken patty with mayo, lettuce, and mild black pepper seasoning.", "/static/images/food-burger.png", ["Halal"], ["crispy", "budget-saver", "filling"], 1, 7),
            ("x2-cafe", "Peach Iced Tea", "Beverages & Chai", 130, "1 Chilled Glass", 1, "Refreshing brewed black tea over ice with sweet peach infusion.", "/static/images/food-chai.png", ["Halal", "Vegetarian", "No Dairy", "Low Spice"], ["sweet", "light", "budget-saver"], 0, 2),
            ("x2-cafe", "Cheese Pizza Paratha", "Wraps & Rolls", 320, "1 Stuffed Paratha (Serves 2)", 2, "Crispy folded paratha stuffed with spiced minced chicken, olives, and bubbling mozzarella.", "/static/images/food-roll.png", ["Halal"], ["cheesy", "spicy", "filling", "warm"], 2, 9),

            # ULTH Cafe
            ("ulth-cafe", "Lahori Chicken Yakhni Pulao", "Desi & Rice", 270, "1 Full Plate + Salad", 1, "Aromatic stock-cooked basmati rice with tender chicken pieces and light whole spices.", "/static/images/food-biryani.png", ["Halal", "High Protein", "No Dairy", "Low Spice"], ["desi", "filling", "warm", "comfort"], 1, 9),
            ("ulth-cafe", "Grilled Chicken Tikka Panini", "Healthy & Bowls", 300, "1 Pressed Sandwich", 1, "Smoky chicken tikka strips with bell peppers and light herb dressing on toasted bread.", "/static/images/food-dessert.png", ["Halal", "High Protein"], ["spicy", "warm", "filling"], 2, 8),
            ("ulth-cafe", "Vegetable Masala Pulao", "Desi & Rice", 190, "1 Full Plate", 1, "Fragrant spiced rice cooked with carrots, peas, potatoes, and cumin.", "/static/images/food-biryani.png", ["Halal", "Vegetarian", "No Dairy"], ["desi", "filling", "budget-saver", "warm"], 2, 8),
            ("ulth-cafe", "Crispy Chicken Nuggets (6 pcs)", "Snacks & Sides", 220, "6 Pieces + Fries Side", 1, "Golden breaded chicken nuggets served hot with honey mustard or ketchup.", "/static/images/food-fries.png", ["Halal", "Low Spice"], ["crispy", "light", "budget-saver"], 1, 6),
            ("ulth-cafe", "Peshawari Kahwa / Green Tea", "Beverages & Chai", 90, "1 Cup", 1, "Soothing cardamom and lemon green tea ideal after a heavy meal.", "/static/images/food-chai.png", ["Halal", "Vegetarian", "No Dairy", "Low Spice"], ["warm", "light", "budget-saver"], 0, 1),
            ("ulth-cafe", "Daal Chawal Comfort Plate", "Desi & Rice", 180, "1 Full Plate + Achar", 1, "Wholesome yellow lentil curry over steamed rice with crisp onions and tangy pickle.", "/static/images/food-biryani.png", ["Halal", "Vegetarian", "No Dairy"], ["desi", "comfort", "filling", "budget-saver", "warm"], 2, 8),

            # Lavender Cafe
            ("lavender-cafe", "Creamy Chicken Alfredo Pasta", "Fast Food", 440, "1 Generous Bowl", 1, "Silky parmesan cream sauce over penne pasta with herb-seared chicken and mushrooms.", "/static/images/food-pasta.png", ["Halal", "High Protein", "Low Spice"], ["cheesy", "filling", "comfort", "warm"], 1, 9),
            ("lavender-cafe", "Toasted Chicken Pesto Sandwich", "Healthy & Bowls", 330, "1 Artisan Sandwich", 1, "Multigrain bread grilled with basil pesto, sliced grilled chicken, tomato, and mozzarella.", "/static/images/food-dessert.png", ["Halal", "High Protein", "Low Spice"], ["light", "cheesy", "warm"], 1, 7),
            ("lavender-cafe", "Classic Iced Mocha", "Beverages & Chai", 240, "1 Tall Glass", 1, "Chilled espresso, rich cocoa, and cold milk topped with light foam.", "/static/images/food-chai.png", ["Halal", "Vegetarian", "Low Spice"], ["sweet", "comfort"], 0, 3),
            ("lavender-cafe", "Lotus Biscoff Tres Leches Cup", "Desserts & Bakery", 280, "1 Dessert Cup", 1, "Spongy milk-soaked cake topped with caramelized biscuit cream.", "/static/images/food-dessert.png", ["Halal", "Vegetarian", "Low Spice"], ["sweet", "comfort"], 0, 5),
            ("lavender-cafe", "Veggie Avocado & Corn Bowl", "Healthy & Bowls", 340, "1 Fresh Bowl", 1, "Herb rice, roasted sweet corn, chickpeas, cucumber, and tangy lemon-garlic dressing.", "/static/images/food-pasta.png", ["Halal", "Vegetarian", "No Dairy", "Low Spice"], ["light", "filling"], 1, 8),
            ("lavender-cafe", "Cinnamon Sugar Donut", "Desserts & Bakery", 140, "1 Donut", 1, "Fluffy warm ring donut dusted with cinnamon sugar.", "/static/images/food-dessert.png", ["Halal", "Vegetarian", "Low Spice"], ["sweet", "budget-saver", "light"], 0, 3),

            # Cafe Upstairs
            ("cafe-upstairs", "Matka Chicken Biryani Platter", "Desi & Rice", 480, "1 Clay-Pot Platter (Serves 2)", 2, "Aromatic spicy chicken biryani baked under a sealed crust, made for sharing with friends.", "/static/images/food-biryani.png", ["Halal", "High Protein"], ["spicy", "filling", "desi", "warm"], 3, 10),
            ("cafe-upstairs", "Spicy Buffalo Chicken Wings", "Snacks & Sides", 350, "6 Wings + Ranch Dip", 1, "Crispy fried wings glazed in tangy hot buffalo sauce.", "/static/images/food-fries.png", ["Halal", "High Protein"], ["spicy", "crispy", "filling"], 3, 7),
            ("cafe-upstairs", "Smash Beef & Cheese Burger", "Fast Food", 430, "1 Burger + Fries Side", 1, "Double-seared beef patty with melted cheddar, caramelized onions, and house sauce.", "/static/images/food-burger.png", ["Halal", "High Protein"], ["cheesy", "filling", "warm", "savory"], 1, 9),
            ("cafe-upstairs", "Single Serve Chicken Biryani", "Desi & Rice", 290, "1 Full Plate", 1, "Steaming plate of spiced chicken biryani served hot on the terrace.", "/static/images/food-biryani.png", ["Halal"], ["spicy", "desi", "filling", "warm"], 3, 9),
            ("cafe-upstairs", "Mint Margarita Pitcher", "Beverages & Chai", 320, "1 Pitcher (Serves 3)", 3, "Icy blended mint-lime cooler sized for a table of friends.", "/static/images/food-chai.png", ["Halal", "Vegetarian", "No Dairy", "Low Spice"], ["light", "sweet"], 0, 2),
            ("cafe-upstairs", "Crispy Chicken Strips Wrap", "Wraps & Rolls", 270, "1 Tortilla Wrap", 1, "Crunchy chicken tenders, spicy mayo, and shredded cabbage wrapped warm.", "/static/images/food-roll.png", ["Halal", "High Protein"], ["crispy", "spicy", "filling"], 2, 8),
        ]

        menu_rows = [
            (
                cafe_map[slug],
                name,
                category,
                price_pkr,
                serving_info,
                servings_count,
                desc,
                img,
                json.dumps(dietary),
                json.dumps(taste),
                spice,
                satiety,
                1,
                1,
            )
            for (slug, name, category, price_pkr, serving_info, servings_count, desc, img, dietary, taste, spice, satiety) in items
        ]

        conn.executemany(
            """
            INSERT INTO menu_items (
                cafe_id, name, category, price_pkr, serving_info, servings_count,
                description, image_url, dietary_tags_json, taste_tags_json,
                spice_level, satiety_score, is_available, is_demo_price
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            menu_rows,
        )

        # Seed a demo student account for instant preview / evaluation
        demo_pw = hash_password("Bachat123!")
        conn.execute(
            """
            INSERT INTO users (full_name, email, password_hash, department, default_budget)
            VALUES (?, ?, ?, ?, ?)
            """,
            ("Ayesha Khan", "student@bachatbite.demo", demo_pw, "BS Software Engineering", 600),
        )
        demo_user_id = conn.execute("SELECT id FROM users WHERE email = ?", ("student@bachatbite.demo",)).fetchone()["id"]

        # Seed sample saved cafes, favorite items, and recommendation history for demo user
        conn.execute("INSERT OR IGNORE INTO saved_cafes (user_id, cafe_id) VALUES (?, ?)", (demo_user_id, cafe_map["main-cafeteria"]))
        conn.execute("INSERT OR IGNORE INTO saved_cafes (user_id, cafe_id) VALUES (?, ?)", (demo_user_id, cafe_map["x2-cafe"]))

        sample_items = conn.execute(
            "SELECT id, name, price_pkr, serving_info, image_url, cafe_id FROM menu_items WHERE name IN ('Special Chicken Biryani', 'Fiery Garlic Chicken Shawarma', 'X2 Crunch Mighty Zinger')"
        ).fetchall()
        for row in sample_items:
            conn.execute("INSERT OR IGNORE INTO favorite_items (user_id, menu_item_id) VALUES (?, ?)", (demo_user_id, row["id"]))

        # Seed 2 previous recommendations in dashboard history
        hist_items_1 = json.dumps([
            {"id": sample_items[0]["id"], "name": "Special Chicken Biryani", "cafe_name": "Main Cafeteria", "price_pkr": 280, "quantity": 1, "subtotal_pkr": 280, "serving_info": "1 Full Plate with Raita", "reason": "High satiety desi meal matching spicy preference"},
        ])
        conn.execute(
            """
            INSERT INTO recommendation_history (
                user_id, budget_pkr, students_count, category_filter, preferences_json, dietary_json,
                mood_prompt, total_cost_pkr, remaining_pkr, savings_pkr, plan_title, items_json, summary_text
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                demo_user_id,
                350,
                1,
                "Desi & Rice",
                json.dumps(["Spicy", "Filling"]),
                json.dumps(["Halal"]),
                "Need a spicy filling lunch under Rs. 350",
                280,
                70,
                70,
                "Solo Spicy Desi Pick",
                hist_items_1,
                "Found Special Chicken Biryani at Main Cafeteria for Rs. 280, leaving Rs. 70 unspent.",
            ),
        )
