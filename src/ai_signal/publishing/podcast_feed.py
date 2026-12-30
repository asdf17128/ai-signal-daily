from __future__ import annotations

from datetime import UTC, datetime
from email.utils import format_datetime
from pathlib import Path
from xml.sax.saxutils import escape

from ai_signal.config import RuntimeConfig
from ai_signal.models import DailyDigest


def _fmt_itunes_duration(seconds: int) -> str:
    sec = max(0, int(seconds))
    h, rem = divmod(sec, 3600)
    m, s = divmod(rem, 60)
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}"
    return f"{m:02d}:{s:02d}"


def _cdata(text: str) -> str:
    safe = (text or "").replace("]]>", "]]]]><![CDATA[>")
    return f"<![CDATA[{safe}]]>"


def write_podcast_feed(digests: list[DailyDigest], config: RuntimeConfig) -> Path:
    """Write a strict 小宇宙 & Apple Podcasts compliant RSS 2.0 + iTunes podcast feed (site/podcast.xml)."""
    site_dir = config.site_dir
    site_dir.mkdir(parents=True, exist_ok=True)

    p_cfg = config.profile.podcast
    base_url = (config.site_base_url or config.profile.site.base_url or "https://blog.vinividivici.top").rstrip("/")
    feed_url = f"{base_url}/podcast.xml"
    cover_url = f"{base_url}/{p_cfg.cover_rel_path.lstrip('/')}"
    explicit_str = "true" if p_cfg.explicit else "false"

    episodes = [d for d in digests if d.podcast is not None and d.podcast.audio_rel_path]
    build_dt = episodes[0].podcast.generated_at if (episodes and episodes[0].podcast) else datetime.now(UTC)
    last_build = format_datetime(build_dt.astimezone(UTC))

    lines: list[str] = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<rss version="2.0"',
        '  xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"',
        '  xmlns:content="http://purl.org/rss/1.0/modules/content/"',
        '  xmlns:atom="http://www.w3.org/2005/Atom">',
        "  <channel>",
        f"    <title>{escape(p_cfg.title)}</title>",
        f"    <link>{escape(base_url)}/</link>",
        f'    <atom:link href="{escape(feed_url)}" rel="self" type="application/rss+xml" />',
        f"    <language>{escape(p_cfg.language)}</language>",
        f"    <copyright>Copyright &#xA9; {datetime.now(UTC).year} {escape(p_cfg.author)}</copyright>",
        f"    <lastBuildDate>{last_build}</lastBuildDate>",
        f"    <description>{escape(p_cfg.description)}</description>",
        f"    <itunes:subtitle>{escape(p_cfg.subtitle)}</itunes:subtitle>",
        f"    <itunes:summary>{escape(p_cfg.description)}</itunes:summary>",
        f"    <itunes:author>{escape(p_cfg.author)}</itunes:author>",
        "    <itunes:type>episodic</itunes:type>",
        f"    <itunes:explicit>{explicit_str}</itunes:explicit>",
        "    <itunes:owner>",
        f"      <itunes:name>{escape(p_cfg.owner_name)}</itunes:name>",
        f"      <itunes:email>{escape(p_cfg.owner_email)}</itunes:email>",
        "    </itunes:owner>",
        f'    <itunes:image href="{escape(cover_url)}" />',
        "    <image>",
        f"      <url>{escape(cover_url)}</url>",
        f"      <title>{escape(p_cfg.title)}</title>",
        f"      <link>{escape(base_url)}/</link>",
        "    </image>",
        f'    <itunes:category text="{escape(p_cfg.category)}" />',
    ]

    for digest in episodes:
        ep = digest.podcast
        if ep is None:
            continue
        audio_url = f"{base_url}/{ep.audio_rel_path.lstrip('/')}"
        pub_dt = format_datetime(ep.generated_at.astimezone(UTC))
        guid = f"ai-signal-daily-ep-{digest.issue_number:03d}-{digest.date}"
        plain_desc = ep.summary or digest.editorial_overview
        shownotes = ep.shownotes_html or f"<p>{escape(plain_desc)}</p>"

        lines.extend(
            [
                "    <item>",
                f"      <title>{escape(ep.episode_title)}</title>",
                f"      <link>{escape(base_url)}/</link>",
                f'      <guid isPermaLink="false">{escape(guid)}</guid>',
                f"      <pubDate>{pub_dt}</pubDate>",
                f"      <description>{_cdata(plain_desc)}</description>",
                f"      <content:encoded>{_cdata(shownotes)}</content:encoded>",
                f'      <enclosure url="{escape(audio_url)}" length="{ep.audio_bytes}" type="audio/mpeg" />',
                f"      <itunes:title>{escape(ep.episode_title)}</itunes:title>",
                f"      <itunes:author>{escape(p_cfg.author)}</itunes:author>",
                f"      <itunes:summary>{escape(plain_desc)}</itunes:summary>",
                f"      <itunes:duration>{_fmt_itunes_duration(ep.duration_seconds)}</itunes:duration>",
                f"      <itunes:episode>{digest.issue_number}</itunes:episode>",
                "      <itunes:episodeType>full</itunes:episodeType>",
                f"      <itunes:explicit>{explicit_str}</itunes:explicit>",
                f'      <itunes:image href="{escape(cover_url)}" />',
                "    </item>",
            ]
        )

    lines.extend(["  </channel>", "</rss>"])
    out_path = site_dir / "podcast.xml"
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return out_path
