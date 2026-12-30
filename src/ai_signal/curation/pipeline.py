from __future__ import annotations

import hashlib
import logging
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path

from ai_signal.config import ProfileConfig, RuntimeConfig
from ai_signal.curation.heuristics import (
    detect_stale_content,
    stage0_filter_and_rank,
    titles_are_duplicate,
)
from ai_signal.curation.llm_client import UnifiedLLMClient
from ai_signal.curation.prompts import (
    DAILY_NEWS_SYSTEM_PROMPT,
    DE_AI_REWRITE_SYSTEM_PROMPT,
    OVERVIEW_SYSTEM_PROMPT,
    PAPER_DOSSIER_SYSTEM_PROMPT,
    STAGE1_SYSTEM_PROMPT,
    STAGE2_SYSTEM_PROMPT,
    STAGE3_STUDY_DOSSIER_SYSTEM_PROMPT,
    build_daily_news_prompt,
    build_editorial_overview_prompt,
    build_paper_eval_and_dossier_prompt,
    build_stage1_triage_prompt,
    build_stage2_deep_eval_prompt,
    build_stage3_study_dossier_prompt,
)
from ai_signal.ingestion.http_client import HttpClient
from ai_signal.ingestion.news import fetch_daily_ai_news_candidates
from ai_signal.ingestion.papers import fetch_hot_papers, fetch_paper_full_text
from ai_signal.ingestion.podcast import fetch_podcast_source
from ai_signal.ingestion.radar import discover_via_radar
from ai_signal.ingestion.signals import enrich_community_and_citation_signals
from ai_signal.ingestion.transcripts import (
    fetch_transcript_bundle,
    sample_study_text,
    timestamp_to_seconds,
)
from ai_signal.ingestion.youtube import enrich_youtube_duration, fetch_youtube_channel
from ai_signal.models import (
    ChapterMarker,
    CitedReference,
    CommunitySignals,
    ConceptComparison,
    CuratedEntry,
    DailyDigest,
    DeepDiveModule,
    DiscoveryLayer,
    MasteryQuestion,
    MediaFormat,
    MediaItem,
    NewsBriefItem,
    PipelineStats,
    RubricScores,
    StudyDossier,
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
        # 1 & 2. Layer 1: Curated YouTube channels & Podcasts fetched sequentially (stable & rate-limit friendly)
        lookback_hours = config.profile.selection.lookback_hours
        for yt_src in config.sources.youtube_channels:
            if not yt_src.enabled:
                continue
            fetched = fetch_youtube_channel(
                yt_src,
                http,
                resolver_cache["youtube_handles"],
                lookback_hours=lookback_hours,
                youtube_api_key=config.youtube_api_key,
                cookies_from_browser=config.ytdlp_cookies_from_browser,
                cookies_file=config.ytdlp_cookies_file,
            )
            logger.info("YouTube %-26s -> %d items", yt_src.name, len(fetched))
            raw_items.extend(fetched)

        for pod_src in config.sources.podcasts:
            if not pod_src.enabled:
                continue
            fetched = fetch_podcast_source(
                pod_src,
                http,
                resolver_cache["apple_podcasts"],
                lookback_hours=lookback_hours,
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
        backlog_entries = store.load_backlog(
            max_age_days=config.profile.selection.backlog_max_age_days
        )
        backlog_ids = {e.item_id for e in backlog_entries}
        stage0_candidates, stage0_rejected = stage0_filter_and_rank(
            raw_items,
            config.profile,
            config.sources,
            seen_ledger,
            backlog_ids=backlog_ids,
        )

        # Best-effort YouTube duration/stats/real-date enrichment sequentially without bursting
        ref_dt = datetime.now(UTC)
        max_age_days = config.profile.selection.max_content_age_days
        source_min_dur = {
            s.id: s.min_duration_seconds
            for s in config.sources.youtube_channels
            if s.min_duration_seconds is not None
        }
        enriched_candidates: list[MediaItem] = []
        for item in stage0_candidates:
            if item.media_format == MediaFormat.VIDEO:
                enrich_youtube_duration(item, http)
                min_dur = source_min_dur.get(
                    item.source_id, config.profile.selection.min_duration_seconds
                )
                if item.duration_seconds is not None and item.duration_seconds < min_dur:
                    stage0_rejected.append((item, f"too_short_after_enrich:{item.duration_seconds}s"))
                    continue
                stale_after = detect_stale_content(
                    item, reference_date=ref_dt, max_age_days=max_age_days
                )
                if stale_after:
                    stage0_rejected.append((item, stale_after))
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
        if use_llm and config.llm_configured:
            llm_client = UnifiedLLMClient(
                provider=config.llm_provider,
                api_key=config.llm_api_key,
                model=config.llm_model,
                base_url=config.llm_base_url,
                timeout=config.llm_timeout,
                use_json_mode=config.llm_use_json_mode,
                extra_body=config.llm_extra_body,
            )
        elif use_llm:
            logger.warning("LLM is not configured (missing API key or local base_url); falling back to heuristic mode.")

        try:
            survivors = _run_stage1_triage(
                enriched_candidates, config, llm_client, store, digest_date
            )
            stats.after_stage1_triage = len(survivors)

            # 6. Fetch transcripts sequentially for Stage 1 survivors until we have enough grounded targets
            max_deep = config.profile.selection.max_stage2_deep_eval
            asr_cache_dir = config.state_dir / "cache_tmp" / "asr"
            transcript_cache_dir = config.state_dir / "cache_tmp" / "transcripts"
            transcript_hits = 0
            full_text_by_id: dict[str, str] = {}
            signals_by_id: dict[str, CommunitySignals] = {}
            grounded_targets: list[MediaItem] = []
            sel_cfg = config.profile.selection

            for item in survivors:
                if len(grounded_targets) >= max_deep:
                    break
                bundle = fetch_transcript_bundle(
                    item,
                    http,
                    cookies_from_browser=config.ytdlp_cookies_from_browser,
                    cookies_file=config.ytdlp_cookies_file,
                    audio_asr_backend=config.audio_asr_backend,
                    audio_asr_model=config.audio_asr_model,
                    audio_asr_max_minutes=config.audio_asr_max_minutes,
                    audio_asr_chunk_minutes=config.audio_asr_chunk_minutes,
                    asr_cache_dir=asr_cache_dir,
                )
                item.transcript = bundle
                has_real_transcript = bundle.source not in ("none", "show_notes")
                # Show notes only qualify as full text when they contain an actual pasted full transcript (>=2500w)
                is_grounded = (
                    (has_real_transcript and bundle.word_count >= sel_cfg.min_transcript_words)
                    or (bundle.source == "show_notes" and bundle.word_count >= 2500)
                )
                if has_real_transcript:
                    transcript_hits += 1
                full_body = bundle.full_text or bundle.text
                if full_body and is_grounded:
                    full_text_by_id[item.item_id] = full_body
                    _save_cached_transcript(transcript_cache_dir, item.item_id, full_body)

                if use_llm and sel_cfg.require_full_transcript and not is_grounded:
                    logger.info(
                        "Skipping Stage 2 for %s (%s): lacks full transcript (%s, %dw).",
                        item.item_id,
                        item.title[:50],
                        bundle.source,
                        bundle.word_count,
                    )
                    continue

                # Enrich real community discussion (HN, X, YouTube) & verifiable citations (OpenAlex arXiv, GitHub)
                sig = enrich_community_and_citation_signals(
                    item,
                    http,
                    extra_text=full_body,
                    x_bearer_token=config.x_bearer_token,
                )
                signals_by_id[item.item_id] = sig
                if sig.proof_summary:
                    logger.info(
                        "Signals %-22s -> %s (heat=%.1f)",
                        item.item_id,
                        sig.proof_summary,
                        sig.discussion_heat_score,
                    )
                grounded_targets.append(item)

            stats.transcripts_fetched = transcript_hits

            # 7. Stage 2: Deep transcript rubric evaluation & Chinese briefing synthesis
            newly_evaluated = _run_stage2_deep_eval(
                grounded_targets,
                config,
                llm_client,
                store,
                digest_date,
                signals_by_id=signals_by_id,
            )
            stats.stage2_evaluated = len(newly_evaluated)

            # 8. Merge with rolling unseen high-signal backlog pool (quality floor guarantee!)
            published_ids = {
                iid for iid, meta in seen_ledger.items() if meta.get("status") == "published"
            }

            pool_by_id: dict[str, CuratedEntry] = {}
            for entry in backlog_entries + newly_evaluated:
                if entry.item_id in published_ids:
                    continue
                if entry.composite_score < sel_cfg.min_composite_score:
                    continue
                if use_llm and sel_cfg.require_full_transcript:
                    entry_grounded = (
                        (
                            entry.transcript_source not in ("none", "show_notes")
                            and entry.transcript_words >= sel_cfg.min_transcript_words
                        )
                        or (entry.transcript_source == "show_notes" and entry.transcript_words >= 2500)
                    )
                    if not entry_grounded:
                        continue
                prev = pool_by_id.get(entry.item_id)
                if prev is None or entry.composite_score > prev.composite_score:
                    pool_by_id[entry.item_id] = entry

            pool = list(pool_by_id.values())
            stats.backlog_pool_size = len(pool)

            # 9A. Dedicated Pillar 1 (Daily AI News Aggregation) & Pillar 2 (Hot Paper Deep Dive)
            special_entries: list[CuratedEntry] = []
            if sel_cfg.enable_daily_news and "daily_news" in config.profile.tracks:
                news_entry = _build_daily_news_entry(config, http, llm_client, digest_date)
                if news_entry is not None:
                    special_entries.append(news_entry)

            if sel_cfg.enable_hot_paper and "hot_paper" in config.profile.tracks:
                paper_entry = _build_hot_paper_entry(
                    config, http, llm_client, seen_ledger, digest_date
                )
                if paper_entry is not None:
                    special_entries.append(paper_entry)

            # 9B. Diversity-aware selection for video/podcast pillars (thought_founder + agent_coding)
            media_slots = max(0, sel_cfg.daily_target - len(special_entries))
            selected_media = select_daily_top_n(
                pool,
                config.profile,
                max_total=media_slots,
                exclude_tracks={"daily_news", "hot_paper"},
            )

            # 10. Stage 3: Full-transcript self-contained Study Dossier synthesis for selected videos/podcasts
            if llm_client and sel_cfg.generate_study_dossier and selected_media:
                selected_media = _run_stage3_study_dossiers(
                    selected_media,
                    full_text_by_id=full_text_by_id,
                    transcript_cache_dir=transcript_cache_dir,
                    config=config,
                    llm=llm_client,
                )

            selected = _order_magazine_entries(special_entries + selected_media)
            stats.selected_count = len(selected)

            selected_ids = {e.item_id for e in selected_media}
            remaining_backlog = [e for e in pool if e.item_id not in selected_ids]
            store.save_backlog(remaining_backlog)

            # 11. Editorial overview & cross-item learning roadmap
            overview, learning_roadmap = _generate_editorial_overview(selected, digest_date, llm_client)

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
        learning_roadmap=learning_roadmap,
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
    rejected_batch: list[tuple[str, str, str]] = []
    batch_size = 15

    for idx in range(0, len(candidates), batch_size):
        batch = candidates[idx : idx + batch_size]
        prompt = build_stage1_triage_prompt(batch, config.profile, current_date=digest_date)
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
            if (
                dec.keep
                and not dec.is_news_or_hype
                and not dec.is_stale_or_reupload
                and dec.preliminary_score >= 6.5
            ):
                kept_pairs.append((dec.preliminary_score, item))
            else:
                reason = dec.reason or (
                    "stage1_stale_or_reupload" if dec.is_stale_or_reupload else "stage1_filtered"
                )
                rejected_batch.append((item.item_id, item.title, reason))

        # Preserve any item omitted by LLM formatting quirks
        for item in batch:
            if item.item_id not in seen_in_resp:
                kept_pairs.append((7.0, item))

    store.mark_rejected_batch(rejected_batch, digest_date)
    kept_pairs.sort(key=lambda pair: (pair[0], pair[1].source_priority), reverse=True)
    return [item for _, item in kept_pairs]


def _run_stage2_deep_eval(
    items: list[MediaItem],
    config: RuntimeConfig,
    llm: UnifiedLLMClient | None,
    store: StateStore,
    digest_date: str,
    signals_by_id: dict[str, CommunitySignals] | None = None,
) -> list[CuratedEntry]:
    evaluated: list[CuratedEntry] = []
    rejected_batch: list[tuple[str, str, str]] = []
    weights = config.profile.rubric_weights
    tracks = config.profile.tracks
    sig_map = signals_by_id or {}

    for item in items:
        sig = sig_map.get(item.item_id) or CommunitySignals()
        if llm is None:
            entry = _heuristic_fallback_entry(item, config.profile)
            evaluated.append(entry.model_copy(update={"community_signals": sig}))
            continue

        prompt = build_stage2_deep_eval_prompt(
            item,
            config.profile,
            current_date=digest_date,
            community_signals=sig,
        )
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
            rejected_batch.append((item.item_id, item.title, "stage2_news_or_hype"))
            continue
        if data.get("is_stale_or_reupload") is True:
            rejected_batch.append((item.item_id, item.title, "stage2_stale_or_reupload"))
            continue

        try:
            rubric = RubricScores.model_validate(data.get("rubric") or {})
        except Exception as exc:
            logger.warning("Invalid rubric JSON for %s: %s", item.item_id, exc)
            continue

        # Blend objective measured discussion/citation heat with LLM's in-text citation assessment
        if sig.discussion_heat_score > 0:
            blended_cite = round(
                0.5 * sig.discussion_heat_score + 0.5 * rubric.community_citation, 1
            )
            rubric = rubric.model_copy(update={"community_citation": max(0.0, min(10.0, blended_cite))})

        track = str(data.get("track") or item.track_hint)
        if track not in tracks:
            track = item.track_hint if item.track_hint in tracks else next(iter(tracks))
        track_cfg = tracks[track]

        composite = rubric.weighted_average(weights)
        # Apply gentle editorial boost for VIP radar person matches (capped at 9.9)
        if item.matched_person:
            composite = min(9.9, round(composite + 0.15, 2))

        if composite < config.profile.selection.min_composite_score:
            rejected_batch.append(
                (item.item_id, item.title, f"below_quality_floor:{composite}")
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
                community_signals=sig,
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

    store.mark_rejected_batch(rejected_batch, digest_date)
    return evaluated


def select_daily_top_n(
    pool: list[CuratedEntry],
    profile: ProfileConfig,
    *,
    max_total: int | None = None,
    exclude_tracks: set[str] | None = None,
) -> list[CuratedEntry]:
    """Select up to daily_target items balancing quality, track diversity, source caps, and freshness."""
    sel_cfg = profile.selection
    target_n = sel_cfg.daily_target if max_total is None else max_total
    if target_n <= 0:
        return []
    excluded = exclude_tracks or set()
    tracks = {tid: cfg for tid, cfg in profile.tracks.items() if tid not in excluded}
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
        [
            e
            for e in pool
            if e.composite_score >= sel_cfg.min_composite_score and e.track not in excluded
        ],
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
        if any(titles_are_duplicate(entry.original_title, prev.original_title) for prev in selected):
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

    # Pass 1: Satisfy minimum quota per focus track
    for track_id, track_cfg in tracks.items():
        for entry in ranked:
            if len(selected) >= target_n or track_counts[track_id] >= track_cfg.min_items:
                break
            if entry.track == track_id and can_pick(entry, enforce_track_max=True):
                pick(entry)

    # Pass 2: Fill remaining slots by overall rank respecting track max caps
    for entry in ranked:
        if len(selected) >= target_n:
            break
        if can_pick(entry, enforce_track_max=True):
            pick(entry)

    # Pass 3: If still under target_n because one track had an extraordinary day, relax track max
    if len(selected) < target_n:
        for entry in ranked:
            if len(selected) >= target_n:
                break
            if can_pick(entry, enforce_track_max=False):
                pick(entry)

    # Final display order: highest composite_score first, with clean 1..N rank numbers
    selected.sort(key=lambda e: (e.composite_score, e.published_at), reverse=True)
    result: list[CuratedEntry] = []
    for idx, entry in enumerate(selected, start=1):
        result.append(entry.model_copy(update={"rank": idx}))
    return result


_PILLAR_DISPLAY_ORDER = {
    "daily_news": 0,
    "hot_paper": 1,
    "thought_founder": 2,
    "agent_coding": 3,
}


def _order_magazine_entries(entries: list[CuratedEntry]) -> list[CuratedEntry]:
    """Order entries in clean daily-magazine flow: News -> Hot Paper -> Thought/Founders -> Agent/Coding."""
    ordered = sorted(
        entries,
        key=lambda e: (
            _PILLAR_DISPLAY_ORDER.get(e.track, 9),
            -e.composite_score,
        ),
    )
    return [e.model_copy(update={"rank": idx}) for idx, e in enumerate(ordered, start=1)]


def _build_daily_news_entry(
    config: RuntimeConfig,
    http: HttpClient,
    llm: UnifiedLLMClient | None,
    digest_date: str,
) -> CuratedEntry | None:
    """Pillar 1: Aggregate past 24-48h global + Chinese AI news into one concise briefing entry."""
    raw_news = fetch_daily_ai_news_candidates(
        config,
        http,
        lookback_hours=config.profile.selection.news_lookback_hours,
        max_items=24,
    )
    if not raw_news:
        logger.warning("No recent AI news found for daily_news pillar.")
        return None

    track_cfg = config.profile.tracks["daily_news"]
    valid_urls = {str(r["url"]) for r in raw_news}
    sources_used = sorted({str(r["source"]) for r in raw_news})

    if llm is None:
        news_items = [
            NewsBriefItem(
                category=str(r.get("category_hint") or "产业与动态"),
                headline=str(r["title"])[:80],
                summary=str(r.get("snippet") or r["title"])[:180],
                url=str(r["url"]),
                source_name=str(r.get("source") or ""),
                heat_label=str(r.get("heat_label") or ""),
            )
            for r in raw_news[:8]
        ]
        zh_title = f"{digest_date} AI 圈今日要闻聚合（{len(news_items)} 条）"
        thesis = f"汇总近 48 小时来自 {'、'.join(sources_used[:5])} 等源的 {len(news_items)} 条 AI 核心动态。"
        why = "3 分钟扫完今天全球 AI 圈真正值得留意的一手发布与动态。"
        insights = [n.headline for n in news_items[:3]]
        tags = ["本日要闻", "AI动态"]
    else:
        prompt = build_daily_news_prompt(raw_news, digest_date)
        try:
            data = llm.complete_json(
                system_prompt=DAILY_NEWS_SYSTEM_PROMPT,
                user_prompt=prompt,
                temperature=0.25,
            )
        except Exception as exc:
            logger.warning("Daily AI news LLM synthesis failed: %s", exc)
            return None

        news_items = []
        for row in (data.get("news_items") or [])[:12]:
            if not isinstance(row, dict):
                continue
            url = str(row.get("url") or "").strip()
            headline = _de_ai_clean_str(str(row.get("headline") or ""))
            summary = _de_ai_clean_str(str(row.get("summary") or ""))
            if not headline or not summary:
                continue
            if url not in valid_urls:
                # Never allow hallucinated URLs
                continue
            news_items.append(
                NewsBriefItem(
                    category=str(row.get("category") or "产业与动态").strip(),
                    headline=headline,
                    summary=summary,
                    url=url,
                    source_name=str(row.get("source_name") or "").strip(),
                    heat_label=str(row.get("heat_label") or "").strip(),
                )
            )
        if not news_items:
            return None
        zh_title = _de_ai_clean_str(str(data.get("zh_title") or f"{digest_date} AI 圈今日要闻"))[:80]
        thesis = _de_ai_clean_str(str(data.get("one_line_thesis") or ""))[:220]
        why = _de_ai_clean_str(str(data.get("why_not_news") or "3 分钟扫完今天 AI 圈核心动向。"))[:300]
        insights = [_de_ai_clean_str(str(x)) for x in (data.get("key_insights") or [])[:4] if str(x).strip()]
        tags = [str(x).strip() for x in (data.get("tags") or ["本日要闻"])[:5] if str(x).strip()]

    refs = [
        CitedReference(
            kind="web",
            title=f"{ni.source_name}: {ni.headline}" if ni.source_name else ni.headline,
            url=ni.url,
            metric_label=ni.heat_label or ni.source_name,
        )
        for ni in news_items[:10]
    ]
    sig = CommunitySignals(
        cross_source_mentions=len(sources_used),
        references=refs,
        discussion_heat_score=8.5,
        proof_summary=f"聚合 {len(raw_news)} 条一手源动态 · 精选 {len(news_items)} 条 · 覆盖 {len(sources_used)} 个全球一手源",
    )
    rubric = RubricScores(
        rd_nourishment=8.2,
        frontier_depth=8.4,
        first_principles=8.5,
        longevity=7.5,
        signal_density=9.0,
        community_citation=8.8,
    )
    return CuratedEntry(
        item_id=f"news:{digest_date}",
        track="daily_news",
        track_label=track_cfg.label,
        media_format=MediaFormat.NEWS_DIGEST,
        language="zh",
        original_title=f"Daily AI News Roundup ({digest_date})",
        zh_title=zh_title,
        one_line_thesis=thesis,
        why_not_news=why,
        key_insights=insights,
        target_audience="所有 AI 从业者、开发者与创业者",
        tags=tags,
        news_items=news_items,
        community_signals=sig,
        rubric=rubric,
        composite_score=rubric.weighted_average(config.profile.rubric_weights),
        url=news_items[0].url,
        source_name="全球一手源聚合",
        author="、".join(sources_used[:5]),
        published_at=datetime.now(UTC),
        discovery_layer=DiscoveryLayer.DAILY_NEWS,
        discovery_label="本日 AI 要闻聚合",
        transcript_source="news_rss_hn",
        transcript_words=sum(len(n.summary) for n in news_items),
    )


def _build_hot_paper_entry(
    config: RuntimeConfig,
    http: HttpClient,
    llm: UnifiedLLMClient | None,
    seen_ledger: dict[str, dict[str, object]],
    digest_date: str,
) -> CuratedEntry | None:
    """Pillar 2: Pick the hottest recent applied AI paper (HF Daily Papers + HN) & write plain-Chinese guide."""
    candidates = fetch_hot_papers(
        http,
        lookback_days=config.profile.selection.paper_lookback_days,
        seen_ledger=seen_ledger,
        max_candidates=6,
    )
    if not candidates:
        logger.warning("No trending applied AI papers discovered for hot_paper pillar.")
        return None

    chosen_item: MediaItem | None = None
    chosen_sig: CommunitySignals | None = None
    for item, sig in candidates:
        bundle = fetch_paper_full_text(
            item,
            http,
            max_chars=config.profile.selection.study_dossier_max_chars,
        )
        item.transcript = bundle
        if bundle.source == "arxiv_html" and bundle.word_count >= 800:
            chosen_item, chosen_sig = item, sig
            break
        if chosen_item is None:
            chosen_item, chosen_sig = item, sig

    if chosen_item is None or chosen_sig is None:
        return None

    track_cfg = config.profile.tracks["hot_paper"]
    paper_body = (
        chosen_item.transcript.full_text or chosen_item.transcript.text
        if chosen_item.transcript
        else chosen_item.description
    )
    study_text, _ = sample_study_text(
        paper_body, max_chars=config.profile.selection.study_dossier_max_chars
    )
    logger.info(
        "Selected Hot Paper: %s (%s, %dw, %s)",
        chosen_item.item_id,
        chosen_item.title[:60],
        chosen_item.transcript.word_count if chosen_item.transcript else 0,
        chosen_sig.proof_summary,
    )

    if llm is None:
        entry = _heuristic_fallback_entry(chosen_item, config.profile)
        return entry.model_copy(
            update={
                "track": "hot_paper",
                "track_label": track_cfg.label,
                "community_signals": chosen_sig,
            }
        )

    prompt = build_paper_eval_and_dossier_prompt(
        chosen_item, study_text, chosen_sig, config.profile
    )
    try:
        data = llm.complete_json(
            system_prompt=PAPER_DOSSIER_SYSTEM_PROMPT,
            user_prompt=prompt,
            temperature=0.25,
        )
    except Exception as exc:
        logger.warning("Hot paper LLM walkthrough failed for %s: %s", chosen_item.item_id, exc)
        return None

    try:
        rubric = RubricScores.model_validate(data.get("rubric") or {})
    except Exception:
        rubric = RubricScores(
            rd_nourishment=8.4,
            frontier_depth=8.5,
            first_principles=8.6,
            longevity=8.2,
            signal_density=8.4,
            community_citation=chosen_sig.discussion_heat_score,
        )

    blended_cite = round(0.5 * chosen_sig.discussion_heat_score + 0.5 * rubric.community_citation, 1)
    rubric = rubric.model_copy(update={"community_citation": max(0.0, min(10.0, blended_cite))})
    composite = rubric.weighted_average(config.profile.rubric_weights)

    raw_sd = data.get("study_dossier")
    dossier = (
        _parse_study_dossier(raw_sd, allow_timestamps=False, allow_community_reactions=False)
        if isinstance(raw_sd, dict)
        else None
    )

    return CuratedEntry(
        item_id=chosen_item.item_id,
        track="hot_paper",
        track_label=track_cfg.label,
        media_format=MediaFormat.PAPER,
        language="en",
        original_title=chosen_item.title,
        zh_title=_de_ai_clean_str(str(data.get("zh_title") or chosen_item.title))[:80],
        one_line_thesis=_de_ai_clean_str(str(data.get("one_line_thesis") or ""))[:220],
        why_not_news=_de_ai_clean_str(str(data.get("why_not_news") or ""))[:360],
        key_insights=[_de_ai_clean_str(str(x)) for x in (data.get("key_insights") or [])[:5] if str(x).strip()],
        rd_takeaways=[_de_ai_clean_str(str(x)) for x in (data.get("rd_takeaways") or [])[:4] if str(x).strip()],
        target_audience=_de_ai_clean_str(str(data.get("target_audience") or "AI 开发者与技术负责人")),
        notable_quote=_de_ai_clean_str(str(data.get("notable_quote") or "")),
        tags=[str(x).strip() for x in (data.get("tags") or ["热议论文"])[:6] if str(x).strip()],
        study_dossier=dossier,
        community_signals=chosen_sig,
        rubric=rubric,
        composite_score=composite,
        url=chosen_item.url,
        source_name=chosen_item.source_name,
        author=chosen_item.author,
        published_at=chosen_item.published_at,
        thumbnail_url=chosen_item.thumbnail_url,
        discovery_layer=DiscoveryLayer.PAPER_TRENDING,
        discovery_label=chosen_item.discovery_label,
        transcript_source=chosen_item.transcript.source if chosen_item.transcript else "arxiv_abstract",
        transcript_words=chosen_item.transcript.word_count if chosen_item.transcript else 0,
    )


def _parse_llm_chapters(raw: object, item: MediaItem) -> list[ChapterMarker]:
    # Never accept fabricated LLM chapters when neither transcript nor description chapters exist
    has_grounding = bool(
        item.transcript
        and (
            item.transcript.source not in ("none", "show_notes")
            or item.transcript.word_count >= 250
            or item.transcript.chapters
        )
    )
    if not has_grounding:
        return []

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


def _transcript_cache_path(cache_dir: Path, item_id: str) -> Path:
    key = hashlib.sha1(item_id.encode("utf-8")).hexdigest()[:20]
    return cache_dir / f"{key}.txt"


def _save_cached_transcript(cache_dir: Path, item_id: str, full_text: str) -> None:
    try:
        cache_dir.mkdir(parents=True, exist_ok=True)
        _transcript_cache_path(cache_dir, item_id).write_text(full_text, encoding="utf-8")
    except Exception:
        pass


def _load_cached_transcript(cache_dir: Path, item_id: str) -> str:
    path = _transcript_cache_path(cache_dir, item_id)
    if path.exists():
        try:
            return path.read_text(encoding="utf-8")
        except Exception:
            return ""
    return ""


def _parse_study_dossier(
    raw: dict[str, object],
    *,
    allow_timestamps: bool = True,
    allow_community_reactions: bool = False,
) -> StudyDossier | None:
    modules: list[DeepDiveModule] = []
    for row in raw.get("deep_modules") or []:
        if not isinstance(row, dict):
            continue
        heading = str(row.get("heading") or "").strip()
        core_arg = str(row.get("core_argument") or "").strip()
        if not heading or not core_arg:
            continue
        ts = str(row.get("timestamp") or "").strip() if allow_timestamps else ""
        secs_raw = row.get("seconds") if allow_timestamps else 0
        try:
            sec_int = int(secs_raw) if secs_raw is not None else (timestamp_to_seconds(ts) if ts else 0)
        except (ValueError, TypeError):
            sec_int = timestamp_to_seconds(ts) if ts else 0
        details = [str(x).strip() for x in (row.get("technical_details") or []) if str(x).strip()][:5]
        modules.append(
            DeepDiveModule(
                heading=heading,
                timestamp=ts,
                seconds=max(0, sec_int),
                core_argument=core_arg,
                technical_details=details,
                evidence_or_numbers=str(row.get("evidence_or_numbers") or "").strip(),
            )
        )

    comparisons: list[ConceptComparison] = []
    for row in raw.get("tradeoff_matrix") or []:
        if not isinstance(row, dict):
            continue
        topic = str(row.get("topic") or "").strip()
        a = str(row.get("approach_a") or "").strip()
        b = str(row.get("approach_b") or "").strip()
        verdict = str(row.get("tradeoff_verdict") or "").strip()
        if topic and (a or b) and verdict:
            comparisons.append(
                ConceptComparison(topic=topic, approach_a=a, approach_b=b, tradeoff_verdict=verdict)
            )

    checks: list[MasteryQuestion] = []
    for row in raw.get("mastery_checks") or []:
        if not isinstance(row, dict):
            continue
        q = str(row.get("question") or "").strip()
        ans = str(row.get("answer_key") or "").strip()
        if q and ans:
            checks.append(MasteryQuestion(question=q, answer_key=ans))

    problem_context = str(raw.get("problem_context") or "").strip()
    pitfalls = [str(x).strip() for x in (raw.get("pitfalls_and_antipatterns") or []) if str(x).strip()][:6]
    playbook = [str(x).strip() for x in (raw.get("engineering_playbook") or []) if str(x).strip()][:6]
    glossary = [str(x).strip() for x in (raw.get("glossary") or []) if str(x).strip()][:8]
    reactions = (
        [str(x).strip() for x in (raw.get("community_reactions") or []) if str(x).strip()][:4]
        if allow_community_reactions
        else []
    )
    try:
        est_min = max(3, min(45, int(raw.get("estimated_study_minutes") or 12)))
    except (ValueError, TypeError):
        est_min = 12

    if not problem_context and not modules:
        return None
    return StudyDossier(
        problem_context=problem_context,
        deep_modules=modules[:6],
        tradeoff_matrix=comparisons[:5],
        pitfalls_and_antipatterns=pitfalls,
        engineering_playbook=playbook,
        mastery_checks=checks[:4],
        glossary=glossary,
        community_reactions=reactions,
        estimated_study_minutes=est_min,
    )


def _run_stage3_study_dossiers(
    selected: list[CuratedEntry],
    *,
    full_text_by_id: dict[str, str],
    transcript_cache_dir: Path,
    config: RuntimeConfig,
    llm: UnifiedLLMClient,
) -> list[CuratedEntry]:
    """Synthesize self-contained deep study dossiers from full transcripts for the final Top-N."""
    max_chars = config.profile.selection.study_dossier_max_chars
    enriched: list[CuratedEntry] = []
    for entry in selected:
        if entry.study_dossier is not None:
            enriched.append(entry)
            continue
        raw_full = full_text_by_id.get(entry.item_id) or _load_cached_transcript(
            transcript_cache_dir, entry.item_id
        )
        if not raw_full or len(raw_full) < 600:
            logger.info("Skipping Stage 3 Study Dossier for %s (insufficient full text)", entry.item_id)
            enriched.append(entry)
            continue

        study_text, _ = sample_study_text(raw_full, max_chars=max_chars)
        has_timestamps = bool(
            entry.transcript_source not in ("none", "show_notes")
            and re.search(r"\[\d{1,2}:\d{2}(?::\d{2})?\]", study_text)
        )
        logger.info(
            "Stage 3 synthesizing Study Dossier #%02d (%s, %d chars input)...",
            entry.rank,
            entry.zh_title[:32],
            len(study_text),
        )
        prompt = build_stage3_study_dossier_prompt(entry, study_text, config.profile)
        try:
            data = llm.complete_json(
                system_prompt=STAGE3_STUDY_DOSSIER_SYSTEM_PROMPT,
                user_prompt=prompt,
                temperature=0.25,
            )
            dossier = _parse_study_dossier(
                data,
                allow_timestamps=has_timestamps,
                allow_community_reactions=bool(
                    entry.community_signals
                    and (entry.community_signals.hn_top_comments or entry.community_signals.x_top_posts)
                ),
            )
            if dossier is not None:
                enriched.append(entry.model_copy(update={"study_dossier": dossier}))
                continue
        except Exception as exc:
            logger.warning("Stage 3 Study Dossier failed for %s: %s", entry.item_id, exc)
        enriched.append(entry)
    return enriched


def _generate_editorial_overview(
    selected: list[CuratedEntry], date_str: str, llm: UnifiedLLMClient | None
) -> tuple[str, str]:
    if not selected:
        return (
            "今日候选池中暂无达到质量底线（≥7.2 分且具完整逐字稿）的深度内容，坚持宁缺毋滥原则，未填充短期新闻。",
            "",
        )
    if llm is None:
        tracks_summary = "、".join(sorted({e.track_label for e in selected}))
        return (
            f"今日共遴选 {len(selected)} 条高信噪比深度内容，覆盖 {tracks_summary}。"
            f"均已过滤短期发版快讯与标题党，聚焦可沉淀为长期研发能力的原理与一线工程实战。",
            "",
        )
    try:
        res = llm.complete_json(
            system_prompt=OVERVIEW_SYSTEM_PROMPT,
            user_prompt=build_editorial_overview_prompt(selected, date_str),
            temperature=0.3,
        )
        overview = str(res.get("editorial_overview") or "").strip()
        roadmap = str(res.get("learning_roadmap") or "").strip()
        if overview:
            return overview, roadmap
    except Exception as exc:
        logger.warning("Overview generation failed: %s", exc)
    return (
        f"今日共精选 {len(selected)} 条高密度 AI 前沿视频与播客，围绕底层系统、Agent 工程与第一性原理思考展开。",
        "",
    )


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


def _de_ai_clean_str(text: str) -> str:
    """Light deterministic cleanup for residual boilerplate prefixes without changing any facts."""
    out = text.strip()
    # Replace awkward double-dash em-dash overuse around punctuation
    out = re.sub(r"\s*——\s*", "，", out) if out.count("——") >= 2 else out
    return out


def polish_digest_prose(
    digest: DailyDigest,
    config: RuntimeConfig,
    store: StateStore,
) -> DailyDigest:
    """Rewrite all Chinese prose in a DailyDigest to remove AI-ese & translationese while keeping 100% of facts."""
    if not config.llm_configured:
        raise RuntimeError("LLM is not configured; cannot run prose polish.")

    import json as _json

    llm = UnifiedLLMClient(
        provider=config.llm_provider,
        api_key=config.llm_api_key,
        model=config.llm_model,
        base_url=config.llm_base_url,
        timeout=config.llm_timeout,
        use_json_mode=config.llm_use_json_mode,
        extra_body=config.llm_extra_body,
    )

    entries = list(digest.entries)
    try:
        for idx, entry in enumerate(entries):
            logger.info(
                "Polishing #%02d/%02d (%s) to remove AI-ese...",
                idx + 1,
                len(entries),
                entry.zh_title[:32],
            )
            # Pass A: Card summary & chapters
            card_payload = {
                "zh_title": entry.zh_title,
                "one_line_thesis": entry.one_line_thesis,
                "why_not_news": entry.why_not_news,
                "key_insights": entry.key_insights,
                "rd_takeaways": entry.rd_takeaways,
                "target_audience": entry.target_audience,
                "notable_quote": entry.notable_quote,
                "chapters": [c.model_dump() for c in entry.chapters],
            }
            card_prompt = (
                f"原视频/播客英文原题：{entry.original_title}（来源：{entry.source_name}）\n"
                "请对下方 JSON 中的全部中文字段做「彻底去 AI 味、去翻译腔」润色。\n"
                "特别注意：\n"
                "- 标题去掉「拆解」「范式」「从 A 到 B 的……」套路，写成干净直接的技术文章标题；\n"
                "- `why_not_news` 严禁以「这不是……而是……」开头，直接说清楚这篇内容讲了什么真干货、为什么值得看；\n"
                "- 所有半中半英的普通英文词/短语全部地道意译为中文，只保留真正的专有技术名词；\n"
                "- 保留全部具体数字、人名、论文、案例和时间戳 `timestamp`/`seconds` 原样不变。\n\n"
                + _json.dumps(card_payload, ensure_ascii=False, indent=2)
            )
            upd: dict[str, object] = {}
            try:
                res_a = llm.complete_json(
                    system_prompt=DE_AI_REWRITE_SYSTEM_PROMPT,
                    user_prompt=card_prompt,
                    temperature=0.35,
                )
                if res_a.get("zh_title"):
                    upd["zh_title"] = _de_ai_clean_str(str(res_a["zh_title"]))[:80]
                if res_a.get("one_line_thesis"):
                    upd["one_line_thesis"] = _de_ai_clean_str(str(res_a["one_line_thesis"]))[:220]
                if res_a.get("why_not_news"):
                    upd["why_not_news"] = _de_ai_clean_str(str(res_a["why_not_news"]))[:380]
                if isinstance(res_a.get("key_insights"), list) and res_a["key_insights"]:
                    upd["key_insights"] = [_de_ai_clean_str(str(x)) for x in res_a["key_insights"][:5] if str(x).strip()]
                if isinstance(res_a.get("rd_takeaways"), list) and res_a["rd_takeaways"]:
                    upd["rd_takeaways"] = [_de_ai_clean_str(str(x)) for x in res_a["rd_takeaways"][:4] if str(x).strip()]
                if res_a.get("target_audience"):
                    upd["target_audience"] = _de_ai_clean_str(str(res_a["target_audience"]))
                if res_a.get("notable_quote") is not None:
                    upd["notable_quote"] = _de_ai_clean_str(str(res_a["notable_quote"]))
                if isinstance(res_a.get("chapters"), list) and len(res_a["chapters"]) == len(entry.chapters):
                    new_ch: list[ChapterMarker] = []
                    for orig_c, rw_c in zip(entry.chapters, res_a["chapters"], strict=True):
                        if isinstance(rw_c, dict) and str(rw_c.get("title") or "").strip():
                            new_ch.append(
                                ChapterMarker(
                                    timestamp=orig_c.timestamp,
                                    seconds=orig_c.seconds,
                                    title=_de_ai_clean_str(str(rw_c["title"])),
                                )
                            )
                        else:
                            new_ch.append(orig_c)
                    upd["chapters"] = new_ch
            except Exception as exc:
                logger.warning("Card polish failed for %s: %s", entry.item_id, exc)

            # Pass B: Full Study Dossier
            if entry.study_dossier is not None:
                sd = entry.study_dossier
                sd_payload = sd.model_dump()
                sd_prompt = (
                    f"条目：{upd.get('zh_title', entry.zh_title)}（原题：{entry.original_title}）\n"
                    "请对下方深度研学讲义 JSON 做「彻底去 AI 味、去翻译腔」重写：\n"
                    "- 保留 100% 的技术机制、数据、案例、模块数量、时间戳 `timestamp`/`seconds` 与逻辑推导，绝不删减干货；\n"
                    "- 删掉泛滥的破折号 `——`，改用自然短句；删掉「验收标准：……」「讲者指出」「揭示了……原则」「闭环」「护城河」「范式」等套话；\n"
                    "- 把所有夹杂在中文里的普通英文单词/短语全部意译为地道中文（仅留专有技术名词如 CUDA Graph、PDL、KV Cache、Softmax、MoE、Triton、Lean 4、TLA+ 等）；\n"
                    "- 写得像一线资深工程师给团队写的扎实技术分享文档。\n\n"
                    + _json.dumps(sd_payload, ensure_ascii=False, indent=2)
                )
                try:
                    res_b = llm.complete_json(
                        system_prompt=DE_AI_REWRITE_SYSTEM_PROMPT,
                        user_prompt=sd_prompt,
                        temperature=0.35,
                    )
                    # Preserve original timestamps strictly from original modules if counts match
                    orig_mods = sd.deep_modules
                    rw_mods = res_b.get("deep_modules")
                    if isinstance(rw_mods, list) and len(rw_mods) == len(orig_mods):
                        for om, rm in zip(orig_mods, rw_mods, strict=True):
                            if isinstance(rm, dict):
                                rm["timestamp"] = om.timestamp
                                rm["seconds"] = om.seconds
                    parsed_sd = _parse_study_dossier(
                        res_b,
                        allow_timestamps=any(bool(m.timestamp) for m in orig_mods),
                        allow_community_reactions=bool(sd.community_reactions),
                    )
                    if parsed_sd is not None and len(parsed_sd.deep_modules) >= max(1, len(orig_mods) - 1):
                        # Apply light deterministic cleanup across rewritten dossier strings
                        cleaned_sd = parsed_sd.model_copy(
                            update={
                                "problem_context": _de_ai_clean_str(parsed_sd.problem_context),
                                "deep_modules": [
                                    m.model_copy(
                                        update={
                                            "heading": _de_ai_clean_str(m.heading),
                                            "core_argument": _de_ai_clean_str(m.core_argument),
                                            "technical_details": [_de_ai_clean_str(d) for d in m.technical_details],
                                            "evidence_or_numbers": _de_ai_clean_str(m.evidence_or_numbers),
                                        }
                                    )
                                    for m in parsed_sd.deep_modules
                                ],
                                "tradeoff_matrix": [
                                    c.model_copy(
                                        update={
                                            "topic": _de_ai_clean_str(c.topic),
                                            "approach_a": _de_ai_clean_str(c.approach_a),
                                            "approach_b": _de_ai_clean_str(c.approach_b),
                                            "tradeoff_verdict": _de_ai_clean_str(c.tradeoff_verdict),
                                        }
                                    )
                                    for c in parsed_sd.tradeoff_matrix
                                ],
                                "pitfalls_and_antipatterns": [
                                    _de_ai_clean_str(p) for p in parsed_sd.pitfalls_and_antipatterns
                                ],
                                "engineering_playbook": [
                                    _de_ai_clean_str(p) for p in parsed_sd.engineering_playbook
                                ],
                                "mastery_checks": [
                                    q.model_copy(
                                        update={
                                            "question": _de_ai_clean_str(q.question),
                                            "answer_key": _de_ai_clean_str(q.answer_key),
                                        }
                                    )
                                    for q in parsed_sd.mastery_checks
                                ],
                                "glossary": [_de_ai_clean_str(g) for g in parsed_sd.glossary],
                                "estimated_study_minutes": sd.estimated_study_minutes,
                            }
                        )
                        upd["study_dossier"] = cleaned_sd
                except Exception as exc:
                    logger.warning("Study dossier polish failed for %s: %s", entry.item_id, exc)

            if upd:
                entries[idx] = entry.model_copy(update=upd)
                # Checkpoint save after each entry
                digest = digest.model_copy(update={"entries": entries})
                store.save_digest(digest)

        # Regenerate overview & learning roadmap in the new natural prose voice
        overview, roadmap = _generate_editorial_overview(entries, digest.date, llm)
        digest = digest.model_copy(
            update={
                "entries": entries,
                "editorial_overview": _de_ai_clean_str(overview),
                "learning_roadmap": _de_ai_clean_str(roadmap),
            }
        )
        store.save_digest(digest)
    finally:
        llm.close()

    return digest
