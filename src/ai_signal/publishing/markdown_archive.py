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
        ]
        if digest.learning_roadmap:
            lines.extend([f"> **今日学习路线图**：{digest.learning_roadmap}", ""])
        lines.extend(
            [
                f"- 精选条数：**{len(digest.entries)}**",
                f"- 漏斗统计：抓取 {digest.stats.ingested_total} → 初筛 {digest.stats.after_stage1_triage} → 字幕覆盖 {digest.stats.transcripts_fetched} → 深度评估 {digest.stats.stage2_evaluated} → 入选 {digest.stats.selected_count}",
                "",
                "---",
                "",
            ]
        )

        for entry in digest.entries:
            dur = format_seconds(entry.duration_seconds) if entry.duration_seconds else ""
            fmt = {
                "video": "视频",
                "podcast": "播客",
                "paper": "论文精读",
                "news_digest": "本日要闻",
            }.get(entry.media_format.value, entry.media_format.value)
            fmt_str = f"{fmt} ({dur})" if dur else fmt
            tr_info = f" · **文本**：`{entry.transcript_source}` ({entry.transcript_words:,} 词)" if entry.transcript_words else ""
            cs = entry.community_signals
            proof_parts: list[str] = []
            if cs and cs.proof_summary:
                proof_parts.append(cs.proof_summary)
            if cs and cs.hn_url:
                proof_parts.append(f"[HN 讨论]({cs.hn_url})")
            if cs and cs.x_search_url:
                proof_parts.append(f"[X 讨论检索]({cs.x_search_url})")
            proof_line = f"**讨论与引证**：{' · '.join(proof_parts)}" if proof_parts else ""
            lines.extend(
                [
                    f"## #{entry.rank:02d} {entry.zh_title}",
                    "",
                    f"**原题**：[{entry.original_title}]({entry.url})  ",
                    f"**分类**：`{entry.track_label}` · **形式**：{fmt_str} · **来源**：{entry.source_name} · **发布**：{entry.published_at.strftime('%Y-%m-%d')} · **综合信号分**：**{entry.composite_score:.1f} / 10**{tr_info}",
                    *([proof_line] if proof_line else []),
                    "",
                    f"> **核心观点**：{entry.one_line_thesis}",
                    "",
                    f"**为什么值得看**：{entry.why_not_news}",
                    "",
                    "### 要点速览",
                ]
            )
            for insight in entry.key_insights:
                lines.append(f"- {insight}")
            if entry.news_items:
                lines.append("")
                lines.append("### 📰 今日要闻明细")
                by_cat: dict[str, list] = {}
                for ni in entry.news_items:
                    by_cat.setdefault(ni.category or "产业与动态", []).append(ni)
                for cat, cat_items in by_cat.items():
                    lines.append("")
                    lines.append(f"#### {cat}")
                    for ni in cat_items:
                        meta_tag = f"（{ni.heat_label or ni.source_name}）" if (ni.heat_label or ni.source_name) else ""
                        lines.append(f"- **[{ni.headline}]({ni.url})** {meta_tag}：{ni.summary}")
                lines.append("")

            if entry.rd_takeaways:
                lines.append("")
                lines.append("### 可落地启发")
                for takeaway in entry.rd_takeaways:
                    lines.append(f"- {takeaway}")
            if entry.notable_quote:
                lines.append("")
                lines.append(f"> 「{entry.notable_quote}」")

            if entry.study_dossier:
                sd = entry.study_dossier
                grounding_note = (
                    "基于完整逐字稿"
                    if entry.transcript_source not in ("none", "show_notes")
                    else "基于详尽课程大纲/文稿"
                )
                lines.extend(
                    [
                        "",
                        f"### 📖 深度研学讲义（预计精读 {sd.estimated_study_minutes} 分钟 · {grounding_note}）",
                        "",
                    ]
                )
                if sd.problem_context:
                    lines.extend(["#### 背景与卡点", "", sd.problem_context, ""])
                if sd.deep_modules:
                    lines.append("#### 正文精讲")
                    lines.append("")
                    for idx, mod in enumerate(sd.deep_modules, start=1):
                        ts_tag = f" `{mod.timestamp}`" if mod.timestamp else ""
                        lines.append(f"##### {idx}. {mod.heading}{ts_tag}")
                        lines.append("")
                        lines.append(mod.core_argument)
                        lines.append("")
                        for det in mod.technical_details:
                            lines.append(f"- {det}")
                        if mod.evidence_or_numbers:
                            lines.append(f"- **实证与数据**：{mod.evidence_or_numbers}")
                        lines.append("")
                if sd.tradeoff_matrix:
                    lines.extend(
                        [
                            "#### 关键方案取舍",
                            "",
                            "| 议题 | 方案 A | 方案 B | 工程结论 |",
                            "| --- | --- | --- | --- |",
                        ]
                    )
                    for cmp in sd.tradeoff_matrix:
                        cells = [
                            c.replace("|", "\\|").replace("\n", " ")
                            for c in (cmp.topic, cmp.approach_a, cmp.approach_b, cmp.tradeoff_verdict)
                        ]
                        lines.append(f"| {cells[0]} | {cells[1]} | {cells[2]} | {cells[3]} |")
                    lines.append("")
                if sd.pitfalls_and_antipatterns:
                    lines.append("#### 常见坑与反例")
                    for pit in sd.pitfalls_and_antipatterns:
                        lines.append(f"- {pit}")
                    lines.append("")
                if sd.engineering_playbook:
                    lines.append("#### 项目实操建议")
                    for step in sd.engineering_playbook:
                        lines.append(f"- [ ] {step}")
                    lines.append("")
                if sd.mastery_checks:
                    lines.append("#### 自测题与参考思路")
                    for q_idx, mc in enumerate(sd.mastery_checks, start=1):
                        lines.append(f"- **Q{q_idx}：{mc.question}**")
                        lines.append(f"  - *思路*：{mc.answer_key}")
                    lines.append("")
                if sd.glossary:
                    lines.append("#### 名词速查")
                    for g in sd.glossary:
                        lines.append(f"- {g}")
                    lines.append("")
                if sd.community_reactions:
                    lines.append("#### 社区同行评议摘录（Hacker News）")
                    for react in sd.community_reactions:
                        lines.append(f"- {react}")
                    lines.append("")

            if cs and (cs.references or cs.hn_top_comments or cs.x_top_posts):
                lines.append("### 📚 引证来源与社区讨论（References）")
                for ref in cs.references:
                    badge = {
                        "paper": "论文",
                        "github": "开源",
                        "hn_discussion": "HN讨论",
                        "x_discussion": "X讨论",
                    }.get(ref.kind, "引用")
                    lines.append(f"- `[{badge}]` [{ref.title}]({ref.url}) — {ref.metric_label}")
                if not (entry.study_dossier and entry.study_dossier.community_reactions):
                    for cmt in cs.hn_top_comments[:3]:
                        lines.append(f"- *HN 评议*：{cmt}")
                    for xp in cs.x_top_posts[:3]:
                        lines.append(f"- *X 讨论*：{xp}")
                lines.append("")

            if entry.chapters:
                lines.append("")
                lines.append("### 关键章节")
                for ch in entry.chapters:
                    lines.append(f"- `{ch.timestamp}` {ch.title}")
            r = entry.rubric
            lines.extend(
                [
                    "",
                    f"<sub>六维评分：研发养分 {r.rd_nourishment:.1f} · 前沿深度 {r.frontier_depth:.1f} · 第一性原理 {r.first_principles:.1f} · 长期保鲜 {r.longevity:.1f} · 信息密度 {r.signal_density:.1f} · 引证讨论 {r.community_citation:.1f} | 适合：{entry.target_audience}</sub>",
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
        "每一期包含 6 篇精选：本日 AI 全球一手要闻 + 热议论文精读 + 2 篇大佬思想与创业方向 + 2 篇 Agent 与 Coding 工程优化实战。",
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
