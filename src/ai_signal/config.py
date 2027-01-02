from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, Field, model_validator

LOCAL_HOSTNAMES = {"127.0.0.1", "localhost", "::1", "0.0.0.0"}

DEFAULT_RUBRIC_WEIGHTS: dict[str, float] = {
    "rd_nourishment": 0.25,
    "frontier_depth": 0.22,
    "first_principles": 0.18,
    "longevity": 0.14,
    "signal_density": 0.11,
    "community_citation": 0.10,
}


def is_local_url(url: str) -> bool:
    if not url:
        return False
    try:
        host = (urlparse(url).hostname or "").lower()
    except ValueError:
        return False
    return host in LOCAL_HOSTNAMES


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
    daily_target: int = 6
    min_composite_score: float = 7.2
    max_per_source: int = 1
    max_per_person: int = 1
    max_chinese_items: int = 2
    lookback_hours: int = 336
    radar_lookback_days: int = 14
    max_content_age_days: int = 30
    backlog_max_age_days: int = 21
    min_duration_seconds: int = 480
    max_stage1_candidates: int = 50
    max_stage2_deep_eval: int = 16
    require_full_transcript: bool = True
    min_transcript_words: int = 500
    generate_study_dossier: bool = True
    study_dossier_max_chars: int = 24000
    enable_daily_news: bool = True
    enable_hot_paper: bool = True
    paper_lookback_days: int = 7
    news_lookback_hours: int = 48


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


class PodcastAudienceConfig(BaseModel):
    persona_id: str = "persona_a_tech_commuter"
    persona_name: str = "科技与互联网泛职场通勤族"
    who: str = "26–38 岁产品经理、运营、设计师、投资人、业务负责人与非 AI 算法方向的互联网从业者"
    listening_scenario: str = (
        "工作日早高峰地铁、洗漱或开车时的 10 分钟伴随收听"
        "（注意力约 60%，不能回看，极易因抽象黑话或平铺直叙走神）"
    )
    core_needs: list[str] = Field(
        default_factory=lambda: [
            "这事跟我手头用的产品、工作流、饭碗或所在行业有什么直接关系？",
            "早上到公司和老板或同事闲聊时，我能顺口抛出一句什么高含金量的观察（社交货币）？",
            "海外发生的变化，落到国内产品生态（豆包、DeepSeek、Kimi、微信、字节、国内职场）意味着什么？",
        ]
    )
    max_unfamiliar_terms_per_episode: int = 1
    enable_persona_critic: bool = True
    persona_critic_min_score: float = 8.2
    boost_signals: list[str] = Field(default_factory=list)
    demote_signals: list[str] = Field(default_factory=list)
    jargon_plain_map: dict[str, str] = Field(default_factory=dict)


class PodcastConfig(BaseModel):
    title: str = "AI Signal Daily · 每日 AI 信号"
    subtitle: str = "写给一线 Builders 与聪明听众的每日 15 分钟硬核 AI 播客"
    description: str = (
        "面向一线开发者、产品人与创业者，也欢迎所有想看懂 AI 真实进展的聪明听众。"
        "每天 15–20 分钟，剥掉二手通稿和营销焦虑，专业接地气、硬核又有趣生动地聊透全球最值得关注的 AI 一手访谈、实用论文与工程真相。"
    )
    author: str = "AI Signal Daily"
    owner_name: str = "AI Signal Daily"
    owner_email: str = "podcast@vinividivici.top"
    language: str = "zh-cn"
    category: str = "Technology"
    explicit: bool = False
    cover_rel_path: str = "assets/podcast-cover.jpg"
    tts_model: str = "mlx-community/VoxCPM2-8bit"
    ref_audio_path: str = "voice_ref/host_ref_44k.wav"
    ref_text: str = (
        "你可以顺手听听这套音效的感觉，等你那段十五秒原声放到目录报告给我，"
        "我就直接把你的克隆原声和这个转场的效果直接放在里面，合成出这个 round two 试听样板推送上线。"
    )
    prompt_audio_path: str = ""
    prompt_text: str = ""
    target_minutes: int = 16
    batch_segments_per_worker: int = 3
    mlx_cache_limit_mb: int = 256
    tts_cfg_value: float = 2.0
    tts_inference_timesteps: int = 24
    tts_seed: int = 42
    tts_use_controllable_cloning: bool = False
    tts_instruct_upper: str = (
        "语速稍快，声音干净明亮，语气轻松有精神、带一点聊天式的停顿和重音变化，像优质晨间商业播客"
    )
    tts_instruct_lower: str = (
        "语速轻快自然，吐字清晰，像晨间科技播客主播和朋友喝咖啡聊天一样温润松弛、有抑扬顿挫，声音干净温暖"
    )
    audience: PodcastAudienceConfig = Field(default_factory=PodcastAudienceConfig)


class ProfileConfig(BaseModel):
    site: SiteConfig = Field(default_factory=SiteConfig)
    podcast: PodcastConfig = Field(default_factory=PodcastConfig)
    quality_definition: QualityDefinitionConfig = Field(default_factory=QualityDefinitionConfig)
    selection: SelectionConfig = Field(default_factory=SelectionConfig)
    tracks: dict[str, TrackConfig] = Field(default_factory=dict)
    rubric_weights: dict[str, float] = Field(default_factory=dict)
    anti_news: AntiNewsConfig = Field(default_factory=AntiNewsConfig)
    user_feedback: UserFeedbackConfig = Field(default_factory=UserFeedbackConfig)

    @model_validator(mode="after")
    def _sync_rubric_weights(self) -> ProfileConfig:
        # Derive rubric_weights from quality_definition.dimensions when omitted (single source of truth)
        if not self.rubric_weights:
            if self.quality_definition.dimensions:
                self.rubric_weights = {
                    k: spec.weight for k, spec in self.quality_definition.dimensions.items()
                }
            else:
                self.rubric_weights = dict(DEFAULT_RUBRIC_WEIGHTS)
        return self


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


class NewsFeedSource(BaseModel):
    id: str
    name: str
    feed_url: str
    category_hint: str = "产业与动态"
    priority: float = 1.0
    enabled: bool = True


class SourcesConfig(BaseModel):
    youtube_channels: list[YouTubeChannelSource] = Field(default_factory=list)
    podcasts: list[PodcastSource] = Field(default_factory=list)
    news_feeds: list[NewsFeedSource] = Field(default_factory=list)


class PersonWatch(BaseModel):
    name: str
    aliases: list[str] = Field(default_factory=list)
    track: str = "frontier_thought"
    boost: float = 1.2
    notes: str = ""


class PeopleRadarConfig(BaseModel):
    enabled: bool = True
    max_results_per_query: int = 4
    max_aliases_per_person: int = 3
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
    llm_timeout: float = 120.0
    llm_use_json_mode: bool = True
    llm_extra_body: dict[str, Any] = Field(default_factory=dict)
    # Optional hybrid flagship editor model used ONLY for final podcast writing/editorial polish (~1 call/day)
    podcast_editor_provider: str = ""
    podcast_editor_api_key: str = ""
    podcast_editor_model: str = ""
    podcast_editor_base_url: str = ""
    youtube_api_key: str = ""
    x_bearer_token: str = ""
    ytdlp_cookies_from_browser: str = ""
    ytdlp_cookies_file: str = ""
    audio_asr_backend: str = "none"
    audio_asr_model: str = ""
    audio_asr_max_minutes: int = 150
    audio_asr_chunk_minutes: int = 5
    site_base_url: str = ""
    profile: ProfileConfig
    sources: SourcesConfig
    watchlist: WatchlistConfig

    @property
    def llm_configured(self) -> bool:
        if self.llm_api_key:
            return True
        return (
            self.llm_provider in ("openai", "openai_compatible", "deepseek", "openrouter", "local")
            and is_local_url(self.llm_base_url)
        )

    @property
    def podcast_editor_configured(self) -> bool:
        if not (self.podcast_editor_provider and self.podcast_editor_model):
            return False
        if self.podcast_editor_api_key:
            return True
        return is_local_url(self.podcast_editor_base_url)


def _parse_bool_env(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() not in ("0", "false", "no", "off")


def _parse_extra_body_env() -> dict[str, Any]:
    extra: dict[str, Any] = {}
    raw_json = os.getenv("LLM_EXTRA_BODY", "").strip()
    if raw_json:
        parsed = json.loads(raw_json)
        if not isinstance(parsed, dict):
            raise ValueError("LLM_EXTRA_BODY must be a JSON object")
        extra.update(parsed)

    raw_thinking = os.getenv("LLM_ENABLE_THINKING", "").strip()
    if raw_thinking:
        enable_thinking = raw_thinking.lower() not in ("0", "false", "no", "off")
        ctk = extra.get("chat_template_kwargs")
        if not isinstance(ctk, dict):
            ctk = {}
            extra["chat_template_kwargs"] = ctk
        ctk.setdefault("enable_thinking", enable_thinking)
    return extra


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
    llm_timeout = float(os.getenv("LLM_TIMEOUT", "120").strip() or "120")
    llm_use_json_mode = _parse_bool_env("LLM_USE_JSON_MODE", default=True)
    llm_extra_body = _parse_extra_body_env()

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
        llm_timeout=llm_timeout,
        llm_use_json_mode=llm_use_json_mode,
        llm_extra_body=llm_extra_body,
        podcast_editor_provider=os.getenv("LLM_PODCAST_EDITOR_PROVIDER", "").strip().lower(),
        podcast_editor_api_key=os.getenv("LLM_PODCAST_EDITOR_API_KEY", "").strip(),
        podcast_editor_model=os.getenv("LLM_PODCAST_EDITOR_MODEL", "").strip(),
        podcast_editor_base_url=os.getenv("LLM_PODCAST_EDITOR_BASE_URL", "").strip(),
        youtube_api_key=os.getenv("YOUTUBE_API_KEY", "").strip(),
        x_bearer_token=os.getenv("X_BEARER_TOKEN", "").strip(),
        ytdlp_cookies_from_browser=os.getenv("YTDLP_COOKIES_FROM_BROWSER", "").strip(),
        ytdlp_cookies_file=os.getenv("YTDLP_COOKIES_FILE", "").strip(),
        audio_asr_backend=os.getenv("AUDIO_ASR_BACKEND", "none").strip().lower() or "none",
        audio_asr_model=os.getenv("AUDIO_ASR_MODEL", "").strip(),
        audio_asr_max_minutes=int(os.getenv("AUDIO_ASR_MAX_MINUTES", "150").strip() or "150"),
        audio_asr_chunk_minutes=max(1, min(10, int(os.getenv("AUDIO_ASR_CHUNK_MINUTES", "5").strip() or "5"))),
        site_base_url=site_base_url,
        profile=profile,
        sources=sources,
        watchlist=watchlist,
    )
