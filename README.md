# BachatBite — Your Budget, Your Bite!

AI-powered campus food recommendation and budget optimization platform built for students navigating campus dining.

> **Positioning Notice:** BachatBite is an independent student-developed platform designed for the University of Lahore campus food ecosystem and is **not** an officially owned, endorsed, or operated University of Lahore website. Listed cafe menus and PKR prices are illustrative demo data.

## Features

- **Homepage:** Brand hero, 4-step workflow, platform benefits, featured campus cafes, and call to action.
- **AI Food Recommendation Engine (`/find-food`):** Recommends solo and group meals (`1–30` students) across 8 campus cafes using natural-language food mood parsing, dietary filtering, preference matching, and a strict budget cap (`total_cost <= budget_pkr`), plus a Budget-Saver alternative.
- **Explore Cafes (`/cafes`):** Directory covering Main Cafeteria, EE2 Basement Cafe, FAHS Cafeteria, SOCA Basement Cafe, X2 Cafe, ULTH Cafe, Lavender Cafe, and Cafe Upstairs.
- **Menu Explorer (`/menu`):** Real-time search, category, cafe, dietary label, sort, and max-price slider filters.
- **BachatBite Assistant:** Floating conversational AI assistant grounded strictly in SQLite menu records for meal recommendations, price comparisons across cafes, and cheaper alternatives.
- **Authentication & User Dashboard (`/signin`, `/signup`, `/dashboard`):** Persistent accounts storing previous AI recommendations, favourite meals, saved cafes, and cumulative PKR budget history.

## Tech Stack

- **Backend:** Python 3.14, Starlette, Uvicorn, SQLite (`bachatbite.db`), Jinja2, `itsdangerous` signed session cookies, PBKDF2 password hashing.
- **Frontend:** Responsive semantic HTML5, custom CSS design system (`#F28B20`, `#542713`, `#FFF4DF`, `#F6C453`, `#FFFFFF`), modular vanilla ES6+.

## Running Locally

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload
```

Open `http://127.0.0.1:8000` in your browser.

### Demo Student Account

- **Email:** `student@bachatbite.demo`
- **Password:** `Bachat123!`

## Running Tests

```bash
python -m unittest discover -s tests -v
```
