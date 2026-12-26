import os
import math
import cv2
import numpy as np
from moviepy import ImageClip, CompositeVideoClip

WIDTH, HEIGHT = 1280, 720
DURATION = 6  # seconds
FPS = 30

def create_assets():
    os.makedirs("assets", exist_ok=True)
    os.makedirs("output", exist_ok=True)

    # 1. Create starry night background (BGR)
    bg = np.full((HEIGHT, WIDTH, 3), (45, 18, 12), dtype=np.uint8)
    rng = np.random.default_rng(42)
    for _ in range(120):
        x = int(rng.integers(0, WIDTH))
        y = int(rng.integers(0, HEIGHT))
        radius = int(rng.integers(1, 4))
        color = (255, 255, 255) if radius < 3 else (180, 240, 255)
        cv2.circle(bg, (x, y), radius, color, -1)

    # Add a moon in the top-right corner
    cv2.circle(bg, (1080, 140), 65, (140, 235, 255), -1)
    cv2.circle(bg, (1055, 125), 14, (110, 210, 235), -1)
    cv2.circle(bg, (1105, 160), 10, (110, 210, 235), -1)
    cv2.imwrite("assets/space_bg.png", bg)

    # 2. Create transparent cartoon rocket cutout (BGRA: 4th channel = alpha)
    rocket = np.zeros((160, 260, 4), dtype=np.uint8)

    # Exhaust flame (orange + yellow)
    outer_flame = np.array([[10, 80], [65, 55], [65, 105]], np.int32)
    inner_flame = np.array([[30, 80], [65, 65], [65, 95]], np.int32)
    cv2.fillPoly(rocket, [outer_flame], (0, 140, 255, 255))
    cv2.fillPoly(rocket, [inner_flame], (0, 240, 255, 255))

    # Top and bottom fins (red)
    top_fin = np.array([[70, 50], [120, 50], [65, 15]], np.int32)
    bot_fin = np.array([[70, 110], [120, 110], [65, 145]], np.int32)
    cv2.fillPoly(rocket, [top_fin], (50, 50, 230, 255))
    cv2.fillPoly(rocket, [bot_fin], (50, 50, 230, 255))

    # Main body (white capsule)
    cv2.rectangle(rocket, (65, 48), (190, 112), (245, 245, 245, 255), -1)
    cv2.rectangle(rocket, (65, 48), (190, 112), (40, 40, 40, 255), 3)

    # Nose cone (red)
    nose = np.array([[190, 48], [190, 112], [250, 80]], np.int32)
    cv2.fillPoly(rocket, [nose], (50, 50, 230, 255))
    cv2.polylines(rocket, [nose], True, (40, 40, 40, 255), 3)

    # Cockpit window (light blue with dark rim)
    cv2.circle(rocket, (145, 80), 22, (255, 210, 120, 255), -1)
    cv2.circle(rocket, (145, 80), 22, (40, 40, 40, 255), 3)

    cv2.imwrite("assets/rocket.png", rocket)

def build_animation():
    create_assets()

    bg_clip = ImageClip("assets/space_bg.png").with_duration(DURATION)
    rocket_clip = ImageClip("assets/rocket.png").with_duration(DURATION)

    # Move left-to-right while bouncing smoothly on a sine wave
    def flight_path(t):
        x = -260 + (WIDTH + 260) * (t / DURATION)
        y = 280 + 110 * math.sin(2 * math.pi * 1.5 * t)
        return (x, y)

    animated_rocket = rocket_clip.with_position(flight_path)

    final = CompositeVideoClip([bg_clip, animated_rocket], size=(WIDTH, HEIGHT))
    final.write_videofile(
        "output/rocket_cutout.mp4",
        fps=FPS,
        codec="libx264",
        audio=False
    )

    bg_clip.close()
    rocket_clip.close()
    final.close()

if __name__ == "__main__":
    build_animation()
