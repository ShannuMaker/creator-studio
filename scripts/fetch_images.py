import os
import sys
import cv2
import numpy as np
import requests

def fetch_kids_images(query, count=5, save_dir="assets/downloaded"):
    os.makedirs(save_dir, exist_ok=True)
    url = "https://api.openverse.org/v1/images/"
    params = {
        "q": query,
        "category": "illustration",
        "license": "cc0,pdm",   # Free public-domain / CC0 images
        "mature": "false",      # Keep results kid-safe
        "page_size": count * 2  # Fetch extra in case a link fails
    }
    headers = {"User-Agent": "KidsWhiteboardBot/1.0"}

    resp = requests.get(url, params=params, headers=headers, timeout=15)
    resp.raise_for_status()
    results = resp.json().get("results", [])

    saved = 0
    slug = query.lower().replace(" ", "_")

    for item in results:
        if saved >= count:
            break
        img_url = item.get("url") or item.get("thumbnail")
        if not img_url:
            continue

        try:
            img_resp = requests.get(img_url, headers=headers, timeout=15)
            img_resp.raise_for_status()
            arr = np.frombuffer(img_resp.content, np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
            if img is None:
                continue

            out_path = os.path.join(save_dir, f"{slug}_{saved + 1}.png")
            cv2.imwrite(out_path, img)
            print(f"Saved: {out_path}")
            saved += 1
        except Exception as e:
            print(f"Skipped {img_url}: {e}")

    print(f"Done! Downloaded {saved} images for '{query}'.")

if __name__ == "__main__":
    topic = " ".join(sys.argv[1:]) if len(sys.argv) > 1 else "cute dinosaur cartoon"
    fetch_kids_images(topic, count=5)
