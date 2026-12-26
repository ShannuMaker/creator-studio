import json
import re
import subprocess
from pathlib import Path
from typing import Callable, Optional

import pysubs2
from faster_whisper import WhisperModel

MAX_DURATION_SEC = 60.5
SILENCE_NOISE_DB = "-35dB"
SILENCE_MIN_DUR = 0.45
PAD_SEC = 0.12


def run_cmd(cmd: list[str], timeout: int = 420) -> subprocess.CompletedProcess:
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(f"Command failed: {' '.join(cmd[:6])}\n{proc.stderr[-600:]}")
    return proc


def probe_media(video_path: Path) -> tuple[float, bool]:
    proc = run_cmd(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "format=duration:stream=codec_type",
            "-of", "json", str(video_path),
        ],
        timeout=30,
    )
    info = json.loads(proc.stdout)
    duration = float(info.get("format", {}).get("duration", 0.0))
    streams = info.get("streams", [])
    has_video = any(s.get("codec_type") == "video" for s in streams)
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    if not has_video:
        raise ValueError("Uploaded file contains no valid video stream.")
    if not has_audio:
        raise ValueError("Video must include a voice/audio track.")
    if duration <= 0.5 or duration > MAX_DURATION_SEC:
        raise ValueError(f"Video duration must be between 1s and 60s (got {duration:.1f}s).")
    return duration, has_audio


def detect_speech_segments(wav_path: Path, total_duration: float) -> list[tuple[float, float]]:
    proc = subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-i", str(wav_path),
            "-af", f"silencedetect=noise={SILENCE_NOISE_DB}:d={SILENCE_MIN_DUR}",
            "-f", "null", "-",
        ],
        capture_output=True, text=True, timeout=60,
    )
    silences: list[tuple[float, float]] = []
    cur_start: Optional[float] = None
    for line in proc.stderr.splitlines():
        m_start = re.search(r"silence_start:\s*([0-9.]+)", line)
        m_end = re.search(r"silence_end:\s*([0-9.]+)", line)
        if m_start:
            cur_start = float(m_start.group(1))
        elif m_end and cur_start is not None:
            silences.append((cur_start, float(m_end.group(1))))
            cur_start = None
    if cur_start is not None:
        silences.append((cur_start, total_duration))

    if not silences:
        return [(0.0, total_duration)]

    speech: list[tuple[float, float]] = []
    cursor = 0.0
    for s_start, s_end in silences:
        if s_start - cursor > 0.15:
            speech.append((max(0.0, cursor - PAD_SEC), min(total_duration, s_start + PAD_SEC)))
        cursor = s_end
    if total_duration - cursor > 0.15:
        speech.append((max(0.0, cursor - PAD_SEC), total_duration))

    if not speech:
        return [(0.0, total_duration)]

    merged: list[tuple[float, float]] = [speech[0]]
    for start, end in speech[1:]:
        prev_s, prev_e = merged[-1]
        if start <= prev_e + 0.05:
            merged[-1] = (prev_s, max(prev_e, end))
        else:
            merged.append((start, end))

    if len(merged) > 35:
        return [(0.0, total_duration)]
    return merged


def build_master_audio(
    input_video: Path,
    bgm_path: Optional[Path],
    segments: list[tuple[float, float]],
    out_wav: Path,
) -> None:
    cmd = ["ffmpeg", "-y", "-hide_banner", "-i", str(input_video)]
    if bgm_path and bgm_path.exists():
        cmd += ["-stream_loop", "-1", "-i", str(bgm_path)]

    filters, a_labels = [], []
    for i, (s, e) in enumerate(segments):
        filters.append(f"[0:a]atrim=start={s:.3f}:end={e:.3f},asetpts=PTS-STARTPTS[a{i}]")
        a_labels.append(f"[a{i}]")

    if len(a_labels) > 1:
        filters.append(f"{''.join(a_labels)}concat=n={len(a_labels)}:v=0:a=1[acut]")
    else:
        filters.append("[a0]anull[acut]")

    filters.append("[acut]highpass=f=80,loudnorm=I=-14:TP=-1.5:LRA=11[v_norm]")

    if bgm_path and bgm_path.exists():
        filters.append("[v_norm]asplit=2[v_main][v_sc]")
        filters.append("[1:a]volume=0.18[bgm_low]")
        filters.append("[bgm_low][v_sc]sidechaincompress=threshold=0.03:ratio=6:attack=20:release=300[bgm_duck]")
        filters.append("[v_main][bgm_duck]amix=inputs=2:duration=first:dropout_transition=2:normalize=0[a_out]")
        final_map = "[a_out]"
    else:
        final_map = "[v_norm]"

    cmd += [
        "-filter_complex", ";".join(filters),
        "-map", final_map,
        "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
        "-threads", "1", str(out_wav),
    ]
    run_cmd(cmd, timeout=180)


def generate_ass_subtitles(
    model: WhisperModel,
    audio_wav: Path,
    ass_path: Path,
    caption_style: str = "bold",
    language: Optional[str] = None,
) -> None:
    import numpy as np
    pcm = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(audio_wav), "-ar", "16000", "-ac", "1", "-f", "f32le", "-"],
        capture_output=True, check=True, timeout=60,
    ).stdout
    audio_np = np.frombuffer(pcm, dtype=np.float32)

    segments_iter, _ = model.transcribe(
        audio_np,
        language=language,
        beam_size=3,
        word_timestamps=True,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
        condition_on_previous_text=False,
    )

    words = []
    for seg in segments_iter:
        if seg.words:
            for w in seg.words:
                token = w.word.strip()
                if token:
                    words.append((w.start, w.end, token))

    subs = pysubs2.SSAFile()
    subs.info["PlayResX"] = "1080"
    subs.info["PlayResY"] = "1920"
    subs.info["WrapStyle"] = "2"

    if caption_style == "box":
        style = pysubs2.SSAStyle(
            fontname="DejaVu Sans", fontsize=62, bold=True,
            primarycolor=pysubs2.Color(255, 255, 255, 0),
            outlinecolor=pysubs2.Color(0, 0, 0, 110),
            backcolor=pysubs2.Color(0, 0, 0, 110),
            borderstyle=3, outline=14, shadow=0,
            alignment=pysubs2.Alignment.BOTTOM_CENTER,
            marginl=80, marginr=180, marginv=480,
        )
    else:
        style = pysubs2.SSAStyle(
            fontname="DejaVu Sans", fontsize=68, bold=True,
            primarycolor=pysubs2.Color(255, 230, 0, 0),
            outlinecolor=pysubs2.Color(0, 0, 0, 0),
            backcolor=pysubs2.Color(0, 0, 0, 140),
            borderstyle=1, outline=5, shadow=3,
            alignment=pysubs2.Alignment.BOTTOM_CENTER,
            marginl=80, marginr=180, marginv=480,
        )
    subs.styles["Default"] = style

    chunk: list[tuple[float, float, str]] = []
    def flush_chunk() -> None:
        if not chunk:
            return
        start_ms = int(chunk[0][0] * 1000)
        end_ms = max(start_ms + 250, int(chunk[-1][1] * 1000))
        text = " ".join(w[2] for w in chunk).upper()
        subs.events.append(pysubs2.SSAEvent(start=start_ms, end=end_ms, text=text, style="Default"))
        chunk.clear()

    for w in words:
        if chunk and (len(chunk) >= 3 or (w[0] - chunk[-1][1]) > 0.6 or len(" ".join(x[2] for x in chunk)) > 20):
            flush_chunk()
        chunk.append(w)
    flush_chunk()
    subs.save(str(ass_path))


def render_final_short(
    input_video: Path,
    master_wav: Path,
    ass_path: Path,
    segments: list[tuple[float, float]],
    crop_mode: str,
    output_mp4: Path,
) -> None:
    filters, v_labels = [], []
    for i, (s, e) in enumerate(segments):
        filters.append(f"[0:v]trim=start={s:.3f}:end={e:.3f},setpts=PTS-STARTPTS[v{i}]")
        v_labels.append(f"[v{i}]")

    if len(v_labels) > 1:
        filters.append(f"{''.join(v_labels)}concat=n={len(v_labels)}:v=1:a=0[vcut]")
    else:
        filters.append("[v0]null[vcut]")

    if crop_mode == "blur":
        filters.append(
            "[vcut]split=2[bg][fg];"
            "[bg]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920,boxblur=20:5[bg_b];"
            "[fg]scale=1080:-2:force_original_aspect_ratio=decrease[fg_s];"
            "[bg_b][fg_s]overlay=(W-w)/2:(H-h)/2[v916]"
        )
    else:
        filters.append("[vcut]scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920[v916]")

    escaped_ass = str(ass_path).replace("\\", "/").replace(":", "\\:")
    filters.append(f"[v916]fps=30,ass='{escaped_ass}'[vout]")

    cmd = [
        "ffmpeg", "-y", "-hide_banner",
        "-i", str(input_video),
        "-i", str(master_wav),
        "-filter_complex", ";".join(filters),
        "-map", "[vout]", "-map", "1:a",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "22",
        "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest", "-threads", "1",
        str(output_mp4),
    ]
    run_cmd(cmd, timeout=360)


def process_short(
    model: WhisperModel,
    job: dict,
    work_dir: Path,
    output_mp4: Path,
    on_stage: Callable[[str], None],
) -> None:
    input_video = Path(job["input_path"])
    bgm_path = Path(job["bgm_path"]) if job.get("bgm_path") else None
    work_dir.mkdir(parents=True, exist_ok=True)

    raw_wav = work_dir / "raw_16k.wav"
    master_wav = work_dir / "master.wav"
    ass_path = work_dir / "subs.ass"

    on_stage("1/5 Checking video & detecting silence")
    duration, _ = probe_media(input_video)
    run_cmd(
        ["ffmpeg", "-y", "-hide_banner", "-i", str(input_video), "-vn", "-ac", "1", "-ar", "16000", "-threads", "1", str(raw_wav)],
        timeout=60,
    )
    segments = detect_speech_segments(raw_wav, duration)

    on_stage("2/5 Trimming dead air & mastering audio (-14 LUFS)")
    build_master_audio(input_video, bgm_path, segments, master_wav)

    on_stage("3/5 Generating offline captions (Whisper small-int8)")
    generate_ass_subtitles(
        model, master_wav, ass_path,
        caption_style=job["caption_style"],
        language=job.get("language"),
    )

    on_stage("4/5 Rendering 9:16 YouTube Short with burned captions")
    render_final_short(input_video, master_wav, ass_path, segments, job["crop_mode"], output_mp4)

    on_stage("5/5 Ready to download")
