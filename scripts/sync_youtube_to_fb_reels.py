import os
import sys
import time
import requests

# Ensure project root is importable
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app import db

API_BASE = os.getenv("STUDIO_API_BASE", "http://localhost:8000")
MAX_PER_RUN = int(os.getenv("FB_SYNC_MAX_PER_RUN", "5"))


def fetch_pending_jobs():
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, style_slug, output_path, youtube_video_id
            FROM render_jobs
            WHERE status = 'completed'
              AND output_path IS NOT NULL
              AND youtube_video_id IS NOT NULL
              AND fb_reel_id IS NULL
            ORDER BY id ASC
            LIMIT %s;
            """,
            (MAX_PER_RUN,),
        )
        return cur.fetchall()


def main():
    jobs = fetch_pending_jobs()
    if not jobs:
        print("[sync] No new YouTube-uploaded jobs pending for Facebook Reels.")
        return

    print(f"[sync] Found {len(jobs)} job(s) to publish to Facebook Reels.")
    for job in jobs:
        job_id = job["id"]
        style = job.get("style_slug") or ""
        target = "devotional" if style.startswith("devotional") else "kids"

        print(f"[sync] Publishing job #{job_id} ({style}) -> target={target}")
        try:
            r = requests.post(
                f"{API_BASE}/api/meta/jobs/{job_id}/publish-reel",
                json={
                    "publish_fb": True,
                    "publish_ig": False,
                    "target": target,
                },
                timeout=300,
            )
            if r.ok:
                data = r.json()
                vid = data.get("result", {}).get("facebook", {}).get("video_id")
                print(f"  [OK] job #{job_id} -> fb_video_id={vid}")
            else:
                print(f"  [ERR] job #{job_id} ({r.status_code}): {r.text}")
        except Exception as exc:
            print(f"  [EXC] job #{job_id}: {exc}")

        time.sleep(5)


if __name__ == "__main__":
    main()
