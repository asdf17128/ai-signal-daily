from __future__ import annotations

import hashlib
import logging
import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

import feedparser
from bs4 import BeautifulSoup

from ai_signal.config import PodcastSource
from ai_signal.ingestion.http_client import HttpClient
from ai_signal.ingestion.youtube import extract_youtube_video_id
from ai_signal.models import DiscoveryLayer, MediaFormat, MediaItem

logger = logging.getLogger(__name__)

TRANSCRIPT_LINK_RE = re.compile(
    r'https?://[^\s"<>]+(?:transcript|axrp\.net/episode|dwarkesh\.com/p/|lexfridman\.com/[a-z0-9-]+-transcript|80000hours\.org/podcast/episodes/)',
    re.IGNORECASE,
)
DIRECT_TRANSCRIPT_PAGE_RE = re.compile(
    r'https?://(?:www\.)?(?:axrp\.net/episode/[^\s"<>]+|dwarkesh\.com/p/[^\s"<>]+|80000hours\.org/podcast/episodes/[^\s"<>]+|lexfridman\.com/[a-z0-9-]+-transcript/?)',
    re.IGNORECASE,
)
YOUTUBE_URL_RE = re.compile(
    r'https?://(?:www\.|m\.)?(?:youtube\.com/(?:watch\?[^\s"<>]+|live/[A-Za-z0-9_-]{8,})|youtu\.be/[A-Za-z0-9_-]{8,})',
    re.IGNORECASE,
)


def resolve_apple_podcast_feed(
    apple_podcast_id: str,
    http: HttpClient,
    cache: dict[str, str],
) -> str | None:
    """Resolve an Apple Podcasts numeric ID to its live official RSS feed URL."""
    if apple_podcast_id in cache:
        return cache[apple_podcast_id]
    try:
        data = http.get_json(
            "https://itunes.apple.com/lookup",
            params={"id": apple_podcast_id, "entity": "podcast"},
        )
        results = data.get("results") or []
        if results and results[0].get("feedUrl"):
            feed_url = str(results[0]["feedUrl"])
            cache[apple_podcast_id] = feed_url
            return feed_url
    except Exception as exc:
        logger.warning("Apple Podcast lookup failed for id=%s: %s", apple_podcast_id, exc)
    return None


def parse_itunes_duration(raw: Any) -> int | None:
    """Parse itunes:duration strings like '1:42:15', '54:10', or '3250' into seconds."""
    if raw is None:
        return None
    text = str(raw).strip()
    if not text:
        return None
    if text.isdigit():
        return int(text)
    parts = text.split(":")
    try:
        nums = [int(p) for p in parts]
    except ValueError:
        return None
    if len(nums) == 3:
        return nums[0] * 3600 + nums[1] * 60 + nums[2]
    if len(nums) == 2:
        return nums[0] * 60 + nums[1]
    return None


def strip_html(raw_html: str) -> str:
    if not raw_html:
        return ""
    if "<" not in raw_html:
        return re.sub(r"\s+\n", "\n", raw_html).strip()
    soup = BeautifulSoup(raw_html, "html.parser")
    text = soup.get_text(separator="\n")
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return "\n".join(lines)


def parse_podcast_rss(
    xml_text: str,
    source: PodcastSource,
    *,
    cutoff: datetime | None = None,
) -> list[MediaItem]:
    """Parse a podcast RSS/Atom feed, extracting audio, duration, and Podcasting 2.0 transcripts."""
    parsed = feedparser.parse(xml_text)
    feed_image = ""
    if hasattr(parsed, "feed"):
        img = parsed.feed.get("image")
        if isinstance(img, dict):
            feed_image = img.get("href", "") or ""
        if not feed_image:
            feed_image = parsed.feed.get("itunes_image", {}).get("href", "") if isinstance(parsed.feed.get("itunes_image"), dict) else ""

    items: list[MediaItem] = []
    for entry in parsed.entries:
        title = (entry.get("title") or "").strip()
        if not title:
            continue

        published_at = _parse_entry_datetime(entry)
        if cutoff and published_at < cutoff:
            continue

        audio_url = ""
        for enc in entry.get("enclosures", []) or []:
            href = enc.get("href") or enc.get("url") or ""
            mime = (enc.get("type") or "").lower()
            if href and ("audio" in mime or href.lower().endswith((".mp3", ".m4a", ".wav", ".ogg"))):
                audio_url = href
                break
        if not audio_url:
            for link in entry.get("links", []) or []:
                if link.get("rel") == "enclosure" and link.get("href"):
                    audio_url = link["href"]
                    break

        link_url = (entry.get("link") or audio_url or "").strip()
        if not link_url:
            continue

        guid = (entry.get("id") or entry.get("guid") or link_url or title).strip()
        item_hash = hashlib.sha1(f"{source.id}:{guid}".encode()).hexdigest()[:16]

        raw_content = ""
        if entry.get("content"):
            raw_content = entry["content"][0].get("value", "") or ""
        raw_summary = entry.get("summary") or entry.get("description") or ""
        best_html = raw_content if len(raw_content) > len(raw_summary) else raw_summary
        clean_desc = strip_html(best_html)

        duration = parse_itunes_duration(entry.get("itunes_duration"))

        transcript_url = _extract_transcript_url(entry, best_html, link_url)
        embedded_yt_id = _extract_embedded_youtube_id(best_html, link_url)
        external_signals: dict[str, Any] = {}
        if embedded_yt_id:
            external_signals["youtube_video_id"] = embedded_yt_id
        ep_image = ""
        if isinstance(entry.get("image"), dict):
            ep_image = entry["image"].get("href", "") or ""

        author = (entry.get("author") or entry.get("itunes_author") or source.name).strip()

        items.append(
            MediaItem(
                item_id=f"pod:{item_hash}",
                title=title,
                url=link_url,
                media_format=MediaFormat.PODCAST,
                source_id=source.id,
                source_name=source.name,
                author=author,
                published_at=published_at,
                description=clean_desc[:12000],
                duration_seconds=duration,
                thumbnail_url=ep_image or feed_image,
                audio_url=audio_url,
                transcript_url=transcript_url,
                language=source.language,
                track_hint=source.track,
                discovery_layer=DiscoveryLayer.CURATED_FEED,
                discovery_label=source.name,
                source_priority=source.priority,
                strict_filter=source.strict_filter,
                external_signals=external_signals,
            )
        )

    return items


def fetch_podcast_source(
    source: PodcastSource,
    http: HttpClient,
    apple_cache: dict[str, str],
    *,
    lookback_hours: int = 96,
) -> list[MediaItem]:
    feed_url = source.feed_url
    if not feed_url and source.apple_podcast_id:
        feed_url = resolve_apple_podcast_feed(source.apple_podcast_id, http, apple_cache)
    if not feed_url:
        logger.warning("No feed_url or resolvable apple_podcast_id for %s", source.name)
        return []

    try:
        xml_text = http.get_text(feed_url)
    except Exception as exc:
        logger.warning("Failed fetching podcast RSS %s (%s): %s", source.name, feed_url, exc)
        return []

    cutoff = datetime.now(UTC) - timedelta(hours=lookback_hours)
    return parse_podcast_rss(xml_text, source, cutoff=cutoff)


def _transcript_format_rank(mime: str, url: str) -> int:
    hint = f"{mime} {url}".lower()
    if "vtt" in hint:
        return 5
    if "srt" in hint or "subrip" in hint:
        return 4
    if "json" in hint:
        return 3
    if "ttml" in hint:
        return 3
    if "text/plain" in hint or ".txt" in hint:
        return 2
    return 1


def _extract_transcript_url(entry: Any, raw_html: str, link_url: str = "") -> str:
    # 1. Podcasting 2.0 <podcast:transcript url="..." type="..."/>
    podcast_transcript = entry.get("podcast_transcript")
    candidates: list[tuple[int, str]] = []
    if isinstance(podcast_transcript, dict) and podcast_transcript.get("url"):
        url = str(podcast_transcript["url"]).strip()
        candidates.append((_transcript_format_rank(str(podcast_transcript.get("type") or ""), url), url))
    elif isinstance(podcast_transcript, list):
        for item in podcast_transcript:
            if isinstance(item, dict) and item.get("url"):
                url = str(item["url"]).strip()
                candidates.append((_transcript_format_rank(str(item.get("type") or ""), url), url))
    if candidates:
        candidates.sort(key=lambda pair: pair[0], reverse=True)
        return candidates[0][1]

    # 2. Known transcript-hosting pages linked in show notes or episode canonical link
    for blob in (raw_html, link_url):
        if not blob:
            continue
        direct = DIRECT_TRANSCRIPT_PAGE_RE.search(blob)
        if direct:
            return direct.group(0).rstrip(").,;")

    # 3. Fallback: explicit transcript link mentioned in show notes
    if raw_html and "transcript" in raw_html.lower():
        match = TRANSCRIPT_LINK_RE.search(raw_html)
        if match:
            return match.group(0).rstrip(").,;")
    return ""


def _extract_embedded_youtube_id(raw_html: str, link_url: str = "") -> str:
    for blob in (raw_html, link_url):
        if not blob:
            continue
        for match in YOUTUBE_URL_RE.finditer(blob):
            url = match.group(0).rstrip(").,;")
            vid = extract_youtube_video_id(url)
            if vid:
                return vid
    return ""


def _parse_entry_datetime(entry: Any) -> datetime:
    for key in ("published", "updated"):
        raw = entry.get(key)
        if raw:
            try:
                dt = parsedate_to_datetime(raw)
                return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
            except Exception:
                try:
                    dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
                except Exception:
                    pass
    parsed_tuple = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed_tuple:
        return datetime(*parsed_tuple[:6], tzinfo=UTC)
    return datetime.now(UTC)
