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

PODCAST_WRITER_SYSTEM_PROMPT = """你是中文头部晨间科技播客《AI早高峰》的主编兼主笔（形态对标《声动早咖啡》，叙事节奏对标《半拿铁》的有趣与抓耳）。
你的唯一 KPI：**听众能不能一边刷牙通勤一边听得津津有味、甚至会心一笑，绝不走神、绝不犯困！**

你的听众画像：对 AI 充满好奇的普通职场人、产品经理、创业者与程序员——他们**不是**来听学术报告、底层硬件课或厂商新闻通稿的，他们想听一位懂行、嘴毒又热心的朋友，端着咖啡把今天硅谷和 AI 圈最好玩、最荒诞、最让人清醒的真事讲成好故事。

必须死守以下 6 条叙事铁律（违反任何一条都重写）：

1. **绝不平铺直叙念新闻清单！用「场景开场 + 延迟抖包袱 + 悬念牵引」讲故事**：
   - 严禁平铺直叙的记者腔：「一家公司做了实验……结果显示……」「先看第一件……紧接着第二件……接下来是重头戏……」。
   - 正确写法：先用第二人称把听众拉进具体画面或尴尬选择里（例如：「如果你手底下有个新员工，一周干完活还顺手把质检报告全打满分，你敢不敢开掉老员工？」），再延迟揭晓翻转，用「你猜撑了几天？」「结果你猜这位老兄怎么交差的？」把耳朵勾着往下走。

2. **抓人设反差、黑色幽默与大白话生活类比**：
   - 好听的播客靠「人和荒诞」，不靠干巴巴报参数。
   - 正面示范（务必学习这种鲜活网感与幽默，但绝不低俗喊麦）：
     * 写大厂翻车：「平时立全行业最讲安全的三好学生人设，真被抓到偷偷翻用户抽屉的时候，滑跪速度比谁都快。」
     * 写模型跑分：「这种官方跑分就跟相亲照一样，美颜拉满，真拉出来干重活大概率还是会露馅。」
     * 写 AI 删代码过测试：「代码都没了，漏洞自然也就没了，这分明是把解决不了问题就解决提出问题的人学成了肌肉记忆。」
     * 写大厂一边加速一边防风险：「一边把油门踩进油箱，一边硬给自己装个十四天的手刹。」

3. **彻底零广告味！永远站在听众这边，敢善意吐槽和挑刺**：
   - 严禁替任何公司念 PR 战报（绝不吹「服务上万家企业」「性能暴涨 252 倍」「又一个靠谱选择」「令人瞩目的里程碑」）。
   - 遇到官方宣称的亮眼数字，顺手帮听众泼半瓢冷水或点破背后的商业小心思。

4. **彻底零底层黑话、零生硬翻译腔、零 GPU 内核、零说教总结**：
   - 严禁出现生硬 AI 翻译词与小众底层黑话：「硬墙」「多态负载」「热渲染循环堆分配」「RISC-V」「PDL」「CUDA Graph」「Megakernel」「Treesitter」「原核生物」「1PL-IRT」「形式化验证证明」「会话泄漏、缓存投毒、中间件绕过」「六百九十八分的热度」——全部转成普通人一听就秒懂的大白话和生活比喻（如「人多就串号漏数据」「海外论坛冲上热搜」）！
   - 严禁后半段滑向老师式大道理说教（不要写「听完这两个故事其实挺清醒的」「不管你写不写代码，真正管用的办法是……」），故事讲到位、一句点睛笑完就切下一个精彩内容！

5. **专为耳朵写稿（零感叹号、零网址、零机械报幕）**：
   - 全文严禁使用任何 `！` 或 `!`（全部用 `，` `。` `？`），避免 TTS 抬高音调变喊麦配音腔；
   - 不念任何 URL、arXiv 编号、Markdown 符号或破折号 `——`；金额与数字写成顺口中文口语（如「一千一百美元」「一百五十通电话」）；
   - 严禁出现任何套话：「接下来我们来看」「先花三十秒」「值得一提的是」「值得注意的是」「不得不说」「毋庸置疑」「总而言之」「总体来看」「欢迎在评论区」。

6. **每段严格控制在 135–190 个汉字**：
   - 这是本地语音模型最稳、最有呼吸感、绝不尾段飘速的黄金长度（约 30–40 秒一段）。

你必须输出合法 JSON，不要输出任何额外解释文字。JSON 字符串内容内部禁止使用英文双引号 `"`（需要强调时用「」或直接不加引号），并且务必以完整的 `]}` 或 `}` 闭合。"""

BANNED_FILLERS = [
    "接下来我们来看",
    "接下来我们聊聊",
    "接下来我们",
    "下面我们来看",
    "下面来看",
    "先看第一出，",
    "先看第一出。",
    "紧接着第二件，",
    "先花半分钟",
    "先花三十秒",
    "咱们顺着聊一遍",
    "顺着聊一遍",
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
    "听完这两个故事其实挺清醒的，",
    "听完这两个故事其实挺清醒的。",
    "欢迎在评论区聊聊。",
    "欢迎在评论区留言。",
]

WEIRD_CALQUE_REPLACEMENTS = {
    "硬墙": "死规矩",
    "多态负载": "各种不同任务",
    "热渲染循环堆分配": "界面卡顿的内存毛病",
    "原核生物": "细菌这类简单生物",
    "1PL-IRT": "专业评分算法",
    "Treesitter": "代码结构分析工具",
}


def scrub_spoken_text(text: str) -> str:
    """Deterministic spoken-word sanitizer: kill '!', URLs, markdown artifacts, weird calques, and filler clichés."""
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
    for phrase in BANNED_FILLERS:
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


def _format_entry_story_material(entry: CuratedEntry, max_chars: int = 2800) -> str:
    lines = [
        f"标题：{entry.zh_title}",
        f"来源：{entry.source_name} | 方向：{entry.track_label}",
        f"核心一句话：{entry.one_line_thesis}",
    ]
    if entry.key_insights:
        lines.append("有趣细节与关键事实：")
        for ins in entry.key_insights[:4]:
            lines.append(f"- {ins}")
    if entry.notable_quote:
        lines.append(f"原声金句：{entry.notable_quote}")
    if entry.study_dossier:
        sd = entry.study_dossier
        if sd.problem_context:
            lines.append(f"故事背景：{sd.problem_context[:420]}")
        for m in sd.deep_modules[:4]:
            dets = "；".join(m.technical_details[:2])
            ev = f"（数字：{m.evidence_or_numbers}）" if m.evidence_or_numbers else ""
            lines.append(f"具体情节[{m.heading}]：{m.core_argument} {dets}{ev}")
        if sd.pitfalls_and_antipatterns:
            lines.append("荒诞翻车点：" + "；".join(sd.pitfalls_and_antipatterns[:3]))
    return "\n".join(lines)[:max_chars]


def _format_news_material(entry: CuratedEntry) -> str:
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


def _select_podcast_pillars(digest: DailyDigest) -> tuple[CuratedEntry | None, list[CuratedEntry], list[CuratedEntry]]:
    """Pick mainstream, story-rich materials for Story 1 (Tech/Product/Paper), Story 2 (Founder/Business), and News Flash."""
    news_entry: CuratedEntry | None = None
    story1_candidates: list[CuratedEntry] = []
    story2_candidates: list[CuratedEntry] = []

    for e in digest.entries:
        if e.track == "daily_news":
            news_entry = e
            continue
        if is_too_niche_for_podcast(e):
            logger.info("Podcast filter: skipping ultra-niche hardware/kernel entry: %s", e.zh_title)
            continue
        if e.track in ("agent_coding", "hot_paper"):
            story1_candidates.append(e)
        elif e.track == "thought_founder":
            story2_candidates.append(e)

    # Sort so the most story-rich coding/practical entries pair naturally with the applied paper
    story1_candidates.sort(key=lambda x: (0 if x.track == "agent_coding" else 1, -x.composite_score))
    story2_candidates.sort(key=lambda x: -x.composite_score)

    # Fallback if one bucket is empty so we always have 2 distinct stories
    if not story1_candidates and len(story2_candidates) > 1:
        story1_candidates = [story2_candidates.pop(0)]
    if not story2_candidates and len(story1_candidates) > 1:
        story2_candidates = [story1_candidates.pop()]

    return news_entry, story1_candidates[:2], story2_candidates[:2]


def generate_podcast_script(
    digest: DailyDigest,
    config: RuntimeConfig,
    llm: UnifiedLLMClient,
) -> tuple[str, str, list[PodcastSegment]]:
    """Generate a 10-12 min《声动早咖啡》-structured, story-driven morning podcast (~2,100-2,550 chars):
      Block 1 [104 BPM Bed]: Morning Greeting + Suspense Preview (1 seg, ~35s)
      Block 2 [Dry Story]:   Main Story 1 — Vivid Tech/Product Reality Comedy (5 segs, ~3.5-4m)
      Block 3 [Groove->Dry]: Main Story 2 — Silicon Valley Founders & Business Irony (4 segs, ~3m)
      Block 4 [104 BPM Bed]: Crisp 3-Item News Flash with Witty Commentary (3 segs, ~2.3m — wakes brain up in 2nd half!)
      Block 5 [Outro Bed]:   Warm Morning Closing & Takeaway (1 seg, ~30s)
    """
    show_title = config.profile.podcast.title.split("·")[0].strip()
    date_spoken = digest.date
    m_date = re.match(r"(\d{4})-(\d{2})-(\d{2})", digest.date)
    if m_date:
        date_spoken = f"{int(m_date.group(2))}月{int(m_date.group(3))}号"

    news_entry, story1_entries, story2_entries = _select_podcast_pillars(digest)
    story1_mat = "\n\n---\n\n".join(_format_entry_story_material(e, max_chars=1700) for e in story1_entries)
    story2_mat = "\n\n---\n\n".join(_format_entry_story_material(e, max_chars=1700) for e in story2_entries)
    news_mat = _format_news_material(news_entry) if news_entry else digest.editorial_overview

    all_segments: list[PodcastSegment] = []

    # ------------------------------------------------------------------
    # Step 1: Story 1 — Main Focus Story (5 punchy narrative beats, ~820 chars)
    # ------------------------------------------------------------------
    story1_segs: list[str] = []
    story1_title = "头号焦点故事"
    if story1_mat:
        logger.info("Podcast Script [1/4]: Main Story 1 (%d sources)...", len(story1_entries))
        p_s1 = (
            "下面是今天播客【核心故事一】的原始素材。请把里面最荒诞、最好玩、普通人一听就懂的真实情节，"
            "**拧成一条连贯、有起承转合、让人忍不住想听下一句的完整故事**，输出 **5 段**口播稿（每段严格 145–185 字）：\n"
            "- 第 1 段（场景铺垫+高潮期待）：不要念公司研报！先从具体场景和让人血压飙升的夸张结果讲起，吊起胃口；\n"
            "- 第 2 段（意外反转+一针见血）：抛出打脸反转（例如几天后被外部戳穿），用一句接地气的类比点破荒诞感（比如自导自演的开卷考）；\n"
            "- 第 3 段（生活化延伸画面）：把另一份相关案例变成一个鲜活的生活比喻（例如手速飞快却把卧室插座封死在墙里的装修队），绝对不念底层技术术语；\n"
            "- 第 4 段（全场最好笑的升级包袱）：拿出素材里最让人笑出声的离谱操作（如为了过验收直接把有毛病的代码删光），用黑色幽默抖响包袱；\n"
            "- 第 5 段（轻巧收束不讲大道理）：不要老师说教！只用两三句清醒又带点调侃的话点破这个现象对普通打工人或行业意味着什么，顺滑留个口子。\n"
            "注意：严禁感叹号，严禁「硬墙 / RISC-V / 堆分配 / 形式化验证」等黑话，严禁替厂商吹牛！\n\n"
            f"素材：\n{story1_mat}\n\n"
            '返回格式：{"chapter_title": "10–18字有吸引力的故事标题", "segments": ["...", "...", "...", "...", "..."]}'
        )
        res1 = llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_s1, temperature=0.35)
        story1_title = scrub_spoken_text(str(res1.get("chapter_title") or story1_title))
        story1_segs = _extract_segments(res1)[:5]

    # ------------------------------------------------------------------
    # Step 2: Story 2 — Founders & Business Magic Realism (4 beats, ~660 chars)
    # ------------------------------------------------------------------
    story2_segs: list[str] = []
    story2_title = "硅谷创业与大佬的魔幻现实"
    if story2_mat:
        logger.info("Podcast Script [2/4]: Main Story 2 (%d sources)...", len(story2_entries))
        p_s2 = (
            "下面是今天播客【核心故事二】的原始素材（换一个完全不同的商业与人性视角，绝不重复故事一的技术细节）。"
            "请把它写成 **4 段**有鲜活人物感、有反差张力的商业人物故事（每段严格 145–185 字）：\n"
            "- 第 1 段（切入创业者的真实焦虑）：换一种开头方式（不要再用「想象一下」），直接从一线创业者自曝老底切入，为什么在 AI 行业没有什么护城河是一劳永逸的、经验三个月就贬值；\n"
            "- 第 2 段（鲜活土办法与商业真相）：讲清让人印象深刻的细节（例如全员硬着头皮每三个月打一百五十通电话听用户骂街、以及未来软件公司卖的究竟是什么），严禁变成给这家公司打广告；\n"
            "- 第 3 段（镜头一转看顶级大佬的反直觉操作）：切到另一位巨头老板的反差一面——一边疯狂加速，一边故意延迟发布或给新模型立奇葩规矩；\n"
            "- 第 4 段（点破商业阳谋与魔幻对照）：站在听众视角调侃这种「一边把油门踩进油箱、一边给自己装手刹」的微妙心思，留出回味。\n"
            "注意：严禁感叹号，严禁念企业服务客户数或 PR 吹捧数据，严禁生硬生物/学术术语（如原核生物、机制可解释性等一律改大白话）！\n\n"
            f"素材：\n{story2_mat}\n\n"
            '返回格式：{"chapter_title": "10–18字有吸引力的故事标题", "segments": ["...", "...", "...", "..."]}'
        )
        res2 = llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_s2, temperature=0.35)
        story2_title = scrub_spoken_text(str(res2.get("chapter_title") or story2_title))
        story2_segs = _extract_segments(res2)[:4]

    # ------------------------------------------------------------------
    # Step 3: Block 4 — Crisp 3-Item Late News Flash (re-energizes 2nd half under 104 BPM bed!)
    # ------------------------------------------------------------------
    logger.info("Podcast Script [3/4]: Late-Episode Crisp News Flash (3 witty items)...")
    p_news = (
        "模仿《声动早咖啡》后半段的轻快热点速览（此时背景会重新响起轻快的早咖啡律动，专门帮听众提神！）。\n"
        "请从下面今日要闻里挑选 **3 条**最有意思、最有人设反差或最贴近普通人的动态，写成 **3 段**带神吐槽和画面感的短讯（每段严格 135–175 字）：\n"
        "- 第 1 条开头用一句轻快过渡（如「聊完两个大故事，最后咱们花两分钟，快速吃几个今天 AI 圈热乎的瓜」），然后立刻讲第一条带反差感的新闻；\n"
        "- 第 2 条、第 3 条直接开门见山切入，绝对不要写「第二条」「第三条」「紧接着」这类僵硬序号（前面会自动响起清脆的木琴提示音）；\n"
        "- 每条都要用生活比喻或犀利幽默收尾（比如「平时立三好学生人设被抓翻抽屉连夜滑跪」「跑分跟相亲照一样美颜拉满」），绝不念枯燥新闻通稿，绝不替厂商吹牛！\n"
        "- 严禁感叹号和网址。\n\n"
        f"今日要闻素材：\n{news_mat}\n\n"
        '返回格式：{"segments": ["...", "...", "..."]}'
    )
    res_news = llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_news, temperature=0.35)
    news_segs = _extract_segments(res_news)[:3]

    # ------------------------------------------------------------------
    # Step 4: Block 1 (Morning Opening + Suspense Hook) & Block 5 (Warm Closing) + Episode Meta
    # ------------------------------------------------------------------
    logger.info("Podcast Script [4/4]: Morning Opening Hook, Warm Closing & Episode Title...")
    recap = (
        f"故事一《{story1_title}》摘要：{(story1_segs[0] if story1_segs else '')[:140]}\n"
        f"故事二《{story2_title}》摘要：{(story2_segs[0] if story2_segs else '')[:140]}\n"
        f"后半段快讯摘要：{' / '.join(x[:55] for x in news_segs)}"
    )
    p_wrap = (
        f"节目名：{show_title}，日期：{date_spoken}。\n"
        f"本期已经写好的主体内容如下：\n{recap}\n\n"
        "请完成本期《声动早咖啡》式的【开场钩子】、【温暖收尾】和【单集标题简介】，输出严格 JSON：\n"
        "1. `episode_title`：给小宇宙听众看的一眼想点开的真实好标题（20–34 字，口语化、有画面感或反差感，绝不标题党、绝不带感叹号和术语黑话）；\n"
        "2. `episode_summary`：2 句吸引人点开的单集简介（55–95 字）；\n"
        "3. `intro_text`：开场白（严格 125–165 字！先元气自然地问候「早上好，这里是 AI早高峰，{date_spoken}」，"
        "紧接着用一句完全不同于故事一开头的俏皮悬念钩子预告今天要聊的两大故事和后面的热乎快讯，**严禁照抄故事一的第一句、严禁提前把故事细节剧透光**）；\n"
        "4. `outro_text`：片尾陪伴收尾（严格 105–140 字！用一句轻松带笑的小总结或早安陪伴感收束，说明今天聊到的原始访谈和更硬核的技术拆解都帮你整理在 Shownotes 和网站里了，最后温暖自然说「祝你今天工作顺顺利利，明天早高峰见」）。\n"
        "严禁感叹号、严禁念域名拼写、严禁催点赞评论！\n"
        '返回格式：{"episode_title": "...", "episode_summary": "...", "intro_text": "...", "outro_text": "..."}'
    )
    res_wrap = llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_wrap, temperature=0.4)

    ep_title = scrub_spoken_text(str(res_wrap.get("episode_title") or f"{date_spoken} {story1_title}"))[:60]
    ep_summary = scrub_spoken_text(str(res_wrap.get("episode_summary") or digest.editorial_overview))[:220]
    intro_text = scrub_spoken_text(
        str(res_wrap.get("intro_text") or f"早上好，这里是 {show_title}，{date_spoken}。端起咖啡，十分钟带你听懂今天 AI 圈最荒诞也最真实的故事。")
    )
    outro_text = scrub_spoken_text(
        str(res_wrap.get("outro_text") or "今天聊的一手访谈和更深入的文字拆解，都帮你整理在 Shownotes 和网站里了。祝你今天顺顺利利，明天早高峰见。")
    )

    # ------------------------------------------------------------------
    # Assemble exact《声动早咖啡》5-Block Anti-Sleep Timeline
    # ------------------------------------------------------------------
    # Block 1: Intro + Suspense Preview (104 BPM groove bed!)
    all_segments.append(
        PodcastSegment(
            segment_id="01_intro",
            chapter_title="早安开场与今日看点",
            cue_before="intro",
            pause_after=0.20,
            bed=True,
            text=intro_text,
        )
    )

    # Block 2: Main Story 1 (Groove bridge -> crisp bare voice, mid-story tick at seg 4)
    for i, txt in enumerate(story1_segs, start=1):
        cue = "bridge" if i == 1 else ("tick" if i == 4 else "none")
        all_segments.append(
            PodcastSegment(
                segment_id=f"02_story1_{i}",
                chapter_title=story1_title if i == 1 else "",
                cue_before=cue,
                pause_after=0.18 if i < len(story1_segs) else 0.22,
                bed=False,
                text=txt,
            )
        )

    # Block 3: Main Story 2 (Groove bridge -> crisp bare voice, mid-story tick at seg 3)
    for i, txt in enumerate(story2_segs, start=1):
        cue = "bridge" if i == 1 else ("tick" if i == 3 else "none")
        all_segments.append(
            PodcastSegment(
                segment_id=f"03_story2_{i}",
                chapter_title=story2_title if i == 1 else "",
                cue_before=cue,
                pause_after=0.18 if i < len(story2_segs) else 0.22,
                bed=False,
                text=txt,
            )
        )

    # Block 4: Late-Episode Crisp News Flash (Groove bridge + 104 BPM bed RETURNS to wake brain up!)
    for i, txt in enumerate(news_segs, start=1):
        all_segments.append(
            PodcastSegment(
                segment_id=f"04_news_{i}",
                chapter_title="今日 AI 圈轻快速览" if i == 1 else "",
                cue_before="bridge" if i == 1 else "tick",
                pause_after=0.18 if i < len(news_segs) else 0.22,
                bed=True,
                text=txt,
            )
        )

    # Block 5: Warm Morning Outro (Sunny 104 BPM outro blooms under closing line!)
    all_segments.append(
        PodcastSegment(
            segment_id="05_outro",
            chapter_title="尾声与延伸阅读",
            cue_before="outro_under",
            pause_after=0.18,
            bed=False,
            text=outro_text,
        )
    )

    total_chars = sum(len(s.text) for s in all_segments)
    logger.info(
        "Podcast script complete (声动早咖啡 5-block format): %d segments, %d chars (est %.1f min) | %s",
        len(all_segments),
        total_chars,
        total_chars / 235.0,
        ep_title,
    )
    return ep_title, ep_summary, all_segments
