from __future__ import annotations

import hashlib
import json
import logging
import subprocess
from datetime import UTC, datetime, timedelta
from urllib.parse import quote_plus, urlparse

from ai_signal.config import RuntimeConfig
from ai_signal.ingestion.http_client import HttpClient
from ai_signal.ingestion.youtube import extract_youtube_video_id
from ai_signal.models import DiscoveryLayer, MediaFormat, MediaItem

logger = logging.getLogger(__name__)


def discover_via_radar(config: RuntimeConfig, http: HttpClient) -> list[MediaItem]:
    """Run Layer 2 (VIP People & Frontier Topic Radar) and Layer 3 (HN Video/Podcast discovery) sequentially."""
    discovered: list[MediaItem] = []
    cutoff = datetime.now(UTC) - timedelta(days=config.profile.selection.radar_lookback_days)
    cookies_browser = config.ytdlp_cookies_from_browser
    cookies_file = config.ytdlp_cookies_file

    # Layer 2a: VIP People Radar (catches cross-channel talks & guest podcasts like Lauren Tan / @poteto)
    if config.watchlist.people_radar.enabled:
        people_limit = config.watchlist.people_radar.max_results_per_query
        max_aliases = max(1, config.watchlist.people_radar.max_aliases_per_person)
        for person in config.watchlist.people_radar.people:
            for alias in person.aliases[:max_aliases]:
                discovered.extend(
                    _search_apple_podcasts(
                        query=alias,
                        limit=people_limit,
                        cutoff=cutoff,
                        http=http,
                        track_hint=person.track,
                        layer=DiscoveryLayer.PEOPLE_RADAR,
                        discovery_label=f"人物雷达 · {person.name}",
                        priority=person.boost,
                        matched_person=person.name,
                    )
                )
                discovered.extend(
                    _search_youtube_videos(
                        query=alias,
                        limit=people_limit,
                        cutoff=cutoff,
                        http=http,
                        youtube_api_key=config.youtube_api_key,
                        cookies_from_browser=cookies_browser,
                        cookies_file=cookies_file,
                        track_hint=person.track,
                        layer=DiscoveryLayer.PEOPLE_RADAR,
                        discovery_label=f"人物雷达 · {person.name}",
                        priority=person.boost,
                        matched_person=person.name,
                    )
                )

    # Layer 2b: Frontier Topic Radar
    if config.watchlist.topic_radar.enabled:
        topic_limit = config.watchlist.topic_radar.max_results_per_query
        pod_topic_limit = max(2, topic_limit - 1)
        for tq in config.watchlist.topic_radar.queries:
            discovered.extend(
                _search_youtube_videos(
                    query=tq.query,
                    limit=topic_limit,
                    cutoff=cutoff,
                    http=http,
                    youtube_api_key=config.youtube_api_key,
                    cookies_from_browser=cookies_browser,
                    cookies_file=cookies_file,
                    track_hint=tq.track,
                    layer=DiscoveryLayer.TOPIC_RADAR,
                    discovery_label=f"前沿议题雷达 · {tq.track}",
                    priority=1.05,
                )
            )
            discovered.extend(
                _search_apple_podcasts(
                    query=tq.query,
                    limit=pod_topic_limit,
                    cutoff=cutoff,
                    http=http,
                    track_hint=tq.track,
                    layer=DiscoveryLayer.TOPIC_RADAR,
                    discovery_label=f"前沿议题雷达 · {tq.track}",
                    priority=1.05,
                )
            )

    # Layer 3: Hacker News high-upvote video/podcast discovery
    if config.watchlist.community_discovery.hacker_news.enabled:
        discovered.extend(_discover_hacker_news_media(config, http))

    return discovered


_UNOFFICIAL_REUPLOAD_PATTERNS = (
    "deep dives into",
    "lectures",
    "talks & interviews",
    "unofficial",
    "podcast clips",
    "best moments",
    "summaries",
)


def _is_unofficial_person_reupload_podcast(show_name: str, matched_person: str) -> bool:
    """Detect unofficial Apple Podcasts scraper feeds re-uploading old YouTube talks under a VIP's name."""
    if not show_name or not matched_person:
        return False
    low_show = show_name.lower().strip()
    low_person = matched_person.lower().strip()
    if low_person in low_show and (
        low_show.startswith(f"{low_person}:")
        or low_show.startswith(f"{low_person} -")
        or any(pat in low_show for pat in _UNOFFICIAL_REUPLOAD_PATTERNS)
    ):
        return True
    return False


def _search_apple_podcasts(
    *,
    query: str,
    limit: int,
    cutoff: datetime,
    http: HttpClient,
    track_hint: str,
    layer: DiscoveryLayer,
    discovery_label: str,
    priority: float,
    matched_person: str = "",
) -> list[MediaItem]:
    """Zero-API-key podcast episode discovery via Apple iTunes Search API."""
    try:
        payload = http.get_json(
            "https://itunes.apple.com/search",
            params={
                "term": query,
                "media": "podcast",
                "entity": "podcastEpisode",
                "limit": limit,
            },
        )
    except Exception as exc:
        logger.debug("Apple Podcasts search failed for %r: %s", query, exc)
        return []

    items: list[MediaItem] = []
    for row in payload.get("results") or []:
        title = (row.get("trackName") or "").strip()
        show_name = (row.get("collectionName") or "Podcast").strip()
        ep_url = (row.get("trackViewUrl") or row.get("episodeUrl") or "").strip()
        if not title or not ep_url:
            continue
        if _is_unofficial_person_reupload_podcast(show_name, matched_person):
            logger.debug("Skipping unofficial reupload podcast feed %r (%s)", show_name, title[:50])
            continue

        pub_raw = (row.get("releaseDate") or "").replace("Z", "+00:00")
        try:
            published_at = datetime.fromisoformat(pub_raw)
            if published_at.tzinfo is None:
                published_at = published_at.replace(tzinfo=UTC)
        except ValueError:
            continue
        if published_at < cutoff:
            continue

        duration_ms = row.get("trackTimeMillis")
        duration_sec = int(duration_ms // 1000) if isinstance(duration_ms, (int, float)) else None
        guid = str(row.get("episodeGuid") or row.get("trackId") or ep_url)
        item_hash = hashlib.sha1(f"itunes:{guid}".encode()).hexdigest()[:16]

        items.append(
            MediaItem(
                item_id=f"pod:{item_hash}",
                title=title,
                url=ep_url,
                media_format=MediaFormat.PODCAST,
                source_id=f"radar_pod_{show_name.lower().replace(' ', '_')[:24]}",
                source_name=show_name,
                author=show_name,
                published_at=published_at,
                description=(row.get("description") or row.get("shortDescription") or "")[:4000],
                duration_seconds=duration_sec,
                thumbnail_url=row.get("artworkUrl600") or row.get("artworkUrl160") or "",
                audio_url=row.get("episodeUrl") or "",
                language="en",
                track_hint=track_hint,
                discovery_layer=layer,
                discovery_label=discovery_label,
                source_priority=priority,
                strict_filter=True,
                matched_person=matched_person,
            )
        )
    return items


def _search_youtube_videos(
    *,
    query: str,
    limit: int,
    cutoff: datetime,
    http: HttpClient,
    youtube_api_key: str,
    cookies_from_browser: str = "",
    cookies_file: str = "",
    track_hint: str,
    layer: DiscoveryLayer,
    discovery_label: str,
    priority: float,
    matched_person: str = "",
) -> list[MediaItem]:
    """Search YouTube via official Data API v3 when key is set, else zero-key yt-dlp ytsearch."""
    if youtube_api_key:
        return _search_youtube_api(
            query=query,
            limit=limit,
            cutoff=cutoff,
            http=http,
            api_key=youtube_api_key,
            track_hint=track_hint,
            layer=layer,
            discovery_label=discovery_label,
            priority=priority,
            matched_person=matched_person,
        )
    return _search_youtube_ytdlp(
        query=query,
        limit=limit,
        cutoff=cutoff,
        cookies_from_browser=cookies_from_browser,
        cookies_file=cookies_file,
        track_hint=track_hint,
        layer=layer,
        discovery_label=discovery_label,
        priority=priority,
        matched_person=matched_person,
    )


def _search_youtube_api(
    *,
    query: str,
    limit: int,
    cutoff: datetime,
    http: HttpClient,
    api_key: str,
    track_hint: str,
    layer: DiscoveryLayer,
    discovery_label: str,
    priority: float,
    matched_person: str = "",
) -> list[MediaItem]:
    try:
        data = http.get_json(
            "https://www.googleapis.com/youtube/v3/search",
            params={
                "part": "snippet",
                "type": "video",
                "q": query,
                "order": "date",
                "publishedAfter": cutoff.strftime("%Y-%m-%dT%H:%M:%SZ"),
                "maxResults": limit,
                "videoDuration": "long",  # > 20 min talks/interviews when possible
                "key": api_key,
            },
        )
    except Exception as exc:
        logger.debug("YouTube Data API search failed for %r: %s", query, exc)
        return []

    items: list[MediaItem] = []
    for row in data.get("items") or []:
        vid = (row.get("id") or {}).get("videoId")
        snippet = row.get("snippet") or {}
        if not vid or not snippet.get("title"):
            continue
        pub_raw = (snippet.get("publishedAt") or "").replace("Z", "+00:00")
        try:
            published_at = datetime.fromisoformat(pub_raw)
        except ValueError:
            published_at = datetime.now(UTC)
        channel_title = snippet.get("channelTitle") or "YouTube"
        items.append(
            MediaItem(
                item_id=f"yt:{vid}",
                title=snippet["title"],
                url=f"https://www.youtube.com/watch?v={vid}",
                media_format=MediaFormat.VIDEO,
                source_id=f"radar_yt_{snippet.get('channelId', 'unknown')[:16]}",
                source_name=channel_title,
                author=channel_title,
                published_at=published_at,
                description=(snippet.get("description") or "")[:3000],
                thumbnail_url=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                language="en",
                track_hint=track_hint,
                discovery_layer=layer,
                discovery_label=discovery_label,
                source_priority=priority,
                strict_filter=True,
                matched_person=matched_person,
            )
        )
    return items


def _search_youtube_ytdlp(
    *,
    query: str,
    limit: int,
    cutoff: datetime,
    cookies_from_browser: str = "",
    cookies_file: str = "",
    track_hint: str,
    layer: DiscoveryLayer,
    discovery_label: str,
    priority: float,
    matched_person: str = "",
) -> list[MediaItem]:
    """Zero-API-key YouTube discovery using yt-dlp filtered to recent uploads with approximate dates."""
    # sp=EgIIBA%3D%3D restricts YouTube search results to uploads from the past month.
    # Intentionally do NOT pass YouTube cookies to search listings to avoid burning/rotating session cookies.
    search_url = f"https://www.youtube.com/results?search_query={quote_plus(query)}&sp=EgIIBA%3D%3D"
    cmd = [
        "yt-dlp",
        "--flat-playlist",
        "--dump-json",
        "--playlist-end",
        str(max(limit * 2, 6)),
        "--extractor-args",
        "youtubetab:approximate_date",
        "--no-warnings",
        "--quiet",
        search_url,
    ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=25, check=False)
    except (FileNotFoundError, subprocess.TimeoutExpired) as exc:
        logger.debug("yt-dlp search unavailable/timed out for %r: %s", query, exc)
        return []

    if proc.returncode != 0 or not proc.stdout.strip():
        return []

    items: list[MediaItem] = []
    for line in proc.stdout.splitlines():
        if len(items) >= limit:
            break
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        vid = row.get("id")
        title = (row.get("title") or "").strip()
        if not vid or not title:
            continue

        # Parse upload_date (YYYYMMDD) or timestamp; never fabricate "now" for undated classics
        published_at: datetime | None = None
        if row.get("timestamp"):
            published_at = datetime.fromtimestamp(int(row["timestamp"]), tz=UTC)
        elif row.get("upload_date") and len(str(row["upload_date"])) == 8:
            try:
                published_at = datetime.strptime(str(row["upload_date"]), "%Y%m%d").replace(
                    tzinfo=UTC
                )
            except ValueError:
                published_at = None
        if published_at is None or published_at < cutoff:
            continue

        channel = row.get("channel") or row.get("uploader") or "YouTube"
        duration = int(row["duration"]) if isinstance(row.get("duration"), (int, float)) else None

        items.append(
            MediaItem(
                item_id=f"yt:{vid}",
                title=title,
                url=f"https://www.youtube.com/watch?v={vid}",
                media_format=MediaFormat.VIDEO,
                source_id=f"radar_yt_{str(row.get('channel_id') or channel)[:16]}",
                source_name=channel,
                author=channel,
                published_at=published_at,
                description=(row.get("description") or "")[:3000],
                duration_seconds=duration,
                thumbnail_url=f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg",
                language="en",
                track_hint=track_hint,
                discovery_layer=layer,
                discovery_label=discovery_label,
                source_priority=priority,
                strict_filter=True,
                matched_person=matched_person,
                external_signals={"views": row.get("view_count")} if row.get("view_count") else {},
            )
        )
    return items


def _discover_hacker_news_media(config: RuntimeConfig, http: HttpClient) -> list[MediaItem]:
    """Mine Hacker News Algolia API for high-upvote AI videos, talks, and podcasts."""
    hn_cfg = config.watchlist.community_discovery.hacker_news
    cutoff_ts = int((datetime.now(UTC) - timedelta(hours=hn_cfg.lookback_hours)).timestamp())
    allowed_domains = [d.lower() for d in hn_cfg.allowed_media_domains]
    ai_keywords = [k.lower() for k in hn_cfg.ai_relevance_keywords]

    seen_ids: set[str] = set()
    items: list[MediaItem] = []

    for q in hn_cfg.queries:
        try:
            payload = http.get_json(
                "https://hn.algolia.com/api/v1/search_by_date",
                params={
                    "query": q,
                    "tags": "story",
                    "numericFilters": f"created_at_i>{cutoff_ts},points>={hn_cfg.min_points}",
                    "hitsPerPage": 40,
                },
            )
        except Exception as exc:
            logger.warning("HN Algolia query %r failed: %s", q, exc)
            continue

        for hit in payload.get("hits") or []:
            url = (hit.get("url") or "").strip()
            title = (hit.get("title") or "").strip()
            if not url or not title:
                continue

            host = urlparse(url).netloc.lower()
            if allowed_domains and not any(dom in host for dom in allowed_domains):
                continue

            haystack = f"{title} {url}".lower()
            if ai_keywords and not any(kw in haystack for kw in ai_keywords):
                continue

            yt_id = extract_youtube_video_id(url)
            if yt_id:
                item_id = f"yt:{yt_id}"
                media_format = MediaFormat.VIDEO
                canonical_url = f"https://www.youtube.com/watch?v={yt_id}"
                thumb = f"https://i.ytimg.com/vi/{yt_id}/hqdefault.jpg"
            else:
                item_hash = hashlib.sha1(url.encode("utf-8")).hexdigest()[:16]
                item_id = f"pod:{item_hash}"
                media_format = MediaFormat.PODCAST
                canonical_url = url
                thumb = ""

            if item_id in seen_ids:
                continue
            seen_ids.add(item_id)

            points = int(hit.get("points") or 0)
            comments = int(hit.get("num_comments") or 0)
            created_ts = int(hit.get("created_at_i") or datetime.now(UTC).timestamp())

            items.append(
                MediaItem(
                    item_id=item_id,
                    title=title,
                    url=canonical_url,
                    media_format=media_format,
                    source_id="community_hn",
                    source_name=f"Hacker News ({host.replace('www.', '')})",
                    author=hit.get("author") or "HN Community",
                    published_at=datetime.fromtimestamp(created_ts, tz=UTC),
                    description=f"Discovered on Hacker News ({points} points, {comments} comments). Link: {canonical_url}",
                    thumbnail_url=thumb,
                    language="en",
                    track_hint=_infer_track_hint(haystack),
                    discovery_layer=DiscoveryLayer.COMMUNITY_HN,
                    discovery_label=f"HN 社区高赞 ({points}↑)",
                    source_priority=1.10 if points >= 150 else 1.0,
                    strict_filter=True,
                    external_signals={
                        "hn_points": points,
                        "hn_comments": comments,
                        "hn_url": f"https://news.ycombinator.com/item?id={hit.get('objectID')}",
                    },
                )
            )
    return items


def _infer_track_hint(text: str) -> str:
    infra_terms = ("cuda", "gpu", "triton", "kernel", "vllm", "sglang", "compiler", "inference", "ptx", "mlsys", "nccl")
    agent_terms = ("agent", "eval", "claude code", "coding", "poteto", "lean 4", "formal verification", "harness", "mcp")
    if any(t in text for t in infra_terms):
        return "ai_infra"
    if any(t in text for t in agent_terms):
        return "agent_eval"
    return "frontier_thought"
