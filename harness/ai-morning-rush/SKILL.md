---
name: ai-morning-rush-editorial-desk
description: Orchestrate the daily《AI早高峰》(AI Signal Daily) editorial pipeline — multi-source research, 声动早咖啡-grade script drafting & critic review, low-RAM Apple Silicon VoxCPM2 podcast mastering, multi-channel growth promo pack generation, live blog deploy, and Xiaoyuzhou RSS monitoring. Compatible with DeepSeek Harness, Antigravity, Claude Code, and any CLI-capable agent harness.
---

# 《AI早高峰》编辑部 Agent Skill（Harness-Agnostic）

本 Skill 将《AI早高峰》的**智能编辑部决策层**与底层确定性 Python CLI（`ai-signal`）解耦，任何 Agent Harness（DeepSeek Harness、Antigravity、Claude Code 等）加载本说明后，都可以安全、稳定地完成日更编审、质量打回、多源调研、发布与增长分发。

## 硬件与安全红线（所有 Harness 必须死守）

1. **严禁并发跑 LLM 与本地 TTS**：在 64GB Apple Silicon Mac 上，本地 `llama-server`（约 24 GB）与 `VoxCPM2-8bit`（约 3.0 GB）必须严格串行，文字阶段结束后至少冷却 10 秒再启动音频合成。
2. **绝不绕过 `ai-signal` 底层隔离合成器**：不要在 Agent Loop 里自行加载 MLX 模型，统一通过 `ai-signal podcast --date YYYY-MM-DD --reuse-script` 调用短命 3 段隔离子进程（`nice -n 15`，`256MB` MLX cache 上限）。
3. **禁止提交敏感文件与大体积音频**：`.env`、`voice_ref/`、`site/audio/`、`state/cache_tmp/` 永远留在 `.gitignore` 中。

## 标准每日编辑部工作流（CLI 契约）

```bash
cd /Users/yuanzhan/code1/ai-signal-daily
source .venv/bin/activate
```

### Phase 1 · 每日 6 篇一手精选与图文站发布
```bash
ai-signal run --date YYYY-MM-DD --deploy
```
- 产出：`state/digests/YYYY-MM-DD.json`、`archive/YYYY-MM-DD.md`、`site/`（动态哈希防 Cloudflare 缓存）。
- 若需对已有期刊二次润色：`ai-signal polish --date YYYY-MM-DD --deploy`。

### Phase 2 · 主编多源调研 + 声动早咖啡体脚本生成 + 审稿质检
```bash
ai-signal podcast --date YYYY-MM-DD --script-only
```
- 自动执行 4 步编辑部动作：
  1. **商业主角优选**：跳过 GPU 内核与纯学术理论论文（如表征假说/数学证明），优先挑出当日最具大众商业与产品纵深的单一主角；
  2. **多源联网补全**（`researcher.py`）：自动抓取 HN 高赞质疑、近期产业新闻 RSS 与同刊关联信号；
  3. **《声动早咖啡》结构写稿**：2 段开场预告 → 上半场 4 条 340–380 字扎实快讯（6 字标题定锚 + 信源 + 因果）→ 下半场 8 段单一主角剥洋葱轻解读（含第 8 段客观反面挑战）→ 1 段日常互动尾声；
  4. **定量审稿闭环（Critic Loop）**：检查标题是否偏学术、因果词密度（目标 `>= 5.0/千字`）、信源归因（目标 `>= 8`）、零油腻套话与每段长度；若未过关自动触发 1 轮主编精准重写。

**Harness 人工/智能复审检查点**：
- 读取 `state/cache_tmp/podcast/YYYY-MM-DD/script.json`，核对：
  - `episode_title` 是否有具体主角 + 反常识冲突，普通人一眼想点；
  - `editorial_audit.passed` 是否为 `true`，无跨日串稿、无感叹号、无英文散词；
  - 如需人工微调某段，直接改 `script.json` 即可进入 Phase 3。

### Phase 3 · 低内存分批合成 + 导流文案包 + 发布上线
```bash
sleep 10
ai-signal podcast --date YYYY-MM-DD --reuse-script --deploy
```
- 产出：
  - 防缓存哈希音频 `site/audio/episodes/YYYY-MM-DD-<hash8>.mp3`（104 BPM 早咖啡轻律动 + 抗滋啦/抗喷麦母带）；
  - 更新 `site/podcast.xml`（含顶部 `💬 今日互动` 评论钩子 + 精确 `MM:SS` 时间轴）；
  - 自动生成多平台冷启动导流包 `archive/YYYY-MM-DD-promo.md`（即刻/X 动态、小红书 3 图卡片文案、朋友圈极简分享语）；
  - 自动 `rsync` 推送到 `https://blog.vinividivici.top/`。

### Phase 4 · Git 同步与单集数据巡检
```bash
git add config/ state/ archive/ site/ assets/ harness/
git commit -m "chore(daily): AI早高峰 YYYY-MM-DD digest, podcast & promo pack"
git push origin main
```
- 可选（仅在人工或浏览器自动化巡检时）：查看小宇宙播客管理后台 `https://podcaster.xiaoyuzhoufm.com/podcast/6b34ea5110606bdbf222df90` 的播放、完播率、订阅与分类审核状态，并将 `archive/YYYY-MM-DD-promo.md` 中的即刻/小红书卡片推送到你的通知渠道。

## 无人值守一键入口（`launchd` / `dsh-cron` 通用）
```bash
bash scripts/daily-publish.sh --date YYYY-MM-DD
```
内置 POSIX 原子互斥锁、LLM 探活、`caffeinate` 防休眠与幂等断点续跑。
