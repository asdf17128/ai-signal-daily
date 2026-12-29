from __future__ import annotations

import json
import logging
import re
from typing import Any

from bs4 import BeautifulSoup

from ai_signal.ingestion.http_client import HttpClient
from ai_signal.models import ChapterMarker, MediaFormat, MediaItem, TranscriptBundle

logger = logging.getLogger(__name__)

CHAPTER_LINE_RE = re.compile(
    r"(?:^|\s)[\(\[]?(?P<ts>(?:\d{1,2}:)?\d{1,2}:\d{2})[\)\]]?\s*[-–—:|]?\s*(?P<title>[^\n]{4,110})"
)
VTT_TS_RE = re.compile(r"^\d{2}:\d{2}(?::\d{2})?[.,]\d{3}\s*-->\s*\d{2}:\d{2}")
SRT_INDEX_RE = re.compile(r"^\d+$")


def format_seconds(seconds: int) -> str:
    seconds = max(0, int(seconds))
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def timestamp_to_seconds(ts: str) -> int:
    parts = [int(p) for p in ts.strip().split(":")]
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


def fetch_transcript_bundle(item: MediaItem, http: HttpClient) -> TranscriptBundle:
    """Fetch the richest available text signal for a video or podcast episode."""
    chapters = parse_chapters_from_text(item.description)

    # 1. YouTube captions (primary signal for videos)
    if item.media_format == MediaFormat.VIDEO and item.youtube_video_id:
        yt_bundle = _fetch_youtube_captions(item.youtube_video_id, item.language, chapters)
        if yt_bundle is not None:
            return yt_bundle

    # 2. Explicit Podcasting 2.0 transcript URL or transcript page
    if item.transcript_url:
        pod_bundle = _fetch_remote_transcript(item.transcript_url, http, item.language, chapters)
        if pod_bundle is not None:
            return pod_bundle

    # 3. Fallback: show notes / description (some Substack/AXRP feeds embed full transcripts in description!)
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
    sampled_text, was_sampled = sample_long_transcript(raw_snippets, max_chars=14000)
    return TranscriptBundle(
        text=sampled_text,
        source="youtube_captions",
        language=detected_lang,
        word_count=total_words,
        sampled=was_sampled,
        chapters=chapters,
    )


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

    # JSON transcript (Podcasting 2.0 application/json)
    if "json" in ctype or url.lower().endswith(".json"):
        try:
            data = json.loads(raw)
            segs = _parse_json_transcript(data)
            if segs:
                sampled_text, was_sampled = sample_long_transcript(segs, max_chars=14000)
                words = sum(len(t.split()) for _, t in segs)
                return TranscriptBundle(
                    text=sampled_text,
                    source="podcast_transcript",
                    language=language,
                    word_count=words,
                    sampled=was_sampled,
                    chapters=chapters,
                )
        except Exception:
            pass

    # VTT / SRT subtitle files
    if any(ext in url.lower() for ext in (".vtt", ".srt")) or raw.startswith("WEBVTT"):
        plain = _clean_vtt_srt(raw)
        if plain:
            sampled_text, was_sampled = sample_plain_text(plain, max_chars=14000)
            return TranscriptBundle(
                text=sampled_text,
                source="podcast_transcript",
                language=language,
                word_count=len(plain.split()),
                sampled=was_sampled,
                chapters=chapters,
            )

    # HTML transcript page (e.g., axrp.net, dwarkesh.com, lexfridman.com)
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
                source="podcast_transcript_page",
                language=language,
                word_count=len(plain.split()),
                sampled=was_sampled,
                chapters=chapters or parse_chapters_from_text(plain),
            )

    # Plain text
    if len(raw) > 200:
        sampled_text, was_sampled = sample_plain_text(raw, max_chars=14000)
        return TranscriptBundle(
            text=sampled_text,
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


def _clean_vtt_srt(raw: str) -> str:
    lines: list[str] = []
    for line in raw.splitlines():
        s = line.strip()
        if not s or s.upper().startswith("WEBVTT") or VTT_TS_RE.match(s) or SRT_INDEX_RE.match(s):
            continue
        s = re.sub(r"<[^>]+>", "", s)
        if s:
            lines.append(s)
    return " ".join(lines)
