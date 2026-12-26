import os
import math
import random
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

# 2x2 Grid Layout
CELL_SIZE = 410
GAP = 36
GRID_W = CELL_SIZE * 2 + GAP
GRID_X = (W - GRID_W) // 2
GRID_Y = 460

VOICE_NAME = "en-US-AnaNeural"
VOICE_RATE = "+0%"
VOICE_PITCH = "+4Hz"

BG_PALETTE = [
    (255, 225, 175),  # Sky Blue
    (180, 245, 255),  # Sunny Yellow
    (200, 245, 195),  # Mint Green
    (235, 205, 255),  # Soft Pink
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
    headers = {"User-Agent": "KidsOddOneOutBot/1.0"}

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


def fit_to_cell(img, size=CELL_SIZE, pad=26):
    h, w = img.shape[:2]
    max_dim = size - 2 * pad
    scale = min(max_dim / w, max_dim / h)
    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)

    cell = np.ones((size, size, 3), dtype=np.uint8) * 255
    ox, oy = (size - nw) // 2, (size - nh) // 2
    cell[oy : oy + nh, ox : ox + nw] = resized
    return cell


def draw_centered_text(frame, text, y, scale=2.0, color=(40, 40, 40), thickness=6):
    font = cv2.FONT_HERSHEY_DUPLEX
    (tw, _), _ = cv2.getTextSize(text, font, scale, thickness)
    x = max(20, (W - tw) // 2)
    cv2.putText(frame, text, (x, y), font, scale, (255, 255, 255), thickness + 8, cv2.LINE_AA)
    cv2.putText(frame, text, (x, y), font, scale, color, thickness, cv2.LINE_AA)


def draw_countdown_badge(frame, number, pulse=1.0):
    cx, cy = W // 2, 1525
    radius = int(95 * pulse)
    colors = {3: (60, 175, 255), 2: (40, 130, 255), 1: (60, 60, 240)}
    badge_color = colors.get(number, (60, 175, 255))

    cv2.circle(frame, (cx + 6, cy + 8), radius, (180, 180, 180), -1)
    cv2.circle(frame, (cx, cy), radius, badge_color, -1)
    cv2.circle(frame, (cx, cy), radius, (255, 255, 255), 7)

    text = str(number)
    font = cv2.FONT_HERSHEY_DUPLEX
    (tw, th), _ = cv2.getTextSize(text, font, 3.2, 8)
    cv2.putText(frame, text, (cx - tw // 2, cy + th // 2), font, 3.2, (255, 255, 255), 8, cv2.LINE_AA)


def get_cell_rect(idx):
    row, col = divmod(idx, 2)
    x = GRID_X + col * (CELL_SIZE + GAP)
    y = GRID_Y + row * (CELL_SIZE + GAP)
    return x, y


def create_odd_scene(main_query, odd_query, odd_label, narration, scene_idx):
    os.makedirs("assets/downloaded", exist_ok=True)
    os.makedirs("output/odd_scenes", exist_ok=True)

    main_path = f"assets/downloaded/odd_{scene_idx}_main.png"
    odd_path = f"assets/downloaded/odd_{scene_idx}_diff.png"
    audio_path = f"output/odd_scenes/scene_{scene_idx}.mp3"
    silent_path = f"output/odd_scenes/scene_{scene_idx}_silent.mp4"
    final_scene_path = f"output/odd_scenes/scene_{scene_idx}_final.mp4"

    fetch_openverse_image(main_query, main_path)
    fetch_openverse_image(odd_query, odd_path)
    generate_voiceover(narration, audio_path)
    voice = AudioFileClip(audio_path)

    total_dur = max(voice.duration + 0.8, 6.0)
    total_frames = int(total_dur * FPS)
    guess_frames = int(total_frames * 0.62)
    reveal_frames = total_frames - guess_frames

    main_cell = fit_to_cell(cv2.imread(main_path))
    odd_cell = fit_to_cell(cv2.imread(odd_path))
    dimmed_main = cv2.addWeighted(main_cell, 0.45, np.full_like(main_cell, 120), 0.55, 0)

    odd_idx = random.randint(0, 3)
    bg_color = BG_PALETTE[scene_idx % len(BG_PALETTE)]

    out = cv2.VideoWriter(silent_path, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

    # Phase 1: 2x2 Grid Puzzle + 3-2-1 Countdown
    for f in range(guess_frames):
        t = f / FPS
        p = f / max(1, guess_frames)
        frame = np.full((H, W, 3), bg_color, dtype=np.uint8)

        draw_centered_text(frame, "FIND THE ODD ONE OUT!", 290, scale=2.0, color=(45, 30, 110), thickness=6)

        for i in range(4):
            cx, cy = get_cell_rect(i)
            cell = odd_cell if i == odd_idx else main_cell
            cv2.rectangle(frame, (cx + 10, cy + 10), (cx + CELL_SIZE + 10, cy + CELL_SIZE + 10), (185, 185, 185), -1)
            frame[cy : cy + CELL_SIZE, cx : cx + CELL_SIZE] = cell
            cv2.rectangle(frame, (cx, cy), (cx + CELL_SIZE, cy + CELL_SIZE), (60, 60, 60), 6)

        countdown_num = 3 if p < 0.34 else (2 if p < 0.67 else 1)
        pulse = 1.0 + 0.08 * abs(math.sin(t * 8))
        draw_countdown_badge(frame, countdown_num, pulse=pulse)
        out.write(frame)

    # Phase 2: Spotlight Reveal (dim matching cards, highlight & bounce the odd one)
    for f in range(reveal_frames):
        t = f / FPS
        frame = np.full((H, W, 3), bg_color, dtype=np.uint8)

        draw_centered_text(frame, "YOU FOUND IT!", 290, scale=2.2, color=(25, 120, 45), thickness=6)
        draw_centered_text(frame, f"THE {odd_label.upper()}!", 1530, scale=2.4, color=(20, 95, 210), thickness=7)

        # Draw dimmed matching cards first
        for i in range(4):
            if i == odd_idx:
                continue
            cx, cy = get_cell_rect(i)
            frame[cy : cy + CELL_SIZE, cx : cx + CELL_SIZE] = dimmed_main
            cv2.rectangle(frame, (cx, cy), (cx + CELL_SIZE, cy + CELL_SIZE), (120, 120, 120), 4)

        # Draw spotlighted odd card with bounce + glowing gold/green border
        ox, oy = get_cell_rect(odd_idx)
        y_bounce = int(16 * math.sin(2 * math.pi * 2.5 * t))
        oy_b = oy + y_bounce

        cv2.rectangle(frame, (ox + 12, oy_b + 12), (ox + CELL_SIZE + 12, oy_b + CELL_SIZE + 12), (160, 160, 160), -1)
        frame[oy_b : oy_b + CELL_SIZE, ox : ox + CELL_SIZE] = odd_cell
        cv2.rectangle(frame, (ox - 6, oy_b - 6), (ox + CELL_SIZE + 6, oy_b + CELL_SIZE + 6), (0, 215, 255), 14)
        cv2.rectangle(frame, (ox, oy_b), (ox + CELL_SIZE, oy_b + CELL_SIZE), (40, 195, 60), 6)

        # Twinkling stars around the spotlighted card
        star_offsets = [(-25, -25), (CELL_SIZE + 25, -25), (-25, CELL_SIZE + 25), (CELL_SIZE + 25, CELL_SIZE + 25)]
        for j, (dx, dy) in enumerate(star_offsets):
            r = int(14 + 8 * abs(math.sin(t * 8 + j)))
            cv2.circle(frame, (ox + dx, oy_b + dy), r, (0, 215, 255), -1)
            cv2.circle(frame, (ox + dx, oy_b + dy), r, (255, 255, 255), 3)

        out.write(frame)

    out.release()

    video = VideoFileClip(silent_path).with_audio(voice)
    video.write_videofile(final_scene_path, codec="libx264", audio_codec="aac", logger=None)
    video.close()
    voice.close()
    return final_scene_path


def build_odd_one_out_short(scenes, music_path="assets/bg_music.mp3", output_path="output/kids_odd_one_out.mp4"):
    scene_files = []
    for idx, (main_q, odd_q, odd_label, narration) in enumerate(scenes):
        print(f"--- Building Odd One Out Scene {idx + 1}: Find the {odd_label} ---")
        scene_files.append(create_odd_scene(main_q, odd_q, odd_label, narration, idx))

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
    puzzle_episode = [
        (
            "red apple cartoon",
            "yellow banana cartoon",
            "Banana",
            "Can you find the odd one out? Look closely! Three, two, one! Yay, it is the Banana!",
        ),
        (
            "cute cat cartoon",
            "cute dog cartoon",
            "Dog",
            "Next puzzle! Which animal is different? Three, two, one! Woof! It is the Dog!",
        ),
        (
            "cartoon car",
            "cartoon airplane",
            "Airplane",
            "Last one! Spot the odd one out! Three, two, one! Zoom! It is the Airplane!",
        ),
    ]
    build_odd_one_out_short(puzzle_episode)
