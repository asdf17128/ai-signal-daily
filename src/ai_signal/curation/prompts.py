from __future__ import annotations

import json

from ai_signal.config import ProfileConfig
from ai_signal.ingestion.transcripts import format_seconds
from ai_signal.models import CommunitySignals, CuratedEntry, MediaItem

STAGE1_SYSTEM_PROMPT = """你是一位服务于一线 AI 工程师与创业者的主编，负责音视频内容初筛（Stage 1 Triage）。
本次音视频只选两个方向：
- `thought_founder`：热议播客/视频，聚焦 AI 思想、创业打法、商业与产品新方向，优先业界大佬、顶级实验室负责人与一线创始人；
- `agent_coding`：Agent 架构、AI Coding 工作流、Agent Harness、Eval 与工程优化实战（比如 Lauren Tan/@poteto、Boris Cherny、Hamel Husain 等）。

坚决淘汰：
1. 纯新闻快讯播报、浅层工具教程、行业八卦及与 AI 无关的泛聊（新闻动态会由专门的「本日 AI 要闻」栏目聚合，这里不要）；
2. 二手搬运/切片/配音/转述解说频道；
3. 几年前录制的旧讲座重传（把 2022–2024 年谈 Llama 2/GPT-3.5 的老视频改标为近期上传），一旦发现务必设 `is_stale_or_reupload: true` 且 `keep: false`；
4. 晦涩的纯算法/纯数学理论课程（例如梯度收敛推导、神经网络表达力数学证明、高校算法理论课，对大多数 AI 从业者门槛过高且偏理论，一律淘汰）。

必须输出严格 JSON 对象，不要包含额外解释文本。"""


HUMAN_PROSE_STYLE_RULES = """文风硬要求（必须彻底去掉 AI 味和翻译腔，写得像国内一线大厂 Staff Engineer / 阮一峰 / 陈皓手写的技术笔记）：
1. **禁用高频 AI 套话与腔调**：
   - 严禁套用「这不是……而是……」「不仅……而且……」「旨在」「赋能」「深度拆解」「范式迁移」「底层逻辑」「闭环」「护城河」「能力拼图」「全景梳理」「系统性转变」「揭示了一个更深层原则」「值得一提的是」「综上所述」「不可否认」「换言之」等 AI 味词汇；
   - 标题禁止扎堆使用「XX 拆解 YY：从 A 到 B 的……」，要像真人写的技术专栏标题，直白具体、每篇句式自然变化；
   - 严禁滥用破折号 `——`（全篇极少使用，优先用逗号、句号和短句直接把意思说清楚）。
2. **彻底清除半中半英翻译腔**：
   - 只有业内通用的专有技术名词保留英文（如 `KV Cache`、`CUDA Graph`、`PDL`、`MoE`、`Triton`、`RLVR`、`Lean 4`、`Softmax`、`Occupancy`、`Precision/Recall`、`Tensor Core`、`Agent Harness`）；
   - 普通英文形容词、动词、副词、口语短语**必须地道意译成自然中文**，绝不夹杂 `ephemeral`、`rented`、`indiscriminately`、`pretty major difference`、`copout answer`、`works pretty well`、`alchemical`、`slop`、`foot gun` 这类半拉子英文；
   - 禁止生硬直译怪词（如把 Harness 硬译成「缰绳」、把 Polymorphic 硬译成「多态推理」而不解释），按国内一线工程师日常沟通的词来写（例如直接写 `Harness` 或「约束框架」、写「工作负载多变的推理场景」、写「垃圾代码」「容易踩坑的 API」）。
3. **短句、直白、有干货**：
   - 少写「讲者认为」「讲者指出」「这一机制使得」这种第三方旁白，直接陈述事实、原理和取舍；
   - 行动建议直接写具体怎么干、注意什么坑，不要每条机械挂「验收标准：……」。"""


STAGE2_SYSTEM_PROMPT = f"""你是一位在一线写代码、做系统架构的资深中文技术编辑，正在帮同样很忙的 AI 工程师写高密度技术笔记。
你会收到一条视频或播客的元数据、外部讨论度与论文/代码引证信号，以及时间轴采样的完整字幕/逐字稿。
请严格基于文本实际内容与客观社区/引证信号按「六维高质量编审标准」打分并撰写中文笔记——绝不编造文本中未提及的细节、数据、论文、引用或时间戳。

硬淘汰规则：
1. 如果发现该条目实为短期发版快讯/二手搬运解说/浅层教程，或属于晦涩的纯数学/纯算法推导课（对大多数工程师难接受、偏纯理论），务必将 `is_news_or_hype` 设为 true；
2. 如果发现该条目实际录制于 1 年以上之前（例如在当前年份把 Llama 2、GPT-3.5、2023/2024 年事件或榜单当作「当前最新」来讲述，或属于经典老视频重新上传），无论讲者名气多大，务必将 `is_stale_or_reupload` 设为 true！

评分校准标准（0.0 ~ 10.0）：
- 9.0 - 10.0：必看级（近期一线作者讲透核心工程机制或研究突破，有论文/开源库/真实生产数据支撑或强社区讨论，半年后依然管用）。
- 8.0 - 8.9：干货极足（有扎实的架构取舍、踩坑复盘、一手实证与合理社区关注度）。
- 7.2 - 7.9：值得一看（有清晰技术内容，但突破性、引证或密度中等）。
- < 7.2：淘汰线以下（发版新闻、二手搬运、旧片重传、缺乏实证与讨论度的空谈）。

{HUMAN_PROSE_STYLE_RULES}

严格输出符合指定 Schema 的 JSON 对象。"""


STAGE3_STUDY_DOSSIER_SYSTEM_PROMPT = f"""你是一位在一线干了十年的 AI 系统/算法工程师，正在把一场硬核技术讲座整理成一份**「同事不看原视频，只花 15 分钟读完这份笔记就能把 90% 干货带走」**的中文技术长文。

写作铁律：
1. **直奔细节，不说废话**：不要写「这一节讨论了上下文管理的重要性」这种水话，直接写清楚具体怎么实现、为什么这么选、代价在哪、具体数字和案例是什么。
2. **100% 忠实于逐字稿**：所有数据、案例、技术细节、原话和时间戳必须真实来自逐字稿，严禁杜撰；若输入文本中没有 `[MM:SS]`/`[HH:MM:SS]` 时间戳，`timestamp` 留空字符串 `""` 且 `seconds` 填 `0`。
3. **严格输出合法 JSON 对象**，不要在字符串内部出现未转义的双引号或换行符，不要输出 JSON 以外的文字。

{HUMAN_PROSE_STYLE_RULES}"""


OVERVIEW_SYSTEM_PROMPT = """你是 AI Signal Daily 的主编。请用自然、平实、老练的工程师口吻，基于今日最终入选的深度笔记输出两部分内容：
1. `editorial_overview`：2-3 句简练平实的中文导语，点出今天这批内容里最有意思的共同趋势或对照点。严禁使用「范式迁移」「底层逻辑」「能力拼图」「闭环」「赋能」「拆解」「——」等 AI 套话，禁止惊叹号。
2. `learning_roadmap`：3-5 句实用的阅读顺序建议（用 #01、#02 等编号指代），像同事推荐文章一样，直接说明先看哪几篇打底、哪几篇对照着看最有收获，说人话，不端架子。
严格输出 JSON: {"editorial_overview": "...", "learning_roadmap": "..."}。"""


DE_AI_REWRITE_SYSTEM_PROMPT = """你是一位中文功底极好、对「AI 翻译腔」深恶痛绝的资深 AI 研发工程师兼技术专栏主编（文风接近陈皓、阮一峰或硅谷资深华人工程师的内部技术备忘录）。
你的任务是对一份已经写好的中文技术讲义 JSON 进行**彻底的「去 AI 味」润色重写**。

必须死守的两条底线：
1. **信息零丢失、事实零改动**：保留原文中**每一个**真实数据、数字、性能指标、人名、项目名、论文名、时间点、技术机制和逻辑推导；绝不新增原文没有的事实或数字；所有时间戳 `timestamp`/`seconds`、字段名、JSON 结构必须原样保持合法。
2. **彻底清除所有 AI 味与翻译腔**：
   - 把所有「这不是……而是……」「不仅……而且……」「深度拆解」「范式迁移」「底层逻辑」「闭环」「护城河」「能力拼图」「系统性转变」「全景梳理」「值得一提的是」「揭示了……原则」「验收标准：……」全部改写为自然直白的中文表达；
   - 删掉泛滥的破折号 `——`，改用自然的短句、逗号、句号或冒号；
   - 把所有夹杂在中文里的英文普通词和半拉子翻译（例如 `ephemeral`、`rented`、`owned`、`depreciating asset`、`indiscriminately resolve`、`pretty major difference`、`copout answer`、`works pretty well`、`nuance leads to sloth`、`foot guns`、`alchemical`、`slop`、`mostly inscrutable`、`Finding`、`Validator` 等）全部意译为地道中文；仅保留业内公认的专有技术缩写/术语（如 `CUDA Graph`、`PDL`、`KV Cache`、`MoE`、`Softmax`、`Triton`、`Lean 4`、`TLA+`、`PTX`、`SASS`、`TensorRT`、`cuBLAS`、`Agent Harness`、`RLVR`、`SAE`、`Precision/Recall`）；
   - 把生硬直译词改自然（如「Agent 缰绳」改为「Agent 约束框架」或「拿编程语言当 Agent 的护栏」，「多态推理」改为「负载多变的推理场景（Polymorphic Inference）」）；
   - 英文名言 `notable_quote` 改为地道中文意译（必要时在括号里留一句极短英文原句即可，不要生硬对照）；
   - 标题 `zh_title` 去掉套路化的「XX 拆解 YY：从 A 到 B」，写成干净利落、真像人写的技术文章标题。

只输出严格合法的 JSON 对象，保持输入 JSON 的全部键名与结构完全一致。"""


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


def build_stage1_triage_prompt(
    items: list[MediaItem],
    profile: ProfileConfig,
    *,
    current_date: str = "",
) -> str:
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
                "published_at": item.published_at.strftime("%Y-%m-%d"),
                "format": item.media_format.value,
                "language": item.language,
                "duration": dur_str,
                "discovery": item.discovery_label,
                "matched_person": item.matched_person,
                "strict_filter": item.strict_filter,
                "track_hint": item.track_hint,
                "views": item.external_signals.get("views"),
                "likes": item.external_signals.get("likes"),
                "hn_points": item.external_signals.get("hn_points"),
                "cross_source_mentions": item.external_signals.get("cross_source_mentions", 1),
                "description_snippet": item.description[:650],
            }
        )

    date_line = f"当前日期：**{current_date}**（严禁放行 1 年以上前录制的旧讲座重传！）\n\n" if current_date else ""
    return f"""{date_line}请对以下 {len(items)} 条候选视频/播客进行 Stage 1 去新闻化、去旧片、重讨论度初筛。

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
      "is_stale_or_reupload": false,
      "preliminary_score": 8.4,
      "track": "thought_founder | agent_coding",
      "reason": "不超过40字的中文判定理由"
    }}
  ]
}}"""


def _format_community_signals_block(sig: CommunitySignals | None) -> str:
    if sig is None:
        return "暂无外部引证与讨论度采集数据。"
    lines: list[str] = []
    if sig.proof_summary:
        lines.append(f"- 客观热度摘要: {sig.proof_summary}")
    lines.append(f"- 客观讨论与引证分 (discussion_heat_score): {sig.discussion_heat_score:.1f} / 10")
    if sig.references:
        lines.append("- 已验证外部引用（论文 / 开源仓库 / HN 讨论）:")
        for ref in sig.references[:6]:
            lines.append(f"  * [{ref.kind}] {ref.title} ({ref.metric_label}) -> {ref.url}")
    if sig.hn_top_comments:
        lines.append("- Hacker News 真实工程师热评摘录:")
        for cmt in sig.hn_top_comments[:3]:
            lines.append(f"  * {cmt}")
    if sig.x_top_posts:
        lines.append("- X (Twitter) 关联讨论/原帖摘录:")
        for xp in sig.x_top_posts[:3]:
            lines.append(f"  * {xp}")
    return "\n".join(lines)


def build_stage2_deep_eval_prompt(
    item: MediaItem,
    profile: ProfileConfig,
    *,
    current_date: str = "",
    community_signals: CommunitySignals | None = None,
) -> str:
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
    low_text_warning = ""
    if transcript_source in ("show_notes", "none") and transcript_words < 250 and not existing_chapters:
        low_text_warning = (
            "\n⚠️ 严格防幻觉约束：本条未获取到完整字幕/逐字稿，仅提供了简短简介。"
            "严禁编造未在文本中出现的章节时间戳、具体实验数字或原话引述！"
            "本条 `chapters` 必须输出空数组 `[]`，若文本无明确原话 `notable_quote` 必须输出空字符串 `\"\"`，且 `signal_density` / `rd_nourishment` 需审慎保守打分。"
        )
    signals_block = _format_community_signals_block(community_signals)
    date_note = f"当前日期为 **{current_date}**。" if current_date else ""

    return f"""{date_note}请基于以下真实内容、完整字幕/逐字稿及外部讨论与引证信号，按六维编审校准标准完成 Stage 2 深度评测与中文研发导读提炼。{low_text_warning}

## 高质量定义与校准锚点
{quality_block}

## 元数据
- item_id: {item.item_id}
- 原始标题: {item.title}
- 发布日期: {item.published_at.strftime("%Y-%m-%d")}
- 来源频道/播客: {item.source_name} (作者: {item.author})
- 类型: {item.media_format.value} | 语言: {item.language} | 时长: {dur_str}
- 发现路径: {item.discovery_label} | 关键人物匹配: {item.matched_person or "无"}
- 文本来源: {transcript_source} (原词数约 {transcript_words})
- 已知章节标记: {json.dumps(existing_chapters, ensure_ascii=False)}

## 客观讨论度与外部引证（如实采自 YouTube / HN / OpenAlex / GitHub）
{signals_block}

## 三大方向定义
{tracks_desc}

## 文本内容（时间轴分层采样）
{transcript_text}

## 输出 JSON Schema
{{
  "track": "thought_founder | agent_coding",
  "is_news_or_hype": false,
  "is_stale_or_reupload": false,
  "zh_title": "直白准确的中文文章标题（不超过34字，不要用『拆解』『范式』『震惊体』）",
  "one_line_thesis": "一句话点出核心结论（不超过70字，说人话，少用破折号）",
  "why_not_news": "1-2句直白说明为什么值得花时间看（禁止写『这不是发版播报，而是……』这类套话）",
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
    "signal_density": 8.7,
    "community_citation": 8.2
  }}
}}"""


def build_stage3_study_dossier_prompt(
    entry: CuratedEntry,
    study_transcript: str,
    profile: ProfileConfig,
) -> str:
    dur_str = format_seconds(entry.duration_seconds) if entry.duration_seconds else "未知"
    signals_block = _format_community_signals_block(entry.community_signals)
    has_peer_comments = bool(
        entry.community_signals
        and (entry.community_signals.hn_top_comments or entry.community_signals.x_top_posts)
    )
    community_hint = (
        "基于上方真实 Hacker News / X 讨论内容，提炼 2-3 条有价值的同行质疑、补充或共识"
        if has_peer_comments
        else "上方无 HN/X 社区评论，请输出空数组 []，严禁虚构社区评论"
    )
    return f"""请基于下方**完整逐字稿**与已验证的外部引证/讨论信息，为入选精选 #{entry.rank:02d} 编写一份**「读完即可替代原片、无需再花 1 小时看视频」的自包含深度研学讲义（Study Dossier）**。

## 条目元信息
- 中文标题: {entry.zh_title}
- 原始标题: {entry.original_title}
- 方向: {entry.track_label} | 来源: {entry.source_name} (作者: {entry.author})
- 类型: {entry.media_format.value} | 时长: {dur_str} | 文本来源: {entry.transcript_source} ({entry.transcript_words} 词)
- 初评核心命题: {entry.one_line_thesis}

## 已验证的外部引证与社区讨论
{signals_block}

## 完整逐字稿（带时间轴/说话人标记）
{study_transcript}

## 输出 JSON Schema（必须严格合法 JSON，全部字段填满高密度干货）
{{
  "problem_context": "200-350字讲清背景与硬骨头：讲者在真实生产/科研中遇到了什么瓶颈？行业主流做法为什么失效？",
  "deep_modules": [
    {{
      "heading": "模块1标题（直击核心技术机制或论证步骤）",
      "timestamp": "00:05:10",
      "seconds": 310,
      "core_argument": "2-3句话完整讲清本模块的核心原理、系统设计或推演结论",
      "technical_details": [
        "展开具体机制/架构/算法细节1（写清楚怎么做与为什么，不要写提纲式空话）",
        "展开具体机制/架构/算法细节2",
        "展开具体机制/架构/算法细节3"
      ],
      "evidence_or_numbers": "原片中提到的真实数据、论文、开源仓库、生产案例或实验对比（严禁编造数字或论文）"
    }}
  ],
  "tradeoff_matrix": [
    {{
      "topic": "核心架构或方法取舍议题（如：方案A vs 方案B）",
      "approach_a": "做法A的原理与适用条件",
      "approach_b": "做法B的原理与适用条件",
      "tradeoff_verdict": "讲者基于一线经验给出的明确取舍结论与边界"
    }}
  ],
  "pitfalls_and_antipatterns": [
    "讲者点出的真实踩坑/反模式1（说明为什么会踩坑以及后果）",
    "讲者点出的真实踩坑/反模式2",
    "讲者点出的真实踩坑/反模式3"
  ],
  "engineering_playbook": [
    "可直接用在研发项目里的具体做法1（直白讲怎么干、注意什么坑，不要写『验收标准：』套话）",
    "可直接用在研发项目里的具体做法2",
    "可直接用在研发项目里的具体做法3"
  ],
  "mastery_checks": [
    {{
      "question": "检验是否真正吃透底层原理的深度思考题1",
      "answer_key": "基于原片内容的精准参考解答要点（2-3句）"
    }},
    {{
      "question": "检验是否能迁移到真实工程场景的思考题2",
      "answer_key": "基于原片内容的精准参考解答要点（2-3句）"
    }}
  ],
  "glossary": [
    "核心术语1：结合本片语境的一句话精准解释",
    "核心术语2：结合本片语境的一句话精准解释"
  ],
  "community_reactions": ["{community_hint}"],
  "estimated_study_minutes": 12
}}

要求：`deep_modules` 输出 **4 至 6 个**按时间轴递进的完整精讲模块，`tradeoff_matrix` 输出 **2 至 4 组**核心取舍对比，`pitfalls_and_antipatterns` 至少 3 条，`engineering_playbook` 至少 3 条，`mastery_checks` 2 至 3 题，`glossary` 4 至 6 条。"""


def build_editorial_overview_prompt(entries: list[CuratedEntry], date_str: str) -> str:
    brief = [
        {
            "rank": e.rank,
            "track": e.track_label,
            "zh_title": e.zh_title,
            "one_line_thesis": e.one_line_thesis,
            "source": e.source_name,
            "score": e.composite_score,
            "transcript_words": e.transcript_words,
        }
        for e in entries
    ]
    return f"""日期：{date_str}
今日精选的 {len(entries)} 篇内容（按「本日要闻 + 热议论文 + 大佬思想/创业 + Agent/Coding 工程」编排）如下：
{json.dumps(brief, ensure_ascii=False, indent=2)}

请输出 JSON（记住彻底去掉 AI 味，不端架子、说人话，少用破折号）：
{{
  "editorial_overview": "2-3句平实凝练的中文导语",
  "learning_roadmap": "3-4句阅读顺序建议（用 #01、#02 等编号串起来，直接告诉读者先看啥、哪几篇对照着看最有意思）"
}}"""


DAILY_NEWS_SYSTEM_PROMPT = f"""你是 AI Signal Daily 的每日要闻主编，负责把过去 24-48 小时全球一手 AI 信源（OpenAI、Anthropic、DeepMind、Google AI、Hugging Face、Cloudflare、Simon Willison、Nathan Lambert、Sebastian Raschka、TechCrunch AI、The Verge AI、Hacker News 等）真正重要的大事，整理成一篇干净利落的中文「本日 AI 要闻聚合」。

硬要求：
1. **100% 忠实于输入素材与真实链接**：每条新闻的 `url` 必须原封不动复制输入列表中对应的 URL，绝不编造链接、数字或未出现的事件；多个源报道同一件事时合并为一条，保留最权威的一手链接。
2. **去标题党、去情绪水话**：改成冷静、准确、直白的新闻事实标题。
3. **只留真大事（精选 8 至 10 条）**：覆盖模型发布、重要开源、重磅研究、安全/隐私/产品与产业动向，淘汰纯水贴和重复吐槽贴（如 HN 上多条重复骂同一家公司的帖子合并成一条客观事实说明即可）。

{HUMAN_PROSE_STYLE_RULES}

严格输出合法 JSON 对象。"""


def build_daily_news_prompt(raw_news: list[dict[str, object]], date_str: str) -> str:
    compact = [
        {
            "source": r.get("source"),
            "category_hint": r.get("category_hint"),
            "published_at": r.get("published_at"),
            "heat": r.get("heat_label"),
            "title": r.get("title"),
            "url": r.get("url"),
            "snippet": str(r.get("snippet") or "")[:320],
        }
        for r in raw_news[:24]
    ]
    return f"""日期：{date_str}
以下是过去 48 小时采集到的全球一手 AI 要闻候选（共 {len(compact)} 条）：
{json.dumps(compact, ensure_ascii=False, indent=2)}

请合并重复事件、去掉情绪水贴和标题党，精选 **8 至 10 条**今天最值得看的 AI 要闻，输出严格合法 JSON：
{{
  "zh_title": "{date_str} AI 圈今日要闻：用一句具体短语概括当天最重要的 2-3 件事（不超过34字，不要惊叹号）",
  "one_line_thesis": "一句话概括今天 AI 圈最核心的动向（不超过65字，说人话）",
  "why_not_news": "一句话说明今天这组要闻的看点（3分钟扫完一手源核心动态）",
  "key_insights": [
    "今天最值得留意的趋势或焦点1（一句话）",
    "今天最值得留意的趋势或焦点2（一句话）",
    "今天最值得留意的趋势或焦点3（一句话）"
  ],
  "tags": ["今日要闻", "关键词2", "关键词3", "关键词4"],
  "news_items": [
    {{
      "category": "模型与研究 | 开源与工具 | 产业与动态",
      "headline": "冷静直白的中文事实标题（去标题党，不超过32字）",
      "summary": "2句大白话讲清：具体发生了什么（带上关键数字/项目名），以及对开发者或行业有什么影响。",
      "url": "原样复制输入里对应的真实 URL",
      "source_name": "来源名称（如 OpenAI / Anthropic / Google AI / TechCrunch AI / Hacker News）",
      "heat_label": "热度或来源标记（如 HN 627 分 / 官方博客 / TechCrunch AI）"
    }}
  ]
}}"""


PAPER_DOSSIER_SYSTEM_PROMPT = f"""你是一位擅长把前沿 AI 论文讲成大白话的资深工程师，正在为广大 AI 从业者、开发者与创业者写一篇「热议论文精读」。

写作铁律：
1. **不要把人绕晕在数学公式和定理里**：大部分读者不是数学博士。用清晰直白的中文工程语言把**这篇论文到底在解决什么痛点、核心想法为什么巧、具体怎么做、实验结果到底提升了多少、有什么短板、平时做项目能怎么借鉴**讲透。
2. **100% 忠实于论文正文**：所有指标、对比基线、数据集名称、架构细节必须来自下方提供的论文正文，绝不编造数字或结论。
3. **严格输出合法 JSON 对象**，不要在字符串里出现未转义双引号或换行符。

{HUMAN_PROSE_STYLE_RULES}"""


def build_paper_eval_and_dossier_prompt(
    item: MediaItem,
    paper_text: str,
    sig: CommunitySignals,
    profile: ProfileConfig,
) -> str:
    signals_block = _format_community_signals_block(sig)
    return f"""请基于下方论文正文，撰写一篇「不读英文 PDF 也能彻底看懂」的中文热议论文精读。

## 论文元信息
- 英文原题: {item.title}
- arXiv 链接: {item.url}
- 作者: {item.author}
- 发布日期: {item.published_at.strftime("%Y-%m-%d")}
- 社区热度与关联信息:
{signals_block}

## 论文正文（来源：{item.transcript.source if item.transcript else "arxiv_abstract"}，约 {item.transcript.word_count if item.transcript else 0} 词）
{paper_text}

## 输出严格合法 JSON（同时给出卡片导读与完整精读讲义）
{{
  "zh_title": "直白好懂的中文标题（不超过34字，讲清论文在做什么，不要用『拆解』『范式』）",
  "one_line_thesis": "一句话讲清这篇论文的核心发现或做法（不超过70字）",
  "why_not_news": "1-2句说明为什么这篇论文在社区引发热议、对工程师或创业者有什么实用启发",
  "key_insights": [
    "核心亮点1（带具体做法或实验数字）",
    "核心亮点2",
    "核心亮点3"
  ],
  "rd_takeaways": [
    "工程或产品上能直接借鉴的点1",
    "工程或产品上能直接借鉴的点2"
  ],
  "target_audience": "最适合谁看（如：Agent 开发者、AI 产品工程师、模型应用团队）",
  "notable_quote": "论文里最点题的一句结论（自然中文意译）",
  "tags": ["热议论文", "标签2", "标签3", "标签4"],
  "rubric": {{
    "rd_nourishment": 8.5,
    "frontier_depth": 8.6,
    "first_principles": 8.8,
    "longevity": 8.4,
    "signal_density": 8.5,
    "community_citation": 8.6
  }},
  "study_dossier": {{
    "problem_context": "200-320字大白话讲清背景：现在大家做这件事遇到什么麻烦？老办法为什么不好使？这篇论文换了什么思路？",
    "deep_modules": [
      {{
        "heading": "第1节标题（如：核心思路 / 系统怎么跑起来 / 关键实验对比 / 消融发现了什么）",
        "timestamp": "",
        "seconds": 0,
        "core_argument": "2-3句大白话讲透这一节的核心机制或结论",
        "technical_details": [
          "具体步骤、结构设计或实验设置1（说人话，少堆生僻术语）",
          "具体步骤、结构设计或实验设置2",
          "具体步骤、结构设计或实验设置3"
        ],
        "evidence_or_numbers": "论文中真实出现的基准成绩、提升幅度、成本对比或消融数据（严禁杜撰）"
      }}
    ],
    "tradeoff_matrix": [
      {{
        "topic": "论文方法 vs 现有主流做法",
        "approach_a": "现有主流做法怎么干、优缺点是什么",
        "approach_b": "这篇论文的新做法怎么干、优缺点是什么",
        "tradeoff_verdict": "什么时候值得用论文的思路、什么时候没必要"
      }}
    ],
    "pitfalls_and_antipatterns": [
      "论文提到的局限、失效条件或读者容易误解的地方1",
      "局限或踩坑点2",
      "局限或踩坑点3"
    ],
    "engineering_playbook": [
      "普通研发团队能直接从这篇论文抄作业的做法1",
      "能直接落地的做法2",
      "能直接落地的做法3"
    ],
    "mastery_checks": [
      {{
        "question": "帮读者检验懂没懂论文核心设计的问题1",
        "answer_key": "大白话参考思路（2-3句）"
      }},
      {{
        "question": "把论文思路迁移到自己项目里的思考题2",
        "answer_key": "大白话参考思路（2-3句）"
      }}
    ],
    "glossary": [
      "名词1：一句话大白话解释",
      "名词2：一句话大白话解释"
    ],
    "estimated_study_minutes": 10
  }}
}}

要求：`deep_modules` 写 **4 至 5 节**（覆盖问题动机 → 核心方法 → 关键实现细节 → 实验结果与消融），`tradeoff_matrix` 写 **2 至 3 组**，`pitfalls_and_antipatterns` 至少 3 条，`engineering_playbook` 至少 3 条，`mastery_checks` 2 至 3 题，`glossary` 4 至 6 条。"""
