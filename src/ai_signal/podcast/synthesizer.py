from __future__ import annotations

import argparse
import gc
import hashlib
import html
import json
import logging
import os
import subprocess
import sys
import time
import wave
from pathlib import Path
from typing import Any

import numpy as np

from ai_signal.config import RuntimeConfig
from ai_signal.models import DailyDigest, PodcastChapter, PodcastEpisode, PodcastSegment
from ai_signal.podcast.sound_design import ensure_sonic_branding_cues

logger = logging.getLogger(__name__)

SR = 44100
MASTER_VERSION = "v7_golden_anchor_locked"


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


def _trim_edges(arr: np.ndarray, sr: int = SR, thresh: float = 0.010) -> np.ndarray:
    if arr.size < sr // 10:
        return arr
    idx = np.where(np.abs(arr) > thresh)[0]
    if idx.size == 0:
        return arr
    pad = int(0.028 * sr)
    return arr[max(0, int(idx[0]) - pad) : min(arr.size, int(idx[-1]) + pad)]


def _master_voice_segment(in_wav: Path, out_wav: Path) -> None:
    """Transparent Hi-Fi studio broadcast chain for VoxCPM2 native 48kHz controllable cloning:
    - Single gentle 75Hz HPF preserves warm male baritone chest resonance while clearing rumble
    - Subtle +1.2dB warmth at 165Hz & -1.5dB boxiness cleanup at 360Hz
    - Targeted gentle de-ess ONLY at 6.5kHz (-3.2dB), preserving full studio air above 10kHz
    - Zero destructive afftdn spectral distortion, zero atempo phase-vocoder artifacts, zero 8kHz lowpass!
    """
    af = ",".join(
        [
            "highpass=f=75",
            "equalizer=f=165:t=q:w=1.2:g=1.2",
            "equalizer=f=360:t=q:w=1.4:g=-1.5",
            "equalizer=f=6500:t=q:w=1.4:g=-3.2",
            "loudnorm=I=-16.0:TP=-1.5:LRA=11",
        ]
    )
    subprocess.run(
        ["ffmpeg", "-y", "-loglevel", "error", "-i", str(in_wav), "-af", af, "-ar", str(SR), "-ac", "1", str(out_wav)],
        check=True,
    )


def _segment_fingerprint(
    text: str,
    model_id: str,
    ref_audio: Path,
    *,
    prompt_audio: Path | None = None,
    instruct: str = "",
    cfg_value: float = 2.0,
    timesteps: int = 24,
    seed: int = 42,
    controllable: bool = False,
) -> str:
    h = hashlib.sha1()
    p_name = prompt_audio.name if prompt_audio is not None else "none"
    h.update(
        f"{MASTER_VERSION}|{model_id}|{ref_audio.name}|{p_name}|{controllable}|{cfg_value:.2f}|{timesteps}|{seed}|{instruct}|{text}".encode()
    )
    return h.hexdigest()[:12]


def _build_shownotes_html(
    digest: DailyDigest,
    episode_summary: str,
    chapters: list[PodcastChapter],
    base_url: str,
    listener_question: str = "",
) -> str:
    """Build rich HTML Shownotes with top listener comment hook + exact MM:SS jump timestamps (小宇宙 & Apple)."""
    parts: list[str] = [f"<p>{html.escape(episode_summary)}</p>"]
    if listener_question:
        parts.append(
            f"<p><strong>💬 今日互动：</strong>{html.escape(listener_question)} 欢迎在评论区和我们一起聊聊。</p>"
        )
    if chapters:
        parts.append("<p><strong>本期时间轴（点击空降）</strong></p><ul>")
        for ch in chapters:
            parts.append(f"<li>{html.escape(ch.timestamp)} {html.escape(ch.title)}</li>")
        parts.append("</ul>")
    parts.append("<p><strong>本期延伸阅读与一手信源</strong></p><ul>")
    for e in digest.entries:
        proof = (
            f"（{e.community_signals.proof_summary}）"
            if (e.community_signals and e.community_signals.proof_summary)
            else ""
        )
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
    *,
    listener_question: str = "",
    editorial_audit: dict[str, Any] | None = None,
) -> PodcastEpisode:
    """Synthesize all segments in small isolated low-RAM subprocesses, then master & mix with 104 BPM Morning Coffee cues."""
    p_cfg = config.profile.podcast
    ref_audio = (config.root_dir / p_cfg.ref_audio_path).resolve()
    if not ref_audio.exists():
        raise FileNotFoundError(
            f"Voice reference audio not found at {ref_audio}. "
            "Record a clean 13-15s voice clip and configure podcast.ref_audio_path."
        )

    work_dir = config.state_dir / "cache_tmp" / "podcast" / digest.date
    work_dir.mkdir(parents=True, exist_ok=True)
    sfx_dir = config.root_dir / "assets" / "audio"
    cues = ensure_sonic_branding_cues(sfx_dir)

    # 1. Content-hashed disk checkpointing:
    # Dual-Anchor Lock (ref_audio=real human timbre + prompt_audio=studio acoustic anchor + fixed seed)
    # eliminates segment-to-segment mic/brightness drift while keeping lively studio-clean podcast tone!
    cfg_val = float(p_cfg.tts_cfg_value)
    timesteps = int(p_cfg.tts_inference_timesteps)
    tts_seed = int(p_cfg.tts_seed)
    controllable = bool(p_cfg.tts_use_controllable_cloning)
    prompt_audio = (
        (config.root_dir / p_cfg.prompt_audio_path).resolve()
        if p_cfg.prompt_audio_path
        else ref_audio
    )
    if not prompt_audio.exists():
        prompt_audio = ref_audio
    prompt_text = p_cfg.prompt_text.strip() or p_cfg.ref_text

    pending: list[dict[str, str]] = []
    seg_wav_paths: list[Path] = []
    for idx, seg in enumerate(segments):
        is_upper = seg.segment_id.startswith(("01_", "02_"))
        seg_instruct = (p_cfg.tts_instruct_upper if is_upper else p_cfg.tts_instruct_lower) if controllable else ""
        fp = _segment_fingerprint(
            seg.text,
            p_cfg.tts_model,
            ref_audio,
            prompt_audio=None if controllable else prompt_audio,
            instruct=seg_instruct,
            cfg_value=cfg_val,
            timesteps=timesteps,
            seed=tts_seed,
            controllable=controllable,
        )
        wav_p = work_dir / f"{idx:02d}_{seg.segment_id}_{fp}.wav"
        seg_wav_paths.append(wav_p)
        if not (wav_p.exists() and wav_p.stat().st_size > 16000):
            pending.append({"wav": str(wav_p), "text": seg.text, "id": seg.segment_id, "instruct": seg_instruct})

    # 2. Strictly sequential tiny batches (3 segments/worker) so Metal wired RAM is 100% freed each batch!
    batch_size = max(1, int(p_cfg.batch_segments_per_worker))
    if pending:
        logger.info(
            "Synthesizing %d/%d segments via %s (anchor=%s, controllable=%s, cfg=%.2f, steps=%d, seed=%d) "
            "in isolated batches of %d (nice=15, cache=%dMB)...",
            len(pending),
            len(segments),
            p_cfg.tts_model,
            prompt_audio.name,
            controllable,
            cfg_val,
            timesteps,
            tts_seed,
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
                        "prompt_audio": str(prompt_audio),
                        "prompt_text": prompt_text,
                        "cache_limit_mb": int(p_cfg.mlx_cache_limit_mb),
                        "cfg_value": cfg_val,
                        "inference_timesteps": timesteps,
                        "seed": tts_seed,
                        "use_controllable_cloning": controllable,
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
            if b_start + batch_size < len(pending):
                time.sleep(2.5)

    # 3. Master every voice segment cleanly & mix with 104 BPM Morning Coffee cues + contiguous bed spans
    logger.info("Mastering %d voice segments & mixing 104 BPM Morning Coffee cues...", len(segments))
    c_intro = _load_44k_float(cues["intro"])
    c_bed = _load_44k_float(cues["bed"])
    c_tick = _load_44k_float(cues["tick"]) * 0.44
    c_bridge = _load_44k_float(cues["bridge"]) * 0.48
    c_outro = _load_44k_float(cues["outro"])

    voice_events: list[tuple[float, np.ndarray]] = []
    sfx_events: list[tuple[float, np.ndarray]] = []
    chapters: list[PodcastChapter] = []
    bed_spans: list[list[float]] = []  # [[start_s, end_s], ...]

    def _extend_bed(t_start: float, t_end: float) -> None:
        if t_end <= t_start:
            return
        if bed_spans and t_start - bed_spans[-1][1] <= 0.85:
            bed_spans[-1][1] = max(bed_spans[-1][1], t_end)
        else:
            bed_spans.append([t_start, t_end])

    cursor = 0.0
    for seg, wav_p in zip(segments, seg_wav_paths, strict=True):
        mastered_p = wav_p.with_suffix(".master.wav")
        _master_voice_segment(wav_p, mastered_p)
        v = _trim_edges(_load_44k_float(mastered_p), SR)
        mastered_p.unlink(missing_ok=True)
        cue = seg.cue_before or "none"
        pause = max(0.14, min(0.32, float(seg.pause_after or 0.20)))

        if cue == "intro":
            if seg.chapter_title:
                chapters.append(PodcastChapter(timestamp="00:00", seconds=0, title=seg.chapter_title))
            env = np.ones(len(c_intro), dtype=np.float64) * 0.50
            d0 = int(2.10 * SR)
            d1 = min(len(env), int(2.70 * SR))
            if d1 > d0:
                env[d0:d1] = np.linspace(0.50, 0.12, d1 - d0)
                env[d1:] = 0.12
            sfx_events.append((0.0, c_intro * env))
            cursor = 2.30
            v_start = cursor
            voice_events.append((v_start, v))
            cursor += len(v) / SR + pause
            if seg.bed:
                _extend_bed(len(c_intro) / SR - 0.35, cursor)
        elif cue == "tick":
            if seg.chapter_title:
                chapters.append(
                    PodcastChapter(timestamp=_fmt_mmss(cursor), seconds=int(round(cursor)), title=seg.chapter_title)
                )
            tick_start = cursor
            sfx_events.append((tick_start, c_tick))
            cursor += 0.38
            voice_events.append((cursor, v))
            cursor += len(v) / SR + pause
            if seg.bed:
                _extend_bed(tick_start, cursor)
        elif cue == "bridge":
            cursor += 0.10
            if seg.chapter_title:
                chapters.append(
                    PodcastChapter(timestamp=_fmt_mmss(cursor), seconds=int(round(cursor)), title=seg.chapter_title)
                )
            bridge_start = cursor
            sfx_events.append((bridge_start, c_bridge))
            cursor += 2.15
            v_start = cursor
            voice_events.append((v_start, v))
            cursor += len(v) / SR + pause
            if seg.bed:
                _extend_bed(max(v_start - 0.25, bridge_start + 1.85), cursor)
        elif cue == "outro_under":
            if seg.chapter_title:
                chapters.append(
                    PodcastChapter(timestamp=_fmt_mmss(cursor), seconds=int(round(cursor)), title=seg.chapter_title)
                )
            v_start = cursor
            voice_events.append((v_start, v))
            v_end = v_start + len(v) / SR
            outro_start = max(v_start + 0.8, v_end - 3.60)
            o_env = np.ones(len(c_outro), dtype=np.float64) * 0.50
            s_in = int(0.60 * SR)
            o_env[:s_in] = np.linspace(0.0, 0.14, s_in)
            sw0 = min(len(o_env), int(max(0.6, (v_end - outro_start) - 0.15) * SR))
            sw1 = min(len(o_env), sw0 + int(0.55 * SR))
            o_env[s_in:sw0] = 0.14
            if sw1 > sw0:
                o_env[sw0:sw1] = np.linspace(0.14, 0.50, sw1 - sw0)
            sfx_events.append((outro_start, c_outro * o_env))
            cursor = max(v_end + 0.30, outro_start + len(c_outro) / SR + 0.25)
        else:
            if seg.chapter_title:
                chapters.append(
                    PodcastChapter(timestamp=_fmt_mmss(cursor), seconds=int(round(cursor)), title=seg.chapter_title)
                )
            v_start = cursor
            voice_events.append((v_start, v))
            cursor += len(v) / SR + pause
            if seg.bed:
                _extend_bed(v_start, cursor)

    total_samples = int((cursor + 0.4) * SR)
    canvas = np.zeros(total_samples, dtype=np.float64)

    # Tile seamless voice-pocketed 104 BPM morning groove bed under every bed=True block (intro + late news flash)
    for b_start, b_end in bed_spans:
        i0 = max(0, int(round(b_start * SR)))
        i1 = min(total_samples, int(round((b_end + 0.15) * SR)))
        blen = i1 - i0
        if blen <= int(0.5 * SR):
            continue
        reps = int(np.ceil(blen / len(c_bed))) + 1
        tiled = np.tile(c_bed, reps)[:blen].astype(np.float64) * 0.115
        fi = min(blen // 3, int(0.45 * SR))
        fo = min(blen // 3, int(0.75 * SR))
        if fi > 0:
            tiled[:fi] *= np.linspace(0.0, 1.0, fi)
        if fo > 0:
            tiled[-fo:] *= np.linspace(1.0, 0.0, fo)
        canvas[i0:i1] += tiled

    for t0, arr in sfx_events:
        i0 = int(round(t0 * SR))
        i1 = min(total_samples, i0 + len(arr))
        if i1 > i0 and i0 >= 0:
            canvas[i0:i1] += arr[: i1 - i0]

    for t0, arr in voice_events:
        i0 = int(round(t0 * SR))
        i1 = min(total_samples, i0 + len(arr))
        if i1 > i0 and i0 >= 0:
            canvas[i0:i1] += arr[: i1 - i0]

    out_dir = config.site_dir / "audio" / "episodes"
    out_dir.mkdir(parents=True, exist_ok=True)
    merged_wav = work_dir / f"{digest.date}_mix.wav"
    total_dur = _save_wav(merged_wav, canvas.astype(np.float32), SR)

    tmp_mp3 = work_dir / f"{digest.date}_final.mp3"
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
            str(tmp_mp3),
        ],
        check=True,
    )
    merged_wav.unlink(missing_ok=True)

    # Use content-hashed filename so Cloudflare CDN & podcast apps immediately fetch regenerated episodes
    mp3_bytes = tmp_mp3.read_bytes()
    mp3_tag = hashlib.sha1(mp3_bytes).hexdigest()[:8]
    for old_f in out_dir.glob(f"{digest.date}*.mp3"):
        old_f.unlink(missing_ok=True)
    audio_rel = f"audio/episodes/{digest.date}-{mp3_tag}.mp3"
    out_mp3 = config.site_dir / audio_rel
    out_mp3.write_bytes(mp3_bytes)
    tmp_mp3.unlink(missing_ok=True)

    base_url = (config.site_base_url or config.profile.site.base_url or "").rstrip("/")
    shownotes = _build_shownotes_html(
        digest,
        episode_summary,
        chapters,
        base_url,
        listener_question=listener_question,
    )

    return PodcastEpisode(
        episode_title=episode_title,
        summary=episode_summary,
        audio_rel_path=audio_rel,
        audio_bytes=out_mp3.stat().st_size,
        duration_seconds=int(round(total_dur)),
        tts_model=p_cfg.tts_model,
        listener_question=listener_question,
        editorial_audit=dict(editorial_audit or {}),
        chapters=chapters,
        segments=segments,
        shownotes_html=shownotes,
    )


def _run_worker_job(job_path: Path) -> int:
    """Isolated short-lived worker subprocess: synthesizes <=3 segments at 20 steps, then exits to free 100% Metal RAM."""
    try:
        os.nice(15)
    except OSError:
        pass

    import mlx.core as mx
    from mlx_audio.tts.utils import load_model

    job = json.loads(job_path.read_text(encoding="utf-8"))
    cache_mb = int(job.get("cache_limit_mb") or 256)
    mx.set_cache_limit(cache_mb * 1024 * 1024)

    model_id = str(job["model_id"])
    ref_audio = str(job["ref_audio"])
    prompt_audio = str(job.get("prompt_audio") or ref_audio)
    prompt_text = str(job.get("prompt_text") or job.get("ref_text") or "")
    cfg_value = float(job.get("cfg_value") or 2.0)
    timesteps = int(job.get("inference_timesteps") or 24)
    seed = int(job.get("seed") or 42)
    controllable = bool(job.get("use_controllable_cloning", False))
    items = job["items"]

    t0 = time.perf_counter()
    model = load_model(model_id)
    print(f"    [worker] loaded {model_id} in {time.perf_counter() - t0:.1f}s", flush=True)

    for item in items:
        t_seg = time.perf_counter()
        mx.random.seed(seed)
        if controllable:
            res_list = list(
                model.generate(
                    text=str(item["text"]),
                    ref_audio=ref_audio,
                    instruct=str(item.get("instruct") or ""),
                    cfg_value=cfg_value,
                    inference_timesteps=timesteps,
                    max_tokens=2000,
                )
            )
        else:
            # Dual-Anchor Lock (Mode 4): real user voice as ref_audio + studio-clean anchor as prompt_audio/prompt_text
            # locks exact studio mic tone, distance, brightness & lively podcast cadence across all 19 segments!
            res_list = list(
                model.generate(
                    text=str(item["text"]),
                    ref_audio=ref_audio,
                    prompt_audio=prompt_audio,
                    prompt_text=prompt_text,
                    cfg_value=cfg_value,
                    inference_timesteps=timesteps,
                    max_tokens=2000,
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
