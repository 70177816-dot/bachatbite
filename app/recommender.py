import json
import re
from typing import Any

from app.database import db_session

PREFERENCE_KEYWORDS = {
    "spicy": ["spicy", "spice", "teekha", "masala", "fiery", "hot", "chili", "chilli", "peri", "buffalo", "jalapeno", "zinger", "tikka"],
    "filling": ["filling", "heavy", "hungry", "starving", "full", "lunch", "dinner", "meal", "platter", "hearty", "substantial"],
    "crispy": ["crispy", "crunchy", "fried", "fries", "zinger", "wings", "nuggets", "samosa", "paratha", "crunch"],
    "cheesy": ["cheesy", "cheese", "cheddar", "mozzarella", "alfredo", "creamy", "loaded"],
    "light": ["light", "healthy", "fresh", "diet", "clean", "grilled", "salad", "refreshing", "mint", "panini", "wrap"],
    "sweet": ["sweet", "dessert", "chocolate", "brownie", "donut", "cake", "mocha", "caramel", "iced", "peach", "biscoff"],
    "warm": ["warm", "comfort", "chai", "tea", "kahwa", "rainy", "cozy", "pulao", "daal", "pasta"],
    "desi": ["desi", "biryani", "pulao", "daal", "chawal", "paratha", "samosa", "chaat", "bun kebab", "chai", "doodh patti", "seekh"],
    "budget-saver": ["cheap", "cheapest", "budget-friendly", "budget friendly", "budget saver", "tight budget", "affordable", "save money", "saving", "low cost", "economical", "value", "inexpensive"],
}

CATEGORY_KEYWORDS = {
    "Desi & Rice": ["biryani", "pulao", "rice", "daal", "chawal", "desi", "macaroni"],
    "Fast Food": ["burger", "zinger", "pasta", "alfredo", "sandwich", "patty", "smash"],
    "Wraps & Rolls": ["roll", "shawarma", "wrap", "paratha", "tortilla"],
    "Snacks & Sides": ["fries", "samosa", "wings", "nuggets", "chaat", "bites", "snack", "snacks"],
    "Beverages & Chai": ["chai", "tea", "coffee", "mocha", "lemonade", "margarita", "drink", "beverage", "kahwa"],
    "Desserts & Bakery": ["brownie", "donut", "muffin", "dessert", "cake", "biscoff", "sweet"],
    "Healthy & Bowls": ["healthy", "bowl", "grilled", "panini", "pesto", "avocado", "herb"],
}

CAFE_ALIASES = {
    "main-cafeteria": ["main cafe", "main cafeteria", "central"],
    "ee2-basement-cafe": ["ee2", "ee2 basement", "engineering"],
    "fahs-cafeteria": ["fahs", "allied health"],
    "soca-basement-cafe": ["soca", "creative arts"],
    "x2-cafe": ["x2", "x2 cafe", "courtyard"],
    "ulth-cafe": ["ulth", "hospital", "medical"],
    "lavender-cafe": ["lavender", "garden"],
    "cafe-upstairs": ["upstairs", "cafe upstairs", "terrace"],
    "gloria-jeans-uol": ["gloria", "gloria jeans", "gloria jean"],
}


def _load_menu_from_db() -> list[dict[str, Any]]:
    with db_session() as conn:
        rows = conn.execute(
            """
            SELECT
                m.id, m.cafe_id, m.name, m.category, m.price_pkr, m.serving_info,
                m.servings_count, m.description, m.image_url,
                m.dietary_tags_json, m.taste_tags_json, m.spice_level, m.satiety_score,
                m.is_available, m.is_demo_price,
                c.name AS cafe_name, c.slug AS cafe_slug, c.location_hint AS cafe_location
            FROM menu_items m
            JOIN cafes c ON c.id = m.cafe_id
            WHERE m.is_available = 1
            ORDER BY m.price_pkr ASC, m.satiety_score DESC
            """
        ).fetchall()

    items = []
    for row in rows:
        item = dict(row)
        item["dietary_tags"] = json.loads(item.pop("dietary_tags_json"))
        item["taste_tags"] = json.loads(item.pop("taste_tags_json"))
        items.append(item)
    return items


def parse_mood_intent(mood_text: str) -> dict[str, Any]:
    text = (mood_text or "").strip().lower()
    detected_preferences: set[str] = set()
    detected_categories: set[str] = set()
    detected_dietary: set[str] = set()
    detected_cafes: set[str] = set()
    extracted_budget: int | None = None
    extracted_students: int | None = None

    if not text:
        return {
            "preferences": [],
            "categories": [],
            "dietary": [],
            "cafes": [],
            "budget": None,
            "students": None,
            "keywords": [],
        }

    # Extract budget numbers like "rs. 1,200", "1200 pkr", "budget is 500", "under 400"
    budget_patterns = [
        r"(?:rs\.?|pkr)\s*([\d,]+)",
        r"([\d,]+)\s*(?:rs\.?|pkr|rupees)",
        r"(?:budget|spend|have|under|within|max)\s*(?:is|of|around|about)?\s*(?:rs\.?|pkr)?\s*([\d,]+)",
    ]
    for pat in budget_patterns:
        match = re.search(pat, text)
        if match:
            raw_num = match.group(1).replace(",", "")
            if raw_num.isdigit():
                val = int(raw_num)
                if 40 <= val <= 100_000:
                    extracted_budget = val
                    break

    # Extract group size like "4 friends", "we are 4", "for 3 people", "group of 5"
    group_patterns = [
        r"(?:we\s+are|group\s+of|for|total)\s+(\d+)\s*(?:friends|people|students|persons|guys|of\s+us)?",
        r"(\d+)\s+(?:friends|people|students|persons|guys)",
        r"me\s+and\s+(\d+)\s+(?:friends|others|people|guys)",
    ]
    for idx, pat in enumerate(group_patterns):
        match = re.search(pat, text)
        if match:
            n = int(match.group(1))
            if idx == 2:
                n += 1
            if 1 <= n <= 30:
                extracted_students = n
                break
    if extracted_students is None and any(w in text for w in ["solo", "just me", "myself", "alone", "1 person"]):
        extracted_students = 1

    for pref, words in PREFERENCE_KEYWORDS.items():
        if any(re.search(rf"\b{re.escape(w)}\b", text) for w in words):
            detected_preferences.add(pref)

    for cat, words in CATEGORY_KEYWORDS.items():
        if any(re.search(rf"\b{re.escape(w)}\b", text) for w in words):
            detected_categories.add(cat)

    if any(w in text for w in ["vegetarian", "veg only", "no meat", "veggie"]):
        detected_dietary.add("Vegetarian")
    if any(w in text for w in ["high protein", "protein", "gym"]):
        detected_dietary.add("High Protein")
    if any(w in text for w in ["no dairy", "dairy free", "lactose"]):
        detected_dietary.add("No Dairy")
    if any(w in text for w in ["low spice", "mild", "not spicy", "less spicy", "non spicy"]):
        detected_dietary.add("Low Spice")

    for slug, aliases in CAFE_ALIASES.items():
        if any(alias in text for alias in aliases):
            detected_cafes.add(slug)

    tokens = [t for t in re.findall(r"[a-z0-9]+", text) if len(t) >= 3]

    return {
        "preferences": sorted(detected_preferences),
        "categories": sorted(detected_categories),
        "dietary": sorted(detected_dietary),
        "cafes": sorted(detected_cafes),
        "budget": extracted_budget,
        "students": extracted_students,
        "keywords": tokens,
    }


def _score_item(
    item: dict[str, Any],
    preferences: list[str],
    preferred_categories: list[str],
    mood_keywords: list[str],
    budget_per_student: float,
    cafe_filter_slugs: list[str],
    want_low_spice: bool,
) -> tuple[float, list[str]]:
    score = float(item["satiety_score"]) * 2.2
    reasons: list[str] = []

    item_tags = set(t.lower() for t in item["taste_tags"])
    pref_set = set(p.lower().replace(" ", "-") for p in preferences)

    matched_prefs = []
    for pref in pref_set:
        if pref in item_tags:
            score += 7.5
            matched_prefs.append(pref.replace("-", " "))
        elif pref == "spicy" and item["spice_level"] >= 2:
            score += 6.0
            matched_prefs.append("spicy")
        elif pref == "filling" and item["satiety_score"] >= 8:
            score += 6.5
            matched_prefs.append("filling")
        elif pref == "budget-saver" and item["price_pkr"] <= max(200, budget_per_student * 0.8):
            score += 5.0
            matched_prefs.append("budget-friendly")

    if matched_prefs:
        reasons.append(f"matches your {', '.join(dict.fromkeys(matched_prefs))} preference")

    if want_low_spice:
        if item["spice_level"] <= 1:
            score += 5.0
            reasons.append("mild spice profile")
        elif item["spice_level"] >= 3:
            score -= 10.0

    if preferred_categories and item["category"] in preferred_categories:
        score += 6.0
        reasons.append(f"fits {item['category']}")

    if cafe_filter_slugs and item["cafe_slug"] in cafe_filter_slugs:
        score += 8.0
        reasons.append(f"available at {item['cafe_name']}")

    haystack = f"{item['name']} {item['category']} {item['description']} {' '.join(item['taste_tags'])}".lower()
    kw_hits = [kw for kw in mood_keywords if kw in haystack and len(kw) >= 4]
    if kw_hits:
        score += min(10.0, len(kw_hits) * 3.0)

    # Value-for-money boost (satiety per 100 PKR)
    value_ratio = (item["satiety_score"] * 100.0) / max(item["price_pkr"], 60)
    score += min(8.0, value_ratio * 1.4)

    # Slight preference for substantial main food over drinks alone unless beverages requested
    if item["category"] == "Beverages & Chai" and "Beverages & Chai" not in preferred_categories and "sweet" not in pref_set:
        score -= 4.5
    if item["satiety_score"] >= 7:
        reasons.append(f"high fullness ({item['satiety_score']}/10)")

    # Price fit relative to per-student budget
    per_serving_price = item["price_pkr"] / max(1, item["servings_count"])
    if per_serving_price <= budget_per_student:
        score += 3.0

    if not reasons:
        reasons.append(f"strong value at Rs. {item['price_pkr']} ({item['serving_info']})")

    return round(score, 2), reasons


def _build_combo_for_pool(
    pool: list[dict[str, Any]],
    budget_pkr: int,
    students_count: int,
    prefer_budget_saver: bool = False,
) -> list[dict[str, Any]]:
    """
    Deterministic constrained optimizer that selects items from `pool`
    such that total_cost <= budget_pkr and servings covered aligns with students_count.
    """
    affordable = [it for it in pool if it["price_pkr"] <= budget_pkr]
    if not affordable:
        return []

    if prefer_budget_saver:
        # Prefer genuine filling meals when building a budget-saver alternative, then lowest cost per serving
        ranked = sorted(
            affordable,
            key=lambda x: (
                0 if x["satiety_score"] >= 7 else 1,
                x["price_pkr"] / max(1, x["servings_count"]),
                -x["_score"],
                x["price_pkr"],
            ),
        )
    else:
        ranked = sorted(
            affordable,
            key=lambda x: (
                -x["_score"],
                x["price_pkr"] / max(1, x["servings_count"]),
            ),
        )

    # Partition into main/filling foods vs sides/drinks for balanced meals
    main_foods = [x for x in ranked if x["satiety_score"] >= 6]
    sides_and_drinks = [x for x in ranked if x["satiety_score"] < 6]
    if prefer_budget_saver:
        substantive_mains = [x for x in ranked if x["satiety_score"] >= 7 and x["category"] != "Snacks & Sides"]
        if substantive_mains:
            main_foods = substantive_mains

    selected_counts: dict[int, int] = {}
    selected_items_map: dict[int, dict[str, Any]] = {it["id"]: it for it in affordable}
    spent = 0
    servings_covered = 0

    def try_add(it: dict[str, Any]) -> bool:
        nonlocal spent, servings_covered
        if spent + it["price_pkr"] > budget_pkr:
            return False
        selected_counts[it["id"]] = selected_counts.get(it["id"], 0) + 1
        spent += it["price_pkr"]
        servings_covered += max(1, it["servings_count"])
        return True

    # Phase 1: Ensure every student gets a primary serving if possible (variety first, then repeat top match)
    primary_pool = main_foods if main_foods else ranked

    # Pass 1a: Pick diverse top items first (up to 2-3 distinct main dishes for group variety)
    if students_count > 1:
        # Check if a group platter works great
        for it in primary_pool:
            if servings_covered >= students_count:
                break
            if it["servings_count"] >= 2 and spent + it["price_pkr"] <= budget_pkr:
                try_add(it)

        # Fill remaining servings across up to 3 distinct main items for variety
        distinct_added = 0
        for it in primary_pool:
            if servings_covered >= students_count:
                break
            if it["id"] not in selected_counts and distinct_added < 3:
                if try_add(it):
                    distinct_added += 1

    # Pass 1b: Cover remaining student servings using best-fitting affordable items
    guard = 0
    while servings_covered < students_count and guard < 40:
        guard += 1
        remaining_budget = budget_pkr - spent
        remaining_students = students_count - servings_covered
        target_per_head = remaining_budget / max(1, remaining_students)

        # Find best main item whose per-serving cost fits target_per_head, else cheapest item
        candidates = [it for it in primary_pool if it["price_pkr"] <= remaining_budget]
        if not candidates:
            candidates = [it for it in ranked if it["price_pkr"] <= remaining_budget]
        if not candidates:
            break

        best_candidate = None
        if prefer_budget_saver:
            best_candidate = min(candidates, key=lambda x: (x["price_pkr"] / max(1, x["servings_count"]), -x["_score"]))
        else:
            # Prefer items that fit nicely within target_per_head so we don't starve the last friend!
            fitting = [c for c in candidates if (c["price_pkr"] / max(1, c["servings_count"])) <= target_per_head * 1.15]
            if fitting:
                best_candidate = max(fitting, key=lambda x: x["_score"])
            else:
                best_candidate = min(candidates, key=lambda x: (x["price_pkr"] / max(1, x["servings_count"]), -x["_score"]))

        if not try_add(best_candidate):
            break

    # Phase 2: If there is meaningful leftover budget and we're not in strict budget-saver mode,
    # optionally add a complementary snack or drink (without ever exceeding budget!)
    if not prefer_budget_saver and selected_counts:
        remaining_budget = budget_pkr - spent
        if remaining_budget >= 70 and sides_and_drinks:
            # Add affordable drink/side for solo or sharing tray for groups
            for side in sides_and_drinks:
                if side["id"] not in selected_counts and side["price_pkr"] <= remaining_budget:
                    # For groups, prefer sharing sides or affordable snacks/chai
                    if students_count == 1 or side["servings_count"] >= 2 or (side["price_pkr"] * min(students_count, 2) <= remaining_budget):
                        if try_add(side):
                            remaining_budget = budget_pkr - spent
                            break
    elif prefer_budget_saver and not selected_counts and ranked:
        try_add(ranked[0])

    # Build final structured list
    results = []
    for item_id, qty in selected_counts.items():
        it = selected_items_map[item_id]
        subtotal = it["price_pkr"] * qty
        servings_total = it["servings_count"] * qty
        reason_text = "; ".join(it["_reasons"][:2]).capitalize()
        if qty > 1:
            reason_text += f" (x{qty} covers {servings_total} servings within budget)"
        results.append(
            {
                "id": it["id"],
                "cafe_id": it["cafe_id"],
                "cafe_name": it["cafe_name"],
                "cafe_slug": it["cafe_slug"],
                "name": it["name"],
                "category": it["category"],
                "price_pkr": it["price_pkr"],
                "quantity": qty,
                "subtotal_pkr": subtotal,
                "serving_info": it["serving_info"],
                "servings_covered": servings_total,
                "description": it["description"],
                "image_url": it["image_url"],
                "dietary_tags": it["dietary_tags"],
                "taste_tags": it["taste_tags"],
                "spice_level": it["spice_level"],
                "reason": reason_text,
            }
        )

    # Safety hard invariant
    assert sum(r["subtotal_pkr"] for r in results) <= budget_pkr
    return results


def recommend_meals(
    budget_pkr: int,
    students_count: int = 1,
    category: str = "All",
    preferences: list[str] | None = None,
    dietary: list[str] | None = None,
    mood_text: str = "",
) -> dict[str, Any]:
    """
    Core AI recommendation engine strictly grounded in SQLite menu items.
    Never recommends combinations exceeding `budget_pkr`.
    """
    preferences = list(preferences or [])
    dietary = list(dietary or [])

    parsed = parse_mood_intent(mood_text)

    # Merge mood-extracted signals gracefully
    effective_budget = max(0, int(budget_pkr or 0))
    if effective_budget == 0 and parsed["budget"]:
        effective_budget = parsed["budget"]

    effective_students = max(1, int(students_count or 1))
    if students_count == 1 and parsed["students"] and parsed["students"] > 1:
        effective_students = parsed["students"]

    merged_preferences = list(dict.fromkeys([p.lower() for p in preferences] + parsed["preferences"]))
    merged_dietary = list(dict.fromkeys(dietary + parsed["dietary"]))

    preferred_categories = []
    if category and category not in ("All", "All Categories", ""):
        preferred_categories.append(category)
    elif parsed["categories"]:
        preferred_categories.extend(parsed["categories"])

    all_items = _load_menu_from_db()

    # Step 1: Hard dietary filtering
    filtered = []
    for item in all_items:
        item_diet = set(d.lower() for d in item["dietary_tags"])
        if all(req.lower() in item_diet for req in merged_dietary):
            filtered.append(item)

    dietary_relaxed = False
    if not filtered:
        # Never invent items; if strict dietary intersection empty, fallback transparently
        filtered = all_items
        dietary_relaxed = True

    # Step 2: Category filtering (hard if user explicitly chose a category dropdown)
    category_relaxed = False
    if category and category not in ("All", "All Categories", ""):
        cat_matches = [it for it in filtered if it["category"].lower() == category.lower()]
        if cat_matches:
            filtered = cat_matches
        else:
            category_relaxed = True

    # Step 3: Score every candidate item
    want_low_spice = "Low Spice" in merged_dietary or "low spice" in [d.lower() for d in merged_dietary]
    budget_per_student = effective_budget / max(1, effective_students)

    scored_pool = []
    for it in filtered:
        item_copy = dict(it)
        score, reasons = _score_item(
            item_copy,
            preferences=merged_preferences,
            preferred_categories=preferred_categories,
            mood_keywords=parsed["keywords"],
            budget_per_student=budget_per_student,
            cafe_filter_slugs=parsed["cafes"],
            want_low_spice=want_low_spice,
        )
        item_copy["_score"] = score
        item_copy["_reasons"] = reasons
        scored_pool.append(item_copy)

    # Check if at least one item fits inside budget
    affordable = [it for it in scored_pool if it["price_pkr"] <= effective_budget]
    if not affordable:
        cheapest = sorted(all_items, key=lambda x: x["price_pkr"])[:3]
        min_needed = cheapest[0]["price_pkr"] if cheapest else 100
        return {
            "status": "insufficient_budget",
            "budget_pkr": effective_budget,
            "students_count": effective_students,
            "total_cost_pkr": 0,
            "remaining_pkr": effective_budget,
            "savings_pkr": effective_budget,
            "servings_covered": 0,
            "plan_title": "Budget Too Low for Selected Options",
            "summary": (
                f"No menu item fits within Rs. {effective_budget}. "
                f"The most affordable campus option starts at Rs. {min_needed} ({cheapest[0]['name']} at {cheapest[0]['cafe_name']})."
                if cheapest
                else "No matching items available."
            ),
            "items": [],
            "alternative_plan": None,
            "cheapest_suggestions": [
                {
                    "id": c["id"],
                    "name": c["name"],
                    "cafe_name": c["cafe_name"],
                    "price_pkr": c["price_pkr"],
                    "serving_info": c["serving_info"],
                    "image_url": c["image_url"],
                }
                for c in cheapest
            ],
            "parsed_intent": {
                "preferences": merged_preferences,
                "dietary": merged_dietary,
                "categories": preferred_categories,
                "students": effective_students,
            },
            "notices": ["Budget safeguard active: BachatBite never recommends meals exceeding your budget."],
        }

    # Step 4: Evaluate best single-cafe plan vs best cross-cafe mix
    cafes_in_pool: dict[str, list[dict[str, Any]]] = {}
    for it in affordable:
        cafes_in_pool.setdefault(it["cafe_slug"], []).append(it)

    best_single_plan: list[dict[str, Any]] = []
    best_single_score = -1.0

    for slug, cafe_pool in cafes_in_pool.items():
        if parsed["cafes"] and slug not in parsed["cafes"]:
            continue
        combo = _build_combo_for_pool(cafe_pool, effective_budget, effective_students, prefer_budget_saver=False)
        if not combo:
            continue
        servings = sum(c["servings_covered"] for c in combo)
        cost = sum(c["subtotal_pkr"] for c in combo)
        avg_item_score = sum(
            next((x["_score"] for x in cafe_pool if x["id"] == c["id"]), 0) * c["quantity"]
            for c in combo
        )
        # Reward full group coverage heavily, then taste score, then budget efficiency
        coverage_ratio = min(1.0, servings / max(1, effective_students))
        plan_score = (coverage_ratio * 100.0) + avg_item_score + ((effective_budget - cost) / max(1, effective_budget)) * 8.0
        if plan_score > best_single_score:
            best_single_score = plan_score
            best_single_plan = combo

    cross_cafe_plan = _build_combo_for_pool(affordable, effective_budget, effective_students, prefer_budget_saver=False)
    cross_servings = sum(c["servings_covered"] for c in cross_cafe_plan)
    single_servings = sum(c["servings_covered"] for c in best_single_plan)

    # Prefer single-cafe convenience if it covers the same or >= students, else cross-cafe mix
    if best_single_plan and (single_servings >= effective_students or single_servings >= cross_servings):
        primary_plan = best_single_plan
        cafe_names = sorted(set(c["cafe_name"] for c in primary_plan))
        plan_title = f"Best Match at {cafe_names[0]}" if len(cafe_names) == 1 else "Top Campus Match"
    else:
        primary_plan = cross_cafe_plan
        plan_title = "Smart Multi-Cafe Value Mix"

    # Build a Cheaper Budget-Saver alternative
    saver_plan = _build_combo_for_pool(affordable, effective_budget, effective_students, prefer_budget_saver=True)
    primary_cost = sum(c["subtotal_pkr"] for c in primary_plan)
    saver_cost = sum(c["subtotal_pkr"] for c in saver_plan)
    primary_ids = sorted((c["id"], c["quantity"]) for c in primary_plan)
    saver_ids = sorted((c["id"], c["quantity"]) for c in saver_plan)

    alternative = None
    if saver_plan and saver_cost < primary_cost and saver_ids != primary_ids:
        saver_servings = sum(c["servings_covered"] for c in saver_plan)
        if saver_servings >= min(effective_students, sum(c["servings_covered"] for c in primary_plan)):
            alternative = {
                "title": "Budget-Saver Alternative",
                "total_cost_pkr": saver_cost,
                "remaining_pkr": effective_budget - saver_cost,
                "extra_savings_pkr": primary_cost - saver_cost,
                "servings_covered": saver_servings,
                "items": saver_plan,
            }

    remaining_pkr = effective_budget - primary_cost
    servings_covered = sum(c["servings_covered"] for c in primary_plan)

    # Calculate savings: unspent budget + estimated savings vs typical premium campus combo
    savings_pkr = remaining_pkr
    notices = []
    if dietary_relaxed:
        notices.append("No item matched all dietary filters simultaneously; showing closest Halal campus options.")
    if category_relaxed:
        notices.append(f"No items in '{category}' matched your filters; expanded across nearby categories.")
    if servings_covered < effective_students:
        notices.append(
            f"Your budget of Rs. {effective_budget} covers {servings_covered} of {effective_students} requested servings without exceeding the limit. Consider shareable platters or raising the budget slightly for full portions."
        )

    cafe_list_str = ", ".join(sorted(set(c["cafe_name"] for c in primary_plan)))
    pref_label = ", ".join(p.replace("-", " ") for p in merged_preferences[:3]) if merged_preferences else "balanced value"
    summary = (
        f"Recommended {len(primary_plan)} item(s) from {cafe_list_str} tailored for {effective_students} "
        f"{'student' if effective_students == 1 else 'students'} seeking {pref_label}. "
        f"Total estimated cost is Rs. {primary_cost:,} out of Rs. {effective_budget:,}, keeping Rs. {remaining_pkr:,} in your pocket."
    )

    return {
        "status": "success",
        "budget_pkr": effective_budget,
        "students_count": effective_students,
        "total_cost_pkr": primary_cost,
        "remaining_pkr": remaining_pkr,
        "savings_pkr": savings_pkr,
        "per_student_cost_pkr": round(primary_cost / max(1, effective_students)),
        "servings_covered": servings_covered,
        "plan_title": plan_title,
        "summary": summary,
        "items": primary_plan,
        "alternative_plan": alternative,
        "parsed_intent": {
            "preferences": merged_preferences,
            "dietary": merged_dietary,
            "categories": preferred_categories,
            "students": effective_students,
        },
        "notices": notices,
    }


def answer_assistant_query(message: str, context: dict[str, Any] | None = None) -> dict[str, Any]:
    """
    Conversational AI Assistant strictly grounded in SQLite menu data.
    Supports price comparisons, cheaper alternatives, cafe menus, and budget meal plans.
    """
    text = (message or "").strip()
    lower = text.lower()
    context = context or {}

    if not text:
        return {
            "reply": "Hi! Tell me your budget, group size, or craving — for example: 'We are 4 friends with Rs. 1,200 wanting something spicy and filling.'",
            "suggestions": [
                "We are 4 friends with Rs. 1,200 wanting spicy & filling food",
                "Compare biryani prices across campus cafes",
                "Best solo lunch under Rs. 300",
                "Show me menu highlights at X2 Cafe",
            ],
            "items": [],
            "summary_card": None,
        }

    # Greeting
    if re.fullmatch(r"(hi|hello|hey|salam|assalam.*|yo|help)", lower):
        return {
            "reply": (
                "Assalam-o-Alaikum! I'm **BachatBite Assistant**. I can plan solo or group meals strictly within your PKR budget, "
                "compare prices across all 8 campus cafes, or suggest cheaper alternatives from verified menu data."
            ),
            "suggestions": [
                "4 friends, Rs. 1,200 budget, spicy and filling",
                "Compare zinger & shawarma prices",
                "Cheapest filling meal under Rs. 250",
                "What's on the menu at EE2 Basement Cafe?",
            ],
            "items": [],
            "summary_card": None,
        }

    all_items = _load_menu_from_db()
    parsed = parse_mood_intent(text)

    # 1. Price comparison query
    if any(w in lower for w in ["compare", "cheapest", "lowest price", "price of", "how much", "where is", "vs"]):
        food_terms = [
            "biryani", "zinger", "burger", "shawarma", "roll", "paratha", "wrap",
            "fries", "pasta", "macaroni", "chai", "coffee", "mocha", "lemonade",
            "margarita", "pulao", "daal", "sandwich", "panini", "brownie", "donut",
            "muffin", "samosa", "wings", "nuggets"
        ]
        matched_terms = [t for t in food_terms if re.search(rf"\b{re.escape(t)}\b", lower)]
        if matched_terms:
            matches = [
                it for it in all_items
                if any(
                    t in it["name"].lower() or t in it["category"].lower() or t in it["description"].lower()
                    for t in matched_terms
                )
            ]
            matches.sort(key=lambda x: x["price_pkr"])
            if matches:
                cheapest = matches[0]
                priciest = matches[-1]
                diff = priciest["price_pkr"] - cheapest["price_pkr"]
                term_label = " / ".join(matched_terms)
                lines = [
                    f"Here is the live price comparison for **{term_label}** across campus cafes (demo menu data):"
                ]
                if diff > 0:
                    lines.append(
                        f"**Best Value:** {cheapest['name']} at **{cheapest['cafe_name']}** for **Rs. {cheapest['price_pkr']}** — saving **Rs. {diff}** compared to {priciest['name']} (Rs. {priciest['price_pkr']})."
                    )
                return {
                    "reply": "\n\n".join(lines),
                    "items": [
                        {
                            "id": m["id"],
                            "name": m["name"],
                            "cafe_name": m["cafe_name"],
                            "price_pkr": m["price_pkr"],
                            "serving_info": m["serving_info"],
                            "image_url": m["image_url"],
                            "reason": f"Rs. {m['price_pkr']} at {m['cafe_name']}",
                            "quantity": 1,
                            "subtotal_pkr": m["price_pkr"],
                        }
                        for m in matches[:6]
                    ],
                    "summary_card": {
                        "label": "Cheapest Option",
                        "total_cost_pkr": cheapest["price_pkr"],
                        "savings_pkr": diff,
                    },
                    "suggestions": [
                        f"Recommend a meal under Rs. {cheapest['price_pkr'] + 100}",
                        "Show me cheaper snacks under Rs. 200",
                    ],
                }

    # 2. Cafe-specific menu query
    if parsed["cafes"] and parsed["budget"] is None and not any(w in lower for w in ["budget", "friends", "recommend", "suggest", "cheaper"]):
        target_slug = parsed["cafes"][0]
        cafe_items = [it for it in all_items if it["cafe_slug"] == target_slug]
        if cafe_items:
            cafe_name = cafe_items[0]["cafe_name"]
            return {
                "reply": f"Here are the current available items at **{cafe_name}** (illustrative demo prices):",
                "items": [
                    {
                        "id": m["id"],
                        "name": m["name"],
                        "cafe_name": m["cafe_name"],
                        "price_pkr": m["price_pkr"],
                        "serving_info": m["serving_info"],
                        "image_url": m["image_url"],
                        "reason": f"{m['category']} • {m['serving_info']}",
                        "quantity": 1,
                        "subtotal_pkr": m["price_pkr"],
                    }
                    for m in cafe_items
                ],
                "summary_card": None,
                "suggestions": [
                    f"Best meal under Rs. 300 at {cafe_name}",
                    "Compare biryani prices across campus",
                ],
            }

    # 3. Cheaper alternative query
    is_cheaper_req = any(w in lower for w in ["cheaper", "alternative", "less expensive", "too costly", "lower budget", "save more"])
    budget = parsed["budget"] or int(context.get("last_budget") or 400)
    students = parsed["students"] or int(context.get("last_students") or 1)
    if is_cheaper_req and parsed["budget"] is None:
        budget = max(120, int(budget * 0.75))

    # 4. Run full recommendation engine grounded in DB
    prefs = list(parsed["preferences"])
    if is_cheaper_req and "budget-saver" not in prefs:
        prefs.append("budget-saver")

    cat = parsed["categories"][0] if len(parsed["categories"]) == 1 else "All"
    rec = recommend_meals(
        budget_pkr=budget,
        students_count=students,
        category=cat,
        preferences=prefs,
        dietary=parsed["dietary"],
        mood_text=text,
    )

    if rec["status"] == "insufficient_budget":
        return {
            "reply": rec["summary"],
            "items": rec.get("cheapest_suggestions", []),
            "summary_card": {
                "budget_pkr": rec["budget_pkr"],
                "total_cost_pkr": 0,
                "remaining_pkr": rec["budget_pkr"],
            },
            "suggestions": [
                "Show cheapest meals under Rs. 200",
                "Solo snack under Rs. 150",
            ],
        }

    alt = rec.get("alternative_plan")
    reply_parts = [rec["summary"]]
    if alt:
        reply_parts.append(
            f"**Cheaper Alternative:** {alt['title']} costs **Rs. {alt['total_cost_pkr']:,}** (saves an extra **Rs. {alt['extra_savings_pkr']:,}**)."
        )

    return {
        "reply": "\n\n".join(reply_parts),
        "items": rec["items"],
        "summary_card": {
            "budget_pkr": rec["budget_pkr"],
            "total_cost_pkr": rec["total_cost_pkr"],
            "remaining_pkr": rec["remaining_pkr"],
            "savings_pkr": rec["savings_pkr"],
            "students_count": rec["students_count"],
        },
        "context": {
            "last_budget": rec["budget_pkr"],
            "last_students": rec["students_count"],
        },
        "suggestions": [
            "Give me a cheaper alternative",
            "Compare zinger burger prices",
            f"What if our budget was Rs. {max(150, rec['budget_pkr'] - 200)}?",
        ],
    }
