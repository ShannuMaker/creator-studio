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
CARD_Y = 470

VOICE_NAME = "en-US-AnaNeural"
VOICE_RATE = "+0%"
VOICE_PITCH = "+4Hz"

BG_PALETTE = [
    (255, 225, 190),  # Soft Lavender-Blue
    (180, 245, 255),  # Warm Cream-Yellow
    (210, 245, 200),  # Pastel Mint
    (235, 210, 255),  # Bubblegum Pink
]


def generate_voiceover(text, output_path):
    async def _save():
        communicate = edge_tts.Communicate(
            text, voice=VOICE_NAME, rate=VOICE_RATE, pitch=VOICE_PITCH
        )
        await communicate.save(output_path)

    asyncio.run(_save())


def is_colorful(img, min_colorful_ratio=0.03):
    """Return True only if the image has enough bright, saturated colors (skips gray/B&W icons)."""
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    colorful_pixels = np.sum((hsv[:, :, 1] > 50) & (hsv[:, :, 2] > 40))
    total_pixels = img.shape[0] * img.shape[1]
    return (colorful_pixels / total_pixels) >= min_colorful_ratio


def fetch_openverse_image(query, save_path):
    url = "https://api.openverse.org/v1/images/"
    headers = {"User-Agent": "KidsColoringShortsBot/1.0"}

    words = [w for w in query.split() if w.lower() not in ("cute", "colorful", "cartoon")]
    base_word = words[0] if words else query

    # Try strict illustration search first, then broaden if needed
    search_attempts = [
        {"q": query, "category": "illustration", "license": "cc0,pdm"},
        {"q": f"{base_word} illustration", "category": "illustration", "license": "cc0,pdm"},
        {"q": base_word, "category": "illustration", "license": "cc0,pdm,by"},
        {"q": f"{base_word} cartoon", "license": "cc0,pdm,by"},
    ]

    for extra_params in search_attempts:
        params = {
            **extra_params,
            "mature": "false",
            "page_size": 20,  # Max allowed for anonymous Openverse requests
        }
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=15)
            if resp.status_code != 200:
                print(f"[Openverse {resp.status_code}] skipped '{params['q']}'")
                continue
        except Exception as e:
            print(f"[Request Error] {e}")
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
                    if img is None or img.shape[0] < 150 or img.shape[1] < 150:
                        continue

                    if img.ndim == 2:
                        continue
                    elif img.shape[2] == 4:
                        alpha = img[:, :, 3:4].astype(np.float32) / 255.0
                        bgr = img[:, :, :3].astype(np.float32)
                        white = np.ones_like(bgr) * 255.0
                        img = (bgr * alpha + white * (1.0 - alpha)).astype(np.uint8)

                    if not is_colorful(img):
                        continue

                    cv2.imwrite(save_path, img)
                    print(f"[Fetched Colorful] '{params['q']}' -> {save_path}")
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


def extract_color_layers(card_img, k=6):
    """Split the cartoon into distinct color regions using K-means clustering."""
    pixels = card_img.reshape((-1, 3)).astype(np.float32)
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 10, 1.0)
    _, labels, centers = cv2.kmeans(pixels, k, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
    label_map = labels.reshape((CARD_SIZE, CARD_SIZE))

    layers = []
    for cid, center in enumerate(centers):
        # Skip pure white background clusters
        if np.mean(center) > 235:
            continue
        mask = label_map == cid
        area = int(np.sum(mask))
        if area < 400:
            continue
        ys, xs = np.where(mask)
        cx, cy = int(np.mean(xs)), int(np.mean(ys))
        layers.append((area, mask, (cx, cy), tuple(int(c) for c in center)))

    # Splash largest color areas first
    layers.sort(key=lambda x: x[0], reverse=True)
    return layers


def draw_centered_text(frame, text, y, scale=2.1, color=(40, 40, 40), thickness=6):
    font = cv2.FONT_HERSHEY_DUPLEX
    (tw, th), _ = cv2.getTextSize(text, font, scale, thickness)
    x = max(20, (W - tw) // 2)
    cv2.putText(frame, text, (x, y), font, scale, (255, 255, 255), thickness + 8, cv2.LINE_AA)
    cv2.putText(frame, text, (x, y), font, scale, color, thickness, cv2.LINE_AA)


def compose_frame(card_img, bg_color, top_text, bottom_text, zoom=1.0, stars=False, t=0.0):
    frame = np.full((H, W, 3), bg_color, dtype=np.uint8)

    # Apply subtle zoom pulse during celebration
    if zoom != 1.0:
        zw = int(CARD_SIZE * zoom)
        resized = cv2.resize(card_img, (zw, zw), interpolation=cv2.INTER_LINEAR)
        start = (zw - CARD_SIZE) // 2
        card_display = resized[start : start + CARD_SIZE, start : start + CARD_SIZE]
    else:
        card_display = card_img

    # Card shadow and border
    cv2.rectangle(
        frame,
        (CARD_X + 14, CARD_Y + 14),
        (CARD_X + CARD_SIZE + 14, CARD_Y + CARD_SIZE + 14),
        (190, 190, 190),
        -1,
    )
    frame[CARD_Y : CARD_Y + CARD_SIZE, CARD_X : CARD_X + CARD_SIZE] = card_display
    cv2.rectangle(frame, (CARD_X, CARD_Y), (CARD_X + CARD_SIZE, CARD_Y + CARD_SIZE), (60, 60, 60), 6)

    draw_centered_text(frame, top_text, 290, scale=2.1, color=(40, 30, 110), thickness=6)
    if bottom_text:
        draw_centered_text(frame, bottom_text, 1520, scale=2.5, color=(20, 90, 210), thickness=7)

    if stars:
        spots = [(150, 380), (930, 380), (140, 1380), (940, 1380), (540, 1650)]
        for i, (sx, sy) in enumerate(spots):
            r = int(14 + 10 * abs(math.sin(t * 7 + i)))
            cv2.circle(frame, (sx, sy), r, (0, 215, 255), -1)
            cv2.circle(frame, (sx, sy), r, (255, 255, 255), 3)

    return frame


def create_coloring_scene(topic, label, narration, scene_idx):
    os.makedirs("assets/downloaded", exist_ok=True)
    os.makedirs("output/coloring_scenes", exist_ok=True)

    img_path = f"assets/downloaded/color_{scene_idx}.png"
    audio_path = f"output/coloring_scenes/scene_{scene_idx}.mp3"
    silent_path = f"output/coloring_scenes/scene_{scene_idx}_silent.mp4"
    final_scene_path = f"output/coloring_scenes/scene_{scene_idx}_final.mp4"

    fetch_openverse_image(topic, img_path)
    generate_voiceover(narration, audio_path)
    voice = AudioFileClip(audio_path)

    total_dur = max(voice.duration + 0.8, 5.5)
    total_frames = int(total_dur * FPS)
    splash_frames = int(total_frames * 0.65)
    celebrate_frames = total_frames - splash_frames

    target_card = fit_to_card(cv2.imread(img_path))

    # Build a clean black-and-white coloring-page outline base
    gray = cv2.cvtColor(target_card, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150)
    edges = cv2.dilate(edges, np.ones((2, 2), np.uint8), iterations=1)
    outline_mask = edges > 0

    canvas = np.ones_like(target_card) * 255
    canvas[outline_mask] = (30, 30, 30)

    layers = extract_color_layers(target_card, k=6)
    bg_color = BG_PALETTE[scene_idx % len(BG_PALETTE)]
    out = cv2.VideoWriter(silent_path, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

    # Phase 1: Magic Paint-Splash (color-by-color expanding ripple)
    if layers:
        frames_per_layer = max(1, splash_frames // len(layers))
        yy, xx = np.ogrid[:CARD_SIZE, :CARD_SIZE]
        max_r = int(math.hypot(CARD_SIZE, CARD_SIZE))

        for _, mask, (cx, cy), bgr_color in layers:
            for f in range(frames_per_layer):
                progress = (f + 1) / frames_per_layer
                radius = int(progress * max_r * 0.75)
                ripple_mask = ((xx - cx) ** 2 + (yy - cy) ** 2) <= radius ** 2
                reveal = mask & ripple_mask
                canvas[reveal] = target_card[reveal]
                canvas[outline_mask] = (30, 30, 30)  # Keep outlines crisp on top

                frame_card = canvas.copy()
                # Draw a playful paint-splash ring
                if progress < 0.7:
                    cv2.circle(frame_card, (cx, cy), radius, bgr_color, 6)

                out.write(compose_frame(frame_card, bg_color, "LET'S COLOR IT!", ""))
    else:
        for _ in range(splash_frames):
            out.write(compose_frame(target_card, bg_color, "LET'S COLOR IT!", ""))

    # Phase 2: Celebration Zoom-Pulse + Word Reveal
    for f in range(celebrate_frames):
        t = f / FPS
        zoom = 1.0 + 0.04 * abs(math.sin(2 * math.pi * 1.8 * t))
        out.write(
            compose_frame(target_card, bg_color, "SO COLORFUL!", label.upper(), zoom=zoom, stars=True, t=t)
        )

    out.release()

    video = VideoFileClip(silent_path).with_audio(voice)
    video.write_videofile(final_scene_path, codec="libx264", audio_codec="aac", logger=None)
    video.close()
    voice.close()
    return final_scene_path


def build_coloring_short(scenes, music_path="assets/bg_music.mp3", output_path="output/kids_coloring_short.mp4"):
    scene_files = []
    for idx, (topic, label, narration) in enumerate(scenes):
        print(f"--- Coloring Scene {idx + 1}: {label} ---")
        scene_files.append(create_coloring_scene(topic, label, narration, idx))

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
    episode = [
        ("colorful parrot cartoon", "Parrot", "Look at this bird! Let us splash bright colors on it! Wow, a colorful parrot!"),
        ("cute rainbow cartoon", "Rainbow", "Now let us paint the sky! Watch the colors pop! Yay, a bright rainbow!"),
        ("cute ice cream cartoon", "Ice Cream", "One more! Splash the yummy colors on! Mmm, a sweet ice cream!"),
    ]
    build_coloring_short(episode)
