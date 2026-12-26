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
CARD_SIZE = 760
CARD_X = (W - CARD_SIZE) // 2
CARD_Y = 500

VOICE_NAME = "en-US-AnaNeural"
VOICE_RATE = "-5%"    # Slightly slower for clear phonics pronunciation
VOICE_PITCH = "+4Hz"

BG_PALETTE = [
    (255, 230, 175),  # Sky Blue
    (185, 245, 255),  # Sunny Yellow
    (205, 245, 195),  # Mint Green
    (235, 205, 255),  # Soft Pink
]

TILE_COLORS = [
    (75, 110, 255),   # Coral Red
    (40, 180, 255),   # Warm Orange
    (80, 200, 120),   # Leaf Green
    (235, 155, 55),   # Bright Blue
    (215, 100, 190),  # Purple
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
    headers = {"User-Agent": "KidsPhonicsShortsBot/1.0"}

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


def fit_to_card(img, size=CARD_SIZE, pad=36):
    h, w = img.shape[:2]
    max_dim = size - 2 * pad
    scale = min(max_dim / w, max_dim / h)
    new_w, new_h = max(1, int(w * scale)), max(1, int(h * scale))
    resized = cv2.resize(img, (new_w, new_h), interpolation=cv2.INTER_AREA)

    card = np.ones((size, size, 3), dtype=np.uint8) * 255
    x_off = (size - new_w) // 2
    y_off = (size - new_h) // 2
    card[y_off : y_off + new_h, x_off : x_off + new_w] = resized
    return card


def elastic_pop(p):
    """Smooth overshoot bounce curve (0.0 -> 1.0) for snappy kid-friendly motion."""
    p = max(0.0, min(1.0, p))
    if p == 0.0 or p == 1.0:
        return p
    return 1.0 + math.pow(2, -10 * p) * math.sin((p * 10 - 0.75) * (2 * math.pi / 3))


def draw_outlined_text(frame, text, x, y, scale, color, thickness):
    font = cv2.FONT_HERSHEY_DUPLEX
    cv2.putText(frame, text, (x, y), font, scale, (255, 255, 255), thickness + 10, cv2.LINE_AA)
    cv2.putText(frame, text, (x, y), font, scale, color, thickness, cv2.LINE_AA)


def draw_letter_tiles(frame, word, visible_count, active_idx=-1):
    """Draw chunky colorful spelling blocks centered below the card."""
    letters = list(word.upper())
    n = len(letters)
    gap = 16
    tile_w = min(130, (W - 120 - gap * (n - 1)) // max(1, n))
    tile_h = int(tile_w * 1.1)
    total_w = n * tile_w + (n - 1) * gap
    start_x = (W - total_w) // 2
    base_y = 1420

    font = cv2.FONT_HERSHEY_DUPLEX
    font_scale = max(1.2, tile_w / 52.0)

    for i in range(min(visible_count, n)):
        tx = start_x + i * (tile_w + gap)
        ty = base_y - (22 if i == active_idx else 0)
        color = TILE_COLORS[i % len(TILE_COLORS)]

        # Tile shadow + colorful block + white border
        cv2.rectangle(frame, (tx + 6, ty + 8), (tx + tile_w + 6, ty + tile_h + 8), (180, 180, 180), -1)
        cv2.rectangle(frame, (tx, ty), (tx + tile_w, ty + tile_h), color, -1)
        cv2.rectangle(frame, (tx, ty), (tx + tile_w, ty + tile_h), (255, 255, 255), 5)

        ch = letters[i]
        (tw, th), _ = cv2.getTextSize(ch, font, font_scale, 5)
        cx = tx + (tile_w - tw) // 2
        cy = ty + (tile_h + th) // 2
        cv2.putText(frame, ch, (cx, cy), font, font_scale, (255, 255, 255), 5, cv2.LINE_AA)


def draw_confetti(frame, t):
    spots = [
        (130, 340), (950, 340), (120, 920), (960, 920),
        (160, 1340), (920, 1340), (540, 1660),
    ]
    for i, (sx, sy) in enumerate(spots):
        r = int(14 + 10 * abs(math.sin(t * 7 + i)))
        color = TILE_COLORS[i % len(TILE_COLORS)]
        cv2.circle(frame, (sx, sy), r, color, -1)
        cv2.circle(frame, (sx, sy), r, (255, 255, 255), 3)


def create_phonics_scene(letter, word, query, narration, scene_idx):
    os.makedirs("assets/downloaded", exist_ok=True)
    os.makedirs("output/phonics_scenes", exist_ok=True)

    img_path = f"assets/downloaded/phonics_{letter.lower()}.png"
    audio_path = f"output/phonics_scenes/scene_{scene_idx}.mp3"
    silent_path = f"output/phonics_scenes/scene_{scene_idx}_silent.mp4"
    final_scene_path = f"output/phonics_scenes/scene_{scene_idx}_final.mp4"

    fetch_openverse_image(query, img_path)
    generate_voiceover(narration, audio_path)
    voice = AudioFileClip(audio_path)

    total_dur = max(voice.duration + 0.8, 5.5)
    total_frames = int(total_dur * FPS)
    intro_frames = int(total_frames * 0.30)
    spell_frames = int(total_frames * 0.45)
    celebrate_frames = total_frames - intro_frames - spell_frames

    card_img = fit_to_card(cv2.imread(img_path))
    bg_color = BG_PALETTE[scene_idx % len(BG_PALETTE)]
    out = cv2.VideoWriter(silent_path, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

    big_text = f"{letter.upper()} {letter.lower()}"
    font = cv2.FONT_HERSHEY_DUPLEX

    # Phase 1: Giant Bouncing Letter Intro
    for f in range(intro_frames):
        p = f / max(1, intro_frames - 1)
        pop = elastic_pop(min(1.0, p * 1.5))
        scale = max(0.5, 6.0 * pop)
        frame = np.full((H, W, 3), bg_color, dtype=np.uint8)

        (tw, th), _ = cv2.getTextSize(big_text, font, scale, 14)
        x = max(20, (W - tw) // 2)
        y = (H + th) // 2 - 80
        draw_outlined_text(frame, big_text, x, y, scale, (35, 65, 220), 14)
        out.write(frame)

    # Phase 2: Picture Pop-In + Letter-by-Letter Spelling Tiles
    num_letters = len(word)
    for f in range(spell_frames):
        p = f / max(1, spell_frames - 1)
        frame = np.full((H, W, 3), bg_color, dtype=np.uint8)

        # Header banner: "A is for..."
        header = f"{letter.upper()} IS FOR..."
        (tw, _), _ = cv2.getTextSize(header, font, 2.2, 6)
        draw_outlined_text(frame, header, (W - tw) // 2, 340, 2.2, (40, 35, 110), 6)

        # Pop-in picture card
        card_scale = elastic_pop(min(1.0, p * 2.5))
        cur_size = max(40, int(CARD_SIZE * card_scale))
        scaled_card = cv2.resize(card_img, (cur_size, cur_size), interpolation=cv2.INTER_AREA)
        cx = (W - cur_size) // 2
        cy = CARD_Y + (CARD_SIZE - cur_size) // 2

        # Clip safely to frame bounds
        x1, y1 = max(0, cx), max(0, cy)
        x2, y2 = min(W, cx + cur_size), min(H, cy + cur_size)
        frame[y1:y2, x1:x2] = scaled_card[y1 - cy : y2 - cy, x1 - cx : x2 - cx]
        cv2.rectangle(frame, (x1, y1), (x2, y2), (60, 60, 60), 6)

        # Reveal spelling tiles one by one
        visible = min(num_letters, int(p * num_letters) + 1)
        draw_letter_tiles(frame, word, visible, active_idx=visible - 1)
        out.write(frame)

    # Phase 3: Celebration Bounce + Confetti
    for f in range(celebrate_frames):
        t = f / FPS
        frame = np.full((H, W, 3), bg_color, dtype=np.uint8)

        header = f"{letter.upper()} - {word.upper()}!"
        (tw, _), _ = cv2.getTextSize(header, font, 2.3, 7)
        draw_outlined_text(frame, header, (W - tw) // 2, 340, 2.3, (25, 110, 45), 7)

        y_shift = int(20 * math.sin(2 * math.pi * 2.2 * t))
        cy = CARD_Y + y_shift
        cv2.rectangle(
            frame,
            (CARD_X + 12, cy + 12),
            (CARD_X + CARD_SIZE + 12, cy + CARD_SIZE + 12),
            (185, 185, 185),
            -1,
        )
        frame[cy : cy + CARD_SIZE, CARD_X : CARD_X + CARD_SIZE] = card_img
        cv2.rectangle(frame, (CARD_X, cy), (CARD_X + CARD_SIZE, cy + CARD_SIZE), (60, 60, 60), 6)

        active_tile = int(t * 6) % num_letters
        draw_letter_tiles(frame, word, num_letters, active_idx=active_tile)
        draw_confetti(frame, t)
        out.write(frame)

    out.release()

    video = VideoFileClip(silent_path).with_audio(voice)
    video.write_videofile(final_scene_path, codec="libx264", audio_codec="aac", logger=None)
    video.close()
    voice.close()
    return final_scene_path


def build_phonics_short(scenes, music_path="assets/bg_music.mp3", output_path="output/kids_phonics_short.mp4"):
    scene_files = []
    for idx, (letter, word, query, narration) in enumerate(scenes):
        print(f"--- Building Phonics Scene {idx + 1}: {letter} for {word} ---")
        scene_files.append(create_phonics_scene(letter, word, query, narration, idx))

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
    abc_episode = [
        ("A", "Apple", "red apple cartoon", "A! A is for Apple! A, P, P, L, E. Yummy Apple!"),
        ("B", "Bear", "cute bear cartoon", "B! B is for Bear! B, E, A, R. Friendly Bear!"),
        ("C", "Cat", "cute cat cartoon", "C! C is for Cat! C, A, T. Meow! Cute Cat!"),
    ]
    build_phonics_short(abc_episode)
