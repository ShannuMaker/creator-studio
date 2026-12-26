import math
from typing import List
from fastapi import FastAPI, Request, BackgroundTasks, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from app import db
from app.styles_registry import STYLES_CONFIG

app = FastAPI(title="Kids Shorts Animation Studio")
app.mount("/assets", StaticFiles(directory="assets"), name="assets")
import os; os.makedirs("output", exist_ok=True)
app.mount("/output", StaticFiles(directory="output"), name="output")
templates = Jinja2Templates(directory="app/templates")


@app.on_event("startup")
def startup():
    db.init_db()
    db.sync_styles(STYLES_CONFIG)


class GenerateRequest(BaseModel):
    style_slug: str
    image_ids: List[int]


def run_render_job(job_id: int, style_slug: str, image_ids: List[int]):
    try:
        items = db.get_images_by_ids(image_ids)
        render_fn = STYLES_CONFIG[style_slug]["render_fn"]
        out_path = render_fn(items)
        db.mark_images_used(style_slug, image_ids, out_path)
        db.update_job(job_id, "completed", output_path=out_path)
    except Exception as e:
        db.update_job(job_id, "failed", error=str(e))


@app.get("/", response_class=HTMLResponse)
def home(request: Request):
    return templates.TemplateResponse(request=request, name="index.html")


@app.get("/api/styles")
def api_styles():
    return {"styles": db.list_styles()}


@app.get("/api/images")
def api_images(
    style_slug: str = "whiteboard",
    filter_mode: str = "unused",
    page: int = 1,
    per_page: int = 10,
):
    rows, total = db.get_paginated_images(style_slug, filter_mode, page, per_page)
    total_pages = max(1, math.ceil(total / per_page))
    page = max(1, min(page, total_pages))

    # 5-page pagination window (e.g., 1..5 or 6..10)
    window_start = ((page - 1) // 5) * 5 + 1
    window_end = min(total_pages, window_start + 4)

    return {
        "style_slug": style_slug,
        "filter_mode": filter_mode,
        "page": page,
        "per_page": per_page,
        "total": total,
        "total_pages": total_pages,
        "window_pages": list(range(window_start, window_end + 1)),
        "images": rows,
    }


@app.post("/api/generate")
def api_generate(req: GenerateRequest, background_tasks: BackgroundTasks):
    if req.style_slug not in STYLES_CONFIG:
        raise HTTPException(status_code=404, detail="Unknown animation style.")
    if not req.image_ids:
        raise HTTPException(status_code=400, detail="Select at least 1 image.")
    if "devotional" in req.style_slug.lower() and len(req.image_ids) > 1:
        raise HTTPException(status_code=400, detail="Select only 1 deity image per devotional video.")

    # Enforce no duplicate image in the same style
    already_used = db.check_already_used(req.style_slug, req.image_ids)
    if already_used:
        names = ", ".join(r["label"] for r in already_used)
        raise HTTPException(
            status_code=409,
            detail=f"Already used in '{req.style_slug}': {names}. Please pick unused images.",
        )

    job_id = db.create_job(req.style_slug)
    background_tasks.add_task(run_render_job, job_id, req.style_slug, req.image_ids)
    return {"job_id": job_id, "status": "running"}


@app.get("/api/jobs/{job_id}")
def api_job_status(job_id: int):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@app.get("/api/jobs")
def api_recent_jobs():
    from app.metadata_generator import generate_youtube_metadata

    jobs = db.list_recent_jobs(15)
    enriched = []
    for j in jobs:
        job_dict = dict(j)
        labels = db.get_labels_for_video(job_dict.get("output_path"))
        meta = generate_youtube_metadata(job_dict["style_slug"], labels, variant_idx=job_dict["id"])
        job_dict["labels"] = labels
        job_dict["auto_title"] = meta["title"]
        job_dict["auto_description"] = meta["description"]
        job_dict["auto_tags"] = meta["tags"]
        enriched.append(job_dict)
    return {"jobs": enriched}


@app.get("/api/jobs/{job_id}/regenerate-metadata")
def api_regenerate_metadata(job_id: int):
    from app.metadata_generator import generate_youtube_metadata

    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    labels = db.get_labels_for_video(job.get("output_path"))
    return generate_youtube_metadata(job["style_slug"], labels)


@app.post("/api/images/{image_id}/replace")
def api_replace_image(image_id: int, skip: int = 0):
    """Fetch a new, title/tag-verified Openverse image to replace a mismatched one."""
    import cv2
    import numpy as np
    import requests

    rows = db.get_images_by_ids([image_id])
    if not rows:
        raise HTTPException(status_code=404, detail="Image not found")

    item = rows[0]
    label = item["label"]
    file_path = item["file_path"]
    base_word = label.lower().split()[0]

    url = "https://api.openverse.org/v1/images/"
    headers = {"User-Agent": "KidsStudioReplacer/1.0"}
    attempts = [
        {"q": f"{label} cartoon", "category": "illustration", "license": "cc0,pdm,by"},
        {"q": f"{label} illustration", "category": "illustration", "license": "cc0,pdm,by"},
        {"q": label, "category": "illustration", "license": "cc0,pdm,by"},
    ]

    matches_seen = 0
    for extra in attempts:
        params = {**extra, "mature": "false", "page_size": 20}
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=15)
            if resp.status_code != 200:
                continue
        except Exception:
            continue

        for res in resp.json().get("results", []):
            # Strict relevance check: keyword must appear in title or tags
            title = (res.get("title") or "").lower()
            tags = " ".join(t.get("name", "").lower() for t in (res.get("tags") or []))
            if base_word not in title and base_word not in tags:
                continue

            candidates = []
            if res.get("url") and not res["url"].lower().endswith(".svg"):
                candidates.append(res["url"])
            if res.get("thumbnail"):
                candidates.append(res["thumbnail"])

            for img_url in candidates:
                try:
                    r = requests.get(img_url, headers=headers, timeout=15)
                    r.raise_for_status()
                    arr = np.frombuffer(r.content, np.uint8)
                    img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
                    if img is None or img.shape[0] < 150 or img.shape[1] < 150 or img.ndim == 2:
                        continue
                    if img.shape[2] == 4:
                        alpha = img[:, :, 3:4].astype(np.float32) / 255.0
                        bgr = img[:, :, :3].astype(np.float32)
                        img = (bgr * alpha + 255.0 * (1.0 - alpha)).astype(np.uint8)

                    # Skip gray/monochrome icons
                    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
                    if (np.sum((hsv[:, :, 1] > 50) & (hsv[:, :, 2] > 40)) / (img.shape[0] * img.shape[1])) < 0.03:
                        continue

                    if matches_seen < skip:
                        matches_seen += 1
                        break

                    cv2.imwrite(file_path, img)
                    return {"status": "replaced", "id": image_id, "label": label, "next_skip": skip + 1}
                except Exception:
                    continue

    raise HTTPException(status_code=404, detail=f"No other matching colorful image found for '{label}'.")



def build_kids_yt_metadata(style_slug: str, labels: list[str], lang: str = "en") -> dict:
    clean = [str(x).strip() for x in (labels or []) if x and str(x).strip()]
    joined = ", ".join(clean) if clean else "visual puzzles"
    count = len(clean)
    no_ai_notice = (
        "Original Production: 100% hand-scripted and programmatically rendered animation. "
        "No AI-generated images, no AI voices, no AI content."
    )

    if style_slug == "whiteboard":
        title = (
            f"Can You Guess All {count} Sketches? Whiteboard Quiz #Shorts"
            if count > 1
            else "Wait... What Am I Drawing? Satisfying Whiteboard Quiz #Shorts"
        )
        desc = (
            f"Watch each whiteboard sketch appear line by line and test your observation skills! "
            f"Featured in this round: {joined}.\n\n"
            f"{no_ai_notice}\n\n"
            "#Shorts #WhiteboardAnimation #DrawingQuiz #VisualLearning #NoAI"
        )
        tags = [
            "guess the drawing", "whiteboard animation", "drawing quiz",
            "satisfying sketch", "visual learning", "no ai content", "original art"
        ] + clean
        playlist = "Guess the Drawing | Whiteboard Quiz Shorts"
    elif style_slug == "coloring":
        title = (
            f"Color Reveal Challenge! Guess All {count} Sketches #Shorts"
            if count > 1
            else "Satisfying Color Reveal! Can You Guess the Sketch? #Shorts"
        )
        desc = (
            f"Watch crisp colors fill the canvas to reveal hidden illustrations step by step. "
            f"Featured in this video: {joined}.\n\n"
            f"{no_ai_notice}\n\n"
            "#Shorts #ColorReveal #SatisfyingArt #Drawing #NoAI"
        )
        tags = [
            "color reveal", "satisfying coloring", "sketch animation",
            "visual puzzle", "art shorts", "no ai content", "original art"
        ] + clean
        playlist = "Color Reveal | Sketch Animation Shorts"
    elif style_slug == "shadow_quiz":
        title = "Whose Silhouette Is This? 3-Second Shadow Quiz #Shorts"
        desc = (
            f"Test your pattern recognition and match each silhouette before the timer runs out! "
            f"Featured in this round: {joined}.\n\n"
            f"{no_ai_notice}\n\n"
            "#Shorts #ShadowQuiz #VisualPuzzle #GuessingGame #NoAI"
        )
        tags = [
            "shadow quiz", "guess the silhouette", "visual puzzle",
            "brain teaser", "pattern recognition", "no ai content", "original art"
        ] + clean
        playlist = "Shadow Quiz | Visual Puzzle Shorts"
    elif style_slug == "phonics":
        title = "Pronunciation & Word Sounds | Visual English Guide #Shorts"
        desc = (
            f"Clean visual breakdown of letter sounds and English word pronunciation. "
            f"Words covered: {joined}.\n\n"
            f"{no_ai_notice}\n\n"
            "#Shorts #EnglishLearning #Phonics #Pronunciation #NoAI"
        )
        tags = [
            "english pronunciation", "word sounds", "phonics guide",
            "visual learning", "vocabulary shorts", "no ai content", "original art"
        ] + clean
        playlist = "Visual English & Word Sounds"
    elif style_slug == "counting":
        title = "Quick Visual Counting Challenge | Number Puzzle #Shorts"
        desc = (
            f"Count along visually and keep track of every item on screen! "
            f"Featured in this video: {joined}.\n\n"
            f"{no_ai_notice}\n\n"
            "#Shorts #CountingChallenge #VisualMath #BrainTeaser #NoAI"
        )
        tags = [
            "visual counting", "number puzzle", "brain teaser",
            "math shorts", "observation quiz", "no ai content", "original art"
        ] + clean
        playlist = "Visual Counting & Number Challenges"
    else:
        title = "Quick Visual Quiz! Can You Guess Them All? #Shorts"
        desc = (
            f"Test your observation skills with this quick visual explainer featuring: {joined}.\n\n"
            f"{no_ai_notice}\n\n"
            "#Shorts #VisualLearning #Quiz #NoAI #OriginalArt"
        )
        tags = [
            "visual quiz", "educational shorts", "whiteboard art",
            "no ai content", "original art"
        ] + clean
        playlist = "Visual Learning & Quiz Shorts"

    seen = []
    for t in tags:
        tl = t.lower()
        if tl not in seen:
            seen.append(tl)

    return {
        "title": title[:100],
        "description": desc[:5000],
        "tags": seen[:15],
        "category_id": "27",
        "language": (lang or "en").strip() or "en",
        "playlist": playlist,
        "labels": clean,
    }



def _add_video_to_playlist(channel_db_id: int, video_id: str, playlist_title: str) -> str | None:
    import time
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError
    from app import youtube_multi

    if not channel_db_id or not video_id or not playlist_title:
        return None

    creds = youtube_multi.get_credentials_for_channel(channel_db_id)
    yt = build("youtube", "v3", credentials=creds)

    pl_id = None
    resp = yt.playlists().list(part="snippet", mine=True, maxResults=50).execute()
    for item in resp.get("items", []):
        if item["snippet"]["title"] == playlist_title:
            pl_id = item["id"]
            break

    if not pl_id:
        created = yt.playlists().insert(
            part="snippet,status",
            body={
                "snippet": {"title": playlist_title, "description": f"{playlist_title} — Makers Kids educational Shorts."},
                "status": {"privacyStatus": "public"},
            },
        ).execute()
        pl_id = created["id"]
        time.sleep(2.0)

    for attempt in range(1, 4):
        try:
            yt.playlistItems().insert(
                part="snippet",
                body={
                    "snippet": {
                        "playlistId": pl_id,
                        "resourceId": {"kind": "youtube#video", "videoId": video_id},
                    }
                },
            ).execute()
            return pl_id
        except HttpError as e:
            if e.status_code == 404 and attempt < 3:
                time.sleep(2 * attempt)
                continue
            raise
    return pl_id


def _get_job_image_labels(job: dict) -> list[str]:
    import json as _json
    with db.get_conn() as conn, conn.cursor() as cur:
        raw_ids = job.get("source_image_ids")
        if raw_ids:
            ids = _json.loads(raw_ids) if isinstance(raw_ids, str) else list(raw_ids)
            if ids:
                cur.execute("SELECT label FROM images WHERE id = ANY(%s) ORDER BY array_position(%s, id);", (ids, ids))
                labels = [r["label"] for r in cur.fetchall()]
                if labels:
                    return labels

        output_path = job.get("output_path")
        if output_path:
            cur.execute(
                """
                SELECT i.label
                FROM style_image_usage u
                JOIN images i ON i.id = u.image_id
                WHERE u.video_path = %s
                ORDER BY u.id ASC;
                """,
                (output_path,),
            )
            labels = [r["label"] for r in cur.fetchall()]
            if labels:
                return labels

        if job.get("style_slug") and job.get("created_at"):
            cur.execute(
                """
                SELECT i.label
                FROM style_image_usage u
                JOIN styles s ON s.id = u.style_id
                JOIN images i ON i.id = u.image_id
                WHERE s.slug = %s
                  AND u.used_at BETWEEN %s - INTERVAL '15 minutes' AND %s + INTERVAL '15 minutes'
                ORDER BY u.used_at ASC;
                """,
                (job["style_slug"], job["created_at"], job["created_at"]),
            )
            return [r["label"] for r in cur.fetchall()]
    return []


class YouTubeUploadRequest(BaseModel):
    title: str
    description: str = "Fun kids learning Short! #Shorts #KidsLearning"
    tags: List[str] = []
    privacy_status: str = "private"
    publish_at: str | None = None
    made_for_kids: bool = True
    channel_db_id: int | None = None



@app.get("/api/jobs/{job_id}/yt-metadata")
def api_job_yt_metadata(job_id: int):
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found.")
    labels = _get_job_image_labels(job)
    return build_kids_yt_metadata(job.get("style_slug", ""), labels, job.get("lang") or "en")


@app.post("/api/jobs/{job_id}/upload-youtube")
def api_upload_youtube(job_id: int, req: YouTubeUploadRequest):
    from app.youtube_uploader import upload_short

    job = db.get_job(job_id)
    if not job or job["status"] != "completed" or not job["output_path"]:
        raise HTTPException(status_code=400, detail="Video job is not completed yet.")
    if job.get("youtube_video_id"):
        raise HTTPException(status_code=409, detail=f"Already uploaded: {job['youtube_url']}")

    style_slug = job.get("style_slug", "")
    final_title = (req.title or "").strip()
    final_desc = (req.description or "").strip()
    final_tags = list(req.tags or [])
    if not style_slug.startswith("devotional"):
        auto_meta = build_kids_yt_metadata(style_slug, _get_job_image_labels(job), job.get("lang") or "en")
        if not final_title:
            final_title = auto_meta["title"]
        if not final_desc or final_desc == "Fun kids learning Short! #Shorts #KidsLearning":
            final_desc = auto_meta["description"]
        if not final_tags:
            final_tags = auto_meta["tags"]

    try:
        if req.channel_db_id:
            from app import youtube_multi
            res = youtube_multi.upload_video_to_channel(
                channel_db_id=req.channel_db_id,
                video_path=job["output_path"],
                title=final_title,
                description=final_desc,
                tags=final_tags,
                made_for_kids=req.made_for_kids,
                privacy_status=req.privacy_status,
                publish_at=req.publish_at,
            )
            video_id = res["video_id"]
        else:
            video_id = upload_short(
                video_path=job["output_path"],
                title=final_title,
                description=final_desc,
                tags=final_tags or None,
                privacy_status=req.privacy_status,
                publish_at=req.publish_at,
                made_for_kids=req.made_for_kids,
            )
        playlist_title = auto_meta.get("playlist") if (not style_slug.startswith("devotional")) else None
        if req.channel_db_id and playlist_title:
            try:
                _add_video_to_playlist(req.channel_db_id, video_id, playlist_title)
            except Exception as pl_err:
                print(f"[WARN] Playlist assignment skipped for {video_id}: {pl_err}")
        db.mark_job_uploaded(job_id, video_id, status="uploaded")
        return {
            "status": "uploaded",
            "youtube_video_id": video_id,
            "youtube_url": f"https://youtube.com/shorts/{video_id}",
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


from fastapi import UploadFile, File
import json as _json
import os as _os


@app.get("/api/youtube/status")
def api_youtube_status():
    return {
        "has_secrets": _os.path.exists("client_secrets.json"),
        "is_authorized": _os.path.exists("youtube_token.json"),
    }


@app.post("/api/youtube/credentials")
async def api_upload_youtube_credentials(file: UploadFile = File(...)):
    raw = await file.read()
    try:
        parsed = _json.loads(raw.decode("utf-8"))
        if "installed" not in parsed and "web" not in parsed:
            raise ValueError("Not a valid Google OAuth client_secrets JSON.")
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid JSON file: {e}")

    with open("client_secrets.json", "wb") as f:
        f.write(raw)

    return {"status": "saved", "message": "client_secrets.json saved successfully."}


@app.post("/api/youtube/authorize")
def api_authorize_youtube():
    from app.youtube_uploader import get_youtube_service

    if not _os.path.exists("client_secrets.json"):
        raise HTTPException(status_code=400, detail="Upload client_secrets.json first.")
    try:
        get_youtube_service()
        return {"status": "authorized", "message": "YouTube account authorized!"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=str(e))


from app import brand_lang, renderer as _renderer


class BrandSettingsRequest(BaseModel):
    channel_name: str = "@KidsFunShorts"
    watermark_enabled: bool = True
    outro_enabled: bool = True
    outro_cta: str = "LIKE & SUBSCRIBE!"


class CloneLanguageRequest(BaseModel):
    target_lang: str


@app.get("/api/brand")
def api_get_brand(profile: str = "kids"):
    try:
        brand_data = brand_lang.load_brand(profile)
        logo_file = brand_lang.get_logo_file(profile)
        has_logo = _os.path.exists(logo_file)
        return {
            "profile": profile,
            "brand": brand_data,
            "has_logo": has_logo,
            "logo_path": logo_file if has_logo else None,
            "languages": {k: v["name"] for k, v in brand_lang.LANGUAGES.items()},
        }
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load brand: {str(e)}")


@app.post("/api/brand")
def api_save_brand(req: BrandSettingsRequest, profile: str = "kids"):
    try:
        saved = brand_lang.save_brand(req.model_dump(), profile=profile)
        return {"status": "saved", "profile": profile, "brand": saved}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to save brand: {str(e)}")


@app.post("/api/brand/logo")
async def api_upload_brand_logo(file: UploadFile = File(...), profile: str = "kids"):
    try:
        logo_file = brand_lang.get_logo_file(profile)
        _os.makedirs(_os.path.dirname(logo_file), exist_ok=True)
        raw = await file.read()
        if not raw:
            raise HTTPException(status_code=400, detail="Uploaded file is empty.")
        with open(logo_file, "wb") as f:
            f.write(raw)
        return {"status": "saved", "profile": profile, "logo_path": logo_file}
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except HTTPException:
        raise
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Upload failed: {str(e)}")


def _run_clone_job(job_id: int, style_slug: str, image_ids: List[int], target_lang: str):
    try:
        items = db.get_images_by_ids(image_ids)
        _renderer.set_language(target_lang)
        _renderer.ACTIVE_LANG = target_lang
        import inspect as _inspect
        render_fn = STYLES_CONFIG[style_slug]["render_fn"]
        if "target_lang" in _inspect.signature(render_fn).parameters:
            out_path = render_fn(items, target_lang=target_lang)
        else:
            out_path = render_fn(items)
        _renderer.set_language("en")
        _renderer.ACTIVE_LANG = "en"
        db.update_job(job_id, "completed", output_path=out_path)
    except Exception as e:
        _renderer.set_language("en")
        _renderer.ACTIVE_LANG = "en"
        db.update_job(job_id, "failed", error=str(e))


@app.post("/api/jobs/{job_id}/clone-language")
def api_clone_language(job_id: int, req: CloneLanguageRequest, background_tasks: BackgroundTasks):
    if req.target_lang not in brand_lang.LANGUAGES:
        raise HTTPException(status_code=400, detail="Unsupported language.")
    job = db.get_job(job_id)
    if not job or not job.get("output_path"):
        raise HTTPException(status_code=404, detail="Completed source video not found.")
    image_ids = db.get_image_ids_for_video(job["output_path"]) or list(job.get("source_image_ids") or [])
    if not image_ids:
        raise HTTPException(status_code=400, detail="Could not find source images for this video.")

    new_job_id = db.create_job_with_lang(job["style_slug"], req.target_lang)
    db.set_job_source_images(new_job_id, image_ids)
    background_tasks.add_task(_run_clone_job, new_job_id, job["style_slug"], image_ids, req.target_lang)
    return {"job_id": new_job_id, "lang": req.target_lang, "status": "running"}


import uuid as _uuid
from pathlib import Path as _Path
from typing import Optional as _Optional
import aiofiles as _aiofiles
from fastapi import Form as _Form
from fastapi.responses import FileResponse as _FileResponse
from app import cleaner_pipeline as _cleaner_pipeline

_CLEANER_UPLOAD_DIR = _Path("data/uploads")
_CLEANER_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
_MAX_VIDEO_BYTES = 100 * 1024 * 1024
_MAX_BGM_BYTES = 15 * 1024 * 1024
_ALLOWED_VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm"}
_ALLOWED_AUDIO_EXT = {".mp3", ".wav", ".m4a", ".aac"}


async def _stream_save(upload: UploadFile, dest: _Path, max_bytes: int) -> None:
    total = 0
    try:
        async with _aiofiles.open(dest, "wb") as out:
            while chunk := await upload.read(1024 * 1024):
                total += len(chunk)
                if total > max_bytes:
                    raise HTTPException(413, f"File exceeds {max_bytes // (1024 * 1024)} MB limit.")
                await out.write(chunk)
    except Exception:
        dest.unlink(missing_ok=True)
        raise


@app.post("/api/cleaner/jobs")
async def api_create_cleaner_job(
    video: UploadFile = File(...),
    bgm: _Optional[UploadFile] = File(None),
    crop_mode: str = _Form("crop"),
    caption_style: str = _Form("bold"),
    language: str = _Form(""),
):
    ext = _Path(video.filename or "").suffix.lower()
    if ext not in _ALLOWED_VIDEO_EXT:
        raise HTTPException(400, "Unsupported video format. Upload MP4, MOV, MKV, or WEBM.")
    if crop_mode not in {"crop", "blur"}:
        crop_mode = "crop"
    if caption_style not in {"bold", "box"}:
        caption_style = "bold"

    job_id = _uuid.uuid4().hex
    video_path = _CLEANER_UPLOAD_DIR / f"{job_id}{ext}"
    await _stream_save(video, video_path, _MAX_VIDEO_BYTES)

    try:
        _cleaner_pipeline.probe_media(video_path)
    except Exception as exc:
        video_path.unlink(missing_ok=True)
        raise HTTPException(400, str(exc))

    bgm_path = None
    if bgm and bgm.filename:
        b_ext = _Path(bgm.filename).suffix.lower()
        if b_ext not in _ALLOWED_AUDIO_EXT:
            video_path.unlink(missing_ok=True)
            raise HTTPException(400, "Unsupported music format. Use MP3, WAV, M4A, or AAC.")
        bgm_path = _CLEANER_UPLOAD_DIR / f"{job_id}_bgm{b_ext}"
        await _stream_save(bgm, bgm_path, _MAX_BGM_BYTES)

    db.enqueue_cleaner_job(
        job_id=job_id,
        input_path=str(video_path),
        bgm_path=str(bgm_path) if bgm_path else None,
        crop_mode=crop_mode,
        caption_style=caption_style,
        language=language.strip() or None,
    )
    return db.get_cleaner_job_with_position(job_id)


@app.get("/api/cleaner/jobs")
def api_list_cleaner_jobs():
    return {"jobs": db.list_recent_cleaner_jobs(10)}


@app.get("/api/cleaner/jobs/{job_id}")
def api_get_cleaner_job(job_id: str):
    job = db.get_cleaner_job_with_position(job_id)
    if not job:
        raise HTTPException(404, "Cleaner job not found.")
    job["download_url"] = f"/api/cleaner/jobs/{job_id}/download" if job["status"] == "done" else None
    return job


@app.get("/api/cleaner/jobs/{job_id}/download")
def api_download_cleaner_job(job_id: str):
    job = db.get_cleaner_job_with_position(job_id)
    if not job or job["status"] != "done" or not job["output_path"]:
        raise HTTPException(404, "Video not ready or expired.")
    out = _Path(job["output_path"])
    if not out.exists():
        raise HTTPException(410, "File expired and cleaned up.")
    return _FileResponse(out, media_type="video/mp4", filename=f"clean_short_{job_id[:8]}.mp4")


@app.post("/api/cleaner/jobs/{job_id}/upload-youtube")
def api_upload_cleaner_youtube(job_id: str, req: YouTubeUploadRequest):
    from app.youtube_uploader import upload_short
    job = db.get_cleaner_job_with_position(job_id)
    if not job or job["status"] != "done" or not job["output_path"]:
        raise HTTPException(400, "Cleaned video is not ready yet.")
    try:
        vid = upload_short(
            video_path=job["output_path"],
            title=req.title,
            description=req.description,
            tags=req.tags or ["shorts", "cleaned"],
            privacy_status=req.privacy_status,
            publish_at=req.publish_at,
            made_for_kids=req.made_for_kids,
        )
        db.update_cleaner_job(job_id, yt_id=vid)
        return {"youtube_video_id": vid, "youtube_url": f"https://youtube.com/shorts/{vid}"}
    except Exception as e:
        raise HTTPException(500, str(e))


@app.delete("/api/jobs/{job_id}")
def api_delete_job(job_id: int):
    output_path, released = db.delete_job_and_release_images(job_id)
    if output_path is None and released == 0:
        raise HTTPException(status_code=404, detail="Job not found.")

    file_deleted = False
    if output_path and _os.path.exists(output_path):
        try:
            _os.remove(output_path)
            file_deleted = True
        except OSError:
            pass

    return {
        "status": "deleted",
        "job_id": job_id,
        "released_images": released,
        "file_deleted": file_deleted,
    }


from app import devotional_renderer as _dev_renderer


def _run_devotional_job(
    job_id: int,
    image_paths: list[str],
    title: str,
    script: str,
    blessing_outro: str,
    voice_key: str,
    bgm_path: str | None,
):
    try:
        out_path = _dev_renderer.render_devotional_short(
            image_paths=image_paths,
            title=title,
            script=script,
            blessing_outro=blessing_outro,
            voice_key=voice_key,
            bgm_path=bgm_path,
        )
        db.update_job(job_id, "completed", output_path=out_path)
    except Exception as e:
        db.update_job(job_id, "failed", error=str(e))



@app.post("/api/devotional/dialogues/recycle")
def api_recycle_devotional_dialogues(deity_label: str | None = None, lang: str | None = None):
    from app.devotional_auto import recycle_exhausted_dialogues
    reset_count = recycle_exhausted_dialogues(deity_label=deity_label, lang=lang, keep_recent=2)
    return {"status": "ok", "reset_count": reset_count, "deity_label": deity_label, "lang": lang}


@app.post("/api/devotional/generate")
async def api_generate_devotional(
    background_tasks: BackgroundTasks,
    images: list[UploadFile] = File(...),
    title: str = _Form(...),
    script: str = _Form(...),
    blessing_outro: str = _Form("Om Shanti"),
    voice_key: str = _Form("en_m"),
    bgm: _Optional[UploadFile] = File(None),
):
    if not images:
        raise HTTPException(400, "Upload at least 1 curated image.")
    if len(images) > 1:
        raise HTTPException(400, "Upload only 1 deity image per devotional video.")

    batch_id = _uuid.uuid4().hex[:8]
    save_dir = _Path("assets/devotional") / batch_id
    save_dir.mkdir(parents=True, exist_ok=True)

    saved_imgs = []
    for idx, img in enumerate(images):
        ext = _Path(img.filename or ".jpg").suffix.lower() or ".jpg"
        dest = save_dir / f"slide_{idx}{ext}"
        with open(dest, "wb") as f:
            f.write(await img.read())
        saved_imgs.append(str(dest))

    bgm_path = None
    if bgm and bgm.filename:
        b_ext = _Path(bgm.filename).suffix.lower() or ".mp3"
        b_dest = save_dir / f"bgm{b_ext}"
        with open(b_dest, "wb") as f:
            f.write(await bgm.read())
        bgm_path = str(b_dest)

    lang_code = voice_key.split("_")[0]
    job_id = db.create_job_with_lang("devotional", lang_code)
    background_tasks.add_task(
        _run_devotional_job,
        job_id,
        saved_imgs,
        title.strip(),
        script.strip(),
        blessing_outro.strip(),
        voice_key,
        bgm_path,
    )
    return {"job_id": job_id, "status": "running"}


from app.devotional_auto import (
    render_devotional_wisdom,
    render_devotional_darshan,
    render_devotional_symbolism,
)

STYLES_CONFIG.update({
    "devotional_wisdom": {
        "name": "Devotional: Daily Wisdom (All Ages)",
        "description": "Calm Ken Burns & verified spiritual reflections (All Ages).",
        "render_fn": render_devotional_wisdom,
    },
    "devotional_darshan": {
        "name": "Devotional: Peaceful Darshan (All Ages)",
        "description": "Serene temple & deity darshan with gentle narration (All Ages).",
        "render_fn": render_devotional_darshan,
    },
    "devotional_symbolism": {
        "name": "Devotional: Sacred Meaning (All Ages)",
        "description": "Meaning & inspiration behind sacred symbols and deities (All Ages).",
        "render_fn": render_devotional_symbolism,
    },
})

# --- Multi-Channel YouTube OAuth & Upload Routes ---
from fastapi.responses import RedirectResponse as _RedirectResponse
from pydantic import BaseModel as _BaseModel
from app import youtube_multi as _yt_multi


class _MultiUploadReq(_BaseModel):
    channel_db_id: int
    video_path: str
    title: str
    description: str = ""
    tags: list[str] = []
    made_for_kids: bool = False
    privacy_status: str = "private"
    publish_at: str | None = None


@app.get("/api/youtube/channels")
def api_list_yt_channels(studio_type: str = "kids"):
    return {"studio_type": studio_type, "channels": _yt_multi.list_channels(studio_type)}


@app.get("/api/youtube/connect")
def api_connect_yt_channel(studio_type: str = "kids"):
    return _RedirectResponse(_yt_multi.build_auth_url(studio_type))


@app.get("/api/youtube/callback")
def api_yt_oauth_callback(code: str, state: str = "kids"):
    _yt_multi.complete_oauth_callback(code, state)
    return _RedirectResponse(f"/?tab={state}&connected=1")


@app.delete("/api/youtube/channels/{channel_db_id}")
def api_delete_yt_channel(channel_db_id: int):
    _yt_multi.delete_channel(channel_db_id)
    return {"deleted": channel_db_id}


@app.post("/api/youtube/upload-multi")
def api_upload_yt_multi(req: _MultiUploadReq):
    return _yt_multi.upload_video_to_channel(
        channel_db_id=req.channel_db_id,
        video_path=req.video_path,
        title=req.title,
        description=req.description,
        tags=req.tags,
        made_for_kids=req.made_for_kids,
        privacy_status=req.privacy_status,
        publish_at=req.publish_at,
    )

# --- Multi-Channel YouTube OAuth & Upload Routes ---
from fastapi.responses import RedirectResponse as _RedirectResponse
from pydantic import BaseModel as _BaseModel
from app import youtube_multi as _yt_multi


class _MultiUploadReq(_BaseModel):
    channel_db_id: int
    video_path: str
    title: str
    description: str = ""
    tags: list[str] = []
    made_for_kids: bool = False
    privacy_status: str = "private"
    publish_at: str | None = None


@app.get("/api/youtube/channels")
def api_list_yt_channels(studio_type: str = "kids"):
    return {"studio_type": studio_type, "channels": _yt_multi.list_channels(studio_type)}


@app.get("/api/youtube/connect")
def api_connect_yt_channel(studio_type: str = "kids"):
    return _RedirectResponse(_yt_multi.build_auth_url(studio_type))


@app.get("/api/youtube/callback")
def api_yt_oauth_callback(code: str, state: str = "kids"):
    _yt_multi.complete_oauth_callback(code, state)
    return _RedirectResponse(f"/?tab={state}&connected=1")


@app.delete("/api/youtube/channels/{channel_db_id}")
def api_delete_yt_channel(channel_db_id: int):
    _yt_multi.delete_channel(channel_db_id)
    return {"deleted": channel_db_id}


@app.post("/api/youtube/upload-multi")
def api_upload_yt_multi(req: _MultiUploadReq):
    return _yt_multi.upload_video_to_channel(
        channel_db_id=req.channel_db_id,
        video_path=req.video_path,
        title=req.title,
        description=req.description,
        tags=req.tags,
        made_for_kids=req.made_for_kids,
        privacy_status=req.privacy_status,
        publish_at=req.publish_at,
    )

@app.post("/api/youtube/secrets")
async def api_save_yt_secrets(file: UploadFile):
    import json as _json
    raw = await file.read()
    try:
        _json.loads(raw.decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=400, detail="Invalid JSON file.")
    _Path("client_secrets.json").write_bytes(raw)
    return {"status": "saved", "path": "client_secrets.json"}

from app.meta_routes import router as meta_reels_router
app.include_router(meta_reels_router)

from app.oauth_routes import router as saas_oauth_router
from app.saas_publish_routes import router as saas_publish_router
app.include_router(saas_oauth_router)
app.include_router(saas_publish_router)

from app.mobile_auth_routes import router as mobile_auth_router
app.include_router(mobile_auth_router)

# --- PWA / Bubblewrap TWA Routes ---
from fastapi.responses import FileResponse, JSONResponse

@app.get("/sw.js")
async def service_worker():
    return FileResponse("static/sw.js", media_type="application/javascript")

@app.get("/.well-known/assetlinks.json")
async def asset_links():
    return JSONResponse([
        {
            "relation": ["delegate_permission/common.handle_all_urls"],
            "target": {
                "namespace": "android_app",
                "package_name": "com.makerstudio.twa",
                "sha256_cert_fingerprints": [
                    "REPLACE_WITH_YOUR_SHA256_AFTER_STEP_3"
                ]
            }
        }
    ])

@app.get("/privacy")
def privacy_page():
    return FileResponse("app/static/privacy.html")

@app.get("/terms")
def terms_page():
    return FileResponse("app/static/terms.html")

@app.get("/google04b32a8a64e013c4.html")
def google_site_verify():
    return FileResponse("app/static/google04b32a8a64e013c4.html")

@app.get("/landing")
def landing_page():
    return FileResponse("app/static/landing.html")
