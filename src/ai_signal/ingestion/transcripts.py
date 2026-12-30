from __future__ import annotations

import gc
import hashlib
import html
import json
import logging
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import xml.etree.ElementTree as ET
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from bs4 import BeautifulSoup

from ai_signal.ingestion.http_client import HttpClient
from ai_signal.models import ChapterMarker, MediaFormat, MediaItem, TranscriptBundle

logger = logging.getLogger(__name__)

# Serialize local GPU/CPU ASR transcription and release Metal memory immediately after each call
_ASR_LOCK = threading.Lock()
DEFAULT_MLX_AUDIO_MODEL = "mlx-community/cohere-transcribe-2.0-8bit"
DEFAULT_MLX_WHISPER_MODEL = "mlx-community/whisper-large-v3-turbo"
DEFAULT_WHISPER_CLI_MODEL = "turbo"
AI_RD_HOTWORDS = [
    "CUDA",
    "Triton",
    "PTX",
    "Lean 4",
    "KV Cache",
    "RLVR",
    "vLLM",
    "SGLang",
    "FlashAttention",
    "Megakernel",
    "Claude Code",
    "Agent Harness",
    "Software Factory",
    "poteto",
    "NCCL",
    "torch.compile",
]


def build_ytdlp_cookie_args(cookies_from_browser: str = "", cookies_file: str = "") -> list[str]:
    if cookies_file and Path(cookies_file).expanduser().exists():
        return ["--cookies", str(Path(cookies_file).expanduser())]
    if cookies_from_browser:
        return ["--cookies-from-browser", cookies_from_browser]
    return []

CHAPTER_LINE_RE = re.compile(
    r"(?:^|\s)[\(\[]?(?P<ts>(?:\d{1,2}:)?\d{1,2}:\d{2})[\)\]]?\s*[-–—:|]?\s*(?P<title>[^\n]{4,110})"
)
VTT_TS_RE = re.compile(
    r"^(?P<start>(?:\d{1,2}:)?\d{2}:\d{2})[.,]\d{3}\s*-->\s*(?:\d{1,2}:)?\d{2}:\d{2}"
)
SRT_INDEX_RE = re.compile(r"^\d+$")
EPISODE_PREFIX_RE = re.compile(r"^(?:#\d+|ep\.?\s*\d+|episode\s*\d+)\s*[-–—:|]?\s*", re.IGNORECASE)


def format_seconds(seconds: int) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def timestamp_to_seconds(ts: str) -> int:
    cleaned = ts.strip()
    if cleaned.endswith("s") and ":" not in cleaned:
        try:
            return max(0, int(float(cleaned[:-1])))
        except ValueError:
            return 0
    cleaned = cleaned.split(".")[0].split(",")[0]
    try:
        parts = [int(p) for p in cleaned.split(":")]
    except ValueError:
        return 0
    if len(parts) == 3:
        return parts[0] * 3600 + parts[1] * 60 + parts[2]
    if len(parts) == 2:
        return parts[0] * 60 + parts[1]
    return 0


def parse_chapters_from_text(text: str, max_chapters: int = 12) -> list[ChapterMarker]:
    """Extract timestamped chapter markers from YouTube descriptions or podcast show notes."""
    if not text:
        return []
    chapters: list[ChapterMarker] = []
    seen_seconds: set[int] = set()
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        match = CHAPTER_LINE_RE.search(line)
        if not match:
            continue
        ts = match.group("ts")
        title = match.group("title").strip(" -–—:|•")
        if len(title) < 4 or title.lower().startswith("http"):
            continue
        secs = timestamp_to_seconds(ts)
        if secs in seen_seconds:
            continue
        seen_seconds.add(secs)
        chapters.append(ChapterMarker(timestamp=format_seconds(secs), seconds=secs, title=title))
        if len(chapters) >= max_chapters:
            break
    return chapters


def render_timestamped_transcript(segments: list[tuple[int, str]], *, bucket_seconds: int = 120) -> str:
    """Render full transcript with periodic [MM:SS] anchors so Stage 3 receives complete text."""
    rendered_lines: list[str] = []
    last_bucket = -1
    for sec, text in segments:
        cleaned = re.sub(r"\s+", " ", text).strip()
        if not cleaned:
            continue
        bucket = sec // bucket_seconds
        if bucket != last_bucket:
            rendered_lines.append(f"[{format_seconds(sec)}] {cleaned}")
            last_bucket = bucket
        else:
            rendered_lines.append(cleaned)
    return " ".join(rendered_lines)


def sample_long_transcript(
    segments: list[tuple[int, str]],
    *,
    max_chars: int = 14000,
) -> tuple[str, bool]:
    """Stratified timeline sampling so 2-3 hour talks preserve opening, middle technical core, and conclusion."""
    if not segments:
        return "", False

    rendered_lines: list[str] = []
    last_bucket = -1
    for sec, text in segments:
        cleaned = re.sub(r"\s+", " ", text).strip()
        if not cleaned:
            continue
        bucket = sec // 120  # Stamp every ~2 minutes for LLM chapter grounding
        if bucket != last_bucket:
            rendered_lines.append(f"[{format_seconds(sec)}] {cleaned}")
            last_bucket = bucket
        else:
            rendered_lines.append(cleaned)

    full_text = " ".join(rendered_lines)
    if len(full_text) <= max_chars:
        return full_text, False

    # Stratified sampling across 7 slices covering the full duration
    # Slice weights: head (15%), 5 evenly spaced core slices (14% each = 70%), tail (15%)
    n = len(rendered_lines)
    slice_positions = [0.0, 0.16, 0.32, 0.48, 0.64, 0.80, 0.90]
    slice_budget = max_chars // len(slice_positions)

    chunks: list[str] = []
    for idx, frac in enumerate(slice_positions):
        start_i = min(n - 1, int(n * frac))
        buf: list[str] = []
        used = 0
        for line in rendered_lines[start_i:]:
            if used + len(line) + 1 > slice_budget:
                break
            buf.append(line)
            used += len(line) + 1
        if buf:
            header = f"\n--- 片段 {idx + 1}/{len(slice_positions)} (约 {int(frac * 100)}% 处) ---\n"
            chunks.append(header + " ".join(buf))

    return "\n".join(chunks).strip(), True


def sample_study_text(full_text: str, *, max_chars: int = 48000) -> tuple[str, bool]:
    """High-coverage text preparation for Stage 3 Study Dossier (verbatim up to max_chars, else 12 dense slices)."""
    cleaned = re.sub(r"[ \t]+", " ", full_text).strip()
    if len(cleaned) <= max_chars:
        return cleaned, False
    n = len(cleaned)
    slice_positions = [i / 12.0 for i in range(12)]
    budget = max_chars // len(slice_positions)
    parts: list[str] = []
    for idx, frac in enumerate(slice_positions):
        start = int(n * frac)
        snippet = cleaned[start : start + budget].strip()
        parts.append(f"\n--- 全文深读片段 {idx + 1}/12 (约 {int(frac * 100)}% 处) ---\n{snippet}")
    return "\n".join(parts).strip(), True


def sample_plain_text(text: str, *, max_chars: int = 14000) -> tuple[str, bool]:
    """Stratified sampling for untimestamped transcripts."""
    cleaned = re.sub(r"[ \t]+", " ", text).strip()
    if len(cleaned) <= max_chars:
        return cleaned, False
    n = len(cleaned)
    slice_positions = [0.0, 0.18, 0.36, 0.54, 0.72, 0.88]
    budget = max_chars // len(slice_positions)
    parts: list[str] = []
    for idx, frac in enumerate(slice_positions):
        start = int(n * frac)
        snippet = cleaned[start : start + budget].strip()
        parts.append(f"\n--- 片段 {idx + 1}/{len(slice_positions)} ---\n{snippet}")
    return "\n".join(parts).strip(), True


def fetch_transcript_bundle(
    item: MediaItem,
    http: HttpClient,
    *,
    allow_yt_mirror: bool = True,
    cookies_from_browser: str = "",
    cookies_file: str = "",
    audio_asr_backend: str = "none",
    audio_asr_model: str = "",
    audio_asr_max_minutes: int = 150,
    audio_asr_chunk_minutes: int = 5,
    asr_cache_dir: Path | None = None,
) -> TranscriptBundle:
    """Fetch the richest available text signal for a video or podcast episode."""
    chapters = parse_chapters_from_text(item.description)
    has_yt_auth = bool(build_ytdlp_cookie_args(cookies_from_browser, cookies_file))

    def _fetch_yt_any(vid: str, source_api: str, source_ytdlp: str) -> TranscriptBundle | None:
        # When local authenticated YouTube cookies are configured, prefer yt-dlp directly (non-anonymous)
        if has_yt_auth:
            return _fetch_youtube_ytdlp_subs(
                vid,
                item.language,
                chapters,
                source_label=source_ytdlp,
                cookies_from_browser=cookies_from_browser,
                cookies_file=cookies_file,
            ) or _fetch_youtube_captions(vid, item.language, chapters, source_label=source_api)
        return _fetch_youtube_captions(
            vid, item.language, chapters, source_label=source_api
        ) or _fetch_youtube_ytdlp_subs(
            vid,
            item.language,
            chapters,
            source_label=source_ytdlp,
            cookies_from_browser=cookies_from_browser,
            cookies_file=cookies_file,
        )

    # 1. YouTube captions (primary signal for videos)
    if item.media_format == MediaFormat.VIDEO and item.youtube_video_id:
        yt_bundle = _fetch_yt_any(item.youtube_video_id, "youtube_captions", "yt_dlp_subs")
        if yt_bundle is not None:
            return yt_bundle

    # 2. Explicit Podcasting 2.0 transcript URL or transcript page (JSON / VTT / SRT / TTML / HTML)
    if item.transcript_url:
        pod_bundle = _fetch_remote_transcript(item.transcript_url, http, item.language, chapters)
        if pod_bundle is not None:
            return pod_bundle

    # 3. Podcast YouTube caption bridge (first try embedded YouTube link in show notes, then targeted search)
    if item.media_format == MediaFormat.PODCAST:
        embedded_vid = str(item.external_signals.get("youtube_video_id") or "").strip()
        if embedded_vid:
            yt_bundle = _fetch_yt_any(
                embedded_vid, "podcast_youtube_captions", "podcast_youtube_captions"
            )
            if yt_bundle is not None:
                return yt_bundle

        desc_words = len(item.description.split())
        if allow_yt_mirror and desc_words < 1200:
            mirror_vid = _find_podcast_youtube_mirror(
                item,
                cookies_from_browser=cookies_from_browser,
                cookies_file=cookies_file,
            )
            if mirror_vid:
                yt_bundle = _fetch_yt_any(
                    mirror_vid,
                    "podcast_youtube_mirror_captions",
                    "podcast_youtube_mirror_captions",
                )
                if yt_bundle is not None:
                    return yt_bundle

        # 4. Local Apple Silicon MLX ASR fallback (isolated low-RAM subprocess, 5-min chunks)
        if (
            audio_asr_backend
            and audio_asr_backend != "none"
            and item.audio_url
            and desc_words < 1200
        ):
            asr_bundle = _transcribe_podcast_audio(
                item,
                http,
                chapters,
                backend=audio_asr_backend,
                model=audio_asr_model,
                max_minutes=audio_asr_max_minutes,
                chunk_minutes=audio_asr_chunk_minutes,
                cache_dir=asr_cache_dir,
            )
            if asr_bundle is not None:
                return asr_bundle

    # 4b. If a cross-platform merged VIDEO item failed YouTube captions but carries its Podcast audio_url
    if (
        item.media_format == MediaFormat.VIDEO
        and audio_asr_backend
        and audio_asr_backend != "none"
        and item.audio_url
        and len(item.description.split()) < 1200
    ):
        asr_bundle = _transcribe_podcast_audio(
            item,
            http,
            chapters,
            backend=audio_asr_backend,
            model=audio_asr_model,
            max_minutes=audio_asr_max_minutes,
            chunk_minutes=audio_asr_chunk_minutes,
            cache_dir=asr_cache_dir,
        )
        if asr_bundle is not None:
            return asr_bundle

    # 5. Fallback: show notes / description (some Substack/AXRP feeds embed full transcripts in description!)
    desc_text = item.description.strip()
    if desc_text:
        sampled_text, was_sampled = sample_plain_text(desc_text, max_chars=14000)
        word_count = len(desc_text.split())
        source_kind = "podcast_embedded_transcript" if word_count > 1200 else "show_notes"
        return TranscriptBundle(
            text=sampled_text,
            source=source_kind,
            language=item.language,
            word_count=word_count,
            sampled=was_sampled,
            chapters=chapters,
        )

    return TranscriptBundle(text="", source="none", language=item.language, word_count=0, chapters=chapters)


def _fetch_youtube_captions(
    video_id: str,
    preferred_lang: str,
    chapters: list[ChapterMarker],
    *,
    source_label: str = "youtube_captions",
) -> TranscriptBundle | None:
    try:
        from youtube_transcript_api import YouTubeTranscriptApi
    except ImportError:
        return None

    langs = ["zh-Hans", "zh-CN", "zh", "en"] if preferred_lang == "zh" else ["en", "en-US", "en-GB", "zh-Hans", "zh"]
    raw_snippets: list[tuple[int, str]] = []
    detected_lang = preferred_lang

    try:
        api = YouTubeTranscriptApi()
        if hasattr(api, "fetch"):
            # youtube-transcript-api >= 1.0
            fetched = api.fetch(video_id, languages=langs)
            detected_lang = getattr(fetched, "language_code", preferred_lang) or preferred_lang
            for entry in fetched:
                start = int(getattr(entry, "start", 0))
                txt = str(getattr(entry, "text", ""))
                raw_snippets.append((start, txt))
        elif hasattr(YouTubeTranscriptApi, "get_transcript"):
            # youtube-transcript-api 0.6.x fallback
            fetched_list = YouTubeTranscriptApi.get_transcript(video_id, languages=langs)
            for entry in fetched_list:
                raw_snippets.append((int(entry.get("start", 0)), str(entry.get("text", ""))))
    except Exception as exc:
        logger.debug("YouTube captions unavailable for %s: %s", video_id, exc)
        return None

    if not raw_snippets:
        return None

    total_words = sum(len(t.split()) for _, t in raw_snippets)
    full_text = render_timestamped_transcript(raw_snippets)
    sampled_text, was_sampled = sample_long_transcript(raw_snippets, max_chars=14000)
    return TranscriptBundle(
        text=sampled_text,
        full_text=full_text,
        source=source_label,
        language=detected_lang,
        word_count=total_words,
        sampled=was_sampled,
        chapters=chapters,
    )


def _fetch_youtube_ytdlp_subs(
    video_id: str,
    preferred_lang: str,
    chapters: list[ChapterMarker],
    *,
    source_label: str = "yt_dlp_subs",
    cookies_from_browser: str = "",
    cookies_file: str = "",
) -> TranscriptBundle | None:
    """Fallback YouTube subtitle fetcher via yt-dlp VTT auto/manual subtitles."""
    lang_spec = (
        "zh-Hans,zh-CN,zh,zh-orig,en,en-orig"
        if preferred_lang == "zh"
        else "en,en-US,en-GB,en-orig,zh-Hans,zh"
    )
    url = f"https://www.youtube.com/watch?v={video_id}"
    with tempfile.TemporaryDirectory(prefix="aisig_subs_") as tmpdir:
        out_tmpl = str(Path(tmpdir) / "%(id)s.%(ext)s")
        cmd = [
            "yt-dlp",
            "--skip-download",
            "--ignore-no-formats-error",
            "--write-subs",
            "--write-auto-subs",
            "--sub-format",
            "vtt",
            "--sub-langs",
            lang_spec,
            "--no-warnings",
            "--quiet",
            "-o",
            out_tmpl,
        ]
        # Copy cookies_file into tmpdir so yt-dlp never overwrites or corrupts the user's source cookies file
        cookie_args: list[str] = []
        if cookies_file and Path(cookies_file).expanduser().exists():
            tmp_cookie = Path(tmpdir) / "cookies.txt"
            shutil.copy2(Path(cookies_file).expanduser(), tmp_cookie)
            cookie_args = ["--cookies", str(tmp_cookie)]
        elif cookies_from_browser:
            cookie_args = ["--cookies-from-browser", cookies_from_browser]
        cmd.extend(cookie_args)
        cmd.append(url)
        try:
            subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
        except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
            logger.debug("yt-dlp subtitle fetch failed for %s: %s", video_id, exc)
            return None

        vtt_files = sorted(Path(tmpdir).glob("*.vtt"))
        if not vtt_files:
            return None

        # Prefer manual clean tracks (e.g. .en.vtt) over auto-generated rolling tracks (.en-orig.vtt)
        def _vtt_rank(vf: Path) -> int:
            name_low = vf.name.lower()
            if preferred_lang == "zh":
                if any(tag in name_low for tag in (".zh-hans.", ".zh-cn.", ".zh.")):
                    return 4
                if ".zh-orig." in name_low:
                    return 3
                if ".en." in name_low:
                    return 2
                return 1
            if any(tag in name_low for tag in (".en.", ".en-us.", ".en-gb.")):
                return 4
            if ".en-orig." in name_low:
                return 3
            return 1

        chosen = max(vtt_files, key=_vtt_rank)

        raw_vtt = chosen.read_text(encoding="utf-8", errors="ignore")
        segs = parse_vtt_srt_segments(raw_vtt)
        if not segs:
            return None

        total_words = sum(len(t.split()) for _, t in segs)
        full_text = render_timestamped_transcript(segs)
        sampled_text, was_sampled = sample_long_transcript(segs, max_chars=14000)
        return TranscriptBundle(
            text=sampled_text,
            full_text=full_text,
            source=source_label,
            language=preferred_lang,
            word_count=total_words,
            sampled=was_sampled,
            chapters=chapters,
        )


def _normalize_match_title(title: str) -> str:
    s = EPISODE_PREFIX_RE.sub("", title.strip())
    s = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", s.lower()).strip()
    return re.sub(r"\s+", " ", s)


def _titles_match_podcast_mirror(podcast_title: str, yt_title: str) -> bool:
    p_norm = _normalize_match_title(podcast_title)
    y_norm = _normalize_match_title(yt_title)
    if not p_norm or not y_norm:
        return False
    if p_norm in y_norm or y_norm in p_norm:
        return len(min(p_norm, y_norm, key=len)) >= 12
    if SequenceMatcher(None, p_norm, y_norm).ratio() >= 0.62:
        return True
    p_tokens = {tok for tok in p_norm.split() if len(tok) >= 4}
    y_tokens = {tok for tok in y_norm.split() if len(tok) >= 4}
    if len(p_tokens) >= 3 and y_tokens:
        overlap = len(p_tokens & y_tokens) / min(len(p_tokens), len(y_tokens))
        if overlap >= 0.6 and len(p_tokens & y_tokens) >= 3:
            return True
    return False


def _find_podcast_youtube_mirror(
    item: MediaItem,
    *,
    cookies_from_browser: str = "",
    cookies_file: str = "",
) -> str | None:
    """Best-effort lookup of an official YouTube full-episode mirror for a podcast."""
    clean_title = EPISODE_PREFIX_RE.sub("", item.title).strip()[:90]
    query = f"{item.source_name} {clean_title}".strip()
    # Flat-playlist mirror search works anonymously; keep cookies untouched for actual subtitle download
    cmd = [
        "yt-dlp",
        "--flat-playlist",
        "--dump-json",
        "--no-warnings",
        "--quiet",
        f"ytsearch3:{query}",
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=20, check=False)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return None
    if proc.returncode != 0 or not proc.stdout.strip():
        return None

    for line in proc.stdout.splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        vid = str(row.get("id") or "").strip()
        yt_title = str(row.get("title") or "").strip()
        yt_dur = row.get("duration")
        if not vid or not yt_title:
            continue
        if isinstance(yt_dur, (int, float)):
            if yt_dur < 600:
                continue
            if item.duration_seconds and item.duration_seconds >= 900:
                ratio = float(yt_dur) / float(item.duration_seconds)
                if ratio < 0.45 or ratio > 2.2:
                    continue
        if _titles_match_podcast_mirror(item.title, yt_title):
            logger.debug("Matched YouTube mirror %s for podcast %r", vid, item.title)
            return vid
    return None


def _fetch_remote_transcript(
    url: str,
    http: HttpClient,
    language: str,
    chapters: list[ChapterMarker],
) -> TranscriptBundle | None:
    try:
        resp = http.get(url)
    except Exception as exc:
        logger.debug("Remote transcript fetch failed for %s: %s", url, exc)
        return None

    ctype = (resp.headers.get("content-type") or "").lower()
    raw = resp.text.strip()
    if not raw:
        return None

    # 1. JSON transcript (Podcasting 2.0 application/json)
    if "json" in ctype or url.lower().endswith(".json"):
        try:
            data = json.loads(raw)
            segs = _parse_json_transcript(data)
            if segs:
                full_text = render_timestamped_transcript(segs)
                sampled_text, was_sampled = sample_long_transcript(segs, max_chars=14000)
                words = sum(len(t.split()) for _, t in segs)
                return TranscriptBundle(
                    text=sampled_text,
                    full_text=full_text,
                    source="podcast_transcript",
                    language=language,
                    word_count=words,
                    sampled=was_sampled,
                    chapters=chapters,
                )
        except Exception:
            pass

    # 2. TTML XML transcript (Apple Podcasts / Podcasting 2.0 application/ttml+xml)
    if "ttml" in ctype or url.lower().endswith(".ttml") or "<tt " in raw[:400].lower():
        segs = parse_ttml_segments(raw)
        if segs:
            full_text = render_timestamped_transcript(segs)
            sampled_text, was_sampled = sample_long_transcript(segs, max_chars=14000)
            words = sum(len(t.split()) for _, t in segs)
            return TranscriptBundle(
                text=sampled_text,
                full_text=full_text,
                source="podcast_transcript",
                language=language,
                word_count=words,
                sampled=was_sampled,
                chapters=chapters,
            )

    # 3. VTT / SRT subtitle files (preserving timestamps!)
    if any(ext in url.lower() for ext in (".vtt", ".srt")) or raw.startswith("WEBVTT") or "text/vtt" in ctype or "subrip" in ctype:
        segs = parse_vtt_srt_segments(raw)
        if segs:
            full_text = render_timestamped_transcript(segs)
            sampled_text, was_sampled = sample_long_transcript(segs, max_chars=14000)
            words = sum(len(t.split()) for _, t in segs)
            return TranscriptBundle(
                text=sampled_text,
                full_text=full_text,
                source="podcast_transcript",
                language=language,
                word_count=words,
                sampled=was_sampled,
                chapters=chapters,
            )

    # 4. HTML transcript page (e.g., axrp.net, dwarkesh.com, lexfridman.com, 80000hours.org)
    if "html" in ctype or "<html" in raw[:500].lower():
        soup = BeautifulSoup(raw, "html.parser")
        for tag in soup(["script", "style", "nav", "header", "footer"]):
            tag.decompose()
        main = soup.find("article") or soup.find("main") or soup.body
        text = main.get_text(separator="\n") if main else soup.get_text(separator="\n")
        lines = [ln.strip() for ln in text.splitlines() if len(ln.strip()) > 2]
        plain = "\n".join(lines)
        if len(plain) > 400:
            sampled_text, was_sampled = sample_plain_text(plain, max_chars=14000)
            return TranscriptBundle(
                text=sampled_text,
                full_text=plain,
                source="podcast_transcript_page",
                language=language,
                word_count=len(plain.split()),
                sampled=was_sampled,
                chapters=chapters or parse_chapters_from_text(plain),
            )

    # 5. Plain text
    if len(raw) > 200:
        sampled_text, was_sampled = sample_plain_text(raw, max_chars=14000)
        return TranscriptBundle(
            text=sampled_text,
            full_text=raw,
            source="podcast_transcript",
            language=language,
            word_count=len(raw.split()),
            sampled=was_sampled,
            chapters=chapters,
        )
    return None


def _parse_json_transcript(data: Any) -> list[tuple[int, str]]:
    segs: list[tuple[int, str]] = []
    rows = data.get("segments") if isinstance(data, dict) else data
    if not isinstance(rows, list):
        return segs
    for row in rows:
        if not isinstance(row, dict):
            continue
        start = int(float(row.get("startTime", row.get("start", 0))))
        body = str(row.get("body", row.get("text", ""))).strip()
        speaker = str(row.get("speaker", "")).strip()
        if body:
            segs.append((start, f"{speaker}: {body}" if speaker else body))
    return segs


def parse_vtt_srt_segments(raw: str) -> list[tuple[int, str]]:
    """Parse VTT/SRT subtitles into timestamped segments while deduplicating rolling YouTube captions."""
    segs: list[tuple[int, str]] = []
    current_sec = 0
    last_clean = ""
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.upper().startswith(("WEBVTT", "KIND:", "LANGUAGE:", "NOTE")):
            continue
        ts_match = VTT_TS_RE.match(s)
        if ts_match:
            current_sec = timestamp_to_seconds(ts_match.group("start"))
            continue
        if SRT_INDEX_RE.match(s):
            continue
        s = re.sub(r"<[^>]+>", "", s)
        s = html.unescape(s)
        s = re.sub(r"\s+", " ", s).strip()
        if not s or s == last_clean:
            continue
        # Handle rolling auto-captions where new line repeats previous line as prefix
        if last_clean and s.startswith(last_clean):
            remainder = s[len(last_clean) :].strip()
            last_clean = s
            if remainder:
                segs.append((current_sec, remainder))
            continue
        last_clean = s
        segs.append((current_sec, s))
    return segs


def parse_ttml_segments(raw: str) -> list[tuple[int, str]]:
    """Parse Podcasting 2.0 / Apple TTML XML transcripts into timestamped segments."""
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return []
    segs: list[tuple[int, str]] = []
    for elem in root.iter():
        if elem.tag.endswith("}p") or elem.tag == "p":
            begin = elem.attrib.get("begin") or "0"
            sec = timestamp_to_seconds(begin)
            text = re.sub(r"\s+", " ", "".join(elem.itertext())).strip()
            if text:
                segs.append((sec, text))
    return segs


def _resolve_asr_backend(requested: str) -> str | None:
    req = requested.lower().strip()
    if req in ("", "none", "off", "false"):
        return None
    if req in ("auto", "mlx_audio", "qwen3_asr"):
        try:
            import mlx_audio.stt  # noqa: F401

            return "mlx_audio"
        except ImportError:
            if req in ("mlx_audio", "qwen3_asr"):
                logger.warning("AUDIO_ASR_BACKEND=%s requested, but mlx_audio is not installed.", req)
                return None
    if req in ("auto", "mlx_whisper"):
        try:
            import mlx_whisper  # noqa: F401

            return "mlx_whisper"
        except ImportError:
            if req == "mlx_whisper":
                logger.warning("AUDIO_ASR_BACKEND=mlx_whisper requested, but mlx_whisper is not installed.")
                return None
    if req in ("auto", "whisper"):
        if shutil.which("whisper"):
            return "whisper"
        if req == "whisper":
            logger.warning("AUDIO_ASR_BACKEND=whisper requested, but `whisper` CLI not found in PATH.")
    return None


def _transcribe_podcast_audio(
    item: MediaItem,
    http: HttpClient,
    chapters: list[ChapterMarker],
    *,
    backend: str,
    model: str = "",
    max_minutes: int = 150,
    chunk_minutes: int = 5,
    cache_dir: Path | None = None,
) -> TranscriptBundle | None:
    """Local Whisper ASR fallback for audio-only podcasts lacking RSS/YouTube transcripts."""
    if item.duration_seconds and item.duration_seconds > max_minutes * 60:
        logger.info(
            "Skipping local ASR for %s (duration %ds exceeds max %dm)",
            item.item_id,
            item.duration_seconds,
            max_minutes,
        )
        return None

    # Check local ASR cache first
    cache_file: Path | None = None
    if cache_dir is not None:
        cache_key = hashlib.sha1(f"{item.item_id}:{item.audio_url}".encode()).hexdigest()[:20]
        cache_file = cache_dir / f"{cache_key}.json"
        if cache_file.exists():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                segs = [(int(s[0]), str(s[1])) for s in cached.get("segments", [])]
                if segs:
                    full_text = render_timestamped_transcript(segs)
                    sampled_text, was_sampled = sample_long_transcript(segs, max_chars=14000)
                    words = sum(len(t.split()) for _, t in segs)
                    return TranscriptBundle(
                        text=sampled_text,
                        full_text=full_text,
                        source=str(cached.get("source") or "local_asr_cached"),
                        language=str(cached.get("language") or item.language),
                        word_count=words,
                        sampled=was_sampled,
                        chapters=chapters,
                    )
            except Exception:
                pass

    resolved = _resolve_asr_backend(backend)
    if not resolved:
        return None

    suffix = Path(urlparse(item.audio_url).path).suffix.lower()
    if suffix not in (".mp3", ".m4a", ".wav", ".ogg", ".opus", ".aac", ".flac"):
        suffix = ".mp3"

    with tempfile.TemporaryDirectory(prefix="aisig_asr_") as tmpdir:
        audio_path = Path(tmpdir) / f"episode{suffix}"
        try:
            logger.info("Downloading audio for local ASR (%s): %s", resolved, item.title[:70])
            http.download_to_file(item.audio_url, audio_path)
        except Exception as exc:
            logger.warning("Audio download failed for %s: %s", item.item_id, exc)
            return None

        segs: list[tuple[int, str]] = []
        detected_lang = item.language
        with _ASR_LOCK:
            if resolved == "mlx_audio":
                context_hint = f"Podcast: {item.source_name}. Episode: {item.title}."
                segs, detected_lang = _run_mlx_audio_isolated(
                    audio_path,
                    model=model or DEFAULT_MLX_AUDIO_MODEL,
                    preferred_lang=item.language,
                    context_hint=context_hint,
                    chunk_minutes=chunk_minutes,
                )
            elif resolved == "mlx_whisper":
                segs, detected_lang = _run_mlx_whisper(
                    audio_path,
                    model=model or DEFAULT_MLX_WHISPER_MODEL,
                    preferred_lang=item.language,
                )
            elif resolved == "whisper":
                segs = _run_whisper_cli(
                    audio_path,
                    tmpdir=Path(tmpdir),
                    model=model or DEFAULT_WHISPER_CLI_MODEL,
                    preferred_lang=item.language,
                )

    if not segs:
        return None

    source_label = f"local_asr_{resolved}"
    if cache_file is not None:
        try:
            cache_file.parent.mkdir(parents=True, exist_ok=True)
            cache_file.write_text(
                json.dumps(
                    {"source": source_label, "language": detected_lang, "segments": segs},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
        except Exception:
            pass

    words = sum(len(t.split()) for _, t in segs)
    full_text = render_timestamped_transcript(segs)
    sampled_text, was_sampled = sample_long_transcript(segs, max_chars=14000)
    return TranscriptBundle(
        text=sampled_text,
        full_text=full_text,
        source=source_label,
        language=detected_lang,
        word_count=words,
        sampled=was_sampled,
        chapters=chapters,
    )


def _probe_audio_duration(audio_path: Path) -> float | None:
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        if proc.returncode == 0 and proc.stdout.strip():
            return float(proc.stdout.strip())
    except Exception:
        pass
    return None


def _run_mlx_audio_isolated(
    audio_path: Path,
    *,
    model: str,
    preferred_lang: str,
    context_hint: str = "",
    chunk_minutes: int = 5,
) -> tuple[list[tuple[int, str]], str]:
    """Run MLX ASR inside a short-lived child process so macOS reclaims 100% of Metal memory on exit."""
    with tempfile.TemporaryDirectory(prefix="aisig_asr_proc_") as tmpdir:
        out_json = Path(tmpdir) / "result.json"
        worker_code = (
            "import json, sys; from pathlib import Path; "
            "from ai_signal.ingestion.transcripts import _run_mlx_audio; "
            "segs, lang = _run_mlx_audio("
            "Path(sys.argv[1]), model=sys.argv[2], preferred_lang=sys.argv[3], "
            "context_hint=sys.argv[4], chunk_minutes=int(sys.argv[5])); "
            "Path(sys.argv[6]).write_text(json.dumps({'language': lang, 'segments': segs}, ensure_ascii=False), encoding='utf-8')"
        )
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    worker_code,
                    str(audio_path),
                    model,
                    preferred_lang,
                    context_hint,
                    str(max(1, min(10, chunk_minutes))),
                    str(out_json),
                ],
                capture_output=True,
                text=True,
                timeout=900,
                check=False,
            )
        except subprocess.TimeoutExpired:
            logger.warning("Isolated mlx_audio ASR timed out for %s", audio_path.name)
            return [], preferred_lang

        if proc.returncode != 0 or not out_json.exists():
            logger.warning(
                "Isolated mlx_audio ASR failed (rc=%s) for %s: %s",
                proc.returncode,
                audio_path.name,
                (proc.stderr or "")[-300:],
            )
            return [], preferred_lang

        data = json.loads(out_json.read_text(encoding="utf-8"))
        segs = [(int(s[0]), str(s[1])) for s in data.get("segments") or []]
        return segs, str(data.get("language") or preferred_lang)


def _run_mlx_audio(
    audio_path: Path,
    *,
    model: str,
    preferred_lang: str,
    context_hint: str = "",
    chunk_minutes: int = 5,
) -> tuple[list[tuple[int, str]], str]:
    """Run low-memory chunked MLX ASR (Cohere-Transcribe-2.0 / VibeVoice-ASR / Qwen3-ASR) via mlx-audio."""
    import inspect

    try:
        import mlx.core as mx
        from mlx_audio.stt import load_model
    except ImportError:
        return [], preferred_lang

    # Cap MLX allocator buffer cache to 512 MB so Unified Memory stays strictly bounded
    try:
        mx.set_cache_limit(512 * 1024 * 1024)
    except Exception:
        pass

    model_lower = model.lower()
    stt_model = None
    try:
        logger.info("Loading mlx-audio ASR model (chunk=%dm): %s", chunk_minutes, model)
        stt_model = load_model(model)

        sig = inspect.signature(stt_model.generate).parameters
        kwargs: dict[str, Any] = {}
        if "language" in sig and preferred_lang in ("zh", "en"):
            if "cohere" in model_lower:
                kwargs["language"] = preferred_lang
            else:
                kwargs["language"] = "Chinese" if preferred_lang == "zh" else "English"
        if "temperature" in sig:
            kwargs["temperature"] = 0.0
        if "chunk_duration" in sig:
            kwargs["chunk_duration"] = 60.0
        if "context" in sig and context_hint:
            kwargs["context"] = context_hint
        if "hotwords" in sig:
            kwargs["hotwords"] = AI_RD_HOTWORDS
        if "verbose" in sig:
            kwargs["verbose"] = False

        # Always slice audio longer than chunk_minutes (default 5 min) into short WAV chunks
        # so peak Metal Unified Memory stays tiny & constant regardless of 1-3h podcast duration.
        safe_chunk_sec = max(60, min(10 * 60, int(chunk_minutes) * 60))
        audio_chunks: list[tuple[int, Path]] = [(0, audio_path)]
        tmp_chunk_dir: tempfile.TemporaryDirectory[str] | None = None
        dur = _probe_audio_duration(audio_path)
        if dur and dur > safe_chunk_sec + 30:
            tmp_chunk_dir = tempfile.TemporaryDirectory(prefix="aisig_asr_chunks_")
            audio_chunks = []
            offset = 0
            idx = 0
            while offset < dur:
                chunk_wav = Path(tmp_chunk_dir.name) / f"chunk_{idx:03d}.wav"
                subprocess.run(
                    [
                        "ffmpeg",
                        "-y",
                        "-ss",
                        str(offset),
                        "-t",
                        str(safe_chunk_sec),
                        "-i",
                        str(audio_path),
                        "-ar",
                        "16000",
                        "-ac",
                        "1",
                        str(chunk_wav),
                    ],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    timeout=60,
                    check=True,
                )
                audio_chunks.append((offset, chunk_wav))
                offset += safe_chunk_sec
                idx += 1
            logger.info(
                "Split %.1f-min audio into %d low-RAM %d-min chunks for %s.",
                dur / 60.0,
                len(audio_chunks),
                safe_chunk_sec // 60,
                model,
            )

        segs: list[tuple[int, str]] = []
        detected = preferred_lang
        try:
            for offset_sec, chunk_path in audio_chunks:
                out = stt_model.generate(str(chunk_path), **kwargs)
                raw_segments = getattr(out, "segments", None) or []
                chunk_segs_added = 0
                for seg in raw_segments:
                    if isinstance(seg, dict):
                        start = offset_sec + int(float(seg.get("start") or 0))
                        txt = re.sub(r"\s+", " ", str(seg.get("text") or "")).strip()
                        speaker_id = seg.get("speaker_id", seg.get("speaker"))
                        if seg.get("language"):
                            detected = "zh" if "chin" in str(seg["language"]).lower() else "en"
                        if txt:
                            if speaker_id is not None and str(speaker_id) != "":
                                txt = f"Speaker {speaker_id}: {txt}"
                            segs.append((start, txt))
                            chunk_segs_added += 1
                if chunk_segs_added == 0:
                    full_text = re.sub(r"\s+", " ", str(getattr(out, "text", "") or "")).strip()
                    if full_text:
                        segs.append((offset_sec, full_text))
                mx.clear_cache()
        finally:
            if tmp_chunk_dir is not None:
                tmp_chunk_dir.cleanup()
        return segs, detected
    except Exception as exc:
        logger.warning("mlx_audio transcription failed for %s (%s): %s", audio_path.name, model, exc)
        return [], preferred_lang
    finally:
        if stt_model is not None:
            del stt_model
        gc.collect()
        try:
            mx.clear_cache()
        except Exception:
            pass


def _run_mlx_whisper(
    audio_path: Path,
    *,
    model: str,
    preferred_lang: str,
) -> tuple[list[tuple[int, str]], str]:
    try:
        import mlx_whisper
    except ImportError:
        return [], preferred_lang

    kwargs: dict[str, Any] = {
        "path_or_hf_repo": model,
        "verbose": False,
        "condition_on_previous_text": False,
    }
    if preferred_lang in ("en", "zh"):
        kwargs["language"] = preferred_lang
    if preferred_lang == "zh":
        kwargs["initial_prompt"] = "以下是简体中文AI科技播客，请输出规范标点并保留英文专业术语。"
    try:
        result = mlx_whisper.transcribe(str(audio_path), **kwargs)
    except Exception as exc:
        logger.warning("mlx_whisper transcription failed for %s: %s", audio_path.name, exc)
        return [], preferred_lang

    detected = str(result.get("language") or preferred_lang)
    segs: list[tuple[int, str]] = []
    for seg in result.get("segments") or []:
        if not isinstance(seg, dict):
            continue
        start = int(float(seg.get("start") or 0))
        txt = re.sub(r"\s+", " ", str(seg.get("text") or "")).strip()
        if txt:
            segs.append((start, txt))
    return segs, detected


def _run_whisper_cli(
    audio_path: Path,
    *,
    tmpdir: Path,
    model: str,
    preferred_lang: str,
) -> list[tuple[int, str]]:
    cmd = [
        "whisper",
        str(audio_path),
        "--model",
        model,
        "--output_format",
        "vtt",
        "--output_dir",
        str(tmpdir),
        "--verbose",
        "False",
    ]
    if preferred_lang in ("en", "zh"):
        cmd.extend(["--language", preferred_lang])
    try:
        subprocess.run(cmd, capture_output=True, text=True, timeout=600, check=False)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        logger.warning("whisper CLI failed for %s: %s", audio_path.name, exc)
        return []

    vtt_path = tmpdir / f"{audio_path.stem}.vtt"
    if not vtt_path.exists():
        return []
    return parse_vtt_srt_segments(vtt_path.read_text(encoding="utf-8", errors="ignore"))


def _clean_vtt_srt(raw: str) -> str:
    return " ".join(text for _, text in parse_vtt_srt_segments(raw))
