from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from ai_signal.config import PodcastAudienceConfig, RuntimeConfig
from ai_signal.curation.llm_client import UnifiedLLMClient
from ai_signal.models import CuratedEntry, DailyDigest, NewsBriefItem, PodcastSegment
from ai_signal.podcast.researcher import enrich_news_items_deep, enrich_protagonist_context

logger = logging.getLogger(__name__)

# Entries matching ultra-low-level GPU/hardware kernel internals are skipped in the mainstream morning podcast
PODCAST_SKIP_PATTERNS = re.compile(
    r"(?i)(gpu\s*mode|cuda\s*(graph|kernel)|megakernel|triton\s*kernel|\bptx\b|warp\s*special|gpu\s*内核|推理编译器|多态负载|持久化内核)"
)

# Academic/abstract theory talks stay on the blog for deep reading, but are heavily penalized as the mainstream podcast Deep-Dive protagonist
ACADEMIC_THEORY_RE = re.compile(
    r"(?i)(platonic\s+representation|柏拉图|表征假说|嵌入空间|embedding\s+space|converge\s+on\s+one\s+reality|"
    r"底层指向同一结构|表征收敛|冻结权重|微调方法|theorem|proof|mathematical|loss\s+landscape|"
    r"machine\s+learning\s+street\s+talk|simons\s+institute|\bmit\b.*教授|\bmit\b\s+phillip)"
)

# Mainstream commercial, founder, product & real-world industry signals get priority for the podcast Deep Dive
COMMERCIAL_PROTAGONIST_RE = re.compile(
    r"(?i)(创始人|founder|\bceo\b|\bcto\b|创业|商业|产品|融资|估值|营收|账单|医疗|语音|管理|信任|合规|定价|竞争|护城河|"
    r"nvidia|英伟达|黄仁勋|jensen|anthropic|dario|openai|sam\s+altman|google|deepmind|meta|cursor|claude|grok|"
    r"deepgram|pipecat|greptile|cloudflare|spotify|elevenlabs|shopify|stripe|lauren\s+tan|poteto|karpathy)"
)

DEEP_DIVE_SECTION_NAME = "早高峰深聊"

# Household/mainstream figures & flagship business topics strong enough to anchor 「早高峰深聊」 directly
HOUSEHOLD_AI_FIGURES_RE = re.compile(
    r"(?i)(黄仁勋|jensen\s+huang|sam\s+altman|山姆·?奥尔特曼|dario\s+amodei|马斯克|elon\s+musk|"
    r"karpathy|梁文锋|张一鸣|库克|tim\s+cook|纳德拉|satya|皮查伊|sundar|扎克伯格|zuckerberg|"
    r"ilya\s+sutskever|demis\s+hassabis)"
)
MAINSTREAM_PODCAST_SHOWS_RE = re.compile(
    r"(?i)(hard\s+fork|vergecast|a16z|硅谷101|dwarkesh|training\s+data)"
)

# High-pull Persona A news-cluster archetypes that can be promoted into 「早高峰深聊」 on days without a household interview
NEWS_CLUSTER_ARCHETYPES: list[tuple[str, str, str, float, re.Pattern[str]]] = [
    (
        "privacy_trust",
        "AI 隐私与数据信任危机",
        "身边 AI 硬件与常用工具接连曝出数据外泄和后台悄悄回传，职场人把会议和工作交给 AI 的底线在哪里",
        1.4,
        re.compile(r"(?i)(隐私|数据泄露|泄露|遥测|后台.*发送|sift|plaud|录音笔|聊天.*数据|安全漏洞|窃取|暴露面)"),
    ),
    (
        "business_shakeout",
        "AI 商业洗牌与烧钱真相",
        "巨头烧钱、热门项目进坟场与产品跳票背后的商业账本",
        1.3,
        re.compile(r"(?i)(坟场|破产|关停|跳票|烧钱|亏损|上市|营收|估值|收购|裁员|倒闭|盈利|泡沫|超级应用|siri)"),
    ),
    (
        "regulation_workplace",
        "AI 监管落地与职场行业洗牌",
        "新规正式落地、行业洗牌与普通人工作流/消费体验的直接冲击",
        1.1,
        re.compile(r"(?i)(法规|新规|监管|禁令|起诉|版权|算法推荐|儿童|合规|职场|岗位|教育|医疗|深度伪造)"),
    ),
    (
        "david_vs_goliath",
        "大模型暗战与小团队反杀",
        "小团队开源反杀大厂与头部模型暗战背后的竞争格局变化",
        0.5,
        re.compile(r"(?i)(开源|万亿|百亿|小团队|模型发布|基准|超过|竞争|降价|免费|grok|deepseek|river)"),
    ),
]

# Persona A (tech/internet commuter) news-scoring patterns for decoupling the podcast pool from the R&D blog
PERSONA_A_CONFLICT_RE = re.compile(
    r"(?i)(泄露|被曝|坟场|跳票|失败|裁员|起诉|封禁|垄断|争议|打脸|停服|收购|倒闭|违约|罚款|万亿|百亿|开源|乌龙|漏洞|禁令)"
)
PERSONA_A_BRANDS_RE = re.compile(
    r"(?i)(苹果|apple|siri|iphone|openai|chatgpt|anthropic|claude|google|gemini|英伟达|nvidia|xai|grok|"
    r"meta|微软|microsoft|亚马逊|amazon|特斯拉|tesla|plaud|deepseek|字节|豆包|微信|kimi|小红书|美团|阿里|腾讯)"
)
PERSONA_A_MAINSTREAM_MEDIA_RE = re.compile(
    r"(?i)(the\s+verge|techcrunch|reuters|bloomberg|wsj|financial\s+times|wired|the\s+information|bbc|cnbc)"
)
COMMUTER_JARGON_RE = re.compile(
    r"\b(MFU|ASIC|WebAssembly|Wasm|CUDA|Triton|PTX|KV\s*Cache|SFT|RLHF|LoRA|RAG|TTFT|VAD|MoE|Git\s*diff)\b",
    re.IGNORECASE,
)

ACADEMIC_TITLE_REDFLAG_RE = re.compile(
    r"(?i)(表征|假说|同构|收敛|底层.*结构|嵌入空间|梯度|微调方法|权重冻结|范式推导)"
)

AI_SUMMARY_SPEAK_RE = re.compile(
    r"(之所以引发如此高的关注|之所以引发|指向同一个现实|指向同一个问题|打在不同的行业痛点上|释放出.{0,12}信号|引发了?如此高的关注|背景在于.{0,16}白热化)"
)

PODCAST_WRITER_SYSTEM_PROMPT = """你是中文头部晨间商业科技播客《AI早高峰》的主编兼撰稿人，全面吸收头部晨间商业播客的高密度编排节奏与表达质感，但使用我们自己的原创下半场栏目名「早高峰深聊」（严禁出现「轻解读」三个字）。

你的 1 号核心听众画像（画像 A）：26–38 岁科技与互联网泛职场人（产品经理、运营、设计师、投资人、业务负责人、非 AI 算法方向从业者），正在工作日早高峰地铁、洗漱或开车时伴随收听（注意力约 60%，不能回看文字）。他们讨厌油腻段子、公关通稿和程序员底层黑话，最想在 10 分钟里听清两件事：① 这些变化和我手头的产品、职场工作流或国内行业有什么关系；② 早上进公司和老板同事聊天，我能顺口说出哪 1–2 句清醒又有料的观察（社交货币）。

必须严格遵守以下 9 条铁律：

1. **绝对忠于本次提供的当日素材与多源补充资料，零编造、零串稿**：
   - 文中出现的每一家公司、每一个人名、每一个数字、每一个事件和信源，必须 100% 源自本次 User Prompt 给出的素材。严禁凭记忆补充或混入其他公司、其他日期的案例！

2. **开场预告与简介严禁堆砌普通人不认识的生僻人名**：
   - 标题、单集简介和开场预告（前 60 秒）里，只保留大众耳熟能详的品牌或大人物（如苹果、OpenAI、Anthropic、英伟达、马斯克、黄仁勋、豆包、DeepSeek、Plaud 录音笔等）；
   - 凡是普通互联网职场人没听过的小众创始人、工程师或教授名字，**在标题、简介和开场阶段一律不要念出来**，改用一看就懂的身份标签（例如「一家语音 AI 创业公司的核心负责人」「一位海外开源项目作者」）。

3. **用「具体原文数字 + 业内评论区真话 + 14 天跨期连续性」撑满密度，彻底戒掉 AI 总结体与油腻套话**：
   - 严禁写空洞的 AI 总结体和 PPT 汇报腔（「之所以引发如此高的关注，背景在于……」「这件事指向同一个现实」「打在不同的行业痛点上」「释放出某种行业信号」）；
   - 严禁靠生硬比喻、网络热梗和廉价吐槽水字数（「想象一下」「滑跪」「肌肉记忆」「擦屁股」「你品品」「翻抽屉」「画大饼」「比翻书还快」「老王」「房东练瑜伽」「妥妥的」「简直炸裂」）；
   - 每条快讯和每一层「早高峰深聊」，必须优先填入素材里的**原文具体细节（人数、天数、金额、时间跨度、原话）**、**真实反方质疑**，以及（若素材中命中了本节目过去 14 天跨期记忆）自然串联一句「熟悉节目的听众可能还有印象，前几天我们刚聊过……」，让听众有老牌日更播客的追更感！

4. **上半场新闻必须严格对标《声动早咖啡》四拍结构「一句话结果标题 → 新闻三要素 → 细节展开 → 客观影响」，克制有趣但绝不杂乱**：
   - **第一拍（10–18 字结果导向新闻标题句）**：每条新闻开头先用极简序号 + 一句有具体主体和核心结果的新闻导语定锚（例如「第一条，xAI 发布 Grok 5，在工程基准上超越现有公开模型。」「第三条，美国多个州 AI 新规生效，禁止向儿童推送算法信息流。」），让听众第一秒就听懂发生了什么事，绝不先说空洞口号；
   - **第二拍（新闻三要素 + 一手信源）**：紧接交代 **何时（When）、何人/公司（Who）、何事（What）** 以及一手媒体/官方信源与核心数字；
   - **第三、四拍（聚焦细节 + 客观影响）**：每条新闻只聚焦 1–2 个大众熟悉的主体，绝不一口气堆砌五六个陌生产品名；第 2 段只做「简明背景 + 1 个有意思的具体细节或对职场人的客观影响」，把多方深度争论和社区唇枪舌剑留给下半场「早高峰深聊」，让上半场干脆利落、真正像新闻！
   - 严禁使用书面新闻标题缩略语（绝不说「多州 AI 新规」「多国」「某企」，一律说人类正常说话的自然表达：「美国多个州的 AI 新规」「多个国家」「某家公司」）。

5. **通勤耳朵减负：单期陌生术语不超过 1 个 + 每 90 秒一次听觉抓手**：
   - 全篇最多允许出现 **1 个**普通互联网职场人不熟悉的专业英文词，且首次出现必须紧跟一句大白话锚定含义；其余工程师黑话一律翻译成人话（例如不说「57% MFU」，说「把昂贵显卡的实际干活效率榨到了百分之五十七」；不说「自研 ASIC」，说「自研专用算力芯片」）；
   - 下半场「早高峰深聊」必须有清晰递进路标（「第一点 / 原因之一」「第二点 / 原因之二」「第三点 / 更深一层」「不过，也有客观的另一面」），并自然放一个把走神耳朵拉回来的微转折或生活锚点。

6. **彻底零广告味，必须包含客观反面/局限视角**：
   - 严禁替任何公司念 PR 战报或空洞吹捧（「令人瞩目的里程碑」「又一个靠谱选择」「彻底改变行业」）。
   - 讲任何公司或产品进展时，自然点出它的代价、限制、外界质疑或竞争对手的反面情况，保持独立媒体人的克制与公信力。

7. **大众商业与产品视角优先，严禁底层黑话与学术论文腔**：
   - 严禁出现生硬翻译词与晦涩术语（「硬墙」「多态负载」「热渲染循环堆分配」「RISC-V」「PDL」「CUDA Graph」「Megakernel」「Treesitter」「原核生物」「1PL-IRT」「柏拉图表征假说」「WebAssembly」「Git diff」），涉及专业机制一律用大白话讲清它干嘛用、带来什么商业或体验结果。

8. **专为耳朵写稿（零感叹号、零网址、自然口语数字）**：
   - 全文严禁使用任何 `！` 或 `!`（统一用 `，` `。` `？`），防止语音合成变喊麦配音腔；
   - 不念任何 URL、arXiv 编号、Markdown 符号或破折号 `——`；英文产品与人名保持自然拼写，数字和金额写成顺口中文口语（如「百分之六十八」「三千个」）。

9. **每段严格控制在 155–205 个汉字**：
   - 保持每段 4–6 个错落自然的口语句子（平均句长约 30–40 字），既保证高信息密度，又让语音模型吐字清晰稳定、不飘速。

你必须输出合法 JSON，不要输出任何额外解释文字。JSON 字符串内部禁止使用英文双引号 `"`（需要强调时用「」或不加引号），务必完整闭合 JSON。"""

PERSONA_CRITIC_SYSTEM_PROMPT = """你现在不是撰稿人，而是播客《AI早高峰》的 1 号目标听众（画像 A）：
你是一位 30 岁的互联网产品经理，不是算法工程师。现在是工作日早上 8:15，你刚睡醒不久，戴着 AirPods 挤在地铁里，注意力只有 60%，不能回看文字，也懒得查百度。

你的任务是以真实通勤听众的挑剔直觉，盲听审查下面这期播客脚本，帮编辑部揪出「让人想划走、让人听走神、听不懂黑话、或者开场乱抛生僻外国人名」的具体段落。

评判标准：
1. **前 45 秒留存（first_45s_drop_risk）**：开场是否立刻抛出让我感兴趣的生活/产品反差？如果像新闻联播念提要、太虚、或在开场/摘要里出现我不认识的生僻人名，直接指出问题；如果很抓人，留空字符串 `""`。
2. **走神段落（zone_out_segments）**：列出最多 4 个让我走神、觉得信息堆砌太密、或者心里冒出「这跟我有啥关系」的 `segment_id`。
3. **听不懂的黑话（unexplained_jargon）**：列出非算法背景产品经理靠耳朵一听就懵、且稿里没用大白话解释清楚的术语或缩写（如果都讲透了，返回空数组 `[]`）。
4. **社交货币（one_sentence_takeaway）**：听完这 10 分钟，我早上 9:30 到公司茶水间能顺口讲给同事听的 1 句核心判断是什么？（25–55 字，如果主线散导致说不出来，留空字符串）
5. **通勤体验总分（commuter_score）**：1.0–10.0 分，严苛打分（能直接发小宇宙且全程不走神才给 8.5+；有明显黑话、生僻人名或枯燥段落必须低于 8.0）。

你必须输出严格合法 JSON，字符串内严禁出现英文双引号 `"`，不要输出任何额外解释文字。"""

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
    "SOTA 模型": "顶级模型",
    "SOTA模型": "顶级模型",
    " adoption ": "采用率",
    "adoption": "采用率",
    "impressive": "惊人",
    "Compacting": "上下文压缩",
    "二月 EOL": "二月正式停服",
    "EOL": "停服下线",
    "enterprise voice agent": "企业语音助手",
    "bitter lesson": "靠端到端规模硬吃下来的",
    "WebAssembly": "浏览器底层运行技术",
    "开源权重模型": "开源底层模型",
    "开源权重": "公开模型核心文件",
}

DEFAULT_JARGON_PLAIN_MAP = {
    "MFU": "显卡实际干活效率",
    "ASIC": "自研专用算力芯片",
    "Agent Harness": "AI 自动干活的调度外壳",
    "Coding Agent": "AI 编程助手",
    "首token延迟": "开口第一句的等待延迟",
    "首 token 延迟": "开口第一句的等待延迟",
    "思考token": "后台思考字数",
    "思考 token": "后台思考字数",
    "端到端语音到语音模型": "直接听懂说话再直接开口的新型语音模型",
    "后训练": "二次专项微调",
    "Git diff": "代码修改差异记录",
}


@dataclass
class PodcastScriptBundle:
    """Complete podcast editorial output including Shownotes comment hook & quantitative critic report."""

    episode_title: str
    episode_summary: str
    listener_question: str
    segments: list[PodcastSegment]
    editorial_audit: dict[str, Any] = field(default_factory=dict)


def _apply_jargon_plain_map(text: str, jargon_map: dict[str, str] | None = None) -> str:
    """Translate raw engineer acronyms/jargon into plain commuter Chinese (handles Chinese-adjacent ASCII cleanly)."""
    merged = dict(DEFAULT_JARGON_PLAIN_MAP)
    if jargon_map:
        merged.update(jargon_map)
    s = text
    # Sort longer keys first so multi-word phrases (e.g. '首token延迟') replace before shorter substrings
    for term, plain in sorted(merged.items(), key=lambda kv: len(kv[0]), reverse=True):
        if not term or not plain:
            continue
        if re.fullmatch(r"[A-Za-z0-9_\-\s]+", term):
            s = re.sub(rf"(?<![A-Za-z0-9]){re.escape(term)}(?![A-Za-z0-9])", plain, s, flags=re.IGNORECASE)
        else:
            s = s.replace(term, plain)
    return s


def scrub_spoken_text(text: str, *, jargon_map: dict[str, str] | None = None) -> str:
    """Deterministic spoken-word sanitizer: kill '!', URLs, markdown artifacts, weird calques, TTS domain glitches, and jargon."""
    s = str(text or "").strip()
    s = re.sub(r"https?://\S+", "Shownotes 里的链接", s)
    s = re.sub(r"[`*_#>]", "", s)
    s = s.replace("blog.vinividivici.top", "网站和 Shownotes ")
    s = s.replace("！", "。").replace("!", "。")
    s = re.sub(r"\s*——\s*", "，", s)
    s = re.sub(r"\s*—\s*", "，", s)
    s = re.sub(r"\s*\n+\s*", " ", s)
    s = re.sub(r"\$(\d[\d,\.]*)", r"\1 美元", s)
    # Prevent VoxCPM2 from misreading '.ai' / '.io' brand domains even when adjacent to Chinese (e.g. 平台Character.ai)
    s = re.sub(r"(?<![A-Za-z0-9\-])([A-Za-z][A-Za-z0-9\-]{1,24})\.ai(?![A-Za-z0-9])", r"\1点AI", s, flags=re.IGNORECASE)
    s = re.sub(r"(?<![A-Za-z0-9\-])([A-Za-z][A-Za-z0-9\-]{1,24})\.io(?![A-Za-z0-9])", r"\1点IO", s, flags=re.IGNORECASE)
    for bad, good in WEIRD_CALQUE_REPLACEMENTS.items():
        s = s.replace(bad, good)
    # Expand jarring newspaper-headline abbreviations into natural spoken Chinese (never say bare '多州')
    s = s.replace("美国多州", "美国多个州")
    s = re.sub(r"(?<!美国)多州", "美国多个州", s)
    # Never collide with 《声动早咖啡》's trademark segment name 「轻解读」
    s = s.replace("深度轻解读", DEEP_DIVE_SECTION_NAME).replace("轻解读时间", DEEP_DIVE_SECTION_NAME).replace("轻解读", DEEP_DIVE_SECTION_NAME)
    s = _apply_jargon_plain_map(s, jargon_map=jargon_map)
    for phrase in BANNED_CLICHES:
        s = s.replace(phrase, "")
    s = re.sub(r"([，。、]){2,}", r"\1", s)
    s = re.sub(r"^[，、。\s]+", "", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip()


def score_news_item_for_audience(
    item: NewsBriefItem,
    audience: PodcastAudienceConfig | None = None,
) -> tuple[float, list[str]]:
    """Score a news item through Persona A's 4-dimension commuter lens so the podcast decouples from R&D blog ranking."""
    aud = audience or PodcastAudienceConfig()
    blob = f"{item.category} {item.headline} {item.summary} {item.source_name} {item.heat_label}"
    score = 0.0
    reasons: list[str] = []

    # 1. Audience boost & demote signals from profile.yaml (workplace, consumer products, privacy, regulation vs dev plumbing)
    boost_patterns = aud.boost_signals or [
        "苹果|Apple|Siri|iPhone|手机|录音笔|Plaud|硬件|消费|职场|办公|隐私|数据泄露|监管|法规|收费|商业|收购|失败|坟场|停服|语音|豆包|微信|跳票|超级应用"
    ]
    demote_patterns = aud.demote_signals or [
        r"WebAssembly|Linux\s*内核|unkernel|编译器|CUDA|Triton|PTX|Megakernel|Agentic\s*Resource\s*Discovery|Banyan|嵌入空间|柏拉图|表征假说|Git\s*diff|遥测|开源框架"
    ]

    boost_hits: set[str] = set()
    for pat in boost_patterns:
        for m in re.finditer(pat, blob, flags=re.IGNORECASE):
            boost_hits.add(m.group(0).lower())
    if boost_hits:
        b_pts = min(3.8, len(boost_hits) * 0.95)
        score += b_pts
        reasons.append(f"+audience({len(boost_hits)})")

    demote_hits: set[str] = set()
    for pat in demote_patterns:
        for m in re.finditer(pat, blob, flags=re.IGNORECASE):
            demote_hits.add(m.group(0).lower())
    if demote_hits:
        d_pts = min(6.0, len(demote_hits) * 2.5)
        score -= d_pts
        reasons.append(f"-dev_niche({len(demote_hits)})")

    # 2. Conflict, surprise & narrative tension (what keeps a half-awake commuter listening)
    conflict_hits = {m.group(0).lower() for m in PERSONA_A_CONFLICT_RE.finditer(blob)}
    if conflict_hits:
        score += min(2.2, len(conflict_hits) * 0.75)
        reasons.append(f"+conflict({len(conflict_hits)})")

    # 3. Social currency: recognizable consumer/tech brands + concrete numbers
    brand_hits = {m.group(0).lower() for m in PERSONA_A_BRANDS_RE.finditer(blob)}
    if brand_hits:
        score += min(1.6, len(brand_hits) * 0.8)
        reasons.append(f"+brands({len(brand_hits)})")
    if re.search(r"(?:\d+(?:\.\d+)?|万亿|百亿|两年|三年|千万)", f"{item.headline} {item.summary}"):
        score += 0.5

    # 4. Mainstream consumer-tech source & high community heat
    if PERSONA_A_MAINSTREAM_MEDIA_RE.search(f"{item.source_name} {item.heat_label}"):
        score += 0.8
        reasons.append("+mainstream_media")
    hn_match = re.search(r"HN\s*(\d+)\s*分", f"{item.headline} {item.heat_label}")
    if hn_match and int(hn_match.group(1)) >= 500:
        score += 0.8
        reasons.append("+hn_hot")

    return round(score, 2), reasons


@dataclass
class NewsDeepDiveCluster:
    """Multi-story commercial/consumer news cluster promoted into 「早高峰深聊」 when long-form talks are too niche."""

    theme_id: str
    theme_title: str
    theme_angle: str
    score: float
    items: list[NewsBriefItem] = field(default_factory=list)


def is_household_mainstream_protagonist(entry: CuratedEntry) -> bool:
    """True only when a long-form interview features a widely recognized figure or flagship mainstream business show."""
    blob = f"{entry.zh_title} {entry.original_title} {entry.source_name} {entry.one_line_thesis}"
    if ACADEMIC_THEORY_RE.search(blob) or is_too_niche_for_podcast(entry):
        return False
    if HOUSEHOLD_AI_FIGURES_RE.search(blob):
        return True
    if MAINSTREAM_PODCAST_SHOWS_RE.search(entry.source_name or "") and PERSONA_A_BRANDS_RE.search(blob):
        return True
    return False


def detect_news_deep_dive_cluster(
    ranked_news: list[NewsBriefItem],
    audience: PodcastAudienceConfig | None = None,
) -> NewsDeepDiveCluster | None:
    """Detect whether today's news contains a blockbuster 2-3 story Persona A cluster (e.g., AI privacy crisis or AI shakeout)."""
    if len(ranked_news) < 2:
        return None
    best: NewsDeepDiveCluster | None = None
    for theme_id, title, angle, theme_bonus, pattern in NEWS_CLUSTER_ARCHETYPES:
        matched: list[tuple[float, NewsBriefItem]] = []
        for ni in ranked_news:
            blob = f"{ni.category} {ni.headline} {ni.summary} {ni.source_name}"
            if pattern.search(blob):
                sc, _ = score_news_item_for_audience(ni, audience)
                matched.append((sc, ni))
        if len(matched) < 2:
            continue
        matched.sort(key=lambda x: x[0], reverse=True)
        top_items = matched[:3]
        # Floor each supporting item inside a multi-story cluster at +1.5 so a 3rd proof-point story counts cleanly
        cluster_score = (
            sum(max(1.5, sc) for sc, _ in top_items)
            + 2.5
            + (1.5 if len(top_items) >= 3 else 0.0)
            + theme_bonus
        )
        cand = NewsDeepDiveCluster(
            theme_id=theme_id,
            theme_title=title,
            theme_angle=angle,
            score=round(cluster_score, 2),
            items=[it for _, it in top_items],
        )
        if best is None or cand.score > best.score:
            best = cand
    return best


def _format_news_cluster_material(
    cluster: NewsDeepDiveCluster,
    enriched_cluster: dict[int, dict[str, Any]],
) -> str:
    """Format a promoted 2-3 story commercial news cluster into a rich multi-source 「早高峰深聊」 dossier."""
    lines = [
        f"专题主线：{cluster.theme_title}",
        f"核心切入视角（茶水间三刀）：{cluster.theme_angle}",
        f"关联重磅事件数：{len(cluster.items)} 起同时爆发的一手事件（按真实报道正文、社区热评与 14 天跨期记忆整合）：",
    ]
    for idx, ni in enumerate(cluster.items, start=1):
        src = ni.source_name or ni.heat_label or "一手报道"
        heat = f"（{ni.heat_label}）" if ni.heat_label else ""
        lines.append(f"\n【事件 {idx}】{ni.headline} | 信源：{src}{heat}")
        lines.append(f"  事实概要：{ni.summary}")
        extra = enriched_cluster.get(idx) or {}
        if extra.get("excerpt"):
            lines.append(f"  报道原文硬核细节：{extra['excerpt']}")
        if extra.get("hn_comments"):
            lines.append("  一线用户与开发者热评：" + " ; ".join(extra["hn_comments"][:2]))
        if extra.get("memory"):
            lines.append("  本节目过去 14 天跨期连续记忆：" + " ; ".join(extra["memory"][:2]))
    return "\n".join(lines)[:4600]


def rank_news_items_for_audience(
    news_items: list[NewsBriefItem],
    audience: PodcastAudienceConfig | None = None,
) -> list[NewsBriefItem]:
    """Re-rank daily news items specifically for the podcast's target persona BEFORE deep enrichment & writing."""
    if not news_items:
        return []
    scored = []
    for idx, item in enumerate(news_items):
        sc, reasons = score_news_item_for_audience(item, audience)
        scored.append((sc, -idx, item, reasons))
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    logger.info(
        "Persona A news re-ranking (top 6 for podcast): %s",
        " | ".join(f"#{i + 1}({sc:+.1f}) {it.headline[:24]}" for i, (sc, _, it, _) in enumerate(scored[:6])),
    )
    return [it for _, _, it, _ in scored]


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


def audit_podcast_script(
    episode_title: str,
    segments: list[PodcastSegment],
    *,
    max_unfamiliar_terms: int = 1,
) -> dict[str, Any]:
    """Deterministic《声动早咖啡》+ Persona A commuter quality & density scorecard for automated critic gating."""
    full = "".join(s.text for s in segments)
    n = max(1, len(full))
    sents = [x.strip() for x in re.split(r"[。？！?!]+", full) if len(x.strip()) >= 2]
    avg_sent = round(sum(len(x) for x in sents) / max(1, len(sents)), 1)
    nums = re.findall(
        r"(?:\d+(?:\.\d+)?%?|[一二三四五六七八九十百千万亿两]+(?:年|月|日|号|个|家|成|倍|元|美元|亿元|万元|万|亿|%|分|小时|分钟|天|周|次|条|款|种|座|毫秒))",
        full,
    )
    logic_hits = re.findall(
        r"(因为|原因|背后|不过|但是|其实|一方面|另一方面|同时|数据|根据|财报|显示|相比|对比|不仅|而是|比如|例如)",
        full,
    )
    source_hits = re.findall(r"(根据|报道|显示|指出|分析认为|访谈|表示|披露|提到|透露|社区)", full)
    cliche_hits = re.findall(r"(想象一下|就好比|分明是|你品品|滑跪|肌肉记忆|擦屁股|翻抽屉|老王)", full)
    summary_speak_hits = AI_SUMMARY_SPEAK_RE.findall(full)
    jargon_hits = sorted({m.group(0) for m in COMMUTER_JARGON_RE.finditer(full)})
    thin_segs = [s.segment_id for s in segments if s.segment_id != "04_outro" and len(s.text) < 115]
    academic_title = bool(ACADEMIC_TITLE_REDFLAG_RE.search(episode_title))

    issues: list[str] = []
    if academic_title:
        issues.append("title_too_academic")
    if len(cliche_hits) > 0:
        issues.append(f"cliches_found:{len(cliche_hits)}")
    if len(summary_speak_hits) >= 2:
        issues.append(f"ai_summary_speak:{len(summary_speak_hits)}")
    if len(jargon_hits) > max_unfamiliar_terms:
        issues.append(f"unexplained_jargon:{len(jargon_hits)}")
    if len(logic_hits) / (n / 1000.0) < 4.8:
        issues.append("low_logic_density")
    if len(source_hits) < 7:
        issues.append("low_source_attribution")
    if len(thin_segs) > 2:
        issues.append(f"thin_segments:{len(thin_segs)}")
    if n < 2400:
        issues.append("total_chars_too_short")

    return {
        "total_chars": n,
        "segment_count": len(segments),
        "avg_sentence_chars": avg_sent,
        "fact_count": len(nums),
        "fact_density_per_1k": round(len(nums) / (n / 1000.0), 1),
        "logic_count": len(logic_hits),
        "logic_density_per_1k": round(len(logic_hits) / (n / 1000.0), 1),
        "source_attributions": len(source_hits),
        "cliche_count": len(cliche_hits),
        "summary_speak_count": len(summary_speak_hits),
        "unexplained_jargon": jargon_hits,
        "academic_title_flag": academic_title,
        "thin_segments": thin_segs,
        "passed": len(issues) == 0,
        "issues": issues,
    }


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


def _format_news_pool(
    ranked_news: list[NewsBriefItem],
    secondary_entries: list[CuratedEntry],
    enriched_news: dict[int, dict[str, Any]] | None = None,
    audience: PodcastAudienceConfig | None = None,
) -> str:
    """Build a Persona-A-ordered deep-sourced candidate pool (article body paragraphs + HN comments + 14-day callbacks)."""
    lines: list[str] = []
    enriched_news = enriched_news or {}
    if ranked_news:
        lines.append(
            "【今日一手新闻动态（已按「画像 A：科技与互联网泛职场通勤族」相关度从高到低重排，前 6 条已附原文关键段落、社区热评与跨期记忆）】"
        )
        for i, ni in enumerate(ranked_news[:8], start=1):
            src = ni.source_name or ni.heat_label or "一手报道"
            heat = f"（热度：{ni.heat_label}）" if ni.heat_label else ""
            sc, reasons = score_news_item_for_audience(ni, audience)
            tag = f" [受众匹配分 {sc:+.1f}: {' '.join(reasons[:3])}]" if reasons else ""
            lines.append(f"N{i}. {ni.headline} | 信源：{src}{heat}{tag}\n    简讯：{ni.summary}")
            extra = enriched_news.get(i)
            if extra:
                if extra.get("excerpt"):
                    lines.append(f"    原文核心细节：{extra['excerpt']}")
                if extra.get("hn_comments"):
                    lines.append("    社区一线真实讨论：" + " ; ".join(extra["hn_comments"][:2]))
                if extra.get("memory"):
                    lines.append("    本节目过去 14 天跨期记忆：" + " ; ".join(extra["memory"][:2]))
    if secondary_entries:
        # Only expose non-academic secondary entries as backup briefs so abstract theory doesn't leak into news
        usable_secondary = [
            e
            for e in secondary_entries[:3]
            if not ACADEMIC_THEORY_RE.search(f"{e.zh_title} {e.original_title} {e.one_line_thesis}")
        ]
        if usable_secondary:
            lines.append("\n【今日精选深度动态（仅作备选，优先从上方 N1–N6 里挑大众体感最强的 4 条）】")
            for j, e in enumerate(usable_secondary, start=1):
                brief = _format_entry_full_material(e, max_chars=750)
                lines.append(f"E{j}. {brief}")
    return "\n".join(lines)


def _extract_segments(
    raw: dict[str, Any],
    key: str = "segments",
    *,
    jargon_map: dict[str, str] | None = None,
) -> list[str]:
    vals = raw.get(key)
    if not isinstance(vals, list):
        return []
    out: list[str] = []
    for v in vals:
        if isinstance(v, dict):
            txt = scrub_spoken_text(str(v.get("text") or ""), jargon_map=jargon_map)
        else:
            txt = scrub_spoken_text(str(v), jargon_map=jargon_map)
        if len(txt) >= 30:
            out.append(txt)
    return out


def _pick_deep_dive_and_news(
    digest: DailyDigest,
    audience: PodcastAudienceConfig | None = None,
) -> tuple[CuratedEntry | None, CuratedEntry | None, list[CuratedEntry]]:
    """Select 1 single broad-appeal commercial/product/founder protagonist for the 8-segment Deep Dive
    (aligned with Persona A: heavily boosting consumer/product/workplace relevance & demoting academic/dev-plumbing)."""
    aud = audience or PodcastAudienceConfig()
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
        blob = f"{e.zh_title} {e.original_title} {e.source_name} {e.one_line_thesis}"
        if e.track == "thought_founder":
            score += 1.0
        elif e.track == "agent_coding":
            score += 0.2
        if e.study_dossier and len(e.study_dossier.deep_modules) >= 3:
            score += 0.5
        if COMMERCIAL_PROTAGONIST_RE.search(blob):
            score += 1.2
        for pat in aud.boost_signals:
            if re.search(pat, blob, flags=re.IGNORECASE):
                score += 0.5
        for pat in aud.demote_signals:
            if re.search(pat, blob, flags=re.IGNORECASE):
                score -= 1.2
        # Strongly demote pure academic theory / representation philosophy in favor of commercial/founder stories
        if ACADEMIC_THEORY_RE.search(blob):
            score -= 2.5
        return score

    candidates.sort(key=_protagonist_rank, reverse=True)
    protagonist = candidates[0]
    secondary = candidates[1:]
    logger.info(
        "Podcast Deep-Dive protagonist selected (%s): [%s] %s (source=%s, rank_score=%.2f)",
        aud.persona_id,
        protagonist.track,
        protagonist.zh_title,
        protagonist.source_name,
        _protagonist_rank(protagonist),
    )
    return news_entry, protagonist, secondary


def _critic_polish_script(
    ep_title: str,
    ep_summary: str,
    listener_question: str,
    segments: list[PodcastSegment],
    audit: dict[str, Any],
    llm: UnifiedLLMClient,
    *,
    jargon_map: dict[str, str] | None = None,
) -> tuple[str, str, str, list[PodcastSegment]]:
    """Targeted 1-round Editorial Critic pass: fixes ONLY flagged title/cliché/jargon/thin issues without wasting tokens."""
    issues = audit.get("issues") or []
    if not issues:
        return ep_title, ep_summary, listener_question, segments

    logger.info("Editorial Critic triggered on issues=%s; running 1 targeted polish pass...", issues)
    needs_title = "title_too_academic" in issues
    flagged_ids: set[str] = set(audit.get("thin_segments") or [])
    for s in segments:
        if (
            re.search(r"(想象一下|就好比|分明是|你品品|滑跪|肌肉记忆|擦屁股|翻抽屉|老王)", s.text)
            or AI_SUMMARY_SPEAK_RE.search(s.text)
            or COMMUTER_JARGON_RE.search(s.text)
        ):
            flagged_ids.add(s.segment_id)

    # Cap targeted rewrite to at most 4 flagged segments so local LLM stays fast & focused
    target_segs = [s for s in segments if s.segment_id in flagged_ids][:4]
    if not needs_title and not target_segs:
        return ep_title, ep_summary, listener_question, segments

    seg_payload = "\n".join(f"- {s.segment_id} ({len(s.text)}字): {s.text}" for s in target_segs)
    critic_prompt = (
        "你是《AI早高峰》的终审主编。请针对下方初稿被质检拦截的问题做**精准微调**（绝不编造任何新事实，只改表达、补足因果逻辑、把生涩术语换成通勤族秒懂的大白话）：\n"
        f"- 触发问题：{', '.join(issues)}\n"
        f"- 当前单集标题：{ep_title}\n"
        f"- 当前单集简介：{ep_summary}\n"
        f"- 当前互动提问：{listener_question}\n"
        + (f"- 需打磨段落：\n{seg_payload}\n" if target_segs else "")
        + "\n要求：\n"
        "1. 若标题偏学术/平淡，重写成一个像《声动早咖啡》一样有具体主角、反差事实、互联网职场人一眼想点的标题（22–34 字，零感叹号）；\n"
        "2. 对每个需打磨段落，严格重写到 155–195 字，消除油腻套话和工程师黑话，加强「因为 / 不过 / 相比之下 / 背后原因」的因果推进；\n"
        '3. 返回严格 JSON：{"episode_title": "...", "episode_summary": "...", "listener_question": "...", "rewritten_segments": {"segment_id": "改写后文本"}}'
    )
    try:
        res = llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=critic_prompt, temperature=0.25)
        new_title = scrub_spoken_text(str(res.get("episode_title") or ep_title), jargon_map=jargon_map)[:60]
        new_summary = scrub_spoken_text(str(res.get("episode_summary") or ep_summary), jargon_map=jargon_map)[:240]
        new_q = scrub_spoken_text(str(res.get("listener_question") or listener_question), jargon_map=jargon_map)[:120]
        rewrites = res.get("rewritten_segments") or {}
        new_segs: list[PodcastSegment] = []
        for s in segments:
            if isinstance(rewrites, dict) and s.segment_id in rewrites:
                cand = scrub_spoken_text(str(rewrites[s.segment_id] or ""), jargon_map=jargon_map)
                if len(cand) >= 90:
                    new_segs.append(s.model_copy(update={"text": cand}))
                    continue
            new_segs.append(s)
        return new_title or ep_title, new_summary or ep_summary, new_q or listener_question, new_segs
    except Exception as exc:
        logger.warning("Editorial Critic polish skipped due to error: %s", exc)
        return ep_title, ep_summary, listener_question, segments


def _persona_commuter_critic(
    ep_title: str,
    ep_summary: str,
    listener_question: str,
    segments: list[PodcastSegment],
    audience: PodcastAudienceConfig,
    llm: UnifiedLLMClient,
) -> tuple[str, str, str, list[PodcastSegment], dict[str, Any]]:
    """Virtual Target-Listener Blind Audit ('早高峰地铁30岁产品经理盲审团') + surgical rewrite pass."""
    report: dict[str, Any] = {
        "persona_id": audience.persona_id,
        "persona_name": audience.persona_name,
        "applied": False,
        "initial_score": None,
        "first_45s_drop_risk": "",
        "zone_out_segments": [],
        "unexplained_jargon": [],
        "one_sentence_takeaway": "",
        "rewritten_segment_ids": [],
    }
    if not audience.enable_persona_critic or not segments:
        return ep_title, ep_summary, listener_question, segments, report

    script_lines = "\n".join(f"[{s.segment_id}] {s.text}" for s in segments)
    review_prompt = (
        f"你正在早高峰通勤路上听《AI早高峰》这期草稿（{audience.who}；场景：{audience.listening_scenario}）。\n"
        f"单集标题：{ep_title}\n"
        f"单集简介：{ep_summary}\n"
        f"结尾互动提问：{listener_question}\n\n"
        f"完整脚本：\n{script_lines}\n\n"
        "请站在真实通勤听众立场严格挑刺，输出严格 JSON：\n"
        '{"commuter_score": 7.8, "first_45s_drop_risk": "如果前45秒略平淡或像新闻联播写具体问题，否则空字符串", '
        '"zone_out_segments": ["最容易走神或感觉离自己太远的segment_id，最多4个"], '
        '"unexplained_jargon": ["靠耳朵听不懂且没解释透的黑话或缩写，没有就空数组"], '
        '"one_sentence_takeaway": "听完能顺口分享给同事的1句社交货币结论（25-55字）", '
        '"title_feedback": "如果标题不够勾通勤族点开写具体建议，否则空字符串", '
        '"segment_notes": {"segment_id": "一句具体修改建议，如换成什么生活对比或删去什么废话"}}'
    )
    try:
        review = llm.complete_json(
            system_prompt=PERSONA_CRITIC_SYSTEM_PROMPT,
            user_prompt=review_prompt,
            temperature=0.25,
        )
    except Exception as exc:
        logger.warning("Virtual Persona Critic blind review skipped due to error: %s", exc)
        return ep_title, ep_summary, listener_question, segments, report

    try:
        commuter_score = float(review.get("commuter_score") or 8.0)
    except (TypeError, ValueError):
        commuter_score = 8.0
    drop_risk = str(review.get("first_45s_drop_risk") or "").strip()
    title_fb = str(review.get("title_feedback") or "").strip()
    takeaway = scrub_spoken_text(str(review.get("one_sentence_takeaway") or ""), jargon_map=audience.jargon_plain_map)
    raw_zone = review.get("zone_out_segments") if isinstance(review.get("zone_out_segments"), list) else []
    raw_jargon = review.get("unexplained_jargon") if isinstance(review.get("unexplained_jargon"), list) else []
    seg_notes = review.get("segment_notes") if isinstance(review.get("segment_notes"), dict) else {}

    valid_ids = {s.segment_id for s in segments}
    zone_ids = [str(x).strip() for x in raw_zone if str(x).strip() in valid_ids][:4]
    jargon_list = [str(x).strip() for x in raw_jargon if str(x).strip()][:6]

    report.update(
        {
            "initial_score": round(commuter_score, 2),
            "first_45s_drop_risk": drop_risk[:140],
            "zone_out_segments": zone_ids,
            "unexplained_jargon": jargon_list,
            "one_sentence_takeaway": takeaway[:100],
        }
    )

    logger.info(
        "Persona A Blind Review (%s): score=%.1f/10 | drop_risk=%s | zone_out=%s | jargon=%s | takeaway=%s",
        audience.persona_name,
        commuter_score,
        bool(drop_risk),
        zone_ids,
        jargon_list,
        takeaway[:45],
    )

    # Decide which segments genuinely need surgical commuter polish (at most 5 segments)
    flagged_order: list[str] = []
    if drop_risk and "01_intro_1" in valid_ids:
        flagged_order.append("01_intro_1")
    for sid in zone_ids:
        if sid not in flagged_order:
            flagged_order.append(sid)
    for sid in seg_notes:
        sid_s = str(sid).strip()
        if sid_s in valid_ids and sid_s not in flagged_order:
            flagged_order.append(sid_s)
    if jargon_list:
        for s in segments:
            if any(j.lower() in s.text.lower() for j in jargon_list) and s.segment_id not in flagged_order:
                flagged_order.append(s.segment_id)

    needs_rewrite = (
        commuter_score < audience.persona_critic_min_score
        or bool(drop_risk)
        or bool(zone_ids)
        or len(jargon_list) > audience.max_unfamiliar_terms_per_episode
        or bool(title_fb)
    )
    target_ids = flagged_order[:5]
    if not needs_rewrite or (not target_ids and not title_fb):
        return ep_title, ep_summary, listener_question, segments, report

    target_segs = [s for s in segments if s.segment_id in set(target_ids)]
    intro2_ctx = next((s.text for s in segments if s.segment_id == "01_intro_2"), "")
    seg_block = "\n".join(
        f"- [{s.segment_id}]（原 {len(s.text)} 字）"
        + (f"【听众吐槽：{seg_notes.get(s.segment_id, '')}】" if seg_notes.get(s.segment_id) else "")
        + f"\n  原文：{s.text}"
        for s in target_segs
    )
    rewrite_prompt = (
        "你是《AI早高峰》主编。刚才我们的「虚拟早高峰通勤听众（30 岁互联网产品经理）」盲听完草稿后给出了真实吐槽，请只针对被点名的部分做**精准听感手术**：\n"
        f"- 通勤评分：{commuter_score:.1f}/10\n"
        + (f"- 标题吐槽：{title_fb}\n" if title_fb else "")
        + (f"- 前 45 秒跳出风险：{drop_risk}\n" if drop_risk else "")
        + (f"- 听众没听懂的黑话：{', '.join(jargon_list)}\n" if jargon_list else "")
        + f"- 当前单集标题：{ep_title}\n"
        f"- 当前单集简介：{ep_summary}\n"
        f"- 当前互动提问：{listener_question}\n"
        + (f"- （参考用，请勿重复其中例子）01_intro_2 原文：{intro2_ctx}\n" if ("01_intro_1" in target_ids and intro2_ctx) else "")
        + "\n"
        + (f"需要动手术的段落：\n{seg_block}\n\n" if target_segs else "")
        + "手术铁律（必须全部遵守）：\n"
        "1. **零编造红线**：100% 保留原段落里所有真实公司、数字、时间与一手信源，绝不凭空新增任何原文没有的数据或案例！\n"
        "2. **彻底大白话减负**：把被点名的黑话和抽象词全部换成普通互联网产品/运营一听就懂的日常人话或类比（全篇陌生英文术语 ≤ 1 个）；\n"
        "3. **抓回走神耳朵**：如果 `01_intro_1` 被点名，**必须保留「早上好，今天是X月X号，这里是 AI早高峰」的节目开场问候**，只预告上半场最抓人的 2 条动态，**绝不要和 `01_intro_2` 重复下半场内容，也不要把「在这之前，我们先来关注几条动态」写到 `01_intro_1` 里**；如果中段被点名，加入自然的转折抓手并点清「这对普通人/国内职场体验意味着什么」，绝不要出现「到公司茶水间你可以说」这种生硬元指令话术；\n"
        "4. 每段重写严格保持 **155–205 个汉字**，零感叹号，保留原有章节衔接句（如第 4 条快讯结尾的「下面进入今天的早高峰深聊」不可删），开场和标题严禁堆砌不知名人名；\n"
        '5. 返回严格 JSON：{"episode_title": "...", "episode_summary": "...", "listener_question": "...", "rewritten_segments": {"segment_id": "手术后新文本"}}'
    )
    try:
        res = llm.complete_json(
            system_prompt=PODCAST_WRITER_SYSTEM_PROMPT,
            user_prompt=rewrite_prompt,
            temperature=0.25,
        )
        new_title = scrub_spoken_text(str(res.get("episode_title") or ep_title), jargon_map=audience.jargon_plain_map)[:60]
        new_summary = scrub_spoken_text(str(res.get("episode_summary") or ep_summary), jargon_map=audience.jargon_plain_map)[:240]
        new_q = scrub_spoken_text(str(res.get("listener_question") or listener_question), jargon_map=audience.jargon_plain_map)[:120]
        rewrites = res.get("rewritten_segments") or {}
        new_segs: list[PodcastSegment] = []
        rewritten_ids: list[str] = []
        for s in segments:
            if isinstance(rewrites, dict) and s.segment_id in rewrites:
                cand = scrub_spoken_text(str(rewrites[s.segment_id] or ""), jargon_map=audience.jargon_plain_map)
                if len(cand) >= 95:
                    # Preserve iconic morning show greeting if 01_intro_1 was rewritten
                    if s.segment_id == "01_intro_1" and "早上好" not in cand:
                        m_greet = re.match(r"^(早上好[^。？！?!]{4,35}[。])", s.text)
                        greet = m_greet.group(1) if m_greet else "早上好，这里是 AI早高峰。"
                        cand = f"{greet}{cand}"
                    # Preserve lower-half transition anchor ONLY if this was a news segment (never on 01_intro_1!)
                    if s.segment_id.startswith("02_news_") and DEEP_DIVE_SECTION_NAME in s.text and DEEP_DIVE_SECTION_NAME not in cand:
                        cand = cand.rstrip("。") + f"。以上就是今天的新闻速览，下面进入今天的{DEEP_DIVE_SECTION_NAME}。"
                    new_segs.append(s.model_copy(update={"text": cand}))
                    rewritten_ids.append(s.segment_id)
                    continue
            new_segs.append(s)

        report["applied"] = bool(rewritten_ids or (new_title and new_title != ep_title))
        report["rewritten_segment_ids"] = rewritten_ids
        logger.info(
            "Persona A Surgical Rewrite complete: %d segments polished (%s) | title_changed=%s",
            len(rewritten_ids),
            ", ".join(rewritten_ids) or "none",
            new_title != ep_title,
        )
        return new_title or ep_title, new_summary or ep_summary, new_q or listener_question, new_segs, report
    except Exception as exc:
        logger.warning("Persona A Surgical Rewrite skipped due to error: %s", exc)
        return ep_title, ep_summary, listener_question, segments, report


def generate_podcast_script_bundle(
    digest: DailyDigest,
    config: RuntimeConfig,
    llm: UnifiedLLMClient,
    *,
    editor_llm: UnifiedLLMClient | None = None,
    enable_web_enrichment: bool = True,
) -> PodcastScriptBundle:
    """Generate a Persona-A commuter《声动早咖啡》-architecture morning podcast (~3,300-3,650 chars, ~10-11.5 min)
    with decoupled audience topic scoring, deep article + HN comment enrichment, 14-day episode memory,
    optional hybrid flagship editor, deterministic Critic, and Virtual Commuter Persona Critic."""
    writer_llm = editor_llm or llm
    audience = config.profile.podcast.audience
    jargon_map = audience.jargon_plain_map
    show_title = config.profile.podcast.title.split("·")[0].strip()
    date_spoken = digest.date
    m_date = re.match(r"(\d{4})-(\d{2})-(\d{2})", digest.date)
    if m_date:
        date_spoken = f"{int(m_date.group(2))}月{int(m_date.group(3))}号"

    news_entry, protagonist, secondary = _pick_deep_dive_and_news(digest, audience=audience)

    # Decouple podcast news order from R&D blog order BEFORE deep enrichment so top commuter stories get full bodies!
    ranked_news: list[NewsBriefItem] = (
        rank_news_items_for_audience(news_entry.news_items, audience=audience)
        if (news_entry and news_entry.news_items)
        else []
    )

    # Decide 「早高峰深聊」 mode: if today's long-form interview is NOT a household/mainstream protagonist AND
    # today's news contains a blockbuster 2-3 story Persona A cluster (e.g. privacy crisis / AI shakeout),
    # promote the news cluster to 「早高峰深聊」 and keep remaining stories for the Upper Half (zero overlap!).
    news_cluster = detect_news_deep_dive_cluster(ranked_news, audience=audience)
    use_news_cluster = (
        news_cluster is not None
        and news_cluster.score >= 9.0
        and (protagonist is None or not is_household_mainstream_protagonist(protagonist))
    )

    upper_news_items = list(ranked_news)
    deep_dive_mode = "long_form_protagonist"
    deep_dive_topic_hint = protagonist.zh_title if protagonist else ""
    cluster_material = ""
    enrichment_sources = 0

    if use_news_cluster and news_cluster is not None:
        deep_dive_mode = f"news_cluster:{news_cluster.theme_id}"
        deep_dive_topic_hint = news_cluster.theme_title
        cluster_urls = {it.url for it in news_cluster.items if it.url}
        cluster_headlines = {it.headline for it in news_cluster.items}
        upper_news_items = [
            it
            for it in ranked_news
            if (not it.url or it.url not in cluster_urls) and it.headline not in cluster_headlines
        ]
        # Keep the non-household interview available as a concise secondary candidate if Upper Half needs backup
        if protagonist is not None:
            secondary = [protagonist, *secondary]
        enriched_cluster: dict[int, dict[str, Any]] = {}
        if enable_web_enrichment:
            enriched_cluster = enrich_news_items_deep(
                news_cluster.items,
                config.state_dir,
                digest.date,
                max_items=len(news_cluster.items),
            )
            enrichment_sources += len(enriched_cluster)
        cluster_material = _format_news_cluster_material(news_cluster, enriched_cluster)
        logger.info(
            "「早高峰深聊」promoted NEWS CLUSTER [%s] (%d stories, score=%.1f) over non-household interview (%s)",
            news_cluster.theme_title,
            len(news_cluster.items),
            news_cluster.score,
            protagonist.zh_title[:28] if protagonist else "none",
        )

    # Deep-source top 6 Upper Half Persona-A-ranked news items (real article bodies + HN comments + 14-day memory)
    enriched_news: dict[int, dict[str, Any]] = {}
    if enable_web_enrichment and upper_news_items:
        enriched_news = enrich_news_items_deep(
            upper_news_items,
            config.state_dir,
            digest.date,
            max_items=6,
        )
        enrichment_sources += len(enriched_news)
    news_pool = _format_news_pool(upper_news_items, secondary, enriched_news=enriched_news, audience=audience)

    # Multi-source commercial/competitor/community + 14-day memory enrichment when using a long-form protagonist
    enrichment_block = ""
    if not use_news_cluster and protagonist and enable_web_enrichment:
        brief = enrich_protagonist_context(protagonist, digest, state_dir=config.state_dir)
        enrichment_block = brief.render_prompt_block(max_chars=1800)
        enrichment_sources += brief.total_sources

    # ------------------------------------------------------------------
    # Step 1: Upper Half — 4 High-Density Persona-A News Briefs (2 LLM calls x 2 items, ~340-380 chars each)
    # ------------------------------------------------------------------
    logger.info("Podcast Script [1/5]: Upper Half News Briefs 1–2 (broadcast news three-elements format)...")
    p_news_a = (
        f"今天是 {digest.date}（{date_spoken}）。写《AI早高峰》上半场的新闻速览板块，面向「{audience.persona_name}（{audience.who}）」，"
        "优先从下方**受众匹配分最高的前几条动态（N1–N4）**里选出 **最贴近职场人日常产品、行业洗牌、大厂商业格局的 2 条新闻**"
        + (f"（下半场「{DEEP_DIVE_SECTION_NAME}」将专门深聊「{deep_dive_topic_hint}」，上半场快讯绝对不要撞车）" if deep_dive_topic_hint else "")
        + "。\n"
        "必须像专业商业新闻播报一样干净、有条理、有一点趣味，绝不杂乱！每条新闻写成 **2 个连续语音段**（每段严格 145–175 字，合起来每条 **300–340 字**）：\n"
        "- **第 1 段（结果导向标题句 + 新闻三要素）**：第 1 条以「第一条，」开头、第 2 条以「第二条，」开头，紧跟一句 **10–18 字结果导向新闻标题句**（明确说清「谁干了什么、达到什么结果」，例如「xAI 发布 Grok 5，工程基准测试超越公开主流模型。」），然后再立刻展开 **一手信源 + 何时 + 何人/公司 + 何事与关键数字**（今天已是 "
        f"{digest.date}，已经生效的新规不要说成「明年生效」；绝不说「多州」，必须说「美国多个州」；每条最多提 2–3 个大众熟悉品牌，不堆生僻人名）；\n"
        "- **第 2 段（简明背景 + 1 个有意思的细节或客观影响）**：紧扣同一件事补充具体原文细节或 1 句好懂的生活/职场参照，克制有趣但**不要乱插无关吐槽、不要硬塞多个话题、不要说教**；若命中同一家公司的 14 天跨期记忆最多自然带一句（整期快讯最多用一次跨期回顾）！\n"
        "严禁编造素材以外的任何数字、公司或事件！严禁工程师黑话与感叹号！严禁出现「轻解读」三字！\n\n"
        f"素材：\n{news_pool[:6000]}\n\n"
        '返回严格 JSON：{"item1_topic": "8-14字主题名", "item1_segments": ["段1", "段2"], "item2_topic": "8-14字主题名", "item2_segments": ["段1", "段2"]}'
    )
    res_na = writer_llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_news_a, temperature=0.3)
    n1_topic = scrub_spoken_text(str(res_na.get("item1_topic") or "热点动态一"), jargon_map=jargon_map)
    n2_topic = scrub_spoken_text(str(res_na.get("item2_topic") or "热点动态二"), jargon_map=jargon_map)
    n1_segs = _extract_segments(res_na, "item1_segments", jargon_map=jargon_map)[:2]
    n2_segs = _extract_segments(res_na, "item2_segments", jargon_map=jargon_map)[:2]

    used_callback_already = bool(re.search(r"(熟悉节目|前几天我们刚聊过|一月初我们刚聊过|去年年底我们聊过)", "".join(n1_segs + n2_segs)))
    logger.info("Podcast Script [2/5]: Upper Half News Briefs 3–4...")
    p_news_b = (
        f"今天是 {digest.date}（{date_spoken}）。继续写《AI早高峰》上半场的 **第 3 条和第 4 条**新闻（绝对不要重复前面已写过的「{n1_topic}」和「{n2_topic}」"
        + (f"，也不要和下半场「{DEEP_DIVE_SECTION_NAME}」的「{deep_dive_topic_hint}」重复" if deep_dive_topic_hint else "")
        + "）。优先从剩余的 N1–N6 高分大众消费/商业/法规/反差动态里挑，避开底层开发工具。\n"
        "同样像干净利落的商业新闻播报，每条新闻写成 **2 个连续语音段**（每段严格 145–175 字，每条合起来 **300–340 字**）：\n"
        f"- **第 1 段（结果导向标题句 + 新闻三要素）**：第 3 条以「第三条，」开头、第 4 条以「第四条，」开头，先给一句 **10–18 字结果导向新闻标题句**（直接说清「谁做了什么、结果如何」），再立刻展开 **一手信源 + 何时 + 何人/公司 + 核心事件与数字**（今天已是 {digest.date}，绝不说「多州」，必须说「美国多个州」）；\n"
        "- **第 2 段（背景细节 + 客观影响）**：紧扣同一件事补充具体原文细节（注意英文 100T 是一百万亿不是一千亿）与 1 句对普通产品/职场人的影响，干净收束，严禁写空洞 AI 总结体！"
        + (
            "前面两条已经用过一次跨期回顾，**这两条严禁再出现「熟悉节目的听众」或往期回顾句式**！\n"
            if used_callback_already
            else "不要重复「熟悉节目的听众可能还有印象」套话！\n"
        )
        + f"- **特别要求**：第 4 条的第 2 段最后一句，必须自然过渡收尾：「以上就是今天的新闻速览，下面进入今天的{DEEP_DIVE_SECTION_NAME}。」（严禁说「轻解读」！）\n"
        "严禁编造素材以外的任何数字、公司或事件！严禁工程师黑话与感叹号！\n\n"
        f"素材：\n{news_pool[:6000]}\n\n"
        '返回严格 JSON：{"item3_topic": "8-14字主题名", "item3_segments": ["段1", "段2"], "item4_topic": "8-14字主题名", "item4_segments": ["段1", "段2"]}'
    )
    res_nb = writer_llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_news_b, temperature=0.3)
    n3_topic = scrub_spoken_text(str(res_nb.get("item3_topic") or "热点动态三"), jargon_map=jargon_map)
    n4_topic = scrub_spoken_text(str(res_nb.get("item4_topic") or "热点动态四"), jargon_map=jargon_map)
    n3_segs = _extract_segments(res_nb, "item3_segments", jargon_map=jargon_map)[:2]
    n4_segs = _extract_segments(res_nb, "item4_segments", jargon_map=jargon_map)[:2]

    # ------------------------------------------------------------------
    # Step 2: Lower Half — 「早高峰深聊」 (Promoted News Cluster OR Mainstream Protagonist, 2 x 4 segs = 8 segs)
    # ------------------------------------------------------------------
    deep_segs: list[str] = []
    deep_title = deep_dive_topic_hint[:20] if deep_dive_topic_hint else DEEP_DIVE_SECTION_NAME
    deep_hook_fact = ""
    full_mat = ""
    if use_news_cluster and cluster_material:
        full_mat = cluster_material
    elif protagonist:
        full_mat = _format_entry_full_material(protagonist, max_chars=3600)
        if enrichment_block:
            full_mat = f"{full_mat}\n\n{enrichment_block}"

    if full_mat:
        logger.info(
            "Podcast Script [3/5]: Lower Half 「%s」 Part A (mode=%s, +%d multi-source hits)...",
            DEEP_DIVE_SECTION_NAME,
            deep_dive_mode,
            enrichment_sources,
        )
        p_da = (
            f"现在进入下半场【{DEEP_DIVE_SECTION_NAME}】（写给早高峰通勤路上注意力 60% 的「{audience.persona_name}」：克制平实、数据扎实、剥洋葱递进、大白话讲透商业逻辑与身边产品体感；严禁出现「轻解读」三字）。\n"
            "开写前必须过「茶水间三刀」：① 紧紧咬住钱包/饭碗/每天用的产品/商业大瓜；② 留出早上 9:30 在公司茶水间能顺口聊给同事的硬核反差判断；③ 全程不堆砌普通人不认识的生僻外国人名。\n"
            "请围绕下方素材（绝不编造任何素材外的数字或事件），先写「早高峰深聊」的**前半部分（共 4 段，每段严格 175–205 字）**：\n"
            f"- 第 1 段（欢迎切入 + 职场人身边画面与反差）：自然说「欢迎来到今天的{DEEP_DIVE_SECTION_NAME}」，从上班族每天的真实场景切入，用具体数字和一手信源抛出最抓人的冲突事实；\n"
            "- 第 2 段（界定核心问题）：顺着反差往下挖，交代为什么这不是孤立意外而是行业共性问题，引出核心设问；\n"
            "- 第 3 段（清晰路标「第一点」/「原因之一」）：展开第一个核心维度或关键案例，讲透具体数字、时间跨度、原话与一手信源；\n"
            "- 第 4 段（深化第一层机制）：补充具体细节或社区真实追问，加一个轻快的听觉微转折，让听众听出「原来如此」的恍然感（注意：不要提前写总结性的反面例外，留到第 8 段集中展开）。\n"
            "铁律：100% 忠于下方素材，严禁编造数字或挪用无关公司！严禁感叹号和油腻网文词！\n\n"
            f"今日「{DEEP_DIVE_SECTION_NAME}」素材：\n{full_mat}\n\n"
            '返回严格 JSON：{"chapter_title": "10–18字有商业/产品吸引力的深聊标题（拒绝学术腔、不堆生僻人名）", "hook_question": "一句话反差悬念问题（给开场预告用，不出现生僻人名）", "segments": ["段1", "段2", "段3", "段4"]}'
        )
        res_da = writer_llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_da, temperature=0.3)
        deep_title = scrub_spoken_text(str(res_da.get("chapter_title") or deep_title), jargon_map=jargon_map)
        deep_hook_fact = scrub_spoken_text(str(res_da.get("hook_question") or ""), jargon_map=jargon_map)
        part_a = _extract_segments(res_da, jargon_map=jargon_map)[:4]

        logger.info("Podcast Script [4/5]: Lower Half 「%s」 Part B (Pillar 2 + Pillar 3 + Counter-Perspective)...", DEEP_DIVE_SECTION_NAME)
        a_summary = "\n".join(f"- 已讲第{i}段：{t}" for i, t in enumerate(part_a, 1))
        p_db = (
            f"紧接刚才「{DEEP_DIVE_SECTION_NAME}」《{deep_title}》的前 4 段，继续写**后半部分（共 4 段，每段严格 170–205 字，绝不超过 215 字）**。严禁重复前 4 段已经讲过的任何案例、数字或原话！严禁出现「轻解读」三字！\n"
            f"前 4 段已讲完整正文：\n{a_summary}\n\n"
            "请按剥洋葱递进节奏完成这 4 段（面向早高峰通勤的科技/互联网职场人，全程说人话、零黑话）：\n"
            "- 第 5 段（清晰路标「第二点」/「原因之二」）：切入第二个核心事件、商业机制或产品取舍，用素材里的具体事实、数字与生活化大白话讲透；\n"
            "- 第 6 段（深化第二层影响）：讲清这件事如何改变了用户信任、团队边界或行业竞争格局，带出素材中鲜活的真实细节，给听众留下早上到公司茶水间能随口转述给同事的洞察；\n"
            "- 第 7 段（清晰路标「第三点」/「更深一层」）：展开第三个别人容易忽略的深层结构原因、商业激励或跨期连续脉络；\n"
            "- 第 8 段（必须补齐「不过，也有客观的另一面/实操提醒」+ 国内职场/产品体感落点）：冷静点出反面视角、权衡成本或厂商现实难处（绝不编造数字），最后用 1–2 句自然拉回国内上班族每天用 AI 录音笔、会议纪要、对话助手或云端工具的现实体验与自保建议，彻底消灭广告感与隔层纱感！\n"
            "铁律：100% 忠于下方素材，严禁编造素材里不存在的数字和故事！严禁感叹号和油腻抖机灵！\n\n"
            f"今日「{DEEP_DIVE_SECTION_NAME}」素材：\n{full_mat}\n\n"
            '返回严格 JSON：{"segments": ["段5", "段6", "段7", "段8"]}'
        )
        res_db = writer_llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_db, temperature=0.3)
        part_b = _extract_segments(res_db, jargon_map=jargon_map)[:4]
        deep_segs = part_a + part_b

    # ------------------------------------------------------------------
    # Step 3: Opening Preview (2 segs) & Closing Everyday Question (1 seg) + Shownotes Comment Hook
    # ------------------------------------------------------------------
    logger.info("Podcast Script [5/5]: Opening Preview, Shownotes Comment Hook & Episode Metadata...")
    recap = (
        f"上半场 4 条快讯主题：{n1_topic}；{n2_topic}；{n3_topic}；{n4_topic}\n"
        f"快讯1开头：{(n1_segs[0] if n1_segs else '')[:90]}\n"
        f"快讯2开头：{(n2_segs[0] if n2_segs else '')[:90]}\n"
        f"下半场「{DEEP_DIVE_SECTION_NAME}」标题：{deep_title}\n"
        f"深聊悬念：{deep_hook_fact}\n"
        f"深聊开头：{(deep_segs[0] if deep_segs else '')[:140]}"
    )
    p_wrap = (
        f"节目名：{show_title}，日期：{date_spoken}，下半场栏目名：{DEEP_DIVE_SECTION_NAME}（严禁出现「轻解读」三字），核心听众：{audience.persona_name}（{audience.who}）。\n"
        f"本期已经写好的完整主体如下：\n{recap}\n\n"
        "请生成开场预告、结尾互动、Shownotes 评论钩子与单集元数据，输出严格 JSON（**铁律：标题、简介和开场两段里，严禁出现普通人不认识的生僻人名！只提大众耳熟能详的品牌、产品或顶级大人物**）：\n"
        "1. `episode_title`：给小宇宙和网站列表看的单集标题（22–34 字，克制、有信息量、带具体产品/公司反差，让早高峰职场人一眼想点，绝不偏学术、绝不堆生僻人名、零感叹号）；\n"
        f"2. `episode_summary`：2–3 句简洁精准的单集简介（75–125 字，交代今天「{DEEP_DIVE_SECTION_NAME}」的核心反差 + 顺带提及上半场会聊到哪几家公司/产品动态，严禁出现不知名人名）；\n"
        "3. `listener_question`：1–2 句放在小宇宙 Shownotes 开头的极低门槛互动提问（35–75 字，紧贴上班族日常用 AI 工具/录音笔/手机的真实体验，让人忍不住想在评论区回复）；\n"
        "4. `intro_segments`：开场白拆成 **2 段**（每段严格 120–155 字，极简清楚、绝不一次堆四五个无关事件让人发懵！严禁生僻人名、严禁书面缩写如「多州」）：\n"
        f"   - 第 1 段（节目结构 + 上半场极简提要）：亲切问候「早上好，今天是{date_spoken}，这里是 {show_title}」，一句话说明今天分「新闻速览」和「{DEEP_DIVE_SECTION_NAME}」两部分，上半场只挑 **最抓人的 2 个看点**简短预告，干净利落不啰嗦；\n"
        f"   - 第 2 段（下半场核心悬念 + 切入新闻）：用「而在下半场的{DEEP_DIVE_SECTION_NAME}里，咱们会重点聊聊……」抛出 1 个最贴近职场人的核心问题，最后干净收口：「在这之前，我们先进入今天的新闻速览。」绝不提前剧透答案；\n"
        "5. `outro_text`：片尾收束（严格 115–150 字！先口播抛出上面那个贴近日常的互动问题，再自然说明本期完整一手报道和深度文字讲义都已整理在 Shownotes 和网站里，最后温暖平稳告别：「好了，这就是今天的 AI早高峰，我们明天一早再见。」）。\n"
        "铁律：严禁感叹号，严禁念域名拼写，严禁鸡汤大道理，严禁出现「轻解读」三字，严禁编造素材里没有的事实！\n"
        '返回严格 JSON：{"episode_title": "...", "episode_summary": "...", "listener_question": "...", "intro_segments": ["开场1", "开场2"], "outro_text": "..."}'
    )
    res_wrap = writer_llm.complete_json(system_prompt=PODCAST_WRITER_SYSTEM_PROMPT, user_prompt=p_wrap, temperature=0.3)

    ep_title = scrub_spoken_text(str(res_wrap.get("episode_title") or f"{date_spoken} {deep_title}"), jargon_map=jargon_map)[:60]
    ep_summary = scrub_spoken_text(str(res_wrap.get("episode_summary") or digest.editorial_overview), jargon_map=jargon_map)[:240]
    listener_q = scrub_spoken_text(str(res_wrap.get("listener_question") or ""), jargon_map=jargon_map)[:120]
    intro_segs = _extract_segments(res_wrap, "intro_segments", jargon_map=jargon_map)[:2]
    if not intro_segs:
        intro_segs = [f"早上好，今天是{date_spoken}，这里是 {show_title}。欢迎和我们一起轻松同步全球 AI 商业与技术进展。"]
    outro_text = scrub_spoken_text(
        str(
            res_wrap.get("outro_text")
            or "本期聊到的原始报道和完整中文精读讲义，都已经整理在 Shownotes 和网站里了。好了，这就是今天的 AI早高峰，我们明天一早再见。"
        ),
        jargon_map=jargon_map,
    )

    # ------------------------------------------------------------------
    # Assemble Exact Morning Podcast Timeline (上半场速览 + 下半场「早高峰深聊」)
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
    active_news = [(tag, topic, list(segs)) for tag, topic, segs in news_blocks if segs]
    if active_news and deep_segs:
        last_txt = active_news[-1][2][-1]
        if DEEP_DIVE_SECTION_NAME not in last_txt:
            active_news[-1][2][-1] = (
                last_txt.rstrip("。") + f"。以上就是今天为你梳理的几条 AI 商业与科技动态，下面进入今天的{DEEP_DIVE_SECTION_NAME}。"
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
        if i == 1:
            cue = "bridge"
        elif i in (3, 5, 7):
            cue = "tick"
        else:
            cue = "none"
        all_segments.append(
            PodcastSegment(
                segment_id=f"03_deep_{i}",
                chapter_title=f"{DEEP_DIVE_SECTION_NAME} · {deep_title}" if i == 1 else "",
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

    # ------------------------------------------------------------------
    # Step 4: Deterministic Quantitative Audit + Targeted Editorial Critic
    # ------------------------------------------------------------------
    audit = audit_podcast_script(
        ep_title,
        all_segments,
        max_unfamiliar_terms=audience.max_unfamiliar_terms_per_episode,
    )
    audit["deep_dive_mode"] = deep_dive_mode
    audit["multi_source_enrichment_hits"] = enrichment_sources
    if not audit["passed"]:
        ep_title, ep_summary, listener_q, all_segments = _critic_polish_script(
            ep_title,
            ep_summary,
            listener_q,
            all_segments,
            audit,
            writer_llm,
            jargon_map=jargon_map,
        )
        audit = audit_podcast_script(
            ep_title,
            all_segments,
            max_unfamiliar_terms=audience.max_unfamiliar_terms_per_episode,
        )
        audit["deep_dive_mode"] = deep_dive_mode
        audit["multi_source_enrichment_hits"] = enrichment_sources
        audit["critic_polished"] = True
    else:
        audit["critic_polished"] = False

    # ------------------------------------------------------------------
    # Step 5: Virtual Target-Listener Blind Audit (Persona A Commuter Critic)
    # ------------------------------------------------------------------
    ep_title, ep_summary, listener_q, all_segments, persona_report = _persona_commuter_critic(
        ep_title,
        ep_summary,
        listener_q,
        all_segments,
        audience,
        writer_llm,
    )
    if persona_report.get("applied"):
        audit = audit_podcast_script(
            ep_title,
            all_segments,
            max_unfamiliar_terms=audience.max_unfamiliar_terms_per_episode,
        )
        audit["deep_dive_mode"] = deep_dive_mode
        audit["multi_source_enrichment_hits"] = enrichment_sources
        audit["critic_polished"] = True
    audit["persona_critic"] = persona_report

    logger.info(
        "Podcast script complete (Persona A + 声动早咖啡 + multi-source + commuter critic): "
        "%d segs, %d chars (est %.1f min) | facts=%.1f/1k logic=%.1f/1k sources=%d cliches=%d "
        "jargon=%d commuter=%.1f enrich=%d passed=%s | %s",
        len(all_segments),
        audit["total_chars"],
        audit["total_chars"] / 310.0,
        audit["fact_density_per_1k"],
        audit["logic_density_per_1k"],
        audit["source_attributions"],
        audit["cliche_count"],
        len(audit.get("unexplained_jargon") or []),
        float(persona_report.get("initial_score") or 0.0),
        enrichment_sources,
        audit["passed"],
        ep_title,
    )
    return PodcastScriptBundle(
        episode_title=ep_title,
        episode_summary=ep_summary,
        listener_question=listener_q,
        segments=all_segments,
        editorial_audit=audit,
    )


def generate_podcast_script(
    digest: DailyDigest,
    config: RuntimeConfig,
    llm: UnifiedLLMClient,
) -> tuple[str, str, list[PodcastSegment]]:
    """Backwards-compatible 3-tuple wrapper around generate_podcast_script_bundle."""
    bundle = generate_podcast_script_bundle(digest, config, llm)
    return bundle.episode_title, bundle.episode_summary, bundle.segments
