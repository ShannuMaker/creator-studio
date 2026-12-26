import os
import math
import time
import random
import asyncio
import subprocess
import cv2
import numpy as np
import edge_tts
from moviepy import (
    VideoFileClip,
    AudioFileClip,
    CompositeAudioClip,
    concatenate_videoclips,
)
from moviepy.audio.fx import AudioLoop

W, H = 1080, 1920
FPS = 30
VOICE_NAME = "en-US-AnaNeural"
BG_PALETTE = [
    (255, 225, 175),
    (180, 245, 255),
    (200, 245, 195),
    (235, 205, 255),
]
TILE_COLORS = [
    (75, 110, 255),
    (40, 180, 255),
    (80, 200, 120),
    (235, 155, 55),
    (215, 100, 190),
]


ACTIVE_LANG = "en"


def set_language(lang="en"):
    global ACTIVE_LANG
    ACTIVE_LANG = lang or "en"


def make_voice(text, out_mp3, rate="+0%"):
    from app.brand_lang import translate_text, get_voice_for_lang

    spoken_text = translate_text(text, ACTIVE_LANG)
    voice_name = get_voice_for_lang(ACTIVE_LANG)

    async def _run():
        await edge_tts.Communicate(spoken_text, voice=voice_name, rate=rate, pitch="+4Hz").save(out_mp3)

    last_err = None
    for attempt in range(3):
        try:
            asyncio.run(_run())
            if os.path.exists(out_mp3) and os.path.getsize(out_mp3) > 100:
                return
        except Exception as e:
            last_err = e
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError(f"edge-tts failed after 3 attempts: {last_err}")


def make_reveal_audio(hook_text, reveal_text, out_mp3, pause_sec=0.85, rate="+0%"):
    """Build 2-part synced audio: [Hook + Countdown] + [Thinking Pause] + [Reveal].
    Returns (reveal_start_sec, total_sec) so visuals never spoil before reveal_text speaks.
    """
    base = out_mp3[:-4] if out_mp3.endswith(".mp3") else out_mp3
    hook_mp3 = f"{base}_hook.mp3"
    rev_mp3 = f"{base}_rev.mp3"
    make_voice(hook_text, hook_mp3, rate=rate)
    make_voice(reveal_text, rev_mp3, rate=rate)

    c_hook = AudioFileClip(hook_mp3)
    hook_dur = float(c_hook.duration)
    c_hook.close()

    c_rev = AudioFileClip(rev_mp3)
    rev_dur = float(c_rev.duration)
    c_rev.close()

    subprocess.run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-i", hook_mp3,
            "-f", "lavfi", "-t", f"{pause_sec:.3f}", "-i", "anullsrc=r=44100:cl=stereo",
            "-i", rev_mp3,
            "-filter_complex",
            "[0:a]aresample=44100,aformat=channel_layouts=stereo[a0];"
            "[2:a]aresample=44100,aformat=channel_layouts=stereo[a2];"
            "[a0][1:a][a2]concat=n=3:v=0:a=1[out]",
            "-map", "[out]",
            "-c:a", "libmp3lame", "-q:a", "4",
            out_mp3,
        ],
        check=True,
    )
    reveal_start = max(3.6, hook_dur + pause_sec)
    total_dur = max(reveal_start + rev_dur + 0.55, reveal_start + 1.9)
    return reveal_start, total_dur


def _zoom_crop(img, cx, cy, zoom):
    """Smooth zoomed crop centered near (cx, cy), resized cleanly back to square card size."""
    sz = img.shape[0]
    if zoom <= 1.005:
        return img
    crop_sz = max(48, int(sz / zoom))
    half = crop_sz // 2
    x1 = max(0, min(sz - crop_sz, int(cx) - half))
    y1 = max(0, min(sz - crop_sz, int(cy) - half))
    return cv2.resize(img[y1 : y1 + crop_sz, x1 : x1 + crop_sz], (sz, sz), interpolation=cv2.INTER_LINEAR)


def _draw_countdown_if_active(frame, f, reveal_f):
    """Show pulsing 3-2-1 badge during the final ~2.1 seconds before reveal."""
    rem = reveal_f - f
    cd_window = int(2.1 * FPS)
    if 0 < rem <= cd_window:
        slot = cd_window / 3.0
        num = 3 if rem > 2 * slot else (2 if rem > slot else 1)
        draw_badge(frame, num, pulse=1.0 + 0.09 * abs(math.sin((f / FPS) * 8.5)))


def _build_curiosity_strokes(card):
    """Split drawing strokes into interior details (first) and outer silhouette (LAST)."""
    gray = cv2.cvtColor(card, cv2.COLOR_BGR2GRAY)
    edges = cv2.Canny(cv2.GaussianBlur(gray, (5, 5), 0), 50, 150)

    fg = (gray < 240).astype(np.uint8) * 255
    fg = cv2.morphologyEx(fg, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
    ext_contours, _ = cv2.findContours(fg, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_NONE)
    outer_band = np.zeros_like(gray)
    cv2.drawContours(outer_band, ext_contours, -1, 255, thickness=22)

    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_NONE)
    inner_c, outer_c = [], []
    for c in contours:
        if len(c) < 4:
            continue
        pts = c[:, 0, :]
        on_outer = float(np.mean(outer_band[pts[:, 1], pts[:, 0]] > 0))
        if on_outer > 0.42:
            outer_c.append(c)
        else:
            inner_c.append(c)

    # Fragment interior strokes: small-to-medium, lightly shuffled in buckets
    inner_c.sort(key=lambda c: cv2.arcLength(c, False))
    if len(inner_c) > 4:
        bkt = max(2, len(inner_c) // 4)
        mixed = []
        for i in range(0, len(inner_c), bkt):
            chunk = inner_c[i : i + bkt]
            random.shuffle(chunk)
            mixed.extend(chunk)
        inner_c = mixed

    # Outer silhouette sorted small-to-large so the main enclosing boundary draws VERY LAST
    outer_c.sort(key=lambda c: cv2.arcLength(c, False))

    inner_segs = [(tuple(c[i - 1][0]), tuple(c[i][0])) for c in inner_c for i in range(1, len(c))]
    outer_segs = [(tuple(c[i - 1][0]), tuple(c[i][0])) for c in outer_c for i in range(1, len(c))]

    if not outer_segs and ext_contours:
        outer_segs = [(tuple(c[i - 1][0]), tuple(c[i][0])) for c in ext_contours for i in range(1, len(c))]

    # If simple clip-art has very few inner edges, break outer strokes into shuffled fragments
    if len(inner_segs) < 35 and len(outer_segs) > 40:
        n_chunks = 10
        csz = max(1, len(outer_segs) // n_chunks)
        chunks = [outer_segs[i : i + csz] for i in range(0, len(outer_segs), csz)]
        random.shuffle(chunks)
        split_at = max(1, (len(chunks) * 6) // 10)
        inner_segs = [s for ch in chunks[:split_at] for s in ch]
        outer_segs = [s for ch in chunks[split_at:] for s in ch]

    return inner_segs, outer_segs



def fit_square(img, size=820, pad=36):
    h, w = img.shape[:2]
    scale = min((size - 2 * pad) / w, (size - 2 * pad) / h)
    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
    resized = cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)
    sq = np.ones((size, size, 3), dtype=np.uint8) * 255
    ox, oy = (size - nw) // 2, (size - nh) // 2
    sq[oy : oy + nh, ox : ox + nw] = resized
    return sq


def draw_text(frame, text, y, scale=2.0, color=(40, 35, 110), thickness=6):
    font = cv2.FONT_HERSHEY_DUPLEX
    (tw, _), _ = cv2.getTextSize(text, font, scale, thickness)
    x = max(20, (W - tw) // 2)
    cv2.putText(frame, text, (x, y), font, scale, (255, 255, 255), thickness + 8, cv2.LINE_AA)
    cv2.putText(frame, text, (x, y), font, scale, color, thickness, cv2.LINE_AA)


def draw_card(frame, card, y_shift=0, border_color=(60, 60, 60), border_w=6):
    sz = card.shape[0]
    cx = (W - sz) // 2
    cy = 470 + y_shift
    cv2.rectangle(frame, (cx + 14, cy + 14), (cx + sz + 14, cy + sz + 14), (185, 185, 185), -1)
    frame[cy : cy + sz, cx : cx + sz] = card
    cv2.rectangle(frame, (cx, cy), (cx + sz, cy + sz), border_color, border_w)


def draw_stars(frame, t):
    for i, (sx, sy) in enumerate([(140, 370), (940, 370), (140, 1360), (940, 1360), (540, 1660)]):
        r = int(14 + 10 * abs(math.sin(t * 7 + i)))
        cv2.circle(frame, (sx, sy), r, (0, 215, 255), -1)
        cv2.circle(frame, (sx, sy), r, (255, 255, 255), 3)


def draw_badge(frame, num, pulse=1.0):
    cx, cy, r = W // 2, 1520, int(95 * pulse)
    color = TILE_COLORS[(num - 1) % len(TILE_COLORS)]
    cv2.circle(frame, (cx + 6, cy + 8), r, (180, 180, 180), -1)
    cv2.circle(frame, (cx, cy), r, color, -1)
    cv2.circle(frame, (cx, cy), r, (255, 255, 255), 7)
    (tw, th), _ = cv2.getTextSize(str(num), cv2.FONT_HERSHEY_DUPLEX, 3.2, 8)
    cv2.putText(frame, str(num), (cx - tw // 2, cy + th // 2), cv2.FONT_HERSHEY_DUPLEX, 3.2, (255, 255, 255), 8, cv2.LINE_AA)


def elastic_pop(p):
    p = max(0.0, min(1.0, p))
    if p in (0.0, 1.0):
        return p
    return 1.0 + math.pow(2, -10 * p) * math.sin((p * 10 - 0.75) * (2 * math.pi / 3))


def finalize_short(scene_clips, style_slug, music_path="assets/bg_music.mp3"):
    from app.brand_lang import load_brand, load_watermark_logo, overlay_watermark_rgb, build_outro_clip

    os.makedirs("output/studio", exist_ok=True)
    brand = load_brand()
    all_paths = list(scene_clips)
    if brand.get("outro_enabled", True):
        all_paths.append(build_outro_clip(lang=ACTIVE_LANG, fps=FPS))

    ts = int(time.time())
    out_path = f"output/studio/{style_slug}_{ACTIVE_LANG}_{ts}.mp4"
    clips = [VideoFileClip(p) for p in all_paths]
    final = concatenate_videoclips(clips, method="compose")

    if brand.get("watermark_enabled", True):
        logo_bgra = load_watermark_logo()
        final = final.image_transform(lambda frame: overlay_watermark_rgb(frame, brand, logo_bgra))

    if music_path and os.path.exists(music_path):
        bg = AudioFileClip(music_path)
        bg = bg.with_effects([AudioLoop(duration=final.duration)]) if bg.duration < final.duration else bg.subclipped(0, final.duration)
        bg = bg.with_volume_scaled(0.15)
        final = final.with_audio(CompositeAudioClip([bg, final.audio]))

    final.write_videofile(
        out_path, fps=FPS, codec="libx264", audio_codec="aac",
        ffmpeg_params=["-pix_fmt", "yuv420p"], logger=None,
    )
    for c in clips:
        c.close()
    final.close()
    return out_path


def _mux_scene(silent_mp4, audio_mp3, final_mp4):
    v = VideoFileClip(silent_mp4)
    a = AudioFileClip(audio_mp3)
    v.with_audio(a).write_videofile(final_mp4, codec="libx264", audio_codec="aac", logger=None)
    v.close()
    a.close()


# --- 1. WHITEBOARD SKETCH ---
def render_whiteboard(items):
    os.makedirs("output/tmp", exist_ok=True)
    scenes = []
    for idx, item in enumerate(items):
        label, img = item["label"], cv2.imread(item["file_path"])
        mp3, silent, final = f"output/tmp/wb_{idx}.mp3", f"output/tmp/wb_{idx}_s.mp4", f"output/tmp/wb_{idx}_f.mp4"
        rev_sec, tot_sec = make_reveal_audio(
            "Wait! What am I drawing? Look closely! Three, two, one!",
            f"Yay! It is a {label}!",
            mp3,
            pause_sec=0.85,
        )
        draw_f = int(rev_sec * FPS)
        total_f = int(tot_sec * FPS)
        fade_f = min(int(0.45 * FPS), max(6, (total_f - draw_f) // 3))
        bounce_f = max(1, total_f - draw_f - fade_f)

        card = fit_square(img)
        sz = card.shape[0]
        canvas = np.ones_like(card) * 255
        inner_segs, outer_segs = _build_curiosity_strokes(card)

        inner_f = int(draw_f * 0.64) if inner_segs else 0
        outer_f = max(1, draw_f - inner_f)
        bg = BG_PALETTE[idx % len(BG_PALETTE)]

        out = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
        cam_x, cam_y = float(sz // 2), float(sz // 2)
        if inner_segs:
            cam_x, cam_y = float(inner_segs[0][0][0]), float(inner_segs[0][0][1])

        in_pos, out_pos = 0, 0
        for f in range(draw_f):
            last = None
            if f < inner_f and inner_segs:
                target_pos = int(((f + 1) / max(1, inner_f)) * len(inner_segs))
                for p1, p2 in inner_segs[in_pos:target_pos]:
                    cv2.line(canvas, p1, p2, (20, 20, 20), 3)
                    last = p2
                in_pos = target_pos
            else:
                of = f - inner_f
                target_pos = int(((of + 1) / max(1, outer_f)) * len(outer_segs))
                for p1, p2 in outer_segs[out_pos:target_pos]:
                    cv2.line(canvas, p1, p2, (20, 20, 20), 3)
                    last = p2
                out_pos = target_pos

            c_copy = canvas.copy()
            if last:
                cv2.circle(c_copy, last, 11, (0, 0, 255), -1)
            view = c_copy

            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, view)
            draw_text(frame, "GUESS WHAT IT IS!", 290)
            _draw_countdown_if_active(frame, f, draw_f)
            out.write(frame)

        for f in range(fade_f):
            a = (f + 1) / max(1, fade_f)
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, cv2.addWeighted(card, a, canvas, 1 - a, 0))
            draw_text(frame, "IT IS A...", 290)
            draw_text(frame, label.upper() + "!", 1520, scale=2.4, color=(20, 95, 210))
            out.write(frame)

        for f in range(bounce_f):
            t = f / FPS
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, card, y_shift=int(20 * math.sin(2 * math.pi * 2.2 * t)))
            draw_text(frame, "GREAT JOB!", 290, color=(25, 120, 45))
            draw_text(frame, label.upper() + "!", 1520, scale=2.4, color=(20, 95, 210))
            draw_stars(frame, t)
            out.write(frame)

        out.release()
        _mux_scene(silent, mp3, final)
        scenes.append(final)
    return finalize_short(scenes, "whiteboard")



# --- 2. MAGIC COLORING ---
def render_coloring(items):
    os.makedirs("output/tmp", exist_ok=True)
    scenes = []
    for idx, item in enumerate(items):
        label, img = item["label"], cv2.imread(item["file_path"])
        mp3, silent, final = f"output/tmp/col_{idx}.mp3", f"output/tmp/col_{idx}_s.mp4", f"output/tmp/col_{idx}_f.mp4"
        rev_sec, tot_sec = make_reveal_audio(
            "Wait! What is hiding in these magic colors? Look closely! Three, two, one!",
            f"Wow! A colorful {label}!",
            mp3,
            pause_sec=0.85,
        )
        splash_f = int(rev_sec * FPS)
        total_f = int(tot_sec * FPS)
        cel_f = max(1, total_f - splash_f)

        card = fit_square(img)
        sz = card.shape[0]
        edges = cv2.dilate(
            cv2.Canny(cv2.GaussianBlur(cv2.cvtColor(card, cv2.COLOR_BGR2GRAY), (5, 5), 0), 50, 150),
            np.ones((2, 2), np.uint8),
        ) > 0
        # Start blank (no full outline spoiler on Frame 1!)
        canvas = np.ones_like(card) * 255
        revealed = np.zeros((sz, sz), dtype=bool)

        pix = card.reshape((-1, 3)).astype(np.float32)
        _, labels, centers = cv2.kmeans(
            pix, 6, None,
            (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 10, 1.0),
            3, cv2.KMEANS_PP_CENTERS,
        )
        lmap = labels.reshape((sz, sz))
        layers = []
        for cid, ctr in enumerate(centers):
            if np.mean(ctr) > 235:
                continue
            m = lmap == cid
            if np.sum(m) < 400:
                continue
            ys, xs = np.where(m)
            layers.append((int(np.sum(m)), m, (int(np.mean(xs)), int(np.mean(ys))), tuple(int(c) for c in ctr)))
        # Smallest accent colors splash first -> main body color splashes LAST
        layers.sort(key=lambda x: x[0], reverse=False)

        bg = BG_PALETTE[idx % len(BG_PALETTE)]
        out = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
        yy, xx = np.ogrid[:sz, :sz]
        max_r = int(math.hypot(sz, sz))

        if layers:
            cam_x, cam_y = float(layers[0][2][0]), float(layers[0][2][1])
            frame_idx = 0
            fpl = max(1, splash_f // len(layers))
            for li, (_, m, (cx, cy), bgr) in enumerate(layers):
                n_frames = (splash_f - frame_idx) if li == len(layers) - 1 else fpl
                for f in range(max(1, n_frames)):
                    p_layer = (f + 1) / max(1, n_frames)
                    p_all = frame_idx / max(1, splash_f - 1)
                    r = int(p_layer * max_r * 0.78)
                    rev = m & (((xx - cx) ** 2 + (yy - cy) ** 2) <= r ** 2)
                    revealed |= rev
                    canvas[rev] = card[rev]
                    canvas[edges & revealed] = (30, 30, 30)

                    cc = canvas.copy()
                    if p_layer < 0.72:
                        cv2.circle(cc, (cx, cy), r, bgr, 6)

                    if p_all < 0.62:
                        zoom = 2.25 - 0.30 * (p_all / 0.62)
                        tx, ty = float(cx), float(cy)
                    else:
                        q = (p_all - 0.62) / 0.38
                        zoom = 1.95 - 0.95 * (1.0 - (1.0 - q) ** 2.0)
                        tx, ty = sz * 0.5, sz * 0.5
                    cam_x = cam_x * 0.85 + tx * 0.15
                    cam_y = cam_y * 0.85 + ty * 0.15

                    frame = np.full((H, W, 3), bg, dtype=np.uint8)
                    draw_card(frame, _zoom_crop(cc, cam_x, cam_y, zoom))
                    draw_text(frame, "GUESS THE COLORS!", 290)
                    _draw_countdown_if_active(frame, frame_idx, splash_f)
                    out.write(frame)
                    frame_idx += 1
        else:
            for f in range(splash_f):
                p = f / max(1, splash_f - 1)
                zoom = 3.0 - 2.0 * (p ** 2.0)
                frame = np.full((H, W, 3), bg, dtype=np.uint8)
                draw_card(frame, _zoom_crop(card, sz // 2, sz // 2, zoom))
                draw_text(frame, "GUESS THE COLORS!", 290)
                _draw_countdown_if_active(frame, f, splash_f)
                out.write(frame)

        for f in range(cel_f):
            t = f / FPS
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, card, y_shift=int(18 * math.sin(2 * math.pi * 2.2 * t)))
            draw_text(frame, "SO COLORFUL!", 290, color=(25, 120, 45))
            draw_text(frame, label.upper() + "!", 1520, scale=2.4, color=(20, 95, 210))
            draw_stars(frame, t)
            out.write(frame)

        out.release()
        _mux_scene(silent, mp3, final)
        scenes.append(final)
    return finalize_short(scenes, "coloring")



# --- 3. ABC & PHONICS ---
def render_phonics(items):
    os.makedirs("output/tmp", exist_ok=True)
    scenes = []
    for idx, item in enumerate(items):
        word = item["label"].split()[0]
        letter = word[0].upper()
        spelled = ", ".join(list(word.upper()))
        mp3, silent, final = f"output/tmp/ph_{idx}.mp3", f"output/tmp/ph_{idx}_s.mp4", f"output/tmp/ph_{idx}_f.mp4"
        make_voice(f"{letter}! {letter} is for {word}! {spelled}. {word}!", mp3, rate="-5%")
        voice = AudioFileClip(mp3)
        total_f = int(max(voice.duration + 0.7, 5.2) * FPS)
        voice.close()
        intro_f, spell_f = int(total_f * 0.28), int(total_f * 0.44)
        cel_f = total_f - intro_f - spell_f

        card = fit_square(cv2.imread(item["file_path"]), size=760)
        bg = BG_PALETTE[idx % len(BG_PALETTE)]
        out = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

        for f in range(intro_f):
            pop = elastic_pop(min(1.0, (f / max(1, intro_f - 1)) * 1.5))
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_text(frame, f"{letter} {letter.lower()}", H // 2, scale=max(0.6, 5.5 * pop), color=(35, 65, 220), thickness=12)
            out.write(frame)

        def draw_tiles(frame, vis, active=-1):
            letters = list(word.upper())
            n, gap = len(letters), 14
            tw = min(125, (W - 120 - gap * (n - 1)) // max(1, n))
            th = int(tw * 1.1)
            sx = (W - (n * tw + (n - 1) * gap)) // 2
            for i in range(min(vis, n)):
                tx, ty = sx + i * (tw + gap), 1420 - (20 if i == active else 0)
                cv2.rectangle(frame, (tx, ty), (tx + tw, ty + th), TILE_COLORS[i % len(TILE_COLORS)], -1)
                cv2.rectangle(frame, (tx, ty), (tx + tw, ty + th), (255, 255, 255), 5)
                sc = max(1.1, tw / 52.0)
                (cw, ch), _ = cv2.getTextSize(letters[i], cv2.FONT_HERSHEY_DUPLEX, sc, 5)
                cv2.putText(frame, letters[i], (tx + (tw - cw) // 2, ty + (th + ch) // 2), cv2.FONT_HERSHEY_DUPLEX, sc, (255, 255, 255), 5, cv2.LINE_AA)

        for f in range(spell_f):
            p = f / max(1, spell_f - 1)
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_text(frame, f"{letter} IS FOR...", 310)
            draw_card(frame, card)
            vis = min(len(word), int(p * len(word)) + 1)
            draw_tiles(frame, vis, active=vis - 1)
            out.write(frame)

        for f in range(cel_f):
            t = f / FPS
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_text(frame, f"{letter} - {word.upper()}!", 310, color=(25, 120, 45))
            draw_card(frame, card, y_shift=int(18 * math.sin(2 * math.pi * 2.2 * t)))
            draw_tiles(frame, len(word), active=int(t * 6) % len(word))
            draw_stars(frame, t)
            out.write(frame)

        out.release()
        _mux_scene(silent, mp3, final)
        scenes.append(final)
    return finalize_short(scenes, "phonics")


# --- 4. SHADOW QUIZ ---
def render_shadow_quiz(items):
    os.makedirs("output/tmp", exist_ok=True)
    scenes = []
    for idx, item in enumerate(items):
        label, img = item["label"], cv2.imread(item["file_path"])
        mp3, silent, final = f"output/tmp/sh_{idx}.mp3", f"output/tmp/sh_{idx}_s.mp4", f"output/tmp/sh_{idx}_f.mp4"
        rev_sec, tot_sec = make_reveal_audio(
            "Whose mystery shadow is this? Look closely! Three, two, one!",
            f"Yay! It is a {label}!",
            mp3,
            pause_sec=0.85,
        )
        guess_f = int(rev_sec * FPS)
        total_f = int(tot_sec * FPS)
        rev_f = min(int(0.45 * FPS), max(6, (total_f - guess_f) // 3))
        cel_f = max(1, total_f - guess_f - rev_f)

        card = fit_square(img)
        sz = card.shape[0]
        mask = cv2.morphologyEx(
            (cv2.cvtColor(card, cv2.COLOR_BGR2GRAY) < 240).astype(np.uint8) * 255,
            cv2.MORPH_CLOSE,
            np.ones((5, 5), np.uint8),
        ) > 0
        shadow = np.ones_like(card) * 255
        shadow[mask] = (85, 45, 65)

        # Pick 2 off-center shadow perimeter points so the full silhouette isn't spoiled on Frame 1
        ys, xs = np.where(mask)
        if len(xs) > 0:
            p_a = (int(np.percentile(xs, 22)), int(np.percentile(ys, 74)))
            p_b = (int(np.percentile(xs, 78)), int(np.percentile(ys, 30)))
        else:
            p_a, p_b = (sz // 3, (sz * 2) // 3), ((sz * 2) // 3, sz // 3)

        bg = BG_PALETTE[idx % len(BG_PALETTE)]
        out = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

        for f in range(guess_f):
            p = f / max(1, guess_f - 1)
            sc = shadow.copy()
            if p < 0.65:
                # Tight 2.5x scan from lower-left edge across to upper-right edge
                q = p / 0.65
                cx = p_a[0] + (p_b[0] - p_a[0]) * q
                cy = p_a[1] + (p_b[1] - p_a[1]) * q
                zoom = 2.55 - 0.35 * q
                view = _zoom_crop(sc, cx, cy, zoom)
            else:
                # Pull back to reveal the full shadow only during the final 3-2-1 countdown
                q = (p - 0.65) / 0.35
                ease = 1.0 - (1.0 - q) ** 2.2
                cx = p_b[0] + (sz * 0.5 - p_b[0]) * ease
                cy = p_b[1] + (sz * 0.5 - p_b[1]) * ease
                zoom = 2.20 - 1.20 * ease
                cv2.putText(sc, "?", (sz // 2 - 60, sz // 2 + 70), cv2.FONT_HERSHEY_DUPLEX, 4.5, (0, 195, 255), 12, cv2.LINE_AA)
                view = _zoom_crop(sc, cx, cy, zoom)

            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, view)
            draw_text(frame, "WHOSE SHADOW IS THIS?", 290, scale=1.9)
            _draw_countdown_if_active(frame, f, guess_f)
            out.write(frame)

        yy, xx = np.ogrid[:sz, :sz]
        max_r = int(math.hypot(sz // 2, sz // 2)) + 10
        for f in range(rev_f):
            r = int(((f + 1) / max(1, rev_f)) * max_r)
            bl = shadow.copy()
            bl[((xx - sz // 2) ** 2 + (yy - sz // 2) ** 2) <= r ** 2] = card[((xx - sz // 2) ** 2 + (yy - sz // 2) ** 2) <= r ** 2]
            cv2.circle(bl, (sz // 2, sz // 2), r, (0, 225, 255), 10)
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, bl)
            draw_text(frame, "IT IS A...", 290)
            draw_text(frame, label.upper() + "!", 1520, scale=2.4, color=(20, 95, 210))
            out.write(frame)

        for f in range(cel_f):
            t = f / FPS
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, card, y_shift=int(20 * math.sin(2 * math.pi * 2.2 * t)))
            draw_text(frame, "YOU GUESSED IT!", 290, color=(25, 120, 45))
            draw_text(frame, label.upper() + "!", 1520, scale=2.4, color=(20, 95, 210))
            draw_stars(frame, t)
            out.write(frame)

        out.release()
        _mux_scene(silent, mp3, final)
        scenes.append(final)
    return finalize_short(scenes, "shadow_quiz")



# --- 5. COUNT WITH ME ---
def render_counting(items):
    os.makedirs("output/tmp", exist_ok=True)
    scenes = []
    layouts = {
        2: ([(230, 410), (590, 410)], 310),
        3: ([(410, 230), (230, 580), (590, 580)], 290),
        4: ([(230, 230), (590, 230), (230, 590), (590, 590)], 290),
        5: ([(210, 220), (610, 220), (410, 410), (210, 610), (610, 610)], 230),
    }
    for idx, item in enumerate(items):
        count = [3, 4, 5, 2][idx % 4]
        label = item["label"]
        plural = label + "s" if not label.endswith("s") else label
        nums = ", ".join(str(n) for n in range(1, count + 1))
        mp3, silent, final = f"output/tmp/cnt_{idx}.mp3", f"output/tmp/cnt_{idx}_s.mp4", f"output/tmp/cnt_{idx}_f.mp4"
        make_voice(f"Count the {plural}! {nums}! {count} happy {plural}!", mp3, rate="-5%")
        voice = AudioFileClip(mp3)
        total_f = int(max(voice.duration + 0.7, 5.2) * FPS)
        voice.close()
        cnt_f = int(total_f * 0.68)
        cel_f = total_f - cnt_f

        centers, isz = layouts[count]
        mini = fit_square(cv2.imread(item["file_path"]), size=isz, pad=10)
        bg = BG_PALETTE[idx % len(BG_PALETTE)]
        out = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
        fpi = max(1, cnt_f // count)

        def paste_mini(canvas, cx, cy, sc=1.0):
            s = max(10, int(isz * sc))
            m = cv2.resize(mini, (s, s), interpolation=cv2.INTER_AREA)
            x0, y0 = cx - s // 2, cy - s // 2
            x1, y1, x2, y2 = max(0, x0), max(0, y0), min(820, x0 + s), min(820, y0 + s)
            patch = m[y1 - y0 : y2 - y0, x1 - x0 : x2 - x0]
            mask = np.any(patch < 248, axis=2)
            canvas[y1:y2, x1:x2][mask] = patch[mask]

        for f in range(cnt_f):
            cur = min(count - 1, f // fpi)
            lp = (f % fpi) / max(1, fpi - 1)
            card = np.ones((820, 820, 3), dtype=np.uint8) * 255
            for i in range(cur + 1):
                cx, cy = centers[i]
                paste_mini(card, cx, cy, elastic_pop(min(1.0, lp * 2.2)) if i == cur else 1.0)
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, card)
            draw_text(frame, "COUNT WITH ME!", 290)
            draw_badge(frame, cur + 1, pulse=1.0 + 0.1 * max(0.0, 1.0 - lp * 3))
            out.write(frame)

        for f in range(cel_f):
            t = f / FPS
            card = np.ones((820, 820, 3), dtype=np.uint8) * 255
            for i, (cx, cy) in enumerate(centers):
                paste_mini(card, cx, cy + int(16 * math.sin(2 * math.pi * 2.5 * t + i * 0.6)))
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, card)
            draw_text(frame, "GREAT COUNTING!", 290, color=(25, 120, 45))
            draw_text(frame, f"{count} {plural.upper()}!", 1520, scale=2.4, color=(20, 95, 210))
            draw_stars(frame, t)
            out.write(frame)

        out.release()
        _mux_scene(silent, mp3, final)
        scenes.append(final)
    return finalize_short(scenes, "counting")


# --- 6. ODD ONE OUT ---
def render_odd_one_out(items):
    os.makedirs("output/tmp", exist_ok=True)
    scenes = []
    # Pair consecutive items: (main, odd)
    pairs = [(items[i], items[(i + 1) % len(items)]) for i in range(0, len(items), 2)]
    cell_sz, gap = 410, 36
    gx, gy = (W - (cell_sz * 2 + gap)) // 2, 460

    for idx, (main_item, odd_item) in enumerate(pairs):
        odd_label = odd_item["label"]
        mp3, silent, final = f"output/tmp/odd_{idx}.mp3", f"output/tmp/odd_{idx}_s.mp4", f"output/tmp/odd_{idx}_f.mp4"
        make_voice(f"Find the odd one out! Three, two, one! Yay, it is the {odd_label}!", mp3)
        voice = AudioFileClip(mp3)
        total_f = int(max(voice.duration + 0.7, 5.5) * FPS)
        voice.close()
        guess_f = int(total_f * 0.62)
        rev_f = total_f - guess_f

        mc = fit_square(cv2.imread(main_item["file_path"]), size=cell_sz, pad=24)
        oc = fit_square(cv2.imread(odd_item["file_path"]), size=cell_sz, pad=24)
        dim = cv2.addWeighted(mc, 0.45, np.full_like(mc, 120), 0.55, 0)
        odd_idx = random.randint(0, 3)
        bg = BG_PALETTE[idx % len(BG_PALETTE)]

        out = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
        for f in range(guess_f):
            t, p = f / FPS, f / max(1, guess_f)
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_text(frame, "FIND THE ODD ONE OUT!", 290, scale=1.9)
            for i in range(4):
                r, c = divmod(i, 2)
                cx, cy = gx + c * (cell_sz + gap), gy + r * (cell_sz + gap)
                frame[cy : cy + cell_sz, cx : cx + cell_sz] = oc if i == odd_idx else mc
                cv2.rectangle(frame, (cx, cy), (cx + cell_sz, cy + cell_sz), (60, 60, 60), 6)
            draw_badge(frame, 3 if p < 0.34 else (2 if p < 0.67 else 1), pulse=1.0 + 0.08 * abs(math.sin(t * 8)))
            out.write(frame)

        for f in range(rev_f):
            t = f / FPS
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_text(frame, "YOU FOUND IT!", 290, color=(25, 120, 45))
            draw_text(frame, f"THE {odd_label.upper()}!", 1520, scale=2.4, color=(20, 95, 210))
            for i in range(4):
                r, c = divmod(i, 2)
                cx, cy = gx + c * (cell_sz + gap), gy + r * (cell_sz + gap)
                if i == odd_idx:
                    cy += int(14 * math.sin(2 * math.pi * 2.5 * t))
                    frame[cy : cy + cell_sz, cx : cx + cell_sz] = oc
                    cv2.rectangle(frame, (cx - 6, cy - 6), (cx + cell_sz + 6, cy + cell_sz + 6), (0, 215, 255), 14)
                else:
                    frame[cy : cy + cell_sz, cx : cx + cell_sz] = dim
            draw_stars(frame, t)
            out.write(frame)

        out.release()
        _mux_scene(silent, mp3, final)
        scenes.append(final)
    return finalize_short(scenes, "odd_one_out")


# --- 7. MAGIC 3x3 JIGSAW PUZZLE ---
def render_jigsaw(items):
    os.makedirs("output/tmp", exist_ok=True)
    scenes = []
    # 4x4 grid (16 smaller pieces) sorted so outer/low-clue tiles land first, center face LAST
    grid_n, ps, bsz = 4, 200, 800
    bx, by = (W - bsz) // 2, 475

    for idx, item in enumerate(items):
        label, img = item["label"], cv2.imread(item["file_path"])
        mp3, silent, final = f"output/tmp/jig_{idx}.mp3", f"output/tmp/jig_{idx}_s.mp4", f"output/tmp/jig_{idx}_f.mp4"
        rev_sec, tot_sec = make_reveal_audio(
            "Can you guess this mystery puzzle? Look closely! Three, two, one!",
            f"Hooray! It is a {label}!",
            mp3,
            pause_sec=0.85,
        )
        puz_f = int(rev_sec * FPS)
        total_f = int(tot_sec * FPS)
        cel_f = max(1, total_f - puz_f)

        board = fit_square(img, size=bsz, pad=28)
        gray = cv2.cvtColor(board, cv2.COLOR_BGR2GRAY)
        bg = BG_PALETTE[idx % len(BG_PALETTE)]

        pieces = []
        for r in range(grid_n):
            for c in range(grid_n):
                tile = board[r * ps : (r + 1) * ps, c * ps : (c + 1) * ps].copy()
                g_tile = gray[r * ps : (r + 1) * ps, c * ps : (c + 1) * ps]
                fg_ratio = float(np.mean(g_tile < 238))
                center_prox = 1.0 - (math.hypot(r - 1.5, c - 1.5) / 2.2)
                clue_score = fg_ratio + 0.75 * center_prox + random.uniform(-0.08, 0.08)
                tx, ty = bx + c * ps, by + r * ps
                sx = -ps if random.random() < 0.5 else W + 20
                pieces.append((clue_score, tile, (sx, ty), (tx, ty)))

        # Low-clue outer tiles first, unmistakable center/face tiles LAST
        pieces.sort(key=lambda x: x[0])
        n_pieces = len(pieces)
        fpp = max(1, puz_f // n_pieces)

        out = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
        for f in range(puz_f):
            cur = min(n_pieces - 1, f // fpp)
            ease = 1.0 - (1.0 - min(1.0, (f % fpp) / max(1, fpp - 1))) ** 3
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_text(frame, "SOLVE THE MYSTERY!", 290)
            cv2.rectangle(frame, (bx, by), (bx + bsz, by + bsz), (242, 242, 242), -1)
            cv2.rectangle(frame, (bx, by), (bx + bsz, by + bsz), (70, 70, 70), 6)

            for i in range(cur):
                _, pc, _, (tx, ty) = pieces[i]
                frame[ty : ty + ps, tx : tx + ps] = pc
            _, pc, (sx, sy), (tx, ty) = pieces[cur]
            cx, cy = int(sx + (tx - sx) * ease), int(sy + (ty - sy) * ease)
            x1, y1, x2, y2 = max(0, cx), max(0, cy), min(W, cx + ps), min(H, cy + ps)
            if x2 > x1 and y2 > y1:
                frame[y1:y2, x1:x2] = pc[y1 - cy : y2 - cy, x1 - cx : x2 - cx]
                cv2.rectangle(frame, (x1, y1), (x2 - 1, y2 - 1), (0, 195, 255), 5)
            draw_text(frame, f"CLUE {cur + 1} / {n_pieces}", 1500, scale=1.9)
            _draw_countdown_if_active(frame, f, puz_f)
            out.write(frame)

        for f in range(cel_f):
            t = f / FPS
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, board, y_shift=int(18 * math.sin(2 * math.pi * 2.2 * t)), border_color=(0, 210, 255), border_w=10)
            draw_text(frame, "PUZZLE COMPLETE!", 290, color=(25, 120, 45))
            draw_text(frame, f"IT'S A {label.upper()}!", 1520, scale=2.3, color=(20, 95, 210))
            draw_stars(frame, t)
            out.write(frame)

        out.release()
        _mux_scene(silent, mp3, final)
        scenes.append(final)
    return finalize_short(scenes, "jigsaw")



# --- 8. MACRO ZOOM-OUT MYSTERY ---
def render_macro_zoom(items):
    os.makedirs("output/tmp", exist_ok=True)
    scenes = []
    for idx, item in enumerate(items):
        label, img = item["label"], cv2.imread(item["file_path"])
        mp3, silent, final = f"output/tmp/mz_{idx}.mp3", f"output/tmp/mz_{idx}_s.mp4", f"output/tmp/mz_{idx}_f.mp4"
        rev_sec, tot_sec = make_reveal_audio(
            "Whoa! What is this super close up? Look closely! Three, two, one!",
            f"Aha! It is a {label}!",
            mp3,
            pause_sec=0.85,
        )
        zoom_f = int(rev_sec * FPS)
        total_f = int(tot_sec * FPS)
        cel_f = max(1, total_f - zoom_f)

        card = fit_square(img, size=820, pad=30)
        sz = card.shape[0]
        # Pick an off-center colorful/textured focal point (avoids spoiling the center face on Frame 1)
        hsv = cv2.cvtColor(card, cv2.COLOR_BGR2HSV)
        ys, xs = np.where((hsv[:, :, 1] > 55) & (hsv[:, :, 2] > 45))
        if len(xs) > 20:
            dist_from_center = np.hypot(xs - sz * 0.5, ys - sz * 0.5)
            ring = np.where((dist_from_center > sz * 0.14) & (dist_from_center < sz * 0.34))[0]
            pick = int(random.choice(ring)) if len(ring) > 0 else len(xs) // 3
            fx, fy = int(xs[pick]), int(ys[pick])
        else:
            fx, fy = int(sz * 0.38), int(sz * 0.62)

        bg = BG_PALETTE[idx % len(BG_PALETTE)]
        out = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

        for f in range(zoom_f):
            p = f / max(1, zoom_f - 1)
            # Stay extreme macro (6.5x -> 2.8x) early, pull back dramatically at the end
            zoom = 1.0 + 5.5 * ((1.0 - p) ** 2.6)
            cx = fx + (sz * 0.5 - fx) * (p ** 1.8)
            cy = fy + (sz * 0.5 - fy) * (p ** 1.8)
            cropped = _zoom_crop(card, cx, cy, zoom)

            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, cropped)
            draw_text(frame, "ZOOM OUT MYSTERY!", 290)
            _draw_countdown_if_active(frame, f, zoom_f)
            out.write(frame)

        for f in range(cel_f):
            t = f / FPS
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, card, y_shift=int(18 * math.sin(2 * math.pi * 2.2 * t)))
            draw_text(frame, "DID YOU GUESS IT?", 290, color=(25, 120, 45))
            draw_text(frame, f"IT'S A {label.upper()}!", 1520, scale=2.3, color=(20, 95, 210))
            draw_stars(frame, t)
            out.write(frame)

        out.release()
        _mux_scene(silent, mp3, final)
        scenes.append(final)
    return finalize_short(scenes, "macro_zoom")



# --- 9. "WHAT DISAPPEARED?" MEMORY GAME ---
def render_memory_game(items):
    os.makedirs("output/tmp", exist_ok=True)
    scenes = []
    # Group into sets of 4 (or pad if fewer)
    groups = [items[i : i + 4] for i in range(0, len(items), 4)]
    cell_sz, gap = 410, 36
    gx, gy = (W - (cell_sz * 2 + gap)) // 2, 460

    for idx, grp in enumerate(groups):
        while len(grp) < 4:
            grp.append(items[len(grp) % len(items)])
        missing_idx = random.randint(0, 3)
        missing_label = grp[missing_idx]["label"]

        mp3, silent, final = f"output/tmp/mem_{idx}.mp3", f"output/tmp/mem_{idx}_s.mp4", f"output/tmp/mem_{idx}_f.mp4"
        make_voice(
            f"Remember all four pictures! Curtain down! Wait... which one disappeared? Three, two, one! The {missing_label}!",
            mp3,
        )
        voice = AudioFileClip(mp3)
        total_f = int(max(voice.duration + 0.8, 7.0) * FPS)
        voice.close()

        mem_f = int(total_f * 0.32)
        curtain_f = int(total_f * 0.14)
        guess_f = int(total_f * 0.30)
        rev_f = total_f - mem_f - curtain_f - guess_f

        cells = [fit_square(cv2.imread(it["file_path"]), size=cell_sz, pad=24) for it in grp]
        blank_cell = np.full((cell_sz, cell_sz, 3), (245, 240, 255), dtype=np.uint8)
        cv2.putText(blank_cell, "?", (cell_sz // 2 - 48, cell_sz // 2 + 55), cv2.FONT_HERSHEY_DUPLEX, 4.2, (200, 60, 120), 10, cv2.LINE_AA)
        bg = BG_PALETTE[idx % len(BG_PALETTE)]

        out = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

        def draw_grid(frame, hide_idx=-1, highlight_idx=-1, t=0.0):
            for i in range(4):
                r, c = divmod(i, 2)
                cx, cy = gx + c * (cell_sz + gap), gy + r * (cell_sz + gap)
                if i == highlight_idx:
                    cy += int(14 * math.sin(2 * math.pi * 2.5 * t))
                cell = blank_cell if i == hide_idx else cells[i]
                frame[cy : cy + cell_sz, cx : cx + cell_sz] = cell
                b_col = (0, 215, 255) if i == highlight_idx else (60, 60, 60)
                b_w = 12 if i == highlight_idx else 6
                cv2.rectangle(frame, (cx, cy), (cx + cell_sz, cy + cell_sz), b_col, b_w)

        # Phase 1: Memorize
        for _ in range(mem_f):
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_text(frame, "REMEMBER ALL 4!", 290)
            draw_grid(frame)
            out.write(frame)

        # Phase 2: Colorful Curtain Drop & Lift
        half_c = max(1, curtain_f // 2)
        for f in range(curtain_f):
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            is_down = f < half_c
            p = (f / half_c) if is_down else (1.0 - (f - half_c) / max(1, curtain_f - half_c))
            draw_grid(frame, hide_idx=-1 if is_down else missing_idx)
            curtain_h = int(H * min(1.0, max(0.0, p)))
            if curtain_h > 0:
                cv2.rectangle(frame, (0, 0), (W, curtain_h), (180, 70, 190), -1)
                cv2.rectangle(frame, (0, max(0, curtain_h - 18)), (W, curtain_h), (0, 215, 255), -1)
            out.write(frame)

        # Phase 3: Guess what disappeared
        for f in range(guess_f):
            t, p = f / FPS, f / max(1, guess_f)
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_text(frame, "WHAT DISAPPEARED?", 290)
            draw_grid(frame, hide_idx=missing_idx)
            draw_badge(frame, 3 if p < 0.34 else (2 if p < 0.67 else 1), pulse=1.0 + 0.08 * abs(math.sin(t * 8)))
            out.write(frame)

        # Phase 4: Reveal missing item
        for f in range(rev_f):
            t = f / FPS
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_text(frame, "GREAT MEMORY!", 290, color=(25, 120, 45))
            draw_grid(frame, highlight_idx=missing_idx, t=t)
            draw_text(frame, f"THE {missing_label.upper()}!", 1520, scale=2.4, color=(20, 95, 210))
            draw_stars(frame, t)
            out.write(frame)

        out.release()
        _mux_scene(silent, mp3, final)
        scenes.append(final)
    return finalize_short(scenes, "memory_game")


# --- 10. MIX-UP SLOT MACHINE ---
def render_mix_up_slot(items):
    os.makedirs("output/tmp", exist_ok=True)
    scenes = []
    sz = 820
    half = sz // 2
    cards = [fit_square(cv2.imread(it["file_path"]), size=sz, pad=30) for it in items]

    for idx, item in enumerate(items):
        label = item["label"]
        target_card = cards[idx]
        wrong_cards = [cards[j] for j in range(len(cards)) if j != idx] or [target_card]

        mp3, silent, final = f"output/tmp/slot_{idx}.mp3", f"output/tmp/slot_{idx}_s.mp4", f"output/tmp/slot_{idx}_f.mp4"
        make_voice(f"Haha! That looks silly! Let us spin the bottom half to fix it! Snap! Yay, it is a {label}!", mp3)
        voice = AudioFileClip(mp3)
        total_f = int(max(voice.duration + 0.7, 5.5) * FPS)
        voice.close()
        spin_f = int(total_f * 0.65)
        cel_f = total_f - spin_f

        # Build horizontal reel of bottom halves ending on the correct bottom
        reel_cards = [random.choice(wrong_cards) for _ in range(4)] + [target_card]
        reel_strip = np.hstack([c[half:, :] for c in reel_cards])
        max_offset = (len(reel_cards) - 1) * sz

        bg = BG_PALETTE[idx % len(BG_PALETTE)]
        out = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

        for f in range(spin_f):
            p = f / max(1, spin_f - 1)
            ease = 1.0 - (1.0 - p) ** 3
            x_off = int(ease * max_offset)
            combined = np.vstack([target_card[:half, :], reel_strip[:, x_off : x_off + sz]])
            cv2.line(combined, (0, half), (sz, half), (0, 195, 255), 8)

            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, combined)
            draw_text(frame, "FIX THE MIX-UP!", 290)
            draw_text(frame, "SPINNING...", 1510, scale=2.0, color=(180, 60, 140))
            out.write(frame)

        for f in range(cel_f):
            t = f / FPS
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, target_card, y_shift=int(18 * math.sin(2 * math.pi * 2.2 * t)), border_color=(0, 215, 255), border_w=10)
            draw_text(frame, "FIXED IT!", 290, color=(25, 120, 45))
            draw_text(frame, f"IT'S A {label.upper()}!", 1520, scale=2.3, color=(20, 95, 210))
            draw_stars(frame, t)
            out.write(frame)

        out.release()
        _mux_scene(silent, mp3, final)
        scenes.append(final)
    return finalize_short(scenes, "mix_up_slot")


# --- 11. MAGIC SCRATCH-OFF CARD ---
def render_scratch_off(items):
    os.makedirs("output/tmp", exist_ok=True)
    scenes = []
    sz = 820
    for idx, item in enumerate(items):
        label, img = item["label"], cv2.imread(item["file_path"])
        mp3, silent, final = f"output/tmp/scr_{idx}.mp3", f"output/tmp/scr_{idx}_s.mp4", f"output/tmp/scr_{idx}_f.mp4"
        rev_sec, tot_sec = make_reveal_audio(
            "Scratch the magic foil! Who is hiding inside? Three, two, one!",
            f"Surprise! It is a {label}!",
            mp3,
            pause_sec=0.85,
        )
        scratch_f = int(rev_sec * FPS)
        total_f = int(tot_sec * FPS)
        cel_f = max(1, total_f - scratch_f)

        card = fit_square(img, size=sz, pad=30)
        foil = np.zeros((sz, sz, 3), dtype=np.uint8)
        for y in range(sz):
            hue = int((y / sz) * 35 + 15)
            foil[y, :] = cv2.cvtColor(np.uint8([[[hue, 200, 235]]]), cv2.COLOR_HSV2BGR)[0][0]
        cv2.putText(foil, "SCRATCH!", (sz // 2 - 230, sz // 2 + 25), cv2.FONT_HERSHEY_DUPLEX, 3.0, (255, 255, 255), 8, cv2.LINE_AA)

        # Pick 3 disconnected off-center clue windows on the foreground (avoid top-center face early)
        gray = cv2.cvtColor(card, cv2.COLOR_BGR2GRAY)
        ys, xs = np.where(gray < 238)
        if len(xs) > 30:
            spots = [
                (int(np.percentile(xs, 24)), int(np.percentile(ys, 74))),
                (int(np.percentile(xs, 76)), int(np.percentile(ys, 72))),
                (int(np.percentile(xs, 78)), int(np.percentile(ys, 34))),
            ]
        else:
            spots = [(int(sz * 0.28), int(sz * 0.72)), (int(sz * 0.72), int(sz * 0.70)), (int(sz * 0.74), int(sz * 0.34))]
        random.shuffle(spots)

        mask = np.zeros((sz, sz), dtype=np.uint8)
        bg = BG_PALETTE[idx % len(BG_PALETTE)]
        out = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

        clue_f = int(scratch_f * 0.68)
        sweep_f = max(1, scratch_f - clue_f)

        for f in range(scratch_f):
            if f < clue_f:
                # Phase 1: Scratch 3 small disconnected clue spots
                sp_f = max(1, clue_f // len(spots))
                s_idx = min(len(spots) - 1, f // sp_f)
                lp = (f % sp_f) / max(1, sp_f - 1)
                sx, sy = spots[s_idx]
                ang = lp * 2.0 * math.pi * 1.5
                wx = int(max(30, min(sz - 30, sx + math.cos(ang) * 28)))
                wy = int(max(30, min(sz - 30, sy + math.sin(ang) * 28)))
                cv2.circle(mask, (wx, wy), 44, 255, -1)
            else:
                # Phase 2: Fast spiral wipe revealing the center right during 3-2-1
                q = (f - clue_f) / max(1, sweep_f - 1)
                ang = q * 2.0 * math.pi * 3.0
                rad = (1.0 - q) * (sz * 0.42)
                wx = int(max(20, min(sz - 20, sz * 0.5 + math.cos(ang) * rad)))
                wy = int(max(20, min(sz - 20, sz * 0.5 + math.sin(ang) * rad)))
                cv2.circle(mask, (wx, wy), int(95 + q * 95), 255, -1)
                if q > 0.88:
                    cv2.circle(mask, (sz // 2, sz // 2), int(q * sz * 0.8), 255, -1)

            blended = foil.copy()
            blended[mask > 0] = card[mask > 0]
            cv2.circle(blended, (wx, wy), 22, (255, 255, 255), -1)
            cv2.circle(blended, (wx, wy), 30, (0, 225, 255), 6)

            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, blended)
            draw_text(frame, "MAGIC SCRATCH-OFF!", 290)
            _draw_countdown_if_active(frame, f, scratch_f)
            out.write(frame)

        for f in range(cel_f):
            t = f / FPS
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_card(frame, card, y_shift=int(18 * math.sin(2 * math.pi * 2.2 * t)))
            draw_text(frame, "SURPRISE!", 290, color=(25, 120, 45))
            draw_text(frame, f"IT'S A {label.upper()}!", 1520, scale=2.3, color=(20, 95, 210))
            draw_stars(frame, t)
            out.write(frame)

        out.release()
        _mux_scene(silent, mp3, final)
        scenes.append(final)
    return finalize_short(scenes, "scratch_off")



# --- 12. FIND THE COLOR! (COLOR HUNT) ---
def _dominant_color_name(img):
    hsv = cv2.cvtColor(img, cv2.COLOR_BGR2HSV)
    mask = (hsv[:, :, 1] > 65) & (hsv[:, :, 2] > 50)
    hues = hsv[:, :, 0][mask]
    if len(hues) == 0:
        return "Colorful"
    bins = {
        "Red": np.sum((hues < 10) | (hues >= 165)),
        "Orange": np.sum((hues >= 10) & (hues < 22)),
        "Yellow": np.sum((hues >= 22) & (hues < 36)),
        "Green": np.sum((hues >= 36) & (hues < 85)),
        "Blue": np.sum((hues >= 85) & (hues < 130)),
        "Purple": np.sum((hues >= 130) & (hues < 165)),
    }
    return max(bins, key=bins.get)


def render_color_hunt(items):
    os.makedirs("output/tmp", exist_ok=True)
    scenes = []
    groups = [items[i : i + 4] for i in range(0, len(items), 4)]
    cell_sz, gap = 410, 36
    gx, gy = (W - (cell_sz * 2 + gap)) // 2, 460

    for idx, grp in enumerate(groups):
        while len(grp) < 4:
            grp.append(items[len(grp) % len(items)])
        cells = [fit_square(cv2.imread(it["file_path"]), size=cell_sz, pad=24) for it in grp]
        color_names = [_dominant_color_name(c) for c in cells]

        # Pick an item whose dominant color is unique in this group (fallback to 0)
        target_idx = 0
        for i, cname in enumerate(color_names):
            if color_names.count(cname) == 1:
                target_idx = i
                break

        target_color = color_names[target_idx]
        target_label = grp[target_idx]["label"]
        dimmed = [cv2.addWeighted(c, 0.45, np.full_like(c, 120), 0.55, 0) for c in cells]

        mp3, silent, final = f"output/tmp/ch_{idx}.mp3", f"output/tmp/ch_{idx}_s.mp4", f"output/tmp/ch_{idx}_f.mp4"
        make_voice(
            f"Color hunt! Can you point to the {target_color} one? Three, two, one! Yay, the {target_color} {target_label}!",
            mp3,
        )
        voice = AudioFileClip(mp3)
        total_f = int(max(voice.duration + 0.7, 5.8) * FPS)
        voice.close()
        guess_f = int(total_f * 0.62)
        rev_f = total_f - guess_f
        bg = BG_PALETTE[idx % len(BG_PALETTE)]

        out = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

        for f in range(guess_f):
            t, p = f / FPS, f / max(1, guess_f)
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_text(frame, f"FIND THE {target_color.upper()} ONE!", 290, scale=1.9)
            for i in range(4):
                r, c = divmod(i, 2)
                cx, cy = gx + c * (cell_sz + gap), gy + r * (cell_sz + gap)
                frame[cy : cy + cell_sz, cx : cx + cell_sz] = cells[i]
                cv2.rectangle(frame, (cx, cy), (cx + cell_sz, cy + cell_sz), (60, 60, 60), 6)
            draw_badge(frame, 3 if p < 0.34 else (2 if p < 0.67 else 1), pulse=1.0 + 0.08 * abs(math.sin(t * 8)))
            out.write(frame)

        for f in range(rev_f):
            t = f / FPS
            frame = np.full((H, W, 3), bg, dtype=np.uint8)
            draw_text(frame, "YOU FOUND IT!", 290, color=(25, 120, 45))
            draw_text(frame, f"{target_color.upper()} {target_label.upper()}!", 1520, scale=2.2, color=(20, 95, 210))
            for i in range(4):
                r, c = divmod(i, 2)
                cx, cy = gx + c * (cell_sz + gap), gy + r * (cell_sz + gap)
                if i == target_idx:
                    cy += int(14 * math.sin(2 * math.pi * 2.5 * t))
                    frame[cy : cy + cell_sz, cx : cx + cell_sz] = cells[i]
                    cv2.rectangle(frame, (cx - 6, cy - 6), (cx + cell_sz + 6, cy + cell_sz + 6), (0, 215, 255), 14)
                else:
                    frame[cy : cy + cell_sz, cx : cx + cell_sz] = dimmed[i]
            draw_stars(frame, t)
            out.write(frame)

        out.release()
        _mux_scene(silent, mp3, final)
        scenes.append(final)
    return finalize_short(scenes, "color_hunt")
