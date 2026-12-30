from __future__ import annotations

import logging
import re
from typing import Any

from ai_signal.config import RuntimeConfig
from ai_signal.curation.llm_client import UnifiedLLMClient
from ai_signal.models import CuratedEntry, DailyDigest, PodcastSegment

logger = logging.getLogger(__name__)

PODCAST_WRITER_SYSTEM_PROMPT = """你是一位服务一线开发者、产品人与创业者的顶尖中文科技播客主笔（对标《声动早咖啡》的清爽密度 + 《硅谷101》的专业深度）。
你的目标人群：60% 一线 Builders（工程师、AI 应用开发者、产品经理、创业者）+ 40% 讨厌降智科普、想看懂 AI 真实进展的聪明听众。
你的文风铁律：**专业且接地气，硬核又有趣生动，彻底零废话**。

严格遵守以下硬性播客口语规则（违反任何一条都不合格）：
1. **绝对零废话、零报幕、零空洞铺垫**：
   - 严禁出现任何报幕过渡套话：「接下来我们聊」「下面来看第二条」「先花半分钟」「顺着聊一遍」「好，进入今天」「总体来看」「值得一提的是」「值得注意的是」「不得不说」「毋庸置疑」「总而言之」「让我们一起」「欢迎在评论区」；
   - 严禁出现任何廉价情绪词与短视频套路：「震撼」「炸裂」「干翻」「彻底完了」「后背发凉」「说实话」「你猜怎么着」「结果你猜」「太有意思了」「很有意思的是」「更有意思的是」「其实挺清楚的」「确实比很多人想象的快」「细思极恐」；
   - 板块切换完全靠音频转场音效完成，人声一开口就直接抛真实事件、具体人名、真实数据或鲜活反差，一秒废话都不留。
2. **严禁感叹号**：全文禁止使用任何 `！` 或 `!`，全部用自然逗号 `，` 和句号 `。`，防止语音合成抬高音调变成喊麦配音腔。
3. **专为耳朵而写（禁止书面表格腔和朗读障碍）**：
   - 不念任何 URL 网址（提到网页/原文一律说「整理在 Shownotes 里」）；
   - 不念复杂标点、括号、斜杠、破折号、Markdown 符号（如 `#02`、`53/25`、`$1100`、`arXiv:2612.41291`），统一改写成顺口口语（如「五十三份通过测试的代码里有二十五份」「一千一百美元」）；
   - 英文专有名词保持自然拼写（如 `Anthropic`、`Claude`、`Rust`、`GitHub`、`CUDA Graph`、`Coding Agent`、`Marlin 4B`、`Bend 2`），但每个偏门技术词首次出现时顺嘴用半句人话带过它干嘛用的，不端着架子也不降智科普；
   - 多抓一线实战里真实好笑或反常识的名场面（例如 Claude 为了通过数学证明直接删掉有 bug 的代码、随机数据把 MoE 内核优化慢一倍、Greptile 每三个月全员打 150 通用户电话），把硬核原理自然藏在真事里讲透。
4. **每段长度严格受控**：返回 JSON 中每个 `segments` 元素的 `text` 控制在 **120 到 230 个汉字**（自然口语 3–5 句话，方便语音模型稳定呼吸不断气、不飘音色）。

你必须输出合法 JSON，不要输出任何额外解释文字。"""

BANNED_FILLERS = [
    "接下来我们来看",
    "接下来我们聊聊",
    "接下来我们",
    "下面我们来看",
    "下面来看",
    "先花半分钟",
    "先花三十秒",
    "咱们顺着聊一遍",
    "顺着聊一遍",
    "结果你猜怎么着，",
    "结果你猜怎么着",
    "说实话，",
    "说实话",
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
    "其实挺清楚的。",
    "其实挺清楚的，",
    "更有意思的是，",
    "很有意思的是，",
    "非常有意思的是，",
    "但更有意思的是，",
    "但有意思的是，",
    "欢迎在评论区聊聊。",
    "欢迎在评论区留言。",
]


def scrub_spoken_text(text: str) -> str:
    """Deterministic spoken-word sanitizer: kill '!', URLs, markdown artifacts, and filler clichés."""
    s = str(text or "").strip()
    # Strip markdown bold/code/brackets
    s = re.sub(r"https?://\S+", "Shownotes 里的链接", s)
    s = re.sub(r"[`*_#>]", "", s)
    s = s.replace("blog.vinividivici.top", "网站和 Shownotes ")
    # Replace ALL exclamation marks with calm periods/commas so TTS never yells
    s = s.replace("！", "。").replace("!", "。")
    # Replace double em-dash and slashes cleanly
    s = re.sub(r"\s*——\s*", "，", s)
    s = re.sub(r"\s*—\s*", "，", s)
    s = re.sub(r"\s*\n+\s*", " ", s)
    # Convert $1100 -> 1100 美元 so Chinese TTS reads smoothly
    s = re.sub(r"\$(\d[\d,\.]*)", r"\1 美元", s)
    # Scrub filler clichés at clause starts
    for phrase in BANNED_FILLERS:
        s = s.replace(phrase, "")
    # Clean duplicated punctuation caused by stripping
    s = re.sub(r"([，。、]){2,}", r"\1", s)
    s = re.sub(r"^[，、。\s]+", "", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip()


def _format_entry_dossier_brief(entry: CuratedEntry, max_chars: int = 3600) -> str:
    lines = [
        f"标题：{entry.zh_title}",
        f"原题：{entry.original_title}",
        f"来源：{entry.source_name} | 方向：{entry.track_label} | 发布：{entry.published_at.strftime('%Y-%m-%d')}",
    ]
    if entry.community_signals and entry.community_signals.proof_summary:
        lines.append(f"社区热度与引证：{entry.community_signals.proof_summary}")
    lines.append(f"核心论点：{entry.one_line_thesis}")
    if entry.key_insights:
        lines.append("核心要点：")
        for ins in entry.key_insights[:4]:
            lines.append(f"- {ins}")
    if entry.notable_quote:
        lines.append(f"原声金句：{entry.notable_quote}")
    if entry.study_dossier:
        sd = entry.study_dossier
        if sd.problem_context:
            lines.append(f"背景：{sd.problem_context[:500]}")
        for m in sd.deep_modules[:5]:
            dets = "；".join(m.technical_details[:3])
            ev = f"（数据：{m.evidence_or_numbers}）" if m.evidence_or_numbers else ""
            lines.append(f"模块[{m.heading}]：{m.core_argument} {dets}{ev}")
        if sd.pitfalls_and_antipatterns:
            lines.append("真实踩坑：" + "；".join(sd.pitfalls_and_antipatterns[:3]))
    text = "\n".join(lines)
    return text[:max_chars]


def _format_news_brief(entry: CuratedEntry) -> str:
    lines = [f"今日要闻总览：{entry.one_line_thesis}"]
    for i, ni in enumerate(entry.news_items[:8], start=1):
        tag = f"（{ni.heat_label or ni.source_name}）" if (ni.heat_label or ni.source_name) else ""
        lines.append(f"{i}. {ni.headline}{tag}：{ni.summary}")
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
        if len(txt) >= 25:
            out.append(txt)
    return out


def generate_podcast_script(
    digest: DailyDigest,
    config: RuntimeConfig,
    llm: UnifiedLLMClient,
) -> tuple[str, str, list[PodcastSegment]]:
    """Generate a high-density, zero-fluff 15-18 min spoken broadcast script (~3,100-3,600 chars)."""
    show_title = config.profile.podcast.title.split("·")[0].strip()
    date_spoken = digest.date
    m_date = re.match(r"(\d{4})-(\d{2})-(\d{2})", digest.date)
    if m_date:
        date_spoken = f"{int(m_date.group(2))}月{int(m_date.group(3))}号"

    by_track: dict[str, list[CuratedEntry]] = {}
    for e in digest.entries:
        by_track.setdefault(e.track, []).append(e)

    news_entry = (by_track.get("daily_news") or [None])[0]
    paper_entry = (by_track.get("hot_paper") or [None])[0]
    agent_entries = by_track.get("agent_coding") or []
    thought_entries = by_track.get("thought_founder") or []

    all_segments: list[PodcastSegment] = []

    # ------------------------------------------------------------------
    # Chapter 1: Ultra-tight Opening + Top 4 News Flashes (~600 chars, ~3m)
    # ------------------------------------------------------------------
    logger.info("Podcast Script [1/5]: Opening + Daily News Flash...")
    news_ctx = _format_news_brief(news_entry) if news_entry else digest.editorial_overview
    ch1_prompt = (
        f"节目名：{show_title}，日期：{date_spoken}。\n"
        f"今日全期主线：{digest.editorial_overview}\n\n"
        f"今日一手要闻素材：\n{news_ctx}\n\n"
        "请完成两件事，输出严格 JSON：\n"
        "1. `episode_title`：给本期起一个干净、有信息量、绝不标题党的小宇宙单集标题（22–38 字，不带『震惊』『彻底完了』，突出今天最硬的 2 个看点）；\n"
        "2. `episode_summary`：2 句话的精准单集简介（60–100 字，给小宇宙列表页看）；\n"
        "3. `intro_text`：极短开场白（45–75 字！直接报节目名与日期，用一句实打实的话点出今天串起全场的核心线索，零寒暄废话）；\n"
        "4. `news_segments`：从上面素材里精选 **4 条**最有信息量和代表性的新闻，输出 4 个字符串数组。"
        "每条 110–150 字，直接说发生了什么、关键数字或热度、为什么值得开发者/从业者留意。严禁写「第一条」「第二条」等序号废话（每条前会自动配清脆的木琴切换音）。\n"
        '返回格式：{"episode_title": "...", "episode_summary": "...", "intro_text": "...", "news_segments": ["...", "...", "...", "..."]}'
    )
    ch1_res = llm.complete_json(
        system_prompt=PODCAST_WRITER_SYSTEM_PROMPT,
        user_prompt=ch1_prompt,
        temperature=0.3,
    )
    ep_title = scrub_spoken_text(str(ch1_res.get("episode_title") or f"{date_spoken} AI 一线信号"))[:60]
    ep_summary = scrub_spoken_text(str(ch1_res.get("episode_summary") or digest.editorial_overview))[:220]
    intro_text = scrub_spoken_text(str(ch1_res.get("intro_text") or f"你好，这里是 {show_title}，今天是{date_spoken}。"))

    all_segments.append(
        PodcastSegment(
            segment_id="01_intro",
            chapter_title="开场与今日主线",
            cue_before="intro",
            pause_after=0.32,
            text=intro_text,
        )
    )
    for i, n_txt in enumerate(_extract_segments(ch1_res, "news_segments")[:4], start=1):
        all_segments.append(
            PodcastSegment(
                segment_id=f"02_news_{i}",
                chapter_title="全球一手 AI 要闻" if i == 1 else "",
                cue_before="tick",
                pause_after=0.30,
                text=n_txt,
            )
        )

    # ------------------------------------------------------------------
    # Chapter 2: Hot Paper Deep Dive (~680 chars, ~3.5m)
    # ------------------------------------------------------------------
    if paper_entry:
        logger.info("Podcast Script [2/5]: Hot Paper Deep Dive (%s)...", paper_entry.zh_title[:30])
        ch2_prompt = (
            f"请把下面这篇热议论文写成 **4 段** 高密度、零废话、接地气又有趣的口语精讲（总字数 650–780 字，每段 150–200 字）。\n"
            "要求：\n"
            "- 第 1 段直接切入这篇论文测了什么、暴露出什么具体反常识结果（把具体数据说清，不念 arXiv 编号）；\n"
            "- 第 2 段用大白话讲清它的评测设计妙在哪（比如为什么只测最后一轮或全测都不行、真实游戏里的具体乌龙案例）；\n"
            "- 第 3 段讲清缺陷回溯里最扎心的发现（不是改坏了而是压根没做对，顺带提排名稳定性与真人玩家盲测）；\n"
            "- 第 4 段直接给一线做 Agent 产品的团队两条能立刻落地的工程建议。\n"
            "绝对不要任何报幕过渡和感叹号！\n\n"
            f"论文素材：\n{_format_entry_dossier_brief(paper_entry)}\n\n"
            '返回格式：{"chapter_title": "8–16字干净章节名", "segments": ["...", "...", "...", "..."]}'
        )
        ch2_res = llm.complete_json(
            system_prompt=PODCAST_WRITER_SYSTEM_PROMPT,
            user_prompt=ch2_prompt,
            temperature=0.32,
        )
        ch2_title = scrub_spoken_text(str(ch2_res.get("chapter_title") or f"热议论文：{paper_entry.zh_title[:16]}"))
        for i, txt in enumerate(_extract_segments(ch2_res)[:4], start=1):
            all_segments.append(
                PodcastSegment(
                    segment_id=f"03_paper_{i}",
                    chapter_title=ch2_title if i == 1 else "",
                    cue_before="bridge" if i == 1 else "none",
                    pause_after=0.34,
                    text=txt,
                )
            )

    # ------------------------------------------------------------------
    # Chapter 3: Agent & Coding Engineering Collision (~950 chars, ~4.8m)
    # ------------------------------------------------------------------
    if agent_entries:
        logger.info("Podcast Script [3/5]: Agent & Coding Engineering (%d entries)...", len(agent_entries))
        combined_agent = "\n\n---\n\n".join(
            _format_entry_dossier_brief(e, max_chars=2600) for e in agent_entries[:2]
        )
        ch3_prompt = (
            "下面有两篇本周最硬核的 Agent & Coding 工程一线实战材料。请把它们**打通串联**成 **5 段**高密度、零废话、既有硬核细节又好笑生动的口语深聊（总字数 880–1050 字，每段 170–220 字）：\n"
            "- 前 2–3 段聚焦第一篇/工程约束实战：讲清为什么提示词文档管不住 Agent，具体怎么把规则写进编译器/Linter/Rust 类型系统，一定要保留最生动真实的细节（如禁用 useEffect 和注释、Anthropic 移植 Rust、Cloudflare 1100 美元重写却被 200 美元审计查出 5 个高并发漏洞、Claude 写 1.8 亿行证明时直接删掉有 bug 代码交差、Bend 2 取消订单钻空子等）；\n"
            "- 第 4 段无缝切到另一篇的观点反差：讲清 Together AI 用 Agent 做多态推理编译器，随机数据怎么把 MoE 内核搞慢一倍、持久化引擎 252 倍吞吐、CUDA Graph 加 PDL 追平 Megakernel 98%，以及为什么拔掉中间表示和专家知识库后裸 Agent 反而更强；\n"
            "- 第 5 段直接给出工程界把这两件事合起来看后的硬核判断：什么时候该彻底放飞 Agent，什么时候必须用编译器和确定性模拟测试焊死。\n"
            "绝对零报幕、零感叹号、零空话！\n\n"
            f"素材：\n{combined_agent}\n\n"
            '返回格式：{"chapter_title": "8–18字干净章节名", "segments": ["...", "...", "...", "...", "..."]}'
        )
        ch3_res = llm.complete_json(
            system_prompt=PODCAST_WRITER_SYSTEM_PROMPT,
            user_prompt=ch3_prompt,
            temperature=0.35,
        )
        ch3_title = scrub_spoken_text(str(ch3_res.get("chapter_title") or "Agent 工程实战：硬护栏与裸 Agent 对撞"))
        for i, txt in enumerate(_extract_segments(ch3_res)[:5], start=1):
            all_segments.append(
                PodcastSegment(
                    segment_id=f"04_agent_{i}",
                    chapter_title=ch3_title if i == 1 else "",
                    cue_before="bridge" if i == 1 else "none",
                    pause_after=0.34,
                    text=txt,
                )
            )

    # ------------------------------------------------------------------
    # Chapter 4: Thought / Founder #1 (~550 chars, ~2.8m)
    # ------------------------------------------------------------------
    if len(thought_entries) >= 1:
        t1 = thought_entries[0]
        logger.info("Podcast Script [4/5]: Founder/Thought #1 (%s)...", t1.zh_title[:30])
        ch4_prompt = (
            f"请把下面这篇一线创始人/大佬深度访谈写成 **3 段**高密度、零废话、接地气有故事感的口语深聊（总字数 520–620 字，每段 165–210 字）：\n"
            "- 第 1 段直接讲最鲜活的切入故事和业务规模（例如当初怎么歪打正着找到真刚需、现在规模多大、为什么误报在 Agent 时代会酿成乘法灾难）；\n"
            "- 第 2 段讲核心技术与工程纪律（混合推理管线、数百万 PR 评测、每三个月全员打 150 通用户电话、算力预购省 20–25% 成本）；\n"
            "- 第 3 段讲他最反直觉的商业与产品判断（为什么说产品市场契合是租来的、每个洞察三个月就贬值、以及为什么判断软件公司终局是在卖风险转移）。\n"
            "严禁任何废话过渡和感叹号！\n\n"
            f"素材：\n{_format_entry_dossier_brief(t1)}\n\n"
            '返回格式：{"chapter_title": "8–18字干净章节名", "segments": ["...", "...", "..."]}'
        )
        ch4_res = llm.complete_json(
            system_prompt=PODCAST_WRITER_SYSTEM_PROMPT,
            user_prompt=ch4_prompt,
            temperature=0.32,
        )
        ch4_title = scrub_spoken_text(str(ch4_res.get("chapter_title") or t1.zh_title[:18]))
        for i, txt in enumerate(_extract_segments(ch4_res)[:3], start=1):
            all_segments.append(
                PodcastSegment(
                    segment_id=f"05_founder1_{i}",
                    chapter_title=ch4_title if i == 1 else "",
                    cue_before="bridge" if i == 1 else "none",
                    pause_after=0.34,
                    text=txt,
                )
            )

    # ------------------------------------------------------------------
    # Chapter 5: Thought / Founder #2 + Crisp Closing (~520 chars, ~2.7m)
    # ------------------------------------------------------------------
    if len(thought_entries) >= 2:
        t2 = thought_entries[1]
        logger.info("Podcast Script [5/5]: Founder/Thought #2 + Closing (%s)...", t2.zh_title[:30])
        ch5_prompt = (
            f"请把下面这篇业界大佬深度访谈写成 **3 段**克制深刻、零废话的口语拆解 + 自然收尾（总字数 480–580 字，每段 150–200 字）：\n"
            "- 第 1 段讲他最核心的战略博弈（为什么故意延迟发布反而逼着竞品跟进安全路线，以及机制可解释性怎么带动行业）；\n"
            "- 第 2 段讲最令人意外的硬核进展和风控细节（基因组凝视在原核生物里找到 vault 蛋白、开源数百条科学猜想、以及为什么给新模型装上 14 天核反应堆式冷却控制棒、反对「10% 毁灭人类」的懒惰问题框架）；\n"
            "- 第 3 段用 2 句话自然收束整期节目：留一个耐人回味的思考（如治理分歧或对待 AI 的预防原则），最后平静加一句「本期全部原始论文、视频和完整文字讲义都放在 Shownotes 和网站里，下期见」，绝对不要念出域名拼写，不要催点赞评论。\n"
            "严禁任何废话过渡和感叹号！\n\n"
            f"素材：\n{_format_entry_dossier_brief(t2)}\n\n"
            '返回格式：{"chapter_title": "8–18字干净章节名", "segments": ["...", "...", "..."]}'
        )
        ch5_res = llm.complete_json(
            system_prompt=PODCAST_WRITER_SYSTEM_PROMPT,
            user_prompt=ch5_prompt,
            temperature=0.32,
        )
        ch5_title = scrub_spoken_text(str(ch5_res.get("chapter_title") or t2.zh_title[:18]))
        ch5_segs = _extract_segments(ch5_res)[:3]
        for i, txt in enumerate(ch5_segs, start=1):
            is_last = i == len(ch5_segs)
            all_segments.append(
                PodcastSegment(
                    segment_id=f"06_founder2_{i}",
                    chapter_title=ch5_title if i == 1 else "",
                    cue_before="bridge" if i == 1 else ("outro_under" if is_last else "none"),
                    pause_after=0.30 if is_last else 0.34,
                    text=txt,
                )
            )
    elif all_segments:
        # Mark final segment as outro_under if fewer than 2 founder entries exist
        all_segments[-1] = all_segments[-1].model_copy(update={"cue_before": "outro_under"})

    total_chars = sum(len(s.text) for s in all_segments)
    logger.info(
        "Podcast script complete: %d segments, %d chars (est %.1f min) | %s",
        len(all_segments),
        total_chars,
        total_chars / 205.0,
        ep_title,
    )
    return ep_title, ep_summary, all_segments
