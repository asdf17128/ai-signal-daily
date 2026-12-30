from __future__ import annotations

import html as html_lib
import logging
import math
import os
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import quote_plus, urlparse

from ai_signal.curation.heuristics import titles_are_duplicate
from ai_signal.ingestion.http_client import HttpClient
from ai_signal.models import CitedReference, CommunitySignals, DiscoveryLayer, MediaItem

logger = logging.getLogger(__name__)

ARXIV_URL_RE = re.compile(
    r"(?:arxiv\.org/(?:abs|pdf|html)/|arXiv\s*:\s*)(\d{4}\.\d{4,5})(?:v\d+)?",
    re.IGNORECASE,
)
GITHUB_REPO_RE = re.compile(
    r"https?://(?:www\.)?github\.com/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:[/#?\s\)\],]|$)",
    re.IGNORECASE,
)
X_STATUS_URL_RE = re.compile(
    r"https?://(?:www\.|mobile\.)?(?:x\.com|twitter\.com)/([A-Za-z0-9_]{1,30})/status/(\d{10,22})",
    re.IGNORECASE,
)
GITHUB_IGNORED_OWNERS = {
    "topics",
    "orgs",
    "users",
    "settings",
    "marketplace",
    "sponsors",
    "features",
    "pricing",
    "enterprise",
    "login",
    "join",
    "about",
    "collections",
    "explore",
    "trending",
    "notifications",
    "pulls",
    "issues",
    "search",
}
GITHUB_IGNORED_REPOS = {
    "issues",
    "pulls",
    "discussions",
    "wiki",
    "releases",
    "actions",
    "settings",
    "followers",
    "following",
    "repositories",
}
HTML_TAG_RE = re.compile(r"<[^>]+>")


def parse_compact_count(raw: str | int | None) -> int | None:
    """Parse counts like '17,907 views', '1.4K', '2.1M', '157' into an integer."""
    if raw is None:
        return None
    if isinstance(raw, int):
        return raw if raw >= 0 else None
    text = str(raw).strip()
    if not text:
        return None
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*([KMB])?", text, re.IGNORECASE)
    if not m:
        return None
    num_str = m.group(1).replace(",", "")
    suffix = (m.group(2) or "").upper()
    try:
        val = float(num_str)
    except ValueError:
        return None
    mult = {"": 1, "K": 1_000, "M": 1_000_000, "B": 1_000_000_000}.get(suffix, 1)
    return int(round(val * mult))


def parse_youtube_publish_date(raw: str | None) -> datetime | None:
    """Parse YouTube watch-page dateText like 'Dec 18, 2026', 'Premiered Dec 20, 2026', or ISO."""
    if not raw:
        return None
    cleaned = re.sub(
        r"^(?:Premiered|Streamed live on|Scheduled for)\s+",
        "",
        raw.strip(),
        flags=re.IGNORECASE,
    ).strip()
    if not cleaned:
        return None
    # ISO format
    try:
        dt = datetime.fromisoformat(cleaned.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=UTC)
    except ValueError:
        pass
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%d %b %Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(cleaned, fmt).replace(tzinfo=UTC)
        except ValueError:
            continue
    return None


def extract_youtube_watch_stats(html: str) -> dict[str, Any]:
    """Extract duration, views, likes, comments, and original publish_date from a YouTube watch page."""
    out: dict[str, Any] = {}
    m_dur = re.search(r'"lengthSeconds"\s*:\s*"(\d+)"', html)
    if m_dur:
        out["duration_seconds"] = int(m_dur.group(1))

    m_views = (
        re.search(r'"videoViewCountRenderer"\s*:\s*\{"viewCount"\s*:\s*\{"simpleText"\s*:\s*"([^"]+)"', html)
        or re.search(r'"viewCount"\s*:\s*"(\d+)"', html)
        or re.search(r'"views"\s*:\s*\{"simpleText"\s*:\s*"([^"]+)"', html)
    )
    if m_views:
        v = parse_compact_count(m_views.group(1))
        if v is not None:
            out["views"] = v

    m_likes = (
        re.search(r'"likeCount"\s*:\s*(\d+)', html)
        or re.search(r"like this video along with ([\d,]+) other", html, re.IGNORECASE)
        or re.search(r'"defaultText"\s*:\s*\{"accessibility"\s*:\s*\{"accessibilityData"\s*:\s*\{"label"\s*:\s*"([\d,]+)\s+likes"', html, re.IGNORECASE)
    )
    if m_likes:
        lk = parse_compact_count(m_likes.group(1))
        if lk is not None:
            out["likes"] = lk

    m_cmts = (
        re.search(r'"commentCount"\s*:\s*\{"simpleText"\s*:\s*"([^"]+)"', html)
        or re.search(
            r'"commentsEntryPointHeaderRenderer".{0,400}?"commentCount"\s*:\s*\{"simpleText"\s*:\s*"([^"]+)"',
            html,
            re.DOTALL,
        )
    )
    if m_cmts:
        cm = parse_compact_count(m_cmts.group(1))
        if cm is not None:
            out["comments"] = cm

    m_pub = (
        re.search(r'"publishDate"\s*:\s*"([^"]+)"', html)
        or re.search(r'"uploadDate"\s*:\s*"([^"]+)"', html)
        or re.search(r'"dateText"\s*:\s*\{"simpleText"\s*:\s*"([^"]+)"', html)
    )
    if m_pub:
        dt = parse_youtube_publish_date(m_pub.group(1))
        if dt is not None:
            out["published_at"] = dt

    return out


def extract_arxiv_ids(text: str, *, limit: int = 4) -> list[str]:
    """Extract unique arXiv paper IDs (e.g. 2405.12345) from show notes or transcripts."""
    if not text:
        return []
    seen: list[str] = []
    for match in ARXIV_URL_RE.finditer(text):
        aid = match.group(1)
        if aid not in seen:
            seen.append(aid)
        if len(seen) >= limit:
            break
    return seen


def extract_github_repos(text: str, *, limit: int = 3) -> list[tuple[str, str]]:
    """Extract unique (owner, repo) pairs from GitHub URLs in show notes or transcripts."""
    if not text:
        return []
    seen: list[tuple[str, str]] = []
    seen_lower: set[tuple[str, str]] = set()
    for match in GITHUB_REPO_RE.finditer(text):
        owner = match.group(1).strip(".")
        repo = match.group(2).strip(".")
        if repo.endswith(".git"):
            repo = repo[:-4]
        if not owner or not repo:
            continue
        ol, rl = owner.lower(), repo.lower()
        if ol in GITHUB_IGNORED_OWNERS or rl in GITHUB_IGNORED_REPOS:
            continue
        if (ol, rl) not in seen_lower:
            seen_lower.add((ol, rl))
            seen.append((owner, repo))
        if len(seen) >= limit:
            break
    return seen


def extract_x_status_urls(text: str, *, limit: int = 3) -> list[tuple[str, str, str]]:
    """Extract unique (handle, status_id, canonical_url) tuples for X/Twitter threads."""
    if not text:
        return []
    seen_ids: set[str] = set()
    out: list[tuple[str, str, str]] = []
    for match in X_STATUS_URL_RE.finditer(text):
        handle = match.group(1)
        status_id = match.group(2)
        if status_id in seen_ids or handle.lower() in ("i", "intent", "share", "home", "search"):
            continue
        seen_ids.add(status_id)
        out.append((handle, status_id, f"https://x.com/{handle}/status/{status_id}"))
        if len(out) >= limit:
            break
    return out


def build_x_search_url(item: MediaItem) -> str:
    """Build a precision clickable X Top-Discussion search URL for an episode or talk."""
    core = re.split(r"\s+[|\-—–]\s+", item.title, maxsplit=1)[0].strip()[:55]
    yt_id = item.youtube_video_id or str(item.external_signals.get("youtube_video_id") or "").strip()
    if yt_id:
        q = f'{yt_id} OR "{core}"' if core else yt_id
        return f"https://x.com/search?q={quote_plus(q)}&f=top"
    if item.url:
        parsed = urlparse(item.url)
        clean_path = f"{parsed.netloc}{parsed.path}".rstrip("/")
        if len(clean_path) >= 12 and "podcasts.apple.com" not in clean_path:
            return f"https://x.com/search?q={quote_plus(clean_path)}&f=top"
    query = f'"{core}"' if core else item.title[:60]
    return f"https://x.com/search?q={quote_plus(query)}&f=top"


def lookup_x_oembed(url: str, http: HttpClient) -> tuple[str, str] | None:
    """Resolve an embedded X/Twitter status URL via official zero-auth publish.twitter.com/oembed."""
    try:
        data = http.get_json(
            "https://publish.twitter.com/oembed",
            params={"url": url, "omit_script": "true", "dnt": "true"},
        )
        author = str(data.get("author_name") or "").strip()
        raw_html = str(data.get("html") or "")
        # Extract tweet paragraph inside blockquote
        p_match = re.search(r"<p[^>]*>(.*?)</p>", raw_html, re.DOTALL | re.IGNORECASE)
        body = p_match.group(1) if p_match else raw_html
        clean = html_lib.unescape(HTML_TAG_RE.sub(" ", body))
        clean = re.sub(r"\s+", " ", clean).strip()
        if not clean:
            return None
        if len(clean) > 260:
            clean = clean[:257].rstrip() + "..."
        return author, clean
    except Exception as exc:
        logger.debug("X oEmbed lookup failed for %s: %s", url, exc)
        return None


def lookup_x_discussions(
    item: MediaItem,
    http: HttpClient,
    *,
    combined_text: str = "",
    bearer_token: str = "",
) -> dict[str, Any]:
    """Collect X (Twitter) discussions via embedded status oEmbed + optional official X API v2."""
    out: dict[str, Any] = {
        "x_posts_count": 0,
        "x_total_likes": 0,
        "x_search_url": build_x_search_url(item),
        "x_top_posts": [],
        "x_references": [],
    }
    seen_urls: set[str] = set()

    # 1. Official X API v2 recent search when X_BEARER_TOKEN is configured
    token = (bearer_token or os.getenv("X_BEARER_TOKEN", "")).strip()
    if token:
        yt_id = item.youtube_video_id or str(item.external_signals.get("youtube_video_id") or "").strip()
        query = ""
        if yt_id:
            query = f'"{yt_id}" -is:retweet'
        else:
            parsed = urlparse(item.url)
            clean_path = f"{parsed.netloc}{parsed.path}".rstrip("/")
            if len(clean_path) >= 12 and "podcasts.apple.com" not in clean_path:
                query = f'url:"{clean_path}" -is:retweet'
        if query:
            try:
                data = http.get_json(
                    "https://api.x.com/2/tweets/search/recent",
                    params={
                        "query": query,
                        "max_results": 10,
                        "sort_order": "relevancy",
                        "tweet.fields": "public_metrics,created_at,author_id",
                        "expansions": "author_id",
                        "user.fields": "username,name",
                    },
                    headers={"Authorization": f"Bearer {token}"},
                )
                tweets = data.get("data") or []
                users = {
                    str(u.get("id")): u
                    for u in ((data.get("includes") or {}).get("users") or [])
                    if isinstance(u, dict)
                }
                ranked_tweets = sorted(
                    tweets,
                    key=lambda t: int((t.get("public_metrics") or {}).get("like_count") or 0)
                    + int((t.get("public_metrics") or {}).get("retweet_count") or 0) * 2,
                    reverse=True,
                )
                out["x_posts_count"] = len(ranked_tweets)
                out["x_total_likes"] = sum(
                    int((t.get("public_metrics") or {}).get("like_count") or 0) for t in ranked_tweets
                )
                for tw in ranked_tweets[:3]:
                    tid = str(tw.get("id") or "")
                    u = users.get(str(tw.get("author_id") or ""), {})
                    handle = str(u.get("username") or "x")
                    metrics = tw.get("public_metrics") or {}
                    lk = int(metrics.get("like_count") or 0)
                    rt = int(metrics.get("retweet_count") or 0)
                    rp = int(metrics.get("reply_count") or 0)
                    txt = re.sub(r"\s+", " ", str(tw.get("text") or "")).strip()
                    if len(txt) > 240:
                        txt = txt[:237].rstrip() + "..."
                    turl = f"https://x.com/{handle}/status/{tid}"
                    seen_urls.add(turl)
                    out["x_top_posts"].append(f"@{handle} ({lk} 赞/{rt} 转): {txt}")
                    out["x_references"].append(
                        CitedReference(
                            kind="x_discussion",
                            title=f"X 讨论 @{handle}: {txt[:65]}",
                            url=turl,
                            metric_label=f"X {lk} 赞 · {rt} 转 · {rp} 评",
                            metric_value=lk,
                        )
                    )
            except Exception as exc:
                logger.debug("X API v2 search failed for %s: %s", item.item_id, exc)

    # 2. Zero-auth official oEmbed resolution for explicit x.com/twitter.com status links in show notes / HN
    embedded_statuses = extract_x_status_urls(combined_text, limit=3)
    for handle, _sid, turl in embedded_statuses:
        if turl in seen_urls or len(out["x_top_posts"]) >= 3:
            continue
        res = lookup_x_oembed(turl, http)
        if res is None:
            continue
        author_name, tweet_text = res
        seen_urls.add(turl)
        out["x_posts_count"] += 1
        label_who = f"@{handle} ({author_name})" if author_name else f"@{handle}"
        out["x_top_posts"].append(f"{label_who}: {tweet_text}")
        out["x_references"].append(
            CitedReference(
                kind="x_discussion",
                title=f"X 原帖 {label_who}: {tweet_text[:65]}",
                url=turl,
                metric_label="X 原文/讨论 (oEmbed)",
                metric_value=1,
            )
        )

    return out


def format_compact_zh(n: int) -> str:
    if n >= 100_000:
        return f"{n / 10_000:.1f}万"
    if n >= 10_000:
        return f"{n / 10_000:.1f}万"
    if n >= 1_000:
        return f"{n / 1_000:.1f}k"
    return str(n)


def lookup_hn_discussion(
    item: MediaItem,
    http: HttpClient,
    *,
    max_age_days: int = 60,
) -> dict[str, Any]:
    """Query Hacker News Algolia for real peer discussions & top engineer comments."""
    result: dict[str, Any] = {
        "hn_points": int(item.external_signals.get("hn_points") or 0),
        "hn_comments": int(item.external_signals.get("hn_comments") or 0),
        "hn_submissions": 1 if item.external_signals.get("hn_id") else 0,
        "hn_url": str(item.external_signals.get("hn_url") or ""),
        "hn_top_comments": [],
        "hn_story_id": str(item.external_signals.get("hn_id") or ""),
    }

    url_queries: list[tuple[str, str]] = []  # (algolia_query, required_url_substring)
    yt_id = item.youtube_video_id or str(item.external_signals.get("youtube_video_id") or "").strip()
    if yt_id:
        # Prefix with watch?v= when video ID starts with '-' so Algolia never treats '-' as negation
        algolia_q = f"youtube.com/watch?v={yt_id}" if yt_id.startswith("-") else yt_id
        url_queries.append((algolia_q, yt_id.lower()))
    if item.url and not item.url.startswith("https://www.youtube.com/watch"):
        parsed = urlparse(item.url)
        clean_path = f"{parsed.netloc}{parsed.path}".rstrip("/")
        if len(clean_path) >= 12 and "podcasts.apple.com" not in clean_path:
            url_queries.append((clean_path, clean_path.lower()))

    best_hit: dict[str, Any] | None = None
    total_subs = result["hn_submissions"]
    cutoff_ts = int((datetime.now(UTC) - timedelta(days=max_age_days)).timestamp())

    for algolia_q, must_contain in url_queries[:2]:
        try:
            payload = http.get_json(
                "https://hn.algolia.com/api/v1/search",
                params={
                    "query": algolia_q,
                    "restrictSearchableAttributes": "url",
                    "tags": "story",
                    "hitsPerPage": 5,
                },
            )
            matched_hits = [
                h
                for h in (payload.get("hits") or [])
                if must_contain in str(h.get("url") or "").lower()
            ]
            if matched_hits:
                total_subs = max(total_subs, len(matched_hits))
                for hit in matched_hits:
                    pts = int(hit.get("points") or 0)
                    cmts = int(hit.get("num_comments") or 0)
                    if best_hit is None or (pts + cmts * 2) > (
                        int(best_hit.get("points") or 0) + int(best_hit.get("num_comments") or 0) * 2
                    ):
                        best_hit = hit
        except Exception as exc:
            logger.debug("HN URL lookup failed for %r: %s", algolia_q, exc)

    # Fallback: strict title similarity search within recent window
    if best_hit is None and len(item.title) >= 16:
        core_title = re.split(r"\s+[|\-—–]\s+", item.title, maxsplit=1)[0].strip()
        if len(core_title) >= 14:
            try:
                payload = http.get_json(
                    "https://hn.algolia.com/api/v1/search_by_date",
                    params={
                        "query": core_title[:80],
                        "tags": "story",
                        "numericFilters": f"created_at_i>{cutoff_ts}",
                        "hitsPerPage": 5,
                    },
                )
                for hit in payload.get("hits") or []:
                    htitle = str(hit.get("title") or "")
                    if titles_are_duplicate(item.title, htitle):
                        total_subs += 1
                        pts = int(hit.get("points") or 0)
                        cmts = int(hit.get("num_comments") or 0)
                        if best_hit is None or (pts + cmts * 2) > (
                            int(best_hit.get("points") or 0)
                            + int(best_hit.get("num_comments") or 0) * 2
                        ):
                            best_hit = hit
            except Exception as exc:
                logger.debug("HN title lookup failed for %r: %s", core_title[:40], exc)

    if best_hit is not None:
        oid = str(best_hit.get("objectID") or "")
        result["hn_points"] = max(result["hn_points"], int(best_hit.get("points") or 0))
        result["hn_comments"] = max(result["hn_comments"], int(best_hit.get("num_comments") or 0))
        result["hn_submissions"] = max(total_subs, 1)
        if oid:
            result["hn_story_id"] = oid
            result["hn_url"] = f"https://news.ycombinator.com/item?id={oid}"

    # Fetch top 3 substantive engineer comments if there's an active HN discussion
    story_id = result.get("hn_story_id")
    if story_id and (result["hn_comments"] >= 2 or result["hn_points"] >= 15):
        try:
            detail = http.get_json(f"https://hn.algolia.com/api/v1/items/{story_id}")
            comments_out: list[str] = []
            for child in (detail.get("children") or [])[:10]:
                raw_txt = child.get("text") or ""
                if not raw_txt:
                    continue
                author = str(child.get("author") or "HN").strip()
                clean = html_lib.unescape(HTML_TAG_RE.sub(" ", raw_txt))
                clean = re.sub(r"\s+", " ", clean).strip()
                if len(clean) < 40:
                    continue
                if len(clean) > 260:
                    clean = clean[:257].rstrip() + "..."
                comments_out.append(f"@{author}: {clean}")
                if len(comments_out) >= 3:
                    break
            result["hn_top_comments"] = comments_out
        except Exception as exc:
            logger.debug("HN comment fetch failed for %s: %s", story_id, exc)

    return result


def lookup_arxiv_citation(arxiv_id: str, http: HttpClient) -> CitedReference | None:
    """Query OpenAlex (+ optional Hugging Face Papers) for real academic citation count."""
    title = f"arXiv:{arxiv_id}"
    cited_by = 0
    year: int | None = None
    hf_upvotes = 0

    try:
        oa = http.get_json(
            f"https://api.openalex.org/works/https://doi.org/10.48550/arXiv.{arxiv_id}"
        )
        if oa.get("title"):
            title = str(oa["title"]).strip()
        cited_by = int(oa.get("cited_by_count") or 0)
        if oa.get("publication_year"):
            year = int(oa["publication_year"])
    except Exception as exc:
        logger.debug("OpenAlex lookup failed for arXiv:%s: %s", arxiv_id, exc)

    try:
        hf = http.get_json(f"https://huggingface.co/api/papers/{arxiv_id}")
        if title == f"arXiv:{arxiv_id}" and hf.get("title"):
            title = str(hf["title"]).strip()
        hf_upvotes = int(hf.get("upvotes") or 0)
    except Exception:
        pass

    parts: list[str] = []
    if year:
        parts.append(str(year))
    if cited_by > 0:
        parts.append(f"{cited_by:,} 学术引用 (OpenAlex)")
    if hf_upvotes > 0:
        parts.append(f"HF {hf_upvotes} 赞")
    if not parts:
        parts.append(f"arXiv:{arxiv_id}")

    return CitedReference(
        kind="paper",
        title=title,
        url=f"https://arxiv.org/abs/{arxiv_id}",
        metric_label=" · ".join(parts),
        metric_value=cited_by,
        year=year,
    )


def lookup_github_repo(owner: str, repo: str, http: HttpClient) -> CitedReference | None:
    """Query GitHub REST API for real repository star count (respects optional GITHUB_TOKEN)."""
    headers: dict[str, str] = {"Accept": "application/vnd.github+json"}
    token = os.getenv("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    try:
        data = http.get_json(f"https://api.github.com/repos/{owner}/{repo}", headers=headers)
        stars = int(data.get("stargazers_count") or 0)
        full_name = str(data.get("full_name") or f"{owner}/{repo}")
        desc = str(data.get("description") or "").strip()
        label_title = f"{full_name} — {desc[:70]}" if desc else full_name
        return CitedReference(
            kind="github",
            title=label_title,
            url=f"https://github.com/{full_name}",
            metric_label=f"{format_compact_zh(stars)} ★ GitHub",
            metric_value=stars,
        )
    except Exception as exc:
        logger.debug("GitHub lookup failed for %s/%s: %s", owner, repo, exc)
        return CitedReference(
            kind="github",
            title=f"{owner}/{repo}",
            url=f"https://github.com/{owner}/{repo}",
            metric_label="GitHub 仓库",
            metric_value=0,
        )


def compute_discussion_heat_score(
    sig: CommunitySignals, *, is_curated_source: bool = False
) -> float:
    """Compute a 0.0-10.0 objective proof score from community discussion & verifiable citations."""
    # Baseline: verified Tier-1 curated channels start higher than unverified random radar hits
    score = 5.5 if is_curated_source else 3.5

    # 1. Hacker News & X peer discussions (strongest engineering community signals)
    if sig.hn_points > 0 or sig.hn_comments > 0:
        hn_boost = min(2.6, 0.7 * math.log10(1 + sig.hn_points + sig.hn_comments * 2))
        score += hn_boost
    if sig.x_total_likes > 0 or sig.x_posts_count > 0:
        x_boost = min(1.8, 0.45 * math.log10(1 + sig.x_total_likes + sig.x_posts_count * 10))
        score += x_boost

    # 2. YouTube audience reach & quality ratio (likes / views + comments)
    if sig.views is not None and sig.views > 0:
        if sig.views >= 2_000:
            score += min(1.5, 0.45 * math.log10(sig.views / 1_000.0 + 1))
        elif sig.views < 300 and not is_curated_source:
            score -= 1.0
        if sig.likes is not None and sig.views >= 500:
            like_ratio = sig.likes / max(1, sig.views)
            if like_ratio >= 0.03:
                score += 0.6
            elif like_ratio >= 0.015:
                score += 0.3
        if sig.comments is not None and sig.comments >= 20:
            score += min(0.5, 0.25 * math.log10(sig.comments))

    # 3. Verifiable academic papers & citations (like a paper's reference graph!)
    if sig.cited_papers_count > 0:
        score += min(1.0, 0.35 * sig.cited_papers_count)
    if sig.total_paper_citations > 0:
        score += min(1.2, 0.35 * math.log10(1 + sig.total_paper_citations))

    # 4. Open-source engineering artifacts (GitHub repos & stars)
    if sig.github_repos_count > 0:
        score += min(0.6, 0.3 * sig.github_repos_count)
    if sig.total_github_stars >= 100:
        score += min(0.9, 0.25 * math.log10(1 + sig.total_github_stars))

    # 5. Multi-platform / cross-source resonance
    if sig.cross_source_mentions >= 2:
        score += min(0.8, 0.4 * (sig.cross_source_mentions - 1))

    return round(max(1.0, min(10.0, score)), 2)


def format_proof_summary(sig: CommunitySignals) -> str:
    """Build a concise Chinese proof line summarizing verifiable discussion & citations."""
    parts: list[str] = []
    if sig.views is not None and sig.views > 0:
        yt_part = f"YouTube {format_compact_zh(sig.views)} 播放"
        if sig.likes is not None and sig.likes > 0:
            yt_part += f" · {format_compact_zh(sig.likes)} 赞"
        if sig.comments is not None and sig.comments > 0:
            yt_part += f" · {format_compact_zh(sig.comments)} 评"
        parts.append(yt_part)
    if sig.hn_points > 0 or sig.hn_comments > 0:
        parts.append(f"HN {sig.hn_points} 分 / {sig.hn_comments} 评")
    if sig.x_posts_count > 0:
        if sig.x_total_likes > 0:
            parts.append(f"X {sig.x_posts_count} 帖 ({format_compact_zh(sig.x_total_likes)} 赞)")
        else:
            parts.append(f"X {sig.x_posts_count} 关联原帖")
    if sig.cited_papers_count > 0:
        cite_str = (
            f" ({format_compact_zh(sig.total_paper_citations)} 引用)"
            if sig.total_paper_citations > 0
            else ""
        )
        parts.append(f"关联 {sig.cited_papers_count} 篇论文{cite_str}")
    if sig.github_repos_count > 0:
        star_str = (
            f" ({format_compact_zh(sig.total_github_stars)} ★)"
            if sig.total_github_stars > 0
            else ""
        )
        parts.append(f"{sig.github_repos_count} 开源库{star_str}")
    if sig.cross_source_mentions >= 2:
        parts.append(f"{sig.cross_source_mentions} 源共振")
    return " · ".join(parts)


def enrich_community_and_citation_signals(
    item: MediaItem,
    http: HttpClient,
    *,
    extra_text: str = "",
    x_bearer_token: str = "",
) -> CommunitySignals:
    """Collect real discussion metrics & paper/repo citations for a Stage-1 survivor (sequential)."""
    views = item.external_signals.get("views")
    likes = item.external_signals.get("likes")
    comments = item.external_signals.get("comments")

    # Pull YouTube watch stats if missing (works for both YouTube videos & podcasts with embedded YouTube ID)
    yt_id = item.youtube_video_id or str(item.external_signals.get("youtube_video_id") or "").strip()
    if yt_id and (views is None or likes is None):
        try:
            html = http.get_text(f"https://www.youtube.com/watch?v={yt_id}")
            stats = extract_youtube_watch_stats(html)
            if views is None and stats.get("views") is not None:
                views = stats["views"]
                item.external_signals["views"] = views
            if likes is None and stats.get("likes") is not None:
                likes = stats["likes"]
                item.external_signals["likes"] = likes
            if comments is None and stats.get("comments") is not None:
                comments = stats["comments"]
                item.external_signals["comments"] = comments
            if item.duration_seconds is None and stats.get("duration_seconds"):
                item.duration_seconds = int(stats["duration_seconds"])
            if stats.get("published_at") and stats["published_at"] < item.published_at:
                item.published_at = stats["published_at"]
        except Exception as exc:
            logger.debug("YouTube watch stats fetch failed for %s: %s", yt_id, exc)

    # Hacker News peer discussion & top engineer comments
    hn = lookup_hn_discussion(item, http)

    # Extract arXiv papers, GitHub repos & X status links from description + transcript + HN comments
    hn_text = "\n".join(hn.get("hn_top_comments") or [])
    combined_text = f"{item.description}\n{extra_text[:30000]}\n{hn_text}"
    x_disc = lookup_x_discussions(
        item,
        http,
        combined_text=combined_text,
        bearer_token=x_bearer_token,
    )
    arxiv_ids = extract_arxiv_ids(combined_text, limit=4)
    github_repos = extract_github_repos(combined_text, limit=2)

    references: list[CitedReference] = []
    if hn["hn_url"] and (hn["hn_points"] > 0 or hn["hn_comments"] > 0):
        references.append(
            CitedReference(
                kind="hn_discussion",
                title=f"Hacker News 同行讨论：{item.title[:65]}",
                url=hn["hn_url"],
                metric_label=f"{hn['hn_points']} 分 · {hn['hn_comments']} 评论",
                metric_value=hn["hn_points"],
            )
        )
    references.extend(x_disc.get("x_references") or [])

    total_paper_citations = 0
    papers_count = 0
    for aid in arxiv_ids:
        ref = lookup_arxiv_citation(aid, http)
        if ref is not None:
            references.append(ref)
            papers_count += 1
            total_paper_citations += ref.metric_value

    total_github_stars = 0
    repos_count = 0
    for owner, repo in github_repos:
        ref = lookup_github_repo(owner, repo, http)
        if ref is not None:
            references.append(ref)
            repos_count += 1
            total_github_stars += ref.metric_value

    cross_mentions = int(item.external_signals.get("cross_source_mentions") or 1)
    sig = CommunitySignals(
        views=int(views) if views is not None else None,
        likes=int(likes) if likes is not None else None,
        comments=int(comments) if comments is not None else None,
        hn_points=int(hn["hn_points"]),
        hn_comments=int(hn["hn_comments"]),
        hn_submissions=int(hn["hn_submissions"]),
        hn_url=str(hn["hn_url"]),
        hn_top_comments=list(hn["hn_top_comments"]),
        x_posts_count=int(x_disc["x_posts_count"]),
        x_total_likes=int(x_disc["x_total_likes"]),
        x_search_url=str(x_disc["x_search_url"]),
        x_top_posts=list(x_disc["x_top_posts"]),
        cross_source_mentions=cross_mentions,
        cited_papers_count=papers_count,
        total_paper_citations=total_paper_citations,
        github_repos_count=repos_count,
        total_github_stars=total_github_stars,
        references=references,
    )
    is_curated = item.discovery_layer == DiscoveryLayer.CURATED_FEED
    sig.discussion_heat_score = compute_discussion_heat_score(sig, is_curated_source=is_curated)
    sig.proof_summary = format_proof_summary(sig)
    return sig
