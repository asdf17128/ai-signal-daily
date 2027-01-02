# 接入 DeepSeek Harness (DSH) 指南（路线 B 预备层）

本目录提供《AI早高峰》与 **DeepSeek Harness (DSH)** 的轻薄解耦接入模板。

## 为什么采用「薄层接入」而不是把业务重写进 DSH？

1. **硬件安全**：本机 Mac 上本地 35B LLM 与 `VoxCPM2-8bit` 绝对不能并发执行。通过让 DSH 调用带有 POSIX 原子锁和 3 段隔离低内存批处理的 `scripts/daily-publish.sh` 与 `ai-signal` CLI，可以杜绝 DSH 并行扇出把显存打爆的风险。
2. **框架解耦**：全部采编、多源调研（`researcher.py`）、审稿质检闭环（`scriptwriter.py`）与导流文案生成（`distribution.py`）都沉淀在标准 Python 包与 [`../ai-morning-rush/SKILL.md`](../ai-morning-rush/SKILL.md) 中，不绑死在 Developer Preview 阶段的插件 API 上。
3. **发挥 DSH 的真正长板**：
   - 在 DSH Web/Desktop UI 中可视化查看每日「晨间主编质检简报」轨迹；
   - 哪天对标题或轻解读不满意，直接在 DSH 会话里 **Fork Session** 修改 `script.json` 并一键跑 `ai-signal podcast --date YYYY-MM-DD --reuse-script --deploy`；
   - 把 `archive/YYYY-MM-DD-promo.md` 里的即刻/小红书卡片自动推送到你的通知渠道（飞书 / Telegram / DSH 看板）。

## 启用步骤（当你准备开启路线 B 时）

1. 按 DeepSeek Harness 官方文档安装并初始化本地工作区；
2. 将 [`../ai-morning-rush/SKILL.md`](../ai-morning-rush/SKILL.md) 链接到 DSH 的 skills 目录；
3. 将 [`cordis.patch.yml`](./cordis.patch.yml) 合并进你的 DSH 配置覆盖文件（如开启 `dsh-cron` 执行 `05:00` 任务，建议先用 `bash scripts/install-launchd.sh --uninstall` 关闭系统级 `launchd`，避免两套定时同时触发——即使误同时触发，`/tmp/ai-signal-daily.lock` 互斥锁也会安全拦截重复运行）。
