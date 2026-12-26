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

# Cheerful neural voice for kids ("en-US-AnaNeural" = child, "en-US-JennyNeural" = warm storyteller)
VOICE_NAME = "en-US-AnaNeural"
VOICE_RATE = "+0%"     # Try "+5%" for faster energy or "-5%" for toddlers
VOICE_PITCH = "+4Hz"   # Slightly brighter, upbeat tone

# Cheerful pastel backgrounds (BGR format) for each scene
BG_PALETTE = [
    (250, 220, 135),  # Sky Blue
    (160, 235, 255),  # Sunny Yellow
    (195, 240, 175),  # Mint Green
    (220, 195, 255),  # Soft Pink
]


def generate_voiceover(text, output_path, voice=VOICE_NAME, rate=VOICE_RATE, pitch=VOICE_PITCH):
    """Generate an expressive neural voiceover MP3 using edge-tts."""
    async def _save():
        communicate = edge_tts.Communicate(text, voice=voice, rate=rate, pitch=pitch)
        await communicate.save(output_path)

    asyncio.run(_save())


def fetch_openverse_image(query, save_path):
    """Fetch a free CC0/Public Domain kid-safe illustration from Openverse."""
    url = "https://api.openverse.org/v1/images/"
    params = {
        "q": query,
        "category": "illustration",
        "license": "cc0,pdm",
        "mature": "false",
        "page_size": 10,
    }
    headers = {"User-Agent": "KidsShortsBot/1.0"}

    resp = requests.get(url, params=params, headers=headers, timeout=15)
    resp.raise_for_status()
    results = resp.json().get("results", [])

    for item in results:
        img_url = item.get("url") or item.get("thumbnail")
        if not img_url:
            continue
        try:
            r = requests.get(img_url, headers=headers, timeout=15)
            r.raise_for_status()
            arr = np.frombuffer(r.content, np.uint8)
            img = cv2.imdecode(arr, cv2.IMREAD_UNCHANGED)
            if img is None or img.shape[0] < 150 or img.shape[1] < 150:
                continue

            # Convert grayscale or transparent RGBA cleanly onto pure white
            if img.ndim == 2:
                img = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
            elif img.shape[2] == 4:
                alpha = img[:, :, 3:4].astype(np.float32) / 255.0
                bgr = img[:, :, :3].astype(np.float32)
                white = np.ones_like(bgr) * 255.0
                img = (bgr * alpha + white * (1.0 - alpha)).astype(np.uint8)

            cv2.imwrite(save_path, img)
            print(f"[Fetched] {query} -> {save_path}")
            return save_path
        except Exception:
            continue

    raise RuntimeError(f"Could not download a valid image for '{query}'")


def fit_to_card(img, size=CARD_SIZE, pad=40):
    """Scale image proportionally and center it on a white square card."""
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


def draw_centered_text(frame, text, y, scale=2.0, color=(40, 40, 40), thickness=6):
    font = cv2.FONT_HERSHEY_DUPLEX
    (tw, th), _ = cv2.getTextSize(text, font, scale, thickness)
    x = max(20, (W - tw) // 2)
    cv2.putText(frame, text, (x, y), font, scale, (255, 255, 255), thickness + 8, cv2.LINE_AA)
    cv2.putText(frame, text, (x, y), font, scale, color, thickness, cv2.LINE_AA)


def compose_vertical_frame(card_img, bg_color, top_text, bottom_text, y_shift=0, stars=False, t=0.0):
    """Place the drawing card, banners, and optional twinkling stars on a 9:16 frame."""
    frame = np.full((H, W, 3), bg_color, dtype=np.uint8)

    cy = CARD_Y + y_shift
    cv2.rectangle(
        frame,
        (CARD_X + 14, cy + 14),
        (CARD_X + CARD_SIZE + 14, cy + CARD_SIZE + 14),
        (190, 190, 190),
        -1,
    )
    frame[cy : cy + CARD_SIZE, CARD_X : CARD_X + CARD_SIZE] = card_img
    cv2.rectangle(frame, (CARD_X, cy), (CARD_X + CARD_SIZE, cy + CARD_SIZE), (60, 60, 60), 6)

    draw_centered_text(frame, top_text, 290, scale=2.1, color=(35, 35, 90), thickness=6)
    if bottom_text:
        draw_centered_text(frame, bottom_text, 1520, scale=2.5, color=(20, 70, 210), thickness=7)

    if stars:
        star_spots = [(150, 380), (930, 380), (140, 1380), (940, 1380), (540, 1650)]
        for i, (sx, sy) in enumerate(star_spots):
            r = int(14 + 10 * abs(math.sin(t * 6 + i)))
            cv2.circle(frame, (sx, sy), r, (0, 215, 255), -1)
            cv2.circle(frame, (sx, sy), r, (255, 255, 255), 3)

    return frame


def create_scene(topic, label, narration, scene_idx):
    os.makedirs("assets/downloaded", exist_ok=True)
    os.makedirs("output/scenes", exist_ok=True)

    img_path = f"assets/downloaded/scene_{scene_idx}.png"
    audio_path = f"output/scenes/scene_{scene_idx}.mp3"
    silent_path = f"output/scenes/scene_{scene_idx}_silent.mp4"
    final_scene_path = f"output/scenes/scene_{scene_idx}_final.mp4"

    # 1. Fetch image & generate neural voiceover
    fetch_openverse_image(topic, img_path)
    generate_voiceover(narration, audio_path)
    voice = AudioFileClip(audio_path)

    # Sync animation length to voiceover duration
    total_dur = max(voice.duration + 0.8, 5.5)
    total_frames = int(total_dur * FPS)
    draw_frames = int(total_frames * 0.55)
    fade_frames = int(total_frames * 0.15)
    bounce_frames = total_frames - draw_frames - fade_frames

    # 2. Prepare card & extract contours
    raw_img = cv2.imread(img_path)
    target_card = fit_to_card(raw_img)
    canvas = np.ones_like(target_card) * 255

    gray = cv2.cvtColor(target_card, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    contours = sorted(contours, key=cv2.contourArea, reverse=True)

    segments = []
    for c in contours:
        for i in range(1, len(c)):
            segments.append((tuple(c[i - 1][0]), tuple(c[i][0])))

    bg_color = BG_PALETTE[scene_idx % len(BG_PALETTE)]
    out = cv2.VideoWriter(silent_path, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

    # Phase 1: Whiteboard Sketching
    segs_per_frame = max(1, len(segments) // max(1, draw_frames))
    idx = 0
    for f in range(draw_frames):
        end_idx = min(len(segments), idx + segs_per_frame)
        last_pt = None
        for pt1, pt2 in segments[idx:end_idx]:
            cv2.line(canvas, pt1, pt2, (20, 20, 20), 3)
            last_pt = pt2
        idx = end_idx

        frame_card = canvas.copy()
        if last_pt is not None:
            cv2.circle(frame_card, last_pt, 10, (0, 0, 255), -1)

        frame = compose_vertical_frame(frame_card, bg_color, "GUESS WHAT IT IS!", "")
        out.write(frame)

    # Phase 2: Color Reveal Fade-In
    for f in range(fade_frames):
        alpha = (f + 1) / max(1, fade_frames)
        blended = cv2.addWeighted(target_card, alpha, canvas, 1.0 - alpha, 0)
        frame = compose_vertical_frame(blended, bg_color, "IT IS A...", label.upper())
        out.write(frame)

    # Phase 3: 2D Bounce Celebration + Twinkling Stars
    for f in range(bounce_frames):
        t = f / FPS
        y_shift = int(24 * math.sin(2 * math.pi * 2.2 * t))
        frame = compose_vertical_frame(
            target_card, bg_color, "GREAT JOB!", label.upper(), y_shift=y_shift, stars=True, t=t
        )
        out.write(frame)

    out.release()

    video = VideoFileClip(silent_path).with_audio(voice)
    video.write_videofile(final_scene_path, codec="libx264", audio_codec="aac", logger=None)
    video.close()
    voice.close()
    return final_scene_path


def build_youtube_short(scenes, music_path="assets/bg_music.mp3", output_path="output/kids_short_9_16.mp4"):
    scene_files = []
    for idx, (topic, label, narration) in enumerate(scenes):
        print(f"--- Building Scene {idx + 1}: {label} ---")
        scene_files.append(create_scene(topic, label, narration, idx))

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
    episode_scenes = [
        ("cute dinosaur cartoon", "Dinosaur", "Hello friends! Can you guess what we are drawing? Roar! It is a happy dinosaur!"),
        ("cartoon rocket space", "Rocket", "Now let us draw the next one! Three, two, one, blast off! It is a space rocket!"),
        ("cute butterfly cartoon", "Butterfly", "Last one! Watch the colorful wings appear! Yay! It is a pretty butterfly!"),
    ]
    build_youtube_short(episode_scenes)
