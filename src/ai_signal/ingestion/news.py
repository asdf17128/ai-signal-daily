from __future__ import annotations

import logging
import re
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

import feedparser
from bs4 import BeautifulSoup

from ai_signal.config import RuntimeConfig
from ai_signal.curation.heuristics import titles_are_duplicate
from ai_signal.ingestion.http_client import HttpClient

logger = logging.getLogger(__name__)

AI_NEWS_KEYWORDS = (
    "ai",
    "llm",
    "gpt",
    "claude",
    "gemini",
    "openai",
    "anthropic",
    "deepmind",
    "deepseek",
    "qwen",
    "llama",
    "mistral",
    "kimi",
    "grok",
    "xai",
    "nvidia",
    "cuda",
    "gpu",
    "agent",
    "cursor",
    "codex",
    "coding",
    "model",
    "transformer",
    "diffusion",
    "reasoning",
    "benchmark",
    "huggingface",
    "hugging face",
    "pytorch",
    "vllm",
    "sglang",
    "mcp",
    "robotics",
    "open source",
    "weights",
    "大模型",
    "人工智能",
    "智能体",
    "具身智能",
    "机器人",
    "算力",
    "芯片",
    "英伟达",
    "开源",
    "视频模型",
    "通义",
    "千问",
    "豆包",
    "月之暗面",
    "智谱",
)

GENERAL_TECH_FEEDS = {"news_simon_willison", "news_nvidia"}


def _is_ai_relevant_text(text: str) -> bool:
    low = text.lower()
    return any(
        re.search(rf"\b{re.escape(kw)}\b", low) if kw.isascii() and len(kw) <= 3 else kw in low
        for kw in AI_NEWS_KEYWORDS
    )


def _strip_html(raw: str, max_len: int = 420) -> str:
    if not raw:
        return ""
    text = BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_len]


def _parse_entry_date(entry: Any) -> datetime | None:
    for attr in ("published_parsed", "updated_parsed"):
        val = entry.get(attr)
        if val:
            try:
                return datetime(*val[:6], tzinfo=UTC)
            except Exception:
                pass
    for key in ("published", "updated"):
        raw = entry.get(key)
        if raw:
            try:
                dt = parsedate_to_datetime(str(raw))
                return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
            except Exception:
                try:
                    dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
                    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
                except Exception:
                    pass
    return None


def fetch_daily_ai_news_candidates(
    config: RuntimeConfig,
    http: HttpClient,
    *,
    lookback_hours: int = 48,
    max_items: int = 24,
) -> list[dict[str, Any]]:
    """Aggregate recent (24-48h) AI headlines from official lab blogs, curated RSS, and HN AI frontpage."""
    now = datetime.now(UTC)
    cutoff = now - timedelta(hours=lookback_hours)
    raw_news: list[dict[str, Any]] = []

    # 1. Official & high-signal AI News RSS feeds (sequential)
    for feed in config.sources.news_feeds:
        if not feed.enabled:
            continue
        try:
            xml_text = http.get_text(feed.feed_url)
            parsed = feedparser.parse(xml_text)
        except Exception as exc:
            logger.warning("News feed %s failed: %s", feed.name, exc)
            continue

        count = 0
        for entry in parsed.entries[:20]:
            title = str(entry.get("title") or "").strip()
            link = str(entry.get("link") or "").strip()
            if not title or not link:
                continue
            pub_dt = _parse_entry_date(entry)
            if pub_dt is None or pub_dt < cutoff:
                continue
            snippet = _strip_html(str(entry.get("summary") or entry.get("description") or ""), max_len=420)
            if feed.id in GENERAL_TECH_FEEDS and not _is_ai_relevant_text(f"{title} {snippet}"):
                continue
            raw_news.append(
                {
                    "title": title,
                    "url": link,
                    "source": feed.name,
                    "category_hint": feed.category_hint,
                    "published_at": pub_dt.strftime("%Y-%m-%d %H:%M UTC"),
                    "published_ts": pub_dt.timestamp(),
                    "snippet": snippet,
                    "heat_score": feed.priority * 100.0,
                    "heat_label": feed.name,
                }
            )
            count += 1
        logger.info("News feed %-22s -> %d recent items", feed.name, count)

    # 2. Hacker News high-upvote AI stories from the past lookback_hours
    cutoff_ts = int(cutoff.timestamp())
    try:
        hn_payload = http.get_json(
            "https://hn.algolia.com/api/v1/search_by_date",
            params={
                "tags": "story",
                "numericFilters": f"created_at_i>{cutoff_ts},points>=60",
                "hitsPerPage": 60,
            },
        )
        hn_count = 0
        for hit in hn_payload.get("hits") or []:
            title = str(hit.get("title") or "").strip()
            url = str(hit.get("url") or "").strip()
            oid = str(hit.get("objectID") or "")
            if not title:
                continue
            if not url and oid:
                url = f"https://news.ycombinator.com/item?id={oid}"
            low = f"{title} {url}".lower()
            if not _is_ai_relevant_text(low):
                continue
            pts = int(hit.get("points") or 0)
            cmts = int(hit.get("num_comments") or 0)
            created_ts = int(hit.get("created_at_i") or now.timestamp())
            pub_dt = datetime.fromtimestamp(created_ts, tz=UTC)
            raw_news.append(
                {
                    "title": title,
                    "url": url,
                    "hn_url": f"https://news.ycombinator.com/item?id={oid}" if oid else "",
                    "source": "Hacker News",
                    "category_hint": "开源与工具" if "github.com" in low else "产业与动态",
                    "published_at": pub_dt.strftime("%Y-%m-%d %H:%M UTC"),
                    "published_ts": float(created_ts),
                    "snippet": "",
                    "heat_score": float(pts + cmts * 1.5),
                    "heat_label": f"HN {pts} 分 / {cmts} 评",
                }
            )
            hn_count += 1
        logger.info("News feed %-22s -> %d AI stories", "Hacker News Frontpage", hn_count)
    except Exception as exc:
        logger.warning("HN news frontpage fetch failed: %s", exc)

    # Deduplicate by URL and title similarity, then balance Official Labs/Blogs + Tech Media + Hacker News
    raw_news.sort(key=lambda r: (r["heat_score"], r["published_ts"]), reverse=True)
    deduped_all: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    for row in raw_news:
        norm_url = row["url"].rstrip("/").lower()
        if norm_url in seen_urls:
            continue
        if any(titles_are_duplicate(row["title"], prev["title"]) for prev in deduped_all):
            continue
        seen_urls.add(norm_url)
        deduped_all.append(row)

    media_sources = {"TechCrunch AI", "The Verge AI", "MIT Tech Review AI"}
    hn_bucket: list[dict[str, Any]] = []
    media_bucket: list[dict[str, Any]] = []
    lab_bucket: list[dict[str, Any]] = []
    per_source_count: dict[str, int] = {}

    for row in deduped_all:
        src = str(row.get("source") or "")
        if src == "Hacker News":
            if len(hn_bucket) < 10:
                hn_bucket.append(row)
        elif src in media_sources:
            if per_source_count.get(src, 0) < 3 and len(media_bucket) < 7:
                media_bucket.append(row)
                per_source_count[src] = per_source_count.get(src, 0) + 1
        else:
            if per_source_count.get(src, 0) < 2 and len(lab_bucket) < 10:
                lab_bucket.append(row)
                per_source_count[src] = per_source_count.get(src, 0) + 1

    balanced = lab_bucket + media_bucket + hn_bucket
    return balanced[:max_items]
