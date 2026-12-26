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
CARD_SIZE = 820
CARD_X = (W - CARD_SIZE) // 2
CARD_Y = 470

VOICE_NAME = "en-US-AnaNeural"
VOICE_RATE = "+0%"
VOICE_PITCH = "+4Hz"

BG_PALETTE = [
    (255, 220, 165),  # Sky Blue
    (175, 240, 255),  # Sunny Yellow
    (200, 245, 195),  # Mint Green
    (235, 200, 255),  # Soft Pink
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
    headers = {"User-Agent": "KidsShadowQuizBot/1.0"}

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


def fit_to_card(img, size=CARD_SIZE, pad=40):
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


def create_silhouette(card_img, shadow_color=(85, 45, 65)):
    """Turn all non-white pixels into a clean dark mystery silhouette."""
    gray = cv2.cvtColor(card_img, cv2.COLOR_BGR2GRAY)
    mask = (gray < 240).astype(np.uint8) * 255
    kernel = np.ones((5, 5), np.uint8)
    mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel) > 0

    shadow = np.ones_like(card_img) * 255
    shadow[mask] = shadow_color
    return shadow


def draw_centered_text(frame, text, y, scale=2.1, color=(40, 40, 40), thickness=6):
    font = cv2.FONT_HERSHEY_DUPLEX
    (tw, _), _ = cv2.getTextSize(text, font, scale, thickness)
    x = max(20, (W - tw) // 2)
    cv2.putText(frame, text, (x, y), font, scale, (255, 255, 255), thickness + 8, cv2.LINE_AA)
    cv2.putText(frame, text, (x, y), font, scale, color, thickness, cv2.LINE_AA)


def draw_countdown_badge(frame, number, pulse=1.0):
    """Draw a big colorful 3-2-1 countdown circle below the card."""
    cx, cy = W // 2, 1510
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


def compose_frame(card_img, bg_color, top_text, bottom_text="", y_shift=0, stars=False, t=0.0):
    frame = np.full((H, W, 3), bg_color, dtype=np.uint8)

    cy = CARD_Y + y_shift
    cv2.rectangle(
        frame,
        (CARD_X + 14, cy + 14),
        (CARD_X + CARD_SIZE + 14, cy + CARD_SIZE + 14),
        (185, 185, 185),
        -1,
    )
    frame[cy : cy + CARD_SIZE, CARD_X : CARD_X + CARD_SIZE] = card_img
    cv2.rectangle(frame, (CARD_X, cy), (CARD_X + CARD_SIZE, cy + CARD_SIZE), (60, 60, 60), 6)

    draw_centered_text(frame, top_text, 290, scale=2.0, color=(45, 30, 110), thickness=6)
    if bottom_text:
        draw_centered_text(frame, bottom_text, 1520, scale=2.4, color=(20, 95, 210), thickness=7)

    if stars:
        spots = [(140, 370), (940, 370), (140, 1360), (940, 1360), (540, 1660)]
        for i, (sx, sy) in enumerate(spots):
            r = int(14 + 10 * abs(math.sin(t * 7 + i)))
            cv2.circle(frame, (sx, sy), r, (0, 215, 255), -1)
            cv2.circle(frame, (sx, sy), r, (255, 255, 255), 3)

    return frame


def create_shadow_scene(topic, label, narration, scene_idx):
    os.makedirs("assets/downloaded", exist_ok=True)
    os.makedirs("output/shadow_scenes", exist_ok=True)

    img_path = f"assets/downloaded/shadow_{scene_idx}.png"
    audio_path = f"output/shadow_scenes/scene_{scene_idx}.mp3"
    silent_path = f"output/shadow_scenes/scene_{scene_idx}_silent.mp4"
    final_scene_path = f"output/shadow_scenes/scene_{scene_idx}_final.mp4"

    fetch_openverse_image(topic, img_path)
    generate_voiceover(narration, audio_path)
    voice = AudioFileClip(audio_path)

    total_dur = max(voice.duration + 0.8, 6.0)
    total_frames = int(total_dur * FPS)
    guess_frames = int(total_frames * 0.58)
    reveal_frames = int(total_frames * 0.14)
    celebrate_frames = total_frames - guess_frames - reveal_frames

    target_card = fit_to_card(cv2.imread(img_path))
    shadow_card = create_silhouette(target_card)
    bg_color = BG_PALETTE[scene_idx % len(BG_PALETTE)]

    out = cv2.VideoWriter(silent_path, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

    # Phase 1: Mystery Shadow + Pulsing '?' + 3-2-1 Countdown
    for f in range(guess_frames):
        t = f / FPS
        p = f / max(1, guess_frames)

        # Gentle wobble on the shadow card
        card_display = shadow_card.copy()
        q_scale = 4.2 + 0.4 * math.sin(t * 7)
        font = cv2.FONT_HERSHEY_DUPLEX
        (qw, qh), _ = cv2.getTextSize("?", font, q_scale, 10)
        qx = (CARD_SIZE - qw) // 2
        qy = (CARD_SIZE + qh) // 2
        cv2.putText(card_display, "?", (qx, qy), font, q_scale, (255, 255, 255), 18, cv2.LINE_AA)
        cv2.putText(card_display, "?", (qx, qy), font, q_scale, (0, 195, 255), 10, cv2.LINE_AA)

        frame = compose_frame(card_display, bg_color, "WHOSE SHADOW IS THIS?")

        # Show 3 -> 2 -> 1 countdown
        countdown_num = 3 if p < 0.34 else (2 if p < 0.67 else 1)
        pulse = 1.0 + 0.08 * abs(math.sin(t * 8))
        draw_countdown_badge(frame, countdown_num, pulse=pulse)
        out.write(frame)

    # Phase 2: Circular Spotlight Wipe Reveal
    yy, xx = np.ogrid[:CARD_SIZE, :CARD_SIZE]
    cx, cy = CARD_SIZE // 2, CARD_SIZE // 2
    max_r = int(math.hypot(cx, cy)) + 10

    for f in range(reveal_frames):
        progress = (f + 1) / max(1, reveal_frames)
        radius = int(progress * max_r)
        mask = ((xx - cx) ** 2 + (yy - cy) ** 2) <= radius ** 2

        blended = shadow_card.copy()
        blended[mask] = target_card[mask]
        cv2.circle(blended, (cx, cy), radius, (0, 225, 255), 10)  # Golden spotlight ring

        frame = compose_frame(blended, bg_color, "IT IS A...", label.upper() + "!")
        out.write(frame)

    # Phase 3: Celebration Bounce + Twinkling Stars
    for f in range(celebrate_frames):
        t = f / FPS
        y_shift = int(22 * math.sin(2 * math.pi * 2.2 * t))
        frame = compose_frame(
            target_card, bg_color, "YOU GUESSED IT!", label.upper() + "!", y_shift=y_shift, stars=True, t=t
        )
        out.write(frame)

    out.release()

    video = VideoFileClip(silent_path).with_audio(voice)
    video.write_videofile(final_scene_path, codec="libx264", audio_codec="aac", logger=None)
    video.close()
    voice.close()
    return final_scene_path


def build_shadow_quiz(scenes, music_path="assets/bg_music.mp3", output_path="output/kids_shadow_quiz.mp4"):
    scene_files = []
    for idx, (topic, label, narration) in enumerate(scenes):
        print(f"--- Building Shadow Quiz Scene {idx + 1}: {label} ---")
        scene_files.append(create_shadow_scene(topic, label, narration, idx))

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
    quiz_episode = [
        (
            "cute elephant cartoon",
            "Elephant",
            "Whose shadow is this? It has a long trunk and big ears! Three, two, one! It is an Elephant!",
        ),
        (
            "cute lion cartoon",
            "Lion",
            "Next shadow! It is the king of the jungle! Three, two, one! Roar! It is a Lion!",
        ),
        (
            "cute penguin cartoon",
            "Penguin",
            "Last one! This cute bird loves snow and ice! Three, two, one! It is a Penguin!",
        ),
    ]
    build_shadow_quiz(quiz_episode)
