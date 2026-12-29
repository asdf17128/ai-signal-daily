from __future__ import annotations

import logging
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

from ai_signal.config import YouTubeChannelSource
from ai_signal.ingestion.http_client import HttpClient
from ai_signal.models import DiscoveryLayer, MediaFormat, MediaItem

logger = logging.getLogger(__name__)

ATOM_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "yt": "http://www.youtube.com/xml/schemas/2015",
    "media": "http://search.yahoo.com/mrss/",
}

CHANNEL_ID_PATTERNS = [
    re.compile(r'"channelId"\s*:\s*"(UC[a-zA-Z0-9_-]{20,})"'),
    re.compile(r'"externalId"\s*:\s*"(UC[a-zA-Z0-9_-]{20,})"'),
    re.compile(r'<meta\s+itemprop="channelId"\s+content="(UC[a-zA-Z0-9_-]{20,})"'),
    re.compile(r'youtube\.com/channel/(UC[a-zA-Z0-9_-]{20,})'),
]

LENGTH_SECONDS_RE = re.compile(r'"lengthSeconds"\s*:\s*"(\d+)"')
IS_SHORT_RE = re.compile(r'youtube\.com/shorts/', re.IGNORECASE)


def extract_youtube_video_id(url: str) -> str | None:
    parsed = urlparse(url)
    host = parsed.netloc.lower()
    if "youtu.be" in host:
        vid = parsed.path.strip("/").split("/")[0]
        return vid if len(vid) >= 8 else None
    if "youtube.com" in host:
        if parsed.path.startswith("/watch"):
            qs = parse_qs(parsed.query)
            vids = qs.get("v")
            if vids:
                return vids[0]
        for prefix in ("/shorts/", "/live/", "/embed/"):
            if parsed.path.startswith(prefix):
                vid = parsed.path[len(prefix) :].split("/")[0]
                return vid if len(vid) >= 8 else None
    return None


def resolve_youtube_channel_id(
    source: YouTubeChannelSource,
    http: HttpClient,
    cache: dict[str, str],
) -> str | None:
    """Resolve a YouTube @handle or /c/ URL to a canonical UC... channel_id."""
    if source.channel_id and source.channel_id.startswith("UC"):
        return source.channel_id

    lookup_key = source.handle or source.channel_url or source.id
    if lookup_key in cache and cache[lookup_key].startswith("UC"):
        return cache[lookup_key]

    target_url = source.channel_url
    if not target_url and source.handle:
        handle = source.handle if source.handle.startswith("@") else f"@{source.handle}"
        target_url = f"https://www.youtube.com/{handle}"

    if not target_url:
        return None

    try:
        html = http.get_text(target_url)
    except Exception as exc:
        logger.warning("Failed to resolve YouTube channel %s (%s): %s", source.name, target_url, exc)
        return None

    for pattern in CHANNEL_ID_PATTERNS:
        match = pattern.search(html)
        if match:
            cid = match.group(1)
            cache[lookup_key] = cid
            return cid

    logger.warning("Could not extract UC channel_id from %s", target_url)
    return None


def parse_youtube_atom(
    xml_text: str,
    source: YouTubeChannelSource,
    *,
    cutoff: datetime | None = None,
) -> list[MediaItem]:
    """Parse YouTube's zero-quota Atom feed into MediaItems."""
    root = ET.fromstring(xml_text)
    items: list[MediaItem] = []

    for entry in root.findall("atom:entry", ATOM_NS):
        video_id = (entry.findtext("yt:videoId", default="", namespaces=ATOM_NS) or "").strip()
        title = (entry.findtext("atom:title", default="", namespaces=ATOM_NS) or "").strip()
        published_raw = (entry.findtext("atom:published", default="", namespaces=ATOM_NS) or "").strip()
        author = (
            entry.findtext("atom:author/atom:name", default="", namespaces=ATOM_NS) or source.name
        ).strip()

        link_el = entry.find("atom:link", ATOM_NS)
        url = (
            link_el.attrib.get("href", "")
            if link_el is not None
            else (f"https://www.youtube.com/watch?v={video_id}" if video_id else "")
        )
        if not video_id and url:
            video_id = extract_youtube_video_id(url) or ""
        if not video_id or not title:
            continue

        published_at = _parse_iso_datetime(published_raw)
        if cutoff and published_at < cutoff:
            continue

        media_group = entry.find("media:group", ATOM_NS)
        description = ""
        thumbnail_url = f"https://i.ytimg.com/vi/{video_id}/hqdefault.jpg"
        views: int | None = None
        if media_group is not None:
            description = (
                media_group.findtext("media:description", default="", namespaces=ATOM_NS) or ""
            ).strip()
            thumb_el = media_group.find("media:thumbnail", ATOM_NS)
            if thumb_el is not None and thumb_el.attrib.get("url"):
                thumbnail_url = thumb_el.attrib["url"]
            stats_el = media_group.find("media:community/media:statistics", ATOM_NS)
            if stats_el is not None and stats_el.attrib.get("views"):
                try:
                    views = int(stats_el.attrib["views"])
                except ValueError:
                    views = None

        is_short = bool(IS_SHORT_RE.search(url)) or "#shorts" in title.lower()
        external_signals: dict[str, object] = {}
        if views is not None:
            external_signals["views"] = views
        if is_short:
            external_signals["is_short"] = True

        items.append(
            MediaItem(
                item_id=f"yt:{video_id}",
                title=title,
                url=f"https://www.youtube.com/watch?v={video_id}",
                media_format=MediaFormat.VIDEO,
                source_id=source.id,
                source_name=source.name,
                author=author,
                published_at=published_at,
                description=description[:4000],
                duration_seconds=60 if is_short else None,
                thumbnail_url=thumbnail_url,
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


def fetch_youtube_channel(
    source: YouTubeChannelSource,
    http: HttpClient,
    handle_cache: dict[str, str],
    *,
    lookback_hours: int = 96,
) -> list[MediaItem]:
    channel_id = resolve_youtube_channel_id(source, http, handle_cache)
    if not channel_id:
        return []

    feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    try:
        xml_text = http.get_text(feed_url)
    except Exception as exc:
        logger.warning("Failed fetching YouTube RSS for %s (%s): %s", source.name, channel_id, exc)
        return []

    cutoff = datetime.now(UTC) - timedelta(hours=lookback_hours)
    return parse_youtube_atom(xml_text, source, cutoff=cutoff)


def enrich_youtube_duration(item: MediaItem, http: HttpClient) -> int | None:
    """Best-effort fetch of video duration (in seconds) without requiring YouTube API key."""
    if item.duration_seconds is not None:
        return item.duration_seconds
    vid = item.youtube_video_id
    if not vid:
        return None
    try:
        html = http.get_text(f"https://www.youtube.com/watch?v={vid}")
        match = LENGTH_SECONDS_RE.search(html)
        if match:
            seconds = int(match.group(1))
            item.duration_seconds = seconds
            return seconds
    except Exception as exc:
        logger.debug("Duration enrichment failed for %s: %s", vid, exc)
    return None


def _parse_iso_datetime(raw: str) -> datetime:
    if not raw:
        return datetime.now(UTC)
    normalized = raw.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return datetime.now(UTC)
