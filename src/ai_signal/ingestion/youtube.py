from __future__ import annotations

import json
import logging
import re
import subprocess
import threading
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs, urlparse

from ai_signal.config import YouTubeChannelSource
from ai_signal.ingestion.http_client import HttpClient
from ai_signal.models import DiscoveryLayer, MediaFormat, MediaItem

logger = logging.getLogger(__name__)

# Gentle concurrency cap for YouTube's legacy Atom RSS endpoint to avoid burst 503 throttling
_YT_RSS_SEMAPHORE = threading.Semaphore(2)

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
ISO_DURATION_RE = re.compile(r"^PT(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?$")


def parse_iso8601_duration(raw: str | None) -> int | None:
    """Parse YouTube Data API ISO-8601 durations like 'PT1H23M45S' into seconds."""
    if not raw:
        return None
    m = ISO_DURATION_RE.match(raw.strip().upper())
    if not m:
        return None
    h, mins, secs = (int(g or 0) for g in m.groups())
    return h * 3600 + mins * 60 + secs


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
        if published_at is None:
            continue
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
    youtube_api_key: str = "",
    cookies_from_browser: str = "",
    cookies_file: str = "",
) -> list[MediaItem]:
    channel_id = resolve_youtube_channel_id(source, http, handle_cache)
    if not channel_id:
        return []

    cutoff = datetime.now(UTC) - timedelta(hours=lookback_hours)

    # 1. Preferred when YOUTUBE_API_KEY is configured: official Data API v3 (1+1 quota units, zero 503s)
    if youtube_api_key:
        api_items = _fetch_youtube_channel_via_api(source, channel_id, http, youtube_api_key, cutoff)
        if api_items is not None:
            return api_items

    # 2. Zero-quota Atom RSS with gentle concurrency cap to prevent burst 503s
    feed_url = f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}"
    try:
        with _YT_RSS_SEMAPHORE:
            time.sleep(0.25)
            xml_text = http.get_text(feed_url)
        return parse_youtube_atom(xml_text, source, cutoff=cutoff)
    except Exception as exc:
        logger.warning(
            "YouTube RSS failed for %s (%s): %s; falling back to yt-dlp channel listing.",
            source.name,
            channel_id,
            exc,
        )

    # 3. Resilient fallback: yt-dlp flat playlist on the channel's /videos tab
    return _fetch_youtube_channel_via_ytdlp(
        source,
        channel_id,
        cutoff=cutoff,
        cookies_from_browser=cookies_from_browser,
        cookies_file=cookies_file,
    )


def _fetch_youtube_channel_via_api(
    source: YouTubeChannelSource,
    channel_id: str,
    http: HttpClient,
    api_key: str,
    cutoff: datetime,
) -> list[MediaItem] | None:
    """Fetch latest channel uploads using YouTube Data API v3 (playlistItems + videos.list)."""
    uploads_playlist = f"UU{channel_id[2:]}" if channel_id.startswith("UC") else channel_id
    try:
        pl_data = http.get_json(
            "https://www.googleapis.com/youtube/v3/playlistItems",
            params={
                "part": "snippet,contentDetails",
                "playlistId": uploads_playlist,
                "maxResults": 15,
                "key": api_key,
            },
        )
    except Exception as exc:
        logger.warning("YouTube Data API playlistItems failed for %s: %s", source.name, exc)
        return None

    recent_entries: list[tuple[str, dict[str, object], datetime]] = []
    for row in pl_data.get("items") or []:
        snippet = row.get("snippet") or {}
        cd = row.get("contentDetails") or {}
        vid = str(cd.get("videoId") or (snippet.get("resourceId") or {}).get("videoId") or "").strip()
        pub_raw = str(cd.get("videoPublishedAt") or snippet.get("publishedAt") or "")
        if not vid:
            continue
        published_at = _parse_iso_datetime(pub_raw)
        if published_at is None or published_at < cutoff:
            continue
        recent_entries.append((vid, snippet, published_at))

    if not recent_entries:
        return []

    # Enrich exact durations & view counts in a single batch call (1 quota unit for up to 50 videos)
    video_meta: dict[str, dict[str, object]] = {}
    try:
        vids_param = ",".join(vid for vid, _, _ in recent_entries[:50])
        v_data = http.get_json(
            "https://www.googleapis.com/youtube/v3/videos",
            params={
                "part": "contentDetails,statistics,snippet",
                "id": vids_param,
                "key": api_key,
            },
        )
        for vrow in v_data.get("items") or []:
            if vrow.get("id"):
                video_meta[str(vrow["id"])] = vrow
    except Exception as exc:
        logger.debug("YouTube Data API videos.list enrichment failed for %s: %s", source.name, exc)

    items: list[MediaItem] = []
    for vid, snippet, published_at in recent_entries:
        vrow = video_meta.get(vid) or {}
        v_snippet = vrow.get("snippet") if isinstance(vrow.get("snippet"), dict) else snippet
        title = str(v_snippet.get("title") or snippet.get("title") or "").strip()
        if not title:
            continue
        desc = str(v_snippet.get("description") or snippet.get("description") or "").strip()
        author = str(v_snippet.get("channelTitle") or source.name).strip()

        v_cd = vrow.get("contentDetails") if isinstance(vrow.get("contentDetails"), dict) else {}
        duration_sec = parse_iso8601_duration(str(v_cd.get("duration") or ""))

        v_stats = vrow.get("statistics") if isinstance(vrow.get("statistics"), dict) else {}
        views: int | None = None
        if v_stats.get("viewCount"):
            try:
                views = int(str(v_stats["viewCount"]))
            except ValueError:
                views = None

        is_short = "#shorts" in title.lower() or (duration_sec is not None and duration_sec <= 65)
        external_signals: dict[str, object] = {}
        if views is not None:
            external_signals["views"] = views
        if is_short:
            external_signals["is_short"] = True

        items.append(
            MediaItem(
                item_id=f"yt:{vid}",
                title=title,
                url=f"https://www.youtube.com/watch?v={vid}",
                media_format=MediaFormat.VIDEO,
                source_id=source.id,
                source_name=source.name,
                author=author,
                published_at=published_at,
                description=desc[:4000],
                duration_seconds=duration_sec,
                thumbnail_url=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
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


def _fetch_youtube_channel_via_ytdlp(
    source: YouTubeChannelSource,
    channel_id: str,
    *,
    cutoff: datetime,
    cookies_from_browser: str = "",
    cookies_file: str = "",
) -> list[MediaItem]:
    """Zero-key fallback listing the channel's recent uploads when Atom RSS returns 503."""
    # Channel flat-playlist listing works anonymously; keep cookies untouched for subtitle fetching.
    cmd = [
        "yt-dlp",
        "--flat-playlist",
        "--dump-json",
        "--playlist-end",
        "12",
        "--extractor-args",
        "youtubetab:approximate_date",
        "--no-warnings",
        "--quiet",
        f"https://www.youtube.com/channel/{channel_id}/videos",
    ]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=30, check=False)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        logger.warning("yt-dlp channel fallback failed for %s: %s", source.name, exc)
        return []

    if proc.returncode != 0 or not proc.stdout.strip():
        return []

    items: list[MediaItem] = []
    for line in proc.stdout.splitlines():
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        vid = str(row.get("id") or "").strip()
        title = str(row.get("title") or "").strip()
        if not vid or not title:
            continue

        published_at: datetime | None = None
        if row.get("timestamp"):
            published_at = datetime.fromtimestamp(int(row["timestamp"]), tz=UTC)
        elif row.get("upload_date") and len(str(row["upload_date"])) == 8:
            try:
                published_at = datetime.strptime(str(row["upload_date"]), "%Y%m%d").replace(tzinfo=UTC)
            except ValueError:
                published_at = None
        if published_at is None or published_at < cutoff:
            continue

        duration = int(row["duration"]) if isinstance(row.get("duration"), (int, float)) else None
        is_short = "#shorts" in title.lower() or (duration is not None and duration <= 65)
        external_signals: dict[str, object] = {}
        if row.get("view_count"):
            external_signals["views"] = int(row["view_count"])
        if is_short:
            external_signals["is_short"] = True

        items.append(
            MediaItem(
                item_id=f"yt:{vid}",
                title=title,
                url=f"https://www.youtube.com/watch?v={vid}",
                media_format=MediaFormat.VIDEO,
                source_id=source.id,
                source_name=source.name,
                author=str(row.get("channel") or source.name),
                published_at=published_at,
                description=str(row.get("description") or "")[:4000],
                duration_seconds=duration,
                thumbnail_url=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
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


def enrich_youtube_duration(item: MediaItem, http: HttpClient) -> int | None:
    """Best-effort fetch of video duration, views/likes/comments, and real publishDate without API key."""
    vid = item.youtube_video_id
    if not vid:
        return item.duration_seconds
    needs_stats = (
        item.duration_seconds is None
        or item.external_signals.get("views") is None
        or item.external_signals.get("likes") is None
    )
    if not needs_stats:
        return item.duration_seconds
    try:
        from ai_signal.ingestion.signals import extract_youtube_watch_stats

        html = http.get_text(f"https://www.youtube.com/watch?v={vid}")
        stats = extract_youtube_watch_stats(html)
        if item.duration_seconds is None and stats.get("duration_seconds") is not None:
            item.duration_seconds = int(stats["duration_seconds"])
        for key in ("views", "likes", "comments"):
            if stats.get(key) is not None and item.external_signals.get(key) is None:
                item.external_signals[key] = stats[key]
        real_pub = stats.get("published_at")
        if isinstance(real_pub, datetime) and real_pub < item.published_at:
            item.published_at = real_pub
        return item.duration_seconds
    except Exception as exc:
        logger.debug("YouTube watch metadata enrichment failed for %s: %s", vid, exc)
    return item.duration_seconds


def _parse_iso_datetime(raw: str) -> datetime | None:
    if not raw:
        return None
    normalized = raw.replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(normalized)
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        return None
