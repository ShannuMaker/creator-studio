import os
import subprocess
import time
from pathlib import Path
from typing import Optional

import requests

GRAPH_VERSION = os.getenv("META_GRAPH_VERSION", "v21.0")
GRAPH_BASE = f"https://graph.facebook.com/{GRAPH_VERSION}"


def ensure_reels_mp4(src_path: str, out_path: Optional[str] = None) -> str:
    """Re-encode video to H.264 + AAC yuv420p with +faststart for Meta Reels."""
    src = Path(src_path)
    if not src.exists():
        raise FileNotFoundError(f"Video not found: {src_path}")

    dst = Path(out_path) if out_path else src.with_name(f"{src.stem}_reels.mp4")
    cmd = [
        "ffmpeg", "-y", "-i", str(src),
        "-c:v", "libx264", "-crf", "20", "-preset", "medium", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-movflags", "+faststart",
        str(dst),
    ]
    subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return str(dst)


def publish_facebook_reel(
    page_id: str,
    page_access_token: str,
    video_path: str,
    description: str,
) -> dict:
    """Upload and publish a Facebook Page Reel via resumable upload."""
    mp4_path = Path(video_path)
    file_size = mp4_path.stat().st_size

    # 1. Start upload session
    start_resp = requests.post(
        f"{GRAPH_BASE}/{page_id}/video_reels",
        data={"upload_phase": "start", "access_token": page_access_token},
        timeout=30,
    )
    start_resp.raise_for_status()
    start_data = start_resp.json()
    video_id = start_data["video_id"]
    upload_url = start_data["upload_url"]

    # 2. Upload binary bytes
    with mp4_path.open("rb") as f:
        up_resp = requests.post(
            upload_url,
            headers={
                "Authorization": f"OAuth {page_access_token}",
                "offset": "0",
                "file_size": str(file_size),
            },
            data=f.read(),
            timeout=180,
        )
    up_resp.raise_for_status()

    # 3. Finish & publish
    finish_resp = requests.post(
        f"{GRAPH_BASE}/{page_id}/video_reels",
        data={
            "upload_phase": "finish",
            "video_id": video_id,
            "video_state": "PUBLISHED",
            "description": description,
            "access_token": page_access_token,
        },
        timeout=30,
    )
    finish_resp.raise_for_status()
    return {"video_id": video_id, "response": finish_resp.json()}


def publish_instagram_reel(
    ig_user_id: str,
    access_token: str,
    caption: str,
    video_url: Optional[str] = None,
    video_path: Optional[str] = None,
    share_to_feed: bool = True,
    max_wait_sec: int = 180,
) -> dict:
    """Create, poll, and publish an Instagram Reel (Business account required)."""
    if not video_url and not video_path:
        raise ValueError("Provide either video_url (public HTTPS) or video_path.")

    # 1. Create media container
    payload = {
        "media_type": "REELS",
        "caption": caption,
        "share_to_feed": "true" if share_to_feed else "false",
        "access_token": access_token,
    }
    if video_url:
        payload["video_url"] = video_url
    else:
        payload["upload_type"] = "resumable"

    create_resp = requests.post(
        f"{GRAPH_BASE}/{ig_user_id}/media",
        data=payload,
        timeout=30,
    )
    create_resp.raise_for_status()
    create_data = create_resp.json()
    container_id = create_data["id"]

    # 1b. If using resumable local upload, push bytes to uri
    if not video_url and video_path:
        mp4_path = Path(video_path)
        upload_uri = create_data.get("uri")
        if not upload_uri:
            raise RuntimeError(f"Missing resumable upload uri: {create_data}")
        with mp4_path.open("rb") as f:
            up_resp = requests.post(
                upload_uri,
                headers={
                    "Authorization": f"OAuth {access_token}",
                    "offset": "0",
                    "file_size": str(mp4_path.stat().st_size),
                },
                data=f.read(),
                timeout=180,
            )
        up_resp.raise_for_status()

    # 2. Poll container status until FINISHED
    deadline = time.time() + max_wait_sec
    status_code = "IN_PROGRESS"
    while time.time() < deadline:
        st_resp = requests.get(
            f"{GRAPH_BASE}/{container_id}",
            params={"fields": "status_code,status", "access_token": access_token},
            timeout=20,
        )
        st_resp.raise_for_status()
        st_data = st_resp.json()
        status_code = st_data.get("status_code", "IN_PROGRESS")
        if status_code == "FINISHED":
            break
        if status_code == "ERROR":
            raise RuntimeError(f"Instagram container failed: {st_data}")
        time.sleep(5)

    if status_code != "FINISHED":
        raise TimeoutError(f"Instagram container {container_id} still {status_code}")

    # 3. Publish container
    pub_resp = requests.post(
        f"{GRAPH_BASE}/{ig_user_id}/media_publish",
        data={"creation_id": container_id, "access_token": access_token},
        timeout=30,
    )
    pub_resp.raise_for_status()
    return {"container_id": container_id, "response": pub_resp.json()}
