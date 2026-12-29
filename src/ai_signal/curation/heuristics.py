from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from ai_signal.config import ProfileConfig, SourcesConfig
from ai_signal.models import DiscoveryLayer, MediaFormat, MediaItem


def normalize_title(title: str) -> str:
    cleaned = re.sub(r"[^a-z0-9\u4e00-\u9fff]+", " ", title.lower()).strip()
    return re.sub(r"\s+", " ", cleaned)


def deduplicate_items(items: list[MediaItem]) -> list[MediaItem]:
    """Deduplicate by canonical item_id and cross-platform title similarity (e.g. YouTube + Podcast)."""
    by_id: dict[str, MediaItem] = {}
    for item in items:
        existing = by_id.get(item.item_id)
        if existing is None:
            by_id[item.item_id] = item
        else:
            by_id[item.item_id] = _merge_duplicate(existing, item)

    # Cross-format dedup (same episode published on both YouTube and Podcast RSS)
    kept: list[MediaItem] = []
    norm_titles: list[str] = []
    for item in sorted(by_id.values(), key=lambda x: (x.source_priority, len(x.description)), reverse=True):
        nt = normalize_title(item.title)
        matched_idx: int | None = None
        for idx, prev_nt in enumerate(norm_titles):
            if not nt or not prev_nt:
                continue
            if nt == prev_nt or (len(nt) > 18 and SequenceMatcher(None, nt, prev_nt).ratio() >= 0.86):
                matched_idx = idx
                break
        if matched_idx is not None:
            kept[matched_idx] = _merge_duplicate(kept[matched_idx], item)
        else:
            kept.append(item)
            norm_titles.append(nt)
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
    chosen.external_signals = {**secondary.external_signals, **chosen.external_signals}
    return chosen


def stage0_filter_and_rank(
    items: list[MediaItem],
    profile: ProfileConfig,
    sources: SourcesConfig,
    seen_ledger: dict[str, dict[str, Any]],
) -> tuple[list[MediaItem], list[tuple[MediaItem, str]]]:
    """Zero-cost Stage 0 gate: dedup, duration floor, user blocks, and hard anti-news rejection."""
    deduped = deduplicate_items(items)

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

    passed: list[tuple[float, MediaItem]] = []
    rejected: list[tuple[MediaItem, str]] = []

    for item in deduped:
        # 1. Already published or already checked/rejected
        if item.item_id in seen_ledger:
            rejected.append((item, f"already_{seen_ledger[item.item_id].get('status', 'seen')}"))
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
        pre_score = item.source_priority * 5.0

        # VIP person boost
        if item.matched_person:
            pre_score += 1.6

        # Boost keywords match
        boost_hits = sum(1 for kw in boost_keywords if kw in haystack)
        pre_score += min(2.0, boost_hits * 0.55)

        # Duration depth sweet spot (20 min - 3 hours)
        if item.duration_seconds:
            if 1200 <= item.duration_seconds <= 10800:
                pre_score += 0.8
            elif item.duration_seconds > 10800:
                pre_score += 0.5

        # Community upvote signal (HN)
        hn_points = int(item.external_signals.get("hn_points") or 0)
        if hn_points >= 150:
            pre_score += 1.2
        elif hn_points >= 60:
            pre_score += 0.6

        # Soft newsy penalty (doesn't auto-kill, just lowers priority unless deep content compensates)
        penalty_hits = sum(1 for kw in soft_penalties if kw in title_lower)
        pre_score -= min(2.5, penalty_hits * 0.65)

        passed.append((pre_score, item))

    passed.sort(key=lambda pair: (pair[0], pair[1].published_at), reverse=True)
    capped = [item for _, item in passed[: profile.selection.max_stage1_candidates]]
    return capped, rejected
