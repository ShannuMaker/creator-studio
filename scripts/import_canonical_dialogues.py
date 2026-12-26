#!/usr/bin/env python3
"""One-time atomic importer for verified canonical devotional verses (JSON or CSV)."""

import argparse
import csv
import hashlib
import json
import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import db

SCRIPT_BLOCKS = {
    "devanagari": (0x0900, 0x097F),
    "bengali": (0x0980, 0x09FF),
    "gujarati": (0x0A80, 0x0AFF),
    "tamil": (0x0B80, 0x0BFF),
    "telugu": (0x0C00, 0x0C7F),
    "kannada": (0x0C80, 0x0CFF),
    "malayalam": (0x0D00, 0x0D7F),
}

LANG_TO_SCRIPT = {
    "hi": "devanagari",
    "mr": "devanagari",
    "bn": "bengali",
    "gu": "gujarati",
    "ta": "tamil",
    "te": "telugu",
    "kn": "kannada",
    "ml": "malayalam",
}

SOURCE_NAME_RE = re.compile(r"^verified_[a-z0-9_]+$")
HTML_TAG_RE = re.compile(r"<[^>]+>")
CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
WS_RE = re.compile(r"\s+")

MIN_SCRIPT_CHARS = 3
WARN_LONG_CHARS = 320


def normalize_text(raw: str) -> str:
    """Apply NFC normalization and collapse whitespace while keeping ZWJ/ZWNJ."""
    cleaned = raw.replace("\ufeff", "").replace("\u00a0", " ")
    cleaned = unicodedata.normalize("NFC", cleaned)
    return WS_RE.sub(" ", cleaned).strip()


def validate_script(text: str, lang: str) -> str | None:
    """Return an error message if text does not match the expected Indic script."""
    expected_script = LANG_TO_SCRIPT[lang]
    counts: dict[str, int] = {name: 0 for name in SCRIPT_BLOCKS}
    for ch in text:
        cp = ord(ch)
        for name, (lo, hi) in SCRIPT_BLOCKS.items():
            if lo <= cp <= hi:
                counts[name] += 1
                break

    expected_count = counts[expected_script]
    if expected_count < MIN_SCRIPT_CHARS:
        return (
            f"expected at least {MIN_SCRIPT_CHARS} {expected_script} characters "
            f"for lang='{lang}', found {expected_count}"
        )

    best_script = max(counts, key=counts.get)
    if best_script != expected_script and counts[best_script] > expected_count:
        return (
            f"dominant script is {best_script} ({counts[best_script]} chars), "
            f"does not match lang='{lang}' ({expected_script}: {expected_count} chars)"
        )
    return None


def load_rows(file_path: Path) -> list[dict]:
    """Load verse dicts from a JSON array/wrapper or UTF-8 (with optional BOM) CSV."""
    suffix = file_path.suffix.lower()
    if suffix == ".json":
        with file_path.open("r", encoding="utf-8-sig") as f:
            data = json.load(f)
        if isinstance(data, list):
            rows = data
        elif isinstance(data, dict):
            if isinstance(data.get("verses"), list):
                rows = data["verses"]
            elif isinstance(data.get("items"), list):
                rows = data["items"]
            else:
                raise ValueError("JSON object must contain a 'verses' or 'items' list.")
        else:
            raise ValueError("JSON root must be a list of verse objects.")
        if not all(isinstance(r, dict) for r in rows):
            raise ValueError("Every JSON entry must be an object.")
        return rows

    if suffix == ".csv":
        with file_path.open("r", encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f)
            if not reader.fieldnames:
                raise ValueError("CSV file is missing a header row.")
            return [
                {str(k).strip(): (v if v is not None else "") for k, v in row.items() if k is not None}
                for row in reader
            ]

    raise ValueError(f"Unsupported file format '{suffix}'. Use .json or .csv.")


def ensure_schema(cur) -> None:
    """Idempotently add canonical provenance columns and lookup index."""
    cur.execute(
        """
        ALTER TABLE devotional_dialogues
            ADD COLUMN IF NOT EXISTS source_ref TEXT,
            ADD COLUMN IF NOT EXISTS en_translation TEXT,
            ADD COLUMN IF NOT EXISTS review_note TEXT;
        CREATE INDEX IF NOT EXISTS idx_devotional_dialogues_source_ref
            ON devotional_dialogues (source_name, source_ref);
        """
    )


def validate_record(
    idx: int,
    raw: dict,
    defaults: dict,
) -> tuple[dict | None, list[str], list[str]]:
    """Validate and normalize a single row. Returns (record, errors, warnings)."""
    errors: list[str] = []
    warnings: list[str] = []

    def get_field(*keys: str, default: str | None = None) -> str:
        for k in keys:
            val = raw.get(k)
            if val is not None and str(val).strip() != "":
                return str(val).strip()
        return default.strip() if default else ""

    deity_label = normalize_text(get_field("deity_label", default=defaults.get("deity")))
    lang = get_field("original_lang", "lang", default=defaults.get("lang")).lower()
    raw_text = get_field("original_text", "dialogue_text", "text")
    source_name = get_field("source_name", default=defaults.get("source"))
    source_ref = normalize_text(get_field("source_ref"))
    en_translation = normalize_text(get_field("en_translation"))
    review_note = normalize_text(get_field("review_note", default=defaults.get("note")))

    if not deity_label:
        errors.append("missing deity_label")
    if lang not in LANG_TO_SCRIPT:
        allowed = ", ".join(sorted(LANG_TO_SCRIPT))
        errors.append(f"invalid original_lang '{lang}' (allowed: {allowed})")
    if not raw_text:
        errors.append("missing original_text")
    if not source_name:
        errors.append("missing source_name")
    elif not SOURCE_NAME_RE.match(source_name):
        errors.append(
            f"invalid source_name '{source_name}' (must match ^verified_[a-z0-9_]+$)"
        )
    if not source_ref:
        errors.append("missing source_ref (e.g. 'BG 2.47')")
    if not en_translation:
        errors.append("missing en_translation")

    text = normalize_text(raw_text) if raw_text else ""
    if text:
        if CONTROL_CHAR_RE.search(text):
            errors.append("original_text contains control characters")
        if HTML_TAG_RE.search(text):
            errors.append("original_text contains HTML/XML tags")
        if lang in LANG_TO_SCRIPT:
            script_err = validate_script(text, lang)
            if script_err:
                errors.append(script_err)
        if "·" in text:
            warnings.append(f"row {idx}: contains middot '·' (verify no scrape artifact)")
        if len(text) > WARN_LONG_CHARS:
            warnings.append(f"row {idx}: long verse ({len(text)} chars) may crowd 9:16 video")

    if en_translation and HTML_TAG_RE.search(en_translation):
        errors.append("en_translation contains HTML/XML tags")

    if errors:
        return None, [f"row {idx}: {'; '.join(errors)}"], warnings

    text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    record = {
        "deity_label": deity_label,
        "dialogue_text": text,
        "original_text": text,
        "original_lang": lang,
        "text_hash": text_hash,
        "source_name": source_name,
        "source_ref": source_ref,
        "en_translation": en_translation,
        "review_note": review_note or None,
    }
    return record, [], warnings


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Import verified canonical devotional verses (JSON/CSV) into devotional_dialogues."
    )
    parser.add_argument("input_file", type=Path, help="Path to .json or .csv file")
    parser.add_argument("--source", help="Default source_name if omitted in rows (must start with verified_)")
    parser.add_argument("--deity", help="Default deity_label if omitted in rows")
    parser.add_argument("--lang", help="Default original_lang if omitted in rows")
    parser.add_argument("--note", help="Default review_note (e.g. edition or translator)")
    parser.add_argument(
        "--status",
        choices=("pending", "approved"),
        default="pending",
        help="review_status for newly inserted rows (default: pending)",
    )
    parser.add_argument(
        "--backfill-meta",
        action="store_true",
        help="Fill missing source_ref/en_translation on matching existing text_hash rows without changing review_status",
    )
    parser.add_argument(
        "--skip-invalid",
        action="store_true",
        help="Import valid rows even if some rows fail validation (default: abort on any error)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validate and preview DB insert/duplicate counts without modifying PostgreSQL",
    )
    args = parser.parse_args()

    if not args.input_file.is_file():
        print(f"ERROR: file not found: {args.input_file}", file=sys.stderr)
        return 2

    raw_rows = load_rows(args.input_file)
    if not raw_rows:
        print("No rows found in input file.")
        return 0

    defaults = {
        "source": args.source,
        "deity": args.deity,
        "lang": args.lang,
        "note": args.note,
    }

    valid_records: list[dict] = []
    all_errors: list[str] = []
    all_warnings: list[str] = []
    seen_hashes: set[str] = set()
    in_file_dupes = 0

    for idx, row in enumerate(raw_rows, start=1):
        rec, errs, warns = validate_record(idx, row, defaults)
        all_warnings.extend(warns)
        if errs:
            all_errors.extend(errs)
            continue
        assert rec is not None
        if rec["text_hash"] in seen_hashes:
            in_file_dupes += 1
            all_warnings.append(f"row {idx}: duplicate verse within input file ({rec['source_ref']})")
            continue
        seen_hashes.add(rec["text_hash"])
        valid_records.append(rec)

    for w in all_warnings:
        print(f"WARN: {w}")
    for e in all_errors:
        print(f"ERROR: {e}", file=sys.stderr)

    if all_errors and not args.skip_invalid:
        print(
            f"\nAborted: {len(all_errors)} validation error(s). "
            "Fix the rows or pass --skip-invalid to import only valid rows.",
            file=sys.stderr,
        )
        return 1

    if not valid_records:
        print("\nNothing valid to import.")
        return 1 if all_errors else 0

    hashes = [r["text_hash"] for r in valid_records]

    if args.dry_run:
        with db.get_conn() as conn, conn.cursor() as cur:
            cur.execute(
                "SELECT text_hash FROM devotional_dialogues WHERE text_hash = ANY(%s)",
                (hashes,),
            )
            existing = {r["text_hash"] for r in cur.fetchall()}

        would_insert = sum(1 for r in valid_records if r["text_hash"] not in existing)
        db_dupes = len(valid_records) - would_insert
        print(
            f"\n[DRY RUN] total_rows={len(raw_rows)} valid={len(valid_records)} "
            f"invalid={len(all_errors)} in_file_dupes={in_file_dupes} "
            f"would_insert={would_insert} already_in_db={db_dupes} target_status={args.status}"
        )
        print("Sample validated rows:")
        for r in valid_records[:3]:
            print(f"  - [{r['source_name']} | {r['source_ref']}] {r['deity_label']} ({r['original_lang']})")
            print(f"    ORIG: {r['original_text']}")
            print(f"    EN:   {r['en_translation']}")
        return 0

    inserted = 0
    db_dupes = 0
    backfilled = 0

    with db.get_conn() as conn:
        try:
            with conn.cursor() as cur:
                ensure_schema(cur)
                for r in valid_records:
                    cur.execute(
                        """
                        INSERT INTO devotional_dialogues
                            (deity_label, dialogue_text, original_text, original_lang,
                             text_hash, source_name, source_ref, en_translation,
                             review_note, review_status)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (text_hash) DO NOTHING
                        """,
                        (
                            r["deity_label"],
                            r["dialogue_text"],
                            r["original_text"],
                            r["original_lang"],
                            r["text_hash"],
                            r["source_name"],
                            r["source_ref"],
                            r["en_translation"],
                            r["review_note"],
                            args.status,
                        ),
                    )
                    if cur.rowcount > 0:
                        inserted += 1
                    else:
                        db_dupes += 1
                        if args.backfill_meta:
                            cur.execute(
                                """
                                UPDATE devotional_dialogues
                                SET source_ref = COALESCE(NULLIF(source_ref, ''), %s),
                                    en_translation = COALESCE(NULLIF(en_translation, ''), %s)
                                WHERE text_hash = %s
                                  AND (
                                      source_ref IS NULL OR source_ref = ''
                                      OR en_translation IS NULL OR en_translation = ''
                                  )
                                """,
                                (r["source_ref"], r["en_translation"], r["text_hash"]),
                            )
                            if cur.rowcount > 0:
                                backfilled += 1
            conn.commit()
        except Exception:
            conn.rollback()
            raise

    print(
        f"\nCommitted: total_rows={len(raw_rows)} valid={len(valid_records)} "
        f"invalid={len(all_errors)} in_file_dupes={in_file_dupes} "
        f"inserted={inserted} already_in_db={db_dupes} backfilled={backfilled} "
        f"status={args.status}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
