import os
from datetime import datetime, timedelta, timezone
from fastapi import Cookie, Header, HTTPException
from passlib.context import CryptContext
from cryptography.fernet import Fernet
import jwt

from app import db

pwd_ctx = CryptContext(schemes=["bcrypt"], deprecated="auto")
JWT_SECRET = os.getenv("JWT_SECRET", "change-me-in-prod")
JWT_ALGO = "HS256"
COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"


def _get_fernet() -> Fernet:
    key = os.getenv("TOKEN_ENCRYPTION_KEY", "").strip()
    if not key:
        raise RuntimeError("TOKEN_ENCRYPTION_KEY is not set in .env")
    return Fernet(key.encode())


def hash_password(pw: str) -> str:
    return pwd_ctx.hash(pw)


def verify_password(pw: str, hashed: str) -> bool:
    return pwd_ctx.verify(pw, hashed)


def encrypt_token(raw: str | None) -> str | None:
    return _get_fernet().encrypt(raw.encode()).decode() if raw else None


def decrypt_token(enc: str | None) -> str | None:
    return _get_fernet().decrypt(enc.encode()).decode() if enc else None


def create_session_token(user_id: int, email: str) -> str:
    payload = {
        "sub": str(user_id),
        "email": email,
        "exp": datetime.now(timezone.utc) + timedelta(days=30),
    }
    return jwt.encode(payload, JWT_SECRET, algorithm=JWT_ALGO)


def get_current_user(
    session_token: str | None = Cookie(default=None),
    authorization: str | None = Header(default=None),
) -> dict:
    raw_token = None
    if authorization and authorization.lower().startswith("bearer "):
        raw_token = authorization.split(" ", 1)[1].strip()
    elif session_token:
        raw_token = session_token

    if not raw_token:
        raise HTTPException(status_code=401, detail="Not authenticated")

    try:
        data = jwt.decode(raw_token, JWT_SECRET, algorithms=[JWT_ALGO])
        user_id = int(data["sub"])
    except Exception:
        raise HTTPException(status_code=401, detail="Invalid or expired token")

    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, email, full_name FROM users WHERE id = %s", (user_id,))
        user = cur.fetchone()
    if not user:
        raise HTTPException(status_code=401, detail="User not found")
    return dict(user)
