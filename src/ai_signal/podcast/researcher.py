from __future__ import annotations

import html
import logging
import re
from dataclasses import dataclass, field
from urllib.parse import quote_plus

import feedparser
import httpx

from ai_signal.models import CuratedEntry, DailyDigest

logger = logging.getLogger(__name__)

# Stopwords excluded when deriving protagonist web-enrichment queries
_QUERY_STOPWORDS = {
    "the",
    "and",
    "for",
    "with",
    "how",
    "why",
    "what",
    "from",
    "into",
    "about",
    "future",
    "building",
    "conversation",
    "podcast",
    "episode",
    "interview",
    "talk",
    "models",
    "model",
    "computing",
    "ai",
    "llm",
    "agents",
    "agent",
    "2025",
    "2026",
    "2027",
}

_KNOWN_ENTITIES_RE = re.compile(
    r"\b(OpenAI|Anthropic|DeepMind|Google|NVIDIA|Nvidia|Meta|xAI|Grok|Claude|Gemini|Deepgram|Pipecat|"
    r"Cursor|Greptile|Goodfire|Cloudflare|Mistral|Perplexity|ElevenLabs|LiveKit|CoreWeave|"
    r"Hugging\s*Face|SpaceX|Spotify|Apple|Microsoft|Amazon|AWS|Shopify|Stripe|"
    r"Jensen\s+Huang|Dario\s+Amodei|Sam\s+Altman|Andrej\s+Karpathy|Lauren\s+Tan|Boris\s+Cherny|"
    r"Hamel\s+Husain|Simon\s+Willison|Demis\s+Hassabis|Ilya\s+Sutskever)\b"
)


@dataclass
class MultiSourceBrief:
    """Supplemental real-world facts gathered across HN, news RSS, and same-day digest cross-links."""

    queries: list[str] = field(default_factory=list)
    hn_hits: list[str] = field(default_factory=list)
    news_hits: list[str] = field(default_factory=list)
    cross_digest_hits: list[str] = field(default_factory=list)

    @property
    def total_sources(self) -> int:
        return len(self.hn_hits) + len(self.news_hits) + len(self.cross_digest_hits)

    def render_prompt_block(self, max_chars: int = 1500) -> str:
        if self.total_sources == 0:
            return ""
        lines: list[str] = [
            "【多源交叉补充背景（来自 HN 社区讨论、最新产业新闻与同日关联报道；仅引用下方真实信源与数字，严禁自行编造）】"
        ]
        if self.news_hits:
            lines.append("• 近期产业与商业报道：")
            for h in self.news_hits[:5]:
                lines.append(f"  - {h}")
        if self.hn_hits:
            lines.append("• 海外社区（Hacker News）高赞讨论与质疑视角：")
            for h in self.hn_hits[:4]:
                lines.append(f"  - {h}")
        if self.cross_digest_hits:
            lines.append("• 今日同刊关联行业信号：")
            for h in self.cross_digest_hits[:3]:
                lines.append(f"  - {h}")
        return "\n".join(lines)[:max_chars]


def extract_protagonist_queries(entry: CuratedEntry) -> list[str]:
    """Derive 1-2 crisp entity/topic search queries for multi-source commercial enrichment."""
    text = f"{entry.original_title} {entry.zh_title} {entry.one_line_thesis}"
    found: list[str] = []
    seen_lower: set[str] = set()
    for m in _KNOWN_ENTITIES_RE.finditer(text):
        ent = re.sub(r"\s+", " ", m.group(0)).strip()
        low = ent.lower()
        if low not in seen_lower:
            seen_lower.add(low)
            found.append(ent)

    queries: list[str] = []
    if len(found) >= 2:
        queries.append(f"{found[0]} {found[1]}")
        queries.append(f"{found[0]} AI business revenue competition")
    elif len(found) == 1:
        queries.append(f"{found[0]} AI")
        queries.append(f"{found[0]} pricing competition funding")
    else:
        # Fallback: extract top capitalized English tokens from original_title
        tokens = [
            tok
            for tok in re.findall(r"[A-Za-z][A-Za-z0-9\-\.]{2,}", entry.original_title)
            if tok.lower() not in _QUERY_STOPWORDS
        ]
        if tokens:
            queries.append(" ".join(tokens[:3]))
            if len(tokens) >= 2:
                queries.append(f"{tokens[0]} {tokens[1]} AI")

    return queries[:2]


def _fetch_hn_discussions(queries: list[str], client: httpx.Client) -> list[str]:
    hits: list[str] = []
    seen_ids: set[str] = set()
    for q in queries[:2]:
        try:
            resp = client.get(
                "https://hn.algolia.com/api/v1/search",
                params={
                    "query": q,
                    "tags": "story",
                    "numericFilters": "points>25",
                    "hitsPerPage": 5,
                },
            )
            resp.raise_for_status()
            for item in resp.json().get("hits") or []:
                oid = str(item.get("objectID") or "")
                title = str(item.get("title") or "").strip()
                pts = int(item.get("points") or 0)
                cmts = int(item.get("num_comments") or 0)
                created = str(item.get("created_at") or "")[:10]
                if not title or oid in seen_ids:
                    continue
                seen_ids.add(oid)
                hits.append(f"[HN {pts}分/{cmts}评, {created}] {title}")
                if len(hits) >= 4:
                    return hits
        except Exception as exc:
            logger.debug("HN enrichment skipped for %r: %s", q, exc)
    return hits


def _fetch_news_rss(queries: list[str], client: httpx.Client) -> list[str]:
    """Query public Google News RSS (zero-key) for recent commercial/competitor context."""
    hits: list[str] = []
    seen_titles: set[str] = set()
    for q in queries[:2]:
        rss_url = (
            f"https://news.google.com/rss/search?q={quote_plus(q + ' when:90d')}"
            "&hl=en-US&gl=US&ceid=US:en"
        )
        try:
            resp = client.get(rss_url)
            resp.raise_for_status()
            parsed = feedparser.parse(resp.text)
            for entry in parsed.entries[:6]:
                raw_title = html.unescape(str(entry.get("title") or "")).strip()
                if not raw_title:
                    continue
                norm = raw_title.lower()[:60]
                if norm in seen_titles:
                    continue
                seen_titles.add(norm)
                pub = str(entry.get("published") or "")[:16]
                src_obj = entry.get("source")
                src_name = ""
                if isinstance(src_obj, dict):
                    src_name = str(src_obj.get("title") or "").strip()
                elif hasattr(src_obj, "title"):
                    src_name = str(src_obj.title or "").strip()
                prefix = f"[{src_name}, {pub}]" if src_name else f"[{pub}]"
                hits.append(f"{prefix} {raw_title}")
                if len(hits) >= 5:
                    return hits
        except Exception as exc:
            logger.debug("Google News RSS enrichment skipped for %r: %s", q, exc)
    return hits


def _collect_cross_digest_links(protagonist: CuratedEntry, digest: DailyDigest) -> list[str]:
    """Surface verified cross-links inside today's own digest (e.g. related news or rival moves)."""
    protag_text = f"{protagonist.original_title} {protagonist.zh_title} {protagonist.one_line_thesis}".lower()
    keywords = {
        k
        for k in [
            "voice",
            "语音",
            "coding",
            "agent",
            "nvidia",
            "英伟达",
            "anthropic",
            "claude",
            "openai",
            "google",
            "gemini",
            "grok",
            "meta",
            "privacy",
            "隐私",
            "safety",
            "安全",
            "healthcare",
            "医疗",
            "open source",
            "开源",
        ]
        if k in protag_text
    }
    hits: list[str] = []
    for e in digest.entries:
        if e.item_id == protagonist.item_id:
            continue
        if e.track == "daily_news":
            for ni in e.news_items[:8]:
                blob = f"{ni.headline} {ni.summary}".lower()
                if keywords & {k for k in keywords if k in blob}:
                    src = ni.source_name or ni.heat_label or "今日要闻"
                    hits.append(f"[{src}] {ni.headline}：{ni.summary[:120]}")
        else:
            blob = f"{e.zh_title} {e.one_line_thesis}".lower()
            if keywords & {k for k in keywords if k in blob}:
                hits.append(f"[{e.source_name}] {e.zh_title}：{e.one_line_thesis[:110]}")
    return hits[:3]


def enrich_protagonist_context(
    protagonist: CuratedEntry,
    digest: DailyDigest,
    *,
    timeout: float = 8.0,
) -> MultiSourceBrief:
    """Gather multi-source commercial, competitive, and community context for the daily Deep Dive.
    Always fails gracefully offline so the 05:00 automation can never break."""
    queries = extract_protagonist_queries(protagonist)
    brief = MultiSourceBrief(
        queries=queries,
        cross_digest_hits=_collect_cross_digest_links(protagonist, digest),
    )
    if not queries:
        return brief

    try:
        with httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": "ai-signal-daily/0.1 (editorial-researcher)"},
        ) as client:
            brief.hn_hits = _fetch_hn_discussions(queries, client)
            brief.news_hits = _fetch_news_rss(queries, client)
    except Exception as exc:
        logger.warning("Multi-source enrichment failed gracefully: %s", exc)

    logger.info(
        "Multi-source enrichment for %r (queries=%s): %d news + %d HN + %d cross-digest facts",
        protagonist.zh_title[:28],
        queries,
        len(brief.news_hits),
        len(brief.hn_hits),
        len(brief.cross_digest_hits),
    )
    return brief
