from pathlib import Path
import os
import time
import math
import textwrap
import asyncio
import cv2
import numpy as np
import edge_tts
from moviepy import VideoFileClip, AudioFileClip, CompositeAudioClip, concatenate_videoclips

W, H, FPS = 1080, 1920, 30

DEVOTIONAL_VOICES = {
    "en_m": ("English (India - Male)", "en-IN-PrabhatNeural"),
    "en_f": ("English (India - Female)", "en-IN-NeerjaNeural"),
    "hi_m": ("Hindi (Male)", "hi-IN-MadhurNeural"),
    "hi_f": ("Hindi (Female)", "hi-IN-SwaraNeural"),
    "te_m": ("Telugu (Male)", "te-IN-MohanNeural"),
    "te_f": ("Telugu (Female)", "te-IN-ShrutiNeural"),
    "ta_m": ("Tamil (Male)", "ta-IN-ValluvarNeural"),
    "ta_f": ("Tamil (Female)", "ta-IN-PallaviNeural"),
}


def _split_shloka_padas(text: str) -> list[tuple[str, float]]:
    """Split a shloka/mantra into rhythmic padas with (chunk_text, pause_seconds)."""
    import re as _re

    tokens = _re.split(r"(॥|\|\||।|\||[,;\n])", (text or "").strip())
    padas: list[tuple[str, float]] = []

    i = 0
    while i < len(tokens):
        seg = tokens[i].strip()
        delim = tokens[i + 1] if i + 1 < len(tokens) else ""
        i += 2

        if not seg or not _re.search(r"[^\W_]", seg):
            continue

        if delim in ("॥", "||"):
            end_pause = 0.65
        elif delim in ("।", "|", "\n"):
            end_pause = 0.50
        else:
            end_pause = 0.28

        words = seg.split()
        if len(words) >= 4:
            mid = len(words) // 2
            padas.append((" ".join(words[:mid]), 0.24))
            padas.append((" ".join(words[mid:]), end_pause))
        else:
            padas.append((seg, end_pause))

    return padas or [(text.strip(), 0.45)]


def _synthesize_calm_voice(text: str, out_mp3: str, voice_key: str = "hi") -> None:
    """Synthesize Shloka/Mantra in a rhythmic, clear small-kid voice (1.15x formants + pada pauses)."""
    import subprocess
    from app.devotional_indic import INDIC_TTS_VOICES

    lang = (voice_key or "hi").split("_")[0].split("-")[0].lower().strip()
    # Auto-match voice to actual Indic script if UI lang and text script differ
    _script_ranges = {
        "te": (0x0C00, 0x0C7F),
        "kn": (0x0C80, 0x0CFF),
        "ml": (0x0D00, 0x0D7F),
        "ta": (0x0B80, 0x0BFF),
        "gu": (0x0A80, 0x0AFF),
        "bn": (0x0980, 0x09FF),
        "hi": (0x0900, 0x097F),
    }
    _detected_lang = lang
    _best_hits = 0
    for _code, (_lo, _hi) in _script_ranges.items():
        _hits = sum(1 for _ch in text if _lo <= ord(_ch) <= _hi)
        if _hits > _best_hits:
            _best_hits = _hits
            _detected_lang = _code
    if _best_hits >= 3 and _detected_lang in INDIC_TTS_VOICES:
        lang = _detected_lang

    voice = INDIC_TTS_VOICES.get(lang, INDIC_TTS_VOICES["hi"])
    padas = _split_shloka_padas(text)

    chunk_files: list[tuple[str, float]] = []

    async def _run_all():
        for idx, (chunk_text, pause_sec) in enumerate(padas):
            # Sanitize dandas/XML chars that can cause edge-tts NoAudioReceived
            clean_chunk = (
                chunk_text.replace("॥", ".")
                .replace("।", ".")
                .replace("ऽ", " ")
                .replace("&", " ")
                .replace("<", " ")
                .replace(">", " ")
                .strip().strip(" .,")
            )
            if not clean_chunk:
                continue
            cpath = f"{out_mp3}.p{idx}.mp3"
            last_err = None
            for attempt in range(3):
                try:
                    await edge_tts.Communicate(
                        clean_chunk,
                        voice=voice,
                        rate="-15%",
                        pitch="+0Hz",
                    ).save(cpath)
                    last_err = None
                    break
                except Exception as e:
                    last_err = e
                    await asyncio.sleep(1.0 * (attempt + 1))
            if last_err is not None:
                raise last_err
            chunk_files.append((cpath, pause_sec))

    asyncio.run(_run_all())

    kid_factor = 1.24
    inv_tempo = round(1.0 / kid_factor, 4)

    cmd = ["ffmpeg", "-y"]
    filter_parts = []
    concat_inputs = []

    for idx, (cpath, pause_sec) in enumerate(chunk_files):
        cmd.extend(["-i", cpath])
        filter_parts.append(
            f"[{idx}:a]aformat=sample_rates=24000:channel_layouts=mono,"
            f"silenceremove=start_periods=1:start_duration=0.02:start_threshold=-45dB,"
            f"areverse,silenceremove=start_periods=1:start_duration=0.02:start_threshold=-45dB,areverse,"
            f"apad=pad_dur={pause_sec}[a{idx}]"
        )
        concat_inputs.append(f"[a{idx}]")

    if len(chunk_files) > 1:
        filter_parts.append(f"{''.join(concat_inputs)}concat=n={len(chunk_files)}:v=0:a=1[joined]")
        last_lbl = "[joined]"
    else:
        last_lbl = "[a0]"

    filter_parts.append(
        f"{last_lbl}asetrate=24000*{kid_factor},aresample=24000,atempo={inv_tempo},"
        f"aecho=0.8:0.88:35:0.12[out]"
    )

    cmd.extend([
        "-filter_complex", ";".join(filter_parts),
        "-map", "[out]",
        "-c:a", "libmp3lame", "-b:a", "192k",
        out_mp3,
    ])

    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if res.returncode != 0 or not os.path.exists(out_mp3):
        os.replace(chunk_files[0][0], out_mp3)

    for cpath, _ in chunk_files:
        if os.path.exists(cpath):
            try:
                os.remove(cpath)
            except OSError:
                pass



def _fit_cover_916(img_bgr: np.ndarray, scale_boost: float = 1.12) -> np.ndarray:
    """Resize image to cover 1080x1920 with extra headroom for smooth Ken Burns zoom."""
    ih, iw = img_bgr.shape[:2]
    target_w = int(W * scale_boost)
    target_h = int(H * scale_boost)
    ratio = max(target_w / max(1, iw), target_h / max(1, ih))
    nw, nh = int(iw * ratio), int(ih * ratio)
    return cv2.resize(img_bgr, (nw, nh), interpolation=cv2.INTER_LANCZOS4)


def _apply_warm_vignette(frame: np.ndarray) -> np.ndarray:
    """Subtle dark-gold vignette so text stays crisp and artwork feels serene."""
    rows, cols = frame.shape[:2]
    kernel_x = cv2.getGaussianKernel(cols, cols * 0.55)
    kernel_y = cv2.getGaussianKernel(rows, rows * 0.55)
    mask = kernel_y * kernel_x.T
    mask = mask / mask.max()
    mask = 0.55 + 0.45 * mask  # keep center bright, soften edges
    out = (frame.astype(np.float32) * mask[:, :, None]).clip(0, 255).astype(np.uint8)
    return out


from PIL import Image as _PILImage, ImageDraw as _PILDraw, ImageFont as _PILFont

_SCRIPT_FONTS = {
    "hi": "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
    "mr": "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
    "te": "/usr/share/fonts/truetype/noto/NotoSansTelugu-Bold.ttf",
    "kn": "/usr/share/fonts/truetype/noto/NotoSansKannada-Bold.ttf",
    "ml": "/usr/share/fonts/truetype/noto/NotoSansMalayalam-Bold.ttf",
    "ta": "/usr/share/fonts/truetype/noto/NotoSansTamil-Bold.ttf",
    "gu": "/usr/share/fonts/truetype/noto/NotoSansGujarati-Bold.ttf",
    "bn": "/usr/share/fonts/truetype/noto/NotoSansBengali-Bold.ttf",
    "en": "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
}

def _detect_script(text: str) -> str:
    for ch in text or "":
        cp = ord(ch)
        if 0x0900 <= cp <= 0x097F: return "hi"
        if 0x0C00 <= cp <= 0x0C7F: return "te"
        if 0x0C80 <= cp <= 0x0CFF: return "kn"
        if 0x0D00 <= cp <= 0x0D7F: return "ml"
        if 0x0B80 <= cp <= 0x0BFF: return "ta"
        if 0x0A80 <= cp <= 0x0AFF: return "gu"
        if 0x0980 <= cp <= 0x09FF: return "bn"
    return "en"

def _get_pil_font(text: str, size: int):
    script = _detect_script(text)
    for fp in (_SCRIPT_FONTS.get(script), _SCRIPT_FONTS["en"], "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        if fp and os.path.exists(fp):
            return _PILFont.truetype(fp, size)
    return _PILFont.load_default()

def _draw_centered_unicode(frame_bgr: np.ndarray, lines: list[str], start_y: int, line_step: int, font_size: int, color_rgb: tuple[int, int, int]) -> np.ndarray:
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    pil_img = _PILImage.fromarray(rgb)
    draw = _PILDraw.Draw(pil_img)
    y = start_y
    for line in lines:
        font = _get_pil_font(line, font_size)
        bbox = draw.textbbox((0, 0), line, font=font)
        tw = bbox[2] - bbox[0]
        draw.text(((W - tw) // 2, y), line, font=font, fill=color_rgb)
        y += line_step
    return cv2.cvtColor(np.array(pil_img), cv2.COLOR_RGB2BGR)

def _draw_caption_band(frame: np.ndarray, title: str, subtitle: str) -> np.ndarray:
    """Draw dignified top title and bottom wrapped subtitle with full Indic Unicode support."""
    out = frame.copy()

    # Top title banner
    if title:
        overlay = out.copy()
        cv2.rectangle(overlay, (0, 0), (W, 240), (15, 12, 25), -1)
        out = cv2.addWeighted(overlay, 0.52, out, 0.48, 0)
        lines = textwrap.wrap(title.strip(), width=24)[:2]
        out = _draw_centered_unicode(out, lines, start_y=65, line_step=68, font_size=46, color_rgb=(255, 225, 180))

    # Bottom subtitle band (cleared above YouTube Shorts UI)
    if subtitle:
        lines = textwrap.wrap(subtitle.strip(), width=28)[:4]
        band_h = 62 * len(lines) + 54
        y_top = 1520 - band_h
        overlay = out.copy()
        cv2.rectangle(overlay, (50, y_top), (W - 50, 1520), (12, 10, 20), -1)
        out = cv2.addWeighted(overlay, 0.62, out, 0.38, 0)
        out = _draw_centered_unicode(out, lines, start_y=y_top + 26, line_step=60, font_size=38, color_rgb=(250, 245, 245))

    return out


def _overlay_brand_watermark_bgr(frame_bgr: np.ndarray, brand_cfg: dict, logo_bgra=None) -> np.ndarray:
    """Overlay Brand Kit logo (or handle pill) onto an OpenCV BGR frame without RGB/BGR swap."""
    if not brand_cfg.get("watermark_enabled", True):
        return frame_bgr
    fh, fw = frame_bgr.shape[:2]
    if logo_bgra is not None:
        lh, lw = logo_bgra.shape[:2]
        x, y = max(0, fw - lw - 28), 36
        if y + lh <= fh and x + lw <= fw:
            if logo_bgra.ndim == 3 and logo_bgra.shape[2] == 4:
                alpha = (logo_bgra[:, :, 3:4].astype(np.float32) / 255.0) * 0.85
                bgr = logo_bgra[:, :, :3].astype(np.float32)
                roi = frame_bgr[y : y + lh, x : x + lw].astype(np.float32)
                frame_bgr[y : y + lh, x : x + lw] = (bgr * alpha + roi * (1.0 - alpha)).astype(np.uint8)
            else:
                bgr = cv2.cvtColor(logo_bgra, cv2.COLOR_GRAY2BGR) if logo_bgra.ndim == 2 else logo_bgra
                frame_bgr[y : y + lh, x : x + lw] = cv2.addWeighted(
                    frame_bgr[y : y + lh, x : x + lw], 0.25, bgr, 0.75, 0
                )
        return frame_bgr

    from app.brand_lang import overlay_watermark_rgb
    rgb = cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)
    rgb = overlay_watermark_rgb(rgb, brand_cfg, logo_bgra=None)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


def render_devotional_short(
    image_paths: list[str],
    title: str,
    script: str,
    blessing_outro: str = "Om Shanti",
    voice_key: str = "en_m",
    bgm_path: str | None = None,
    mute_tts: bool = False,
) -> str:
    """Render a calm, dignified 9:16 devotional Short from curated images + reviewed script."""
    if not image_paths:
        raise ValueError("Please upload at least 1 curated image.")

    ts = int(time.time())
    os.makedirs("output/tmp", exist_ok=True)
    os.makedirs("output/studio", exist_ok=True)
    from app import brand_lang as _brand_lang
    brand_cfg = _brand_lang.load_brand("devotional")
    logo_bgra = _brand_lang.load_watermark_logo(max_w=170, profile="devotional") if brand_cfg.get("watermark_enabled", True) else None

    # Split script on complete shloka/mantra boundaries (never mid-verse)
    n_imgs = len(image_paths)
    if not (script or "").strip():
        # Copyright-free devotional song fallback: no TTS over the music
        slide_texts = [""] * n_imgs
    else:
        import re as _re
        raw_lines = [s.strip() for s in script.splitlines() if s.strip()]
        if len(raw_lines) == 1 and n_imgs > 1:
            parts = _re.split(r"(?<=[॥।|.!?])\s+", raw_lines[0])
            raw_lines = [p.strip() for p in parts if p.strip()]
        chunk_size = max(1, math.ceil(len(raw_lines) / n_imgs))
        slide_texts = [
            " ".join(raw_lines[i * chunk_size : (i + 1) * chunk_size])
            for i in range(n_imgs)
        ]

    scene_clips = []
    for idx, img_path in enumerate(image_paths):
        img = cv2.imread(img_path)
        if img is None:
            continue
        base = _fit_cover_916(img, scale_boost=1.14)
        bh, bw = base.shape[:2]

        spoken = slide_texts[idx] if idx < len(slide_texts) and slide_texts[idx] else ""
        mp3_path = f"output/tmp/dev_{ts}_{idx}.mp3"
        silent_mp4 = f"output/tmp/dev_{ts}_{idx}_s.mp4"
        scene_mp4 = f"output/tmp/dev_{ts}_{idx}.mp4"

        lead_in = 1.0 if (idx == 0 and spoken and not mute_tts) else 0.0
        if spoken and not mute_tts:
            _synthesize_calm_voice(spoken, mp3_path, voice_key=voice_key)
            a_clip = AudioFileClip(mp3_path)
            dur = max(lead_in + a_clip.duration + 0.8, 3.5)
            a_clip.close()
        else:
            dur = 3.5

        total_f = int(dur * FPS)
        writer = cv2.VideoWriter(silent_mp4, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))

        # Slow Ken Burns zoom-in
        for f in range(total_f):
            p = f / max(1, total_f - 1)
            zoom = 1.0 + 0.08 * p
            cw, ch = int(W / zoom), int(H / zoom)
            cx = (bw - cw) // 2
            cy = (bh - ch) // 2
            crop = base[cy : cy + ch, cx : cx + cw]
            frame = cv2.resize(crop, (W, H), interpolation=cv2.INTER_LINEAR)
            frame = _apply_warm_vignette(frame)
            frame = _draw_caption_band(frame, title, spoken)
            frame = _overlay_brand_watermark_bgr(frame, brand_cfg, logo_bgra)
            writer.write(frame)

        writer.release()

        v_clip = VideoFileClip(silent_mp4)
        if spoken and not mute_tts and os.path.exists(mp3_path):
            a_clip = AudioFileClip(mp3_path)
            if lead_in > 0:
                scene_audio = CompositeAudioClip([a_clip.with_start(lead_in)]).with_duration(dur)
                v_clip = v_clip.with_audio(scene_audio)
                v_clip.write_videofile(scene_mp4, codec="libx264", audio_codec="aac", logger=None)
                scene_audio.close()
            else:
                v_clip = v_clip.with_audio(a_clip)
                v_clip.write_videofile(scene_mp4, codec="libx264", audio_codec="aac", logger=None)
            a_clip.close()
        else:
            v_clip.write_videofile(scene_mp4, codec="libx264", logger=None)
        v_clip.close()
        scene_clips.append(scene_mp4)

    # Calm 2-second Blessing Outro (no bouncing kids button)
    if blessing_outro.strip():
        outro_mp4 = f"output/tmp/dev_{ts}_outro.mp4"
        writer = cv2.VideoWriter(outro_mp4, cv2.VideoWriter_fourcc(*"mp4v"), FPS, (W, H))
        font = cv2.FONT_HERSHEY_DUPLEX
        for f in range(FPS * 2):
            alpha = min(1.0, f / (FPS * 0.6))
            frame = np.full((H, W, 3), (24, 18, 38), dtype=np.uint8)
            color_rgb = tuple(int(c * alpha) for c in (255, 220, 170))
            frame = _draw_centered_unicode(frame, [blessing_outro.strip()], start_y=H // 2 - 36, line_step=70, font_size=56, color_rgb=color_rgb)
            writer.write(frame)
        writer.release()
        scene_clips.append(outro_mp4)

    clips = [VideoFileClip(p) for p in scene_clips]
    final = concatenate_videoclips(clips, method="compose")

    # Mix soft devotional BGM: prefer explicit bgm_path, else random track from assets/devotional_bgm/ or assets/devotional_bgm.mp3
    import random as _rnd
    chosen_bgm = None
    if bgm_path and os.path.exists(bgm_path):
        chosen_bgm = bgm_path
    else:
        bgm_pool = []
        bgm_dir = Path("assets/devotional_bgm")
        if bgm_dir.is_dir():
            bgm_pool.extend(
                str(f) for f in bgm_dir.iterdir()
                if f.is_file() and f.suffix.lower() in (".mp3", ".wav", ".ogg", ".m4a")
            )
        if os.path.exists("assets/devotional_bgm.mp3"):
            bgm_pool.append("assets/devotional_bgm.mp3")
        if bgm_pool:
            chosen_bgm = _rnd.choice(bgm_pool)

    bgm_raw = None
    if chosen_bgm and os.path.exists(chosen_bgm):
        from moviepy import afx
        bgm_vol = 0.90 if (mute_tts or not (script or "").strip()) else 0.18
        fade_in = min(1.0, final.duration * 0.25)
        fade_out = min(2.0, final.duration * 0.35)
        bgm_raw = AudioFileClip(chosen_bgm)
        bgm = bgm_raw.with_effects([afx.AudioLoop(duration=final.duration)]) if bgm_raw.duration < final.duration else bgm_raw
        if bgm.duration > final.duration:
            max_start = max(0.0, bgm.duration - final.duration - 0.5)
            start_t = _rnd.uniform(0.0, max_start) if max_start > 1.0 else 0.0
            bgm = bgm.subclipped(start_t, start_t + final.duration)
        bgm = bgm.with_volume_scaled(bgm_vol).with_effects([
            afx.AudioFadeIn(fade_in),
            afx.AudioFadeOut(fade_out),
        ])
        if final.audio is not None:
            final = final.with_audio(CompositeAudioClip([final.audio, bgm]))
        else:
            final = final.with_audio(bgm)

    out_path = f"output/studio/devotional_{voice_key}_{ts}.mp4"
    final.write_videofile(out_path, codec="libx264", audio_codec="aac", fps=FPS, logger=None)
    final.close()
    if bgm_raw is not None:
        bgm_raw.close()
    for c in clips:
        c.close()
    return out_path
