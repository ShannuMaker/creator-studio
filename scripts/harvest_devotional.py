import os
import sys
import time
import hashlib
import inspect
import cv2
import numpy as np
import requests
from pathlib import Path
from ddgs import DDGS

BASE_DIR = Path(__file__).resolve().parent.parent
os.chdir(BASE_DIR)
sys.path.insert(0, str(BASE_DIR))

from app import db

OUT_DIR = Path("assets/devotional_pool")
OUT_DIR.mkdir(parents=True, exist_ok=True)

TOPICS = [
    ("Lord Ganesha", "Lord Ganesha Indian anime art illustration wallpaper"),
    ("Lord Shiva", "Lord Shiva Indian anime art illustration wallpaper"),
    ("Lord Vishnu", "Lord Vishnu Indian anime art illustration wallpaper"),
    ("Lord Krishna", "Lord Krishna Indian anime art illustration wallpaper"),
    ("Lord Hanuman", "Lord Hanuman Indian anime art illustration wallpaper"),
    ("Goddess Lakshmi", "Goddess Lakshmi Indian anime art illustration wallpaper"),
    ("Goddess Saraswati", "Goddess Saraswati Indian anime art illustration wallpaper"),
    ("Goddess Durga", "Goddess Durga Indian anime art illustration wallpaper"),
    ("Lord Rama", "Lord Rama Sita Indian anime art illustration wallpaper"),
    ("Lord Murugan", "Lord Murugan Kartikeya Indian anime art illustration"),
]

session = requests.Session()
session.headers.update({
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
})

_DDGS_KWARGS = (
    {"timeout": 20}
    if "timeout" in inspect.signature(DDGS.__init__).parameters
    else {}
)


def is_good_image(img_bytes: bytes) -> bool:
    """Quality gate: valid image, >= 500px on shortest side."""
    arr = np.frombuffer(img_bytes, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return False
    h, w = img.shape[:2]
    return min(h, w) >= 500


def search_images_with_retry(label: str, query: str, attempts: int = 3) -> list[dict]:
    """Run ddgs.images with a fresh client per attempt and exponential backoff."""
    for attempt in range(1, attempts + 1):
        try:
            with DDGS(**_DDGS_KWARGS) as ddgs:
                results = list(
                    ddgs.images(
                        query,
                        region="in-en",
                        safesearch="strict",
                        size="Large",
                        max_results=12,
                    )
                )
            if results:
                return results
            print(f"  Empty result for {label} (attempt {attempt}/{attempts})", flush=True)
        except Exception as e:
            print(f"  Search error for {label} (attempt {attempt}/{attempts}): {e}", flush=True)

        if attempt < attempts:
            wait_sec = 4 * attempt
            time.sleep(wait_sec)
    return []


def main():
    db.init_db()
    db.migrate_image_categories()
    added = 0

    for label, query in TOPICS:
        print(f"Extracting Indian Anime Art: {label}...", flush=True)
        saved_for_topic = 0
        results = search_images_with_retry(label, query, attempts=3)
        if not results:
            continue

        for item in results:
            if saved_for_topic >= 4:
                break
            img_url = item.get("image")
            if not img_url:
                continue
            try:
                resp = session.get(img_url, timeout=15)
                if resp.status_code != 200 or len(resp.content) < 25000:
                    continue
                ctype = resp.headers.get("Content-Type", "").lower()
                if "image" not in ctype:
                    continue
                if not is_good_image(resp.content):
                    continue

                sha = hashlib.sha256(resp.content).hexdigest()
                ext = ".png" if "png" in ctype else ".jpg"
                safe_name = label.lower().replace(" ", "_")
                file_path = OUT_DIR / f"{safe_name}_anime_{sha[:10]}{ext}"
                file_path.write_bytes(resp.content)

                img_id = db.insert_devotional_image(label, str(file_path), sha, img_url)
                if img_id:
                    added += 1
                    saved_for_topic += 1
                    print(f"  + Saved #{img_id}: {file_path.name}", flush=True)
            except Exception:
                continue

        time.sleep(3.5)

    print(f"Done! Extracted {added} Indian anime devotional images into PostgreSQL.", flush=True)


if __name__ == "__main__":
    main()
