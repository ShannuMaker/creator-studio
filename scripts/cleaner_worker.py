import os
import sys
import shutil
import time
import traceback
from pathlib import Path

os.environ["OMP_NUM_THREADS"] = "1"
os.environ["MKL_NUM_THREADS"] = "1"

BASE_DIR = Path(__file__).resolve().parent.parent
os.chdir(BASE_DIR)
sys.path.insert(0, str(BASE_DIR))

from faster_whisper import WhisperModel
from app import db, cleaner_pipeline

DATA_DIR = Path("data")
OUTPUT_DIR = DATA_DIR / "outputs"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

CLEANUP_INTERVAL_SEC = 300
OUTPUT_TTL_SEC = 1800


def safe_unlink(path_str: str | None) -> None:
    if not path_str:
        return
    p = Path(path_str)
    if p.exists():
        p.unlink(missing_ok=True)


def run_cleanup() -> None:
    for job in db.get_expired_cleaner_jobs(OUTPUT_TTL_SEC):
        safe_unlink(job["input_path"])
        safe_unlink(job["bgm_path"])
        safe_unlink(job["output_path"])
        db.update_cleaner_job(job["id"], status="expired", stage="Expired (files deleted)")


def main() -> None:
    db.init_db()
    db.migrate_cleaner_jobs()
    db.recover_stale_cleaner_jobs()

    print("Loading persistent faster-whisper small (int8, 1 CPU thread)...")
    model = WhisperModel("small", device="cpu", compute_type="int8", cpu_threads=1, num_workers=1)
    print("Shorts Cleaner Worker ready. Polling PostgreSQL queue...")

    last_cleanup = 0.0
    while True:
        now = time.time()
        if now - last_cleanup > CLEANUP_INTERVAL_SEC:
            run_cleanup()
            last_cleanup = now

        job = db.claim_next_cleaner_job()
        if not job:
            time.sleep(2.0)
            continue

        job_id = job["id"]
        work_dir = DATA_DIR / "work" / job_id
        output_mp4 = OUTPUT_DIR / f"{job_id}.mp4"

        try:
            cleaner_pipeline.process_short(
                model=model,
                job=job,
                work_dir=work_dir,
                output_mp4=output_mp4,
                on_stage=lambda s: db.update_cleaner_job(job_id, stage=s),
            )
            db.update_cleaner_job(
                job_id, status="done", stage="Completed",
                output_path=str(output_mp4), completed=True,
            )
        except Exception as exc:
            traceback.print_exc()
            db.update_cleaner_job(
                job_id, status="failed", stage="Failed",
                error=str(exc)[:300], completed=True,
            )
        finally:
            safe_unlink(job["input_path"])
            safe_unlink(job["bgm_path"])
            shutil.rmtree(work_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
