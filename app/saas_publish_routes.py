import os
import time
from pathlib import Path
import requests
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app import db, meta_reels
from app.auth import decrypt_token, encrypt_token, get_current_user

router = APIRouter(prefix="/api/saas", tags=["saas-publish"])

UPLOAD_DIR = Path("output/user_uploads")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "")
GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "")


def _get_user_account(user_id: int, acct_row_id: int, expected_platform: str) -> dict:
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, platform, account_id, account_name, access_token_enc, refresh_token_enc
            FROM user_social_accounts
            WHERE id = %s AND user_id = %s AND platform = %s
            """,
            (acct_row_id, user_id, expected_platform),
        )
        row = cur.fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"Connected {expected_platform} account not found.")
    return dict(row)


def _refresh_youtube_token(acct: dict) -> str:
    refresh_tok = decrypt_token(acct.get("refresh_token_enc"))
    if not refresh_tok:
        return decrypt_token(acct["access_token_enc"])
    r = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": GOOGLE_CLIENT_ID,
            "client_secret": GOOGLE_CLIENT_SECRET,
            "refresh_token": refresh_tok,
            "grant_type": "refresh_token",
        },
        timeout=20,
    )
    if not r.ok:
        raise HTTPException(status_code=401, detail=f"YouTube token refresh failed: {r.text}")
    new_access = r.json()["access_token"]
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE user_social_accounts SET access_token_enc = %s, updated_at = NOW() WHERE id = %s",
            (encrypt_token(new_access), acct["id"]),
        )
        conn.commit()
    return new_access


def _upload_to_youtube(access_token: str, video_path: str, title: str, description: str, privacy: str = "public") -> dict:
    file_size = os.path.getsize(video_path)
    init_resp = requests.post(
        "https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status",
        headers={
            "Authorization": f"Bearer {access_token}",
            "Content-Type": "application/json; charset=UTF-8",
            "X-Upload-Content-Length": str(file_size),
            "X-Upload-Content-Type": "video/mp4",
        },
        json={
            "snippet": {"title": title[:100], "description": description[:5000], "categoryId": "22"},
            "status": {"privacyStatus": privacy},
        },
        timeout=30,
    )
    if not init_resp.ok:
        raise HTTPException(status_code=502, detail=f"YouTube init failed: {init_resp.text}")
    upload_url = init_resp.headers["Location"]

    with open(video_path, "rb") as fp:
        up_resp = requests.put(
            upload_url,
            headers={"Content-Type": "video/mp4", "Content-Length": str(file_size)},
            data=fp,
            timeout=600,
        )
    if not up_resp.ok:
        raise HTTPException(status_code=502, detail=f"YouTube upload failed: {up_resp.text}")
    return up_resp.json()


@router.post("/publish")
async def publish_uploaded_video(
    video: UploadFile = File(...),
    title: str = Form(...),
    caption: str = Form(""),
    youtube_account_id: int | None = Form(None),
    facebook_account_id: int | None = Form(None),
    instagram_account_id: int | None = Form(None),
    privacy: str = Form("public"),
    user: dict = Depends(get_current_user),
):
    if not any([youtube_account_id, facebook_account_id, instagram_account_id]):
        raise HTTPException(status_code=400, detail="Select at least one destination (YouTube, Facebook, or Instagram).")

    ts = int(time.time())
    ext = Path(video.filename or "video.mp4").suffix.lower() or ".mp4"
    saved_path = UPLOAD_DIR / f"u{user['id']}_{ts}{ext}"
    with open(saved_path, "wb") as fp:
        while chunk := await video.read(1024 * 1024):
            fp.write(chunk)

    reels_mp4 = meta_reels.ensure_reels_mp4(str(saved_path))
    results = {}

    if youtube_account_id:
        yt_acct = _get_user_account(user["id"], youtube_account_id, "youtube")
        yt_token = _refresh_youtube_token(yt_acct)
        yt_res = _upload_to_youtube(yt_token, reels_mp4, title, caption or title, privacy=privacy)
        results["youtube"] = {"video_id": yt_res.get("id")}

    if facebook_account_id:
        fb_acct = _get_user_account(user["id"], facebook_account_id, "facebook")
        fb_token = decrypt_token(fb_acct["access_token_enc"])
        results["facebook"] = meta_reels.publish_facebook_reel(
            page_id=fb_acct["account_id"],
            page_access_token=fb_token,
            video_path=reels_mp4,
            description=caption or title,
        )

    if instagram_account_id:
        ig_acct = _get_user_account(user["id"], instagram_account_id, "instagram")
        ig_token = decrypt_token(ig_acct["access_token_enc"])
        results["instagram"] = meta_reels.publish_instagram_reel(
            ig_user_id=ig_acct["account_id"],
            access_token=ig_token,
            caption=caption or title,
            video_path=reels_mp4,
        )

    return {"ok": True, "file": reels_mp4, "results": results}
