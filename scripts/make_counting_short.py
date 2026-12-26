import os
import math
import asyncio
import cv2
import numpy as np
import requests
import edge_tts
from moviepy import (
    VideoFileClip,
    AudioFileClip,
    CompositeAudioClip,
    concatenate_videoclips,
)
from moviepy.audio.fx import AudioLoop

# YouTube Shorts 9:16 Specs
W, H = 1080, 1920
FPS = 30
CARD_SIZE = 860
CARD_X = (W - CARD_SIZE) // 2
CARD_Y = 450

VOICE_NAME = "en-US-AnaNeural"
VOICE_RATE = "-5%"
VOICE_PITCH = "+4Hz"

BG_PALETTE = [
    (255, 225, 175),  # Sky Blue
    (180, 245, 255),  # Sunny Yellow
    (200, 245, 195),  # Mint Green
    (235, 205, 255),  # Soft Pink
]

BADGE_COLORS = [
    (75, 110, 255),   # Coral Red
    (40, 180, 255),   # Orange
    (80, 200, 120),   # Green
    (235, 155, 55),   # Blue
    (215, 100, 190),  # Purple
    (50, 195, 235),   # Gold
]


def generate_voiceover(text, output_path):
    async def _save():
        communicate = edge_tts.Communicate(
            text, voice=VOICE_NAME, rate=VOICE_RATE, pitch=VOICE_PITCH
        )
        await communicate.save(output_path)

    asyncio.run(_save())


def is_colorful(img, min_colorful_ratio=0.03):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    colorful_pixels = np.sum((hsv[:, :, 1] > 50) & (hsv[:, :, 2] > 40))
    return (colorful_pixels / (img.shape[0] * img.shape[1])) >= min_colorful_ratio


def fetch_openverse_image(query, save_path):
    url = "https://api.openverse.org/v1/images/"
    headers = {"User-Agent": "KidsCountingShortsBot/1.0"}

    words = [w for w in query.split() if w.lower() not in ("cute", "colorful", "cartoon")]
    base_word = words[0] if words else query

    search_attempts = [
        {"q": query, "category": "illustration", "license": "cc0,pdm"},
        {"q": f"{base_word} illustration", "category": "illustration", "license": "cc0,pdm"},
        {"q": base_word, "category": "illustration", "license": "cc0,pdm,by"},
        {"q": f"{base_word} cartoon", "license": "cc0,pdm,by"},
    ]

    for extra_params in search_attempts:
        params = {**extra_params, "mature": "false", "page_size": 20}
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
                    print(f"[Fetched] '{params['q']}' -> {save_path}")
                    return save_path
                except Exception:
                    continue

    raise RuntimeError(f"Could not download a valid colorful image for '{query}'")


def crop_and_square(img, target_size):
    """Trim extra white margins around the cartoon and fit cleanly into a square."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    ys, xs = np.where(gray < 245)
    if len(xs) > 0 and len(ys) > 0:
        img = img[ys.min() : ys.max() + 1, xs.min() : xs.max() + 1]

    h, w = img.shape[:2]
    pad = 12
    max_dim = max(10, target_size - 2 * pad)
    scale = min(max_dim / w, max_dim / h)
    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)

    square = np.ones((target_size, target_size, 3), dtype=np.uint8) * 255
    ox = (target_size - nw) // 2
    oy = (target_size - nh) // 2
    square[oy : oy + nh, ox : ox + nw] = resized
    return square


def get_grid_centers(count):
    """Return balanced (x, y) center points and item size inside the 860x860 card."""
    layouts = {
        1: ([(430, 430)], 520),
        2: ([(240, 430), (620, 430)], 340),
        3: ([(430, 240), (240, 600), (620, 600)], 310),
        4: ([(240, 240), (620, 240), (240, 620), (620, 620)], 310),
        5: ([(220, 230), (640, 230), (430, 430), (220, 640), (640, 640)], 250),
        6: ([(180, 260), (430, 260), (680, 260), (180, 590), (430, 590), (680, 590)], 230),
    }
    return layouts.get(count, layouts[4])


def elastic_pop(p):
    p = max(0.0, min(1.0, p))
    if p == 0.0 or p == 1.0:
        return p
    return 1.0 + math.pow(2, -10 * p) * math.sin((p * 10 - 0.75) * (2 * math.pi / 3))


def paste_centered(canvas, item_img, cx, cy, scale=1.0):
    """Paste a scaled square item onto the card safely within bounds."""
    size = max(10, int(item_img.shape[0] * scale))
    scaled = cv2.resize(item_img, (size, size), interpolation=cv2.INTER_AREA)
    x0, y0 = cx - size // 2, cy - size // 2

    x1, y1 = max(0, x0), max(0, y0)
    x2, y2 = min(CARD_SIZE, x0 + size), min(CARD_SIZE, y0 + size)
    if x2 <= x1 or y2 <= y1:
        return

    patch = scaled[y1 - y0 : y2 - y0, x1 - x0 : x2 - x0]
    # Only overwrite non-white pixels so overlapping bounces stay clean
    mask = np.any(patch < 248, axis=2)
    region = canvas[y1:y2, x1:x2]
    region[mask] = patch[mask]
    canvas[y1:y2, x1:x2] = region


def draw_centered_text(frame, text, y, scale=2.1, color=(40, 40, 40), thickness=6):
    font = cv2.FONT_HERSHEY_DUPLEX
    (tw, _), _ = cv2.getTextSize(text, font, scale, thickness)
    x = max(20, (W - tw) // 2)
    cv2.putText(frame, text, (x, y), font, scale, (255, 255, 255), thickness + 8, cv2.LINE_AA)
    cv2.putText(frame, text, (x, y), font, scale, color, thickness, cv2.LINE_AA)


def draw_number_badge(frame, number, pulse=1.0):
    cx, cy = W // 2, 1510
    radius = int(105 * pulse)
    color = BADGE_COLORS[(number - 1) % len(BADGE_COLORS)]

    cv2.circle(frame, (cx + 6, cy + 8), radius, (180, 180, 180), -1)
    cv2.circle(frame, (cx, cy), radius, color, -1)
    cv2.circle(frame, (cx, cy), radius, (255, 255, 255), 8)

    text = str(number)
    font = cv2.FONT_HERSHEY_DUPLEX
    (tw, th), _ = cv2.getTextSize(text, font, 3.6, 9)
    cv2.putText(frame, text, (cx - tw // 2, cy + th // 2), font, 3.6, (255, 255, 255), 9, cv2.LINE_AA)


def compose_frame(card_img, bg_color, top_text, bottom_text="", stars=False, t=0.0):
    frame = np.full((H, W, 3), bg_color, dtype=np.uint8)

    cv2.rectangle(
        frame,
        (CARD_X + 14, CARD_Y + 14),
        (CARD_X + CARD_SIZE + 14, CARD_Y + CARD_SIZE + 14),
        (185, 185, 185),
        -1,
    )
    frame[CARD_Y : CARD_Y + CARD_SIZE, CARD_X : CARD_X + CARD_SIZE] = card_img
    cv2.rectangle(frame, (CARD_X, CARD_Y), (CARD_X + CARD_SIZE, CARD_Y + CARD_SIZE), (60, 60, 60), 6)

    draw_centered_text(frame, top_text, 285, scale=2.1, color=(40, 35, 110), thickness=6)
    if bottom_text:
        draw_centered_text(frame, bottom_text, 1530, scale=2.4, color=(20, 95, 210), thickness=7)

    if stars:
        spots = [(140, 360), (940, 360), (140, 1370), (940, 1370), (540, 1670)]
        for i, (sx, sy) in enumerate(spots):
            r = int(14 + 10 * abs(math.sin(t * 7 + i)))
            cv2.circle(frame, (sx, sy), r, (0, 215, 255), -1)
            cv2.circle(frame, (sx, sy), r, (255, 255, 255), 3)

    return frame


def create_counting_scene(count, topic, plural_label, narration, scene_idx):
    os.makedirs("assets/downloaded", exist_ok=True)
    os.makedirs("output/counting_scenes", exist_ok=True)

    img_path = f"assets/downloaded/count_{scene_idx}.png"
    audio_path = f"output/counting_scenes/scene_{scene_idx}.mp3"
    silent_path = f"output/counting_scenes/scene_{scene_idx}_silent.mp4"
    final_scene_path = f"output/counting_scenes/scene_{scene_idx}_final.mp4"

    fetch_openverse_image(topic, img_path)
    generate_voiceover(narration, audio_path)
    voice = AudioFileClip(audio_path)

    total_dur = max(voice.duration + 0.8, 5.5)
    total_frames = int(total_dur * FPS)
    count_frames = int(total_frames * 0.68)
    celebrate_frames = total_frames - count_frames

    centers, item_size = get_grid_centers(count)
    item_img = crop_and_square(cv2.imread(img_path), item_size)
    bg_color = BG_PALETTE[scene_idx % len(BG_PALETTE)]

    out = cv2.VideoWriter(silent_path, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

    # Phase 1: Pop items onto the card one by one
    frames_per_item = max(1, count_frames // count)
    for f in range(count_frames):
        current_idx = min(count - 1, f // frames_per_item)
        local_p = (f % frames_per_item) / max(1, frames_per_item - 1)

        card = np.ones((CARD_SIZE, CARD_SIZE, 3), dtype=np.uint8) * 255
        for i in range(current_idx + 1):
            cx, cy = centers[i]
            scale = elastic_pop(min(1.0, local_p * 2.2)) if i == current_idx else 1.0
            paste_centered(card, item_img, cx, cy, scale=scale)

            # Small number pill in the corner of each item
            if i < current_idx or local_p > 0.3:
                bx, by = cx + item_size // 3, cy - item_size // 3
                cv2.circle(card, (bx, by), 26, BADGE_COLORS[i % len(BADGE_COLORS)], -1)
                cv2.circle(card, (bx, by), 26, (255, 255, 255), 3)
                cv2.putText(
                    card, str(i + 1), (bx - 12, by + 11),
                    cv2.FONT_HERSHEY_DUPLEX, 1.0, (255, 255, 255), 3, cv2.LINE_AA
                )

        frame = compose_frame(card, bg_color, "COUNT WITH ME!")
        pulse = 1.0 + 0.12 * max(0.0, 1.0 - local_p * 3.0)
        draw_number_badge(frame, current_idx + 1, pulse=pulse)
        out.write(frame)

    # Phase 2: Celebration Bounce + Total Reveal
    for f in range(celebrate_frames):
        t = f / FPS
        card = np.ones((CARD_SIZE, CARD_SIZE, 3), dtype=np.uint8) * 255
        for i, (cx, cy) in enumerate(centers):
            y_bounce = int(18 * math.sin(2 * math.pi * 2.5 * t + i * 0.6))
            paste_centered(card, item_img, cx, cy + y_bounce, scale=1.0)

        frame = compose_frame(
            card, bg_color, "YAY! GREAT COUNTING!", f"{count} {plural_label.upper()}!", stars=True, t=t
        )
        out.write(frame)

    out.release()

    video = VideoFileClip(silent_path).with_audio(voice)
    video.write_videofile(final_scene_path, codec="libx264", audio_codec="aac", logger=None)
    video.close()
    voice.close()
    return final_scene_path


def build_counting_short(scenes, music_path="assets/bg_music.mp3", output_path="output/kids_counting_short.mp4"):
    scene_files = []
    for idx, (count, topic, plural_label, narration) in enumerate(scenes):
        print(f"--- Building Counting Scene {idx + 1}: {count} {plural_label} ---")
        scene_files.append(create_counting_scene(count, topic, plural_label, narration, idx))

    clips = [VideoFileClip(f) for f in scene_files]
    final_video = concatenate_videoclips(clips, method="compose")

    if music_path and os.path.exists(music_path):
        bg_music = AudioFileClip(music_path)
        if bg_music.duration < final_video.duration:
            bg_music = bg_music.with_effects([AudioLoop(duration=final_video.duration)])
        else:
            bg_music = bg_music.subclipped(0, final_video.duration)
        bg_music = bg_music.with_volume_scaled(0.15)
        final_video = final_video.with_audio(CompositeAudioClip([bg_music, final_video.audio]))

    final_video.write_videofile(
        output_path,
        fps=FPS,
        codec="libx264",
        audio_codec="aac",
        ffmpeg_params=["-pix_fmt", "yuv420p"],
    )

    for c in clips:
        c.close()
    final_video.close()
    print(f"\nReady for YouTube Shorts: {output_path}")


if __name__ == "__main__":
    counting_episode = [
        (3, "cute duck cartoon", "Ducks", "Let us count the ducks! One, two, three! Three happy ducks!"),
        (4, "red apple cartoon", "Apples", "Now count the apples! One, two, three, four! Four yummy apples!"),
        (5, "cute star cartoon", "Stars", "Last one! Count the stars! One, two, three, four, five! Five bright stars!"),
    ]
    build_counting_short(counting_episode)
