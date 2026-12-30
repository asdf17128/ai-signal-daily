from __future__ import annotations

import argparse
import gc
import html
import json
import logging
import os
import subprocess
import sys
import time
import wave
from pathlib import Path

import numpy as np

from ai_signal.config import RuntimeConfig
from ai_signal.models import DailyDigest, PodcastChapter, PodcastEpisode, PodcastSegment
from ai_signal.podcast.sound_design import ensure_sonic_branding_cues

logger = logging.getLogger(__name__)

SR = 44100


def _fmt_mmss(seconds: float) -> str:
    sec = max(0, int(round(seconds)))
    m, s = divmod(sec, 60)
    return f"{m:02d}:{s:02d}"


def _save_wav(path: Path, audio: np.ndarray, sample_rate: int) -> float:
    path.parent.mkdir(parents=True, exist_ok=True)
    arr = np.asarray(audio, dtype=np.float32).squeeze()
    if arr.ndim > 1:
        arr = arr.mean(axis=0)
    peak = float(np.max(np.abs(arr))) if arr.size else 0.0
    if peak > 0.98:
        arr = arr * (0.95 / peak)
    pcm16 = np.clip(arr * 32767.0, -32768, 32767).astype(np.int16)
    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm16.tobytes())
    return float(len(pcm16)) / float(sample_rate)


def _load_44k_float(path: Path) -> np.ndarray:
    tmp = path.with_suffix(".tmp44k.wav")
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(path), "-ar", str(SR), "-ac", "1", str(tmp)],
        check=True,
    )
    with wave.open(str(tmp), "rb") as wf:
        raw = wf.readframes(wf.getnframes())
    tmp.unlink(missing_ok=True)
    return np.frombuffer(raw, dtype=np.int16).astype(np.float32) / 32768.0


def _trim_edges(arr: np.ndarray, sr: int = SR, thresh: float = 0.008) -> np.ndarray:
    if arr.size < sr // 10:
        return arr
    idx = np.where(np.abs(arr) > thresh)[0]
    if idx.size == 0:
        return arr
    pad = int(0.045 * sr)
    return arr[max(0, int(idx[0]) - pad) : min(arr.size, int(idx[-1]) + pad)]


def _master_voice_segment(in_wav: Path, out_wav: Path) -> None:
    """SM7B warm baritone broadcast EQ tuned specifically for VoxCPM2 (tames 6.4kHz sibilance to ~-22 dB)."""
    af = ",".join(
        [
            "highpass=f=72",
            "equalizer=f=150:t=q:w=1.2:g=1.2",     # near-field baritone chest warmth
            "equalizer=f=360:t=q:w=1.5:g=-2.0",    # clear boxy mid-lows
            "equalizer=f=3100:t=q:w=1.0:g=-3.0",   # remove nasal AI harshness
            "equalizer=f=6400:t=q:w=1.2:g=-6.5",   # silky VoxCPM2 de-essing (matches 硅谷101)
            "highshelf=f=8500:g=-2.2",             # warm dark SM7B top rolloff
            "acompressor=threshold=-20dB:ratio=2.2:attack=15:release=140:makeup=1.5",
            "loudnorm=I=-16.5:TP=-1.5:LRA=9",
        ]
    )
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(in_wav), "-af", af, "-ar", str(SR), "-ac", "1", str(out_wav)],
        check=True,
    )


def _build_shownotes_html(
    digest: DailyDigest,
    episode_summary: str,
    chapters: list[PodcastChapter],
    base_url: str,
) -> str:
    """Build rich HTML Shownotes with exact MM:SS jump timestamps (auto-parsed by 小宇宙 & Apple Podcasts)."""
    parts: list[str] = [f"<p>{html.escape(episode_summary)}</p>"]
    if chapters:
        parts.append("<p><strong>本期时间轴（点击空降）</strong></p><ul>")
        for ch in chapters:
            parts.append(f"<li>{html.escape(ch.timestamp)} {html.escape(ch.title)}</li>")
        parts.append("</ul>")
    parts.append("<p><strong>本期参考论文、视频与一手信源</strong></p><ul>")
    for e in digest.entries:
        proof = f"（{e.community_signals.proof_summary}）" if (e.community_signals and e.community_signals.proof_summary) else ""
        parts.append(
            f'<li>[{html.escape(e.track_label)}] '
            f'<a href="{html.escape(e.url)}">{html.escape(e.zh_title)}</a>{html.escape(proof)}</li>'
        )
    parts.append("</ul>")
    if base_url:
        parts.append(
            f'<p>完整图文精读讲义、对比矩阵与自测题：<a href="{html.escape(base_url)}">{html.escape(base_url)}</a></p>'
        )
    return "\n".join(parts)


def synthesize_and_master_episode(
    digest: DailyDigest,
    episode_title: str,
    episode_summary: str,
    segments: list[PodcastSegment],
    config: RuntimeConfig,
) -> PodcastEpisode:
    """Synthesize all segments in small isolated low-RAM subprocesses, then master & mix to MP3."""
    p_cfg = config.profile.podcast
    ref_audio = (config.root_dir / p_cfg.ref_audio_path).resolve()
    if not ref_audio.exists():
        raise FileNotFoundError(
            f"Voice reference audio not found at {ref_audio}. "
            "Record a clean 15s voice clip and place it at voice_ref/host_ref_44k.wav."
        )

    work_dir = config.state_dir / "cache_tmp" / "podcast" / digest.date
    work_dir.mkdir(parents=True, exist_ok=True)
    sfx_dir = config.root_dir / "assets" / "audio"
    cues = ensure_sonic_branding_cues(sfx_dir)

    # 1. Identify which segments still need synthesis (100% disk-checkpointed & resumable!)
    pending: list[dict[str, str]] = []
    seg_wav_paths: list[Path] = []
    for idx, seg in enumerate(segments):
        wav_p = work_dir / f"{idx:02d}_{seg.segment_id}.wav"
        seg_wav_paths.append(wav_p)
        if not (wav_p.exists() and wav_p.stat().st_size > 16000):
            pending.append({"wav": str(wav_p), "text": seg.text, "id": seg.segment_id})

    # 2. Run strictly sequential tiny batches (3 segments/worker) so Metal wired RAM is 100% freed each batch!
    batch_size = max(1, int(p_cfg.batch_segments_per_worker))
    if pending:
        logger.info(
            "Synthesizing %d/%d segments via %s in isolated batches of %d (nice=15, cache=%dMB)...",
            len(pending),
            len(segments),
            p_cfg.tts_model,
            batch_size,
            p_cfg.mlx_cache_limit_mb,
        )
        for b_start in range(0, len(pending), batch_size):
            batch = pending[b_start : b_start + batch_size]
            job_file = work_dir / f"_batch_{b_start:02d}.json"
            job_file.write_text(
                json.dumps(
                    {
                        "model_id": p_cfg.tts_model,
                        "ref_audio": str(ref_audio),
                        "ref_text": p_cfg.ref_text,
                        "cache_limit_mb": int(p_cfg.mlx_cache_limit_mb),
                        "items": batch,
                    },
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            logger.info(
                "  Batch %d/%d (%s)...",
                b_start // batch_size + 1,
                (len(pending) + batch_size - 1) // batch_size,
                ", ".join(x["id"] for x in batch),
            )
            cmd = [
                "nice",
                "-n",
                "15",
                sys.executable,
                "-m",
                "ai_signal.podcast.synthesizer",
                "--worker-job",
                str(job_file),
            ]
            proc = subprocess.run(cmd, cwd=config.root_dir, check=False)
            job_file.unlink(missing_ok=True)
            if proc.returncode != 0:
                raise RuntimeError(f"TTS worker batch failed (exit={proc.returncode})")
            # Short cooldown so macOS Metal & UI stay completely smooth
            if b_start + batch_size < len(pending):
                time.sleep(2.5)

    # 3. Master every voice segment cleanly & mix with D Major 9 cues + record exact MM:SS chapter markers
    logger.info("Mastering %d voice segments & mixing D-Major-9 transitions...", len(segments))
    c_intro = _load_44k_float(cues["intro"]) * 0.40
    c_tick = _load_44k_float(cues["tick"]) * 0.34
    c_bridge = _load_44k_float(cues["bridge"]) * 0.38
    c_outro = _load_44k_float(cues["outro"]) * 0.42

    voice_events: list[tuple[float, np.ndarray]] = []
    sfx_events: list[tuple[float, np.ndarray]] = []
    chapters: list[PodcastChapter] = []

    cursor = 0.0
    for seg, wav_p in zip(segments, seg_wav_paths, strict=True):
        mastered_p = wav_p.with_suffix(".master.wav")
        _master_voice_segment(wav_p, mastered_p)
        v = _trim_edges(_load_44k_float(mastered_p), SR)
        mastered_p.unlink(missing_ok=True)
        cue = seg.cue_before or "none"

        if cue == "intro":
            if seg.chapter_title:
                chapters.append(PodcastChapter(timestamp="00:00", seconds=0, title=seg.chapter_title))
            sfx_events.append((0.0, c_intro))
            cursor = 1.75
            voice_events.append((cursor, v))
            cursor += len(v) / SR + seg.pause_after
        elif cue == "tick":
            if seg.chapter_title:
                chapters.append(
                    PodcastChapter(timestamp=_fmt_mmss(cursor), seconds=int(round(cursor)), title=seg.chapter_title)
                )
            sfx_events.append((cursor, c_tick))
            cursor += 0.56
            voice_events.append((cursor, v))
            cursor += len(v) / SR + seg.pause_after
        elif cue == "bridge":
            cursor += 0.20
            if seg.chapter_title:
                chapters.append(
                    PodcastChapter(timestamp=_fmt_mmss(cursor), seconds=int(round(cursor)), title=seg.chapter_title)
                )
            sfx_events.append((cursor, c_bridge))
            cursor += 1.85
            voice_events.append((cursor, v))
            cursor += len(v) / SR + seg.pause_after
        elif cue == "outro_under":
            if seg.chapter_title:
                chapters.append(
                    PodcastChapter(timestamp=_fmt_mmss(cursor), seconds=int(round(cursor)), title=seg.chapter_title)
                )
            v_start = cursor
            voice_events.append((v_start, v))
            v_end = v_start + len(v) / SR
            outro_start = max(v_start + 1.0, v_end - 2.6)
            sfx_events.append((outro_start, c_outro))
            cursor = max(v_end + 0.5, outro_start + len(c_outro) / SR + 0.3)
        else:
            if seg.chapter_title:
                chapters.append(
                    PodcastChapter(timestamp=_fmt_mmss(cursor), seconds=int(round(cursor)), title=seg.chapter_title)
                )
            voice_events.append((cursor, v))
            cursor += len(v) / SR + seg.pause_after

    total_samples = int((cursor + 0.5) * SR)
    canvas = np.zeros(total_samples, dtype=np.float64)
    for t0, arr in sfx_events:
        i0 = int(t0 * SR)
        i1 = min(total_samples, i0 + len(arr))
        if i1 > i0:
            canvas[i0:i1] += arr[: i1 - i0]
    for t0, arr in voice_events:
        i0 = int(t0 * SR)
        i1 = min(total_samples, i0 + len(arr))
        if i1 > i0:
            canvas[i0:i1] += arr[: i1 - i0]

    audio_rel = f"audio/episodes/{digest.date}.mp3"
    out_mp3 = config.site_dir / audio_rel
    out_mp3.parent.mkdir(parents=True, exist_ok=True)
    merged_wav = work_dir / f"{digest.date}_mix.wav"
    total_dur = _save_wav(merged_wav, canvas.astype(np.float32), SR)

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-loglevel",
            "error",
            "-i",
            str(merged_wav),
            "-af",
            "alimiter=limit=-1.2dB:attack=5:release=50",
            "-ar",
            str(SR),
            "-ac",
            "1",
            "-b:a",
            "128k",
            "-metadata",
            f"title={episode_title}",
            "-metadata",
            f"artist={p_cfg.author}",
            "-metadata",
            f"album={p_cfg.title}",
            str(out_mp3),
        ],
        check=True,
    )
    merged_wav.unlink(missing_ok=True)

    base_url = (config.site_base_url or config.profile.site.base_url or "").rstrip("/")
    shownotes = _build_shownotes_html(digest, episode_summary, chapters, base_url)

    return PodcastEpisode(
        episode_title=episode_title,
        summary=episode_summary,
        audio_rel_path=audio_rel,
        audio_bytes=out_mp3.stat().st_size,
        duration_seconds=int(round(total_dur)),
        tts_model=p_cfg.tts_model,
        chapters=chapters,
        segments=segments,
        shownotes_html=shownotes,
    )


def _run_worker_job(job_path: Path) -> int:
    """Isolated short-lived worker subprocess: synthesizes <=3 segments, then exits to free 100% Metal RAM."""
    try:
        os.nice(10)
    except OSError:
        pass

    import mlx.core as mx
    from mlx_audio.tts.utils import load_model

    job = json.loads(job_path.read_text(encoding="utf-8"))
    cache_mb = int(job.get("cache_limit_mb") or 256)
    mx.set_cache_limit(cache_mb * 1024 * 1024)

    model_id = str(job["model_id"])
    ref_audio = str(job["ref_audio"])
    ref_text = str(job["ref_text"])
    items = job["items"]

    t0 = time.perf_counter()
    model = load_model(model_id)
    print(f"    [worker] loaded {model_id} in {time.perf_counter() - t0:.1f}s", flush=True)

    for item in items:
        t_seg = time.perf_counter()
        res_list = list(
            model.generate(
                text=str(item["text"]),
                ref_audio=ref_audio,
                prompt_audio=ref_audio,
                prompt_text=ref_text,
                cfg_value=2.0,
                inference_timesteps=12,
                max_tokens=2200,
            )
        )
        audio = np.concatenate([np.asarray(r.audio, dtype=np.float32) for r in res_list])
        sr = int(res_list[0].sample_rate)
        dur = _save_wav(Path(item["wav"]), audio, sr)
        mx.clear_cache()
        print(
            f"    [worker] {item['id']} -> {dur:.1f}s audio in {time.perf_counter() - t_seg:.1f}s",
            flush=True,
        )

    del model
    gc.collect()
    mx.clear_cache()
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--worker-job", type=Path, required=True)
    args = parser.parse_args()
    return _run_worker_job(args.worker_job)


if __name__ == "__main__":
    raise SystemExit(main())
