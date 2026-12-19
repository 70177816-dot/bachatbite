import os
import tempfile
import threading
import time
import unittest
from pathlib import Path

import requests
import uvicorn

# Isolate test database before importing app modules
_TEST_DB = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
_TEST_DB.close()
os.environ["BACHATBITE_DB_PATH"] = _TEST_DB.name

from app.main import app  # noqa: E402
from app.database import init_db, db_session  # noqa: E402
from app.recommender import recommend_meals, answer_assistant_query  # noqa: E402


class BachatBiteTestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()
        cls.port = 8765
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        config = uvicorn.Config(app, host="127.0.0.1", port=cls.port, log_level="warning")
        cls.server = uvicorn.Server(config)
        cls.thread = threading.Thread(target=cls.server.run, daemon=True)
        cls.thread.start()

        # Wait until server responds
        for _ in range(40):
            try:
                r = requests.get(f"{cls.base_url}/api/health", timeout=1)
                if r.status_code == 200:
                    break
            except Exception:
                time.sleep(0.15)
        else:
            raise RuntimeError("Test server did not start in time.")

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit = True
        cls.thread.join(timeout=3)
        try:
            Path(_TEST_DB.name).unlink(missing_ok=True)
        except Exception:
            pass

    def test_all_pages_return_200(self):
        pages = ["/", "/find-food", "/cafes", "/menu", "/how-it-works", "/about", "/contact", "/signin", "/signup"]
        for path in pages:
            resp = requests.get(f"{self.base_url}{path}", timeout=5)
            self.assertEqual(resp.status_code, 200, f"Page {path} failed with {resp.status_code}")

    def test_all_static_images_load(self):
        expected_images = [
            "logo.svg",
            "hero-campus-feast.webp",
            "food-biryani.webp",
            "food-burger.webp",
            "food-roll.webp",
            "food-fries.webp",
            "food-dessert.webp",
            "food-pasta.webp",
            "food-chai.webp",
            "food-drinks.webp",
            "food-sandwich.webp",
            "food-wings.webp",
            "food-samosa.webp",
            "cafe-modern-campus.webp",
            "cafe-outdoor-lounge.webp",
            "cafe-garden-study.webp",
            "cafe-basement-lounge.webp",
        ]
        for img in expected_images:
            resp = requests.get(f"{self.base_url}/static/images/{img}", timeout=5)
            self.assertEqual(resp.status_code, 200, f"Image {img} missing or failed to load")
            self.assertGreater(len(resp.content), 200)

    def test_all_8_cafes_seeded(self):
        resp = requests.get(f"{self.base_url}/api/cafes", timeout=5)
        self.assertEqual(resp.status_code, 200)
        names = {c["name"] for c in resp.json()["cafes"]}
        expected = {
            "Main Cafeteria",
            "EE2 Basement Cafe",
            "FAHS Cafeteria",
            "SOCA Basement Cafe",
            "X2 Cafe",
            "ULTH Cafe",
            "Lavender Cafe",
            "Cafe Upstairs",
            "Gloria Jean's Coffees (UOL)",
        }
        self.assertEqual(names, expected)

    def test_budget_invariant_individual_and_group(self):
        test_cases = [
            (150, 1, "All", ["Budget Saver"], ["Halal"], "quick snack"),
            (350, 1, "Desi & Rice", ["Spicy", "Filling"], ["Halal"], "spicy biryani lunch"),
            (1200, 4, "All", ["Spicy", "Filling"], ["Halal"], "We are 4 friends. Our total budget is Rs. 1,200. We want something spicy and filling."),
            (2000, 6, "Fast Food", ["Crispy", "Cheesy"], ["Halal"], "6 students craving burgers and fries"),
            (500, 2, "All", ["Light"], ["Vegetarian"], "vegetarian lunch for 2"),
            (50, 1, "All", [], [], "anything"),
        ]
        for budget, students, cat, prefs, diet, mood in test_cases:
            res = recommend_meals(budget, students, cat, prefs, diet, mood)
            self.assertLessEqual(res["total_cost_pkr"], budget, f"Budget exceeded for {budget}: {res['total_cost_pkr']}")
            self.assertEqual(res["remaining_pkr"], budget - res["total_cost_pkr"])
            if res.get("alternative_plan"):
                self.assertLessEqual(res["alternative_plan"]["total_cost_pkr"], budget)

    def test_insufficient_budget_graceful(self):
        res = recommend_meals(budget_pkr=50, students_count=2, mood_text="zinger burger")
        self.assertEqual(res["status"], "insufficient_budget")
        self.assertEqual(res["total_cost_pkr"], 0)
        self.assertEqual(len(res["items"]), 0)
        self.assertGreater(len(res["cheapest_suggestions"]), 0)

    def test_assistant_strictly_uses_db_items(self):
        with db_session() as conn:
            db_names = {r["name"] for r in conn.execute("SELECT name FROM menu_items").fetchall()}

        for query in [
            "We are 4 friends with Rs. 1,200 wanting spicy and filling food",
            "Compare biryani prices across cafes",
            "Compare zinger & shawarma prices",
            "Give me a cheaper alternative under Rs. 250",
            "What is on the menu at X2 Cafe?",
        ]:
            resp = requests.post(
                f"{self.base_url}/api/assistant/chat",
                json={"message": query},
                timeout=5,
            )
            self.assertEqual(resp.status_code, 200)
            payload = resp.json()
            for item in payload.get("items", []):
                self.assertIn(item["name"], db_names, f"Assistant invented item: {item['name']}")
            sc = payload.get("summary_card")
            if sc and "budget_pkr" in sc:
                self.assertLessEqual(sc["total_cost_pkr"], sc["budget_pkr"])

    def test_menu_search_and_filters(self):
        resp = requests.get(f"{self.base_url}/api/menu?q=biryani&max_price=300", timeout=5)
        self.assertEqual(resp.status_code, 200)
        items = resp.json()["items"]
        self.assertGreater(len(items), 0)
        for it in items:
            self.assertLessEqual(it["price_pkr"], 300)

    def test_auth_favorites_saved_cafes_and_dashboard_persistence(self):
        s = requests.Session()
        # Unauthenticated dashboard redirects
        dash_anon = s.get(f"{self.base_url}/dashboard", allow_redirects=False, timeout=5)
        self.assertEqual(dash_anon.status_code, 302)

        # Sign up new user
        signup = s.post(
            f"{self.base_url}/api/auth/signup",
            json={
                "full_name": "Bilal Ahmed",
                "email": "bilal.test@uol.student.demo",
                "password": "Password123!",
                "department": "BS AI",
                "default_budget": 800,
            },
            timeout=5,
        )
        self.assertEqual(signup.status_code, 200)

        # Run a recommendation while signed in -> persists to history
        rec = s.post(
            f"{self.base_url}/api/recommend",
            json={
                "budget_pkr": 1200,
                "students_count": 4,
                "category": "All",
                "preferences": ["Spicy", "Filling"],
                "dietary": ["Halal"],
                "mood_text": "We are 4 friends. Our total budget is Rs. 1,200. We want something spicy and filling.",
            },
            timeout=5,
        )
        self.assertEqual(rec.status_code, 200)
        rec_data = rec.json()
        self.assertEqual(rec_data["status"], "success")
        self.assertLessEqual(rec_data["total_cost_pkr"], 1200)
        self.assertIsNotNone(rec_data["saved_history_id"])

        # Toggle favorite item & saved cafe
        first_item_id = rec_data["items"][0]["id"]
        fav = s.post(f"{self.base_url}/api/favorites/toggle", json={"menu_item_id": first_item_id}, timeout=5)
        self.assertEqual(fav.status_code, 200)
        self.assertTrue(fav.json()["is_favorite"])

        cafe_toggle = s.post(f"{self.base_url}/api/saved-cafes/toggle", json={"cafe_id": 1}, timeout=5)
        self.assertEqual(cafe_toggle.status_code, 200)
        self.assertTrue(cafe_toggle.json()["is_saved"])

        # Verify dashboard API & HTML page
        dash_api = s.get(f"{self.base_url}/api/dashboard", timeout=5)
        self.assertEqual(dash_api.status_code, 200)
        d = dash_api.json()
        self.assertEqual(len(d["history"]), 1)
        self.assertEqual(len(d["favorites"]), 1)
        self.assertEqual(len(d["saved_cafes"]), 1)

        dash_page = s.get(f"{self.base_url}/dashboard", timeout=5)
        self.assertEqual(dash_page.status_code, 200)
        self.assertIn("Bilal Ahmed", dash_page.text)

        # Update default budget via dashboard API
        upd = s.post(f"{self.base_url}/api/profile/budget", json={"default_budget": 950}, timeout=5)
        self.assertEqual(upd.status_code, 200)
        self.assertEqual(upd.json()["default_budget"], 950)

    def test_contact_form_validation_and_submit(self):
        bad = requests.post(
            f"{self.base_url}/api/contact",
            json={"name": "A", "email": "bad", "topic": "Test", "message": "hi"},
            timeout=5,
        )
        self.assertEqual(bad.status_code, 400)

        good = requests.post(
            f"{self.base_url}/api/contact",
            json={
                "name": "Zara Malik",
                "email": "zara@example.com",
                "topic": "Menu Price Update",
                "message": "X2 Cafe shawarma combo price was updated this week.",
            },
            timeout=5,
        )
        self.assertEqual(good.status_code, 200)


if __name__ == "__main__":
    unittest.main()
