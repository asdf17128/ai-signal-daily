from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class MediaFormat(StrEnum):
    VIDEO = "video"
    PODCAST = "podcast"
    PAPER = "paper"
    NEWS_DIGEST = "news_digest"


class DiscoveryLayer(StrEnum):
    CURATED_FEED = "curated_feed"
    PEOPLE_RADAR = "people_radar"
    TOPIC_RADAR = "topic_radar"
    COMMUNITY_HN = "community_hn"
    PAPER_TRENDING = "paper_trending"
    DAILY_NEWS = "daily_news"


class NewsBriefItem(BaseModel):
    """One concise, verifiable news item inside the daily AI news roundup."""

    category: str = "产业与动态"  # 模型与研究 | 开源与工具 | 产业与动态
    headline: str
    summary: str
    url: str
    source_name: str = ""
    heat_label: str = ""


class ChapterMarker(BaseModel):
    timestamp: str = Field(..., description="Timestamp formatted as MM:SS or HH:MM:SS")
    seconds: int = Field(0, ge=0)
    title: str = Field(..., description="Concise Chinese/bilingual chapter takeaway")


class TranscriptBundle(BaseModel):
    text: str = ""
    full_text: str = ""
    source: str = "none"  # youtube_captions, yt_dlp_subs, podcast_transcript, local_asr_mlx_audio, show_notes
    language: str = "en"
    word_count: int = 0
    sampled: bool = False
    chapters: list[ChapterMarker] = Field(default_factory=list)


class MediaItem(BaseModel):
    """Canonical representation of an ingested video or podcast episode."""

    item_id: str = Field(..., description="Deterministic dedup key (e.g. yt:<id> or pod:<hash>)")
    title: str
    url: str
    media_format: MediaFormat
    source_id: str
    source_name: str
    author: str = ""
    published_at: datetime
    description: str = ""
    duration_seconds: int | None = None
    thumbnail_url: str = ""
    audio_url: str = ""
    transcript_url: str = ""
    language: str = "en"
    track_hint: str = "frontier_thought"
    discovery_layer: DiscoveryLayer = DiscoveryLayer.CURATED_FEED
    discovery_label: str = ""
    source_priority: float = 1.0
    strict_filter: bool = False
    matched_person: str = ""
    external_signals: dict[str, Any] = Field(default_factory=dict)
    transcript: TranscriptBundle | None = None

    @property
    def youtube_video_id(self) -> str | None:
        if self.item_id.startswith("yt:"):
            return self.item_id[3:]
        return None


class CitedReference(BaseModel):
    """A verifiable external reference (academic paper, open-source repo, or peer discussion)."""

    kind: str = "web"  # paper, github, hn_discussion, web
    title: str
    url: str
    metric_label: str = ""
    metric_value: int = 0
    year: int | None = None


class CommunitySignals(BaseModel):
    """Objective discussion heat & verifiable citation proof attached to a curated item."""

    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    hn_points: int = 0
    hn_comments: int = 0
    hn_submissions: int = 0
    hn_url: str = ""
    hn_top_comments: list[str] = Field(default_factory=list)
    x_posts_count: int = 0
    x_total_likes: int = 0
    x_search_url: str = ""
    x_top_posts: list[str] = Field(default_factory=list)
    cross_source_mentions: int = 1
    cited_papers_count: int = 0
    total_paper_citations: int = 0
    github_repos_count: int = 0
    total_github_stars: int = 0
    references: list[CitedReference] = Field(default_factory=list)
    discussion_heat_score: float = Field(0.0, ge=0.0, le=10.0)
    proof_summary: str = ""


class TriageDecision(BaseModel):
    """Output of Stage 1 fast anti-news & depth triage."""

    item_id: str
    keep: bool
    is_news_or_hype: bool = False
    is_stale_or_reupload: bool = False
    preliminary_score: float = Field(0.0, ge=0.0, le=10.0)
    track: str = "frontier_thought"
    reason: str = ""


class RubricScores(BaseModel):
    rd_nourishment: float = Field(..., ge=0.0, le=10.0)
    frontier_depth: float = Field(..., ge=0.0, le=10.0)
    first_principles: float = Field(..., ge=0.0, le=10.0)
    longevity: float = Field(..., ge=0.0, le=10.0)
    signal_density: float = Field(..., ge=0.0, le=10.0)
    community_citation: float = Field(7.0, ge=0.0, le=10.0)

    def weighted_average(self, weights: dict[str, float]) -> float:
        total_w = sum(weights.values()) or 1.0
        score = (
            self.rd_nourishment * weights.get("rd_nourishment", 0.25)
            + self.frontier_depth * weights.get("frontier_depth", 0.22)
            + self.first_principles * weights.get("first_principles", 0.18)
            + self.longevity * weights.get("longevity", 0.14)
            + self.signal_density * weights.get("signal_density", 0.11)
            + self.community_citation * weights.get("community_citation", 0.10)
        )
        return round(score / total_w, 2)


class DeepDiveModule(BaseModel):
    """One self-contained technical deep-dive section extracted from the full transcript."""

    heading: str
    timestamp: str = ""
    seconds: int = Field(0, ge=0)
    core_argument: str
    technical_details: list[str] = Field(default_factory=list)
    evidence_or_numbers: str = ""


class ConceptComparison(BaseModel):
    """Structured architecture / methodology trade-off comparison."""

    topic: str
    approach_a: str
    approach_b: str
    tradeoff_verdict: str


class MasteryQuestion(BaseModel):
    """Self-check question and reference key to verify deep comprehension."""

    question: str
    answer_key: str


class StudyDossier(BaseModel):
    """Self-contained deep study guide synthesized from full transcript so studying it suffices."""

    problem_context: str = ""
    deep_modules: list[DeepDiveModule] = Field(default_factory=list)
    tradeoff_matrix: list[ConceptComparison] = Field(default_factory=list)
    pitfalls_and_antipatterns: list[str] = Field(default_factory=list)
    engineering_playbook: list[str] = Field(default_factory=list)
    mastery_checks: list[MasteryQuestion] = Field(default_factory=list)
    glossary: list[str] = Field(default_factory=list)
    community_reactions: list[str] = Field(default_factory=list)
    estimated_study_minutes: int = Field(10, ge=1)


class CuratedEntry(BaseModel):
    """Fully evaluated, Chinese-synthesized high-signal entry."""

    item_id: str
    rank: int = 0
    track: str
    track_label: str
    media_format: MediaFormat
    language: str
    original_title: str
    zh_title: str
    one_line_thesis: str
    why_not_news: str
    key_insights: list[str] = Field(default_factory=list)
    rd_takeaways: list[str] = Field(default_factory=list)
    target_audience: str = ""
    notable_quote: str = ""
    chapters: list[ChapterMarker] = Field(default_factory=list)
    tags: list[str] = Field(default_factory=list)
    news_items: list[NewsBriefItem] = Field(default_factory=list)
    study_dossier: StudyDossier | None = None
    community_signals: CommunitySignals = Field(default_factory=CommunitySignals)
    rubric: RubricScores
    composite_score: float = Field(..., ge=0.0, le=10.0)
    url: str
    source_name: str
    author: str = ""
    published_at: datetime
    duration_seconds: int | None = None
    thumbnail_url: str = ""
    discovery_layer: DiscoveryLayer = DiscoveryLayer.CURATED_FEED
    discovery_label: str = ""
    matched_person: str = ""
    transcript_source: str = "none"
    transcript_words: int = 0
    evaluated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class PipelineStats(BaseModel):
    ingested_total: int = 0
    after_stage0_heuristics: int = 0
    after_stage1_triage: int = 0
    transcripts_fetched: int = 0
    stage2_evaluated: int = 0
    backlog_pool_size: int = 0
    selected_count: int = 0
    llm_provider: str = ""
    llm_model: str = ""
    prompt_tokens: int = 0
    completion_tokens: int = 0


class PodcastChapter(BaseModel):
    """Exact audio chapter marker computed from the mastered episode timeline."""

    timestamp: str  # MM:SS
    seconds: int = Field(0, ge=0)
    title: str


class PodcastSegment(BaseModel):
    """Single spoken unit inside a podcast episode script."""

    segment_id: str
    chapter_title: str = ""
    cue_before: str = "none"  # intro | tick | bridge | outro_under | none
    pause_after: float = 0.20
    bed: bool = False  # True = light 104 BPM morning coffee pulse bed underneath (intro & news flash)
    text: str


class PodcastEpisode(BaseModel):
    """Published podcast episode metadata linked to a DailyDigest."""

    episode_title: str
    summary: str
    audio_rel_path: str  # e.g. audio/episodes/2026-12-30-9a399861.mp3
    audio_bytes: int = 0
    duration_seconds: int = 0
    tts_model: str = ""
    listener_question: str = ""  # Shownotes top comment hook (inspired by 声动早咖啡)
    editorial_audit: dict[str, Any] = Field(default_factory=dict)
    promo_rel_path: str = ""  # e.g. archive/2027-01-02-promo.md
    chapters: list[PodcastChapter] = Field(default_factory=list)
    segments: list[PodcastSegment] = Field(default_factory=list)
    shownotes_html: str = ""
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))


class DailyDigest(BaseModel):
    date: str  # YYYY-MM-DD
    issue_number: int = 1
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    editorial_overview: str = ""
    learning_roadmap: str = ""
    entries: list[CuratedEntry] = Field(default_factory=list)
    podcast: PodcastEpisode | None = None
    stats: PipelineStats = Field(default_factory=PipelineStats)
