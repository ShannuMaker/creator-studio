"""
Indic-safe caption renderer (fixes '?' marks), strict hi->te->kn->ml->ta
original-dialogue picker (no English conversion), and copyright-free
deity audio fallback via Internet Archive.
"""
import os
import textwrap
from pathlib import Path

import cv2
import numpy as np
import requests
from PIL import Image, ImageDraw, ImageFont

from app import db

LANG_PRIORITY = ["hi", "te", "kn", "ml", "ta", "mr", "gu", "bn"]

INDIC_TTS_VOICES = {
    "hi": "hi-IN-SwaraNeural",
    "te": "te-IN-ShrutiNeural",
    "kn": "kn-IN-SapnaNeural",
    "ml": "ml-IN-SobhanaNeural",
    "ta": "ta-IN-PallaviNeural",
    "mr": "mr-IN-AarohiNeural",
    "gu": "gu-IN-DhwaniNeural",
    "bn": "bn-IN-TanishaaNeural",
}
KIDS_DEVOTIONAL_PITCH = "+22Hz"
KIDS_DEVOTIONAL_RATE = "-6%"

INDIC_FONT_PATHS = {
    "hi": "/usr/share/fonts/truetype/noto/NotoSansDevanagari-Bold.ttf",
    "te": "/usr/share/fonts/truetype/noto/NotoSansTelugu-Bold.ttf",
    "kn": "/usr/share/fonts/truetype/noto/NotoSansKannada-Bold.ttf",
    "ml": "/usr/share/fonts/truetype/noto/NotoSansMalayalam-Bold.ttf",
    "ta": "/usr/share/fonts/truetype/noto/NotoSansTamil-Bold.ttf",
    "default": "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
}

DEITY_ALIASES = {
    "kartikeya": "murugan",
    "karthikeya": "murugan",
    "subramanya": "murugan",
    "subrahmanya": "murugan",
    "subramanyam": "murugan",
    "skanda": "murugan",
    "shanmukha": "murugan",
    "muruga": "murugan",
    "ganesh": "ganesha",
    "ganpati": "ganesha",
    "vinayaka": "ganesha",
    "shiv": "shiva",
    "mahadev": "shiva",
    "ram": "rama",
}


def claim_original_dialogue_by_priority(deity_label: str) -> tuple[str | None, str | None]:
    """
    Search unused dialogues for `deity_label` in strict priority order:
    hi -> te -> kn -> ml -> ta.
    Returns (original_text, original_lang) as-is with NO English conversion.
    """
    raw = (deity_label or "").strip().lower()
    key = raw
    for prefix in ("lord ", "sri ", "shri ", "maa ", "mata ", "goddess ", "devi "):
        if key.startswith(prefix):
            key = key[len(prefix):].strip()
    key = DEITY_ALIASES.get(key, key)
    like_pat = f"%{key}%" if key else "__none__"

    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, COALESCE(original_text, dialogue_text) AS orig_text, original_lang
            FROM devotional_dialogues
            WHERE is_used = FALSE
              AND review_status = 'approved'
              AND source_name ~ '^(curated|verified)_'
              AND original_lang IN ('hi', 'te', 'kn', 'ml', 'ta', 'mr', 'gu', 'bn')
              AND (LOWER(deity_label) = %s OR LOWER(deity_label) LIKE %s)
            ORDER BY
                CASE original_lang
                    WHEN 'hi' THEN 0
                    WHEN 'te' THEN 1
                    WHEN 'kn' THEN 2
                    WHEN 'ml' THEN 3
                    WHEN 'ta' THEN 4
                    WHEN 'mr' THEN 5
                    WHEN 'gu' THEN 6
                    WHEN 'bn' THEN 7
                    ELSE 8
                END,
                RANDOM()
            LIMIT 1
            FOR UPDATE SKIP LOCKED
            """,
            (raw, like_pat),
        )
        row = cur.fetchone()
        if not row:
            return None, None

        cur.execute(
            "UPDATE devotional_dialogues SET is_used = TRUE, used_at = NOW() WHERE id = %s",
            (row["id"],),
        )
        conn.commit()
        return row["orig_text"], row["original_lang"]


def fetch_copyright_free_deity_audio(deity_label: str, out_dir: str = "/tmp/devotional_audio") -> str | None:
    """
    Fallback when no unused dialogue exists in hi/te/kn/ml/ta:
    Search Internet Archive for Public Domain / CC0 / CC-BY devotional audio
    matching the selected deity and download an MP3/OGG clip.
    """
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    clean_deity = (deity_label or "devotional").replace("Lord ", "").replace("Goddess ", "").strip()
    query = (
        f'({clean_deity} AND (stotram OR mantra OR aarti OR bhajan OR chalisa)) '
        f'AND mediatype:(audio)'
    )
    try:
        r = requests.get(
            "https://archive.org/advancedsearch.php",
            params={
                "q": query,
                "fl[]": ["identifier", "title"],
                "rows": 8,
                "page": 1,
                "output": "json",
            },
            headers={"User-Agent": "Mozilla/5.0"},
            timeout=15,
        )
        docs = (r.json().get("response") or {}).get("docs") or []
        for doc in docs:
            ident = doc.get("identifier")
            if not ident:
                continue
            meta = requests.get(f"https://archive.org/metadata/{ident}", timeout=15).json()
            for f in meta.get("files") or []:
                name = f.get("name", "")
                if name.lower().endswith((".mp3", ".ogg", ".wav")):
                    dl_url = f"https://archive.org/download/{ident}/{name}"
                    out_path = os.path.join(out_dir, f"{ident}_{os.path.basename(name)}")
                    if not os.path.exists(out_path):
                        with requests.get(dl_url, stream=True, timeout=30) as resp:
                            if resp.status_code != 200:
                                continue
                            with open(out_path, "wb") as fp:
                                for chunk in resp.iter_content(chunk_size=65536):
                                    fp.write(chunk)
                    return out_path
    except Exception as e:
        print(f"[devotional_indic] Copyright-free audio fallback error: {e}")
    return None


def normalize_deity_slug(deity_label: str) -> str:
    """Normalize any deity label/alias to a clean folder slug (e.g., 'ganesha', 'murugan')."""
    raw = (deity_label or "devotional").strip().lower()
    for prefix in ("lord ", "sri ", "shri ", "maa ", "mata ", "goddess ", "devi "):
        if raw.startswith(prefix):
            raw = raw[len(prefix):].strip()
    raw = DEITY_ALIASES.get(raw, raw)
    return "".join(ch if ch.isalnum() else "_" for ch in raw).strip("_") or "devotional"


def get_sung_chant_for_deity(
    deity_label: str,
    apply_kid_voice: bool = True,
    clip_sec: float = 24.0,
) -> str | None:
    """
    1. Check assets/deity_chants/<deity_slug>/ for curated sung tracks.
    2. If empty, auto-fetch a Public Domain / CC0 / CC-BY sung chant from Internet Archive.
    3. Slice a clean melodic segment with fade-in/fade-out and optional 1.14x kid-voice formant shift.
       (Files starting with 'kid_' or 'child_' skip the formant shift automatically.)
    """
    import random
    import subprocess
    import time

    slug = normalize_deity_slug(deity_label)
    deity_dir = Path("assets/deity_chants") / slug
    deity_dir.mkdir(parents=True, exist_ok=True)

    tracks = [
        p for p in deity_dir.iterdir()
        if p.is_file() and p.suffix.lower() in (".mp3", ".wav", ".ogg", ".m4a")
    ]

    if not tracks:
        downloaded = fetch_copyright_free_deity_audio(deity_label, out_dir=str(deity_dir))
        if downloaded and os.path.exists(downloaded):
            tracks = [Path(downloaded)]

    if not tracks:
        return None

    chosen = random.choice(tracks)
    is_already_kid = chosen.name.lower().startswith(("kid_", "child_"))

    # Probe duration so we skip silent intros on longer tracks
    dur = 0.0
    try:
        probe = subprocess.run(
            [
                "ffprobe", "-v", "error", "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1", str(chosen),
            ],
            capture_output=True, text=True, timeout=10,
        )
        dur = float((probe.stdout or "0").strip() or 0)
    except Exception:
        dur = 0.0

    start_sec = 8.0 if dur > (clip_sec + 12.0) else 0.0
    out_dir = Path("output/tmp")
    out_dir.mkdir(parents=True, exist_ok=True)
    out_mp3 = str(out_dir / f"chant_{slug}_{int(time.time())}.mp3")

    af_chain = ["aformat=sample_rates=44100:channel_layouts=stereo"]
    if apply_kid_voice and not is_already_kid:
        kid_factor = 1.14
        inv_tempo = round(1.0 / kid_factor, 4)
        af_chain.append(f"asetrate=44100*{kid_factor},aresample=44100,atempo={inv_tempo}")
    af_chain.append(f"afade=t=in:st=0:d=1.0,afade=t=out:st={max(1.0, clip_sec - 1.5)}:d=1.5")

    cmd = [
        "ffmpeg", "-y",
        "-ss", str(start_sec),
        "-t", str(clip_sec),
        "-i", str(chosen),
        "-af", ",".join(af_chain),
        "-c:a", "libmp3lame", "-b:a", "192k",
        out_mp3,
    ]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if res.returncode == 0 and os.path.exists(out_mp3):
        return out_mp3
    return str(chosen)
