from __future__ import annotations

import logging
import re
from typing import Any

from ai_signal.config import RuntimeConfig
from ai_signal.curation.llm_client import UnifiedLLMClient
from ai_signal.models import CuratedEntry, DailyDigest, PodcastSegment

logger = logging.getLogger(__name__)

# Entries matching ultra-low-level GPU/hardware kernel internals are skipped in the mainstream morning podcast
PODCAST_SKIP_PATTERNS = re.compile(
    r"(?i)(gpu\s*mode|cuda\s*(graph|kernel)|megakernel|triton\s*kernel|\bptx\b|warp\s*special|gpu\s*内核|推理编译器|多态负载|持久化内核)"
)

PODCAST_WRITER_SYSTEM_PROMPT = """你是中文头部晨间商业科技播客《AI早高峰》的主编兼撰稿人，全面对标《声动早咖啡》的编排结构、信息密度与表达质感。

你的听众画像：通勤或吃早饭时的职场人、产品人、创业者与技术从业者。他们讨厌油腻段子和公关通稿，最喜欢听「克制平实、有理有据、每 10 秒都有新信息增量」的高质量商业科技轻解读。

必须严格遵守以下 7 条铁律：

1. **绝对忠于本次提供的当日素材，零编造、零串稿**：
   - 文中出现的每一家公司、每一个人名、每一个数字、每一个事件和信源，必须 100% 源自本次 User Prompt 给出的素材。严禁凭记忆补充或混入其他公司、其他日期的案例！

2. **用「反常识事实 + 因果逻辑 + 一手信源」抓人，彻底戒掉油腻抖机灵**：
   - 严禁靠生硬比喻、网络热梗和廉价吐槽水字数！严禁出现：「想象一下」「滑跪」「肌肉记忆」「擦屁股」「你品品」「翻抽屉」「画大饼」「比翻书还快」「老王」「房东练瑜伽」「妥妥的」「简直炸裂」。
   - 真正让听众听不困的秘诀，是像《声动早咖啡》一样层层推进因果逻辑（多用「不过」「但是」「背后的原因是」「相比之下」「根据某某报道/访谈」「数据显示」），把一件反常识的事讲出前因后果、历史背景、商业账本与隐藏细节。

3. **清晰听觉路标，让听众毫不费力跟完 11 分钟**：
   - 每条快讯开头必须用一句 **6–12 字的极简标题句**定锚（例如：「某公司发布新芯片。」「某平台调整隐私条款。」），再紧接信源与核心事实；
   - 下半场「轻解读」必须有清晰递进路标（「原因之一 / 第一点」「原因之二 / 第二点」「原因之三 / 第三点」「不过，也有一个明显的挑战/例外」），绝不东一榔头西一棒槌。

4. **彻底零广告味，必须包含客观反面/局限视角**：
   - 严禁替任何公司念 PR 战报或空洞吹捧（「令人瞩目的里程碑」「又一个靠谱选择」「彻底改变行业」）。
   - 讲任何公司或产品进展时，自然点出它的代价、限制、外界质疑或竞争对手的反面情况，保持独立媒体人的克制与公信力。

5. **通俗易懂，严禁底层硬件黑话与生硬 AI 翻译腔**：
   - 严禁出现生硬翻译词与底层小众术语（「硬墙」「多态负载」「热渲染循环堆分配」「RISC-V」「PDL」「CUDA Graph」「Megakernel」「Treesitter」「原核生物」「1PL-IRT」），涉及专业机制一律用大白话讲清它干嘛用、带来什么结果。

6. **专为耳朵写稿（零感叹号、零网址、自然口语数字）**：
   - 全文严禁使用任何 `！` 或 `!`（统一用 `，` `。` `？`），防止语音合成变喊麦配音腔；
   - 不念任何 URL、arXiv 编号、Markdown 符号或破折号 `——`；英文产品与人名保持自然拼写，数字和金额写成顺口中文口语（如「百分之六十八」「三千个」）。

7. **每段严格控制在 155–205 个汉字**：
   - 保持每段 4–6 个错落自然的口语句子（平均句长约 30–40 字），既保证高信息密度，又让语音模型吐字清晰稳定、不飘速。

你必须输出合法 JSON，不要输出任何额外解释文字。JSON 字符串内部禁止使用英文双引号 `"`（需要强调时用「」或不加引号），务必完整闭合 JSON。"""

BANNED_CLICHES = [
    "接下来我们来看",
    "接下来我们聊聊",
    "下面我们来看",
    "先花半分钟",
    "先花三十秒",
    "值得一提的是，",
    "值得一提的是",
    "值得注意的是，",
    "值得注意的是",
    "不得不说，",
    "不得不说",
    "毋庸置疑，",
    "毋庸置疑",
    "总而言之，",
    "总而言之",
    "总体来看，",
    "总体来看",
    "滑跪速度比谁都快",
    "肌肉记忆",
    "你品品，",
    "你品品",
    "擦屁股",
    "比翻书还快",
    "欢迎在评论区聊聊。",
    "欢迎在评论区留言。",
]

WEIRD_CALQUE_REPLACEMENTS = {
    "硬墙": "硬约束",
    "多态负载": "多种不同任务",
    "热渲染循环堆分配": "界面卡顿的内存开销",
    "原核生物": "简单单细胞生物",
    "1PL-IRT": "统计评分模型",
    "Treesitter": "代码语法分析工具",
    "The Verge AI": "The Verge",
    "TechCrunch AI": "TechCrunch",
    "NVIDIA": "英伟达",
    "Nvidia": "英伟达",
    "六十大高管": "六十人高管",
}


def scrub_spoken_text(text: str) -> str:
    """Deterministic spoken-word sanitizer: kill '!', URLs, markdown artifacts, weird calques, and clichés."""
    s = str(text or "").strip()
    s = re.sub(r"https?://\S+", "Shownotes 里的链接", s)
    s = re.sub(r"[`*_#>]", "", s)
    s = s.replace("blog.vinividivici.top", "网站和 Shownotes ")
    s = s.replace("！", "。").replace("!", "。")
    s = re.sub(r"\s*——\s*", "，", s)
    s = re.sub(r"\s*—\s*", "，", s)
    s = re.sub(r"\s*\n+\s*", " ", s)
    s = re.sub(r"\$(\d[\d,\.]*)", r"\1 美元", s)
    for bad, good in WEIRD_CALQUE_REPLACEMENTS.items():
        s = s.replace(bad, good)
    for phrase in BANNED_CLICHES:
        s = s.replace(phrase, "")
    s = re.sub(r"([，。、]){2,}", r"\1", s)
    s = re.sub(r"^[，、。\s]+", "", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip()


def is_too_niche_for_podcast(entry: CuratedEntry) -> bool:
    """Exclude ultra-low-level GPU kernel / CUDA / compiler hardware talks from the mainstream morning show."""
    haystack = " ".join(
        [
            entry.zh_title,
            entry.original_title,
            entry.source_name,
            entry.one_line_thesis,
            " ".join(entry.tags or []),
        ]
    )
    return bool(PODCAST_SKIP_PATTERNS.search(haystack))


def _format_entry_full_material(entry: CuratedEntry, max_chars: int = 3800) -> str:
    """Provide rich, faithful, multi-module source material so the LLM writes Casio-level dense analysis without inventing facts."""
    lines = [
        f"标题：{entry.zh_title}",
        f"原题：{entry.original_title}",
        f"一手信源：{entry.source_name} | 栏目：{entry.track_label} | 发布日期：{entry.published_at.strftime('%Y-%m-%d')}",
    ]
    if entry.community_signals and entry.community_signals.proof_summary:
        lines.append(f"社区讨论与引证：{entry.community_signals.proof_summary}")
    lines.append(f"核心论点：{entry.one_line_thesis}")
    if entry.key_insights:
        lines.append("核心洞察：")
        for ins in entry.key_insights[:5]:
            lines.append(f"- {ins}")
    if entry.notable_quote:
        lines.append(f"嘉宾原话：{entry.notable_quote}")
    if entry.study_dossier:
        sd = entry.study_dossier
        if sd.problem_context:
            lines.append(f"前情背景：{sd.problem_context[:650]}")
        for idx, m in enumerate(sd.deep_modules[:5], start=1):
            dets = "；".join(m.technical_details[:3])
            ev = f"【关键数据与原话：{m.evidence_or_numbers}】" if m.evidence_or_numbers else ""
            lines.append(f"深度模块{idx}[{m.heading}]：{m.core_argument} {dets} {ev}")
        if sd.tradeoff_matrix:
            for tm in sd.tradeoff_matrix[:2]:
                lines.append(
                    f"取舍对比[{tm.topic}]：{tm.approach_a} vs {tm.approach_b} -> {tm.tradeoff_verdict}"
                )
        if sd.pitfalls_and_antipatterns:
            lines.append("局限、隐患与反面视角：" + "；".join(sd.pitfalls_and_antipatterns[:4]))
        if sd.community_reactions:
            lines.append("社区真实反馈：" + "；".join(sd.community_reactions[:3]))
    return "\n".join(lines)[:max_chars]


def _format_news_pool(news_entry: CuratedEntry | None, secondary_entries: list[CuratedEntry]) -> str:
    """Build a rich candidate pool for the 4 upper-half 350-word news briefs."""
    lines: list[str] = []
    if news_entry and news_entry.news_items:
        lines.append("【今日一手新闻动态】")
        for i, ni in enumerate(news_entry.news_items[:8], start=1):
            src = ni.source_name or ni.heat_label or "一手报道"
            heat = f"（热度：{ni.heat_label}）" if ni.heat_label else ""
            lines.append(f"N{i}. {ni.headline} | 信源：{src}{heat}\n    详情：{ni.summary}")
    if secondary_entries:
        lines.append("\n【今日精选深度动态（可作为第 3 或第 4 条高信息量产业/工程快讯）】")
        for j, e in enumerate(secondary_entries[:3], start=1):
            brief = _format_entry_full_material(e, max_chars=900)
            lines.append(f"E{j}. {brief}")
    return "\n".join(lines)


def _extract_segments(raw: dict[str, Any], key: str = "segments") -> list[str]:
    vals = raw.get(key)
    if not isinstance(vals, list):
        return []
    out: list[str] = []
    for v in vals:
        if isinstance(v, dict):
            txt = scrub_spoken_text(str(v.get("text") or ""))
        else:
            txt = scrub_spoken_text(str(v))
        if len(txt) >= 30:
            out.append(txt)
    return out


def _pick_deep_dive_and_news(
    digest: DailyDigest,
) -> tuple[CuratedEntry | None, CuratedEntry | None, list[CuratedEntry]]:
    """Select 1 single broad-appeal protagonist for the 8-segment Deep Dive (like 声动早咖啡's Casio episode),
    plus daily_news & remaining strong entries for the 4 rich upper-half briefs."""
    news_entry: CuratedEntry | None = None
    candidates: list[CuratedEntry] = []

    for e in digest.entries:
        if e.track == "daily_news":
            news_entry = e
            continue
        if is_too_niche_for_podcast(e):
            logger.info("Podcast filter: skipping ultra-niche hardware/kernel entry: %s", e.zh_title)
            continue
        candidates.append(e)

    if not candidates:
        return news_entry, None, []

    def _protagonist_rank(e: CuratedEntry) -> float:
        score = float(e.composite_score)
        # Prefer broad-appeal founder/company/business talks (like 声动早咖啡) when dossier depth is solid
        if e.track == "thought_founder":
            score += 0.9
        elif e.track == "agent_coding":
            score += 0.35
        if e.study_dossier and len(e.study_dossier.deep_modules) >= 3:
            score += 0.5
        # Slight boost for broadly recognizable figures/companies that immediately hook mainstream listeners
        broad_re = re.compile(
            r"(?i)(nvidia|黄仁勋|jensen|anthropic|dario|openai|sam altman|google|deepmind|meta|cursor|claude|greptile|lauren tan|poteto|karpathy)"
        )
        if broad_re.search(f"{e.zh_title} {e.original_title}"):
            score += 0.6
        return score

    candidates.sort(key=_protagonist_rank, reverse=True)
    protagonist = candidates[0]
    secondary = candidates[1:]
    logger.info(
        "Podcast Deep-Dive protagonist selected: [%s] %s (source=%s)",
        protagonist.track,
        protagonist.zh_title,
        protagonist.source_name,
    )
    return news_entry, protagonist, secondary


def generate_podcast_script(
    digest: DailyDigest,
    config: RuntimeConfig,
    llm: UnifiedLLMClient,
) -> tuple[str, str, list[PodcastSegment]]:
    """Generate a true《声动早咖啡》-architecture morning podcast (~3,300-3,650 chars, ~10.5-12 min):
      Part 1 [104 BPM Bed]: Morning Greeting + 2 Upper-Half Questions + 1 Lower-Half Deep-Dive Hook (2 segs, ~340 chars)
      Part 2 [104 BPM Bed]: Upper Half — 4 Dense News/Industry Briefs (8 segs = 4x2, ~340-380 chars/item, ~1,440 chars)
      Part 3 [Bridge->Dry]: Lower Half — 1 Single-Protagonist Casio-Style Deep Dive (8 segs, ~1,560 chars)
      Part 4 [Outro Bed]:   Everyday Listener Question + Warm Closing (1 seg, ~135 chars)
    """
    show_title = config.profile.podcast.title.split("·")[0].strip()
    date_spoken = digest.date
    m_date = re.match(r"(\d{4})-(\d{2})-(\d{2})", digest.date)
    if m_date:
        date_spoken = f"{int(m_date.group(2))}月{int(m_date.group(3))}号"

    news_entry, protagonist, secondary = _pick_deep_dive_and_news(digest)
    news_pool = _format_news_pool(news_entry, secondary)

    # ------------------------------------------------------------------
    # Step 1: Upper Half — 4 High-Density News Briefs (2 LLM calls x 2 items so each item hits ~350 chars!)
    # ------------------------------------------------------------------
    logger.info("Podcast Script [1/5]: Upper Half News Briefs 1–2 (声动早咖啡 dense 350-char format)...")
    p_news_a = (
        "模仿《声动早咖啡》上半场的商业科技动态板块，从下面素材中选出 **最重磅、最贴近大众和从业者的 2 条动态**（优先选不同的公司/主题，避免和稍后主解读主角撞车"
        + (f"——主解读将专门深聊「{protagonist.zh_title}」，快讯尽量选其他重磅动态" if protagonist else "")
        + "）。\n"
        "每条动态必须写成 **2 个连续语音段**（每段严格 165–195 字，合起来每条 **340–380 字**，信息饱满不注水）：\n"
        "- 第 1 段：以 **6–12 字极简标题句**开头定锚，紧接着自然交代**一手信源**（如根据某媒体报道/某社区热议）、核心事实与关键数字；\n"
        "- 第 2 段：顺着往下深挖**前情背景、为什么会发生（多方利益或技术原因）以及带来的行业/用户影响**，用因果逻辑推进，严禁拿空洞段子或比喻水字数！\n"
        "同时返回每条动态的 1 句简短摘要（供开场预告使用）。\n"
        "严禁编造素材以外的任何数字、公司或事件！严禁感叹号！\n\n"
        f"素材：\n{news_pool[:4200]}\n\n"
        '返回严格 JSON：{"item1_topic": "8-14字主题名", "item1_segments": ["段1", "段2"], "item2_topic": "8-14字主题名", "item2_segments": ["段1", "段2"]}'
    )
    res_na = llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_news_a, temperature=0.3)
    n1_topic = scrub_spoken_text(str(res_na.get("item1_topic") or "热点动态一"))
    n2_topic = scrub_spoken_text(str(res_na.get("item2_topic") or "热点动态二"))
    n1_segs = _extract_segments(res_na, "item1_segments")[:2]
    n2_segs = _extract_segments(res_na, "item2_segments")[:2]

    logger.info("Podcast Script [2/5]: Upper Half News Briefs 3–4...")
    p_news_b = (
        f"继续写《声动早咖啡》上半场的 **第 3 条和第 4 条**动态（绝对不要重复前面已写过的「{n1_topic}」和「{n2_topic}」"
        + (f"，也不要和下半场主解读「{protagonist.zh_title}」重复" if protagonist else "")
        + "）。\n"
        "同样每条动态写成 **2 个连续语音段**（每段严格 165–195 字，每条合起来 **340–380 字**）：\n"
        "- 第 1 段：以 **6–12 字极简标题句**开头定锚，交代一手信源、核心事件与具体数字；\n"
        "- 第 2 段：补齐背景、背后原因与行业对比/影响，严禁油腻段子水字数！\n"
        "- **特别要求**：第 4 条的第 2 段最后一句，必须用《声动早咖啡》式自然过渡收尾：「以上就是今天为你梳理的几条 AI 圈动态，下面和我一起走进今天的轻解读时间。」\n"
        "严禁编造素材以外的任何数字、公司或事件！严禁感叹号！\n\n"
        f"素材：\n{news_pool[:4200]}\n\n"
        '返回严格 JSON：{"item3_topic": "8-14字主题名", "item3_segments": ["段1", "段2"], "item4_topic": "8-14字主题名", "item4_segments": ["段1", "段2"]}'
    )
    res_nb = llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_news_b, temperature=0.3)
    n3_topic = scrub_spoken_text(str(res_nb.get("item3_topic") or "热点动态三"))
    n4_topic = scrub_spoken_text(str(res_nb.get("item4_topic") or "热点动态四"))
    n3_segs = _extract_segments(res_nb, "item3_segments")[:2]
    n4_segs = _extract_segments(res_nb, "item4_segments")[:2]

    # ------------------------------------------------------------------
    # Step 2: Lower Half — Single-Protagonist Casio-Style Deep Dive (2 LLM calls x 4 segs = 8 segs, ~1,550 chars!)
    # ------------------------------------------------------------------
    deep_segs: list[str] = []
    deep_title = protagonist.zh_title[:20] if protagonist else "今日深度轻解读"
    deep_hook_fact = ""
    if protagonist:
        full_mat = _format_entry_full_material(protagonist, max_chars=4200)
        logger.info("Podcast Script [3/5]: Lower Half Deep Dive Part A (Context + Pillar 1)...")
        p_da = (
            "现在进入下半场【今日轻解读】（全面学习《声动早咖啡》单主角剥洋葱写法：克制平实、数据扎实、因果严密、听完真涨见识）。\n"
            "请围绕下面这**唯一一个主角与话题**，先写轻解读的**前半部分（共 4 段，每段严格 175–205 字）**：\n"
            "- 第 1 段（欢迎切入 + 历史前情与反差）：自然说「欢迎来到今天的轻解读」，交代主角/公司的来龙去脉与核心背景，列出素材里最抓人的反差数字或关键事件；\n"
            "- 第 2 段（界定核心问题）：顺着前情往下挖，排除表面误解或交代为什么这件事在当下特别反常，引出核心设问（「那它究竟是怎么做到的？背后有哪些关键变化？」）；\n"
            "- 第 3 段（清晰路标「第一」/「原因之一」）：展开第一个核心维度，讲透具体做法、真实数字、人物原话与信源背景；\n"
            "- 第 4 段（深化第一层机制）：补充这一维度里的具体案例或与行业常规做法的对比，让普通听众听出「原来如此」的恍然感（注意：不要提前写负面缺陷或继任危机，留到第 8 段集中展开）。\n"
            "铁律：100% 忠于下方素材，严禁编造数字或挪用其他公司案例！严禁感叹号和油腻网文词！\n\n"
            f"今日轻解读唯一素材：\n{full_mat}\n\n"
            '返回严格 JSON：{"chapter_title": "10–18字干净有吸引力的轻解读标题", "hook_question": "一句话反差悬念问题（给开场预告用）", "segments": ["段1", "段2", "段3", "段4"]}'
        )
        res_da = llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_da, temperature=0.3)
        deep_title = scrub_spoken_text(str(res_da.get("chapter_title") or deep_title))
        deep_hook_fact = scrub_spoken_text(str(res_da.get("hook_question") or ""))
        part_a = _extract_segments(res_da)[:4]

        logger.info("Podcast Script [4/5]: Lower Half Deep Dive Part B (Pillar 2 + Pillar 3 + Counter-Perspective)...")
        a_summary = "\n".join(f"- 已讲第{i}段：{t[:95]}..." for i, t in enumerate(part_a, 1))
        p_db = (
            f"紧接刚才轻解读《{deep_title}》的前 4 段，继续写**后半部分（共 4 段，每段严格 175–205 字）**，绝对不要重复前 4 段已说过的细节。\n"
            f"前 4 段已讲内容概览：\n{a_summary}\n\n"
            "请按《声动早咖啡》的剥洋葱递进节奏完成这 4 段：\n"
            "- 第 5 段（清晰路标「第二」/「原因之二」）：切入第二个核心机制或商业/工程打法，用素材里的具体事实、数字与人话解释为什么这招管用；\n"
            "- 第 6 段（深化第二层影响）：讲清这个做法如何改变了团队、用户或行业格局，带出素材中鲜活的真实细节；\n"
            "- 第 7 段（清晰路标「第三」/「更深一层」）：展开第三个别人容易忽略的维度或长期策略（如生态协同、成本取舍、技术路线选择等）；\n"
            "- 第 8 段（必须补齐「不过，也有明显的挑战/反面例外」）：像《声动早咖啡》结尾客观指出中国市场例外一样，冷静点出这件事目前的局限、争议、风险或还没跨过去的坎，让整篇解读客观、立体、彻底零广告感！\n"
            "铁律：100% 忠于下方素材，严禁编造素材里不存在的数字和故事！严禁感叹号和油腻抖机灵！\n\n"
            f"今日轻解读唯一素材：\n{full_mat}\n\n"
            '返回严格 JSON：{"segments": ["段5", "段6", "段7", "段8"]}'
        )
        res_db = llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_db, temperature=0.3)
        part_b = _extract_segments(res_db)[:4]
        deep_segs = part_a + part_b

    # ------------------------------------------------------------------
    # Step 3: Opening Preview (2 segs, ~340 chars) & Closing Everyday Question (1 seg, ~135 chars) + Episode Meta
    # ------------------------------------------------------------------
    logger.info("Podcast Script [5/5]: Opening Preview, Closing Question & Episode Metadata...")
    recap = (
        f"上半场 4 条快讯主题：{n1_topic}；{n2_topic}；{n3_topic}；{n4_topic}\n"
        f"快讯1开头：{(n1_segs[0] if n1_segs else '')[:90]}\n"
        f"快讯2开头：{(n2_segs[0] if n2_segs else '')[:90]}\n"
        f"下半场轻解读标题：{deep_title}\n"
        f"轻解读悬念：{deep_hook_fact}\n"
        f"轻解读开头：{(deep_segs[0] if deep_segs else '')[:140]}"
    )
    p_wrap = (
        f"节目名：{show_title}，日期：{date_spoken}。\n"
        f"本期已经写好的完整主体如下：\n{recap}\n\n"
        "请严格按照《声动早咖啡》的风格，生成开场预告、结尾互动与单集元数据，输出严格 JSON：\n"
        "1. `episode_title`：给小宇宙和网站列表看的单集标题（22–36 字，像《声动早咖啡》一样克制、有信息量、带一个具体问句或反差事实，例如「……，为什么某某反而能做到……？」，绝不标题党、零感叹号）；\n"
        "2. `episode_summary`：2–3 句简洁精准的单集简介（75–125 字，交代今天轻解读的核心反差 + 顺带提及上半场会聊到哪几家公司/动态）；\n"
        "3. `intro_segments`：开场白拆成 **2 段**（每段严格 145–175 字，合起来约 320 字）：\n"
        "   - 第 1 段：亲切自然地问候「早上好，今天是{date_spoken}，这里是 {show_title}」，紧接着用 2 个干脆的具体问句预告上半场最抓人的两条动态（「今天节目的上半部分就会先来聊这些变化」）；\n"
        "   - 第 2 段：自然过渡到下半场的轻解读（用「而在节目的后半段，咱们会来聊聊……」），点出主角、抛出真实反差背景和那个让人好奇的核心疑问（「今天我们的轻解读就与此相关。在这之前，我们先来关注几条最新的 AI 商业与科技动态。」），绝不提前剧透答案；\n"
        "4. `outro_text`：片尾收束（严格 115–150 字！先针对今天轻解读的主题，抛 1–2 个贴近普通听众日常工作或使用 AI 习惯的轻松问题，再自然说明本期完整一手访谈、论文和深度文字讲义都已整理在 Shownotes 和网站里，最后温暖平稳告别：「好了，这就是今天的 AI早高峰，我们明天一早再见。」）。\n"
        "铁律：严禁感叹号，严禁念域名拼写，严禁鸡汤大道理，严禁编造素材里没有的事实！\n"
        '返回严格 JSON：{"episode_title": "...", "episode_summary": "...", "intro_segments": ["开场1", "开场2"], "outro_text": "..."}'
    )
    res_wrap = llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_wrap, temperature=0.3)

    ep_title = scrub_spoken_text(str(res_wrap.get("episode_title") or f"{date_spoken} {deep_title}"))[:60]
    ep_summary = scrub_spoken_text(str(res_wrap.get("episode_summary") or digest.editorial_overview))[:240]
    intro_segs = _extract_segments(res_wrap, "intro_segments")[:2]
    if not intro_segs:
        intro_segs = [f"早上好，今天是{date_spoken}，这里是 {show_title}。欢迎和我们一起轻松同步全球 AI 商业与技术进展。"]
    outro_text = scrub_spoken_text(
        str(
            res_wrap.get("outro_text")
            or "本期聊到的原始访谈、参考报道和完整中文精读讲义，都已经整理在 Shownotes 和网站里了。好了，这就是今天的 AI早高峰，我们明天一早再见。"
        )
    )

    # ------------------------------------------------------------------
    # Assemble Exact《声动早咖啡》Timeline:
    #   00:00  Opening & Preview (2 segs, 104 BPM Bed)
    #   ~01:10 Upper Half: 4 Dense News Briefs (8 segs, 104 BPM Bed + Marimba Tick per item)
    #   ~05:45 Lower Half: 1 Casio-Style Deep Dive (8 segs, Groove Bridge -> Crisp Dry Voice + subtle signpost ticks)
    #   ~10:55 Everyday Question & Warm Closing (1 seg, Sunny Outro Bed)
    # ------------------------------------------------------------------
    all_segments: list[PodcastSegment] = []

    for i, txt in enumerate(intro_segs, start=1):
        all_segments.append(
            PodcastSegment(
                segment_id=f"01_intro_{i}",
                chapter_title="早安开场与本期看点" if i == 1 else "",
                cue_before="intro" if i == 1 else "none",
                pause_after=0.18,
                bed=True,
                text=txt,
            )
        )

    news_blocks = [
        ("n1", n1_topic, n1_segs),
        ("n2", n2_topic, n2_segs),
        ("n3", n3_topic, n3_segs),
        ("n4", n4_topic, n4_segs),
    ]
    # Ensure the final upper-half news segment ends with the classic 声动早咖啡 handoff into Deep Dive
    active_news = [(tag, topic, list(segs)) for tag, topic, segs in news_blocks if segs]
    if active_news and deep_segs:
        last_txt = active_news[-1][2][-1]
        if "轻解读" not in last_txt:
            active_news[-1][2][-1] = (
                last_txt.rstrip("。") + "。以上就是今天为你梳理的几条 AI 圈动态，下面和我一起走进今天的轻解读时间。"
            )

    news_idx = 0
    for tag, topic, segs in active_news:
        news_idx += 1
        for j, txt in enumerate(segs, start=1):
            ch_title = ""
            if j == 1:
                ch_title = f"快讯 · {topic}" if news_idx > 1 else f"上半场速览 · {topic}"
            all_segments.append(
                PodcastSegment(
                    segment_id=f"02_news_{tag}_{j}",
                    chapter_title=ch_title,
                    cue_before="tick" if j == 1 else "none",
                    pause_after=0.16 if j == 1 else 0.22,
                    bed=True,
                    text=txt,
                )
            )

    for i, txt in enumerate(deep_segs, start=1):
        # Groove bridge opens the Deep Dive; subtle tick signposts at Pillar 1 (seg 3), Pillar 2 (seg 5), Pillar 3/Counter (seg 7)
        if i == 1:
            cue = "bridge"
        elif i in (3, 5, 7):
            cue = "tick"
        else:
            cue = "none"
        all_segments.append(
            PodcastSegment(
                segment_id=f"03_deep_{i}",
                chapter_title=f"深度轻解读 · {deep_title}" if i == 1 else "",
                cue_before=cue,
                pause_after=0.18 if i < len(deep_segs) else 0.22,
                bed=False,
                text=txt,
            )
        )

    all_segments.append(
        PodcastSegment(
            segment_id="04_outro",
            chapter_title="尾声互动与延伸阅读",
            cue_before="outro_under",
            pause_after=0.18,
            bed=False,
            text=outro_text,
        )
    )

    total_chars = sum(len(s.text) for s in all_segments)
    logger.info(
        "Podcast script complete (声动早咖啡 dense format): %d segments, %d chars (est %.1f min) | %s",
        len(all_segments),
        total_chars,
        total_chars / 310.0,
        ep_title,
    )
    return ep_title, ep_summary, all_segments
