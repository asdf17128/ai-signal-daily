from __future__ import annotations

from pathlib import Path

from ai_signal.ingestion.transcripts import format_seconds
from ai_signal.models import DailyDigest


def write_markdown_archive(digests: list[DailyDigest], archive_dir: Path) -> list[Path]:
    """Export every DailyDigest to clean Obsidian/Git-friendly Markdown files plus an index README."""
    archive_dir.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []

    for digest in digests:
        md_path = archive_dir / f"{digest.date}.md"
        lines: list[str] = [
            f"# AI Signal Daily · Issue #{digest.issue_number:03d} ({digest.date})",
            "",
            f"> {digest.editorial_overview}",
            "",
            f"- 精选条数：**{len(digest.entries)}**",
            f"- 漏斗统计：抓取 {digest.stats.ingested_total} → 初筛 {digest.stats.after_stage1_triage} → 深度评估 {digest.stats.stage2_evaluated} → 入选 {digest.stats.selected_count}",
            "",
            "---",
            "",
        ]

        for entry in digest.entries:
            dur = format_seconds(entry.duration_seconds) if entry.duration_seconds else "未知时长"
            fmt = "视频" if entry.media_format.value == "video" else "播客"
            lines.extend(
                [
                    f"## #{entry.rank:02d} {entry.zh_title}",
                    "",
                    f"**原题**：[{entry.original_title}]({entry.url})  ",
                    f"**分类**：`{entry.track_label}` · **形式**：{fmt} ({dur}) · **来源**：{entry.source_name} · **综合信号分**：**{entry.composite_score:.1f} / 10**",
                    "",
                    f"> **核心命题**：{entry.one_line_thesis}",
                    "",
                    f"**为什么不是新闻**：{entry.why_not_news}",
                    "",
                    "### 核心研发养分",
                ]
            )
            for insight in entry.key_insights:
                lines.append(f"- {insight}")
            if entry.rd_takeaways:
                lines.append("")
                lines.append("### 可落地启发")
                for takeaway in entry.rd_takeaways:
                    lines.append(f"- {takeaway}")
            if entry.notable_quote:
                lines.append("")
                lines.append(f"> 「{entry.notable_quote}」")
            if entry.chapters:
                lines.append("")
                lines.append("### 关键章节")
                for ch in entry.chapters:
                    lines.append(f"- `{ch.timestamp}` {ch.title}")
            r = entry.rubric
            lines.extend(
                [
                    "",
                    f"<sub>五维评分：研发养分 {r.rd_nourishment:.1f} · 前沿深度 {r.frontier_depth:.1f} · 第一性原理 {r.first_principles:.1f} · 长期保鲜 {r.longevity:.1f} · 信息密度 {r.signal_density:.1f} | 适合：{entry.target_audience}</sub>",
                    "",
                    "---",
                    "",
                ]
            )

        md_path.write_text("\n".join(lines).strip() + "\n", encoding="utf-8")
        written.append(md_path)

    # Index file
    index_lines = [
        "# AI Signal Daily · 历史归档",
        "",
        "每一期精选均为去新闻化、重研发养分与一线思想的高信噪比视频与播客合集。",
        "",
        "| 期号 | 日期 | 条数 | 今日主编洞察 |",
        "| --- | --- | --- | --- |",
    ]
    for digest in digests:
        brief = digest.editorial_overview.replace("|", "\\|").replace("\n", " ")
        index_lines.append(
            f"| #{digest.issue_number:03d} | [{digest.date}](./{digest.date}.md) | {len(digest.entries)} | {brief} |"
        )
    readme_path = archive_dir / "README.md"
    readme_path.write_text("\n".join(index_lines) + "\n", encoding="utf-8")
    written.append(readme_path)
    return written
