from __future__ import annotations

import logging
import math
import re
from datetime import UTC, datetime, timedelta
from typing import Any

from bs4 import BeautifulSoup

from ai_signal.ingestion.http_client import HttpClient
from ai_signal.models import (
    CitedReference,
    CommunitySignals,
    DiscoveryLayer,
    MediaFormat,
    MediaItem,
    TranscriptBundle,
)

logger = logging.getLogger(__name__)

ARXIV_ID_RE = re.compile(r"arxiv\.org/(?:abs|pdf|html)/(\d{4}\.\d{4,5})", re.IGNORECASE)

# Filter out pure theoretical / math-proof papers that are inaccessible to general AI builders
THEORY_ONLY_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\b(minimax|sample complexity|pac-bayes|rademacher|convergence rate|lower bound|upper bound)\b",
        r"\b(non-convex optimization|stochastic gradient descent convergence|generalization bound)\b",
        r"\b(provable|asymptotic|banach|hilbert|riemannian manifold|topological)\b",
        r"\b(theorem|proof of|expressivity of|approximation rate)\b",
    )
]

APPLIED_BOOST_KEYWORDS = (
    "agent",
    "coding",
    "code",
    "software",
    "benchmark",
    "eval",
    "reasoning",
    "context",
    "memory",
    "tool",
    "workflow",
    "harness",
    "multimodal",
    "world model",
    "inference",
    "long-horizon",
    "computer use",
    "gui",
    "technical report",
    "claude",
    "deepseek",
    "qwen",
)


def _is_pure_theory_paper(title: str, abstract: str) -> bool:
    blob = f"{title} {abstract[:500]}"
    hits = sum(1 for pat in THEORY_ONLY_PATTERNS if pat.search(blob))
    if hits >= 2:
        return True
    if hits == 1 and not any(kw in blob.lower() for kw in APPLIED_BOOST_KEYWORDS):
        return True
    return False


def fetch_hot_papers(
    http: HttpClient,
    *,
    lookback_days: int = 7,
    seen_ledger: dict[str, dict[str, Any]] | None = None,
    max_candidates: int = 8,
) -> list[tuple[MediaItem, CommunitySignals]]:
    """Discover the hottest recent applied AI papers via Hugging Face Daily Papers + HN arXiv stories."""
    seen = seen_ledger or {}
    now = datetime.now(UTC)
    papers_by_id: dict[str, dict[str, Any]] = {}

    # 1. Hugging Face Daily Papers across recent days (real upvotes, comments, GitHub stars!)
    dates_to_check = [None] + [
        (now - timedelta(days=d)).strftime("%Y-%m-%d") for d in range(1, max(2, lookback_days))
    ]
    for d_str in dates_to_check[:6]:
        params: dict[str, Any] = {"limit": 30}
        if d_str:
            params["date"] = d_str
        try:
            rows = http.get_json("https://huggingface.co/api/daily_papers", params=params)
        except Exception as exc:
            logger.debug("HF daily_papers fetch failed (%s): %s", d_str or "latest", exc)
            continue
        if not isinstance(rows, list):
            continue
        for row in rows:
            po = row.get("paper") or {}
            aid = str(po.get("id") or "").strip()
            title = str(po.get("title") or row.get("title") or "").strip()
            if not aid or not title:
                continue
            pub_raw = str(po.get("publishedAt") or row.get("publishedAt") or "").replace("Z", "+00:00")
            try:
                pub_dt = datetime.fromisoformat(pub_raw)
                if pub_dt.tzinfo is None:
                    pub_dt = pub_dt.replace(tzinfo=UTC)
            except ValueError:
                pub_dt = now

            authors = [
                str(a.get("name") or "").strip()
                for a in (po.get("authors") or [])[:5]
                if isinstance(a, dict) and a.get("name")
            ]
            rec = papers_by_id.setdefault(
                aid,
                {
                    "arxiv_id": aid,
                    "title": title,
                    "summary": str(po.get("summary") or row.get("summary") or "").strip(),
                    "ai_summary": str(po.get("ai_summary") or "").strip(),
                    "authors": authors,
                    "published_at": pub_dt,
                    "hf_upvotes": 0,
                    "hf_comments": 0,
                    "github_repo": "",
                    "github_stars": 0,
                    "hn_points": 0,
                    "hn_comments": 0,
                    "hn_url": "",
                    "hn_story_id": "",
                    "thumbnail": str(row.get("thumbnail") or ""),
                },
            )
            rec["hf_upvotes"] = max(rec["hf_upvotes"], int(po.get("upvotes") or 0))
            rec["hf_comments"] = max(rec["hf_comments"], int(row.get("numComments") or 0))
            if po.get("githubRepo") and not rec["github_repo"]:
                rec["github_repo"] = str(po["githubRepo"]).strip()
            rec["github_stars"] = max(rec["github_stars"], int(po.get("githubStars") or 0))

    # 2. Hacker News high-discussion arXiv papers from the past lookback_days
    cutoff_ts = int((now - timedelta(days=lookback_days)).timestamp())
    try:
        hn_payload = http.get_json(
            "https://hn.algolia.com/api/v1/search_by_date",
            params={
                "query": "arxiv.org",
                "restrictSearchableAttributes": "url",
                "tags": "story",
                "numericFilters": f"created_at_i>{cutoff_ts},points>=25",
                "hitsPerPage": 30,
            },
        )
        for hit in hn_payload.get("hits") or []:
            url = str(hit.get("url") or "")
            m = ARXIV_ID_RE.search(url)
            if not m:
                continue
            aid = m.group(1)
            pts = int(hit.get("points") or 0)
            cmts = int(hit.get("num_comments") or 0)
            oid = str(hit.get("objectID") or "")
            created_ts = int(hit.get("created_at_i") or now.timestamp())
            rec = papers_by_id.setdefault(
                aid,
                {
                    "arxiv_id": aid,
                    "title": str(hit.get("title") or f"arXiv:{aid}").strip(),
                    "summary": "",
                    "ai_summary": "",
                    "authors": [],
                    "published_at": datetime.fromtimestamp(created_ts, tz=UTC),
                    "hf_upvotes": 0,
                    "hf_comments": 0,
                    "github_repo": "",
                    "github_stars": 0,
                    "hn_points": 0,
                    "hn_comments": 0,
                    "hn_url": "",
                    "hn_story_id": "",
                    "thumbnail": "",
                },
            )
            if pts >= rec["hn_points"]:
                rec["hn_points"] = pts
                rec["hn_comments"] = cmts
                if oid:
                    rec["hn_story_id"] = oid
                    rec["hn_url"] = f"https://news.ycombinator.com/item?id={oid}"
    except Exception as exc:
        logger.debug("HN arXiv paper discovery failed: %s", exc)

    # 3. Filter out already-seen & pure-theory math papers, then rank by real community buzz
    ranked: list[tuple[float, dict[str, Any]]] = []
    for aid, rec in papers_by_id.items():
        item_id = f"paper:{aid}"
        if item_id in seen:
            continue
        if _is_pure_theory_paper(rec["title"], rec["summary"]):
            continue
        # Only keep recent arXiv papers by both publish date AND arXiv YYMM identifier (blocks 2015 papers reposted on HN)
        if (now - rec["published_at"]).days > 45:
            continue
        if len(aid) >= 4 and aid[:4].isdigit():
            arxiv_year = 2000 + int(aid[:2])
            arxiv_month = int(aid[2:4])
            months_old = (now.year - arxiv_year) * 12 + (now.month - arxiv_month)
            if months_old > 4 or months_old < -1:
                continue

        heat = (
            rec["hf_upvotes"] * 1.6
            + rec["hf_comments"] * 4.0
            + rec["hn_points"] * 1.3
            + rec["hn_comments"] * 2.5
            + math.log10(1 + rec["github_stars"]) * 18.0
        )
        blob_low = f"{rec['title']} {rec['summary'][:400]}".lower()
        applied_hits = sum(1 for kw in APPLIED_BOOST_KEYWORDS if kw in blob_low)
        heat += min(25.0, applied_hits * 6.0)
        if heat < 12.0:
            continue
        ranked.append((heat, rec))

    ranked.sort(key=lambda pair: (pair[0], pair[1]["published_at"]), reverse=True)

    results: list[tuple[MediaItem, CommunitySignals]] = []
    for heat_raw, rec in ranked[:max_candidates]:
        aid = rec["arxiv_id"]
        authors_str = ", ".join(rec["authors"][:4]) or "arXiv Authors"
        refs: list[CitedReference] = [
            CitedReference(
                kind="paper",
                title=f"{rec['title']} (arXiv:{aid})",
                url=f"https://arxiv.org/abs/{aid}",
                metric_label=f"HF {rec['hf_upvotes']} 赞 · {rec['hf_comments']} 评"
                if rec["hf_upvotes"]
                else f"arXiv:{aid}",
                metric_value=rec["hf_upvotes"],
                year=rec["published_at"].year,
            )
        ]
        if rec["hf_upvotes"] > 0:
            refs.append(
                CitedReference(
                    kind="web",
                    title=f"Hugging Face Papers 讨论页 ({aid})",
                    url=f"https://huggingface.co/papers/{aid}",
                    metric_label=f"{rec['hf_upvotes']} 赞 · {rec['hf_comments']} 评论",
                    metric_value=rec["hf_upvotes"],
                )
            )
        if rec["github_repo"]:
            refs.append(
                CitedReference(
                    kind="github",
                    title=rec["github_repo"].replace("https://github.com/", ""),
                    url=rec["github_repo"],
                    metric_label=f"{rec['github_stars']:,} ★ GitHub" if rec["github_stars"] else "开源代码仓库",
                    metric_value=rec["github_stars"],
                )
            )
        if rec["hn_url"]:
            refs.append(
                CitedReference(
                    kind="hn_discussion",
                    title=f"Hacker News 论文讨论 ({rec['hn_points']} 分)",
                    url=rec["hn_url"],
                    metric_label=f"{rec['hn_points']} 分 · {rec['hn_comments']} 评论",
                    metric_value=rec["hn_points"],
                )
            )

        proof_parts: list[str] = []
        if rec["hf_upvotes"] > 0:
            proof_parts.append(f"HF Papers {rec['hf_upvotes']} 赞 / {rec['hf_comments']} 评")
        if rec["hn_points"] > 0:
            proof_parts.append(f"HN {rec['hn_points']} 分 / {rec['hn_comments']} 评")
        if rec["github_stars"] > 0:
            proof_parts.append(f"GitHub {rec['github_stars']:,} ★")
        proof_parts.append(f"arXiv:{aid}")

        from urllib.parse import quote_plus

        title_short = str(rec["title"])[:50]
        x_q = f'{aid} OR "{title_short}"'
        x_search_url = f"https://x.com/search?q={quote_plus(x_q)}&f=top"
        heat_norm = round(min(9.8, max(6.0, 5.5 + math.log10(1 + heat_raw) * 1.9)), 2)

        sig = CommunitySignals(
            hn_points=rec["hn_points"],
            hn_comments=rec["hn_comments"],
            hn_submissions=1 if rec["hn_url"] else 0,
            hn_url=rec["hn_url"],
            x_search_url=x_search_url,
            cross_source_mentions=(1 if rec["hf_upvotes"] else 0) + (1 if rec["hn_points"] else 0),
            cited_papers_count=1,
            github_repos_count=1 if rec["github_repo"] else 0,
            total_github_stars=rec["github_stars"],
            references=refs,
            discussion_heat_score=heat_norm,
            proof_summary=" · ".join(proof_parts),
        )

        item = MediaItem(
            item_id=f"paper:{aid}",
            title=rec["title"],
            url=f"https://arxiv.org/abs/{aid}",
            media_format=MediaFormat.PAPER,
            source_id="hf_daily_papers",
            source_name="Hugging Face Daily Papers / arXiv",
            author=authors_str,
            published_at=rec["published_at"],
            description=(rec["summary"] or rec["ai_summary"])[:4000],
            thumbnail_url=rec["thumbnail"],
            language="en",
            track_hint="hot_paper",
            discovery_layer=DiscoveryLayer.PAPER_TRENDING,
            discovery_label=f"热议论文 · arXiv:{aid}",
            source_priority=1.25,
            external_signals={
                "arxiv_id": aid,
                "hf_upvotes": rec["hf_upvotes"],
                "hf_comments": rec["hf_comments"],
                "github_repo": rec["github_repo"],
                "github_stars": rec["github_stars"],
                "hn_points": rec["hn_points"],
                "hn_comments": rec["hn_comments"],
                "hn_story_id": rec["hn_story_id"],
            },
        )
        results.append((item, sig))

    return results


def fetch_paper_full_text(
    item: MediaItem,
    http: HttpClient,
    *,
    max_chars: int = 24000,
) -> TranscriptBundle:
    """Extract clean structured full text from arXiv HTML (falls back to arXiv abstract)."""
    aid = str(item.external_signals.get("arxiv_id") or item.item_id.replace("paper:", "")).strip()
    if aid:
        try:
            raw_html = http.get_text(f"https://arxiv.org/html/{aid}")
            soup = BeautifulSoup(raw_html, "html.parser")
            for tag in soup(["script", "style", "nav", "header", "footer", "svg"]):
                tag.decompose()
            # Drop bibliography / references sections to save token budget for core paper body
            for bib in soup.select(".ltx_bibliography, #bib, section.ltx_bibliography"):
                bib.decompose()
            # Replace noisy MathML trees with concise TeX annotation when present
            for math_el in soup.find_all("math"):
                ann = math_el.find("annotation", attrs={"encoding": "application/x-tex"})
                replacement = (ann.get_text(" ", strip=True) if ann else math_el.get("alttext") or "")
                math_el.replace_with(f" {replacement} " if replacement else " ")

            body_el = soup.find("article") or soup.find("main") or soup.body
            if body_el:
                blocks: list[str] = []
                for el in body_el.find_all(["h1", "h2", "h3", "h4", "p", "li"]):
                    txt = re.sub(r"\s+", " ", el.get_text(" ", strip=True)).strip()
                    if len(txt) < 20 and el.name not in ("h1", "h2", "h3", "h4"):
                        continue
                    if el.name in ("h1", "h2", "h3", "h4"):
                        blocks.append(f"\n## {txt}")
                    else:
                        blocks.append(txt)
                full_text = "\n".join(blocks).strip()
                word_count = len(full_text.split())
                if word_count >= 500:
                    sampled_text = full_text[:max_chars]
                    return TranscriptBundle(
                        text=sampled_text[:16000],
                        full_text=full_text,
                        source="arxiv_html",
                        language="en",
                        word_count=word_count,
                        sampled=len(full_text) > 16000,
                    )
        except Exception as exc:
            logger.debug("arXiv HTML fetch unavailable for %s (%s); using abstract.", aid, exc)

    # Fallback: fetch official arXiv API abstract if description was sparse
    abstract = item.description
    if aid and len(abstract.split()) < 80:
        try:
            xml = http.get_text(f"https://export.arxiv.org/api/query?id_list={aid}")
            m = re.search(r"<summary[^>]*>(.*?)</summary>", xml, re.DOTALL)
            if m:
                abstract = re.sub(r"\s+", " ", m.group(1)).strip()
        except Exception:
            pass

    return TranscriptBundle(
        text=abstract[:12000],
        full_text=abstract,
        source="arxiv_abstract",
        language="en",
        word_count=len(abstract.split()),
        sampled=False,
    )
