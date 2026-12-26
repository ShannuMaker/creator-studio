import os
from typing import Optional

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel
import requests

from app import db, meta_reels

router = APIRouter(prefix="/api/meta", tags=["meta-reels"])


class MetaReelRequest(BaseModel):
    caption: Optional[str] = None
    publish_fb: bool = True
    publish_ig: bool = False
    public_video_url: Optional[str] = None
    target: Optional[str] = None  # "kids" or "devotional"


class MetaCredentialsRequest(BaseModel):
    user_token: Optional[str] = None        # Optional: auto-fetches Page ID + Page Token via /me/accounts
    fb_page_id: Optional[str] = None        # Optional: override / direct save
    fb_page_access_token: Optional[str] = None
    ig_user_id: Optional[str] = None
    ig_access_token: Optional[str] = None


def _mask(val: Optional[str]) -> str:
    if not val:
        return ""
    if len(val) <= 10:
        return "***"
    return f"{val[:6]}...{val[-4:]}"


def _resolve_target(style_slug: str = "", target: Optional[str] = None) -> str:
    if target in ("kids", "devotional"):
        return target
    return "devotional" if (style_slug or "").startswith("devotional") else "kids"


def _get_creds(target: str) -> dict:
    # 1. Try PostgreSQL first
    try:
        with db.get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                SELECT fb_page_id, fb_page_name, fb_page_access_token, ig_user_id, ig_access_token, updated_at
                FROM meta_credentials
                WHERE target = %s;
                """,
                (target,),
            )
            row = cur.fetchone()
            if row and (row.get("fb_page_access_token") or row.get("ig_access_token")):
                return dict(row)
    except Exception:
        pass

    # 2. Fallback to .env
    if target == "devotional":
        return {
            "fb_page_id": os.getenv("META_DEVOTIONAL_PAGE_ID", "").strip(),
            "fb_page_name": "Makerdevotion",
            "fb_page_access_token": os.getenv("META_DEVOTIONAL_PAGE_TOKEN", "").strip(),
            "ig_user_id": os.getenv("META_DEVOTIONAL_IG_USER_ID", "").strip(),
            "ig_access_token": os.getenv("META_DEVOTIONAL_IG_ACCESS_TOKEN", "").strip(),
            "updated_at": None,
        }
    return {
        "fb_page_id": os.getenv("META_FB_PAGE_ID", "").strip(),
        "fb_page_name": "Makerkids",
        "fb_page_access_token": os.getenv("META_PAGE_ACCESS_TOKEN", "").strip(),
        "ig_user_id": os.getenv("META_IG_USER_ID", "").strip(),
        "ig_access_token": os.getenv("META_IG_ACCESS_TOKEN", "").strip(),
        "updated_at": None,
    }


@router.get("/ui", include_in_schema=False)
def serve_meta_ui():
    path = os.path.join("app", "static", "meta_dashboard.html")
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="Dashboard HTML not found.")
    return FileResponse(path)


@router.get("/credentials")
def api_list_credentials():
    out = {}
    for target in ("kids", "devotional"):
        c = _get_creds(target)
        out[target] = {
            "fb_page_id": c.get("fb_page_id") or "",
            "fb_page_name": c.get("fb_page_name") or "",
            "fb_token_set": bool(c.get("fb_page_access_token")),
            "fb_token_masked": _mask(c.get("fb_page_access_token")),
            "ig_user_id": c.get("ig_user_id") or "",
            "ig_token_set": bool(c.get("ig_access_token") or c.get("fb_page_access_token")),
            "ig_token_masked": _mask(c.get("ig_access_token") or c.get("fb_page_access_token")),
            "updated_at": str(c.get("updated_at")) if c.get("updated_at") else None,
        }
    return out


@router.post("/credentials/{target}")
def api_save_credentials(target: str, req: MetaCredentialsRequest):
    if target not in ("kids", "devotional"):
        raise HTTPException(status_code=400, detail="target must be 'kids' or 'devotional'.")

    existing = _get_creds(target)
    fb_page_id = (req.fb_page_id or existing.get("fb_page_id") or "").strip()
    fb_page_name = existing.get("fb_page_name") or ("Makerdevotion" if target == "devotional" else "Makerkids")
    fb_page_token = (req.fb_page_access_token or existing.get("fb_page_access_token") or "").strip()
    ig_user_id = (req.ig_user_id or existing.get("ig_user_id") or "").strip()
    ig_access_token = (req.ig_access_token or existing.get("ig_access_token") or "").strip()

    # If a User Token was provided, resolve the Page ID + Page Access Token automatically
    if req.user_token and req.user_token.strip().strip('"').strip("'"):
        cleaned_user_token = req.user_token.strip().strip('"').strip("'")
        graph_version = os.getenv("META_GRAPH_VERSION", "v21.0")
        try:
            r = requests.get(
                f"https://graph.facebook.com/{graph_version}/me/accounts",
                params={"fields": "id,name,access_token", "access_token": cleaned_user_token},
                timeout=30,
            )
            r.raise_for_status()
            pages = r.json().get("data", [])
        except requests.HTTPError as exc:
            body = exc.response.text if exc.response is not None else str(exc)
            raise HTTPException(
                status_code=400,
                detail=(
                    "Meta /me/accounts rejected the token (make sure you paste a raw User Access Token "
                    "from Graph API Explorer with no quotes/spaces, or save FB Page Token directly): "
                    f"{body}"
                ),
            )

        keyword = "devot" if target == "devotional" else "kids"
        matched = next(
            (p for p in pages if (fb_page_id and p["id"] == fb_page_id) or keyword in p["name"].lower()),
            pages[0] if len(pages) == 1 else None,
        )
        if not matched:
            found = ", ".join(f"{p['name']} ({p['id']})" for p in pages) or "none"
            raise HTTPException(
                status_code=400,
                detail=f"Could not match a '{target}' Page from that token. Pages found: {found}",
            )
        fb_page_id = matched["id"]
        fb_page_name = matched["name"]
        fb_page_token = matched["access_token"]

        # Try fetching linked IG Business Account ID if not manually supplied
        if not ig_user_id:
            try:
                ir = requests.get(
                    f"https://graph.facebook.com/{graph_version}/{fb_page_id}",
                    params={"fields": "instagram_business_account", "access_token": fb_page_token},
                    timeout=15,
                )
                if ir.ok:
                    ig_user_id = (ir.json().get("instagram_business_account") or {}).get("id", "")
            except Exception:
                pass

    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO meta_credentials (
                target, fb_page_id, fb_page_name, fb_page_access_token, ig_user_id, ig_access_token, updated_at
            )
            VALUES (%s, %s, %s, %s, %s, %s, NOW())
            ON CONFLICT (target) DO UPDATE SET
                fb_page_id = EXCLUDED.fb_page_id,
                fb_page_name = EXCLUDED.fb_page_name,
                fb_page_access_token = EXCLUDED.fb_page_access_token,
                ig_user_id = EXCLUDED.ig_user_id,
                ig_access_token = EXCLUDED.ig_access_token,
                updated_at = NOW();
            """,
            (target, fb_page_id, fb_page_name, fb_page_token, ig_user_id, ig_access_token),
        )
        conn.commit()

    return {
        "ok": True,
        "target": target,
        "fb_page_id": fb_page_id,
        "fb_page_name": fb_page_name,
        "ig_user_id": ig_user_id,
    }


@router.get("/jobs")
def api_list_completed_jobs(limit: int = Query(default=40, ge=1, le=200)):
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, style_slug, status, output_path, fb_reel_id, ig_reel_id, youtube_video_id
            FROM render_jobs
            WHERE status = 'completed'
              AND output_path IS NOT NULL
            ORDER BY id DESC
            LIMIT %s;
            """,
            (limit,),
        )
        rows = [dict(r) for r in cur.fetchall()]
    for r in rows:
        r["route"] = _resolve_target(r.get("style_slug") or "")
    return rows


@router.post("/jobs/{job_id}/publish-reel")
def api_publish_meta_reel(job_id: int, req: MetaReelRequest):
    job = db.get_job(job_id)
    if not job or job.get("status") != "completed" or not job.get("output_path"):
        raise HTTPException(status_code=400, detail="Video job is not completed yet.")

    route_name = _resolve_target(job.get("style_slug", ""), req.target)
    creds = _get_creds(route_name)
    fb_page_id = (creds.get("fb_page_id") or "").strip()
    fb_token = (creds.get("fb_page_access_token") or "").strip()
    ig_user_id = (creds.get("ig_user_id") or "").strip()
    ig_token = (creds.get("ig_access_token") or fb_token).strip()

    if route_name == "devotional":
        default_caption = (
            "A peaceful devotional moment to uplift your day.\n\n"
            "#Reels #FacebookReels #Devotional #Spiritual #Peace #DailyBlessing"
        )
    else:
        default_caption = (
            "Watch this hand-crafted whiteboard sketch come together line by line!\n\n"
            "Original Production: No AI content — hand-scripted and programmatically rendered animation.\n\n"
            "#Reels #WhiteboardAnimation #DrawingQuiz #VisualLearning #NoAI #OriginalArt"
        )
    caption = (req.caption or default_caption).strip()

    try:
        reels_mp4 = meta_reels.ensure_reels_mp4(job["output_path"])
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"FFmpeg re-encode failed: {exc}")

    result = {}

    if req.publish_fb:
        if not fb_page_id or not fb_token:
            raise HTTPException(
                status_code=400,
                detail=f"Missing Facebook Page ID or token for '{route_name}'. Save it in /api/meta/ui first.",
            )
        try:
            result["facebook"] = meta_reels.publish_facebook_reel(
                page_id=fb_page_id,
                page_access_token=fb_token,
                video_path=reels_mp4,
                description=caption,
            )
        except requests.HTTPError as exc:
            body = exc.response.text if exc.response is not None else str(exc)
            raise HTTPException(status_code=502, detail=f"Facebook Reels API error: {body}")
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Facebook Reels upload failed: {exc}")

    if req.publish_ig:
        if not ig_user_id or not ig_token:
            raise HTTPException(
                status_code=400,
                detail=f"Missing IG User ID or token for '{route_name}'. Save it in /api/meta/ui first.",
            )
        try:
            result["instagram"] = meta_reels.publish_instagram_reel(
                ig_user_id=ig_user_id,
                access_token=ig_token,
                caption=caption,
                video_url=req.public_video_url,
                video_path=reels_mp4 if not req.public_video_url else None,
            )
        except requests.HTTPError as exc:
            body = exc.response.text if exc.response is not None else str(exc)
            raise HTTPException(status_code=502, detail=f"Instagram Reels API error: {body}")
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"Instagram Reels upload failed: {exc}")

    fb_id = result.get("facebook", {}).get("video_id")
    ig_id = result.get("instagram", {}).get("response", {}).get("id")
    try:
        with db.get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                """
                UPDATE render_jobs
                SET fb_reel_id = COALESCE(%s, fb_reel_id),
                    ig_reel_id = COALESCE(%s, ig_reel_id)
                WHERE id = %s;
                """,
                (fb_id, ig_id, job_id),
            )
            conn.commit()
    except Exception:
        pass

    return {"job_id": job_id, "route": route_name, "reels_mp4": reels_mp4, "result": result}


@router.get("/reels/{video_id}/status")
def api_get_fb_reel_status(video_id: str, target: Optional[str] = Query(default="kids")):
    creds = _get_creds(_resolve_target("", target))
    fb_token = (creds.get("fb_page_access_token") or "").strip()
    if not fb_token:
        raise HTTPException(status_code=400, detail=f"Missing token for target '{target}'.")
    graph_version = os.getenv("META_GRAPH_VERSION", "v21.0")
    try:
        r = requests.get(
            f"https://graph.facebook.com/{graph_version}/{video_id}",
            params={"fields": "status", "access_token": fb_token},
            timeout=20,
        )
        r.raise_for_status()
        return r.json()
    except requests.HTTPError as exc:
        body = exc.response.text if exc.response is not None else str(exc)
        raise HTTPException(status_code=502, detail=f"Facebook status API error: {body}")
