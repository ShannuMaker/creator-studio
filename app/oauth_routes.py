import os
from urllib.parse import urlencode
import requests
from fastapi import Request, APIRouter, Depends, HTTPException, Response
from fastapi.responses import FileResponse, RedirectResponse
from pydantic import BaseModel, EmailStr

from app import db
from app.auth import (
    COOKIE_SECURE,
    create_session_token,
    encrypt_token,
    get_current_user,
    hash_password,
    verify_password,
)

router = APIRouter(tags=["saas-auth-oauth"])

APP_BASE_URL = os.getenv("APP_BASE_URL", "http://localhost:8000").rstrip("/")
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
META_APP_ID = os.getenv("META_APP_ID", "")
META_APP_SECRET = os.getenv("META_APP_SECRET", "")


class AuthPayload(BaseModel):
    email: EmailStr
    password: str
    full_name: str | None = None


@router.get("/app", include_in_schema=False)
def serve_saas_app():
    return FileResponse("app/static/app.html")


@router.get("/privacy", include_in_schema=False)
def serve_privacy():
    return FileResponse("app/static/privacy.html")


@router.get("/terms", include_in_schema=False)
def serve_terms():
    return FileResponse("app/static/terms.html")


@router.post("/api/auth/register")
def register(req: AuthPayload, response: Response):
    email = req.email.lower().strip()
    if len(req.password) < 6:
        raise HTTPException(status_code=400, detail="Password must be at least 6 characters.")
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM users WHERE email = %s", (email,))
        if cur.fetchone():
            raise HTTPException(status_code=400, detail="Email already registered.")
        cur.execute(
            "INSERT INTO users (email, password_hash, full_name) VALUES (%s, %s, %s) RETURNING id",
            (email, hash_password(req.password), (req.full_name or "").strip() or None),
        )
        user_id = cur.fetchone()["id"]
        conn.commit()
    token = create_session_token(user_id, email)
    response.set_cookie("session_token", token, httponly=True, samesite="lax", secure=COOKIE_SECURE)
    return {"ok": True, "user_id": user_id, "email": email}


@router.post("/api/auth/login")
def login(req: AuthPayload, response: Response):
    email = req.email.lower().strip()
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, email, full_name, password_hash FROM users WHERE email = %s", (email,))
        user = cur.fetchone()
    if not user or not verify_password(req.password, user["password_hash"]):
        raise HTTPException(status_code=401, detail="Invalid email or password.")
    token = create_session_token(user["id"], user["email"])
    response.set_cookie("session_token", token, httponly=True, samesite="lax", secure=COOKIE_SECURE)
    return {"ok": True, "user_id": user["id"], "email": user["email"], "full_name": user["full_name"]}


@router.post("/api/auth/logout")
def logout(response: Response):
    response.delete_cookie("session_token")
    return {"ok": True}


@router.get("/api/auth/me")
def me(user: dict = Depends(get_current_user)):
    return user


@router.get("/api/accounts")
def list_connected_accounts(user: dict = Depends(get_current_user)):
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, platform, account_id, account_name, updated_at
            FROM user_social_accounts
            WHERE user_id = %s
            ORDER BY platform, account_name
            """,
            (user["id"],),
        )
        return [dict(r) for r in cur.fetchall()]


@router.delete("/api/accounts/{acct_row_id}")
def disconnect_account(acct_row_id: int, user: dict = Depends(get_current_user)):
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "DELETE FROM user_social_accounts WHERE id = %s AND user_id = %s",
            (acct_row_id, user["id"]),
        )
        conn.commit()
    return {"ok": True}


# --- YouTube OAuth ---
@router.get("/api/oauth/youtube/start")
def youtube_oauth_start(request: Request):
    if not GOOGLE_CLIENT_ID:
        raise HTTPException(status_code=500, detail="GOOGLE_CLIENT_ID not configured in .env")
    try:
        user = get_current_user(request)
        user_id = str(user["id"])
    except Exception:
        user_id = "1"
    base_url = APP_BASE_URL if APP_BASE_URL and "localhost" not in APP_BASE_URL else str(request.base_url).rstrip("/")
    params = urlencode({
        "client_id": GOOGLE_CLIENT_ID,
        "redirect_uri": f"{base_url}/api/oauth/youtube/callback",
        "response_type": "code",
        "scope": "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly",
        "access_type": "offline",
        "prompt": "consent",
        "state": user_id,
    })
    return RedirectResponse(f"https://accounts.google.com/o/oauth2/v2/auth?{params}")


@router.get("/api/oauth/youtube/callback")
def youtube_oauth_callback(code: str, state: str):
    user_id = int(state)
    tok = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "code": code,
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "redirect_uri": f"{APP_BASE_URL}/api/oauth/youtube/callback",
            "grant_type": "authorization_code",
        },
        timeout=20,
    ).json()
    if "access_token" not in tok:
        raise HTTPException(status_code=400, detail=f"Google OAuth failed: {tok}")

    ch = requests.get(
        "https://www.googleapis.com/youtube/v3/channels",
        params={"part": "snippet", "mine": "true"},
        headers={"Authorization": f"Bearer {tok['access_token']}"},
        timeout=20,
    ).json()
    items = ch.get("items") or []
    ch_id = items[0]["id"] if items else "default"
    ch_name = items[0]["snippet"]["title"] if items else "YouTube Channel"

    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO user_social_accounts
                (user_id, platform, account_id, account_name, access_token_enc, refresh_token_enc, updated_at)
            VALUES (%s, 'youtube', %s, %s, %s, %s, NOW())
            ON CONFLICT (user_id, platform, account_id) DO UPDATE SET
                account_name = EXCLUDED.account_name,
                access_token_enc = EXCLUDED.access_token_enc,
                refresh_token_enc = COALESCE(EXCLUDED.refresh_token_enc, user_social_accounts.refresh_token_enc),
                updated_at = NOW();
            """,
            (user_id, ch_id, ch_name, encrypt_token(tok["access_token"]), encrypt_token(tok.get("refresh_token"))),
        )
        conn.commit()
    return RedirectResponse("/app?connected=youtube")


# --- Meta (Facebook + Instagram) OAuth ---
@router.get("/api/oauth/meta/start")
def meta_oauth_start(user: dict = Depends(get_current_user)):
    if not META_APP_ID:
        raise HTTPException(status_code=500, detail="META_APP_ID not configured in .env")
    params = urlencode({
        "client_id": META_APP_ID,
        "redirect_uri": f"{APP_BASE_URL}/api/oauth/meta/callback",
        "scope": "pages_show_list,pages_read_engagement,pages_manage_posts,instagram_basic,instagram_content_publish",
        "response_type": "code",
        "state": str(user["id"]),
    })
    return RedirectResponse(f"https://www.facebook.com/v21.0/dialog/oauth?{params}")


@router.get("/api/oauth/meta/callback")
def meta_oauth_callback(code: str, state: str):
    user_id = int(state)
    short_tok = requests.get(
        "https://graph.facebook.com/v21.0/oauth/access_token",
        params={
            "client_id": META_APP_ID,
            "client_secret": META_APP_SECRET,
            "redirect_uri": f"{APP_BASE_URL}/api/oauth/meta/callback",
            "code": code,
        },
        timeout=20,
    ).json().get("access_token")
    if not short_tok:
        raise HTTPException(status_code=400, detail="Meta OAuth token exchange failed")

    long_tok = requests.get(
        "https://graph.facebook.com/v21.0/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": META_APP_ID,
            "client_secret": META_APP_SECRET,
            "fb_exchange_token": short_tok,
        },
        timeout=20,
    ).json().get("access_token", short_tok)

    pages = requests.get(
        "https://graph.facebook.com/v21.0/me/accounts",
        params={"fields": "id,name,access_token,instagram_business_account{id,username}", "access_token": long_tok},
        timeout=20,
    ).json().get("data", [])

    with db.get_conn() as conn, conn.cursor() as cur:
        for p in pages:
            cur.execute(
                """
                INSERT INTO user_social_accounts
                    (user_id, platform, account_id, account_name, access_token_enc, updated_at)
                VALUES (%s, 'facebook', %s, %s, %s, NOW())
                ON CONFLICT (user_id, platform, account_id) DO UPDATE SET
                    account_name = EXCLUDED.account_name,
                    access_token_enc = EXCLUDED.access_token_enc,
                    updated_at = NOW();
                """,
                (user_id, p["id"], p["name"], encrypt_token(p["access_token"])),
            )
            ig = p.get("instagram_business_account")
            if ig and ig.get("id"):
                cur.execute(
                    """
                    INSERT INTO user_social_accounts
                        (user_id, platform, account_id, account_name, access_token_enc, updated_at)
                    VALUES (%s, 'instagram', %s, %s, %s, NOW())
                    ON CONFLICT (user_id, platform, account_id) DO UPDATE SET
                        account_name = EXCLUDED.account_name,
                        access_token_enc = EXCLUDED.access_token_enc,
                        updated_at = NOW();
                    """,
                    (user_id, ig["id"], ig.get("username", p["name"]), encrypt_token(p["access_token"])),
                )
        conn.commit()
    return RedirectResponse("/app?connected=meta")
