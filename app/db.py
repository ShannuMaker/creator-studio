import os
import psycopg2
from psycopg2.extras import RealDictCursor

DATABASE_URL = os.getenv(
    "DATABASE_URL",
    "postgresql://kids_user:kids_pass@localhost:5432/kids_studio",
)


def get_conn():
    return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)


def init_db():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS styles (
                id SERIAL PRIMARY KEY,
                slug VARCHAR(50) UNIQUE NOT NULL,
                name VARCHAR(100) NOT NULL,
                description TEXT DEFAULT '',
                min_images INT DEFAULT 3,
                created_at TIMESTAMP DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS images (
                id SERIAL PRIMARY KEY,
                label VARCHAR(100) NOT NULL,
                query VARCHAR(150),
                file_path TEXT UNIQUE NOT NULL,
                source_url TEXT,
                created_at TIMESTAMP DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS style_image_usage (
                id SERIAL PRIMARY KEY,
                style_id INT NOT NULL REFERENCES styles(id) ON DELETE CASCADE,
                image_id INT NOT NULL REFERENCES images(id) ON DELETE CASCADE,
                video_path TEXT,
                used_at TIMESTAMP DEFAULT NOW(),
                UNIQUE(style_id, image_id)
            );

            CREATE TABLE IF NOT EXISTS render_jobs (
                id SERIAL PRIMARY KEY,
                style_slug VARCHAR(50) NOT NULL,
                status VARCHAR(30) NOT NULL DEFAULT 'running',
                output_path TEXT,
                error TEXT,
                created_at TIMESTAMP DEFAULT NOW()
            );
        """)
        conn.commit()


def sync_styles(styles_config):
    """Automatically upsert all registered styles into PostgreSQL."""
    with get_conn() as conn, conn.cursor() as cur:
        for slug, cfg in styles_config.items():
            cur.execute(
                """
                INSERT INTO styles (slug, name, description, min_images)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (slug) DO UPDATE
                SET name = EXCLUDED.name,
                    description = EXCLUDED.description,
                    min_images = EXCLUDED.min_images
                """,
                (slug, cfg["name"], cfg["description"], cfg.get("min_images", 3)),
            )
        conn.commit()


def list_styles():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT s.*,
                   COUNT(u.id) AS used_count
            FROM styles s
            LEFT JOIN style_image_usage u ON u.style_id = s.id
            GROUP BY s.id
            ORDER BY s.id ASC
        """)
        return cur.fetchall()


def get_style(slug):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM styles WHERE slug = %s", (slug,))
        return cur.fetchone()


def insert_image(label, query, file_path, source_url=""):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO images (label, query, file_path, source_url)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (file_path) DO NOTHING
            RETURNING id
            """,
            (label, query, file_path, source_url),
        )
        conn.commit()
        return cur.fetchone()


def get_paginated_images(style_slug, filter_mode="unused", page=1, per_page=10):
    target_cat = "devotional" if str(style_slug).startswith("devotional") else "kids"
    """
    Fetch images for a style with pagination (10 per page).
    filter_mode: 'unused' (default), 'used', or 'all'
    """
    offset = (max(1, page) - 1) * per_page
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT id FROM styles WHERE slug = %s", (style_slug,))
        style = cur.fetchone()
        if not style:
            return [], 0
        style_id = style["id"]

        where_clause = ""
        if filter_mode == "unused":
            where_clause = "WHERE u.id IS NULL"
        elif filter_mode == "used":
            where_clause = "WHERE u.id IS NOT NULL"

        cur.execute(
            f"""
            SELECT COUNT(*) AS total
            FROM (SELECT * FROM images WHERE COALESCE(category, 'kids') = '{target_cat}') i LEFT JOIN style_image_usage u
                ON u.image_id = i.id AND u.style_id = %s
            {where_clause}
            """,
            (style_id,),
        )
        total = cur.fetchone()["total"]

        cur.execute(
            f"""
            SELECT i.id, i.label, i.file_path,
                   (u.id IS NOT NULL) AS is_used,
                   u.used_at,
                   u.video_path
            FROM (SELECT * FROM images WHERE COALESCE(category, 'kids') = '{target_cat}') i LEFT JOIN style_image_usage u
                ON u.image_id = i.id AND u.style_id = %s
            {where_clause}
            ORDER BY i.id ASC
            LIMIT %s OFFSET %s
            """,
            (style_id, per_page, offset),
        )
        return cur.fetchall(), total


def check_already_used(style_slug, image_ids):
    """Return any images from image_ids that were already used in this style (or any devotional style)."""
    if not image_ids:
        return []
    is_dev = (style_slug or "").startswith("devotional")
    with get_conn() as conn, conn.cursor() as cur:
        if is_dev:
            cur.execute(
                """
                SELECT DISTINCT i.id, i.label
                FROM style_image_usage u
                JOIN styles s ON s.id = u.style_id
                JOIN images i ON i.id = u.image_id
                WHERE s.slug LIKE 'devotional%%' AND i.id = ANY(%s)
                """,
                (list(image_ids),),
            )
        else:
            cur.execute(
                """
                SELECT i.id, i.label
                FROM style_image_usage u
                JOIN styles s ON s.id = u.style_id
                JOIN images i ON i.id = u.image_id
                WHERE s.slug = %s AND i.id = ANY(%s)
                """,
                (style_slug, list(image_ids)),
            )
        return cur.fetchall()


def get_images_by_ids(image_ids):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT * FROM images WHERE id = ANY(%s) ORDER BY array_position(%s, id)",
            (list(image_ids), list(image_ids)),
        )
        return cur.fetchall()


def mark_images_used(style_slug, image_ids, video_path):
    is_dev = (style_slug or "").startswith("devotional")
    with get_conn() as conn, conn.cursor() as cur:
        if is_dev:
            cur.execute("SELECT id FROM styles WHERE slug LIKE 'devotional%%'")
            style_ids = [r["id"] for r in cur.fetchall()]
        else:
            cur.execute("SELECT id FROM styles WHERE slug = %s", (style_slug,))
            style_ids = [cur.fetchone()["id"]]
        for sid in style_ids:
            for img_id in image_ids:
                cur.execute(
                    """
                    INSERT INTO style_image_usage (style_id, image_id, video_path)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (style_id, image_id) DO NOTHING
                    """,
                    (sid, img_id, video_path),
                )
        conn.commit()


def create_job(style_slug):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO render_jobs (style_slug, status) VALUES (%s, 'running') RETURNING id",
            (style_slug,),
        )
        conn.commit()
        return cur.fetchone()["id"]


def update_job(job_id, status, output_path=None, error=None):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE render_jobs SET status=%s, output_path=%s, error=%s WHERE id=%s",
            (status, output_path, error, job_id),
        )
        conn.commit()


def get_job(job_id):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM render_jobs WHERE id = %s", (job_id,))
        return cur.fetchone()


def list_recent_jobs(limit=10):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM render_jobs ORDER BY id DESC LIMIT %s", (limit,))
        return cur.fetchall()


def migrate_daily_and_youtube():
    """Add image hash deduplication and YouTube upload columns safely."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            ALTER TABLE images ADD COLUMN IF NOT EXISTS image_hash VARCHAR(64);
            CREATE UNIQUE INDEX IF NOT EXISTS idx_images_hash ON images(image_hash) WHERE image_hash IS NOT NULL;
            CREATE UNIQUE INDEX IF NOT EXISTS idx_images_source_url ON images(source_url) WHERE source_url IS NOT NULL AND source_url <> '' AND source_url <> 'cached';

            ALTER TABLE render_jobs ADD COLUMN IF NOT EXISTS youtube_video_id VARCHAR(32);
            ALTER TABLE render_jobs ADD COLUMN IF NOT EXISTS youtube_url TEXT;
            ALTER TABLE render_jobs ADD COLUMN IF NOT EXISTS youtube_status VARCHAR(30) DEFAULT 'not_uploaded';
        """)
        conn.commit()


def is_duplicate_image(source_url, image_hash):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM images WHERE source_url = %s OR image_hash = %s LIMIT 1",
            (source_url, image_hash),
        )
        return cur.fetchone() is not None


def insert_unique_image(label, query, file_path, source_url, image_hash):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO images (label, query, file_path, source_url, image_hash)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT DO NOTHING
            RETURNING id
            """,
            (label, query, file_path, source_url, image_hash),
        )
        conn.commit()
        return cur.fetchone()


def get_unused_images_for_style(style_slug, limit=3):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT i.*
            FROM images i
            JOIN styles s ON s.slug = %s
            LEFT JOIN style_image_usage u
                ON u.image_id = i.id AND u.style_id = s.id
            WHERE u.id IS NULL
              AND COALESCE(i.category, 'kids') = 'kids'
            ORDER BY RANDOM()
            LIMIT %s
            """,
            (style_slug, limit),
        )
        return cur.fetchall()


def mark_job_uploaded(job_id, video_id, status="uploaded"):
    url = f"https://youtube.com/shorts/{video_id}" if video_id else None
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            UPDATE render_jobs
            SET youtube_video_id = %s, youtube_url = %s, youtube_status = %s
            WHERE id = %s
            """,
            (video_id, url, status, job_id),
        )
        conn.commit()


def get_labels_for_video(video_path):
    if not video_path:
        return []
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT i.label
            FROM style_image_usage u
            JOIN images i ON i.id = u.image_id
            WHERE u.video_path = %s
            ORDER BY u.id ASC
            """,
            (video_path,),
        )
        return [row["label"] for row in cur.fetchall()]


def migrate_style_cycle():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS daily_style_cycle (
                id SERIAL PRIMARY KEY,
                cycle_num INT NOT NULL,
                style_slug VARCHAR(50) NOT NULL,
                job_id INT REFERENCES render_jobs(id) ON DELETE SET NULL,
                created_at TIMESTAMP DEFAULT NOW(),
                UNIQUE(cycle_num, style_slug)
            );
        """)
        conn.commit()


def get_next_cycle_style(all_style_slugs):
    """Return (cycle_num, next_unused_style_slug) for the current rotation cycle."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT COALESCE(MAX(cycle_num), 1) AS c FROM daily_style_cycle")
        cycle_num = cur.fetchone()["c"]

        cur.execute(
            "SELECT style_slug FROM daily_style_cycle WHERE cycle_num = %s",
            (cycle_num,),
        )
        used_in_cycle = {r["style_slug"] for r in cur.fetchall()}

        remaining = [s for s in all_style_slugs if s not in used_in_cycle]
        if not remaining:
            cycle_num += 1
            remaining = list(all_style_slugs)

        return cycle_num, remaining[0]


def record_cycle_style(cycle_num, style_slug, job_id):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO daily_style_cycle (cycle_num, style_slug, job_id)
            VALUES (%s, %s, %s)
            ON CONFLICT (cycle_num, style_slug) DO NOTHING
            """,
            (cycle_num, style_slug, job_id),
        )
        conn.commit()


def migrate_languages():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("ALTER TABLE render_jobs ADD COLUMN IF NOT EXISTS lang VARCHAR(10) DEFAULT 'en';")
        conn.commit()


def create_job_with_lang(style_slug, lang="en"):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "INSERT INTO render_jobs (style_slug, lang, status) VALUES (%s, %s, 'running') RETURNING id",
            (style_slug, lang),
        )
        conn.commit()
        return cur.fetchone()["id"]


def set_job_source_images(job_id: int, image_ids: list[int]):
    if not image_ids:
        return
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE render_jobs SET source_image_ids = %s WHERE id = %s",
            (list(image_ids), job_id),
        )
        conn.commit()


def get_image_ids_for_video(video_path):
    if not video_path:
        return []
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "SELECT image_id FROM style_image_usage WHERE video_path = %s ORDER BY id ASC",
            (video_path,),
        )
        rows = [r["image_id"] for r in cur.fetchall()]
        if rows:
            return rows
        cur.execute(
            """
            SELECT source_image_ids
            FROM render_jobs
            WHERE output_path = %s
              AND source_image_ids IS NOT NULL
            ORDER BY id DESC
            LIMIT 1
            """,
            (video_path,),
        )
        r = cur.fetchone()
        return list(r["source_image_ids"]) if (r and r.get("source_image_ids")) else []


def migrate_cleaner_jobs():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS cleaner_jobs (
                id VARCHAR(36) PRIMARY KEY,
                status VARCHAR(20) NOT NULL DEFAULT 'queued',
                stage TEXT NOT NULL DEFAULT 'Waiting in queue',
                input_path TEXT NOT NULL,
                bgm_path TEXT,
                output_path TEXT,
                crop_mode VARCHAR(16) NOT NULL DEFAULT 'crop',
                caption_style VARCHAR(16) NOT NULL DEFAULT 'bold',
                language VARCHAR(16),
                error TEXT,
                youtube_video_id VARCHAR(32),
                youtube_url TEXT,
                created_at DOUBLE PRECISION NOT NULL,
                completed_at DOUBLE PRECISION
            );
            CREATE INDEX IF NOT EXISTS idx_cleaner_status_created ON cleaner_jobs(status, created_at);
        """)
        conn.commit()


def recover_stale_cleaner_jobs():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            "UPDATE cleaner_jobs SET status='queued', stage='Re-queued after restart' WHERE status='processing'"
        )
        conn.commit()


def enqueue_cleaner_job(job_id, input_path, bgm_path, crop_mode, caption_style, language):
    import time as _time
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO cleaner_jobs (id, status, stage, input_path, bgm_path, crop_mode, caption_style, language, created_at)
            VALUES (%s, 'queued', 'Waiting in queue', %s, %s, %s, %s, %s, %s)
            """,
            (job_id, input_path, bgm_path, crop_mode, caption_style, language or None, _time.time()),
        )
        conn.commit()


def claim_next_cleaner_job():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            UPDATE cleaner_jobs
            SET status = 'processing', stage = 'Starting pipeline...'
            WHERE id = (
                SELECT id FROM cleaner_jobs
                WHERE status = 'queued'
                ORDER BY created_at ASC
                FOR UPDATE SKIP LOCKED
                LIMIT 1
            )
            RETURNING *;
        """)
        row = cur.fetchone()
        conn.commit()
        return dict(row) if row else None


def update_cleaner_job(job_id, status=None, stage=None, output_path=None, error=None, completed=False, yt_id=None):
    import time as _time
    fields, params = [], []
    if status is not None:
        fields.append("status=%s"); params.append(status)
    if stage is not None:
        fields.append("stage=%s"); params.append(stage)
    if output_path is not None:
        fields.append("output_path=%s"); params.append(output_path)
    if error is not None:
        fields.append("error=%s"); params.append(error)
    if yt_id is not None:
        fields.append("youtube_video_id=%s"); params.append(yt_id)
        fields.append("youtube_url=%s"); params.append(f"https://youtube.com/shorts/{yt_id}")
    if completed:
        fields.append("completed_at=%s"); params.append(_time.time())
    if not fields:
        return
    params.append(job_id)
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(f"UPDATE cleaner_jobs SET {', '.join(fields)} WHERE id=%s", params)
        conn.commit()


def get_cleaner_job_with_position(job_id):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM cleaner_jobs WHERE id=%s", (job_id,))
        row = cur.fetchone()
        if not row:
            return None
        data = dict(row)
        if data["status"] == "queued":
            cur.execute(
                """
                SELECT COUNT(*) AS cnt FROM cleaner_jobs
                WHERE status='processing' OR (status='queued' AND created_at < %s)
                """,
                (data["created_at"],),
            )
            data["queue_position"] = cur.fetchone()["cnt"] + 1
        else:
            data["queue_position"] = 0
        return data


def list_recent_cleaner_jobs(limit=10):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT * FROM cleaner_jobs ORDER BY created_at DESC LIMIT %s", (limit,))
        return [dict(r) for r in cur.fetchall()]


def get_expired_cleaner_jobs(ttl_seconds=1800):
    import time as _time
    cutoff = _time.time() - ttl_seconds
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, input_path, bgm_path, output_path FROM cleaner_jobs
            WHERE status IN ('done', 'failed') AND completed_at IS NOT NULL AND completed_at < %s
            """,
            (cutoff,),
        )
        return [dict(r) for r in cur.fetchall()]


def delete_job_and_release_images(job_id):
    """Delete a render job and release its images back to Unused in PostgreSQL."""
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("SELECT output_path FROM render_jobs WHERE id = %s", (job_id,))
        row = cur.fetchone()
        if not row:
            return None, 0

        output_path = row["output_path"]
        released = 0
        if output_path:
            cur.execute(
                "DELETE FROM style_image_usage WHERE video_path = %s",
                (output_path,),
            )
            released = cur.rowcount

        cur.execute("DELETE FROM render_jobs WHERE id = %s", (job_id,))
        conn.commit()
        return output_path, released


def migrate_image_categories():
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("ALTER TABLE images ADD COLUMN IF NOT EXISTS category VARCHAR(32) DEFAULT 'kids';")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_images_category ON images(category);")
        conn.commit()


def insert_devotional_image(label, file_path, file_hash, source_url):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute("""
            SELECT column_name FROM information_schema.columns
            WHERE table_name = 'images'
        """)
        cols = {r["column_name"] for r in cur.fetchall()}

        hash_col = next((c for c in ("sha256_hash", "file_hash", "image_hash", "sha256", "hash") if c in cols), None)

        # Deduplicate safely without requiring a UNIQUE constraint on hash_col
        if hash_col:
            cur.execute(
                f"SELECT id FROM images WHERE {hash_col} = %s OR file_path = %s LIMIT 1",
                (file_hash, file_path),
            )
        else:
            cur.execute("SELECT id FROM images WHERE file_path = %s LIMIT 1", (file_path,))

        if cur.fetchone():
            return None

        insert_cols = ["label", "file_path"]
        insert_vals = [label, file_path]

        if hash_col:
            insert_cols.append(hash_col)
            insert_vals.append(file_hash)
        if "source_url" in cols:
            insert_cols.append("source_url")
            insert_vals.append(source_url)
        if "category" in cols:
            insert_cols.append("category")
            insert_vals.append("devotional")

        placeholders = ", ".join(["%s"] * len(insert_cols))
        col_list = ", ".join(insert_cols)

        cur.execute(
            f"INSERT INTO images ({col_list}) VALUES ({placeholders}) ON CONFLICT DO NOTHING RETURNING id",
            tuple(insert_vals),
        )
        row = cur.fetchone()
        conn.commit()
        return row["id"] if row else None


def get_unused_devotional_images(style_slug: str, limit: int = 3):
    with get_conn() as conn, conn.cursor() as cur:
        cur.execute(
            """
            SELECT i.id, i.label, i.file_path
            FROM images i
            WHERE i.category = 'devotional'
              AND NOT EXISTS (
                  SELECT 1 FROM style_image_usage u
                  JOIN styles s ON s.id = u.style_id
                  WHERE u.image_id = i.id AND s.slug = %s
              )
            ORDER BY i.id ASC
            LIMIT %s
            """,
            (style_slug, limit),
        )
        return [dict(r) for r in cur.fetchall()]
