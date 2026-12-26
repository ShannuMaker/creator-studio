import random
from deep_translator import GoogleTranslator
from app.devotional_renderer import render_devotional_short
from app import renderer as _base_renderer

# Multiple respectful, verified all-ages reflections per deity so every image/cron gets fresh dialogue
REFLECTIONS = {
    "Lord Ganesha": [
        "Lord Ganesha, the remover of obstacles, reminds us to begin every new journey with wisdom and humility.",
        "Before any great effort, pause and seek clarity. Lord Ganesha teaches that patience turns every barrier into a stepping stone.",
        "Lord Ganesha's calm presence shows us that true intelligence is always paired with kindness and devotion.",
        "When the mind is steady and grateful, every path opens smoothly. May Lord Ganesha bless your work today.",
        "Remember Lord Ganesha's lesson: listen deeply, think clearly, and move forward with quiet confidence.",
    ],
    "Lord Shiva": [
        "Lord Shiva represents inner stillness and transformation. True strength comes from a calm and focused mind.",
        "In the silence of meditation, Lord Shiva teaches us to let go of anger, fear, and restless thoughts.",
        "Just as Shiva remains peaceful amid the cosmos, stay centered no matter how loud the world becomes.",
        "Every ending carries the seed of a new beginning. Walk forward with courage and faith in Lord Shiva.",
        "Breathe deeply and find stillness within. Lord Shiva reminds us that peace is already inside your heart.",
    ],
    "Lord Vishnu": [
        "Lord Vishnu, the preserver of cosmic order, teaches us to walk the path of dharma with compassion and balance.",
        "Through every season of life, Lord Vishnu's grace reminds us to stay steady, truthful, and kind.",
        "Harmony grows when we protect what is right and act with a selfless heart. May Lord Vishnu guide your day.",
        "Lord Vishnu's serene smile teaches us to face responsibilities with calm devotion rather than worry.",
        "Trust the rhythm of the universe. With patience and right action, balance always returns.",
    ],
    "Lord Krishna": [
        "In the Bhagavad Gita, Lord Krishna reminds us to perform our duty with full devotion, without fear of the outcome.",
        "Lord Krishna's flute calls the mind away from stress and back toward joy, love, and inner peace.",
        "Focus on sincere effort today and release anxiety about tomorrow. That is the timeless wisdom of Lord Krishna.",
        "A peaceful heart sees beauty in every moment. Carry Lord Krishna's calm joy into everything you do.",
        "True devotion is found in kindness, honesty, and a smiling heart. May Lord Krishna's blessings stay with you.",
    ],
    "Lord Hanuman": [
        "Lord Hanuman embodies selfless service, courage, and unwavering devotion. With faith in the heart, no challenge is too great.",
        "When doubt holds you back, remember Lord Hanuman's fearless leap across the ocean with complete trust.",
        "True power is always humble. Lord Hanuman shows us that strength shines brightest when used to help others.",
        "Stay disciplined, stay fearless, and keep your heart pure. May Lord Hanuman fill your day with energy.",
        "No mountain is too heavy for a devoted mind. Walk through today with Lord Hanuman's quiet courage.",
    ],
    "Goddess Lakshmi": [
        "Goddess Lakshmi blesses homes filled with gratitude, cleanliness, honesty, and kindness toward all beings.",
        "True prosperity begins with a grateful heart and sincere effort. May Goddess Lakshmi bring peace to your home.",
        "Where there is harmony, hard work, and generosity, Goddess Lakshmi's grace naturally flows.",
        "Value both inner peace and outer abundance. Today, welcome clarity, warmth, and positivity into your life.",
        "Share kindness freely and work with integrity. May Goddess Lakshmi's light brighten your path.",
    ],
    "Goddess Saraswati": [
        "Goddess Saraswati is the light of knowledge, music, and clarity. True wealth grows when we never stop learning.",
        "A calm, curious mind is the greatest gift. May Goddess Saraswati bless your thoughts and words today.",
        "Speak with truth, learn with humility, and create with joy. That is the living grace of Goddess Saraswati.",
        "Wisdom shines brightest when shared with patience and respect. Keep seeking knowledge every single day.",
        "Let clarity replace confusion and creativity replace stress. May Goddess Saraswati guide your studies and work.",
    ],
    "Goddess Durga": [
        "Goddess Durga symbolizes fearless grace and the triumph of righteousness over negativity.",
        "Within every calm heart lies immense courage. Goddess Durga reminds us to stand firm for what is right.",
        "Release fear and welcome inner strength. With faith and clarity, every shadow fades away.",
        "Goddess Durga's radiant energy teaches us to balance fierce determination with deep compassion.",
        "Walk forward with dignity and confidence today. May Goddess Durga protect and inspire you.",
    ],
    "Lord Rama": [
        "Lord Rama stands for truth, dignity, and keeping one's word even in the most difficult times.",
        "Calmness in adversity is the mark of true character. Remember Lord Rama's grace and steadiness today.",
        "Treat every person with respect, humility, and fairness. That is the timeless path of Lord Rama.",
        "When we choose honesty over convenience, our heart stays light and fearless. May Lord Rama guide you.",
        "Patience, duty, and compassion build a meaningful life. Carry Lord Rama's quiet strength into your day.",
    ],
    "Lord Murugan": [
        "Lord Murugan represents clarity, courage, and youthful energy guided by spiritual wisdom.",
        "Cut through hesitation with focus and determination. May Lord Murugan bless your efforts with success.",
        "True victory begins with mastering one's own mind. Walk today with Lord Murugan's bright, fearless spirit.",
        "Stay dedicated to your goals while keeping your heart humble and peaceful.",
        "Let wisdom guide your energy and faith guide your steps. May Lord Murugan illuminate your path.",
    ],
}

GENERIC_LINES = [
    "Take a peaceful moment to reflect on {lbl} and carry calm, positive energy into your day.",
    "Pause, breathe deeply, and welcome the serene blessings of {lbl} into your heart.",
    "May the timeless grace of {lbl} bring clarity, strength, and peace to your mind today.",
]

LANG_TO_VOICE = {
    "en": "en_m",
    "hi": "hi_m",
    "te": "te_m",
    "ta": "ta_m",
    "kn": "en_m",
    "ml": "en_m",
    "mr": "hi_m",
    "es": "en_m",
}

OUTRO_BY_LANG = {
    "en": "Om Shanti",
    "hi": "ॐ शांति",
    "te": "ఓం శాంతి",
    "ta": "ஓம் சாந்தி",
    "kn": "ಓಂ ಶಾಂತಿ",
    "ml": "ഓം ശാന്തി",
    "mr": "ॐ शांती",
    "gu": "ૐ શાંતિ",
    "bn": "ওঁ শান্তি",
}


def _safe_translate(text: str, target_lang: str) -> str:
    from app.brand_lang import translate_text
    return translate_text(text, target_lang)


def _normalize_deity_key(label: str) -> str:
    s = (label or "").strip().lower()
    for prefix in ("lord ", "sri ", "shri ", "maa ", "mata ", "goddess ", "devi "):
        if s.startswith(prefix):
            s = s[len(prefix):].strip()
    aliases = {
        "ganesh": "ganesha",
        "ganpati": "ganesha",
        "vinayaka": "ganesha",
        "shiv": "shiva",
        "mahadev": "shiva",
        "ram": "rama",
        "krishn": "krishna",
        "hanumaan": "hanuman",
    }
    return aliases.get(s, s)


_RECENT_LINES_FILE = "output/tmp/devotional_recent_lines.json"
_RECENT_LINES_MAX = 50


def _load_recent_lines() -> list[str]:
    import json as _json, os as _os
    if not _os.path.exists(_RECENT_LINES_FILE):
        return []
    try:
        with open(_RECENT_LINES_FILE, "r", encoding="utf-8") as f:
            data = _json.load(f)
        return [str(x) for x in data] if isinstance(data, list) else []
    except Exception:
        return []


def _save_recent_line(line: str) -> None:
    import json as _json, os as _os
    if not line:
        return
    _os.makedirs(_os.path.dirname(_RECENT_LINES_FILE), exist_ok=True)
    recent = [x for x in _load_recent_lines() if x != line]
    recent.append(line)
    recent = recent[-_RECENT_LINES_MAX:]
    try:
        with open(_RECENT_LINES_FILE, "w", encoding="utf-8") as f:
            _json.dump(recent, f, ensure_ascii=False, indent=2)
    except Exception:
        pass



def recycle_exhausted_dialogues(deity_label: str | None = None, lang: str | None = None, keep_recent: int = 2) -> int:
    """Reset oldest used approved dialogues back to unused when a pool runs dry."""
    from app import db
    clauses = ["review_status = 'approved'", "COALESCE(is_used, FALSE) = TRUE"]
    params = []
    if deity_label:
        clauses.append("LOWER(deity_label) = LOWER(%s)")
        params.append(deity_label.strip())
    if lang:
        clauses.append("original_lang = %s")
        params.append(lang.strip())

    where_sql = " AND ".join(clauses)
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            f"""
            WITH candidates AS (
                SELECT id
                FROM devotional_dialogues
                WHERE {where_sql}
                ORDER BY COALESCE(used_at, '1970-01-01'::timestamp) ASC, id ASC
                OFFSET %s
            )
            UPDATE devotional_dialogues d
            SET is_used = FALSE
            FROM candidates c
            WHERE d.id = c.id
            RETURNING d.id;
            """,
            params + [max(0, keep_recent)],
        )
        rows = cur.fetchall()
        conn.commit()
        return len(rows)

def _claim_unused_db_dialogue(label: str) -> str | None:
    """Atomically claim one unused dialogue matching the deity; recycle oldest used row if exhausted."""
    from app import db
    raw_label = (label or "").strip().lower()
    key = _normalize_deity_key(label)
    like_pat = f"%{key}%" if key else "__no_match__"
    recent_set = set(_load_recent_lines())
    try:
        with db.get_conn() as conn, conn.cursor() as cur:
            base_where = """
                review_status = 'approved'
                AND source_name ~ '^(curated|verified)_'
                AND (
                    LOWER(deity_label) = %s
                    OR LOWER(deity_label) LIKE %s
                    OR deity_label = 'Universal'
                )
            """
            order_sql = """
                ORDER BY
                    CASE WHEN COALESCE(is_used, FALSE) = FALSE THEN 0 ELSE 1 END,
                    CASE
                        WHEN LOWER(deity_label) = %s THEN 0
                        WHEN LOWER(deity_label) LIKE %s THEN 1
                        ELSE 2
                    END,
                    COALESCE(used_at, '1970-01-01'::timestamp) ASC,
                    RANDOM()
            """
            cur.execute(
                f"""
                SELECT id, dialogue_text
                FROM devotional_dialogues
                WHERE {base_where}
                {order_sql}
                LIMIT 5
                FOR UPDATE SKIP LOCKED
                """,
                (raw_label, like_pat, raw_label, like_pat),
            )
            rows = cur.fetchall()
            if not rows:
                return None
            chosen = next((r for r in rows if r["dialogue_text"] not in recent_set), rows[0])
            cur.execute(
                "UPDATE devotional_dialogues SET is_used = TRUE, used_at = NOW() WHERE id = %s",
                (chosen["id"],),
            )
            conn.commit()
            _save_recent_line(chosen["dialogue_text"])
            return chosen["dialogue_text"]
    except Exception as e:
        print(f"[devotional_auto] DB dialogue lookup failed: {e}")
        return None


def _pick_unique_line(label: str, used_lines: set[str], image_id: int | None = None) -> str:
    recent_set = set(_load_recent_lines())
    blocked = used_lines | recent_set

    db_line = _claim_unused_db_dialogue(label)
    if db_line and db_line not in used_lines:
        used_lines.add(db_line)
        _save_recent_line(db_line)
        return db_line

    pool = REFLECTIONS.get(label)
    if pool:
        candidates = [line for line in pool if line not in blocked]
        if not candidates:
            candidates = [line for line in pool if line not in used_lines] or pool
        chosen = random.choice(candidates)
    else:
        generic_pool = [g.format(lbl=label) for g in GENERIC_LINES]
        candidates = [g for g in generic_pool if g not in blocked] or generic_pool
        chosen = random.choice(candidates)
    used_lines.add(chosen)
    _save_recent_line(chosen)
    return chosen


def _claim_canonical_dialogue_for_lang(label: str, target_lang: str) -> tuple[str | None, str]:
    """Claim one approved canonical dialogue strictly in target_lang, rotating least-recently-used rows."""
    from app import db
    raw_label = (label or "").strip().lower()
    key = _normalize_deity_key(label)
    like_pat = f"%{key}%" if key else "__no_match__"
    recent_set = set(_load_recent_lines())
    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, COALESCE(original_text, dialogue_text) AS txt, original_lang
            FROM devotional_dialogues
            WHERE original_lang = %s
              AND review_status = 'approved'
              AND source_name ~ '^(curated|verified)_'
              AND (
                  LOWER(deity_label) = %s
                  OR LOWER(deity_label) LIKE %s
                  OR deity_label = 'Universal'
              )
            ORDER BY
              CASE WHEN COALESCE(is_used, FALSE) = FALSE THEN 0 ELSE 1 END,
              CASE
                  WHEN LOWER(deity_label) = %s THEN 0
                  WHEN LOWER(deity_label) LIKE %s THEN 1
                  ELSE 2
              END,
              COALESCE(used_at, '1970-01-01'::timestamp) ASC,
              RANDOM()
            LIMIT 5
            FOR UPDATE SKIP LOCKED
            """,
            (target_lang, raw_label, like_pat, raw_label, like_pat),
        )
        rows = cur.fetchall()
        if not rows:
            recycled = recycle_exhausted_dialogues(label if label else None, target_lang, keep_recent=1)
            if recycled:
                cur.execute(
                    """
                    SELECT id, COALESCE(original_text, dialogue_text) AS txt, original_lang
                    FROM devotional_dialogues
                    WHERE original_lang = %s
                      AND review_status = 'approved'
                      AND source_name ~ '^(curated|verified)_'
                      AND (
                          LOWER(deity_label) = %s
                          OR LOWER(deity_label) LIKE %s
                          OR deity_label = 'Universal'
                      )
                    ORDER BY COALESCE(used_at, '1970-01-01'::timestamp) ASC, RANDOM()
                    LIMIT 5
                    FOR UPDATE SKIP LOCKED
                    """,
                    (target_lang, raw_label, like_pat),
                )
                rows = cur.fetchall()
        if not rows:
            return None, target_lang
        row = next((r for r in rows if r["txt"] not in recent_set), rows[0])
        cur.execute(
            "UPDATE devotional_dialogues SET is_used = TRUE, used_at = NOW() WHERE id = %s",
            (row["id"],),
        )
        conn.commit()
        _save_recent_line(row["txt"])
        return row["txt"], row["original_lang"]


def _build_devotional_video(items, style_title_prefix, outro_text, target_lang: str | None = None):
    from app.devotional_indic import (
        INDIC_TTS_VOICES,
        claim_original_dialogue_by_priority,
        get_sung_chant_for_deity,
    )

    image_paths = [it["file_path"] for it in items]
    labels = [it["label"] for it in items]
    main_subject = labels[0] if labels else "Daily Blessings"

    req_lang = (target_lang or "").strip().lower() or None
    if req_lang and req_lang not in INDIC_TTS_VOICES:
        supported = ", ".join(INDIC_TTS_VOICES.keys())
        raise ValueError(
            f"Devotional Shorts only support native Indic scripts ({supported}), not '{req_lang}'."
        )

    # Strategy: strict target_lang when cloning; otherwise hi -> te -> kn -> ml -> ta priority
    lines = []
    chosen_lang = req_lang
    for it in items:
        if req_lang:
            orig_text, orig_lang = _claim_canonical_dialogue_for_lang(it["label"], req_lang)
            if not orig_text:
                raise ValueError(
                    f"No approved canonical '{req_lang}' dialogue found for '{it['label']}'."
                )
        else:
            orig_text, orig_lang = claim_original_dialogue_by_priority(it["label"])
        if orig_text:
            lines.append(orig_text)
            if not chosen_lang:
                chosen_lang = orig_lang

    # Primary audio: real sung chant (local assets/deity_chants/<deity>/ or Internet Archive) + kid-voice filter
    sung_chant_path = None  # Use fast local Tanpura drone + crisp kids voice
    if not chosen_lang:
        chosen_lang = "hi"

    short_lang = chosen_lang or "hi"
    voice_key = short_lang

    title = _safe_translate(f"{style_title_prefix}: {main_subject}", short_lang)
    localized_outro = OUTRO_BY_LANG.get(short_lang, outro_text)
    script = "\n".join(lines)

    return render_devotional_short(
        image_paths=image_paths,
        title=title,
        script=script,
        bgm_path=sung_chant_path,
        mute_tts=False,
        blessing_outro=localized_outro,
        voice_key=voice_key,
    )


def render_devotional_wisdom(items, target_lang: str | None = None):
    return _build_devotional_video(items, "Daily Wisdom", "Om Shanti", target_lang=target_lang)


def render_devotional_darshan(items, target_lang: str | None = None):
    return _build_devotional_video(items, "Peaceful Darshan", "Om Shanti", target_lang=target_lang)


def render_devotional_symbolism(items, target_lang: str | None = None):
    return _build_devotional_video(items, "Sacred Meaning", "Om Shanti", target_lang=target_lang)
