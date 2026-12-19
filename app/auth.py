import os
import secrets
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer
from starlette.requests import Request
from starlette.responses import Response

from app.database import db_session, hash_password, verify_password

SECRET_KEY = os.environ.get("BACHATBITE_SECRET_KEY", "bachatbite-campus-dev-secret-2026-uol")
SESSION_COOKIE_NAME = "bachatbite_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 7  # 7 days

_serializer = URLSafeTimedSerializer(SECRET_KEY, salt="bachatbite-auth")


def create_session_token(user_id: int, email: str) -> str:
    return _serializer.dumps({"uid": user_id, "email": email, "nonce": secrets.token_hex(4)})


def read_session_token(token: str) -> dict | None:
    try:
        data = _serializer.loads(token, max_age=SESSION_MAX_AGE)
        if isinstance(data, dict) and "uid" in data:
            return data
    except (BadSignature, SignatureExpired):
        return None
    return None


def set_auth_cookie(response: Response, user_id: int, email: str) -> None:
    token = create_session_token(user_id, email)
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE,
        httponly=True,
        samesite="lax",
        path="/",
    )


def clear_auth_cookie(response: Response) -> None:
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")


def get_current_user(request: Request) -> dict | None:
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return None
    payload = read_session_token(token)
    if not payload:
        return None
    with db_session() as conn:
        row = conn.execute(
            "SELECT id, full_name, email, department, default_budget, created_at FROM users WHERE id = ?",
            (payload["uid"],),
        ).fetchone()
        if not row:
            return None
        return dict(row)


def authenticate_user(email: str, password: str) -> dict | None:
    normalized = email.strip().lower()
    with db_session() as conn:
        row = conn.execute(
            "SELECT id, full_name, email, password_hash, department, default_budget, created_at FROM users WHERE lower(email) = ?",
            (normalized,),
        ).fetchone()
        if not row:
            return None
        if not verify_password(password, row["password_hash"]):
            return None
        user = dict(row)
        user.pop("password_hash", None)
        return user


def register_user(full_name: str, email: str, password: str, department: str = "Computer Science", default_budget: int = 500) -> tuple[dict | None, str | None]:
    normalized = email.strip().lower()
    clean_name = " ".join(full_name.strip().split())
    if len(clean_name) < 2:
        return None, "Please enter your full name (at least 2 characters)."
    if "@" not in normalized or "." not in normalized.split("@")[-1]:
        return None, "Please enter a valid email address."
    if len(password) < 6:
        return None, "Password must be at least 6 characters long."

    with db_session() as conn:
        existing = conn.execute("SELECT id FROM users WHERE lower(email) = ?", (normalized,)).fetchone()
        if existing:
            return None, "An account with this email already exists. Please sign in instead."

        pw_hash = hash_password(password)
        cur = conn.execute(
            """
            INSERT INTO users (full_name, email, password_hash, department, default_budget)
            VALUES (?, ?, ?, ?, ?)
            """,
            (clean_name, normalized, pw_hash, department.strip() or "University Student", max(100, int(default_budget or 500))),
        )
        user_id = cur.lastrowid
        row = conn.execute(
            "SELECT id, full_name, email, department, default_budget, created_at FROM users WHERE id = ?",
            (user_id,),
        ).fetchone()
        return dict(row), None
