from datetime import UTC, datetime, timedelta
from pathlib import Path

from ai_signal.config import load_config
from ai_signal.curation.heuristics import (
    deduplicate_items,
    detect_stale_content,
    stage0_filter_and_rank,
    titles_are_duplicate,
)
from ai_signal.curation.llm_client import UnifiedLLMClient, extract_json_object
from ai_signal.curation.pipeline import _parse_study_dossier, select_daily_top_n
from ai_signal.ingestion.news import _is_ai_relevant_text
from ai_signal.ingestion.papers import _is_pure_theory_paper
from ai_signal.ingestion.signals import (
    build_x_search_url,
    compute_discussion_heat_score,
    extract_arxiv_ids,
    extract_github_repos,
    extract_x_status_urls,
    extract_youtube_watch_stats,
    format_proof_summary,
    parse_compact_count,
)
from ai_signal.models import (
    CommunitySignals,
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
    source_id: str = "yt_ai_engineer",
    source_name: str = "AI Engineer",
    duration: int | None = 3200,
    matched_person: str = "",
    is_short: bool = False,
    published_at: datetime | None = None,
) -> MediaItem:
    return MediaItem(
        item_id=item_id,
        title=title,
        url=f"https://example.com/{item_id}",
        media_format=fmt,
        source_id=source_id,
        source_name=source_name,
        author=source_name,
        published_at=published_at or (datetime.now(UTC) - timedelta(hours=6)),
        description="Deep practical walkthrough of coding agents and product workflows.",
        duration_seconds=duration,
        matched_person=matched_person,
        external_signals={"is_short": True} if is_short else {},
    )


def test_stage0_kills_news_hype_gossip_and_shorts() -> None:
    cfg = load_config(ROOT)
    items = [
        _make_item("yt:good_poteto", "All Code Is Slop (Except Mine) — Lauren Tan, SpaceXSI", duration=2700, matched_person="Lauren Tan (poteto / 土豆姐)"),
        _make_item("yt:good_agent", "Building Production Coding Agents and Eval Loops", duration=3600),
        _make_item("yt:bad_gpu_kernel", "Lecture 125: Formalizing PTX CUDA Kernel in Lean", source_id="yt_gpu_mode", source_name="GPU MODE", duration=5400),
        _make_item("yt:bad_news", "Daily AI News: OpenAI Just Dropped a New Model That Changed Everything!", duration=900),
        _make_item("yt:bad_gossip", "AI圈第一CP：Tibo和土豆姐真谈上了？时间线梳理", duration=1200),
        _make_item("yt:bad_secondhand", "土豆姐怎么带Grok Bot？我扒完她的帖总结了5条", duration=1000),
        _make_item("yt:bad_short", "Quick agent trick", duration=55, is_short=True),
        _make_item("yt:bad_teaser", "Product Launch Teaser", duration=180),
    ]

    passed, rejected = stage0_filter_and_rank(items, cfg.profile, cfg.sources, seen_ledger={})
    passed_ids = {i.item_id for i in passed}
    rejected_ids = {i.item_id for i, _ in rejected}

    assert passed_ids == {"yt:good_poteto", "yt:good_agent"}
    assert {"yt:bad_gpu_kernel", "yt:bad_news", "yt:bad_gossip", "yt:bad_secondhand", "yt:bad_short", "yt:bad_teaser"} <= rejected_ids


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

    think_wrapped = '<think>Let me analyze {"draft": 1} first.</think>\n{"keep": true, "score": 8.8}'
    assert extract_json_object(think_wrapped) == {"keep": True, "score": 8.8}


def test_stage0_skips_items_already_in_backlog() -> None:
    cfg = load_config(ROOT)
    items = [
        _make_item("yt:already_backlog", "How Teams Ship With Coding Agents", duration=5400),
        _make_item("yt:fresh_talk", "Error Analysis for Production AI Agents", duration=4200),
    ]
    passed, rejected = stage0_filter_and_rank(
        items,
        cfg.profile,
        cfg.sources,
        seen_ledger={},
        backlog_ids={"yt:already_backlog"},
    )
    assert [i.item_id for i in passed] == ["yt:fresh_talk"]
    assert rejected == [(items[0], "already_in_backlog")]


def test_local_llm_client_settings() -> None:
    client = UnifiedLLMClient(
        provider="openai_compatible",
        api_key="",
        model="qwen4-35b-uncensored",
        base_url="http://127.0.0.1:18089/v1",
        use_json_mode=False,
        extra_body={"chat_template_kwargs": {"enable_thinking": False}},
    )
    try:
        assert client.is_local is True
        assert client.use_json_mode is False
        assert client.extra_body == {"chat_template_kwargs": {"enable_thinking": False}}
    finally:
        client.close()


def test_cross_platform_token_dedup_and_study_dossier_parser() -> None:
    assert titles_are_duplicate(
        "Anthropic, Claude, Claude Code, AI Agents & the Future of Programming | Lex Fridman Podcast #507",
        "#507 – Anthropic, Claude, Claude Code, AI Agents & the Future of Programming",
    )
    assert titles_are_duplicate(
        "#507 – Boris Cherny & Katelyn Lesse: Anthropic, Claude, Claude Code, AI Agents & the Future of Software Engineering",
        "Anthropic, Claude, Claude Code, AI Agents & the Future of Programming | Lex Fridman Podcast #507",
    )
    assert not titles_are_duplicate(
        "Lecture 125: Formalizing PTX in Lean",
        "Lecture 126: Together Compiler",
    )

    dossier = _parse_study_dossier(
        {
            "problem_context": "GPU kernels suffer silent numerical races.",
            "deep_modules": [
                {
                    "heading": "Modeling PTX Memory Semantics in Lean 4",
                    "timestamp": "18:30",
                    "core_argument": "Formalize barrier invariants directly.",
                    "technical_details": ["Encode warp barriers", "Verify equivalence"],
                    "evidence_or_numbers": "Zero silent bugs across 40k steps",
                }
            ],
            "tradeoff_matrix": [
                {
                    "topic": "Kernel Verification",
                    "approach_a": "Random allclose testing",
                    "approach_b": "Lean 4 formal proof",
                    "tradeoff_verdict": "Use formal proofs for fused warp-specialized kernels.",
                }
            ],
            "pitfalls_and_antipatterns": ["Relying solely on Gaussian random inputs"],
            "engineering_playbook": ["Add formal invariant checks to autotuner loop"],
            "mastery_checks": [{"question": "Why does random testing miss race bugs?", "answer_key": "Barrier races depend on rare scheduling interleavings."}],
            "glossary": ["PTX: NVIDIA virtual GPU ISA"],
            "estimated_study_minutes": 14,
        }
    )
    assert dossier is not None
    assert len(dossier.deep_modules) == 1
    assert dossier.deep_modules[0].seconds == 1110
    assert dossier.estimated_study_minutes == 14

    no_ts = _parse_study_dossier(
        {
            "problem_context": "Unstamped summary text.",
            "deep_modules": [
                {
                    "heading": "No-Timestamp Module",
                    "timestamp": "00:15:00",
                    "seconds": 900,
                    "core_argument": "Core point.",
                }
            ],
        },
        allow_timestamps=False,
    )
    assert no_ts is not None
    assert no_ts.deep_modules[0].timestamp == ""
    assert no_ts.deep_modules[0].seconds == 0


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
        # 4 agent_coding (including 2 from same source -> capped by max_per_source=1)
        mk_entry(1, "agent_coding", 9.5, "AI Engineer"),
        mk_entry(2, "agent_coding", 9.3, "AI Engineer"),  # Must be capped by max_per_source=1
        mk_entry(3, "agent_coding", 9.1, "Hamel Husain"),
        mk_entry(4, "agent_coding", 8.8, "Syntax"),
        # 3 thought_founder
        mk_entry(5, "thought_founder", 9.4, "Dwarkesh Podcast"),
        mk_entry(6, "thought_founder", 9.0, "No Priors"),
        mk_entry(7, "thought_founder", 8.6, "Latent Space"),
        # 1 below quality floor (must never be selected!)
        mk_entry(8, "thought_founder", 6.5, "Noisy Channel"),
    ]

    selected = select_daily_top_n(
        pool,
        cfg.profile,
        max_total=4,
        exclude_tracks={"daily_news", "hot_paper"},
    )
    assert len(selected) == 4
    assert all(e.composite_score >= cfg.profile.selection.min_composite_score for e in selected)
    assert sum(1 for e in selected if e.source_name == "AI Engineer") <= 1
    assert "item:8" not in {e.item_id for e in selected}

    # Exact 2+2 balance across thought_founder and agent_coding
    for track_id in ("thought_founder", "agent_coding"):
        count = sum(1 for e in selected if e.track == track_id)
        assert count == 2, f"Expected 2 items for {track_id}, got {count}"

    assert [e.rank for e in selected] == [1, 2, 3, 4]
    scores = [e.composite_score for e in selected]
    assert scores == sorted(scores, reverse=True)

    # Pure math-theory papers rejected; applied coding/agent papers kept
    assert _is_pure_theory_paper("Minimax Lower Bounds for Non-Convex Optimization", "We prove a PAC-Bayes convergence rate theorem.")
    assert not _is_pure_theory_paper("Code2Pref: Visual Code as an Interface for Multimodal Agents", "We build a coding agent benchmark.")
    assert _is_ai_relevant_text("Sand.ai 开源视频模型 MAGI-2")
    assert not _is_ai_relevant_text("某连锁咖啡品牌宣布降价促销")


def test_stale_content_gate_and_citation_signal_extractors() -> None:
    ref_dt = datetime(2026, 12, 30, tzinfo=UTC)
    old_reupload = _make_item(
        "yt:old23",
        "Deep Learning Foundations (NeurIPS 2023)",
        published_at=ref_dt - timedelta(days=2),
    )
    assert detect_stale_content(old_reupload, reference_date=ref_dt, max_age_days=30) == "stale_recording_year:2023"

    aged_item = _make_item(
        "yt:old60d",
        "Fresh Title Without Year",
        published_at=ref_dt - timedelta(days=45),
    )
    assert detect_stale_content(aged_item, reference_date=ref_dt, max_age_days=30) == "too_old:45d>30d"

    retrospective_2026 = _make_item(
        "yt:retro26",
        "Scaling Laws From 2023 to 2026: What Changed",
        published_at=ref_dt - timedelta(days=3),
    )
    assert detect_stale_content(retrospective_2026, reference_date=ref_dt, max_age_days=30) is None

    text = "Papers: https://arxiv.org/abs/2210.10749v2 and arXiv:2405.12345. Code: https://github.com/pytorch/pytorch and https://github.com/topics/ai"
    assert extract_arxiv_ids(text) == ["2210.10749", "2405.12345"]
    assert extract_github_repos(text) == [("pytorch", "pytorch")]
    assert parse_compact_count("17,907 views") == 17907
    assert parse_compact_count("1.4K") == 1400

    fake_html = '"lengthSeconds":"3600","videoViewCountRenderer":{"viewCount":{"simpleText":"17,907 views"}},"dateText":{"simpleText":"Dec 18, 2026"},like this video along with 420 other'
    stats = extract_youtube_watch_stats(fake_html)
    assert stats["duration_seconds"] == 3600
    assert stats["views"] == 17907
    assert stats["likes"] == 420
    assert stats["published_at"].year == 2026

    sig = CommunitySignals(
        views=18500,
        likes=620,
        comments=45,
        hn_points=142,
        hn_comments=68,
        cited_papers_count=2,
        total_paper_citations=463,
        github_repos_count=1,
        total_github_stars=12400,
        cross_source_mentions=2,
    )
    heat = compute_discussion_heat_score(sig, is_curated_source=True)
    assert heat >= 8.5
    summary = format_proof_summary(sig)
    assert "HN 142 分" in summary
    assert "463 引用" in summary

    x_links = extract_x_status_urls(
        "Thread: https://x.com/karpathy/status/1886192184808149383 and https://twitter.com/poteto/status/1999123456789012345"
    )
    assert [(h, sid) for h, sid, _ in x_links] == [
        ("karpathy", "1886192184808149383"),
        ("poteto", "1999123456789012345"),
    ]
    x_search = build_x_search_url(_make_item("yt:Q5BaZu80m9g", "Lecture 126: Together Compiler | GPU MODE"))
    assert "x.com/search?" in x_search and "Q5BaZu80m9g" in x_search


def test_podcast_script_filters_and_scrubber() -> None:
    from ai_signal.podcast.scriptwriter import is_too_niche_for_podcast, scrub_spoken_text

    cleaned = scrub_spoken_text("震惊！硬墙和原核生物太猛了，$1100搞定——https://example.com/a")
    assert "！" not in cleaned and "!" not in cleaned
    assert "硬墙" not in cleaned and "原核生物" not in cleaned
    assert "1100 美元" in cleaned
    assert "https://" not in cleaned

    now = datetime.now(UTC)
    rubric = RubricScores(
        rd_nourishment=8.0,
        frontier_depth=8.0,
        first_principles=8.0,
        longevity=8.0,
        signal_density=8.0,
    )
    gpu_entry = CuratedEntry(
        item_id="gpu:1",
        track="agent_coding",
        track_label="Agent & Coding 工程",
        media_format=MediaFormat.VIDEO,
        language="en",
        original_title="Together Compiler CUDA Graph Megakernel",
        zh_title="Together 编译器：GPU 内核优化",
        one_line_thesis="CUDA kernel optimization",
        why_not_news="Deep kernel talk",
        rubric=rubric,
        composite_score=8.1,
        url="https://example.com/gpu",
        source_name="GPU MODE",
        published_at=now,
    )
    agent_entry = gpu_entry.model_copy(
        update={
            "item_id": "agent:1",
            "original_title": "Greptile Founder on AI Code Review",
            "zh_title": "Greptile 老板聊 AI 创业护城河",
            "one_line_thesis": "AI product moats decay every 3 months",
            "source_name": "Latent Space",
        }
    )
    assert is_too_niche_for_podcast(gpu_entry) is True
    assert is_too_niche_for_podcast(agent_entry) is False


def test_commercial_protagonist_ranking_auditor_and_researcher(tmp_path: Path) -> None:
    from ai_signal.models import DailyDigest, PodcastChapter, PodcastEpisode, PodcastSegment
    from ai_signal.podcast.distribution import generate_and_write_promo_pack
    from ai_signal.podcast.researcher import extract_protagonist_queries
    from ai_signal.podcast.scriptwriter import _pick_deep_dive_and_news, audit_podcast_script

    now = datetime.now(UTC)
    rubric = RubricScores(
        rd_nourishment=8.0,
        frontier_depth=8.0,
        first_principles=8.0,
        longevity=8.0,
        signal_density=8.0,
    )
    academic_entry = CuratedEntry(
        item_id="acad:1",
        track="thought_founder",
        track_label="大佬思想 & 创业方向",
        media_format=MediaFormat.VIDEO,
        language="en",
        original_title="Why Vision and Language Models Converge on One Reality — Phillip Isola",
        zh_title="MIT Phillip Isola 聊视觉与语言模型的收敛、柏拉图表征假说与开放性",
        one_line_thesis="不同模态的模型在嵌入空间趋向收敛",
        why_not_news="Deep theory talk",
        rubric=rubric,
        composite_score=8.43,
        url="https://example.com/acad",
        source_name="Machine Learning Street Talk",
        published_at=now,
    )
    commercial_entry = CuratedEntry(
        item_id="comm:1",
        track="thought_founder",
        track_label="大佬思想 & 创业方向",
        media_format=MediaFormat.PODCAST,
        language="en",
        original_title="The Future of Computing Is a Conversation — Kwindla Hultman Kramer, Deepgram",
        zh_title="Deepgram 创始人聊实时语音 AI 架构：快循环、Pipecat 与实验室优先级",
        one_line_thesis="语音 Agent 的商业落地与大厂注意力分化",
        why_not_news="Founder interview",
        rubric=rubric,
        composite_score=7.61,
        url="https://example.com/deepgram",
        source_name="Latent Space: The AI Engineer Podcast",
        published_at=now,
    )
    digest = DailyDigest(date="2027-01-02", issue_number=5, entries=[academic_entry, commercial_entry])
    _, protagonist, _ = _pick_deep_dive_and_news(digest)
    assert protagonist is not None
    assert protagonist.item_id == "comm:1"

    queries = extract_protagonist_queries(commercial_entry)
    assert queries and any("Deepgram" in q for q in queries)

    bad_audit = audit_podcast_script(
        "视觉与语言模型为何在底层指向同一结构？",
        [PodcastSegment(segment_id="01_intro_1", text="想象一下，这个滑跪速度太快了。")],
    )
    assert bad_audit["passed"] is False
    assert "title_too_academic" in bad_audit["issues"]
    assert bad_audit["cliche_count"] >= 2

    cfg = load_config(ROOT)
    cfg = cfg.model_copy(update={"archive_dir": tmp_path})
    ep = PodcastEpisode(
        episode_title="大模型巨头全扑向写代码，语音 AI 创业公司为何反而迎来窗口期？",
        summary="Deepgram 创始人拆解实时语音 AI 的商业窗口与体验卡点。",
        audio_rel_path="audio/episodes/2027-01-02-deadbeef.mp3",
        duration_seconds=610,
        listener_question="你平时和语音 AI 对话时，最受不了它慢半拍还是爱抢话？",
        chapters=[PodcastChapter(timestamp="00:00", seconds=0, title="早安开场")],
        segments=[PodcastSegment(segment_id="01_intro_1", text="早上好，这里是 AI早高峰。")],
    )
    promo_file = generate_and_write_promo_pack(digest, ep, cfg, llm=None)
    assert promo_file.exists()
    content = promo_file.read_text(encoding="utf-8")
    assert "即刻 / X" in content and "小红书 3 图卡片文案" in content and "朋友圈极简推荐语" in content

    # Verify 14-day cross-episode memory recall & AI summary-speak detector
    from ai_signal.podcast.researcher import recall_episode_memory

    mem_hits = recall_episode_memory(["Anthropic"], ROOT / "state", "2027-01-02", lookback_days=14)
    assert len(mem_hits) >= 1 and any("anthropic" in h.lower() for h in mem_hits)

    summary_audit = audit_podcast_script(
        "大厂动态",
        [
            PodcastSegment(
                segment_id="02_news_n1_2",
                text="之所以引发如此高的关注，背景在于模型竞争白热化。两件事指向同一个现实，打在不同的行业痛点上。",
            )
        ],
    )
    assert summary_audit["summary_speak_count"] >= 2
    assert any(x.startswith("ai_summary_speak:") for x in summary_audit["issues"])
