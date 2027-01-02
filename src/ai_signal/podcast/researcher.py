from __future__ import annotations

import html
import json
import logging
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus

import feedparser
import httpx
from bs4 import BeautifulSoup

from ai_signal.models import CuratedEntry, DailyDigest, NewsBriefItem

logger = logging.getLogger(__name__)

_BROWSER_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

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
    r"Hugging\s*Face|SpaceX|Spotify|Apple|Microsoft|Amazon|AWS|Shopify|Stripe|Codex|River\.ai|"
    r"Character\.ai|Plaud|Daily|Sony|PlayStation|"
    r"Jensen\s+Huang|Dario\s+Amodei|Sam\s+Altman|Andrej\s+Karpathy|Lauren\s+Tan|Boris\s+Cherny|"
    r"Hamel\s+Husain|Simon\s+Willison|Demis\s+Hassabis|Ilya\s+Sutskever)\b"
)

_BOILERPLATE_RE = re.compile(
    r"(?i)(cookie|subscribe|sign up|newsletter|privacy policy|terms of service|accept all|all rights reserved|javascript)"
)


@dataclass
class MultiSourceBrief:
    """Supplemental real-world facts gathered across HN comments, article bodies, news RSS, and 14-day episode memory."""

    queries: list[str] = field(default_factory=list)
    hn_hits: list[str] = field(default_factory=list)
    hn_comments: list[str] = field(default_factory=list)
    news_hits: list[str] = field(default_factory=list)
    cross_digest_hits: list[str] = field(default_factory=list)
    episode_memory_hits: list[str] = field(default_factory=list)

    @property
    def total_sources(self) -> int:
        return (
            len(self.hn_hits)
            + len(self.hn_comments)
            + len(self.news_hits)
            + len(self.cross_digest_hits)
            + len(self.episode_memory_hits)
        )

    def render_prompt_block(self, max_chars: int = 2000) -> str:
        if self.total_sources == 0:
            return ""
        lines: list[str] = [
            "【多源深度补充档案（真实外部报道、HN 一线工程师高赞评论与本节目过去 14 天跨期记忆；仅引用下方真实信源与数字，严禁编造）】"
        ]
        if self.episode_memory_hits:
            lines.append("• 本节目过去 14 天跨期连续记忆（可自然提及「前几天我们刚聊过……」，增强老牌日更连续感）：")
            for h in self.episode_memory_hits[:4]:
                lines.append(f"  - {h}")
        if self.news_hits:
            lines.append("• 近期产业与商业报道：")
            for h in self.news_hits[:5]:
                lines.append(f"  - {h}")
        if self.hn_comments:
            lines.append("• 海外开发者社区（Hacker News）前排高赞真实观点与反方质疑：")
            for h in self.hn_comments[:5]:
                lines.append(f"  - {h}")
        elif self.hn_hits:
            lines.append("• 海外社区（Hacker News）讨论热帖：")
            for h in self.hn_hits[:4]:
                lines.append(f"  - {h}")
        if self.cross_digest_hits:
            lines.append("• 今日同刊关联行业信号：")
            for h in self.cross_digest_hits[:3]:
                lines.append(f"  - {h}")
        return "\n".join(lines)[:max_chars]


def _extract_entities(text: str) -> list[str]:
    found: list[str] = []
    seen_lower: set[str] = set()
    for m in _KNOWN_ENTITIES_RE.finditer(text or ""):
        ent = re.sub(r"\s+", " ", m.group(0)).strip()
        low = ent.lower()
        if low not in seen_lower:
            seen_lower.add(low)
            found.append(ent)
    return found


def extract_protagonist_queries(entry: CuratedEntry) -> list[str]:
    """Derive 1-2 crisp entity/topic search queries for multi-source commercial enrichment."""
    text = f"{entry.original_title} {entry.zh_title} {entry.one_line_thesis}"
    found = _extract_entities(text)

    queries: list[str] = []
    if len(found) >= 2:
        queries.append(f"{found[0]} {found[1]}")
        queries.append(f"{found[0]} AI business revenue competition")
    elif len(found) == 1:
        queries.append(f"{found[0]} AI")
        queries.append(f"{found[0]} pricing competition funding")
    else:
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


def _fetch_article_excerpt(url: str, client: httpx.Client, max_chars: int = 480) -> str:
    """Fetch first 2-4 substantive body paragraphs from a primary news URL (fails gracefully on paywalls/blocks)."""
    if not url or not url.startswith(("http://", "https://")):
        return ""
    try:
        resp = client.get(url, timeout=6.0)
        if resp.status_code >= 400 or "text/html" not in (resp.headers.get("content-type") or "").lower():
            return ""
        soup = BeautifulSoup(resp.text[:180000], "html.parser")
        for tag in soup(["script", "style", "nav", "footer", "header", "aside", "noscript", "form"]):
            tag.decompose()
        paras: list[str] = []
        seen: set[str] = set()
        for p in soup.find_all("p"):
            txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
            if len(txt) < 55 or _BOILERPLATE_RE.search(txt[:120]):
                continue
            key = txt[:60].lower()
            if key in seen:
                continue
            seen.add(key)
            paras.append(txt)
            if sum(len(x) for x in paras) >= max_chars or len(paras) >= 4:
                break
        return " ".join(paras)[:max_chars].strip()
    except Exception as exc:
        logger.debug("Article excerpt skipped for %s: %s", url, exc)
        return ""


def _fetch_hn_top_comments(
    *,
    client: httpx.Client,
    url: str = "",
    query: str = "",
    min_points: int = 30,
    max_comments: int = 3,
) -> tuple[str, list[str]]:
    """Lookup HN story via Algolia and pull top substantive practitioner comments (zero API key)."""
    story_hit: dict | None = None
    try:
        if url:
            r = client.get(
                "https://hn.algolia.com/api/v1/search",
                params={"query": url, "tags": "story", "hitsPerPage": 2},
                timeout=6.0,
            )
            r.raise_for_status()
            hits = r.json().get("hits") or []
            if hits and int(hits[0].get("points") or 0) >= 15:
                story_hit = hits[0]
        if story_hit is None and query:
            r = client.get(
                "https://hn.algolia.com/api/v1/search",
                params={
                    "query": query,
                    "tags": "story",
                    "numericFilters": f"points>{min_points}",
                    "hitsPerPage": 2,
                },
                timeout=6.0,
            )
            r.raise_for_status()
            hits = r.json().get("hits") or []
            if hits:
                story_hit = hits[0]
    except Exception as exc:
        logger.debug("HN story lookup skipped (%r): %s", query or url, exc)
        return "", []

    if not story_hit:
        return "", []

    oid = str(story_hit.get("objectID") or "")
    pts = int(story_hit.get("points") or 0)
    cmts = int(story_hit.get("num_comments") or 0)
    title = str(story_hit.get("title") or "").strip()
    created = str(story_hit.get("created_at") or "")[:10]
    header = f"[HN {pts}分/{cmts}评, {created}] {title}"
    if not oid or cmts < 3:
        return header, []

    comments: list[str] = []
    try:
        ir = client.get(f"https://hn.algolia.com/api/v1/items/{oid}", timeout=6.0)
        ir.raise_for_status()
        children = ir.json().get("children") or []
        for child in children[:18]:
            raw_html = child.get("text")
            if not raw_html or child.get("deleted") or child.get("dead"):
                continue
            txt = html.unescape(re.sub(r"<[^>]+>", " ", str(raw_html)))
            txt = re.sub(r"\s+", " ", txt).strip()
            if len(txt) < 70 or len(txt) > 900:
                continue
            author = str(child.get("author") or "dev")
            comments.append(f"[HN评论 @{author}] {txt[:240]}")
            if len(comments) >= max_comments:
                break
    except Exception as exc:
        logger.debug("HN comment fetch skipped for %s: %s", oid, exc)

    return header, comments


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
            resp = client.get(rss_url, timeout=6.0)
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


def recall_episode_memory(
    entities: list[str],
    state_dir: Path,
    current_date: str,
    *,
    lookback_days: int = 14,
    max_hits: int = 6,
) -> list[str]:
    """Scan the last 14 days of state/digests/*.json so the host can connect recurring companies & stories naturally."""
    digests_dir = state_dir / "digests"
    if not digests_dir.exists() or not entities:
        return []

    try:
        cur_dt = datetime.strptime(current_date, "%Y-%m-%d")
    except ValueError:
        cur_dt = datetime.now()
    cutoff = cur_dt - timedelta(days=lookback_days)

    ent_lowers = [e.lower() for e in entities if len(e) >= 3]
    if not ent_lowers:
        return []

    hits: list[str] = []
    seen_keys: set[str] = set()
    files = sorted(digests_dir.glob("*.json"), reverse=True)
    for fp in files:
        stem = fp.stem
        if stem == current_date:
            continue
        try:
            dt = datetime.strptime(stem, "%Y-%m-%d")
        except ValueError:
            continue
        if dt < cutoff or dt > cur_dt:
            continue
        try:
            raw = json.loads(fp.read_text(encoding="utf-8"))
        except Exception:
            continue

        ep_num = raw.get("issue_number", "?")
        date_cn = f"{dt.month}月{dt.day}号"
        pod = raw.get("podcast") or {}
        pod_title = str(pod.get("episode_title") or "")
        pod_summary = str(pod.get("summary") or "")

        # Check previous podcast episode headline/summary first
        if pod_title:
            blob = f"{pod_title} {pod_summary}".lower()
            matched = [e for e in ent_lowers if e in blob]
            if matched:
                key = f"{stem}:pod"
                if key not in seen_keys:
                    seen_keys.add(key)
                    hits.append(
                        f"[{date_cn} 第#{ep_num}期已聊过 ({matched[0]})] 单集《{pod_title}》：{pod_summary[:110]}"
                    )

        # Check previous news items & curated entries for specific entity callbacks
        for entry in raw.get("entries") or []:
            if entry.get("track") == "daily_news":
                for ni in entry.get("news_items") or []:
                    hl = str(ni.get("headline") or "")
                    sm = str(ni.get("summary") or "")
                    blob = f"{hl} {sm}".lower()
                    matched = [e for e in ent_lowers if e in blob]
                    if matched:
                        key = f"{stem}:{hl[:30]}"
                        if key not in seen_keys:
                            seen_keys.add(key)
                            hits.append(f"[{date_cn} 往期动态 ({matched[0]})] {hl}：{sm[:105]}")
            else:
                zt = str(entry.get("zh_title") or "")
                th = str(entry.get("one_line_thesis") or "")
                blob = f"{zt} {th}".lower()
                matched = [e for e in ent_lowers if e in blob]
                if matched:
                    key = f"{stem}:{zt[:30]}"
                    if key not in seen_keys:
                        seen_keys.add(key)
                        hits.append(f"[{date_cn} 往期精读 ({matched[0]})] {zt}：{th[:105]}")
            if len(hits) >= max_hits:
                return hits
    return hits[:max_hits]


def enrich_news_items_deep(
    news_items: list[NewsBriefItem],
    state_dir: Path,
    current_date: str,
    *,
    max_items: int = 6,
    timeout: float = 6.0,
) -> dict[int, dict[str, Any]]:
    """Deep-source top daily news items: pull real article paragraphs, HN top insider comments & 14-day callbacks."""
    enriched: dict[int, dict[str, Any]] = {}
    targets = news_items[:max_items]
    if not targets:
        return enriched

    try:
        with httpx.Client(timeout=timeout, follow_redirects=True, headers=_BROWSER_HEADERS) as client:
            for idx, ni in enumerate(targets, start=1):
                excerpt = _fetch_article_excerpt(ni.url, client, max_chars=440)
                ents = _extract_entities(f"{ni.headline} {ni.summary}")
                hn_query = " ".join(ents[:2]) if ents else ni.headline[:48]
                hn_header, hn_cmts = _fetch_hn_top_comments(
                    client=client,
                    url=ni.url,
                    query=hn_query,
                    min_points=40,
                    max_comments=2,
                )
                memory = recall_episode_memory(ents, state_dir, current_date, max_hits=2)
                if excerpt or hn_cmts or memory:
                    enriched[idx] = {
                        "excerpt": excerpt,
                        "hn_header": hn_header,
                        "hn_comments": hn_cmts,
                        "memory": memory,
                    }
    except Exception as exc:
        logger.warning("Deep news enrichment failed gracefully: %s", exc)

    logger.info(
        "Deep news enrichment complete: %d/%d items got real article bodies / HN comments / episode memory",
        len(enriched),
        len(targets),
    )
    return enriched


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
    state_dir: Path | None = None,
    timeout: float = 8.0,
) -> MultiSourceBrief:
    """Gather multi-source commercial news, HN top practitioner comments, and 14-day episode memory for the Deep Dive."""
    queries = extract_protagonist_queries(protagonist)
    ents = _extract_entities(f"{protagonist.original_title} {protagonist.zh_title} {protagonist.one_line_thesis}")
    memory_hits = (
        recall_episode_memory(ents, state_dir, digest.date, max_hits=3)
        if state_dir is not None
        else []
    )
    brief = MultiSourceBrief(
        queries=queries,
        cross_digest_hits=_collect_cross_digest_links(protagonist, digest),
        episode_memory_hits=memory_hits,
    )
    if not queries:
        return brief

    try:
        with httpx.Client(timeout=timeout, follow_redirects=True, headers=_BROWSER_HEADERS) as client:
            brief.news_hits = _fetch_news_rss(queries, client)
            for q in queries[:2]:
                hdr, cmts = _fetch_hn_top_comments(client=client, query=q, min_points=25, max_comments=3)
                if hdr and hdr not in brief.hn_hits:
                    brief.hn_hits.append(hdr)
                for c in cmts:
                    if c not in brief.hn_comments:
                        brief.hn_comments.append(c)
                if len(brief.hn_comments) >= 4:
                    break
    except Exception as exc:
        logger.warning("Multi-source enrichment failed gracefully: %s", exc)

    logger.info(
        "Deep protagonist enrichment for %r: %d news + %d HN comments + %d memory + %d cross-digest",
        protagonist.zh_title[:28],
        len(brief.news_hits),
        len(brief.hn_comments),
        len(brief.episode_memory_hits),
        len(brief.cross_digest_hits),
    )
    return brief
