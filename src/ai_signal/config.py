from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, Field


class SiteConfig(BaseModel):
    title: str = "AI Signal Daily"
    subtitle: str = "每日 AI 研发养分精选 · 去新闻化、重原理与一线实战"
    description: str = ""
    language: str = "zh-CN"
    custom_domain: str = ""
    base_url: str = ""


class QualityDimensionSpec(BaseModel):
    name: str
    weight: float = 0.2
    question: str = ""
    anchor_high: str = ""
    anchor_low: str = ""


class CalibrationAnchors(BaseModel):
    gold_9_5: list[str] = Field(default_factory=list)
    pass_7_5: list[str] = Field(default_factory=list)
    reject_below_5: list[str] = Field(default_factory=list)


class QualityDefinitionConfig(BaseModel):
    core_principle: str = ""
    dimensions: dict[str, QualityDimensionSpec] = Field(default_factory=dict)
    calibration_anchors: CalibrationAnchors = Field(default_factory=CalibrationAnchors)


class SelectionConfig(BaseModel):
    daily_target: int = 10
    min_composite_score: float = 7.2
    max_per_source: int = 2
    max_per_person: int = 2
    max_chinese_items: int = 3
    lookback_hours: int = 96
    radar_lookback_days: int = 14
    backlog_max_age_days: int = 21
    min_duration_seconds: int = 480
    max_stage1_candidates: int = 60
    max_stage2_deep_eval: int = 24


class TrackConfig(BaseModel):
    label: str
    short_label: str
    min_items: int = 2
    max_items: int = 4
    weight: float = 1.0
    description: str = ""


class AntiNewsConfig(BaseModel):
    hard_reject_patterns: list[str] = Field(default_factory=list)
    soft_penalty_keywords: list[str] = Field(default_factory=list)
    editorial_rules: list[str] = Field(default_factory=list)


class UserFeedbackConfig(BaseModel):
    boost_keywords: list[str] = Field(default_factory=list)
    blocked_channels: list[str] = Field(default_factory=list)
    blocked_keywords: list[str] = Field(default_factory=list)


class ProfileConfig(BaseModel):
    site: SiteConfig = Field(default_factory=SiteConfig)
    quality_definition: QualityDefinitionConfig = Field(default_factory=QualityDefinitionConfig)
    selection: SelectionConfig = Field(default_factory=SelectionConfig)
    tracks: dict[str, TrackConfig] = Field(default_factory=dict)
    rubric_weights: dict[str, float] = Field(
        default_factory=lambda: {
            "rd_nourishment": 0.28,
            "frontier_depth": 0.24,
            "first_principles": 0.20,
            "longevity": 0.16,
            "signal_density": 0.12,
        }
    )
    anti_news: AntiNewsConfig = Field(default_factory=AntiNewsConfig)
    user_feedback: UserFeedbackConfig = Field(default_factory=UserFeedbackConfig)


class YouTubeChannelSource(BaseModel):
    id: str
    name: str
    channel_id: str | None = None
    handle: str | None = None
    channel_url: str | None = None
    track: str = "frontier_thought"
    language: str = "en"
    priority: float = 1.0
    strict_filter: bool = False
    min_duration_seconds: int | None = None
    notes: str = ""
    enabled: bool = True


class PodcastSource(BaseModel):
    id: str
    name: str
    feed_url: str | None = None
    apple_podcast_id: str | None = None
    track: str = "frontier_thought"
    language: str = "en"
    priority: float = 1.0
    strict_filter: bool = False
    min_duration_seconds: int | None = None
    notes: str = ""
    enabled: bool = True


class SourcesConfig(BaseModel):
    youtube_channels: list[YouTubeChannelSource] = Field(default_factory=list)
    podcasts: list[PodcastSource] = Field(default_factory=list)


class PersonWatch(BaseModel):
    name: str
    aliases: list[str] = Field(default_factory=list)
    track: str = "frontier_thought"
    boost: float = 1.2
    notes: str = ""


class PeopleRadarConfig(BaseModel):
    enabled: bool = True
    max_results_per_query: int = 4
    people: list[PersonWatch] = Field(default_factory=list)


class TopicQuery(BaseModel):
    query: str
    track: str = "frontier_thought"
    notes: str = ""


class TopicRadarConfig(BaseModel):
    enabled: bool = True
    max_results_per_query: int = 3
    queries: list[TopicQuery] = Field(default_factory=list)


class HackerNewsDiscoveryConfig(BaseModel):
    enabled: bool = True
    min_points: int = 50
    lookback_hours: int = 120
    queries: list[str] = Field(default_factory=lambda: ["youtube.com", "youtu.be", "podcast"])
    allowed_media_domains: list[str] = Field(default_factory=list)
    ai_relevance_keywords: list[str] = Field(default_factory=list)


class CommunityDiscoveryConfig(BaseModel):
    hacker_news: HackerNewsDiscoveryConfig = Field(default_factory=HackerNewsDiscoveryConfig)


class WatchlistConfig(BaseModel):
    people_radar: PeopleRadarConfig = Field(default_factory=PeopleRadarConfig)
    topic_radar: TopicRadarConfig = Field(default_factory=TopicRadarConfig)
    community_discovery: CommunityDiscoveryConfig = Field(default_factory=CommunityDiscoveryConfig)


class RuntimeConfig(BaseModel):
    root_dir: Path
    config_dir: Path
    state_dir: Path
    site_dir: Path
    archive_dir: Path
    llm_provider: str = "gemini"
    llm_api_key: str = ""
    llm_model: str = "gemini-2.5-flash"
    llm_triage_model: str = ""
    llm_base_url: str = ""
    youtube_api_key: str = ""
    site_base_url: str = ""
    profile: ProfileConfig
    sources: SourcesConfig
    watchlist: WatchlistConfig


def _load_yaml(path: Path) -> dict[str, Any]:
    if not path.exists():
        raise FileNotFoundError(f"Required config file not found: {path}")
    with path.open("r", encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    return data or {}


def _load_dotenv(env_path: Path) -> None:
    if not env_path.exists():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def load_config(root_dir: str | Path | None = None) -> RuntimeConfig:
    root = Path(root_dir or Path.cwd()).resolve()
    _load_dotenv(root / ".env")

    config_dir = root / "config"
    profile = ProfileConfig.model_validate(_load_yaml(config_dir / "profile.yaml"))
    sources = SourcesConfig.model_validate(_load_yaml(config_dir / "sources.yaml"))
    watchlist = WatchlistConfig.model_validate(_load_yaml(config_dir / "watchlist.yaml"))

    llm_provider = os.getenv("LLM_PROVIDER", "gemini").strip().lower()
    llm_model = os.getenv("LLM_MODEL", "gemini-2.5-flash").strip()
    llm_triage_model = os.getenv("LLM_TRIAGE_MODEL", "").strip() or llm_model

    site_base_url = (
        os.getenv("SITE_BASE_URL", "").strip().rstrip("/")
        or profile.site.base_url.strip().rstrip("/")
    )

    return RuntimeConfig(
        root_dir=root,
        config_dir=config_dir,
        state_dir=root / "state",
        site_dir=root / "site",
        archive_dir=root / "archive",
        llm_provider=llm_provider,
        llm_api_key=os.getenv("LLM_API_KEY", "").strip(),
        llm_model=llm_model,
        llm_triage_model=llm_triage_model,
        llm_base_url=os.getenv("LLM_BASE_URL", "").strip(),
        youtube_api_key=os.getenv("YOUTUBE_API_KEY", "").strip(),
        site_base_url=site_base_url,
        profile=profile,
        sources=sources,
        watchlist=watchlist,
    )
