import os
import requests
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import db
from app.auth import create_session_token, encrypt_token

router = APIRouter(prefix="/api/auth", tags=["mobile-auth"])

GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")
META_APP_ID = os.getenv("META_APP_ID", "")
META_APP_SECRET = os.getenv("META_APP_SECRET", "")


class GoogleMobilePayload(BaseModel):
    server_auth_code: str


class FacebookMobilePayload(BaseModel):
    access_token: str


def _upsert_social_user(email: str, full_name: str | None, provider: str, provider_uid: str) -> dict:
    email_clean = email.lower().strip()
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id, email, full_name FROM users WHERE email = %s", (email_clean,))
        row = cur.fetchone()
        if row:
            user = dict(row)
        else:
            cur.execute(
                """
                INSERT INTO users (email, full_name, auth_provider, provider_user_id)
                VALUES (%s, %s, %s, %s)
                RETURNING id, email, full_name
                """,
                (email_clean, full_name, provider, provider_uid),
            )
            user = dict(cur.fetchone())
        conn.commit()
    return user


@router.post("/google-mobile")
def google_mobile_login(req: GoogleMobilePayload):
    if not GOOGLE_CLIENT_ID or not GOOGLE_CLIENT_SECRET:
        raise HTTPException(status_code=500, detail="GOOGLE_CLIENT_ID/SECRET not configured in .env")

    # Exchange mobile serverAuthCode for access_token + refresh_token
    tok = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "code": req.server_auth_code,
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "grant_type": "authorization_code",
            "redirect_uri": "",
        },
        timeout=20,
    ).json()
    if "access_token" not in tok:
        raise HTTPException(status_code=400, detail=f"Google token exchange failed: {tok}")

    # Get Google profile
    profile = requests.get(
        "https://www.googleapis.com/oauth2/v2/userinfo",
        headers={"Authorization": f"Bearer {tok['access_token']}"},
        timeout=20,
    ).json()
    email = profile.get("email")
    if not email:
        raise HTTPException(status_code=400, detail="Could not read Google email")

    user = _upsert_social_user(email, profile.get("name"), "google", str(profile.get("id", "")))

    # Fetch user's YouTube channel & save encrypted tokens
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
            (user["id"], ch_id, ch_name, encrypt_token(tok["access_token"]), encrypt_token(tok.get("refresh_token"))),
        )
        conn.commit()

    jwt_token = create_session_token(user["id"], user["email"])
    return {"ok": True, "token": jwt_token, "user": user}


@router.post("/facebook-mobile")
def facebook_mobile_login(req: FacebookMobilePayload):
    if not META_APP_ID or not META_APP_SECRET:
        raise HTTPException(status_code=500, detail="META_APP_ID/SECRET not configured in .env")

    # 1. Exchange short-lived SDK token -> long-lived user token
    long_tok = requests.get(
        "https://graph.facebook.com/v21.0/oauth/access_token",
        params={
            "grant_type": "fb_exchange_token",
            "client_id": META_APP_ID,
            "client_secret": META_APP_SECRET,
            "fb_exchange_token": req.access_token,
        },
        timeout=20,
    ).json().get("access_token", req.access_token)

    # 2. Get Facebook user profile
    me = requests.get(
        "https://graph.facebook.com/v21.0/me",
        params={"fields": "id,name,email", "access_token": long_tok},
        timeout=20,
    ).json()
    if "id" not in me:
        raise HTTPException(status_code=400, detail=f"Facebook login failed: {me}")

    email = me.get("email") or f"fb_{me['id']}@facebook.local"
    user = _upsert_social_user(email, me.get("name"), "facebook", str(me["id"]))

    # 3. Fetch Pages + linked IG Business accounts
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
                (user["id"], p["id"], p["name"], encrypt_token(p["access_token"])),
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
                    (user["id"], ig["id"], ig.get("username", p["name"]), encrypt_token(p["access_token"])),
                )
        conn.commit()

    jwt_token = create_session_token(user["id"], user["email"])
    return {"ok": True, "token": jwt_token, "user": user, "pages_linked": len(pages)}
