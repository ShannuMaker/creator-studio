import os
import sys
import time
import random
import hashlib
import cv2
import numpy as np
import requests

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
os.chdir(BASE_DIR)
sys.path.insert(0, BASE_DIR)

from app import db
from app.styles_registry import STYLES_CONFIG

# Broad kid-friendly topic pool for daily unique image harvesting
DAILY_TOPICS = [
    ("Dinosaur", "dinosaur cartoon"), ("Elephant", "elephant illustration"),
    ("Lion", "lion cartoon"), ("Tiger", "tiger illustration"),
    ("Giraffe", "giraffe cartoon"), ("Monkey", "monkey illustration"),
    ("Panda", "panda cartoon"), ("Bear", "bear illustration"),
    ("Rabbit", "rabbit cartoon"), ("Cat", "cat illustration"),
    ("Dog", "dog cartoon"), ("Duck", "duck illustration"),
    ("Penguin", "penguin cartoon"), ("Owl", "owl illustration"),
    ("Parrot", "parrot illustration"), ("Butterfly", "butterfly illustration"),
    ("Bee", "bee cartoon"), ("Ladybug", "ladybug illustration"),
    ("Frog", "frog cartoon"), ("Turtle", "turtle illustration"),
    ("Dolphin", "dolphin illustration"), ("Whale", "whale cartoon"),
    ("Octopus", "octopus illustration"), ("Fish", "colorful fish illustration"),
    ("Horse", "horse illustration"), ("Cow", "cow cartoon"),
    ("Sheep", "sheep cartoon"), ("Fox", "fox illustration"),
    ("Zebra", "zebra illustration"), ("Koala", "koala cartoon"),
    ("Unicorn", "unicorn illustration"), ("Dragon", "dragon cartoon"),
    ("Apple", "apple illustration"), ("Banana", "banana illustration"),
    ("Strawberry", "strawberry illustration"), ("Watermelon", "watermelon illustration"),
    ("Cupcake", "cupcake illustration"), ("Ice Cream", "ice cream illustration"),
    ("Donut", "donut illustration"), ("Pizza", "pizza illustration"),
    ("Car", "car cartoon"), ("Bus", "bus cartoon"),
    ("Train", "train illustration"), ("Airplane", "airplane illustration"),
    ("Helicopter", "helicopter illustration"), ("Rocket", "rocket illustration"),
    ("Boat", "sailboat illustration"), ("Fire Truck", "fire truck illustration"),
    ("Bicycle", "bicycle illustration"), ("Hot Air Balloon", "hot air balloon illustration"),
    ("Sun", "sun cartoon"), ("Moon", "moon illustration"),
    ("Star", "star cartoon"), ("Rainbow", "rainbow illustration"),
    ("Tree", "tree illustration"), ("Flower", "flower illustration"),
    ("Castle", "castle illustration"), ("Robot", "robot cartoon"),
    ("Kite", "kite illustration"), ("Umbrella", "umbrella illustration"),
]


def is_colorful(img, min_ratio=0.03):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    colorful = np.sum((hsv[:, :, 1] > 50) & (hsv[:, :, 2] > 40))
    return (colorful / (img.shape[0] * img.shape[1])) >= min_ratio


def download_new_unique_images(target_count=100, deadline_ts=None):
    os.makedirs("assets/library", exist_ok=True)
    url = "https://api.openverse.org/v1/images/"
    headers = {"User-Agent": "KidsStudioDailyCron/1.0"}

    topics = DAILY_TOPICS[:]
    random.shuffle(topics)
    added = 0

    for label, query in topics:
        if added >= target_count:
            break
        if deadline_ts and time.time() >= deadline_ts:
            print("[Cron] Reached download time limit; moving to video rendering.")
            break

        base_word = label.lower().split()[0]
        # Randomize page 1-5 so daily runs discover fresh images
        page = random.randint(1, 5)
        params = {
            "q": query,
            "category": "illustration",
            "license": "cc0,pdm,by",
            "mature": "false",
            "page_size": 20,
            "page": page,
        }

        try:
            resp = requests.get(url, params=params, headers=headers, timeout=15)
            if resp.status_code != 200:
                continue
        except Exception:
            continue

        for item in resp.json().get("results", []):
            if added >= target_count or (deadline_ts and time.time() >= deadline_ts):
                break

            title = (item.get("title") or "").lower()
            tags = " ".join(t.get("name", "").lower() for t in (item.get("tags") or []))
            if base_word not in title and base_word not in tags:
                continue

            img_url = item.get("url")
            if not img_url or img_url.lower().endswith(".svg"):
                img_url = item.get("thumbnail")
            if not img_url:
                continue

            try:
                r = requests.get(img_url, headers=headers, timeout=15)
                r.raise_for_status()
                raw_bytes = r.content
                img_hash = hashlib.sha256(raw_bytes).hexdigest()

                if db.is_duplicate_image(img_url, img_hash):
                    continue

                arr = np.frombuffer(raw_bytes, np.uint8)
                img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
                if img is None or img.shape[0] < 150 or img.shape[1] < 150 or img.ndim == 2:
                    continue
                if img.shape[2] == 4:
                    alpha = img[:, :, 3:4].astype(np.float32) / 255.0
                    bgr = img[:, :, :3].astype(np.float32)
                    img = (bgr * alpha + 255.0 * (1.0 - alpha)).astype(np.uint8)

                if not is_colorful(img):
                    continue

                slug = label.lower().replace(" ", "_")
                filename = f"assets/library/{int(time.time())}_{added:03d}_{slug}.png"
                cv2.imwrite(filename, img)

                inserted = db.insert_unique_image(label, query, filename, img_url, img_hash)
                if inserted:
                    added += 1
                    print(f"[+{added:03d}/{target_count}] New unique image: {label} -> {filename}")
                else:
                    os.remove(filename)
            except Exception:
                continue

        time.sleep(0.25)

    print(f"[Cron] Downloaded {added} new unique images.")
    return added


def generate_one_daily_cycle_video():
    all_slugs = list(STYLES_CONFIG.keys())
    cycle_num, slug = db.get_next_cycle_style(all_slugs)
    cfg = STYLES_CONFIG[slug]

    needed = cfg.get("min_images", 3)
    if slug == "odd_one_out":
        needed = 6

    unused_items = db.get_unused_images_for_style(slug, limit=needed)
    if len(unused_items) < cfg.get("min_images", 3):
        print(f"[Skip] Not enough unused images left for '{slug}' (Cycle #{cycle_num}).")
        return

    job_id = db.create_job(slug)
    image_ids = [item["id"] for item in unused_items]
    print(f"[Cron Cycle #{cycle_num}] Rendering 1 daily Short | Style: {slug} | Images: {[i['label'] for i in unused_items]}")

    try:
        out_path = cfg["render_fn"](unused_items)
        db.mark_images_used(slug, image_ids, out_path)
        db.update_job(job_id, "completed", output_path=out_path)
        db.record_cycle_style(cycle_num, slug, job_id)
        print(f"[Done] Job #{job_id} saved -> {out_path} (Recorded in Cycle #{cycle_num})")
    except Exception as e:
        db.update_job(job_id, "failed", error=str(e))
        print(f"[Error] Job #{job_id} failed: {e}")


def main():
    start = time.time()
    # Allow up to 90 min for downloading 100 images, leaving plenty of time for 1 daily video before 6:00 AM
    download_deadline = start + 5400

    db.init_db()
    db.migrate_daily_and_youtube()
    db.migrate_style_cycle()
    db.sync_styles(STYLES_CONFIG)

    print(f"=== Daily Batch Started at {time.strftime('%Y-%m-%d %H:%M:%S')} ===")
    download_new_unique_images(target_count=100, deadline_ts=download_deadline)
    generate_one_daily_cycle_video()
    print(f"=== Daily Batch Finished at {time.strftime('%Y-%m-%d %H:%M:%S')} ===")


if __name__ == "__main__":
    main()
