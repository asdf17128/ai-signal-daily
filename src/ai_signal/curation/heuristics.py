from __future__ import annotations

import re
from datetime import UTC, datetime
from difflib import SequenceMatcher
from typing import Any

from ai_signal.config import ProfileConfig, SourcesConfig
from ai_signal.models import DiscoveryLayer, MediaFormat, MediaItem

STOP_TITLE_TOKENS = {
    "podcast",
    "episode",
    "interview",
    "talk",
    "lecture",
    "video",
    "with",
    "about",
    "from",
    "that",
    "this",
    "what",
    "when",
    "your",
    "their",
    "into",
    "have",
    "will",
    "future",
    "full",
    "official",
}


def normalize_title(title: str) -> str:
    # Strip trailing "| Channel Name" or "— Channel" suffixes that break cross-platform dedup
    base = re.split(r"\s+\|\s+", title, maxsplit=1)[0]
    cleaned = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", base.lower()).strip()
    return re.sub(r"\s+", " ", cleaned)


def titles_are_duplicate(title_a: str, title_b: str) -> bool:
    """Detect same episode across YouTube / Podcast RSS / previous digests despite prefix/suffix differences."""
    na = normalize_title(title_a)
    nb = normalize_title(title_b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    if min(len(na), len(nb)) > 18 and SequenceMatcher(None, na, nb).ratio() >= 0.80:
        return True
    ta = {tok for tok in na.split() if len(tok) >= 4 and tok not in STOP_TITLE_TOKENS}
    tb = {tok for tok in nb.split() if len(tok) >= 4 and tok not in STOP_TITLE_TOKENS}
    if len(ta) >= 4 and len(tb) >= 4:
        shared = len(ta & tb)
        containment = shared / min(len(ta), len(tb))
        if shared >= 4 and containment >= 0.72:
            return True
    return False


def deduplicate_items(items: list[MediaItem]) -> list[MediaItem]:
    """Deduplicate by canonical item_id and cross-platform title similarity (e.g. YouTube + Podcast)."""
    by_id: dict[str, MediaItem] = {}
    for item in items:
        existing = by_id.get(item.item_id)
        if existing is None:
            by_id[item.item_id] = item
        else:
            by_id[item.item_id] = _merge_duplicate(existing, item)

    # Cross-format dedup (same episode published on both YouTube and Podcast RSS), preferring Curated Feed first
    kept: list[MediaItem] = []
    for item in sorted(
        by_id.values(),
        key=lambda x: (
            1 if x.discovery_layer == DiscoveryLayer.CURATED_FEED else 0,
            x.source_priority,
            len(x.description),
        ),
        reverse=True,
    ):
        matched_idx: int | None = None
        for idx, prev_item in enumerate(kept):
            if titles_are_duplicate(item.title, prev_item.title):
                matched_idx = idx
                break
        if matched_idx is not None:
            kept[matched_idx] = _merge_duplicate(kept[matched_idx], item)
        else:
            kept.append(item)
    return kept


def _merge_duplicate(primary: MediaItem, secondary: MediaItem) -> MediaItem:
    """Keep the richer record while preserving video captions / podcast transcript URLs / radar boosts."""
    # Prefer curated feed over radar if same item_id, unless radar carries matched_person
    chosen = primary.model_copy(deep=True)
    if secondary.media_format == MediaFormat.VIDEO and primary.media_format == MediaFormat.PODCAST:
        # Keep video URL if primary lacked a transcript_url (YouTube captions are very reliable)
        if not primary.transcript_url:
            chosen = secondary.model_copy(deep=True)
            secondary = primary

    if not chosen.description and secondary.description:
        chosen.description = secondary.description
    elif len(secondary.description) > len(chosen.description) + 300:
        chosen.description = secondary.description
    if not chosen.duration_seconds and secondary.duration_seconds:
        chosen.duration_seconds = secondary.duration_seconds
    if not chosen.thumbnail_url and secondary.thumbnail_url:
        chosen.thumbnail_url = secondary.thumbnail_url
    if not chosen.transcript_url and secondary.transcript_url:
        chosen.transcript_url = secondary.transcript_url
    if not chosen.audio_url and secondary.audio_url:
        chosen.audio_url = secondary.audio_url
    if not chosen.matched_person and secondary.matched_person:
        chosen.matched_person = secondary.matched_person
        chosen.discovery_layer = DiscoveryLayer.PEOPLE_RADAR
        chosen.discovery_label = secondary.discovery_label
    chosen.source_priority = max(chosen.source_priority, secondary.source_priority)
    prev_mentions = int(primary.external_signals.get("cross_source_mentions") or 1)
    sec_mentions = int(secondary.external_signals.get("cross_source_mentions") or 1)
    is_distinct_origin = (
        primary.source_id != secondary.source_id
        or primary.discovery_layer != secondary.discovery_layer
        or primary.media_format != secondary.media_format
    )
    chosen.external_signals = {**secondary.external_signals, **chosen.external_signals}
    chosen.external_signals["cross_source_mentions"] = (
        prev_mentions + sec_mentions if is_distinct_origin else max(prev_mentions, sec_mentions)
    )
    return chosen


OLD_YEAR_CONTEXT_RE = re.compile(
    r"(?:[\(\[\|]\s*(201\d|202\d)\s*[\)\]]|\b(?:recorded in|from|filmed in|neurips|icml|iclr|acl|emnlp|cvpr|osdi|sosp|cs\d{3}[a-z]?)\s+(201\d|202\d)\b)",
    re.IGNORECASE,
)


def detect_stale_content(
    item: MediaItem,
    *,
    reference_date: datetime,
    max_age_days: int = 30,
) -> str | None:
    """Reject content older than max_age_days or re-uploads explicitly stamped with a years-old recording year."""
    pub = item.published_at
    if pub.tzinfo is None:
        pub = pub.replace(tzinfo=UTC)
    age_days = (reference_date - pub).total_seconds() / 86400.0
    if age_days > max_age_days:
        return f"too_old:{int(age_days)}d>{max_age_days}d"

    stale_cutoff_year = reference_date.year - 2
    cur_year_str = str(reference_date.year)
    prev_year_str = str(reference_date.year - 1)
    snippet = f"{item.title} {item.description[:350]}"
    # Allow comparative retrospectives like "From 2023 to 2026" that explicitly mention current/prior year in title
    if cur_year_str in item.title or prev_year_str in item.title:
        return None
    for match in OLD_YEAR_CONTEXT_RE.finditer(snippet):
        yr_str = match.group(1) or match.group(2)
        if yr_str and int(yr_str) <= stale_cutoff_year:
            return f"stale_recording_year:{yr_str}"
    return None


def stage0_filter_and_rank(
    items: list[MediaItem],
    profile: ProfileConfig,
    sources: SourcesConfig,
    seen_ledger: dict[str, dict[str, Any]],
    backlog_ids: set[str] | None = None,
    reference_date: datetime | None = None,
) -> tuple[list[MediaItem], list[tuple[MediaItem, str]]]:
    """Zero-cost Stage 0 gate: dedup, freshness, duration floor, user blocks, and hard anti-news rejection."""
    deduped = deduplicate_items(items)
    backlog_id_set = backlog_ids or set()
    ref_dt = reference_date or datetime.now(UTC)
    max_age_days = profile.selection.max_content_age_days

    # Build source min_duration lookup
    source_min_dur: dict[str, int] = {}
    for s in sources.youtube_channels:
        if s.min_duration_seconds is not None:
            source_min_dur[s.id] = s.min_duration_seconds
    for s in sources.podcasts:
        if s.min_duration_seconds is not None:
            source_min_dur[s.id] = s.min_duration_seconds

    hard_patterns = [re.compile(pat) for pat in profile.anti_news.hard_reject_patterns]
    blocked_channels = {c.lower() for c in profile.user_feedback.blocked_channels}
    blocked_keywords = [k.lower() for k in profile.user_feedback.blocked_keywords]
    boost_keywords = [k.lower() for k in profile.user_feedback.boost_keywords]
    soft_penalties = [k.lower() for k in profile.anti_news.soft_penalty_keywords]

    published_titles = [
        str(meta.get("title") or "")
        for meta in seen_ledger.values()
        if meta.get("status") == "published" and meta.get("title")
    ]

    passed: list[tuple[float, MediaItem]] = []
    rejected: list[tuple[MediaItem, str]] = []

    for item in deduped:
        # 1. Already published, checked/rejected, or waiting in evaluated backlog pool
        if item.item_id in seen_ledger:
            rejected.append((item, f"already_{seen_ledger[item.item_id].get('status', 'seen')}"))
            continue
        if item.item_id in backlog_id_set:
            rejected.append((item, "already_in_backlog"))
            continue
        if any(titles_are_duplicate(item.title, pt) for pt in published_titles):
            rejected.append((item, "already_published_cross_platform"))
            continue

        # 2. User blocklists
        if item.source_name.lower() in blocked_channels or item.author.lower() in blocked_channels:
            rejected.append((item, "blocked_channel"))
            continue

        title_lower = item.title.lower()
        haystack = f"{item.title} {item.description[:600]}".lower()

        if any(kw in haystack for kw in blocked_keywords):
            rejected.append((item, "blocked_keyword"))
            continue

        # 2.5 Strict recency / anti-old-content gate (never let years-old talks sneak in)
        stale_reason = detect_stale_content(item, reference_date=ref_dt, max_age_days=max_age_days)
        if stale_reason:
            rejected.append((item, stale_reason))
            continue

        # 3. Shorts & Duration floor
        if item.external_signals.get("is_short"):
            rejected.append((item, "youtube_short"))
            continue

        min_dur = source_min_dur.get(item.source_id, profile.selection.min_duration_seconds)
        if item.duration_seconds is not None and item.duration_seconds < min_dur:
            rejected.append((item, f"too_short:{item.duration_seconds}s<{min_dur}s"))
            continue

        # 4. Hard anti-news / clickbait / gossip filter
        hard_hit = next((p.pattern for p in hard_patterns if p.search(item.title)), None)
        if hard_hit:
            rejected.append((item, f"anti_news_hard_reject:{hard_hit[:40]}"))
            continue

        # 5. Heuristic pre-ranking score for Stage 1 ordering
        # Verified Layer 1 curated feeds get strong priority so unverified radar re-uploads cannot crowd them out
        pre_score = item.source_priority * 5.0
        if item.discovery_layer == DiscoveryLayer.CURATED_FEED:
            pre_score += 2.4
            if item.transcript_url:
                pre_score += 0.8
        elif item.discovery_layer == DiscoveryLayer.COMMUNITY_HN:
            pre_score += 0.6

        # VIP person boost (modest for unverified radar hits so they don't eclipse curated feeds)
        if item.matched_person:
            pre_score += 0.9 if item.discovery_layer == DiscoveryLayer.CURATED_FEED else 0.55

        # Boost keywords match
        boost_hits = sum(1 for kw in boost_keywords if kw in haystack)
        pre_score += min(2.0, boost_hits * 0.55)

        # Duration depth sweet spot (20 min - 3 hours)
        if item.duration_seconds:
            if 1200 <= item.duration_seconds <= 10800:
                pre_score += 0.8
            elif item.duration_seconds > 10800:
                pre_score += 0.5

        # Community discussion & cross-platform resonance signals (HN, YouTube views, multi-source)
        hn_points = int(item.external_signals.get("hn_points") or 0)
        if hn_points >= 150:
            pre_score += 1.4
        elif hn_points >= 50:
            pre_score += 0.8
        elif hn_points >= 15:
            pre_score += 0.35

        cross_mentions = int(item.external_signals.get("cross_source_mentions") or 1)
        if cross_mentions >= 2:
            pre_score += min(1.2, 0.6 * (cross_mentions - 1))

        views_raw = item.external_signals.get("views")
        if isinstance(views_raw, (int, float)):
            views = int(views_raw)
            if views >= 20_000:
                pre_score += 0.9
            elif views >= 5_000:
                pre_score += 0.45
            elif views < 500 and item.discovery_layer != DiscoveryLayer.CURATED_FEED:
                # Penalize obscure, zero-discussion unverified radar uploads
                pre_score -= 1.8

        # Soft newsy penalty (doesn't auto-kill, just lowers priority unless deep content compensates)
        penalty_hits = sum(1 for kw in soft_penalties if kw in title_lower)
        pre_score -= min(2.5, penalty_hits * 0.65)

        passed.append((pre_score, item))

    passed.sort(key=lambda pair: (pair[0], pair[1].published_at), reverse=True)
    capped = [item for _, item in passed[: profile.selection.max_stage1_candidates]]
    return capped, rejected
