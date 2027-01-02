from __future__ import annotations

import logging
from pathlib import Path

from ai_signal.config import RuntimeConfig
from ai_signal.curation.llm_client import UnifiedLLMClient
from ai_signal.models import DailyDigest, PodcastEpisode

logger = logging.getLogger(__name__)

PROMO_SYSTEM_PROMPT = """你是中文头部科技播客《AI早高峰》的增长与内容分发编辑。
你的任务是把今天这期已经制作好的播客，改写成**克制、有信息量、零微商广告感、真实读者愿意点开和转发**的多平台冷启动推广文案包。
严格要求：
1. 所有事实与数字必须 100% 源自本期播客脚本，严禁编造夸大；
2. 禁止廉价标题党（「震惊！」「彻底炸裂」「必看！」），用具体反差事实、商业逻辑和生活体感吸引人；
3. 输出合法 JSON，字符串内部不要使用英文双引号 `"`。"""


def generate_and_write_promo_pack(
    digest: DailyDigest,
    episode: PodcastEpisode,
    config: RuntimeConfig,
    llm: UnifiedLLMClient | None = None,
) -> Path:
    """Generate daily Jike/X, Xiaohongshu 3-card, and WeChat Moments growth copy -> archive/YYYY-MM-DD-promo.md."""
    base_url = (config.site_base_url or config.profile.site.base_url or "https://blog.vinividivici.top").rstrip("/")
    xyz_url = "https://www.xiaoyuzhoufm.com/podcast/6b34ea5110606bdbf222df90"
    dur_label = f"{episode.duration_seconds // 60}分{episode.duration_seconds % 60:02d}秒"
    chapters_text = "\n".join(f"- {c.timestamp} {c.title}" for c in episode.chapters)
    script_excerpt = "\n".join(f"[{s.segment_id}] {s.text}" for s in episode.segments)[:3200]
    persona_meta = (episode.editorial_audit or {}).get("persona_critic") or {}
    takeaway = str(persona_meta.get("one_sentence_takeaway") or "").strip()

    jike_post = ""
    xhs_title = ""
    xhs_cards: list[str] = []
    xhs_caption = ""
    wechat_post = ""

    if llm is not None:
        user_prompt = (
            f"播客名：《AI早高峰》第 #{digest.issue_number:03d} 期（{digest.date}，时长 {dur_label}）\n"
            f"目标受众：26–38 岁科技与互联网泛职场通勤族（产品、运营、设计、投资、业务负责人）\n"
            f"单集标题：{episode.episode_title}\n"
            f"单集简介：{episode.summary}\n"
            + (f"通勤听众一句话社交货币：{takeaway}\n" if takeaway else "")
            + f"听众互动提问：{episode.listener_question}\n"
            f"时间轴：\n{chapters_text}\n\n"
            f"本期口播摘录：\n{script_excerpt}\n\n"
            "请生成三套渠道分发文案，返回严格 JSON（注意：节目下半场叫「早高峰深聊」，严禁出现「轻解读」三字，且文案不要堆砌普通人不认识的生僻外国人名）：\n"
            "1. `jike_post`：即刻 / X 动态版（160–240 字，开头一句反差事实勾住人 + 3 条极简看点 bullet + 结尾自然引导去小宇宙搜《AI早高峰》或看图文站）；\n"
            "2. `xhs_title`：小红书封面标题（14–20 字，克制但有强好奇心反差，适合职场人/科技爱好者）；\n"
            "3. `xhs_cards`：小红书 3 张极简大字图文卡片内容数组（每张 60–110 字：卡1=核心反差与痛点，卡2=3个核心干货结论，卡3=客观反面视角+互动提问）；\n"
            "4. `xhs_caption`：小红书正文（100–160 字，自然附 5 个精准话题标签如 #AI早高峰 #科技播客 #AI商业 #职场认知 #播客推荐）；\n"
            "5. `wechat_post`：朋友圈极简分享语（65–110 字，像给懂行朋友随手安利，克制真诚、零营销味）。\n"
            '返回格式：{"jike_post": "...", "xhs_title": "...", "xhs_cards": ["...", "...", "..."], "xhs_caption": "...", "wechat_post": "..."}'
        )
        try:
            res = llm.complete_json(system_prompt=PROMO_SYSTEM_PROMPT, user_prompt=user_prompt, temperature=0.35)
            jike_post = str(res.get("jike_post") or "").strip()
            xhs_title = str(res.get("xhs_title") or "").strip()
            raw_cards = res.get("xhs_cards")
            if isinstance(raw_cards, list):
                xhs_cards = [str(c).strip() for c in raw_cards if str(c).strip()][:3]
            xhs_caption = str(res.get("xhs_caption") or "").strip()
            wechat_post = str(res.get("wechat_post") or "").strip()
        except Exception as exc:
            logger.warning("Promo pack LLM generation failed, using deterministic fallback: %s", exc)

    # Clean deterministic fallback when LLM is unavailable
    if not jike_post:
        jike_post = (
            f"今早的《AI早高峰》（{dur_label}）更新了：{episode.episode_title}\n\n"
            f"{episode.summary}\n\n"
            f"{chapters_text}\n\n"
            f"🎧 小宇宙搜「AI早高峰」直达：{xyz_url}\n"
            f"📖 完整图文精读讲义：{base_url}"
        )
    if not xhs_title:
        xhs_title = episode.episode_title[:20]
    if not xhs_cards:
        xhs_cards = [
            f"【今日焦点】{episode.episode_title}\n{episode.summary}",
            f"【本期 10 分钟时间轴】\n{chapters_text}",
            f"【留给你一个小问题】\n{episode.listener_question or '你最近在工作里用 AI 遇到过哪些反常识的体验？'}\n小宇宙搜：AI早高峰",
        ]
    if not xhs_caption:
        xhs_caption = (
            f"每天早上 10 分钟，像喝早咖啡一样同步全球 AI 商业与产品变化。"
            f"今天聊了「{episode.episode_title}」。"
            f"{episode.listener_question}\n#AI早高峰 #科技播客 #AI商业 #通勤播客 #人工智能"
        )
    if not wechat_post:
        wechat_post = (
            f"今早这期《AI早高峰》（{dur_label}）聊了个挺反常识的事：{episode.episode_title}。"
            f"通勤路上刚好听完，小宇宙和网站都已更新。"
        )

    md_lines = [
        f"# 《AI早高峰》第 #{digest.issue_number:03d} 期 · 多平台冷启动导流文案包（{digest.date}）",
        "",
        f"- **单集标题**：{episode.episode_title}",
        f"- **时长**：{dur_label}",
        f"- **小宇宙主页**：{xyz_url}",
        f"- **网页精读站**：{base_url}",
        f"- **一句话社交货币**：{takeaway or '（见正文）'}",
        f"- **Shownotes 互动提问**：{episode.listener_question or '（见正文）'}",
        "",
        "---",
        "",
        "## 1. 即刻 / X 动态（直接复制发布）",
        "",
        jike_post,
        "",
        f"- 🎧 小宇宙收听：{xyz_url}",
        f"- 📖 完整文字精读与参考链接：{base_url}",
        "",
        "---",
        "",
        "## 2. 小红书 3 图卡片文案",
        "",
        f"**封面标题**：{xhs_title}",
        "",
    ]
    for idx, card in enumerate(xhs_cards, start=1):
        md_lines.extend([f"### 卡片 {idx}", "", card, ""])
    md_lines.extend(
        [
            "### 正文与标签",
            "",
            xhs_caption,
            "",
            "---",
            "",
            "## 3. 朋友圈极简推荐语",
            "",
            wechat_post,
            "",
            f"收听链接：{xyz_url}",
            "",
        ]
    )

    out_path = config.archive_dir / f"{digest.date}-promo.md"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text("\n".join(md_lines), encoding="utf-8")
    logger.info("Wrote daily growth promo pack -> %s", out_path)
    return out_path
