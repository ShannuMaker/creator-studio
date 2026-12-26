#!/usr/bin/env python3
"""Interactive CLI reviewer for pending curated_/verified_ devotional dialogues."""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import db

ALLOWED_SOURCE_REGEX = "^(curated|verified)_"


def prompt_choice() -> str:
    while True:
        try:
            choice = input("    [a]pprove / [r]eject / [s]kip / [q]uit > ").strip().lower()
        except (EOFError, KeyboardInterrupt):
            print()
            return "q"
        if choice in ("a", "r", "s", "q"):
            return choice
        print("    Please enter a, r, s, or q.")


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Review pending devotional dialogues from curated_ and verified_ sources only."
    )
    parser.add_argument(
        "--source",
        help="Optional exact source_name filter (e.g. verified_bhagavad_gita)",
    )
    args = parser.parse_args()

    if args.source and not (args.source.startswith("curated_") or args.source.startswith("verified_")):
        print(
            f"ERROR: '{args.source}' is not allowed. Only curated_* and verified_* sources can be reviewed here.",
            file=sys.stderr,
        )
        return 2

    with db.get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT COUNT(*) AS cnt
            FROM devotional_dialogues
            WHERE review_status = 'pending'
              AND COALESCE(source_name, '') !~ %s;
            """,
            (ALLOWED_SOURCE_REGEX,),
        )
        hidden_count = cur.fetchone()["cnt"]

        params: list[object] = [ALLOWED_SOURCE_REGEX]
        extra_filter = ""
        if args.source:
            extra_filter = "AND source_name = %s"
            params.append(args.source)

        cur.execute(
            f"""
            SELECT id, deity_label, original_lang, source_name, source_ref,
                   COALESCE(original_text, dialogue_text) AS line_text,
                   en_translation, review_note
            FROM devotional_dialogues
            WHERE review_status = 'pending'
              AND source_name ~ %s
              {extra_filter}
            ORDER BY source_name ASC, source_ref ASC NULLS LAST, id ASC;
            """,
            tuple(params),
        )
        rows = cur.fetchall()

        if hidden_count:
            print(f"({hidden_count} non-canonical pending row(s) hidden)\n")

        if not rows:
            print("No pending curated_/verified_ devotional dialogues.")
            return 0

        print(f"{len(rows)} pending canonical dialogue(s).\n")
        approved = rejected = skipped = 0

        for r in rows:
            source_ref = (r.get("source_ref") or "").strip()
            en_text = (r.get("en_translation") or "").strip()
            note = (r.get("review_note") or "").strip()

            print(f"[{r['id']}] {r['deity_label']} ({r['original_lang']} | {r['source_name']})")
            print(f"    REF:  {source_ref or '(missing)'}")
            print(f"    ORIG: {r['line_text']}")
            print(f"    EN:   {en_text or '(missing)'}")
            if note:
                print(f"    Note: {note}")

            choice = prompt_choice()
            if choice == "q":
                break
            if choice == "a":
                if not source_ref or not en_text:
                    try:
                        confirm = input("    Missing REF/EN - type YES to approve anyway: ").strip()
                    except (EOFError, KeyboardInterrupt):
                        print()
                        break
                    if confirm != "YES":
                        skipped += 1
                        print("    -> skipped (not approved without REF/EN)\n")
                        continue

                cur.execute(
                    """
                    UPDATE devotional_dialogues
                    SET review_status = 'approved'
                    WHERE id = %s
                      AND review_status = 'pending'
                      AND source_name ~ %s;
                    """,
                    (r["id"], ALLOWED_SOURCE_REGEX),
                )
                conn.commit()
                if cur.rowcount == 1:
                    approved += 1
                    print("    -> approved\n")
                else:
                    print("    -> skipped (row changed or ineligible)\n")
            elif choice == "r":
                cur.execute(
                    """
                    UPDATE devotional_dialogues
                    SET review_status = 'rejected'
                    WHERE id = %s
                      AND review_status = 'pending'
                      AND source_name ~ %s;
                    """,
                    (r["id"], ALLOWED_SOURCE_REGEX),
                )
                conn.commit()
                if cur.rowcount == 1:
                    rejected += 1
                    print("    -> rejected (hash kept to prevent re-import)\n")
                else:
                    print("    -> skipped (row changed or ineligible)\n")
            else:
                skipped += 1
                print("    -> skipped\n")

        print(f"Summary: approved={approved}, rejected={rejected}, skipped={skipped}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
