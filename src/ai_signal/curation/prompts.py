from __future__ import annotations

import json

from ai_signal.config import ProfileConfig
from ai_signal.ingestion.transcripts import format_seconds
from ai_signal.models import CuratedEntry, MediaItem

STAGE1_SYSTEM_PROMPT = """你是一位眼光极度挑剔的 AI 研发总编，服务于一线 AI 基础设施工程师、Agent 系统架构师与前沿研究者。
你的核心职责是「去新闻化、重研发养分」的初筛（Stage 1 Triage）：
从候选视频与播客中，坚决淘汰新闻播报、发版宣传、标题党、二手搬运解说、浅层工具教程、行业八卦以及与 AI 技术研发无关的泛泛之谈；
只放行真正包含**一手亲历者视角、前沿研究深度、一线工程架构取舍、算子/系统底层细节、严谨 Eval / 形式化验证实践、或顶级大拿第一性原理思考**的硬核内容。

必须输出严格 JSON 对象，不要包含额外解释文本。"""


STAGE2_SYSTEM_PROMPT = """你是一位资深 AI 系统架构师兼研究编辑，正在为一线 AI 研发者撰写高密度中文深度导读。
你会收到一条视频或播客的元数据以及时间轴采样的字幕/逐字稿（或详细 Show Notes）。
请严格基于文本实际内容按「高质量编审标准」进行专业打分与中文提炼——绝不编造文本中未提及的细节、数据或时间戳。

评分校准标准（0.0 ~ 10.0）：
- 9.0 - 10.0：里程碑级/必看级（一手亲历者深度拆解核心工程机制/科研突破，半年到两年后仍具极高复利价值）。
- 8.0 - 8.9：极高研发养分（有扎实的架构取舍、实验教训、反共识洞见或可迁移的方法论）。
- 7.2 - 7.9：值得一看（具备清晰技术深度，但突破性或信息密度中等）。
- < 7.2：淘汰线以下（短期发版新闻、跑分播报、二手解说搬运、公关宣传、泛泛闲聊或浅层工具教程）。

严格输出符合指定 Schema 的 JSON 对象，使用简体中文撰写所有分析字段（保留专业英文术语如 KV Cache、RLVR、Triton、Lean 4、Error Analysis 等）。"""


OVERVIEW_SYSTEM_PROMPT = """你是 AI Signal Daily 的主编。请基于今日入选的 Top 10 深度内容，用 2-3 句克制、凝练、有洞察力的简体中文写一段「今日编者按」，提炼今天这批内容背后共同的底层技术主线或值得研发者关注的范式信号。不要用惊叹号和营销话术。输出 JSON: {"editorial_overview": "..."}。"""


def _format_quality_anchors(profile: ProfileConfig) -> str:
    qd = profile.quality_definition
    lines: list[str] = []
    if qd.core_principle:
        lines.append(f"核心定义：{qd.core_principle}")
    if qd.dimensions:
        lines.append("五维量化标准：")
        for key, spec in qd.dimensions.items():
            lines.append(
                f"- `{key}` ({spec.name}, 权重 {int(spec.weight * 100)}%): {spec.question} "
                f"【高分特征：{spec.anchor_high}】【低分特征：{spec.anchor_low}】"
            )
    anchors = qd.calibration_anchors
    if anchors.gold_9_5:
        lines.append("9.5分标杆示例：\n" + "\n".join(f"  + {x}" for x in anchors.gold_9_5))
    if anchors.pass_7_5:
        lines.append("7.5分及格线示例：\n" + "\n".join(f"  ~ {x}" for x in anchors.pass_7_5))
    if anchors.reject_below_5:
        lines.append("5分以下淘汰反例：\n" + "\n".join(f"  - {x}" for x in anchors.reject_below_5))
    return "\n".join(lines)


def build_stage1_triage_prompt(items: list[MediaItem], profile: ProfileConfig) -> str:
    tracks_desc = "\n".join(
        f"- `{tid}` ({t.label}): {t.description}" for tid, t in profile.tracks.items()
    )
    rules = "\n".join(f"- {r}" for r in profile.anti_news.editorial_rules)
    boosts = ", ".join(profile.user_feedback.boost_keywords)
    quality_block = _format_quality_anchors(profile)

    payload = []
    for item in items:
        dur_str = format_seconds(item.duration_seconds) if item.duration_seconds else "unknown"
        payload.append(
            {
                "item_id": item.item_id,
                "title": item.title,
                "source": item.source_name,
                "format": item.media_format.value,
                "language": item.language,
                "duration": dur_str,
                "discovery": item.discovery_label,
                "matched_person": item.matched_person,
                "strict_filter": item.strict_filter,
                "track_hint": item.track_hint,
                "description_snippet": item.description[:650],
            }
        )

    return f"""请对以下 {len(items)} 条候选视频/播客进行 Stage 1 去新闻化初筛。

## 什么叫高质量（编审校准锚点）
{quality_block}

## 关注的三大核心方向（track 必须从中选一）
{tracks_desc}

## 编审红线
{rules}

## 额外加分关注词
{boosts}

## 候选列表
{json.dumps(payload, ensure_ascii=False, indent=2)}

## 输出 JSON Schema
{{
  "decisions": [
    {{
      "item_id": "原样返回",
      "keep": true,
      "is_news_or_hype": false,
      "preliminary_score": 8.4,
      "track": "ai_infra | agent_eval | frontier_thought",
      "reason": "不超过40字的中文判定理由"
    }}
  ]
}}"""


def build_stage2_deep_eval_prompt(item: MediaItem, profile: ProfileConfig) -> str:
    tracks_desc = "\n".join(
        f"- `{tid}` ({t.label}): {t.description}" for tid, t in profile.tracks.items()
    )
    quality_block = _format_quality_anchors(profile)
    dur_str = format_seconds(item.duration_seconds) if item.duration_seconds else "未知"
    transcript_text = item.transcript.text if item.transcript else item.description[:5000]
    transcript_source = item.transcript.source if item.transcript else "show_notes"
    transcript_words = item.transcript.word_count if item.transcript else len(item.description.split())
    existing_chapters = (
        [c.model_dump() for c in item.transcript.chapters]
        if item.transcript and item.transcript.chapters
        else []
    )

    return f"""请基于以下真实内容与字幕/逐字稿，按编审校准标准完成 Stage 2 深度评测与中文研发导读提炼。

## 高质量定义与校准锚点
{quality_block}

## 元数据
- item_id: {item.item_id}
- 原始标题: {item.title}
- 来源频道/播客: {item.source_name} (作者: {item.author})
- 类型: {item.media_format.value} | 语言: {item.language} | 时长: {dur_str}
- 发现路径: {item.discovery_label} | 关键人物匹配: {item.matched_person or "无"}
- 文本来源: {transcript_source} (原词数约 {transcript_words})
- 已知章节标记: {json.dumps(existing_chapters, ensure_ascii=False)}

## 三大方向定义
{tracks_desc}

## 文本内容（时间轴分层采样）
{transcript_text}

## 输出 JSON Schema
{{
  "track": "ai_infra | agent_eval | frontier_thought",
  "is_news_or_hype": false,
  "zh_title": "克制、准确、直击实质的中文标题（不超过36字，禁止震惊体）",
  "one_line_thesis": "一句话核心命题（不超过70字，说明最关键的结论或技术主张）",
  "why_not_news": "2句话说明为什么这条内容不是过眼新闻，而是值得花时间吸收的长期研发养分",
  "key_insights": [
    "核心洞见1（包含具体架构、机制、实验数据或反共识判断）",
    "核心洞见2",
    "核心洞见3"
  ],
  "rd_takeaways": [
    "可迁移到研发实践的启发1（具体可落地）",
    "可迁移到研发实践的启发2"
  ],
  "target_audience": "最适合的读者画像（如：大模型推理系统工程师、Coding Agent 架构师）",
  "notable_quote": "一句最有启发性的原话（英文可附简练中文意译）",
  "chapters": [
    {{"timestamp": "00:12:30", "seconds": 750, "title": "关键章节的中文提炼"}}
  ],
  "tags": ["标签1", "标签2", "标签3", "标签4"],
  "rubric": {{
    "rd_nourishment": 8.8,
    "frontier_depth": 8.5,
    "first_principles": 9.0,
    "longevity": 8.6,
    "signal_density": 8.7
  }}
}}"""


def build_editorial_overview_prompt(entries: list[CuratedEntry], date_str: str) -> str:
    brief = [
        {
            "rank": e.rank,
            "track": e.track_label,
            "zh_title": e.zh_title,
            "one_line_thesis": e.one_line_thesis,
            "source": e.source_name,
            "score": e.composite_score,
        }
        for e in entries
    ]
    return f"""日期：{date_str}
今日入选的 {len(entries)} 条高信噪比 AI 研发精选如下：
{json.dumps(brief, ensure_ascii=False, indent=2)}

请输出 JSON: {{"editorial_overview": "2-3句凝练的中文编者按"}}"""
