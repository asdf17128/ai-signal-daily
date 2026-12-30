from __future__ import annotations

import html
import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path

from ai_signal.config import RuntimeConfig
from ai_signal.ingestion.transcripts import format_seconds
from ai_signal.models import CuratedEntry, DailyDigest


def _render_entry_html(entry: CuratedEntry) -> str:
    dur = format_seconds(entry.duration_seconds) if entry.duration_seconds else "—"
    insights_li = "".join(f"<li>{html.escape(i)}</li>" for i in entry.key_insights)
    takeaways_li = "".join(f"<li>{html.escape(t)}</li>" for t in entry.rd_takeaways)
    chapters_li = "".join(
        f"<li><code>{html.escape(c.timestamp)}</code> {html.escape(c.title)}</li>"
        for c in entry.chapters
    )
    parts = [
        f"<p><strong>[{html.escape(entry.track_label)} · 综合分 {entry.composite_score:.1f}/10 · {entry.media_format.value.upper()} {dur}]</strong></p>",
        f"<p><strong>核心命题：</strong>{html.escape(entry.one_line_thesis)}</p>",
        f"<p><strong>为什么不是新闻：</strong>{html.escape(entry.why_not_news)}</p>",
        f"<p><strong>来源：</strong>{html.escape(entry.source_name)}（原题：{html.escape(entry.original_title)}）</p>",
    ]
    if insights_li:
        parts.append(f"<h4>核心研发养分</h4><ul>{insights_li}</ul>")
    if takeaways_li:
        parts.append(f"<h4>可落地研发启发</h4><ul>{takeaways_li}</ul>")
    if entry.notable_quote:
        parts.append(f"<blockquote>{html.escape(entry.notable_quote)}</blockquote>")
    if entry.study_dossier:
        sd = entry.study_dossier
        if sd.problem_context:
            parts.append(f"<h4>问题背景与约束</h4><p>{html.escape(sd.problem_context)}</p>")
        if sd.deep_modules:
            mods_html = []
            for mod in sd.deep_modules:
                det_li = "".join(f"<li>{html.escape(d)}</li>" for d in mod.technical_details)
                ts_prefix = f"<code>{html.escape(mod.timestamp)}</code> " if mod.timestamp else ""
                ev_p = (
                    f"<p><em>实证/案例：</em>{html.escape(mod.evidence_or_numbers)}</p>"
                    if mod.evidence_or_numbers
                    else ""
                )
                mods_html.append(
                    f"<h5>{ts_prefix}{html.escape(mod.heading)}</h5>"
                    f"<p>{html.escape(mod.core_argument)}</p><ul>{det_li}</ul>{ev_p}"
                )
            parts.append("<h4>深度研学讲义</h4>" + "".join(mods_html))
        if sd.engineering_playbook:
            pb_li = "".join(f"<li>{html.escape(p)}</li>" for p in sd.engineering_playbook)
            parts.append(f"<h4>研发行动手册</h4><ul>{pb_li}</ul>")
    if chapters_li:
        parts.append(f"<h4>关键章节</h4><ul>{chapters_li}</ul>")
    parts.append(f'<p><a href="{html.escape(entry.url)}">打开原始视频 / 播客 ↗</a></p>')
    return "\n".join(parts)


def write_feeds(digests: list[DailyDigest], config: RuntimeConfig) -> tuple[Path, Path]:
    """Generate both Atom (site/feed.xml) and RSS 2.0 (site/rss.xml) feeds."""
    config.site_dir.mkdir(parents=True, exist_ok=True)
    atom_path = config.site_dir / "feed.xml"
    rss_path = config.site_dir / "rss.xml"

    base_url = config.site_base_url or "https://blog.vinividivici.top"
    site_title = config.profile.site.title
    site_subtitle = config.profile.site.subtitle
    updated_at = digests[0].generated_at if digests else datetime.now(UTC)
    if updated_at.tzinfo is None:
        updated_at = updated_at.replace(tzinfo=UTC)

    # Flatten recent 50 curated entries across most recent digests for RSS readers
    flat_items: list[tuple[DailyDigest, CuratedEntry]] = []
    for digest in digests[:7]:
        for entry in digest.entries:
            flat_items.append((digest, entry))
    flat_items = flat_items[:50]

    # --- Atom 1.0 (feed.xml) ---
    ET.register_namespace("", "http://www.w3.org/2005/Atom")
    feed = ET.Element("{http://www.w3.org/2005/Atom}feed")
    ET.SubElement(feed, "id").text = f"{base_url}/feed.xml"
    ET.SubElement(feed, "title").text = f"{site_title} · {site_subtitle}"
    ET.SubElement(feed, "subtitle").text = config.profile.site.description or site_subtitle
    ET.SubElement(feed, "updated").text = updated_at.isoformat()
    ET.SubElement(feed, "link", {"href": f"{base_url}/", "rel": "alternate"})
    ET.SubElement(feed, "link", {"href": f"{base_url}/feed.xml", "rel": "self"})

    for digest, entry in flat_items:
        node = ET.SubElement(feed, "entry")
        ET.SubElement(node, "id").text = f"{base_url}/#{digest.date}/{entry.item_id}"
        ET.SubElement(node, "title").text = f"[{digest.date} #{entry.rank:02d}] {entry.zh_title}"
        ET.SubElement(node, "link", {"href": entry.url, "rel": "alternate"})
        pub = entry.published_at
        if pub.tzinfo is None:
            pub = pub.replace(tzinfo=UTC)
        gen = digest.generated_at
        if gen.tzinfo is None:
            gen = gen.replace(tzinfo=UTC)
        ET.SubElement(node, "published").text = pub.isoformat()
        ET.SubElement(node, "updated").text = gen.isoformat()
        author = ET.SubElement(node, "author")
        ET.SubElement(author, "name").text = entry.source_name
        ET.SubElement(node, "category", {"term": entry.track, "label": entry.track_label})
        ET.SubElement(node, "summary").text = entry.one_line_thesis
        content_el = ET.SubElement(node, "content", {"type": "html"})
        content_el.text = _render_entry_html(entry)

    ET.indent(feed, space="  ")
    atom_xml = '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(feed, encoding="unicode")
    atom_path.write_text(atom_xml + "\n", encoding="utf-8")

    # --- RSS 2.0 (rss.xml) ---
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")
    ET.SubElement(channel, "title").text = f"{site_title} · {site_subtitle}"
    ET.SubElement(channel, "link").text = f"{base_url}/"
    ET.SubElement(channel, "description").text = config.profile.site.description or site_subtitle
    ET.SubElement(channel, "language").text = config.profile.site.language
    ET.SubElement(channel, "lastBuildDate").text = format_datetime(updated_at)

    for digest, entry in flat_items:
        item_el = ET.SubElement(channel, "item")
        ET.SubElement(item_el, "title").text = f"[{digest.date} #{entry.rank:02d}] {entry.zh_title}"
        ET.SubElement(item_el, "link").text = entry.url
        ET.SubElement(item_el, "guid", {"isPermaLink": "false"}).text = (
            f"{digest.date}:{entry.item_id}"
        )
        pub = entry.published_at
        if pub.tzinfo is None:
            pub = pub.replace(tzinfo=UTC)
        ET.SubElement(item_el, "pubDate").text = format_datetime(pub)
        ET.SubElement(item_el, "category").text = entry.track_label
        ET.SubElement(item_el, "description").text = _render_entry_html(entry)

    ET.indent(rss, space="  ")
    rss_xml = '<?xml version="1.0" encoding="utf-8"?>\n' + ET.tostring(rss, encoding="unicode")
    rss_path.write_text(rss_xml + "\n", encoding="utf-8")

    return atom_path, rss_path
