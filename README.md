# AI Signal Daily × 《AI早高峰》

> **全自动开源 AI 每日精选阅读站 + 本地原声克隆晨间播客系统**  
> 每日自动筛选全球一手 AI 要闻、热议论文与深度访谈，产出**图文精读讲义**与**《声动早咖啡》式轻律动早间播客**，全程可运行在本地 Apple Silicon Mac（零云端 TTS 费用）。

- **线上阅读与播客站**：[`https://blog.vinividivici.top`](https://blog.vinividivici.top/)
- **小宇宙主页**：[`《AI早高峰》`](https://www.xiaoyuzhoufm.com/podcast/6b34ea5110606bdbf222df90)
- **播客公开 RSS（小宇宙 / Apple Podcasts / 泛用型客户端）**：[`/podcast.xml`](https://blog.vinividivici.top/podcast.xml)
- **图文订阅**：Atom [`/feed.xml`](https://blog.vinividivici.top/feed.xml) · RSS 2.0 [`/rss.xml`](https://blog.vinividivici.top/rss.xml)

---

## 核心特色：双形态内容设计

文字适合慢读深挖，播客适合通勤醒脑——项目将**网页精读版**与**音频播客版**做了彻底分流：

### 1. 网页文字版：AI Signal Daily（每日 6 篇 · 四支柱自包含精读）
| 栏目 | 每日篇数 | 覆盖内容 |
| --- | :---: | --- |
| **本日 AI 要闻** (`daily_news`) | 1 篇 | 近 24–48 小时官方实验室、一线博主与 HN 高赞动态聚合，附一手原文与讨论热度 |
| **热议论文精读** (`hot_paper`) | 1 篇 | 近 7 天 HF Daily Papers / HN arXiv 最受讨论的实用型论文，淘汰纯数学定理推导 |
| **大佬思想 & 创业方向** (`thought_founder`) | 2 篇 | Dwarkesh、No Priors、Sequoia、Lex Fridman、硅谷101 等一手大佬与创始人长访谈 |
| **Agent & Coding 工程** (`agent_coding`) | 2 篇 | AI Engineer、Anthropic、Hamel Husain、Latent Space 等 Coding Agent、Eval 与工作流实战 |

每篇长内容均基于**完整字幕/逐字稿**生成去 AI 味的中文**深度研学讲义（Study Dossier）**——包含背景问题、核心模块、方案权衡对比表、真实踩坑复盘、自测思考题与社区引证数据，移动端与深色模式开箱即用。

### 2. 晨间播客版：《AI早高峰》（对标《声动早咖啡》5 段式结构）
绝不把 6 篇硬核图文硬塞进耳朵。每天自动挑选最有戏剧冲突和现实共鸣的素材，编排成 **7–11 分钟**、单人原声也不犯困的晨间节目：

1. **早安开场与悬念预告**（`104 BPM` 早咖啡轻律动铺底）：第二人称场景钩子入局，不提前剧透结局；
2. **核心故事一**（纯净干声）：把 AI 工程/产品实战里的荒诞真事拧成有起承转合的完整故事；
3. **核心故事二**（轻快鼓点转场换脑 → 纯净干声）：切入硅谷创始人、大佬博弈与商业反差；
4. **今日 AI 圈轻快速览**（**`104 BPM` 轻律动重新垫底回归 + 木琴叮咚切条**）：3 条带犀利吐槽的热点短讯放在后半段反手提神；
5. **尾声陪伴收尾**（阳光片尾曲渐起收束）：留一句带笑余味，延伸原文与讲义直达 Shownotes。

> **播客内容红线**：自动跳过小众 GPU 内核 / CUDA / Triton / 底层编译器与纯算法定理推导；严禁念厂商 PR 广告战报、严禁生硬翻译腔与感叹号喊麦腔。

---

## 编审宪法：什么叫「高质量」？

在 [`config/profile.yaml`](config/profile.yaml) 中定义了可审校的 **6 维加权评分模型**（综合分 `≥ 7.2` 才可入选，宁缺毋滥）：

| 维度 | 权重 | 核心判断标准 |
| --- | :---: | --- |
| **研发与实战价值** (`rd_nourishment`) | 25% | 是否讲清真实生产约束、工程取舍、产品/创业判断与踩坑复盘 |
| **前沿与方向判断** (`frontier_depth`) | 22% | 是否触及 Agent Harness、AI 编程流、产品壁垒演变或行业新范式 |
| **一手性与原创思考** (`first_principles`) | 18% | 必须来自作者、一线工程师、创始人或负责人本人，淘汰二手搬运切片 |
| **内容耐读度** (`longevity`) | 14% | 除本日要闻外，核心方法与判断在半年后是否仍有参考价值 |
| **信息密度** (`signal_density`) | 11% | 剔除客套寒暄后的有效干货占比 |
| **引证与讨论度** (`community_citation`) | 10% | 是否有真实社区检验（HF / HN / YouTube 互动 / X 讨论 / 论文与 GitHub 引证） |

**硬淘汰红线**：超过 30 天或往年录制改标重传的老片、纯算法数学定理证明、过于底层小众的 GPU 内核/算子微调讲座、二手情绪搬运与短于 8 分钟的 Shorts/预告片。

---

## 系统架构

```text
Layer 1: 一手信息源 (config/sources.yaml)
  ├─ YouTube Atom RSS / Data API + Podcast RSS / Apple Podcast ID
  ├─ 官方实验室与一线实践者博客（OpenAI / Anthropic / DeepMind / HF / Simon Willison 等）
  └─ Hugging Face Daily Papers + Hacker News Algolia
Layer 2: 关键人物与议题动态雷达 (config/watchlist.yaml)
  └─ 跨频道追踪一线实践者与创始人（Lauren Tan/@poteto、Boris Cherny、Hamel Husain、Simon Willison、Dario、Karpathy 等）
          │
          ▼
Stage 0 启发式门禁（30天时效红线 / 跨平台去重 / 屏蔽词与 GPU 内核过滤）
          │
          ▼
Stage 1 快速初筛 ─▶ 完整字幕抓取（YouTube 字幕 / Podcast 逐字稿 / 可选本地 MLX ASR 兜底）
          │
          ▼
Stage 2 六维深度评测 + 社区引证打分 + 去 AI 味中文精读讲义（支持本地 llama.cpp 或云端 LLM）
          │
          ▼
  ┌───────────────────────────┴───────────────────────────┐
  ▼                                                       ▼
静态杂志风阅读站 (site/)                          《AI早高峰》本地播客管线
  ├─ 移动端优先响应布局 + 顶部播客播放器             ├─ 声动早咖啡 5 段式故事编剧 (scriptwriter.py)
  ├─ 动态内容哈希防 CDN 缓存                        ├─ 低内存隔离批处理 VoxCPM2-8bit 克隆合成 (synthesizer.py)
  ├─ Atom / RSS 2.0 + Markdown 归档 (archive/)      ├─ 104 BPM 无版权早咖啡音效套件 (sound_design.py)
  └─ 可一键部署自有 VPS 或 GitHub Pages             └─ 抗滋啦/抗喷麦广播母带 + 小宇宙/Apple 兼容 podcast.xml
```

---

## 本地播客声学与低内存防卡死设计

专为 **Apple Silicon Mac** 长期无人值守稳定运行打磨：

- **本地零样本原声克隆**：采用 `mlx-community/VoxCPM2-8bit`（约 3.0 GB，20 步扩散，`cfg_value=2.05`）配合 13–15 秒清洗后的个人原声参考音频，版权 100% 归属自己。
- **防爆内存隔离机制**：
  - 严格串行，文字阶段与 TTS 阶段之间强制冷却 10 秒，绝不与本地 LLM 抢占统一显存；
  - 每次启动独立短命子进程（`nice -n 15`，`mx.set_cache_limit(256MB)`），每批仅合成 **≤ 3 段**后直接退出进程，确保 macOS Metal 显存 100% 回收；
  - 每段按文本+模型+参考音做 SHA-1 指纹缓存，意外中断可秒级断点续传，同时绝不误用旧稿缓存。
- **对标《声动早咖啡》的广播母带链**（FFmpeg）：
  - 双级 `105Hz` 陡切高通（消除唇齿「噗噗」喷麦与沉闷低频）→ `afftdn` 频谱降噪 → `atempo=1.12` 轻快早报语速（置于去齿音前杜绝重采样高频毛刺）→ 精准 EQ（清晰度 `~ -12.6 dB`、齿音压制 `~ -23.1 dB`，彻底告别「滋啦」杂音）→ 轻呼吸向下扩展器 → `-16 LUFS` 播客响度。
- **100% 纯代码合成无版权音效**（[`src/ai_signal/podcast/sound_design.py`](src/ai_signal/podcast/sound_design.py)）：
  - 内置 `104 BPM` Gmaj9 晨间律动套件（片头、人声频段挖坑铺底、木琴快讯切条、章节转场、阳光片尾），铺底音乐自动对 `135Hz` 高通与 `380–2800Hz` 中频挖坑，为人声留出清晰声场。
- **防 CDN 缓存音频名**：每次合成自动输出 `site/audio/episodes/YYYY-MM-DD-<hash8>.mp3`，确保 Cloudflare CDN、浏览器与播客客户端第一时间拉到新版音频。

---

## 快速开始

### 1. 安装依赖

需要 **Python 3.11+** 与 **`ffmpeg`**（macOS 可通过 `brew install ffmpeg` 安装）：

```bash
python3 -m venv .venv && source .venv/bin/activate

# 基础运行 + 开发测试
pip install -e ".[dev]"

# 如需本地 Apple Silicon MLX 播客合成（VoxCPM2）与本地音频转写（ASR）
pip install -e ".[dev,asr]"
```

### 2. 配置环境变量

```bash
cp .env.example .env
```

支持 **本地 LLM（推荐，零费用）**、**Gemini**、**OpenAI / DeepSeek / OpenRouter** 或 **Anthropic**。本地 `llama-server` 示例：

```ini
LLM_PROVIDER=openai_compatible
LLM_BASE_URL=http://127.0.0.1:18089/v1
LLM_MODEL=qwen4-35b-uncensored
LLM_USE_JSON_MODE=false
LLM_ENABLE_THINKING=false
SITE_BASE_URL=https://blog.vinividivici.top
```

### 3. 准备你的 13–15 秒播客原声（仅本地播客需要）

在安静房间用自然聊天语气录制一段 13–15 秒中文语音（如 `voice_ref/host_raw.m4a`，`voice_ref/` 已在 `.gitignore` 中忽略，不会被提交到仓库），用一行 `ffmpeg` 清洗底噪与喷麦：

```bash
mkdir -p voice_ref
ffmpeg -y -i voice_ref/host_raw.m4a \
  -af "highpass=f=95,highpass=f=95,afftdn=nr=11:nf=-38,lowpass=f=7500,equalizer=f=6400:t=q:w=1.2:g=-4.0,loudnorm=I=-19:TP=-2.5:LRA=10" \
  -ar 44100 -ac 1 voice_ref/host_ref_clean13s.wav
```

随后在 [`config/profile.yaml`](config/profile.yaml) 的 `podcast.ref_audio_path` 与 `podcast.ref_text` 填入对应音频路径和逐字参考文本，以及你自己的邮箱（`owner_email`，小宇宙 / Apple Podcasts 认领 RSS 验权用）。

### 4. 常用 CLI 命令

```bash
# 校验配置、信源与 LLM 连接
ai-signal validate-config

# 用内置样例快速生成演示站（无需 LLM）
ai-signal seed-demo

# 执行完整每日 6 篇抓取、字幕精读与建站（加 --deploy 可直推线上站点）
ai-signal run --date 2026-12-31 --deploy

# 仅生成播客剧本到缓存（含多源联网补全 + 定量审稿打回闭环）
ai-signal podcast --date 2027-01-02 --script-only

# 复用已审核的剧本，本地分批合成 MP3、生成即刻/小红书导流包、更新 podcast.xml 并部署
ai-signal podcast --date 2027-01-02 --reuse-script --deploy

# 单独重生成某期的多平台冷启动导流文案包（archive/YYYY-MM-DD-promo.md）
ai-signal podcast --date 2027-01-02 --promo-only

# 对已有期刊做二次去 AI 味润色并重建网站
ai-signal polish --date 2026-12-31 --deploy

# 从 state/ 重新生成静态站、RSS/Atom、podcast.xml 与 Markdown 归档
ai-signal build-site --deploy

# 本地预览网站
python3 -m http.server --bind 127.0.0.1 -d site 8765

# 代码检查与单元测试
ruff check src tests && pytest -q
```

---

## 全自动每日发布（macOS `launchd`）与分发

### 本地定时自动化（默认每天 05:00）

[`scripts/daily-publish.sh`](scripts/daily-publish.sh) 内置了单链串行编排、POSIX 原子互斥锁（防止重复跑爆显存）、`caffeinate` 防休眠、LLM 探活、阶段幂等断点续跑与 30 天日志轮转：

```bash
# 1. 先做干跑自检（验证配置、本地 LLM、ffmpeg 与互斥锁）
bash scripts/daily-publish.sh --dry-run

# 2. 安装并加载每日 05:00 macOS launchd 任务（可传自定义时分，如 06 30）
bash scripts/install-launchd.sh 5 0

# 查看最新运行日志
tail -f state/cache_tmp/logs/latest.log

# 卸载定时任务
bash scripts/install-launchd.sh --uninstall
```

### 静态站点与播客音频托管

- **自有 VPS（推荐，支持大体积 MP3 与 HTTP 206 断点播放）**：通过 [`scripts/deploy-blog.sh`](scripts/deploy-blog.sh) 使用 `rsync` 推送 `site/`，可通过环境变量 `BLOG_REMOTE`、`BLOG_REMOTE_DIR`、`BLOG_SSH_PORT` 自定义目标服务器。
- **小宇宙 / Apple Podcasts 托管**：
  1. 确保公开可访问 `https://<你的域名>/podcast.xml`、3000×3000 RGB JPG 封面图以及支持 `HTTP 206 Byte-Range` 的 MP3 文件；
  2. 在小宇宙播客管理后台或 Apple Podcasts Connect 提交你的 `podcast.xml`，按 `profile.yaml` 中配置的 `owner_email` 收取验证码完成认领即可自动同步日更。

### 接入 Agent Harness（DeepSeek Harness / Antigravity / Claude Code）

项目采用 **「确定性 Python 生产底座 + 可插拔上层编辑部」** 分层设计：
- 通用 Agent 编辑部规范：[`harness/ai-morning-rush/SKILL.md`](harness/ai-morning-rush/SKILL.md)
- DeepSeek Harness（DSH）`dsh-cron` 声明式接入配置与指南：[`harness/deepseek-harness/cordis.patch.yml`](harness/deepseek-harness/cordis.patch.yml) · [`harness/deepseek-harness/README.md`](harness/deepseek-harness/README.md)

---

## 目录结构

```text
ai-signal-daily/
├── config/
│   ├── profile.yaml           # 编审宪法、6维打分权重、播客元数据与用户偏好屏蔽词
│   ├── sources.yaml           # Layer 1 一手 YouTube / Podcast / 官方博客信源
│   └── watchlist.yaml         # Layer 2/3 人物雷达、议题雷达与 HN 社区发现配置
├── harness/
│   ├── ai-morning-rush/SKILL.md         # 通用 Agent Harness 编辑部规范
│   └── deepseek-harness/                # DeepSeek Harness (DSH) 薄层接入模板与说明
├── src/ai_signal/
│   ├── cli.py                 # ai-signal 命令行入口
│   ├── config.py / models.py  # Pydantic 配置与数据结构定义
│   ├── ingestion/             # YouTube / Podcast / 论文 / 新闻 / 字幕 / MLX ASR / 社区热度抓取
│   ├── curation/              # 启发式过滤、去重、本地/云端 LLM 客户端、精读讲义流水线
│   ├── podcast/
│   │   ├── researcher.py      # 主解读多源联网补全（HN 讨论 + 产业新闻 RSS + 同刊交叉）
│   │   ├── scriptwriter.py    # 声动早咖啡结构编剧 + 商业主角优选 + 定量审稿打回闭环
│   │   ├── distribution.py    # 每日即刻 / 小红书 3 图卡片 / 朋友圈导流文案包生成
│   │   ├── sound_design.py    # 104 BPM 无版权早咖啡律动音效合成器
│   │   └── synthesizer.py     # 低内存隔离子进程 VoxCPM2 合成、抗滋啦母带与 Shownotes 互动钩子
│   └── publishing/            # 静态阅读站、Atom/RSS、podcast.xml、Markdown 归档生成
├── scripts/
│   ├── daily-publish.sh       # 每日自动发布主脚本（图文 -> 冷却 -> 播客 -> 导流包 -> Git 同步）
│   ├── install-launchd.sh     # macOS 05:00 定时任务安装/卸载脚本
│   └── deploy-blog.sh         # rsync 静态站与音频发布脚本
├── assets/                    # 3000×3000 播客封面与 104 BPM 晨间无版权音效
├── state/                     # 每日 JSON 期刊、已读去重账本与候选池（cache_tmp 不入库）
├── archive/                   # 每日 Markdown 归档与多平台冷启动导流文案包 (*-promo.md)
├── site/                      # 构建输出的静态阅读站与 RSS（site/audio/ 不入库）
└── tests/                     # 过滤、去重、讲义解析、商业优选、审稿质检与播客清洗测试
```

---

## 持续定制你的品味

- **调整关注方向与屏蔽词**：编辑 [`config/profile.yaml`](config/profile.yaml)（或在网页端点击条目「收藏 / 太水」后，点右上角「导出品味反馈」一键生成 YAML 贴回 `user_feedback`）。
- **增删频道与播客**：编辑 [`config/sources.yaml`](config/sources.yaml)（YouTube 支持直填 `@handle`，播客支持直填 RSS 或 Apple Podcast ID）。
- **追踪更多一线实践者**：编辑 [`config/watchlist.yaml`](config/watchlist.yaml) 的 `people_radar`。
