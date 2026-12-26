import os
import json
import math
import asyncio
import cv2
import numpy as np
import edge_tts
from deep_translator import GoogleTranslator
from moviepy import VideoFileClip, AudioFileClip

BRAND_FILE = "brand_settings.json"
LOGO_FILE = "assets/brand_logo.png"
DEVOTIONAL_BRAND_FILE = "brand_settings_devotional.json"
DEVOTIONAL_LOGO_FILE = "assets/devotional_logo.png"

LANGUAGES = {
    "en": {
        "name": "English",
        "voice": "en-US-AnaNeural",
        "outro_voice": "Like and subscribe for more fun videos!",
        "outro_top": "GREAT JOB!",
        "outro_cta": "LIKE & SUBSCRIBE!",
    },
    "hi": {
        "name": "Hindi (हिन्दी)",
        "voice": "hi-IN-SwaraNeural",
        "outro_voice": "और मजेदार वीडियो के लिए लाइक और सब्सक्राइब करें!",
        "outro_top": "GREAT JOB!",
        "outro_cta": "LIKE & SUBSCRIBE!",
    },
    "te": {
        "name": "Telugu (తెలుగు)",
        "voice": "te-IN-ShrutiNeural",
        "outro_voice": "మరిన్ని సరదా వీడియోల కోసం లైక్ మరియు సబ్స్క్రైబ్ చేయండి!",
        "outro_top": "GREAT JOB!",
        "outro_cta": "LIKE & SUBSCRIBE!",
    },
    "ta": {
        "name": "Tamil (தமிழ்)",
        "voice": "ta-IN-PallaviNeural",
        "outro_voice": "மேலும் வேடிக்கையான வீடியோக்களுக்கு லைக் மற்றும் சப்ஸ்கிரைப் செய்யுங்கள்!",
        "outro_top": "GREAT JOB!",
        "outro_cta": "LIKE & SUBSCRIBE!",
    },
    "kn": {
        "name": "Kannada (ಕನ್ನಡ)",
        "voice": "kn-IN-SapnaNeural",
        "outro_voice": "ಇನ್ನಷ್ಟು ಮೋಜಿನ ವೀಡಿಯೊಗಳಿಗಾಗಿ ಲೈಕ್ ಮತ್ತು ಸಬ್‌ಸ್ಕ್ರೈಬ್ ಮಾಡಿ!",
        "outro_top": "GREAT JOB!",
        "outro_cta": "LIKE & SUBSCRIBE!",
    },
    "ml": {
        "name": "Malayalam (മലയാളം)",
        "voice": "ml-IN-SobhanaNeural",
        "outro_voice": "കൂടുതൽ രസകരമായ വീഡിയോകൾക്കായി ലൈക്കും സബ്സ്ക്രൈബും ചെയ്യൂ!",
        "outro_top": "GREAT JOB!",
        "outro_cta": "LIKE & SUBSCRIBE!",
    },
    "es": {
        "name": "Spanish (Español)",
        "voice": "es-ES-ElviraNeural",
        "outro_voice": "¡Dale me gusta y suscríbete para más videos divertidos!",
        "outro_top": "¡MUY BIEN!",
        "outro_cta": "LIKE & SUBSCRIBE!",
    },
}

DEFAULT_BRAND = {
    "channel_name": "@KidsFunShorts",
    "watermark_enabled": True,
    "outro_enabled": True,
    "outro_cta": "LIKE & SUBSCRIBE!",
}


BRAND_PROFILES = {
    "kids": {
        "file": BRAND_FILE,
        "logo": LOGO_FILE,
        "defaults": DEFAULT_BRAND,
    },
    "devotional": {
        "file": DEVOTIONAL_BRAND_FILE,
        "logo": DEVOTIONAL_LOGO_FILE,
        "defaults": {
            "channel_name": "@Maker_Devotion",
            "watermark_enabled": True,
            "outro_enabled": False,
            "outro_cta": "LIKE & SUBSCRIBE!",
        },
    },
}


def get_brand_profile(profile: str = "kids") -> dict:
    key = (profile or "kids").strip().lower()
    if key not in BRAND_PROFILES:
        raise ValueError(f"Unsupported brand profile: '{profile}'")
    return BRAND_PROFILES[key]


def get_logo_file(profile: str = "kids") -> str:
    return get_brand_profile(profile)["logo"]


def load_brand(profile: str = "kids"):
    p = get_brand_profile(profile)
    defaults = p["defaults"]
    brand_file = p["file"]
    if os.path.exists(brand_file):
        try:
            with open(brand_file, "r") as f:
                return {**defaults, **json.load(f)}
        except Exception:
            pass
    return dict(defaults)


def save_brand(data, profile: str = "kids"):
    p = get_brand_profile(profile)
    cfg = {**load_brand(profile), **data}
    with open(p["file"], "w") as f:
        json.dump(cfg, f, indent=2)
    return cfg


_TRANSLATE_CACHE = {}

_MYMEMORY_LANG_MAP = {
    "hi": "hi-IN",
    "te": "te-IN",
    "ta": "ta-IN",
    "es": "es-ES",
    "kn": "kn-IN",
    "ml": "ml-IN",
    "mr": "mr-IN",
}


def translate_text(text: str, lang: str = "en") -> str:
    short_lang = (lang or "en").split("-")[0].lower().strip()
    if short_lang == "en" or not text or not text.strip():
        return text

    cache_key = (short_lang, text)
    if cache_key in _TRANSLATE_CACHE:
        return _TRANSLATE_CACHE[cache_key]

    import requests

    # 1. Google GTX endpoint (fast, much higher rate limit than HTML scraper)
    try:
        r = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": "auto", "tl": short_lang, "dt": "t", "q": text},
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=10,
        )
        if r.status_code == 200:
            data = r.json()
            translated = "".join(seg[0] for seg in data[0] if seg and seg[0])
            if translated and translated.strip():
                _TRANSLATE_CACHE[cache_key] = translated
                return translated
    except Exception as e:
        print(f"[brand_lang] GTX translate to '{short_lang}' failed: {e}")

    # 2. MyMemory API fallback (free, no API key required)
    try:
        mm_target = _MYMEMORY_LANG_MAP.get(short_lang, short_lang)
        r = requests.get(
            "https://api.mymemory.translated.net/get",
            params={"q": text[:490], "langpair": f"en|{mm_target}"},
            timeout=10,
        )
        if r.status_code == 200:
            translated = (r.json().get("responseData") or {}).get("translatedText", "")
            if translated and "MYMEMORY WARNING" not in translated.upper():
                _TRANSLATE_CACHE[cache_key] = translated
                return translated
    except Exception as e:
        print(f"[brand_lang] MyMemory translate to '{short_lang}' failed: {e}")

    # 3. Last resort: deep-translator
    try:
        from deep_translator import GoogleTranslator
        translated = GoogleTranslator(source="auto", target=short_lang).translate(text)
        if translated:
            _TRANSLATE_CACHE[cache_key] = translated
            return translated
    except Exception as e:
        print(f"[brand_lang] GoogleTranslator fallback to '{short_lang}' failed: {e}")

    return text



def get_voice_for_lang(lang="en"):
    return LANGUAGES.get(lang, LANGUAGES["en"])["voice"]


def load_watermark_logo(max_w=170, profile: str = "kids"):
    logo_file = get_logo_file(profile)
    if not os.path.exists(logo_file):
        return None
    img = cv2.imread(logo_file, cv2.IMREAD_UNCHANGED)
    if img is None:
        return None
    h, w = img.shape[:2]
    scale = min(1.0, max_w / max(1, w))
    nw, nh = max(1, int(w * scale)), max(1, int(h * scale))
    return cv2.resize(img, (nw, nh), interpolation=cv2.INTER_AREA)


def overlay_watermark_rgb(frame_rgb, brand_cfg, logo_bgra=None):
    """Overlay channel logo or handle pill onto an RGB MoviePy frame."""
    if not brand_cfg.get("watermark_enabled", True):
        return frame_rgb

    out = frame_rgb.copy()
    fh, fw = out.shape[:2]

    if logo_bgra is not None:
        lh, lw = logo_bgra.shape[:2]
        x, y = fw - lw - 28, 36
        if logo_bgra.ndim == 3 and logo_bgra.shape[2] == 4:
            alpha = (logo_bgra[:, :, 3:4].astype(np.float32) / 255.0) * 0.85
            rgb = cv2.cvtColor(logo_bgra[:, :, :3], cv2.COLOR_BGR2RGB).astype(np.float32)
            roi = out[y : y + lh, x : x + lw].astype(np.float32)
            out[y : y + lh, x : x + lw] = (rgb * alpha + roi * (1.0 - alpha)).astype(np.uint8)
        else:
            rgb = cv2.cvtColor(logo_bgra, cv2.COLOR_BGR2RGB)
            out[y : y + lh, x : x + lw] = cv2.addWeighted(out[y : y + lh, x : x + lw], 0.25, rgb, 0.75, 0)
        return out

    # Fallback: semi-transparent handle pill in top-right corner
    handle = (brand_cfg.get("channel_name") or "@KidsFunShorts").strip()
    if handle:
        font = cv2.FONT_HERSHEY_DUPLEX
        (tw, th), _ = cv2.getTextSize(handle, font, 0.95, 2)
        px, py = fw - tw - 48, 36
        overlay = out.copy()
        cv2.rectangle(overlay, (px - 16, py), (fw - 24, py + th + 24), (25, 35, 65), -1)
        out = cv2.addWeighted(overlay, 0.65, out, 0.35, 0)
        cv2.putText(out, handle, (px, py + th + 10), font, 0.95, (255, 255, 255), 2, cv2.LINE_AA)

    return out


def build_outro_clip(lang="en", fps=30):
    """Generate a 2.2-second animated Subscribe Outro CTA clip."""
    os.makedirs("output/tmp", exist_ok=True)
    brand = load_brand()
    lang_cfg = LANGUAGES.get(lang, LANGUAGES["en"])

    mp3 = f"output/tmp/outro_{lang}.mp3"
    silent = f"output/tmp/outro_{lang}_s.mp4"
    final = f"output/tmp/outro_{lang}_f.mp4"

    async def _tts():
        await edge_tts.Communicate(
            lang_cfg["outro_voice"], voice=lang_cfg["voice"], rate="+5%", pitch="+4Hz"
        ).save(mp3)

    asyncio.run(_tts())
    voice = AudioFileClip(mp3)
    dur = max(voice.duration + 0.3, 2.0)
    total_f = int(dur * fps)
    voice.close()

    W, H = 1080, 1920
    out = cv2.VideoWriter(silent, cv2.VideoWriter_fourcc(*"mp4v"), fps, (W, H))
    font = cv2.FONT_HERSHEY_DUPLEX
    cta_text = brand.get("outro_cta") or lang_cfg["outro_cta"]
    handle = brand.get("channel_name") or "@KidsFunShorts"

    for f in range(total_f):
        t = f / fps
        frame = np.full((H, W, 3), (255, 232, 180), dtype=np.uint8)

        # Pulsing red YouTube Subscribe button
        pulse = 1.0 + 0.06 * math.sin(2 * math.pi * 3.0 * t)
        bw, bh = int(680 * pulse), int(150 * pulse)
        bx, by = (W - bw) // 2, 860 - bh // 2
        cv2.rectangle(frame, (bx + 10, by + 12), (bx + bw + 10, by + bh + 12), (170, 170, 170), -1)
        cv2.rectangle(frame, (bx, by), (bx + bw, by + bh), (30, 30, 235), -1)
        cv2.rectangle(frame, (bx, by), (bx + bw, by + bh), (255, 255, 255), 8)

        (tw, th), _ = cv2.getTextSize(cta_text, font, 1.85, 6)
        cv2.putText(frame, cta_text, ((W - tw) // 2, by + (bh + th) // 2), font, 1.85, (255, 255, 255), 6, cv2.LINE_AA)

        # Top celebration text + channel handle below
        top = lang_cfg["outro_top"]
        (ttw, _), _ = cv2.getTextSize(top, font, 2.4, 7)
        cv2.putText(frame, top, ((W - ttw) // 2, 620), font, 2.4, (255, 255, 255), 14, cv2.LINE_AA)
        cv2.putText(frame, top, ((W - ttw) // 2, 620), font, 2.4, (35, 65, 210), 7, cv2.LINE_AA)

        (htw, _), _ = cv2.getTextSize(handle, font, 1.6, 4)
        cv2.putText(frame, handle, ((W - htw) // 2, 1140), font, 1.6, (40, 40, 80), 4, cv2.LINE_AA)

        out.write(frame)

    out.release()
    v = VideoFileClip(silent)
    a = AudioFileClip(mp3)
    v.with_audio(a).write_videofile(final, codec="libx264", audio_codec="aac", logger=None)
    v.close()
    a.close()
    return final
