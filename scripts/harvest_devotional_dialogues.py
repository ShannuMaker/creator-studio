#!/usr/bin/env python3
"""
Dynamic Web Devotional Slogan, Vedic/Upanishadic Wisdom & Phalashruti Extractor.
Uses DuckDuckGo Search (ddgs) across hi, te, kn, ml, ta, mr, gu, bn (strictly NO English).
Zero-repeat via SHA-256 text_hash.
"""
import hashlib
import random
import re
import sys
import time
from pathlib import Path

from ddgs import DDGS

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app import db

SCRIPT_RANGES = {
    "hi": (0x0900, 0x097F),
    "mr": (0x0900, 0x097F),
    "te": (0x0C00, 0x0C7F),
    "kn": (0x0C80, 0x0CFF),
    "ml": (0x0D00, 0x0D7F),
    "ta": (0x0B80, 0x0BFF),
    "gu": (0x0A80, 0x0AFF),
    "bn": (0x0980, 0x09FF),
}

# Short 2-3 word queries: (lang_code, kind, query)
# kind: "slogan" -> web_ddgs_slogan:<lang> | "wisdom" -> web_ddgs_wisdom:<lang>
DEITY_WEB_QUERIES = {
    "Lord Ganesha": [
        ("hi", "slogan", "गणेश सुविचार"),
        ("hi", "wisdom", "गणपति अथर्वशीर्ष फलश्रुति"),
        ("te", "slogan", "వినాయకుడు సూక్తులు"),
        ("kn", "slogan", "ಗಣೇಶ ಸುಭಾಷಿತ"),
        ("ta", "slogan", "விநாயகர் பொன்மொழிகள்"),
        ("mr", "slogan", "गणपती सुविचार"),
    ],
    "Lord Shiva": [
        ("hi", "slogan", "महादेव सुविचार"),
        ("hi", "wisdom", "शिव उपनिषद सुभाषित"),
        ("te", "slogan", "శివుడు సూక్తులు"),
        ("kn", "slogan", "ಶಿವ ಸುಭಾಷಿತ"),
        ("ml", "slogan", "ശിവൻ ഭക്തി സന്ദേശങ്ങൾ"),
        ("ta", "slogan", "சிவன் பொன்மொழிகள்"),
    ],
    "Lord Hanuman": [
        ("hi", "slogan", "हनुमान सुविचार"),
        ("hi", "wisdom", "हनुमान फलश्रुति श्लोक"),
        ("te", "slogan", "హనుమాన్ సూక్తులు"),
        ("kn", "slogan", "ಆಂಜನೇಯ ಸುಭಾಷಿತ"),
        ("ta", "slogan", "அனுமன் பொன்மொழிகள்"),
    ],
    "Lord Rama": [
        ("hi", "slogan", "श्री राम सुविचार"),
        ("hi", "wisdom", "रामायण उपदेश सुभाषित"),
        ("te", "slogan", "శ్రీరాముడు సూక్తులు"),
        ("kn", "slogan", "ಶ್ರೀ ರಾಮ ಸುಭಾಷಿತ"),
        ("ta", "slogan", "ஸ்ரீ ராமர் பொன்மொழிகள்"),
    ],
    "Lord Krishna": [
        ("hi", "slogan", "श्री कृष्ण सुविचार"),
        ("hi", "wisdom", "भगवद्गीता उपदेश श्लोक"),
        ("te", "wisdom", "భగవద్గీత సూక్తులు"),
        ("kn", "slogan", "ಶ್ರೀ ಕೃಷ್ಣ ಸುಭಾಷಿತ"),
        ("ml", "slogan", "ശ്രീകൃഷ്ണൻ സന്ദേശങ്ങൾ"),
        ("gu", "slogan", "શ્રી કૃષ્ણ સુવિચાર"),
    ],
    "Lord Vishnu": [
        ("hi", "slogan", "भगवान विष्णु सुविचार"),
        ("hi", "wisdom", "विष्णु सहस्रनाम फलश्रुति"),
        ("te", "slogan", "వేంకటేశ్వర సూక్తులు"),
        ("ta", "slogan", "பெருமாள் பொன்மொழிகள்"),
    ],
    "Lord Murugan": [
        ("ta", "slogan", "முருகன் பொன்மொழிகள்"),
        ("ta", "wisdom", "கந்தர் அனுபூதி வாசகம்"),
        ("te", "slogan", "సుబ్రహ్మణ్య స్వామి సూక్తులు"),
        ("kn", "slogan", "ಸುಬ್ರಹ್ಮಣ್ಯ ಸುಭಾಷಿತ"),
        ("ml", "slogan", "സുബ്രഹ്മണ്യ സന്ദേശങ്ങൾ"),
    ],
    "Goddess Durga": [
        ("hi", "slogan", "माँ दुर्गा सुविचार"),
        ("hi", "wisdom", "दुर्गा सप्तशती फलश्रुति"),
        ("te", "slogan", "దుర్గామాత సూక్తులు"),
        ("bn", "slogan", "মা দুর্গা বাণী"),
        ("ta", "slogan", "அம்மன் பொன்மொழிகள்"),
    ],
    "Goddess Lakshmi": [
        ("hi", "slogan", "माँ लक्ष्मी सुविचार"),
        ("hi", "wisdom", "श्री सूक्त फलश्रुति"),
        ("te", "slogan", "లక్ష్మీదేవి సూక్తులు"),
        ("kn", "slogan", "ಲಕ್ಷ್ಮಿ ಸುಭಾಷಿತ"),
        ("ta", "slogan", "மகாலட்சுமி பொன்மொழிகள்"),
    ],
    "Goddess Saraswati": [
        ("hi", "slogan", "माँ सरस्वती सुविचार"),
        ("hi", "wisdom", "उपनिषद विद्या सुभाषित"),
        ("te", "slogan", "సరస్వతీ దేవి సూక్తులు"),
        ("bn", "slogan", "মা সরস্বতী বাণী"),
        ("ta", "slogan", "சரஸ்வதி பொன்மொழிகள்"),
    ],
}

LATIN_RE = re.compile(r"[A-Za-z]")
URL_RE = re.compile(r"https?://\S+|www\.\S+")
JUNK_RE = re.compile(r"(#\S+|@\S+|\[\d+\]|^\s*[\d०-९౦-౯೦-೯൦-൯௦-௯]+[\.\)\-:]\s*)")

# Block SEO / listicle meta phrases from leaking into captions
SEO_BLOCKLIST = (
    "स्टेटस", "शायरी", "कोट्स", "डाउनलोड", "व्हाट्सएप", "फेसबुक", "इंस्टाग्राम",
    "अध्याय", "लिप्यंतरण", "अर्थ सहित", "कैसे पढ़ें", "प्रसिद्ध", "पर्व में", "युद्ध-भूमि", "हिंदी अर्थ", "सुविचार",
    "కోట్స్", "స్టేటస్", "వాట్సాప్", "డౌన్‌లోడ్", "హిందూ", "ప్రసిద్ధి", "సంప్రదాయం", "ఆరాధించబడే", "సూక్తులు",
    "வாட்ஸ்அப்", "ஸ்டேட்டஸ்", "பதிவிறக்கம்", "பொன்மொழிகள்", "தத்துவங்கள்",
    "ಸ್ಟೇಟಸ್", "ವಾಟ್ಸಾಪ್", "ಸುಭಾಷಿತ", "സ്റ്റാറ്റസ്", "സന്ദേശങ്ങൾ",
)


def _matches_script(text: str, lang: str) -> bool:
    lo, hi = SCRIPT_RANGES.get(lang, (0x0900, 0x0D7F))
    indic_chars = sum(1 for ch in text if lo <= ord(ch) <= hi)
    return indic_chars >= 15


def _clean_candidate(raw: str) -> str:
    txt = URL_RE.sub("", raw)
    txt = JUNK_RE.sub("", txt)
    txt = re.sub(r"\s+", " ", txt).strip(" \t\r\n-*•:\"'“”‘’|।॥")
    return txt


def _extract_lines_from_snippet(snippet: str, lang: str) -> list[str]:
    if not snippet:
        return []
    parts = re.split(r"(?:\n+|(?<=[।॥!?\.])\s+|\s+[|\-–—•]\s+)", snippet)
    out = []
    for part in parts:
        cleaned = _clean_candidate(part)
        if not (22 <= len(cleaned) <= 145):
            continue
        if len(cleaned.split()) < 4:
            continue
        if LATIN_RE.search(cleaned):
            continue
        if re.search(r"[0-9०-९]|\.\.|…|--|:", cleaned):
            continue
        if cleaned.count(",") >= 3:
            continue
        if any(bad in cleaned for bad in SEO_BLOCKLIST):
            continue
        if not _matches_script(cleaned, lang):
            continue
        if not cleaned.endswith(("॥", "।", "!", "?")):
            cleaned = cleaned + " ॥"
        out.append(cleaned)
    return out


def harvest_web_slogans_and_wisdom(max_results_per_query: int = 8) -> tuple[int, int]:
    inserted_slogans = 0
    inserted_wisdom = 0
    deities = list(DEITY_WEB_QUERIES.items())
    random.shuffle(deities)

    with DDGS() as ddgs, db.get_conn() as conn, conn.cursor() as cur:
        for deity_label, queries in deities:
            # Pick 1 query per deity per run (alternating wisdom & slogans) to avoid DDG rate limits
            selected = [random.choice(queries)]

            for lang, kind, query in selected:
                try:
                    time.sleep(3.5)
                    results = []
                    for _b in ("html", "bing", "google"):
                        try:
                            results = list(
                                ddgs.text(query, max_results=max_results_per_query, backend=_b)
                            )
                            if results:
                                break
                        except Exception:
                            continue
                except Exception as e:
                    print(f"[web-{kind}] {deity_label} ({lang}) skipped: {e}")
                    continue

                source_tag = f"web_ddgs_{kind}:{lang}"
                for r in results:
                    body = r.get("body", "")
                    for line in _extract_lines_from_snippet(body, lang):
                        h = hashlib.sha256(line.encode("utf-8")).hexdigest()
                        cur.execute(
                            """
                            INSERT INTO devotional_dialogues
                                (deity_label, dialogue_text, original_text, original_lang, text_hash, source_name, review_status)
                            VALUES (%s, %s, %s, %s, %s, %s, 'pending')
                            ON CONFLICT (text_hash) DO NOTHING
                            """,
                            (deity_label, line, line, lang, h, source_tag),
                        )
                        if cur.rowcount > 0:
                            if kind == "wisdom":
                                inserted_wisdom += 1
                            else:
                                inserted_slogans += 1
            conn.commit()
    return inserted_slogans, inserted_wisdom


def main():
    s_cnt, w_cnt = harvest_web_slogans_and_wisdom(max_results_per_query=8)
    print(
        f"[web-harvester] Inserted {s_cnt} new slogans + {w_cnt} new Vedic/Upanishadic wisdom & Phalashruti lines."
    )


if __name__ == "__main__":
    main()
