# AI Signal Daily · 每日 AI 研发养分精选

> **去新闻化、重底层原理与一线工程实战的每日 Top 10 AI 视频与播客策展系统**
> 线上阅读站：[`blog.vinividivici.top`](https://blog.vinividivici.top) · Atom 订阅：`/feed.xml` · RSS 2.0：`/rss.xml`

---

## 为什么做这个项目？

AI 行业每天充斥着大量噪音：「今天又发了新模型」「跑分第一」「震惊！XX 要凉了」「Top 10 AI 工具盘点」。这些信息半衰期只有 24 小时，消耗注意力却几乎不能沉淀为研发能力。

**AI Signal Daily** 专门面向一线 AI 研发者（AI Infra / Agent 工程 / 前沿研究），每天自动从全球最高信噪比的视频频道、深度播客与关键人物雷达中提取**完整字幕/逐字稿**，用严格校准的五维编审标尺过滤掉短期快讯与二手解说，最终呈现 **Top 10 真正值得投入 40–120 分钟吸收的研发养分**。

---

## 什么叫「高质量」？（编审宪法）

我们在 [`config/profile.yaml`](config/profile.yaml) 中将「高质量」定义为可量化、可审校的公式：

> **高质量 = 一手亲历者视角 × 底层机制与取舍深度 × 可迁移的研发养分 × 长半衰期（半年后仍成立）**

### 五维加权打分标尺（总分 ≥ 7.2 才可入选，低于底线宁缺毋滥）

| 维度 | 权重 | 核心拷问 | 高分标杆 | 低分/淘汰特征 |
| --- | :---: | --- | --- | --- |
| **研发养分** (`rd_nourishment`) | 28% | 是否讲清具体系统瓶颈、架构取舍、失败教训或可复用工程模式？ | 给出真实生产约束与数据（如 11,000 PR/月与 0.5% 回滚率的 Harness 护栏、GPU Copy Engine 零 SM 占用） | 概念堆砌、喊愿景口号、照念 README |
| **前沿深度** (`frontier_depth`) | 24% | 是否触及真正推进边界的研究成果、硬骨头或范式转向？ | 用 Lean 4 验证 AI 代码与 PTX 内核、Megakernel 编译器、RLVR 奖励黑客、实用可解释性 | 老生常谈的入门教程、泛泛科普 |
| **一手性与第一性原理** (`first_principles`) | 20% | 是否来自亲历者/核心作者本人的原创心智模型？ | 一线负责人、论文一作原片与原访谈（优先源头，淘汰二创解说） | 博主翻读通稿、搬运推文总结、情绪化站队 |
| **知识半衰期** (`longevity`) | 16% | 6 个月到 2 年后回看，核心洞察是否依然成立？ | 即使底层模型换代两轮，系统权衡与方法论依然成立 | 下周出新模型就过期的发版快讯/跑分/融资 |
| **信噪比密度** (`signal_density`) | 12% | 剔除寒暄、广告、公关辞令后的干货占比有多高？ | 每 10 分钟都有值得记笔记的细节与反共识洞见 | 2 小时播客里 70% 是客套、吹捧与八卦 |

### 一票否决红线（Hard Reject）
- 纯发版快讯、跑分播报、融资/股价点评、AI 圈八卦 CP 瓜；
- 二手搬运解读（如「我扒完 XX 的帖总结了 5 条」），永远优先追踪本人一手视频/播客；
- 浅层工具清单（Top 10 AI Tools）、副业变现课、短于 8 分钟的 Shorts / 宣传片。

---

## 系统架构（三层发现 × 两阶段字幕精筛）

```
Layer 1: 精选高信噪比频道与播客 (config/sources.yaml)
  ├─ YouTube Atom RSS（零配额，支持 @handle 自动解析并缓存 channel_id）
  └─ Podcast RSS（支持 Apple Podcast ID 自动解析 + Podcasting 2.0 字幕提取）
Layer 2: 关键人物与前沿议题动态雷达 (config/watchlist.yaml)
  ├─ 追踪大拿跨频道客座访谈（如 Lauren Tan/@poteto、Boris Cherny、Tri Dao、Neel Nanda、Hamel Husain 等）
  └─ 零 API Key 自动检索（Apple Podcasts Search API + yt-dlp / 可选 YouTube Data API）
Layer 3: 社区高赞音视频挖掘
  └─ Hacker News Algolia API（捕获未知小频道爆出的硬核讲座）
          │
          ▼
Stage 0: 零成本启发式门禁（跨平台去重、时长下限、反新闻正则、用户屏蔽词）
          │
          ▼
Stage 1: LLM 快速初筛（剔除新闻、宣传片、非 AI 泛聊）
          │
          ▼
字幕/逐字稿抓取 + 时间轴分层采样（覆盖开篇、5 段核心中段与结尾，不截断长视频后半段）
          │
          ▼
Stage 2: LLM 五维深度评测 & 中文研发导读提炼
          │
          ▼
滚动高分未读候选池（21 天保鲜）+ 三赛道多样性 Top 10 遴选（绝不凑数注水）
          │
          ▼
静态杂志风阅读站 (site/) + Atom/RSS 订阅 (feed.xml / rss.xml) + Markdown 归档 (archive/)
```

---

## 快速上线指南（GitHub Actions + `blog.vinividivici.top`）

### 第 1 步：配置 LLM API Key（任选一家，成本极低）

进入 GitHub 仓库 → **Settings → Secrets and variables → Actions**：

- 在 **Secrets** 中新增：
  - `LLM_API_KEY`：你的模型 API Key（推荐 **Gemini 2.5 Flash**、**DeepSeek**、**OpenAI**、**OpenRouter** 或 **Claude**）
  - （可选）`YOUTUBE_API_KEY`：如希望人物雷达使用官方 YouTube Data API v3，可填；不填也会自动回退到 `yt-dlp` + Apple Podcasts + HN 零 Key 发现。
- 在 **Variables** 中按需配置（不配则默认 Gemini 2.5 Flash）：
  - `LLM_PROVIDER`：`gemini`（默认） / `openai_compatible` / `anthropic`
  - `LLM_MODEL`：例如 `gemini-2.5-flash`、`gpt-4.1-mini`、`deepseek-chat`、`claude-sonnet-4-20250514`
  - `LLM_BASE_URL`：使用 `openai_compatible` 时填写（如 DeepSeek `https://api.deepseek.com/v1`、OpenRouter `https://openrouter.ai/api/v1`）
  - `SITE_BASE_URL`：默认已是 `https://blog.vinividivici.top`

### 第 2 步：开启 GitHub Pages 并绑定 `blog.vinividivici.top`

1. 在你的域名 DNS 服务商（如 Cloudflare / 阿里云 / Namecheap）为 `vinividivici.top` 添加一条 **CNAME** 记录：
   - **Host / 名称**：`blog`
   - **Target / 目标**：`asdf17128.github.io`
2. 进入 GitHub 仓库 → **Settings → Pages**：
   - **Source** 选择 **GitHub Actions**
   - **Custom domain** 填写 `blog.vinividivici.top` 并保存，等待 DNS 校验通过后勾选 **Enforce HTTPS**。
   - 每次构建会自动生成 `site/CNAME`，不会在后续部署中被覆盖。

> **提示**：如果 `blog.vinividivici.top` 目前已指向你的另一个博客仓库，只需要将 `config/profile.yaml` 中的 `custom_domain` 和 `base_url` 改为子域名（如 `signal.vinividivici.top`），即可独立并行部署。

### 第 3 步：触发首次运行

- 进入仓库 **Actions → Daily AI Signal Curation & Pages Deploy → Run workflow** 即可手动跑一次；
- 之后每天北京时间早 **07:00**（`23:00 UTC`）自动抓取、精筛、提交归档并部署最新页面与 RSS。

---

## 本地运行与定制

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"

# 1. 校验配置
ai-signal validate-config

# 2. 用内置样例生成首期页面（无需 API Key）
ai-signal seed-demo

# 3. 本地预览网站
python3 -m http.server -d site 8080

# 4. 配置 .env 后执行完整每日流水线
cp .env.example .env
ai-signal run

# 5. 运行测试
pytest -q
```

### 持续进化你的品味
- **调整关注领域、评分权重与高质量锚点**：编辑 [`config/profile.yaml`](config/profile.yaml)
- **增删 YouTube 频道或播客 RSS**：编辑 [`config/sources.yaml`](config/sources.yaml)（YouTube 直接填 `@handle` 即可，播客支持直填 RSS 或 Apple Podcast ID）
- **追踪更多像土豆姐 `@poteto` 这样的跨频道大拿**：编辑 [`config/watchlist.yaml`](config/watchlist.yaml)
- **网页端闭环反馈**：在阅读站给条目点「收藏」或「太水」后，点击右上角 **「导出品味反馈」** 生成 YAML 片段，贴回 `config/profile.yaml` 的 `user_feedback` 即可。
