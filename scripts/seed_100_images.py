import os
import sys
import time
import cv2
import numpy as np
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from app import db

TOP_100_KIDS_TOPICS = [
    ("Dinosaur", "cute dinosaur cartoon"), ("Elephant", "cute elephant cartoon"),
    ("Lion", "cute lion cartoon"), ("Tiger", "cute tiger cartoon"),
    ("Giraffe", "cute giraffe cartoon"), ("Monkey", "cute monkey cartoon"),
    ("Panda", "cute panda cartoon"), ("Bear", "cute bear cartoon"),
    ("Rabbit", "cute rabbit cartoon"), ("Cat", "cute cat cartoon"),
    ("Dog", "cute dog cartoon"), ("Duck", "cute duck cartoon"),
    ("Penguin", "cute penguin cartoon"), ("Owl", "cute owl cartoon"),
    ("Parrot", "colorful parrot cartoon"), ("Butterfly", "cute butterfly cartoon"),
    ("Bee", "cute bee cartoon"), ("Ladybug", "cute ladybug cartoon"),
    ("Frog", "cute frog cartoon"), ("Turtle", "cute turtle cartoon"),
    ("Dolphin", "cute dolphin cartoon"), ("Whale", "cute whale cartoon"),
    ("Octopus", "cute octopus cartoon"), ("Shark", "cute shark cartoon"),
    ("Fish", "colorful fish cartoon"), ("Crab", "cute crab cartoon"),
    ("Starfish", "cute starfish cartoon"), ("Horse", "cute horse cartoon"),
    ("Cow", "cute cow cartoon"), ("Sheep", "cute sheep cartoon"),
    ("Pig", "cute pig cartoon"), ("Chicken", "cute chicken cartoon"),
    ("Fox", "cute fox cartoon"), ("Zebra", "cute zebra cartoon"),
    ("Kangaroo", "cute kangaroo cartoon"), ("Koala", "cute koala cartoon"),
    ("Hippo", "cute hippo cartoon"), ("Rhino", "cute rhino cartoon"),
    ("Camel", "cute camel cartoon"), ("Deer", "cute deer cartoon"),
    ("Squirrel", "cute squirrel cartoon"), ("Hedgehog", "cute hedgehog cartoon"),
    ("Unicorn", "cute unicorn cartoon"), ("Dragon", "cute dragon cartoon"),
    ("Apple", "red apple cartoon"), ("Banana", "yellow banana cartoon"),
    ("Orange", "orange fruit cartoon"), ("Strawberry", "strawberry cartoon"),
    ("Grapes", "grapes fruit cartoon"), ("Watermelon", "watermelon cartoon"),
    ("Pineapple", "pineapple cartoon"), ("Mango", "mango fruit cartoon"),
    ("Cherry", "cherry fruit cartoon"), ("Pear", "pear fruit cartoon"),
    ("Carrot", "carrot vegetable cartoon"), ("Broccoli", "broccoli cartoon"),
    ("Corn", "corn vegetable cartoon"), ("Tomato", "tomato cartoon"),
    ("Cupcake", "cute cupcake cartoon"), ("Ice Cream", "cute ice cream cartoon"),
    ("Donut", "colorful donut cartoon"), ("Cake", "birthday cake cartoon"),
    ("Pizza", "pizza slice cartoon"), ("Burger", "cartoon burger"),
    ("Cookie", "cookie cartoon"), ("Lollipop", "colorful lollipop cartoon"),
    ("Car", "cartoon car"), ("Bus", "school bus cartoon"),
    ("Train", "cartoon train"), ("Airplane", "cartoon airplane"),
    ("Helicopter", "cartoon helicopter"), ("Rocket", "cartoon rocket space"),
    ("Boat", "sailboat cartoon"), ("Ship", "cartoon ship"),
    ("Submarine", "yellow submarine cartoon"), ("Fire Truck", "cartoon fire truck"),
    ("Police Car", "police car cartoon"), ("Tractor", "farm tractor cartoon"),
    ("Bicycle", "bicycle cartoon"), ("Hot Air Balloon", "hot air balloon cartoon"),
    ("Sun", "smiling sun cartoon"), ("Moon", "crescent moon cartoon"),
    ("Star", "yellow star cartoon"), ("Rainbow", "colorful rainbow illustration"),
    ("Cloud", "cute cloud cartoon"), ("Tree", "green tree cartoon"),
    ("Flower", "colorful flower cartoon"), ("Sunflower", "sunflower cartoon"),
    ("Mushroom", "red mushroom cartoon"), ("Cactus", "cute cactus cartoon"),
    ("Planet", "saturn planet cartoon"), ("Earth", "earth globe cartoon"),
    ("House", "cute house cartoon"), ("Castle", "fairy castle cartoon"),
    ("Tent", "camping tent cartoon"), ("Umbrella", "colorful umbrella cartoon"),
    ("Balloon", "colorful balloons cartoon"), ("Kite", "flying kite cartoon"),
    ("Robot", "cute robot cartoon"), ("Teddy Bear", "teddy bear cartoon"),
]


def is_colorful(img, min_ratio=0.03):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    colorful = np.sum((hsv[:, :, 1] > 50) & (hsv[:, :, 2] > 40))
    return (colorful / (img.shape[0] * img.shape[1])) >= min_ratio


def download_one(query, save_path):
    url = "https://api.openverse.org/v1/images/"
    headers = {"User-Agent": "KidsStudioSeeder/1.0"}
    base = [w for w in query.split() if w.lower() not in ("cute", "colorful", "cartoon")]
    base_word = base[0] if base else query

    attempts = [
        {"q": query, "category": "illustration", "license": "cc0,pdm"},
        {"q": f"{base_word} illustration", "category": "illustration", "license": "cc0,pdm"},
        {"q": base_word, "category": "illustration", "license": "cc0,pdm,by"},
        {"q": f"{base_word} cartoon", "license": "cc0,pdm,by"},
    ]

    for extra in attempts:
        params = {**extra, "mature": "false", "page_size": 20}
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=15)
            if resp.status_code != 200:
                continue
        except Exception:
            continue

        for item in resp.json().get("results", []):
            candidates = []
            if item.get("url") and not item["url"].lower().endswith(".svg"):
                candidates.append(item["url"])
            if item.get("thumbnail"):
                candidates.append(item["thumbnail"])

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
                    if not is_colorful(img):
                        continue
                    cv2.imwrite(save_path, img)
                    return img_url
                except Exception:
                    continue
    return None


def seed_all(limit=100):
    os.makedirs("assets/library", exist_ok=True)
    db.init_db()
    downloaded = 0

    for idx, (label, query) in enumerate(TOP_100_KIDS_TOPICS[:limit], 1):
        slug = label.lower().replace(" ", "_")
        rel_path = f"assets/library/{idx:03d}_{slug}.png"

        if os.path.exists(rel_path):
            db.insert_image(label, query, rel_path, "cached")
            downloaded += 1
            print(f"[{idx:03d}/{limit}] Cached: {label}")
            continue

        src_url = download_one(query, rel_path)
        if src_url:
            db.insert_image(label, query, rel_path, src_url)
            downloaded += 1
            print(f"[{idx:03d}/{limit}] Saved: {label} -> {rel_path}")
        else:
            print(f"[{idx:03d}/{limit}] Skipped (no colorful match): {label}")
        time.sleep(0.3)

    print(f"\nSeeding complete! {downloaded} images available in PostgreSQL.")


if __name__ == "__main__":
    seed_all(100)
