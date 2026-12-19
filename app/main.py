import json
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, RedirectResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles
from starlette.templating import Jinja2Templates

from app.auth import (
    authenticate_user,
    clear_auth_cookie,
    get_current_user,
    register_user,
    set_auth_cookie,
)
from app.database import BASE_DIR, db_session, init_db
from app.recommender import answer_assistant_query, recommend_meals

TEMPLATES_DIR = BASE_DIR / "templates"
STATIC_DIR = BASE_DIR / "static"
STATIC_DIR.mkdir(parents=True, exist_ok=True)
(STATIC_DIR / "images").mkdir(parents=True, exist_ok=True)

templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

CATEGORIES = [
    "Desi & Rice",
    "Fast Food",
    "Wraps & Rolls",
    "Snacks & Sides",
    "Beverages & Chai",
    "Desserts & Bakery",
    "Healthy & Bowls",
]

PREFERENCE_OPTIONS = [
    "Spicy",
    "Filling",
    "Crispy",
    "Cheesy",
    "Light",
    "Budget Saver",
    "Warm",
    "Sweet",
    "Desi",
]

DIETARY_OPTIONS = [
    "Halal",
    "Vegetarian",
    "High Protein",
    "No Dairy",
    "Low Spice",
]


def _get_user_saved_sets(user_id: int | None) -> tuple[set[int], set[int]]:
    if not user_id:
        return set(), set()
    with db_session() as conn:
        fav_rows = conn.execute(
            "SELECT menu_item_id FROM favorite_items WHERE user_id = ?", (user_id,)
        ).fetchall()
        cafe_rows = conn.execute(
            "SELECT cafe_id FROM saved_cafes WHERE user_id = ?", (user_id,)
        ).fetchall()
        return {r["menu_item_id"] for r in fav_rows}, {r["cafe_id"] for r in cafe_rows}


def _fetch_cafes(user_id: int | None = None, featured_only: bool = False) -> list[dict[str, Any]]:
    _, saved_cafe_ids = _get_user_saved_sets(user_id)
    with db_session() as conn:
        query = """
            SELECT c.*,
                   COUNT(m.id) AS item_count,
                   MIN(m.price_pkr) AS min_price,
                   MAX(m.price_pkr) AS max_price
            FROM cafes c
            LEFT JOIN menu_items m ON m.cafe_id = c.id AND m.is_available = 1
        """
        if featured_only:
            query += " WHERE c.is_featured = 1"
        query += " GROUP BY c.id ORDER BY c.is_featured DESC, c.id ASC"
        rows = conn.execute(query).fetchall()

        cafes = []
        for row in rows:
            c = dict(row)
            c["categories"] = json.loads(c.pop("categories_json"))
            c["is_saved"] = c["id"] in saved_cafe_ids
            # Fetch 3 preview items for cafe card
            preview_rows = conn.execute(
                """
                SELECT id, name, price_pkr, category, serving_info
                FROM menu_items
                WHERE cafe_id = ? AND is_available = 1
                ORDER BY satiety_score DESC, price_pkr ASC
                LIMIT 3
                """,
                (c["id"],),
            ).fetchall()
            c["preview_items"] = [dict(p) for p in preview_rows]
            cafes.append(c)
    return cafes


def _fetch_menu_items(
    q: str = "",
    category: str = "",
    cafe_slug: str = "",
    max_price: int | None = None,
    dietary: str = "",
    sort: str = "recommended",
    user_id: int | None = None,
) -> list[dict[str, Any]]:
    fav_ids, _ = _get_user_saved_sets(user_id)
    with db_session() as conn:
        sql = """
            SELECT m.*, c.name AS cafe_name, c.slug AS cafe_slug, c.location_hint AS cafe_location
            FROM menu_items m
            JOIN cafes c ON c.id = m.cafe_id
            WHERE m.is_available = 1
        """
        params: list[Any] = []
        if q:
            like = f"%{q.strip()}%"
            sql += " AND (m.name LIKE ? OR m.description LIKE ? OR m.category LIKE ? OR c.name LIKE ? OR m.taste_tags_json LIKE ?)"
            params.extend([like, like, like, like, like])
        if category and category not in ("All", "All Categories"):
            sql += " AND m.category = ?"
            params.append(category)
        if cafe_slug and cafe_slug != "all":
            sql += " AND c.slug = ?"
            params.append(cafe_slug)
        if max_price is not None and max_price > 0:
            sql += " AND m.price_pkr <= ?"
            params.append(max_price)

        if sort == "price_asc":
            sql += " ORDER BY m.price_pkr ASC, m.satiety_score DESC"
        elif sort == "price_desc":
            sql += " ORDER BY m.price_pkr DESC, m.satiety_score DESC"
        elif sort == "filling":
            sql += " ORDER BY m.satiety_score DESC, m.price_pkr ASC"
        else:
            sql += " ORDER BY c.is_featured DESC, m.satiety_score DESC, m.price_pkr ASC"

        rows = conn.execute(sql, params).fetchall()

    items = []
    for row in rows:
        item = dict(row)
        item["dietary_tags"] = json.loads(item.pop("dietary_tags_json"))
        item["taste_tags"] = json.loads(item.pop("taste_tags_json"))
        item["is_favorite"] = item["id"] in fav_ids
        if dietary and dietary != "All":
            if dietary.lower() not in [d.lower() for d in item["dietary_tags"]]:
                continue
        items.append(item)
    return items


def _template_ctx(request: Request, page_id: str, title: str, **extra: Any) -> dict[str, Any]:
    user = get_current_user(request)
    return {
        "request": request,
        "page_id": page_id,
        "page_title": title,
        "user": user,
        "categories": CATEGORIES,
        "preference_options": PREFERENCE_OPTIONS,
        "dietary_options": DIETARY_OPTIONS,
        **extra,
    }


# ---------------- Page Routes ----------------

async def page_home(request: Request):
    user = get_current_user(request)
    featured_cafes = _fetch_cafes(user_id=user["id"] if user else None, featured_only=True)
    with db_session() as conn:
        total_cafes = conn.execute("SELECT COUNT(*) FROM cafes").fetchone()[0]
        total_items = conn.execute("SELECT COUNT(*) FROM menu_items WHERE is_available = 1").fetchone()[0]
        min_meal = conn.execute("SELECT MIN(price_pkr) FROM menu_items WHERE is_available = 1").fetchone()[0]
    return templates.TemplateResponse(
        request,
        "index.html",
        _template_ctx(
            request,
            "home",
            "BachatBite — Your Budget, Your Bite!",
            featured_cafes=featured_cafes,
            stats={"cafes": total_cafes, "items": total_items, "min_meal": min_meal or 70},
        ),
    )


async def page_find_food(request: Request):
    user = get_current_user(request)
    default_budget = user["default_budget"] if user else 500
    fav_ids, _ = _get_user_saved_sets(user["id"] if user else None)
    return templates.TemplateResponse(
        request,
        "find_food.html",
        _template_ctx(
            request,
            "find-food",
            "Find Food with AI — BachatBite",
            default_budget=default_budget,
            favorite_ids=list(fav_ids),
        ),
    )


async def page_cafes(request: Request):
    user = get_current_user(request)
    cafes = _fetch_cafes(user_id=user["id"] if user else None)
    return templates.TemplateResponse(
        request,
        "cafes.html",
        _template_ctx(request, "cafes", "Explore Campus Cafes — BachatBite", cafes=cafes),
    )


async def page_menu(request: Request):
    user = get_current_user(request)
    q = request.query_params.get("q", "")
    category = request.query_params.get("category", "All")
    cafe_slug = request.query_params.get("cafe", "all")
    dietary = request.query_params.get("dietary", "All")
    sort = request.query_params.get("sort", "recommended")
    max_price_raw = request.query_params.get("max_price", "")
    max_price = int(max_price_raw) if max_price_raw.isdigit() else None

    cafes = _fetch_cafes(user_id=user["id"] if user else None)
    items = _fetch_menu_items(
        q=q,
        category=category,
        cafe_slug=cafe_slug,
        max_price=max_price,
        dietary=dietary,
        sort=sort,
        user_id=user["id"] if user else None,
    )
    active_cafe = next((c for c in cafes if c["slug"] == cafe_slug), None)
    return templates.TemplateResponse(
        request,
        "menu.html",
        _template_ctx(
            request,
            "menu",
            f"{active_cafe['name'] + ' Menu' if active_cafe else 'Campus Menu Explorer'} — BachatBite",
            cafes=cafes,
            items=items,
            active_cafe=active_cafe,
            filters={
                "q": q,
                "category": category,
                "cafe": cafe_slug,
                "dietary": dietary,
                "sort": sort,
                "max_price": max_price or 600,
            },
        ),
    )


async def page_how_it_works(request: Request):
    return templates.TemplateResponse(
        request,
        "how_it_works.html",
        _template_ctx(request, "how-it-works", "How It Works — BachatBite"),
    )


async def page_about(request: Request):
    return templates.TemplateResponse(
        request,
        "about.html",
        _template_ctx(request, "about", "About Us — BachatBite"),
    )


async def page_contact(request: Request):
    return templates.TemplateResponse(
        request,
        "contact.html",
        _template_ctx(request, "contact", "Contact Us — BachatBite"),
    )


async def page_signin(request: Request):
    user = get_current_user(request)
    if user:
        return RedirectResponse(url="/dashboard", status_code=302)
    next_url = request.query_params.get("next", "/dashboard")
    return templates.TemplateResponse(
        request,
        "auth.html",
        _template_ctx(request, "signin", "Sign In — BachatBite", mode="signin", next_url=next_url),
    )


async def page_signup(request: Request):
    user = get_current_user(request)
    if user:
        return RedirectResponse(url="/dashboard", status_code=302)
    next_url = request.query_params.get("next", "/dashboard")
    return templates.TemplateResponse(
        request,
        "auth.html",
        _template_ctx(request, "signup", "Get Started — BachatBite", mode="signup", next_url=next_url),
    )


async def page_dashboard(request: Request):
    user = get_current_user(request)
    if not user:
        return RedirectResponse(url="/signin?next=/dashboard", status_code=302)
    data = _get_dashboard_payload(user["id"])
    return templates.TemplateResponse(
        request,
        "dashboard.html",
        _template_ctx(request, "dashboard", "Your Dashboard — BachatBite", dashboard=data),
    )


def _get_dashboard_payload(user_id: int) -> dict[str, Any]:
    with db_session() as conn:
        history_rows = conn.execute(
            """
            SELECT * FROM recommendation_history
            WHERE user_id = ?
            ORDER BY id DESC
            LIMIT 12
            """,
            (user_id,),
        ).fetchall()

        history = []
        total_budgeted = 0
        total_estimated = 0
        total_saved = 0
        for row in history_rows:
            h = dict(row)
            h["preferences"] = json.loads(h.pop("preferences_json") or "[]")
            h["dietary"] = json.loads(h.pop("dietary_json") or "[]")
            h["items"] = json.loads(h.pop("items_json") or "[]")
            total_budgeted += h["budget_pkr"]
            total_estimated += h["total_cost_pkr"]
            total_saved += h["remaining_pkr"]
            history.append(h)

        fav_rows = conn.execute(
            """
            SELECT m.*, c.name AS cafe_name, c.slug AS cafe_slug
            FROM favorite_items f
            JOIN menu_items m ON m.id = f.menu_item_id
            JOIN cafes c ON c.id = m.cafe_id
            WHERE f.user_id = ?
            ORDER BY f.id DESC
            """,
            (user_id,),
        ).fetchall()
        favorites = []
        for r in fav_rows:
            d = dict(r)
            d["dietary_tags"] = json.loads(d.pop("dietary_tags_json"))
            d["taste_tags"] = json.loads(d.pop("taste_tags_json"))
            d["is_favorite"] = True
            favorites.append(d)

        cafe_rows = conn.execute(
            """
            SELECT c.*, COUNT(m.id) AS item_count, MIN(m.price_pkr) AS min_price, MAX(m.price_pkr) AS max_price
            FROM saved_cafes s
            JOIN cafes c ON c.id = s.cafe_id
            LEFT JOIN menu_items m ON m.cafe_id = c.id AND m.is_available = 1
            WHERE s.user_id = ?
            GROUP BY c.id
            ORDER BY MAX(s.id) DESC
            """,
            (user_id,),
        ).fetchall()
        saved_cafes = []
        for r in cafe_rows:
            c = dict(r)
            c["categories"] = json.loads(c.pop("categories_json"))
            c["is_saved"] = True
            saved_cafes.append(c)

    return {
        "history": history,
        "favorites": favorites,
        "saved_cafes": saved_cafes,
        "stats": {
            "plans_count": len(history),
            "favorites_count": len(favorites),
            "saved_cafes_count": len(saved_cafes),
            "total_budgeted_pkr": total_budgeted,
            "total_estimated_pkr": total_estimated,
            "total_saved_pkr": total_saved,
        },
    }


# ---------------- JSON API Routes ----------------

async def api_health(request: Request):
    return JSONResponse({"status": "ok", "service": "BachatBite"})


async def api_cafes(request: Request):
    user = get_current_user(request)
    cafes = _fetch_cafes(user_id=user["id"] if user else None)
    return JSONResponse({"cafes": cafes})


async def api_menu(request: Request):
    user = get_current_user(request)
    q = request.query_params.get("q", "")
    category = request.query_params.get("category", "All")
    cafe_slug = request.query_params.get("cafe", "all")
    dietary = request.query_params.get("dietary", "All")
    sort = request.query_params.get("sort", "recommended")
    max_price_raw = request.query_params.get("max_price", "")
    max_price = int(max_price_raw) if max_price_raw.isdigit() else None

    items = _fetch_menu_items(
        q=q,
        category=category,
        cafe_slug=cafe_slug,
        max_price=max_price,
        dietary=dietary,
        sort=sort,
        user_id=user["id"] if user else None,
    )
    return JSONResponse({"items": items, "count": len(items)})


async def api_recommend(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON request body."}, status_code=400)

    try:
        budget_pkr = int(body.get("budget_pkr", 0))
    except (TypeError, ValueError):
        return JSONResponse({"error": "Budget must be a valid number in PKR."}, status_code=400)

    if budget_pkr < 50:
        return JSONResponse({"error": "Please enter a budget of at least Rs. 50."}, status_code=400)
    if budget_pkr > 100_000:
        return JSONResponse({"error": "Budget must be Rs. 100,000 or less."}, status_code=400)

    try:
        students_count = int(body.get("students_count", 1))
    except (TypeError, ValueError):
        students_count = 1
    students_count = max(1, min(30, students_count))

    category = str(body.get("category", "All"))
    preferences = body.get("preferences") or []
    dietary = body.get("dietary") or []
    mood_text = str(body.get("mood_text", ""))

    result = recommend_meals(
        budget_pkr=budget_pkr,
        students_count=students_count,
        category=category,
        preferences=preferences,
        dietary=dietary,
        mood_text=mood_text,
    )

    # Hard budget safety verification
    if result["total_cost_pkr"] > result["budget_pkr"]:
        return JSONResponse({"error": "Budget safeguard triggered."}, status_code=500)

    user = get_current_user(request)
    fav_ids, _ = _get_user_saved_sets(user["id"] if user else None)
    for item in result.get("items", []):
        item["is_favorite"] = item["id"] in fav_ids

    saved_history_id = None
    if user and result["status"] == "success" and result["items"]:
        with db_session() as conn:
            cur = conn.execute(
                """
                INSERT INTO recommendation_history (
                    user_id, budget_pkr, students_count, category_filter,
                    preferences_json, dietary_json, mood_prompt,
                    total_cost_pkr, remaining_pkr, savings_pkr,
                    plan_title, items_json, summary_text
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    user["id"],
                    result["budget_pkr"],
                    result["students_count"],
                    category,
                    json.dumps(result["parsed_intent"]["preferences"]),
                    json.dumps(result["parsed_intent"]["dietary"]),
                    mood_text,
                    result["total_cost_pkr"],
                    result["remaining_pkr"],
                    result["savings_pkr"],
                    result["plan_title"],
                    json.dumps(result["items"]),
                    result["summary"],
                ),
            )
            saved_history_id = cur.lastrowid

    result["saved_history_id"] = saved_history_id
    result["is_authenticated"] = user is not None
    return JSONResponse(result)


async def api_assistant_chat(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    message = str(body.get("message", "")).strip()
    context = body.get("context") or {}
    response_payload = answer_assistant_query(message, context=context)
    return JSONResponse(response_payload)


async def api_signin(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    email = str(body.get("email", "")).strip()
    password = str(body.get("password", ""))
    if not email or not password:
        return JSONResponse({"error": "Email and password are required."}, status_code=400)

    user = authenticate_user(email, password)
    if not user:
        return JSONResponse({"error": "Invalid email or password."}, status_code=401)

    res = JSONResponse({"user": user, "message": f"Welcome back, {user['full_name']}!"})
    set_auth_cookie(res, user["id"], user["email"])
    return res


async def api_signup(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    full_name = str(body.get("full_name", ""))
    email = str(body.get("email", ""))
    password = str(body.get("password", ""))
    department = str(body.get("department", "Computer Science"))
    try:
        default_budget = int(body.get("default_budget", 500))
    except (TypeError, ValueError):
        default_budget = 500

    user, err = register_user(full_name, email, password, department, default_budget)
    if err:
        return JSONResponse({"error": err}, status_code=400)

    res = JSONResponse({"user": user, "message": "Account created successfully!"})
    set_auth_cookie(res, user["id"], user["email"])
    return res


async def api_signout(request: Request):
    res = JSONResponse({"message": "Signed out successfully."})
    clear_auth_cookie(res)
    return res


async def api_me(request: Request):
    user = get_current_user(request)
    return JSONResponse({"user": user})


async def api_toggle_favorite(request: Request):
    user = get_current_user(request)
    if not user:
        return JSONResponse({"error": "Please sign in to save favourite meals.", "auth_required": True}, status_code=401)

    try:
        body = await request.json()
        item_id = int(body.get("menu_item_id"))
    except Exception:
        return JSONResponse({"error": "Invalid menu item ID."}, status_code=400)

    with db_session() as conn:
        exists_item = conn.execute("SELECT id FROM menu_items WHERE id = ?", (item_id,)).fetchone()
        if not exists_item:
            return JSONResponse({"error": "Menu item not found."}, status_code=404)

        existing = conn.execute(
            "SELECT id FROM favorite_items WHERE user_id = ? AND menu_item_id = ?",
            (user["id"], item_id),
        ).fetchone()
        if existing:
            conn.execute("DELETE FROM favorite_items WHERE id = ?", (existing["id"],))
            is_fav = False
        else:
            conn.execute(
                "INSERT INTO favorite_items (user_id, menu_item_id) VALUES (?, ?)",
                (user["id"], item_id),
            )
            is_fav = True

    return JSONResponse({"menu_item_id": item_id, "is_favorite": is_fav})


async def api_toggle_saved_cafe(request: Request):
    user = get_current_user(request)
    if not user:
        return JSONResponse({"error": "Please sign in to save cafes.", "auth_required": True}, status_code=401)

    try:
        body = await request.json()
        cafe_id = int(body.get("cafe_id"))
    except Exception:
        return JSONResponse({"error": "Invalid cafe ID."}, status_code=400)

    with db_session() as conn:
        exists_cafe = conn.execute("SELECT id FROM cafes WHERE id = ?", (cafe_id,)).fetchone()
        if not exists_cafe:
            return JSONResponse({"error": "Cafe not found."}, status_code=404)

        existing = conn.execute(
            "SELECT id FROM saved_cafes WHERE user_id = ? AND cafe_id = ?",
            (user["id"], cafe_id),
        ).fetchone()
        if existing:
            conn.execute("DELETE FROM saved_cafes WHERE id = ?", (existing["id"],))
            is_saved = False
        else:
            conn.execute(
                "INSERT INTO saved_cafes (user_id, cafe_id) VALUES (?, ?)",
                (user["id"], cafe_id),
            )
            is_saved = True

    return JSONResponse({"cafe_id": cafe_id, "is_saved": is_saved})


async def api_dashboard(request: Request):
    user = get_current_user(request)
    if not user:
        return JSONResponse({"error": "Authentication required."}, status_code=401)
    return JSONResponse({"user": user, **_get_dashboard_payload(user["id"])})


async def api_update_budget(request: Request):
    user = get_current_user(request)
    if not user:
        return JSONResponse({"error": "Authentication required."}, status_code=401)
    try:
        body = await request.json()
        new_budget = int(body.get("default_budget", 0))
    except (TypeError, ValueError):
        return JSONResponse({"error": "Please enter a valid PKR amount."}, status_code=400)
    if new_budget < 50 or new_budget > 50000:
        return JSONResponse({"error": "Default budget must be between Rs. 50 and Rs. 50,000."}, status_code=400)

    with db_session() as conn:
        conn.execute("UPDATE users SET default_budget = ? WHERE id = ?", (new_budget, user["id"]))
    return JSONResponse({"default_budget": new_budget, "message": f"Default budget updated to Rs. {new_budget:,}."})


async def api_contact(request: Request):
    try:
        body = await request.json()
    except Exception:
        return JSONResponse({"error": "Invalid JSON body."}, status_code=400)

    name = " ".join(str(body.get("name", "")).strip().split())
    email = str(body.get("email", "")).strip()
    topic = str(body.get("topic", "General Feedback")).strip()
    message = str(body.get("message", "")).strip()

    if len(name) < 2:
        return JSONResponse({"error": "Please enter your name."}, status_code=400)
    if "@" not in email or "." not in email.split("@")[-1]:
        return JSONResponse({"error": "Please enter a valid email address."}, status_code=400)
    if len(message) < 10:
        return JSONResponse({"error": "Please enter a message (at least 10 characters)."}, status_code=400)

    with db_session() as conn:
        conn.execute(
            "INSERT INTO contact_messages (name, email, topic, message) VALUES (?, ?, ?, ?)",
            (name, email, topic, message),
        )

    return JSONResponse({"message": "Thank you! Your message has been received by the BachatBite student team."})


def create_app() -> Starlette:
    init_db()
    routes = [
        Route("/", page_home, methods=["GET"]),
        Route("/find-food", page_find_food, methods=["GET"]),
        Route("/cafes", page_cafes, methods=["GET"]),
        Route("/menu", page_menu, methods=["GET"]),
        Route("/how-it-works", page_how_it_works, methods=["GET"]),
        Route("/about", page_about, methods=["GET"]),
        Route("/contact", page_contact, methods=["GET"]),
        Route("/signin", page_signin, methods=["GET"]),
        Route("/signup", page_signup, methods=["GET"]),
        Route("/dashboard", page_dashboard, methods=["GET"]),
        Route("/api/health", api_health, methods=["GET"]),
        Route("/api/cafes", api_cafes, methods=["GET"]),
        Route("/api/menu", api_menu, methods=["GET"]),
        Route("/api/recommend", api_recommend, methods=["POST"]),
        Route("/api/assistant/chat", api_assistant_chat, methods=["POST"]),
        Route("/api/auth/signin", api_signin, methods=["POST"]),
        Route("/api/auth/signup", api_signup, methods=["POST"]),
        Route("/api/auth/signout", api_signout, methods=["POST"]),
        Route("/api/auth/me", api_me, methods=["GET"]),
        Route("/api/favorites/toggle", api_toggle_favorite, methods=["POST"]),
        Route("/api/saved-cafes/toggle", api_toggle_saved_cafe, methods=["POST"]),
        Route("/api/dashboard", api_dashboard, methods=["GET"]),
        Route("/api/profile/budget", api_update_budget, methods=["POST"]),
        Route("/api/contact", api_contact, methods=["POST"]),
        Mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static"),
    ]
    return Starlette(debug=False, routes=routes)


app = create_app()
