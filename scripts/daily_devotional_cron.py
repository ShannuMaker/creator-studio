import os
import sys
from datetime import date
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
os.chdir(BASE_DIR)
sys.path.insert(0, str(BASE_DIR))

from app import db
from app.devotional_auto import (
    render_devotional_wisdom,
    render_devotional_darshan,
    render_devotional_symbolism,
)

DEVOTIONAL_CYCLE = [
    ("devotional_wisdom", render_devotional_wisdom),
    ("devotional_darshan", render_devotional_darshan),
    ("devotional_symbolism", render_devotional_symbolism),
]


def main():
    db.init_db()
    db.migrate_image_categories()

    # Rotate through the 3 devotional styles by day of year
    idx = date.today().timetuple().tm_yday % len(DEVOTIONAL_CYCLE)
    style_slug, render_fn = DEVOTIONAL_CYCLE[idx]

    items = db.get_unused_devotional_images(style_slug, limit=1)
    if not items:
        print(f"No unused devotional images left for {style_slug}. Run harvest_devotional.py.")
        return

    job_id = db.create_job_with_lang(style_slug, "en")
    try:
        out_path = render_fn(items)
        with db.get_conn() as conn, conn.cursor() as cur:
            cur.execute("SELECT id FROM styles WHERE slug = %s", (style_slug,))
            srow = cur.fetchone()
            if srow:
                for it in items:
                    cur.execute(
                        """
                        INSERT INTO style_image_usage (style_id, image_id, video_path)
                        VALUES (%s, %s, %s)
                        ON CONFLICT DO NOTHING
                        """,
                        (srow["id"], it["id"], out_path),
                    )
            conn.commit()
        db.update_job(job_id, "completed", output_path=out_path)
        print(f"Daily Devotional Short rendered! Job #{job_id} -> {out_path}")
    except Exception as e:
        db.update_job(job_id, "failed", error=str(e))
        raise


if __name__ == "__main__":
    main()
