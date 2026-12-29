from __future__ import annotations

import logging
from collections import Counter
from datetime import UTC, datetime

from ai_signal.config import ProfileConfig, RuntimeConfig
from ai_signal.curation.heuristics import stage0_filter_and_rank
from ai_signal.curation.llm_client import UnifiedLLMClient
from ai_signal.curation.prompts import (
    OVERVIEW_SYSTEM_PROMPT,
    STAGE1_SYSTEM_PROMPT,
    STAGE2_SYSTEM_PROMPT,
    build_editorial_overview_prompt,
    build_stage1_triage_prompt,
    build_stage2_deep_eval_prompt,
)
from ai_signal.ingestion.http_client import HttpClient
from ai_signal.ingestion.podcast import fetch_podcast_source
from ai_signal.ingestion.radar import discover_via_radar
from ai_signal.ingestion.transcripts import fetch_transcript_bundle, timestamp_to_seconds
from ai_signal.ingestion.youtube import enrich_youtube_duration, fetch_youtube_channel
from ai_signal.models import (
    ChapterMarker,
    CuratedEntry,
    DailyDigest,
    MediaFormat,
    MediaItem,
    PipelineStats,
    RubricScores,
    TriageDecision,
)
from ai_signal.storage import StateStore

logger = logging.getLogger(__name__)


def run_curation_pipeline(
    config: RuntimeConfig,
    store: StateStore,
    *,
    target_date: str | None = None,
    use_llm: bool = True,
    skip_radar: bool = False,
) -> DailyDigest:
    """Execute the full ingestion -> Stage 0 -> Stage 1 -> Transcript -> Stage 2 -> Top-10 pipeline."""
    digest_date = target_date or datetime.now(UTC).strftime("%Y-%m-%d")
    stats = PipelineStats(
        llm_provider=config.llm_provider if use_llm else "heuristic_fallback",
        llm_model=config.llm_model if use_llm else "none",
    )

    resolver_cache = store.load_resolver_cache()
    raw_items: list[MediaItem] = []

    with HttpClient() as http:
        # 1. Layer 1: Curated YouTube channels
        for yt_src in config.sources.youtube_channels:
            if not yt_src.enabled:
                continue
            fetched = fetch_youtube_channel(
                yt_src,
                http,
                resolver_cache["youtube_handles"],
                lookback_hours=config.profile.selection.lookback_hours,
            )
            logger.info("YouTube %-26s -> %d items", yt_src.name, len(fetched))
            raw_items.extend(fetched)

        # 2. Layer 1: Curated Podcasts
        for pod_src in config.sources.podcasts:
            if not pod_src.enabled:
                continue
            fetched = fetch_podcast_source(
                pod_src,
                http,
                resolver_cache["apple_podcasts"],
                lookback_hours=config.profile.selection.lookback_hours,
            )
            logger.info("Podcast %-26s -> %d items", pod_src.name, len(fetched))
            raw_items.extend(fetched)

        store.save_resolver_cache(resolver_cache)

        # 3. Layer 2 & 3: People Radar, Frontier Topic Radar & Hacker News discovery
        if not skip_radar:
            radar_items = discover_via_radar(config, http)
            logger.info("Radar & Community discovery  -> %d items", len(radar_items))
            raw_items.extend(radar_items)

        stats.ingested_total = len(raw_items)

        # 4. Stage 0: Zero-cost heuristics, dedup, duration & anti-news hard gating
        seen_ledger = store.load_seen()
        stage0_candidates, stage0_rejected = stage0_filter_and_rank(
            raw_items, config.profile, config.sources, seen_ledger
        )

        # Best-effort YouTube duration enrichment for top candidates so Shorts/teasers are caught
        enriched_candidates: list[MediaItem] = []
        source_min_dur = {
            s.id: s.min_duration_seconds
            for s in config.sources.youtube_channels
            if s.min_duration_seconds is not None
        }
        for item in stage0_candidates:
            if item.media_format == MediaFormat.VIDEO and item.duration_seconds is None:
                enrich_youtube_duration(item, http)
                min_dur = source_min_dur.get(
                    item.source_id, config.profile.selection.min_duration_seconds
                )
                if item.duration_seconds is not None and item.duration_seconds < min_dur:
                    stage0_rejected.append((item, f"too_short_after_enrich:{item.duration_seconds}s"))
                    continue
            enriched_candidates.append(item)

        stats.after_stage0_heuristics = len(enriched_candidates)
        logger.info(
            "Stage 0 complete: %d ingested -> %d candidates (%d rejected)",
            stats.ingested_total,
            len(enriched_candidates),
            len(stage0_rejected),
        )

        # 5. Stage 1: Anti-news triage
        llm_client: UnifiedLLMClient | None = None
        if use_llm and config.llm_api_key:
            llm_client = UnifiedLLMClient(
                provider=config.llm_provider,
                api_key=config.llm_api_key,
                model=config.llm_model,
                base_url=config.llm_base_url,
            )
        elif use_llm:
            logger.warning("LLM_API_KEY missing; falling back to deterministic heuristic mode.")

        try:
            survivors = _run_stage1_triage(
                enriched_candidates, config, llm_client, store, digest_date
            )
            stats.after_stage1_triage = len(survivors)

            # 6. Fetch transcripts for Stage 1 survivors
            max_deep = config.profile.selection.max_stage2_deep_eval
            deep_targets = survivors[:max_deep]
            transcript_hits = 0
            for item in deep_targets:
                bundle = fetch_transcript_bundle(item, http)
                item.transcript = bundle
                if bundle.source not in ("none", "show_notes"):
                    transcript_hits += 1
            stats.transcripts_fetched = transcript_hits

            # 7. Stage 2: Deep transcript rubric evaluation & Chinese briefing synthesis
            newly_evaluated = _run_stage2_deep_eval(
                deep_targets, config, llm_client, store, digest_date
            )
            stats.stage2_evaluated = len(newly_evaluated)

            # 8. Merge with rolling unseen high-signal backlog pool (quality floor guarantee!)
            backlog_entries = store.load_backlog(
                max_age_days=config.profile.selection.backlog_max_age_days
            )
            published_ids = {
                iid for iid, meta in seen_ledger.items() if meta.get("status") == "published"
            }

            pool_by_id: dict[str, CuratedEntry] = {}
            for entry in backlog_entries + newly_evaluated:
                if entry.item_id in published_ids:
                    continue
                if entry.composite_score < config.profile.selection.min_composite_score:
                    continue
                prev = pool_by_id.get(entry.item_id)
                if prev is None or entry.composite_score > prev.composite_score:
                    pool_by_id[entry.item_id] = entry

            pool = list(pool_by_id.values())
            stats.backlog_pool_size = len(pool)

            # 9. Diversity-aware Top-N selection
            selected = select_daily_top_n(pool, config.profile)
            stats.selected_count = len(selected)

            selected_ids = {e.item_id for e in selected}
            remaining_backlog = [e for e in pool if e.item_id not in selected_ids]
            store.save_backlog(remaining_backlog)

            # 10. Editorial overview
            overview = _generate_editorial_overview(selected, digest_date, llm_client)

            if llm_client:
                stats.prompt_tokens = llm_client.usage.prompt_tokens
                stats.completion_tokens = llm_client.usage.completion_tokens
        finally:
            if llm_client:
                llm_client.close()

    issue_num = store.next_issue_number(digest_date)
    digest = DailyDigest(
        date=digest_date,
        issue_number=issue_num,
        editorial_overview=overview,
        entries=selected,
        stats=stats,
    )
    store.save_digest(digest)
    if selected:
        store.mark_published(selected, digest_date)
    return digest


def _run_stage1_triage(
    candidates: list[MediaItem],
    config: RuntimeConfig,
    llm: UnifiedLLMClient | None,
    store: StateStore,
    digest_date: str,
) -> list[MediaItem]:
    if not candidates:
        return []

    if llm is None:
        return candidates[: config.profile.selection.max_stage2_deep_eval]

    by_id = {c.item_id: c for c in candidates}
    kept_pairs: list[tuple[float, MediaItem]] = []
    batch_size = 15

    for idx in range(0, len(candidates), batch_size):
        batch = candidates[idx : idx + batch_size]
        prompt = build_stage1_triage_prompt(batch, config.profile)
        try:
            res = llm.complete_json(
                system_prompt=STAGE1_SYSTEM_PROMPT,
                user_prompt=prompt,
                model_override=config.llm_triage_model,
                temperature=0.1,
            )
            raw_decisions = res.get("decisions") or []
        except Exception as exc:
            logger.error("Stage 1 LLM batch failed (%s); preserving batch cautiously.", exc)
            for item in batch:
                kept_pairs.append((7.5, item))
            continue

        seen_in_resp: set[str] = set()
        for row in raw_decisions:
            try:
                dec = TriageDecision.model_validate(row)
            except Exception:
                continue
            item = by_id.get(dec.item_id)
            if item is None:
                continue
            seen_in_resp.add(dec.item_id)
            if dec.track in config.profile.tracks:
                item.track_hint = dec.track
            if dec.keep and not dec.is_news_or_hype and dec.preliminary_score >= 6.5:
                kept_pairs.append((dec.preliminary_score, item))
            else:
                store.mark_rejected(
                    item.item_id,
                    item.title,
                    dec.reason or "stage1_filtered",
                    digest_date,
                )

        # Preserve any item omitted by LLM formatting quirks
        for item in batch:
            if item.item_id not in seen_in_resp:
                kept_pairs.append((7.0, item))

    kept_pairs.sort(key=lambda pair: (pair[0], pair[1].source_priority), reverse=True)
    return [item for _, item in kept_pairs]


def _run_stage2_deep_eval(
    items: list[MediaItem],
    config: RuntimeConfig,
    llm: UnifiedLLMClient | None,
    store: StateStore,
    digest_date: str,
) -> list[CuratedEntry]:
    evaluated: list[CuratedEntry] = []
    weights = config.profile.rubric_weights
    tracks = config.profile.tracks

    for item in items:
        if llm is None:
            entry = _heuristic_fallback_entry(item, config.profile)
            evaluated.append(entry)
            continue

        prompt = build_stage2_deep_eval_prompt(item, config.profile)
        try:
            data = llm.complete_json(
                system_prompt=STAGE2_SYSTEM_PROMPT,
                user_prompt=prompt,
                temperature=0.2,
            )
        except Exception as exc:
            logger.warning("Stage 2 LLM eval failed for %s: %s", item.item_id, exc)
            continue

        if data.get("is_news_or_hype") is True:
            store.mark_rejected(item.item_id, item.title, "stage2_news_or_hype", digest_date)
            continue

        try:
            rubric = RubricScores.model_validate(data.get("rubric") or {})
        except Exception as exc:
            logger.warning("Invalid rubric JSON for %s: %s", item.item_id, exc)
            continue

        track = str(data.get("track") or item.track_hint)
        if track not in tracks:
            track = item.track_hint if item.track_hint in tracks else next(iter(tracks))
        track_cfg = tracks[track]

        composite = rubric.weighted_average(weights)
        # Apply gentle editorial boost for VIP radar person matches (capped at 9.9)
        if item.matched_person:
            composite = min(9.9, round(composite + 0.15, 2))

        if composite < config.profile.selection.min_composite_score:
            store.mark_rejected(
                item.item_id,
                item.title,
                f"below_quality_floor:{composite}",
                digest_date,
            )
            continue

        chapters = _parse_llm_chapters(data.get("chapters"), item)

        evaluated.append(
            CuratedEntry(
                item_id=item.item_id,
                track=track,
                track_label=track_cfg.label,
                media_format=item.media_format,
                language=item.language,
                original_title=item.title,
                zh_title=str(data.get("zh_title") or item.title)[:80],
                one_line_thesis=str(data.get("one_line_thesis") or "")[:200],
                why_not_news=str(data.get("why_not_news") or "")[:360],
                key_insights=[str(x) for x in (data.get("key_insights") or [])[:5]],
                rd_takeaways=[str(x) for x in (data.get("rd_takeaways") or [])[:4]],
                target_audience=str(data.get("target_audience") or ""),
                notable_quote=str(data.get("notable_quote") or ""),
                chapters=chapters,
                tags=[str(x) for x in (data.get("tags") or [])[:6]],
                rubric=rubric,
                composite_score=composite,
                url=item.url,
                source_name=item.source_name,
                author=item.author,
                published_at=item.published_at,
                duration_seconds=item.duration_seconds,
                thumbnail_url=item.thumbnail_url,
                discovery_layer=item.discovery_layer,
                discovery_label=item.discovery_label,
                matched_person=item.matched_person,
                transcript_source=item.transcript.source if item.transcript else "show_notes",
                transcript_words=item.transcript.word_count if item.transcript else 0,
            )
        )

    return evaluated


def select_daily_top_n(pool: list[CuratedEntry], profile: ProfileConfig) -> list[CuratedEntry]:
    """Select up to daily_target items balancing quality, track diversity, source caps, and freshness."""
    sel_cfg = profile.selection
    tracks = profile.tracks
    now = datetime.now(UTC)

    def effective_rank_key(entry: CuratedEntry) -> float:
        pub = entry.published_at
        if pub.tzinfo is None:
            pub = pub.replace(tzinfo=UTC)
        age_hours = max(0.0, (now - pub).total_seconds() / 3600.0)
        freshness_bonus = 0.25 if age_hours <= 48 else (0.12 if age_hours <= 168 else 0.0)
        track_weight = tracks[entry.track].weight if entry.track in tracks else 1.0
        return entry.composite_score * track_weight + freshness_bonus

    ranked = sorted(
        [e for e in pool if e.composite_score >= sel_cfg.min_composite_score],
        key=effective_rank_key,
        reverse=True,
    )

    selected: list[CuratedEntry] = []
    selected_ids: set[str] = set()
    track_counts: Counter[str] = Counter()
    source_counts: Counter[str] = Counter()
    person_counts: Counter[str] = Counter()
    zh_count = 0

    def can_pick(entry: CuratedEntry, *, enforce_track_max: bool = True) -> bool:
        nonlocal zh_count
        if entry.item_id in selected_ids:
            return False
        if source_counts[entry.source_name] >= sel_cfg.max_per_source:
            return False
        if entry.matched_person and person_counts[entry.matched_person] >= sel_cfg.max_per_person:
            return False
        if entry.language == "zh" and zh_count >= sel_cfg.max_chinese_items:
            return False
        if enforce_track_max and entry.track in tracks:
            if track_counts[entry.track] >= tracks[entry.track].max_items:
                return False
        return True

    def pick(entry: CuratedEntry) -> None:
        nonlocal zh_count
        selected.append(entry)
        selected_ids.add(entry.item_id)
        track_counts[entry.track] += 1
        source_counts[entry.source_name] += 1
        if entry.matched_person:
            person_counts[entry.matched_person] += 1
        if entry.language == "zh":
            zh_count += 1

    # Pass 1: Satisfy minimum quota per focus track (ensuring balanced Infra / Agent / Frontier mix)
    for track_id, track_cfg in tracks.items():
        for entry in ranked:
            if len(selected) >= sel_cfg.daily_target or track_counts[track_id] >= track_cfg.min_items:
                break
            if entry.track == track_id and can_pick(entry, enforce_track_max=True):
                pick(entry)

    # Pass 2: Fill remaining slots by overall rank respecting track max caps
    for entry in ranked:
        if len(selected) >= sel_cfg.daily_target:
            break
        if can_pick(entry, enforce_track_max=True):
            pick(entry)

    # Pass 3: If still under daily_target because one track had an extraordinary day, relax track max
    if len(selected) < sel_cfg.daily_target:
        for entry in ranked:
            if len(selected) >= sel_cfg.daily_target:
                break
            if can_pick(entry, enforce_track_max=False):
                pick(entry)

    # Final display order: highest composite_score first, with clean 1..N rank numbers
    selected.sort(key=lambda e: (e.composite_score, e.published_at), reverse=True)
    result: list[CuratedEntry] = []
    for idx, entry in enumerate(selected, start=1):
        result.append(entry.model_copy(update={"rank": idx}))
    return result


def _parse_llm_chapters(raw: object, item: MediaItem) -> list[ChapterMarker]:
    chapters: list[ChapterMarker] = []
    if isinstance(raw, list):
        for row in raw[:6]:
            if not isinstance(row, dict):
                continue
            ts = str(row.get("timestamp") or "").strip()
            title = str(row.get("title") or "").strip()
            if not ts or not title:
                continue
            secs = row.get("seconds")
            try:
                sec_int = int(secs) if secs is not None else timestamp_to_seconds(ts)
            except (ValueError, TypeError):
                sec_int = timestamp_to_seconds(ts)
            chapters.append(ChapterMarker(timestamp=ts, seconds=max(0, sec_int), title=title))
    if not chapters and item.transcript and item.transcript.chapters:
        return item.transcript.chapters[:5]
    return chapters


def _generate_editorial_overview(
    selected: list[CuratedEntry], date_str: str, llm: UnifiedLLMClient | None
) -> str:
    if not selected:
        return "今日候选池中暂无达到质量底线（≥7.2 分）的深度内容，坚持宁缺毋滥原则，未填充短期新闻。"
    if llm is None:
        tracks_summary = "、".join(sorted({e.track_label for e in selected}))
        return (
            f"今日共遴选 {len(selected)} 条高信噪比深度内容，覆盖 {tracks_summary}。"
            f"均已过滤短期发版快讯与标题党，聚焦可沉淀为长期研发能力的原理与一线工程实战。"
        )
    try:
        res = llm.complete_json(
            system_prompt=OVERVIEW_SYSTEM_PROMPT,
            user_prompt=build_editorial_overview_prompt(selected, date_str),
            temperature=0.3,
        )
        text = str(res.get("editorial_overview") or "").strip()
        if text:
            return text
    except Exception as exc:
        logger.warning("Overview generation failed: %s", exc)
    return f"今日共精选 {len(selected)} 条高密度 AI 前沿视频与播客，围绕底层系统、Agent 工程与第一性原理思考展开。"


def _heuristic_fallback_entry(item: MediaItem, profile: ProfileConfig) -> CuratedEntry:
    """Offline / --no-llm deterministic entry builder for testing and local verification."""
    track = item.track_hint if item.track_hint in profile.tracks else next(iter(profile.tracks))
    base = min(9.2, max(7.4, 7.2 + (item.source_priority - 1.0) * 3.0))
    rubric = RubricScores(
        rd_nourishment=round(base, 1),
        frontier_depth=round(base, 1),
        first_principles=round(max(7.2, base - 0.2), 1),
        longevity=round(base, 1),
        signal_density=round(max(7.2, base - 0.1), 1),
    )
    composite = rubric.weighted_average(profile.rubric_weights)
    return CuratedEntry(
        item_id=item.item_id,
        track=track,
        track_label=profile.tracks[track].label,
        media_format=item.media_format,
        language=item.language,
        original_title=item.title,
        zh_title=item.title,
        one_line_thesis=item.description[:140].replace("\n", " ") or item.title,
        why_not_news="通过高信噪比信源与去新闻化规则筛选（离线启发式模式，配置 LLM_API_KEY 后将生成基于完整字幕的深度中文剖析）。",
        key_insights=[item.description[:180].replace("\n", " ") or "来自精选高密度 AI 研发频道。"],
        rd_takeaways=["配置 LLM_API_KEY 后将自动提取可迁移的研发方法论与章节时间戳。"],
        target_audience="AI 研发工程师与前沿技术研究者",
        chapters=item.transcript.chapters[:4] if item.transcript else [],
        tags=[profile.tracks[track].short_label, item.media_format.value],
        rubric=rubric,
        composite_score=composite,
        url=item.url,
        source_name=item.source_name,
        author=item.author,
        published_at=item.published_at,
        duration_seconds=item.duration_seconds,
        thumbnail_url=item.thumbnail_url,
        discovery_layer=item.discovery_layer,
        discovery_label=item.discovery_label,
        matched_person=item.matched_person,
        transcript_source=item.transcript.source if item.transcript else "show_notes",
        transcript_words=item.transcript.word_count if item.transcript else 0,
    )
