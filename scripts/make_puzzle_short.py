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

# 3x3 Puzzle Board (810 is cleanly divisible by 3 -> 270x270 per piece)
GRID_N = 3
PIECE_SIZE = 270
BOARD_SIZE = PIECE_SIZE * GRID_N
BOARD_X = (W - BOARD_SIZE) // 2
BOARD_Y = 470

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
    headers = {"User-Agent": "KidsPuzzleShortsBot/1.0"}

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


def fit_to_board(img, size=BOARD_SIZE, pad=30):
    h, w = img.shape[:2]
    max_dim = size - 2 * pad
    scale = min(max_dim / w, max_dim / h)
    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)

    board = np.ones((size, size, 3), dtype=np.uint8) * 255
    ox, oy = (size - nw) // 2, (size - nh) // 2
    board[oy : oy + nh, ox : ox + nw] = resized
    return board


def draw_centered_text(frame, text, y, scale=2.0, color=(40, 40, 40), thickness=6):
    font = cv2.FONT_HERSHEY_DUPLEX
    (tw, _), _ = cv2.getTextSize(text, font, scale, thickness)
    x = max(20, (W - tw) // 2)
    cv2.putText(frame, text, (x, y), font, scale, (255, 255, 255), thickness + 8, cv2.LINE_AA)
    cv2.putText(frame, text, (x, y), font, scale, color, thickness, cv2.LINE_AA)


def paste_piece(frame, piece, x, y, border_color=(70, 70, 70)):
    """Paste a puzzle piece safely onto the frame even when partially off-screen."""
    h, w = piece.shape[:2]
    x1, y1 = max(0, x), max(0, y)
    x2, y2 = min(W, x + w), min(H, y + h)
    if x2 <= x1 or y2 <= y1:
        return

    frame[y1:y2, x1:x2] = piece[y1 - y : y2 - y, x1 - x : x2 - x]
    cv2.rectangle(frame, (x1, y1), (x2 - 1, y2 - 1), border_color, 4)


def ease_out_cubic(p):
    p = max(0.0, min(1.0, p))
    return 1.0 - (1.0 - p) ** 3


def create_puzzle_scene(topic, label, narration, scene_idx):
    os.makedirs("assets/downloaded", exist_ok=True)
    os.makedirs("output/puzzle_scenes", exist_ok=True)

    img_path = f"assets/downloaded/puzzle_{scene_idx}.png"
    audio_path = f"output/puzzle_scenes/scene_{scene_idx}.mp3"
    silent_path = f"output/puzzle_scenes/scene_{scene_idx}_silent.mp4"
    final_scene_path = f"output/puzzle_scenes/scene_{scene_idx}_final.mp4"

    fetch_openverse_image(topic, img_path)
    generate_voiceover(narration, audio_path)
    voice = AudioFileClip(audio_path)

    total_dur = max(voice.duration + 0.8, 6.0)
    total_frames = int(total_dur * FPS)
    puzzle_frames = int(total_frames * 0.68)
    celebrate_frames = total_frames - puzzle_frames

    board_img = fit_to_board(cv2.imread(img_path))
    bg_color = BG_PALETTE[scene_idx % len(BG_PALETTE)]

    # Slice the board into 9 pieces
    pieces = []
    for r in range(GRID_N):
        for c in range(GRID_N):
            py, px = r * PIECE_SIZE, c * PIECE_SIZE
            piece = board_img[py : py + PIECE_SIZE, px : px + PIECE_SIZE].copy()
            target_x = BOARD_X + px
            target_y = BOARD_Y + py
            # Pick a fun off-screen starting edge
            side = random.choice(["left", "right", "bottom"])
            if side == "left":
                start_x, start_y = -PIECE_SIZE, target_y + random.randint(-120, 120)
            elif side == "right":
                start_x, start_y = W + 20, target_y + random.randint(-120, 120)
            else:
                start_x, start_y = target_x + random.randint(-120, 120), H + 20
            pieces.append((piece, (start_x, start_y), (target_x, target_y)))

    random.shuffle(pieces)
    num_pieces = len(pieces)
    frames_per_piece = max(1, puzzle_frames // num_pieces)

    out = cv2.VideoWriter(silent_path, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

    # Phase 1: Pieces fly in one-by-one and snap into the 3x3 grid
    for f in range(puzzle_frames):
        cur_idx = min(num_pieces - 1, f // frames_per_piece)
        local_p = (f % frames_per_piece) / max(1, frames_per_piece - 1)
        ease = ease_out_cubic(local_p)

        frame = np.full((H, W, 3), bg_color, dtype=np.uint8)
        draw_centered_text(frame, "SOLVE THE PUZZLE!", 290, scale=2.1, color=(45, 30, 110), thickness=6)

        # Empty puzzle tray with light grid lines
        cv2.rectangle(
            frame,
            (BOARD_X + 14, BOARD_Y + 14),
            (BOARD_X + BOARD_SIZE + 14, BOARD_Y + BOARD_SIZE + 14),
            (185, 185, 185),
            -1,
        )
        cv2.rectangle(
            frame,
            (BOARD_X, BOARD_Y),
            (BOARD_X + BOARD_SIZE, BOARD_Y + BOARD_SIZE),
            (242, 242, 242),
            -1,
        )
        for i in range(1, GRID_N):
            gx = BOARD_X + i * PIECE_SIZE
            gy = BOARD_Y + i * PIECE_SIZE
            cv2.line(frame, (gx, BOARD_Y), (gx, BOARD_Y + BOARD_SIZE), (210, 210, 210), 3)
            cv2.line(frame, (BOARD_X, gy), (BOARD_X + BOARD_SIZE, gy), (210, 210, 210), 3)
        cv2.rectangle(
            frame,
            (BOARD_X, BOARD_Y),
            (BOARD_X + BOARD_SIZE, BOARD_Y + BOARD_SIZE),
            (70, 70, 70),
            6,
        )

        # Draw already-snapped pieces
        for i in range(cur_idx):
            piece, _, (tx, ty) = pieces[i]
            paste_piece(frame, piece, tx, ty, border_color=(200, 200, 200))

        # Draw currently flying piece
        piece, (sx, sy), (tx, ty) = pieces[cur_idx]
        cx = int(sx + (tx - sx) * ease)
        cy = int(sy + (ty - sy) * ease)
        paste_piece(frame, piece, cx, cy, border_color=(0, 195, 255))

        # Progress counter at the bottom
        draw_centered_text(
            frame, f"PIECE {cur_idx + 1} / {num_pieces}", 1500, scale=1.9, color=(60, 60, 120), thickness=5
        )
        out.write(frame)

    # Phase 2: Seamless Reveal + Celebration Bounce + Twinkling Stars
    for f in range(celebrate_frames):
        t = f / FPS
        frame = np.full((H, W, 3), bg_color, dtype=np.uint8)

        draw_centered_text(frame, "PUZZLE COMPLETE!", 290, scale=2.1, color=(25, 120, 45), thickness=6)
        draw_centered_text(frame, f"IT'S A {label.upper()}!", 1520, scale=2.3, color=(20, 95, 210), thickness=7)

        y_shift = int(20 * math.sin(2 * math.pi * 2.2 * t))
        by = BOARD_Y + y_shift
        cv2.rectangle(
            frame,
            (BOARD_X + 14, by + 14),
            (BOARD_X + BOARD_SIZE + 14, by + BOARD_SIZE + 14),
            (180, 180, 180),
            -1,
        )
        frame[by : by + BOARD_SIZE, BOARD_X : BOARD_X + BOARD_SIZE] = board_img
        cv2.rectangle(
            frame, (BOARD_X, by), (BOARD_X + BOARD_SIZE, by + BOARD_SIZE), (0, 210, 255), 10
        )

        spots = [(140, 380), (940, 380), (140, 1360), (940, 1360), (540, 1660)]
        for i, (sx, sy) in enumerate(spots):
            r = int(14 + 10 * abs(math.sin(t * 7 + i)))
            cv2.circle(frame, (sx, sy), r, (0, 215, 255), -1)
            cv2.circle(frame, (sx, sy), r, (255, 255, 255), 3)

        out.write(frame)

    out.release()

    video = VideoFileClip(silent_path).with_audio(voice)
    video.write_videofile(final_scene_path, codec="libx264", audio_codec="aac", logger=None)
    video.close()
    voice.close()
    return final_scene_path


def build_puzzle_short(scenes, music_path="assets/bg_music.mp3", output_path="output/kids_puzzle_short.mp4"):
    scene_files = []
    for idx, (topic, label, narration) in enumerate(scenes):
        print(f"--- Building Puzzle Scene {idx + 1}: {label} ---")
        scene_files.append(create_puzzle_scene(topic, label, narration, idx))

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
            "cute giraffe cartoon",
            "Giraffe",
            "Let us solve this puzzle! Watch the pieces fly in! Can you guess who it is? Yay, it is a tall Giraffe!",
        ),
        (
            "cartoon fire truck",
            "Fire Truck",
            "Next puzzle! Put the pieces together! Nee-naw, nee-naw! Awesome, it is a red Fire Truck!",
        ),
        (
            "cute turtle cartoon",
            "Turtle",
            "Last puzzle! Almost done! Look at that cute shell! Hooray, it is a happy Turtle!",
        ),
    ]
    build_puzzle_short(puzzle_episode)
