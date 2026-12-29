from datetime import UTC, datetime, timedelta
from pathlib import Path

from ai_signal.config import load_config
from ai_signal.curation.heuristics import deduplicate_items, stage0_filter_and_rank
from ai_signal.curation.llm_client import extract_json_object
from ai_signal.curation.pipeline import select_daily_top_n
from ai_signal.models import (
    CuratedEntry,
    DiscoveryLayer,
    MediaFormat,
    MediaItem,
    RubricScores,
)

ROOT = Path(__file__).resolve().parent.parent


def _make_item(
    item_id: str,
    title: str,
    *,
    fmt: MediaFormat = MediaFormat.VIDEO,
    source_id: str = "yt_gpu_mode",
    source_name: str = "GPU MODE",
    duration: int | None = 3200,
    matched_person: str = "",
    is_short: bool = False,
) -> MediaItem:
    return MediaItem(
        item_id=item_id,
        title=title,
        url=f"https://example.com/{item_id}",
        media_format=fmt,
        source_id=source_id,
        source_name=source_name,
        author=source_name,
        published_at=datetime.now(UTC) - timedelta(hours=6),
        description="Deep technical walkthrough of kernels and agent harnesses.",
        duration_seconds=duration,
        matched_person=matched_person,
        external_signals={"is_short": True} if is_short else {},
    )


def test_stage0_kills_news_hype_gossip_and_shorts() -> None:
    cfg = load_config(ROOT)
    items = [
        _make_item("yt:good_poteto", "All Code Is Slop (Except Mine) — Lauren Tan, SpaceXSI", duration=2700, matched_person="Lauren Tan (poteto / 土豆姐)"),
        _make_item("yt:good_gpu", "Lecture 125: Formalizing PTX in Lean", duration=5400),
        _make_item("yt:bad_news", "Daily AI News: OpenAI Just Dropped a New Model That Changed Everything!", duration=900),
        _make_item("yt:bad_gossip", "AI圈第一CP：Tibo和土豆姐真谈上了？时间线梳理", duration=1200),
        _make_item("yt:bad_secondhand", "土豆姐怎么带Grok Bot？我扒完她的帖总结了5条", duration=1000),
        _make_item("yt:bad_short", "Quick kernel trick", duration=55, is_short=True),
        _make_item("yt:bad_teaser", "Product Launch Teaser", duration=180),
    ]

    passed, rejected = stage0_filter_and_rank(items, cfg.profile, cfg.sources, seen_ledger={})
    passed_ids = {i.item_id for i in passed}
    rejected_ids = {i.item_id for i, _ in rejected}

    assert passed_ids == {"yt:good_poteto", "yt:good_gpu"}
    assert {"yt:bad_news", "yt:bad_gossip", "yt:bad_secondhand", "yt:bad_short", "yt:bad_teaser"} <= rejected_ids


def test_cross_platform_dedup_merges_youtube_and_podcast() -> None:
    yt_ep = _make_item(
        "yt:ep123",
        "Sergey Levine - Will we unlock general-purpose robotics in 2027?",
        fmt=MediaFormat.VIDEO,
        source_name="Dwarkesh Podcast",
    )
    pod_ep = _make_item(
        "pod:abc999",
        "Sergey Levine: Will we unlock general-purpose robotics in 2027?",
        fmt=MediaFormat.PODCAST,
        source_name="Dwarkesh Podcast",
    )
    pod_ep.audio_url = "https://cdn.example.com/ep.mp3"
    pod_ep.transcript_url = "https://www.dwarkesh.com/p/sergey-levine"

    merged = deduplicate_items([yt_ep, pod_ep])
    assert len(merged) == 1
    assert merged[0].audio_url == "https://cdn.example.com/ep.mp3"
    assert merged[0].transcript_url == "https://www.dwarkesh.com/p/sergey-levine"


def test_extract_json_object_handles_fences_and_prose() -> None:
    raw = "Here is the evaluation:\n```json\n{\"keep\": true, \"score\": 9.1}\n```\nThanks."
    parsed = extract_json_object(raw)
    assert parsed == {"keep": True, "score": 9.1}


def test_select_daily_top_n_enforces_quality_floor_track_balance_and_caps() -> None:
    cfg = load_config(ROOT)
    now = datetime.now(UTC)

    def mk_entry(idx: int, track: str, score: float, source: str, lang: str = "en") -> CuratedEntry:
        rubric = RubricScores(
            rd_nourishment=score,
            frontier_depth=score,
            first_principles=score,
            longevity=score,
            signal_density=score,
        )
        return CuratedEntry(
            item_id=f"item:{idx}",
            track=track,
            track_label=cfg.profile.tracks[track].label,
            media_format=MediaFormat.VIDEO,
            language=lang,
            original_title=f"Talk {idx}",
            zh_title=f"精选 {idx}",
            one_line_thesis="Core thesis",
            why_not_news="Deep technical analysis",
            rubric=rubric,
            composite_score=score,
            url=f"https://example.com/{idx}",
            source_name=source,
            published_at=now - timedelta(hours=idx),
            discovery_layer=DiscoveryLayer.CURATED_FEED,
        )

    pool = [
        # 5 ai_infra from 3 sources (one source has 3 items -> cap at 2)
        mk_entry(1, "ai_infra", 9.6, "GPU MODE"),
        mk_entry(2, "ai_infra", 9.5, "GPU MODE"),
        mk_entry(3, "ai_infra", 9.4, "GPU MODE"),  # Must be capped by max_per_source=2
        mk_entry(4, "ai_infra", 8.9, "Stanford MLSys"),
        mk_entry(5, "ai_infra", 8.7, "Umar Jamil"),
        # 4 agent_eval
        mk_entry(6, "agent_eval", 9.5, "AI Engineer"),
        mk_entry(7, "agent_eval", 9.1, "Hamel Husain"),
        mk_entry(8, "agent_eval", 8.8, "Latent Space"),
        mk_entry(9, "agent_eval", 8.4, "Anthropic"),
        # 3 frontier_thought
        mk_entry(10, "frontier_thought", 9.3, "Dwarkesh Podcast"),
        mk_entry(11, "frontier_thought", 9.0, "AXRP"),
        mk_entry(12, "frontier_thought", 8.6, "Neel Nanda"),
        # 1 below quality floor (must never be selected!)
        mk_entry(13, "frontier_thought", 6.5, "Noisy Channel"),
    ]

    selected = select_daily_top_n(pool, cfg.profile)
    assert len(selected) == 10
    assert all(e.composite_score >= cfg.profile.selection.min_composite_score for e in selected)
    assert sum(1 for e in selected if e.source_name == "GPU MODE") <= 2
    assert "item:13" not in {e.item_id for e in selected}

    # Every focus track gets at least min_items=2
    for track_id in ("ai_infra", "agent_eval", "frontier_thought"):
        count = sum(1 for e in selected if e.track == track_id)
        assert count >= 2, f"Expected >=2 items for {track_id}, got {count}"

    # Ranks are strictly 1..10 ordered by descending composite_score
    assert [e.rank for e in selected] == list(range(1, 11))
    scores = [e.composite_score for e in selected]
    assert scores == sorted(scores, reverse=True)
