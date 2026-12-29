from __future__ import annotations

from datetime import UTC, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field


class MediaFormat(StrEnum):
    VIDEO = "video"
    PODCAST = "podcast"


class DiscoveryLayer(StrEnum):
    CURATED_FEED = "curated_feed"
    PEOPLE_RADAR = "people_radar"
    TOPIC_RADAR = "topic_radar"
    COMMUNITY_HN = "community_hn"


class ChapterMarker(BaseModel):
    timestamp: str = Field(..., description="Timestamp formatted as MM:SS or HH:MM:SS")
    seconds: int = Field(0, ge=0)
    title: str = Field(..., description="Concise Chinese/bilingual chapter takeaway")


class TranscriptBundle(BaseModel):
    text: str = ""
    source: str = "none"  # youtube_captions, yt_dlp_subs, podcast_transcript, show_notes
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


class TriageDecision(BaseModel):
    """Output of Stage 1 fast anti-news & depth triage."""

    item_id: str
    keep: bool
    is_news_or_hype: bool = False
    preliminary_score: float = Field(0.0, ge=0.0, le=10.0)
    track: str = "frontier_thought"
    reason: str = ""


class RubricScores(BaseModel):
    rd_nourishment: float = Field(..., ge=0.0, le=10.0)
    frontier_depth: float = Field(..., ge=0.0, le=10.0)
    first_principles: float = Field(..., ge=0.0, le=10.0)
    longevity: float = Field(..., ge=0.0, le=10.0)
    signal_density: float = Field(..., ge=0.0, le=10.0)

    def weighted_average(self, weights: dict[str, float]) -> float:
        total_w = sum(weights.values()) or 1.0
        score = (
            self.rd_nourishment * weights.get("rd_nourishment", 0.28)
            + self.frontier_depth * weights.get("frontier_depth", 0.24)
            + self.first_principles * weights.get("first_principles", 0.20)
            + self.longevity * weights.get("longevity", 0.16)
            + self.signal_density * weights.get("signal_density", 0.12)
        )
        return round(score / total_w, 2)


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


class DailyDigest(BaseModel):
    date: str  # YYYY-MM-DD
    issue_number: int = 1
    generated_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    editorial_overview: str = ""
    entries: list[CuratedEntry] = Field(default_factory=list)
    stats: PipelineStats = Field(default_factory=PipelineStats)
