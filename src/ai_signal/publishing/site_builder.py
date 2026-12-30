from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

from ai_signal.config import RuntimeConfig
from ai_signal.models import DailyDigest


def build_static_site(digests: list[DailyDigest], config: RuntimeConfig) -> Path:
    """Build the bespoke editorial static web reader under site/ (GitHub Pages ready)."""
    site_dir = config.site_dir
    assets_dir = site_dir / "assets"
    data_dir = site_dir / "data"
    assets_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    # Prevent GitHub Pages Jekyll processing
    (site_dir / ".nojekyll").write_text("", encoding="utf-8")

    # Preserve GitHub Pages custom domain across deploys (e.g. blog.vinividivici.top)
    custom_domain = config.profile.site.custom_domain.strip()
    if custom_domain:
        (site_dir / "CNAME").write_text(f"{custom_domain}\n", encoding="utf-8")

    payload: dict[str, Any] = {
        "site": {
            "title": config.profile.site.title,
            "subtitle": config.profile.site.subtitle,
            "description": config.profile.site.description,
            "base_url": config.site_base_url or "",
            "custom_domain": custom_domain,
            "podcast_cover": config.profile.podcast.cover_rel_path,
        },
        "quality_definition": config.profile.quality_definition.model_dump(mode="json"),
        "tracks": {
            tid: {
                "label": t.label,
                "short_label": t.short_label,
                "description": t.description,
            }
            for tid, t in config.profile.tracks.items()
        },
        "digests": [d.model_dump(mode="json") for d in digests],
    }

    json_str = json.dumps(payload, ensure_ascii=False, indent=2)
    (data_dir / "digests.json").write_text(json_str + "\n", encoding="utf-8")
    # Also embed a JS data mirror so opening site/index.html directly via file:// works without CORS errors
    (data_dir / "digests.js").write_text(
        f"window.__AI_SIGNAL_DATA__ = {json_str};\n",
        encoding="utf-8",
    )

    (assets_dir / "styles.css").write_text(STYLES_CSS, encoding="utf-8")
    (assets_dir / "app.js").write_text(APP_JS, encoding="utf-8")

    # Copy podcast cover art (3000x3000 RGB JPG for 小宇宙 / Apple Podcasts) when present
    src_cover = config.root_dir / config.profile.podcast.cover_rel_path
    if src_cover.exists():
        dst_cover = site_dir / config.profile.podcast.cover_rel_path
        dst_cover.parent.mkdir(parents=True, exist_ok=True)
        if src_cover.resolve() != dst_cover.resolve():
            shutil.copy2(src_cover, dst_cover)

    data_ver = hashlib.sha1(json_str.encode()).hexdigest()[:10]
    asset_ver = hashlib.sha1((STYLES_CSS + APP_JS).encode()).hexdigest()[:10]
    html_out = (
        INDEX_HTML.replace("__SITE_TITLE__", config.profile.site.title)
        .replace("__SITE_DESC__", config.profile.site.description or config.profile.site.subtitle)
        .replace("__DATA_VER__", data_ver)
        .replace("__ASSET_VER__", asset_ver)
    )
    index_path = site_dir / "index.html"
    index_path.write_text(html_out, encoding="utf-8")
    return index_path


INDEX_HTML = """<!doctype html>
<html lang="zh-CN">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>__SITE_TITLE__ · 每日 AI 研发养分精选</title>
  <meta name="description" content="__SITE_DESC__">
  <link rel="alternate" type="application/atom+xml" title="__SITE_TITLE__ Atom Feed" href="./feed.xml">
  <link rel="alternate" type="application/rss+xml" title="__SITE_TITLE__ RSS Feed" href="./rss.xml">
  <link rel="alternate" type="application/rss+xml" title="__SITE_TITLE__ Podcast RSS" href="./podcast.xml">
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500;600&family=Newsreader:ital,opsz,wght@0,6..72,500;0,6..72,600;1,6..72,400&family=Noto+Sans+SC:wght@400;500;600;700&family=Noto+Serif+SC:wght@500;600;700&display=swap" rel="stylesheet">
  <link rel="stylesheet" href="./assets/styles.css?v=__ASSET_VER__">
</head>
<body>
  <div class="paper-grain" aria-hidden="true"></div>

  <header class="masthead">
    <div class="container masthead-inner">
      <div class="masthead-top">
        <div class="brand-block">
          <div class="kicker-row">
            <span class="mono-tag" id="issue-badge">ISSUE #001</span>
            <span class="sep">·</span>
            <span class="mono-tag">ANTI-NEWS · R&amp;D FIRST</span>
          </div>
          <h1 class="site-title" id="site-title">__SITE_TITLE__</h1>
          <p class="site-subtitle" id="site-subtitle">每日 AI 研发养分精选 · 去新闻化、重原理与一线实战</p>
        </div>

        <div class="masthead-actions">
          <label class="issue-picker" for="issue-select">
            <span class="picker-label">归档期号</span>
            <select id="issue-select" aria-label="选择日期期号"></select>
          </label>
          <a class="btn btn-quiet" href="./podcast.xml" target="_blank" rel="noopener" id="podcast-rss-link" title="小宇宙 / Apple Podcasts 播客订阅源">
            播客 RSS
          </a>
          <a class="btn btn-quiet" href="./feed.xml" target="_blank" rel="noopener" id="rss-link" title="订阅 Atom Feed">
            RSS / Atom
          </a>
          <button type="button" class="btn btn-quiet" id="quality-spec-btn" title="查看本刊对高质量内容的五维编审定义">
            编审标准
          </button>
          <button type="button" class="btn btn-quiet" id="export-feedback-btn" title="导出你的收藏与太水标记以校准筛选权重">
            导出品味反馈
          </button>
          <button type="button" class="btn btn-icon" id="theme-toggle" aria-label="切换阅读主题" title="切换浅色/暗纸阅读模式">
            <span id="theme-icon">☾</span>
          </button>
        </div>
      </div>

      <section class="podcast-card hidden" id="podcast-card" aria-label="本期播客音频">
        <div class="podcast-top">
          <img class="podcast-cover" id="podcast-cover" src="./assets/podcast-cover.jpg" alt="播客封面" loading="lazy">
          <div class="podcast-head">
            <span class="mono-tag" id="podcast-badge">PODCAST EPISODE</span>
            <h2 class="podcast-title" id="podcast-title"></h2>
            <p class="podcast-summary" id="podcast-summary"></p>
          </div>
        </div>
        <audio class="podcast-audio" id="podcast-audio" controls preload="metadata"></audio>
        <div class="podcast-tools">
          <div class="podcast-speeds" id="podcast-speeds">
            <button type="button" class="speed-chip active" data-rate="1">1.0x</button>
            <button type="button" class="speed-chip" data-rate="1.15">1.15x</button>
            <button type="button" class="speed-chip" data-rate="1.25">1.25x</button>
            <button type="button" class="speed-chip" data-rate="1.5">1.5x</button>
          </div>
          <button type="button" class="btn btn-quiet btn-sm" id="copy-podcast-rss-btn" title="复制播客 RSS 链接粘贴到小宇宙 / Apple Podcasts 订阅">
            复制小宇宙 RSS
          </button>
        </div>
        <div class="podcast-chapters" id="podcast-chapters"></div>
      </section>

      <section class="editorial-note" id="editorial-note" aria-label="今日编者按">
        <div class="note-label">今日编者按</div>
        <p class="note-body" id="editorial-overview">正在加载今日深度精选...</p>
        <details class="roadmap-box hidden" id="learning-roadmap-box">
          <summary class="roadmap-label">今日阅读顺序建议</summary>
          <p class="roadmap-body" id="learning-roadmap"></p>
        </details>
        <div class="note-meta" id="pipeline-meta"></div>
      </section>
    </div>
  </header>

  <main class="container main-content">
    <nav class="control-bar" aria-label="内容筛选与检索">
      <div class="filter-group" id="track-filters" role="tablist" aria-label="按技术方向筛选"></div>

      <div class="control-right">
        <div class="segmented" role="group" aria-label="媒体形式筛选">
          <button type="button" class="seg-btn active" data-format="all">全部</button>
          <button type="button" class="seg-btn" data-format="news_digest">要闻</button>
          <button type="button" class="seg-btn" data-format="paper">论文</button>
          <button type="button" class="seg-btn" data-format="video">视频</button>
          <button type="button" class="seg-btn" data-format="podcast">播客</button>
        </div>

        <div class="segmented" role="group" aria-label="阅读状态筛选">
          <button type="button" class="seg-btn active" data-state="all">全部</button>
          <button type="button" class="seg-btn" data-state="unread">未读</button>
          <button type="button" class="seg-btn" data-state="saved">收藏</button>
        </div>

        <div class="search-wrap">
          <input type="search" id="search-input" placeholder="检索主题、人物、关键词..." aria-label="检索精选内容">
        </div>
      </div>
    </nav>

    <div class="results-bar">
      <span id="results-count" class="mono-muted">显示 0 条内容</span>
      <span id="reading-progress" class="mono-muted"></span>
    </div>

    <section class="briefing-list" id="briefing-list" aria-live="polite"></section>

    <div class="empty-state hidden" id="empty-state">
      <p class="empty-title">当前筛选条件下没有匹配内容</p>
      <p class="empty-sub">可以尝试清空搜索词、切换技术方向，或查看其他日期归档。</p>
      <button type="button" class="btn btn-primary" id="reset-filters-btn">重置全部筛选</button>
    </div>
  </main>

  <footer class="site-footer">
    <div class="container footer-inner">
      <div>
        <strong>AI Signal Daily</strong> · 坚持去新闻化原则，低于质量底线绝不凑数。
      </div>
      <div class="footer-links">
        <a href="./podcast.xml">Podcast RSS (小宇宙)</a>
        <span>·</span>
        <a href="./feed.xml">Atom Feed</a>
        <span>·</span>
        <a href="./rss.xml">RSS 2.0</a>
        <span>·</span>
        <a href="./data/digests.json">JSON API</a>
      </div>
    </div>
  </footer>

  <dialog id="feedback-dialog" class="feedback-dialog" aria-labelledby="feedback-dialog-title">
    <div class="dialog-head">
      <h2 id="feedback-dialog-title">品味校准反馈（YAML）</h2>
      <button type="button" class="btn btn-icon" id="close-dialog-btn" aria-label="关闭弹窗">✕</button>
    </div>
    <p class="dialog-desc">
      根据你在本页标记的「收藏」与「太水」记录自动生成。将下方内容合并到仓库中的
      <code>config/profile.yaml</code> → <code>user_feedback</code> 字段，下一次定时任务即会按你的最新偏好加权或屏蔽。
    </p>
    <pre class="yaml-preview" id="feedback-yaml"></pre>
    <div class="dialog-actions">
      <span class="mono-muted" id="feedback-summary"></span>
      <div class="dialog-btns">
        <button type="button" class="btn btn-quiet" id="clear-feedback-btn">清空本地标记</button>
        <button type="button" class="btn btn-primary" id="copy-yaml-btn">复制 YAML</button>
      </div>
    </div>
  </dialog>

  <dialog id="quality-dialog" class="feedback-dialog" aria-labelledby="quality-dialog-title">
    <div class="dialog-head">
      <h2 id="quality-dialog-title">什么叫「高质量」· 编审宪法</h2>
      <button type="button" class="btn btn-icon" id="close-quality-btn" aria-label="关闭弹窗">✕</button>
    </div>
    <div id="quality-spec-body" class="quality-spec-body"></div>
  </dialog>

  <dialog id="study-dialog" class="study-dialog" aria-labelledby="study-dialog-title">
    <div class="study-dialog-head">
      <div>
        <div class="mono-tag" id="study-dialog-meta">DEEP STUDY DOSSIER</div>
        <h2 id="study-dialog-title">深度研学讲义</h2>
      </div>
      <div class="dialog-btns">
        <button type="button" class="btn btn-quiet" id="copy-study-md-btn">复制完整 Markdown</button>
        <button type="button" class="btn btn-icon" id="close-study-btn" aria-label="关闭精读弹窗">✕</button>
      </div>
    </div>
    <div id="study-dialog-body" class="study-dialog-body"></div>
  </dialog>

  <script src="./data/digests.js?v=__DATA_VER__"></script>
  <script src="./assets/app.js?v=__ASSET_VER__"></script>
</body>
</html>
"""


STYLES_CSS = """:root {
  --bg: #f8f6f1;
  --surface: #ffffff;
  --surface-subtle: #f3f0e8;
  --ink: #16181d;
  --ink-secondary: #434954;
  --ink-muted: #6e7582;
  --border: rgba(22, 24, 29, 0.10);
  --border-strong: rgba(22, 24, 29, 0.20);
  --accent: #b83a14;
  --accent-soft: rgba(184, 58, 20, 0.08);
  --shadow-card: 0 1px 2px rgba(22, 24, 29, 0.04), 0 8px 24px rgba(22, 24, 29, 0.03);

  --track-infra-ink: #184e77;
  --track-infra-bg: #eaf3f9;
  --track-agent-ink: #1b5e43;
  --track-agent-bg: #ebf6f1;
  --track-frontier-ink: #8f4311;
  --track-frontier-bg: #fbf2ea;

  --font-serif: "Newsreader", "Noto Serif SC", Georgia, serif;
  --font-sans: "Inter", "Noto Sans SC", -apple-system, BlinkMacSystemFont, sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, SFMono-Regular, monospace;
}

[data-theme="dark"] {
  --bg: #131416;
  --surface: #1a1c1f;
  --surface-subtle: #212428;
  --ink: #f0ece4;
  --ink-secondary: #c1bbb0;
  --ink-muted: #8b877f;
  --border: rgba(240, 236, 228, 0.10);
  --border-strong: rgba(240, 236, 228, 0.22);
  --accent: #df6b42;
  --accent-soft: rgba(223, 107, 66, 0.14);
  --shadow-card: 0 1px 2px rgba(0, 0, 0, 0.28), 0 10px 28px rgba(0, 0, 0, 0.22);

  --track-infra-ink: #8ac2e8;
  --track-infra-bg: rgba(138, 194, 232, 0.13);
  --track-agent-ink: #7ed1af;
  --track-agent-bg: rgba(126, 209, 175, 0.13);
  --track-frontier-ink: #e9a874;
  --track-frontier-bg: rgba(233, 168, 116, 0.14);
}

*,
*::before,
*::after {
  box-sizing: border-box;
}

html {
  font-size: 16px;
  scroll-behavior: smooth;
  overflow-x: clip;
}

body {
  margin: 0;
  background-color: var(--bg);
  color: var(--ink);
  font-family: var(--font-sans);
  line-height: 1.68;
  overflow-x: clip;
  -webkit-font-smoothing: antialiased;
  transition: background-color 0.2s ease, color 0.2s ease;
}

.paper-grain {
  position: fixed;
  inset: 0;
  pointer-events: none;
  opacity: 0.025;
  z-index: 999;
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='160' height='160'%3E%3Cfilter id='n'%3E%3CfeTurbulence type='fractalNoise' baseFrequency='0.85' numOctaves='2' stitchTiles='stitch'/%3E%3C/filter%3E%3Crect width='100%25' height='100%25' filter='url(%23n)'/%3E%3C/svg%3E");
}

.container {
  max-width: 980px;
  margin: 0 auto;
  padding: 0 24px;
}

/* Masthead */
.masthead {
  border-bottom: 1px solid var(--border);
  background: linear-gradient(180deg, var(--surface) 0%, var(--bg) 100%);
  padding: 36px 0 28px;
}

.masthead-top {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 24px;
  flex-wrap: wrap;
}

.kicker-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 4px 8px;
  margin-bottom: 6px;
}

.mono-tag {
  font-family: var(--font-mono);
  font-size: 0.74rem;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--accent);
  font-weight: 600;
  white-space: nowrap;
}

.sep {
  color: var(--ink-muted);
}

.site-title {
  margin: 0;
  font-family: var(--font-serif);
  font-size: clamp(2rem, 3.6vw, 2.75rem);
  font-weight: 600;
  letter-spacing: -0.02em;
  line-height: 1.15;
}

.site-subtitle {
  margin: 8px 0 0;
  color: var(--ink-secondary);
  font-size: 0.98rem;
}

.masthead-actions {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.issue-picker {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 36px;
  padding: 0 11px;
  border: 1px solid var(--border);
  border-radius: 8px;
  background: var(--surface);
  font-size: 0.83rem;
  white-space: nowrap;
  flex-shrink: 0;
}

.picker-label {
  color: var(--ink-muted);
  font-size: 0.78rem;
}

.issue-picker select {
  border: none;
  background: transparent;
  color: var(--ink);
  font-family: var(--font-mono);
  font-size: 0.83rem;
  font-weight: 500;
  cursor: pointer;
  outline: none;
}

.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 36px;
  padding: 0 13px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--ink);
  font-family: var(--font-sans);
  font-size: 0.83rem;
  line-height: 1;
  font-weight: 500;
  text-decoration: none;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
  transition: border-color 0.15s ease, background-color 0.15s ease, transform 0.12s ease;
}

.btn-sm {
  height: 30px;
  padding: 0 10px;
  font-size: 0.76rem;
}

.btn:hover {
  border-color: var(--border-strong);
  background: var(--surface-subtle);
}

.btn:active {
  transform: translateY(1px);
}

.btn-primary {
  background: var(--ink);
  color: var(--bg);
  border-color: var(--ink);
}

.btn-primary:hover {
  background: var(--accent);
  border-color: var(--accent);
  color: #ffffff;
}

.btn-icon {
  width: 36px;
  height: 36px;
  padding: 0;
  font-size: 1rem;
}

/* Editorial note */
.editorial-note {
  margin-top: 24px;
  padding: 18px 20px;
  border-left: 3px solid var(--accent);
  background: var(--surface);
  border-top: 1px solid var(--border);
  border-right: 1px solid var(--border);
  border-bottom: 1px solid var(--border);
  border-radius: 0 10px 10px 0;
}

.note-label {
  font-family: var(--font-mono);
  font-size: 0.72rem;
  letter-spacing: 0.08em;
  text-transform: uppercase;
  color: var(--accent);
  font-weight: 600;
  margin-bottom: 6px;
}

.note-body {
  margin: 0;
  font-family: var(--font-serif);
  font-size: 1.04rem;
  line-height: 1.72;
  color: var(--ink);
}

.note-meta {
  margin-top: 10px;
  display: flex;
  flex-wrap: wrap;
  gap: 14px;
  font-family: var(--font-mono);
  font-size: 0.75rem;
  color: var(--ink-muted);
  font-variant-numeric: tabular-nums;
}

.roadmap-box {
  margin-top: 12px;
  padding: 10px 13px;
  border-radius: 8px;
  background: var(--surface-subtle);
  border: 1px solid var(--border);
}

.roadmap-label {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  list-style: none;
  cursor: pointer;
  font-family: var(--font-mono);
  font-size: 0.73rem;
  letter-spacing: 0.05em;
  text-transform: uppercase;
  color: var(--track-agent-ink);
  font-weight: 600;
  user-select: none;
}

.roadmap-label::-webkit-details-marker {
  display: none;
}

.roadmap-label::before {
  content: "▸";
  transition: transform 0.15s ease;
}

.roadmap-box[open] .roadmap-label::before {
  transform: rotate(90deg);
}

.roadmap-body {
  margin: 8px 0 0;
  font-size: 0.89rem;
  line-height: 1.65;
  color: var(--ink-secondary);
}

/* Study Dossier Workbench */
.grounding-pill {
  font-family: var(--font-mono);
  font-size: 0.72rem;
  padding: 2px 8px;
  border-radius: 5px;
  color: var(--track-agent-ink);
  background: var(--track-agent-bg);
  font-weight: 500;
}

.study-drawer {
  margin-top: 16px;
  padding: 14px 16px;
  border-radius: 10px;
  border: 1px solid var(--border-strong);
  background: var(--surface-subtle);
}

.study-drawer summary {
  list-style: none;
  cursor: pointer;
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 4px 10px;
  font-size: 0.9rem;
  font-weight: 600;
  color: var(--ink);
  user-select: none;
}

.study-content a {
  color: var(--ink);
  text-decoration: underline;
  text-decoration-color: var(--border-strong);
  text-underline-offset: 3px;
  overflow-wrap: anywhere;
}

.study-content a:hover {
  color: var(--accent);
  text-decoration-color: var(--accent);
}

.study-drawer summary::-webkit-details-marker {
  display: none;
}

.study-content {
  margin-top: 16px;
  display: flex;
  flex-direction: column;
  gap: 18px;
}

.study-block-title {
  margin: 0 0 8px;
  font-family: var(--font-mono);
  font-size: 0.76rem;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--accent);
  font-weight: 600;
}

.study-context-box {
  padding: 13px 15px;
  border-radius: 8px;
  background: var(--surface);
  border-left: 3px solid var(--track-infra-ink);
  font-size: 0.93rem;
  color: var(--ink);
  line-height: 1.72;
}

.module-card {
  padding: 14px 16px;
  border-radius: 9px;
  background: var(--surface);
  border: 1px solid var(--border);
}

.module-head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}

.module-title {
  margin: 0;
  font-family: var(--font-serif);
  font-size: 1.04rem;
  font-weight: 600;
  color: var(--ink);
}

.module-arg {
  margin: 0 0 8px;
  font-size: 0.92rem;
  font-weight: 500;
  color: var(--ink);
}

.evidence-box {
  margin-top: 10px;
  padding: 8px 12px;
  border-radius: 6px;
  background: var(--surface-subtle);
  font-size: 0.85rem;
  color: var(--ink-secondary);
}

.tradeoff-table-wrap {
  overflow-x: auto;
}

.tradeoff-table {
  width: 100%;
  border-collapse: collapse;
  background: var(--surface);
  border-radius: 8px;
  overflow: hidden;
  font-size: 0.86rem;
}

.tradeoff-table th,
.tradeoff-table td {
  padding: 9px 11px;
  border: 1px solid var(--border);
  text-align: left;
  vertical-align: top;
}

.tradeoff-table th {
  background: var(--surface-subtle);
  font-weight: 600;
  color: var(--ink);
}

.study-two-col {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 14px;
}

.pitfall-box,
.playbook-box {
  padding: 13px 15px;
  border-radius: 8px;
  background: var(--surface);
  border: 1px solid var(--border);
}

.pitfall-box {
  border-top: 3px solid var(--accent);
}

.playbook-box {
  border-top: 3px solid var(--track-agent-ink);
}

.qa-item {
  padding: 10px 13px;
  border-radius: 8px;
  background: var(--surface);
  border: 1px solid var(--border);
  margin-bottom: 8px;
}

.qa-item summary {
  font-size: 0.9rem;
  font-weight: 600;
  color: var(--ink);
  cursor: pointer;
}

.qa-answer {
  margin: 8px 0 0;
  padding-top: 8px;
  border-top: 1px dashed var(--border);
  font-size: 0.88rem;
  color: var(--ink-secondary);
}

.glossary-grid {
  display: grid;
  grid-template-columns: repeat(auto-fit, minmax(240px, 1fr));
  gap: 8px;
}

.glossary-item {
  padding: 8px 11px;
  border-radius: 7px;
  background: var(--surface);
  border: 1px solid var(--border);
  font-size: 0.83rem;
  color: var(--ink-secondary);
}

.proof-bar {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px;
  margin: 8px 0 12px;
  padding: 7px 11px;
  border-radius: 8px;
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  font-family: var(--font-mono);
  font-size: 0.77rem;
  color: var(--ink-secondary);
}

.proof-bar a {
  color: var(--track-infra-ink);
  text-decoration: none;
  font-weight: 600;
}

.proof-bar a:hover {
  text-decoration: underline;
}

.ref-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.ref-item {
  padding: 8px 11px;
  border-radius: 7px;
  background: var(--surface);
  border: 1px solid var(--border);
  font-size: 0.84rem;
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  gap: 8px;
}

.ref-item a {
  color: var(--ink);
  text-decoration: underline;
  text-decoration-color: var(--border-strong);
  text-underline-offset: 3px;
  overflow-wrap: anywhere;
}

.ref-item a:hover {
  color: var(--accent);
  text-decoration-color: var(--accent);
}

.ref-kind {
  font-family: var(--font-mono);
  font-size: 0.72rem;
  padding: 1px 6px;
  border-radius: 4px;
  background: var(--surface-subtle);
  color: var(--accent);
  font-weight: 600;
}

.ref-metric {
  font-family: var(--font-mono);
  font-size: 0.75rem;
  color: var(--ink-muted);
}

.study-dialog {
  width: min(920px, 95vw);
  max-height: 90vh;
  border: 1px solid var(--border-strong);
  border-radius: 14px;
  background: var(--bg);
  color: var(--ink);
  padding: 0;
  box-shadow: 0 28px 80px rgba(0, 0, 0, 0.35);
}

.study-dialog::backdrop {
  background: rgba(15, 17, 21, 0.65);
  backdrop-filter: blur(3px);
}

.study-dialog-head {
  position: sticky;
  top: 0;
  z-index: 2;
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 16px;
  padding: 18px 24px;
  background: var(--surface);
  border-bottom: 1px solid var(--border);
}

.study-dialog-head h2 {
  margin: 4px 0 0;
  font-family: var(--font-serif);
  font-size: 1.35rem;
}

.study-dialog-body {
  padding: 20px 24px 28px;
  overflow-y: auto;
  max-height: calc(90vh - 90px);
}

@media (max-width: 720px) {
  .study-two-col {
    grid-template-columns: 1fr;
  }
}

/* Controls */
.main-content {
  padding-top: 24px;
  padding-bottom: 64px;
}

.control-bar {
  display: flex;
  flex-direction: column;
  gap: 14px;
  margin-bottom: 18px;
}

.filter-group {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
}

.track-tab {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 7px 14px;
  border-radius: 999px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--ink-secondary);
  font-size: 0.85rem;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.15s ease;
}

.track-tab:hover {
  border-color: var(--border-strong);
  color: var(--ink);
}

.track-tab.active {
  background: var(--ink);
  color: var(--bg);
  border-color: var(--ink);
}

.track-tab .count {
  font-family: var(--font-mono);
  font-size: 0.74rem;
  opacity: 0.78;
  font-variant-numeric: tabular-nums;
}

.control-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.segmented {
  display: inline-flex;
  background: var(--surface-subtle);
  padding: 3px;
  border-radius: 9px;
  border: 1px solid var(--border);
}

.seg-btn {
  border: none;
  background: transparent;
  color: var(--ink-secondary);
  padding: 5px 11px;
  border-radius: 6px;
  font-size: 0.81rem;
  font-weight: 500;
  cursor: pointer;
  transition: all 0.15s ease;
}

.seg-btn.active {
  background: var(--surface);
  color: var(--ink);
  box-shadow: 0 1px 2px rgba(0, 0, 0, 0.08);
}

.search-wrap {
  flex: 1 1 240px;
}

.search-wrap input {
  width: 100%;
  padding: 8px 13px;
  border-radius: 8px;
  border: 1px solid var(--border);
  background: var(--surface);
  color: var(--ink);
  font-family: var(--font-sans);
  font-size: 0.86rem;
  outline: none;
  transition: border-color 0.15s ease;
}

.search-wrap input:focus {
  border-color: var(--accent);
}

.results-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border);
}

.mono-muted {
  font-family: var(--font-mono);
  font-size: 0.78rem;
  color: var(--ink-muted);
  font-variant-numeric: tabular-nums;
}

/* Briefing Cards */
.briefing-list {
  display: flex;
  flex-direction: column;
  gap: 20px;
}

.briefing-card {
  background: var(--surface);
  border: 1px solid var(--border);
  border-radius: 14px;
  padding: 24px 26px;
  box-shadow: var(--shadow-card);
  transition: border-color 0.18s ease, opacity 0.2s ease, transform 0.18s ease;
}

.briefing-card:hover {
  border-color: var(--border-strong);
}

.briefing-card.is-read {
  opacity: 0.72;
}

.briefing-card.is-noisy {
  opacity: 0.48;
  border-style: dashed;
}

.card-meta-row {
  display: flex;
  justify-content: space-between;
  align-items: flex-start;
  gap: 10px;
  flex-wrap: nowrap;
  margin-bottom: 10px;
}

.meta-left {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  min-width: 0;
}

.rank-num {
  font-family: var(--font-mono);
  font-size: 0.88rem;
  font-weight: 600;
  color: var(--accent);
  font-variant-numeric: tabular-nums;
}

.track-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: 5px;
  font-size: 0.76rem;
  font-weight: 600;
}

.track-ai_infra,
.track-hot_paper {
  color: var(--track-infra-ink);
  background: var(--track-infra-bg);
}

.track-agent_eval,
.track-agent_coding {
  color: var(--track-agent-ink);
  background: var(--track-agent-bg);
}

.track-frontier_thought,
.track-thought_founder {
  color: var(--track-frontier-ink);
  background: var(--track-frontier-bg);
}

.track-daily_news {
  color: var(--accent);
  background: var(--accent-soft);
}

.news-digest-wrap {
  margin-top: 14px;
  display: flex;
  flex-direction: column;
  gap: 14px;
}

.news-cat-box {
  padding: 13px 15px;
  border-radius: 9px;
  background: var(--surface-subtle);
  border: 1px solid var(--border);
}

.news-cat-title {
  margin: 0 0 10px;
  font-family: var(--font-mono);
  font-size: 0.78rem;
  font-weight: 700;
  letter-spacing: 0.04em;
  color: var(--accent);
}

.news-item-list {
  list-style: none;
  padding: 0;
  margin: 0;
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.news-item-row {
  padding: 9px 12px;
  border-radius: 7px;
  background: var(--surface);
  border: 1px solid var(--border);
}

.news-item-head {
  display: flex;
  flex-wrap: wrap;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 4px;
}

.news-item-head a {
  font-weight: 600;
  font-size: 0.94rem;
  color: var(--ink);
  text-decoration: none;
}

.news-item-head a:hover {
  color: var(--accent);
  text-decoration: underline;
}

.news-item-summary {
  margin: 0;
  font-size: 0.88rem;
  color: var(--ink-secondary);
  line-height: 1.6;
}

.meta-pill {
  font-family: var(--font-mono);
  font-size: 0.74rem;
  color: var(--ink-muted);
  padding: 2px 8px;
  border-radius: 5px;
  background: var(--surface-subtle);
}

.radar-badge {
  font-size: 0.75rem;
  font-weight: 600;
  color: var(--accent);
  background: var(--accent-soft);
  padding: 2px 9px;
  border-radius: 5px;
}

.score-box {
  display: inline-flex;
  align-items: baseline;
  gap: 3px;
  flex-shrink: 0;
  font-family: var(--font-mono);
  font-variant-numeric: tabular-nums;
}

.score-val {
  font-size: 1.12rem;
  font-weight: 600;
  color: var(--ink);
}

.score-max {
  font-size: 0.74rem;
  color: var(--ink-muted);
}

.card-title-zh {
  margin: 0;
  font-family: var(--font-serif);
  font-size: 1.32rem;
  font-weight: 600;
  line-height: 1.4;
  letter-spacing: -0.01em;
}

.card-title-zh a {
  color: inherit;
  text-decoration: none;
}

.card-title-zh a:hover {
  color: var(--accent);
}

.card-title-orig {
  margin: 4px 0 0;
  font-size: 0.86rem;
  color: var(--ink-muted);
  font-weight: 400;
}

.thesis-line {
  margin: 14px 0 0;
  padding-left: 14px;
  border-left: 2px solid var(--border-strong);
  font-size: 0.98rem;
  font-weight: 500;
  color: var(--ink);
}

.why-not-news {
  margin: 14px 0 0;
  font-size: 0.88rem;
  color: var(--ink-secondary);
  background: var(--surface-subtle);
  padding: 10px 14px;
  border-radius: 8px;
}

.why-not-news strong {
  color: var(--ink);
  font-weight: 600;
}

.section-head {
  margin: 18px 0 8px;
  font-family: var(--font-mono);
  font-size: 0.74rem;
  letter-spacing: 0.06em;
  text-transform: uppercase;
  color: var(--ink-muted);
  font-weight: 600;
}

.insight-list {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 7px;
  font-size: 0.93rem;
  color: var(--ink-secondary);
}

.insight-list li::marker {
  color: var(--accent);
}

/* Expandable Deep Section */
.deep-drawer {
  margin-top: 16px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
}

.deep-drawer summary {
  list-style: none;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 0.84rem;
  font-weight: 600;
  color: var(--ink-secondary);
  user-select: none;
}

.deep-drawer summary::-webkit-details-marker {
  display: none;
}

.deep-drawer summary::before {
  content: "▸";
  display: inline-block;
  transition: transform 0.15s ease;
  color: var(--accent);
}

.deep-drawer[open] summary::before {
  transform: rotate(90deg);
}

.deep-grid {
  margin-top: 16px;
  display: grid;
  grid-template-columns: 1.35fr 1fr;
  gap: 22px;
}

.quote-block {
  margin: 14px 0 0;
  padding: 10px 14px;
  border-left: 2px solid var(--accent);
  font-family: var(--font-serif);
  font-style: italic;
  font-size: 0.94rem;
  color: var(--ink-secondary);
}

.rubric-list {
  display: flex;
  flex-direction: column;
  gap: 9px;
}

.rubric-row {
  display: grid;
  grid-template-columns: 82px 1fr 32px;
  align-items: center;
  gap: 10px;
  font-size: 0.8rem;
}

.rubric-name {
  color: var(--ink-secondary);
}

.rubric-bar {
  height: 6px;
  background: var(--surface-subtle);
  border-radius: 999px;
  overflow: hidden;
}

.rubric-fill {
  height: 100%;
  background: var(--ink);
  border-radius: 999px;
}

.rubric-num {
  font-family: var(--font-mono);
  font-size: 0.76rem;
  text-align: right;
  color: var(--ink);
  font-variant-numeric: tabular-nums;
}

.chapter-list {
  list-style: none;
  margin: 0;
  padding: 0;
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.chapter-link {
  display: flex;
  align-items: baseline;
  gap: 8px;
  font-size: 0.84rem;
  color: var(--ink-secondary);
  text-decoration: none;
}

.chapter-link:hover {
  color: var(--accent);
}

.chapter-ts {
  font-family: var(--font-mono);
  font-size: 0.76rem;
  color: var(--accent);
  flex-shrink: 0;
}

.tag-row {
  margin-top: 14px;
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.tag-chip {
  font-family: var(--font-mono);
  font-size: 0.73rem;
  color: var(--ink-muted);
  border: 1px solid var(--border);
  padding: 2px 8px;
  border-radius: 5px;
}

/* Card Footer Actions */
.card-actions {
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--border);
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.action-left {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}

.source-caption {
  font-size: 0.81rem;
  color: var(--ink-muted);
}

.action-buttons {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.state-btn {
  padding: 5px 10px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: transparent;
  color: var(--ink-secondary);
  font-size: 0.79rem;
  cursor: pointer;
  transition: all 0.14s ease;
}

.state-btn:hover {
  border-color: var(--border-strong);
  color: var(--ink);
}

.state-btn.active-saved {
  background: var(--track-agent-bg);
  color: var(--track-agent-ink);
  border-color: transparent;
  font-weight: 600;
}

.state-btn.active-read {
  background: var(--surface-subtle);
  color: var(--ink);
  font-weight: 600;
}

.state-btn.active-noisy {
  background: var(--accent-soft);
  color: var(--accent);
  border-color: transparent;
  font-weight: 600;
}

/* Empty state */
.empty-state {
  text-align: center;
  padding: 56px 24px;
  border: 1px dashed var(--border-strong);
  border-radius: 14px;
  background: var(--surface);
}

.empty-title {
  margin: 0 0 6px;
  font-size: 1.05rem;
  font-weight: 600;
}

.empty-sub {
  margin: 0 0 18px;
  color: var(--ink-muted);
  font-size: 0.9rem;
}

.hidden {
  display: none !important;
}

/* Footer */
.site-footer {
  border-top: 1px solid var(--border);
  padding: 24px 0 36px;
  color: var(--ink-muted);
  font-size: 0.83rem;
}

.footer-inner {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 16px;
  flex-wrap: wrap;
}

.footer-links {
  display: flex;
  flex-wrap: wrap;
  gap: 6px 10px;
  font-family: var(--font-mono);
  font-size: 0.78rem;
}

.footer-links a {
  color: var(--ink-secondary);
  text-decoration: none;
  white-space: nowrap;
}

.footer-links a:hover {
  color: var(--accent);
}

/* Dialog */
.feedback-dialog {
  width: min(640px, 92vw);
  border: 1px solid var(--border-strong);
  border-radius: 14px;
  background: var(--surface);
  color: var(--ink);
  padding: 22px 24px;
  box-shadow: 0 24px 60px rgba(0, 0, 0, 0.25);
}

.feedback-dialog::backdrop {
  background: rgba(15, 17, 21, 0.55);
  backdrop-filter: blur(2px);
}

.dialog-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 10px;
}

.dialog-head h2 {
  margin: 0;
  font-family: var(--font-serif);
  font-size: 1.25rem;
}

.dialog-desc {
  margin: 0 0 14px;
  font-size: 0.88rem;
  color: var(--ink-secondary);
}

.yaml-preview {
  margin: 0;
  padding: 14px 16px;
  border-radius: 8px;
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  font-family: var(--font-mono);
  font-size: 0.8rem;
  overflow-x: auto;
  max-height: 280px;
}

.dialog-actions {
  margin-top: 16px;
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
}

.dialog-btns {
  display: flex;
  gap: 8px;
}

@media (max-width: 720px) {
  .container {
    padding: 0 12px;
  }
  .masthead {
    padding: 18px 0 16px;
  }
  .masthead-top {
    gap: 12px;
  }
  .site-title {
    font-size: 1.65rem;
  }
  .site-subtitle {
    font-size: 0.86rem;
    line-height: 1.5;
  }
  .masthead-actions {
    width: 100%;
    flex-wrap: nowrap;
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
    gap: 8px;
    padding-bottom: 2px;
  }
  .masthead-actions::-webkit-scrollbar,
  .filter-group::-webkit-scrollbar,
  .podcast-chapters::-webkit-scrollbar {
    display: none;
  }
  .editorial-note {
    margin-top: 12px;
    padding: 12px 14px;
  }
  .note-body {
    font-size: 0.93rem;
    line-height: 1.64;
  }
  .note-meta {
    gap: 6px 10px;
    font-size: 0.72rem;
  }
  .main-content {
    padding-top: 16px;
    padding-bottom: 48px;
  }
  .control-bar {
    gap: 10px;
    margin-bottom: 14px;
  }
  .filter-group {
    flex-wrap: nowrap;
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
    gap: 6px;
    padding-bottom: 2px;
  }
  .track-tab {
    white-space: nowrap;
    flex-shrink: 0;
    padding: 6px 12px;
    font-size: 0.81rem;
  }
  .control-right {
    display: grid;
    grid-template-columns: 1fr;
    gap: 8px;
  }
  .search-wrap {
    order: -1;
  }
  .segmented {
    max-width: 100%;
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
    width: fit-content;
  }
  .seg-btn {
    white-space: nowrap;
    flex-shrink: 0;
    padding: 6px 10px;
    font-size: 0.8rem;
  }
  .briefing-card {
    padding: 16px 14px;
    border-radius: 12px;
  }
  .card-title-zh {
    font-size: 1.15rem;
    line-height: 1.38;
  }
  .card-title-orig {
    font-size: 0.8rem;
    overflow-wrap: anywhere;
  }
  .proof-bar {
    padding: 7px 10px;
    font-size: 0.74rem;
    gap: 4px 10px;
  }
  .thesis-line {
    font-size: 0.92rem;
    padding-left: 11px;
  }
  .why-not-news {
    font-size: 0.85rem;
    padding: 9px 11px;
  }
  .insight-list {
    padding-left: 16px;
    font-size: 0.89rem;
  }
  /* Flatten Russian-nesting-doll padding on mobile news & study boxes */
  .news-cat-box {
    padding: 0;
    background: transparent;
    border: none;
  }
  .news-cat-title {
    margin: 4px 0 8px;
  }
  .news-item-row {
    padding: 10px 11px;
  }
  .news-item-head {
    flex-direction: column;
    gap: 3px;
  }
  .news-item-head a {
    font-size: 0.92rem;
    line-height: 1.45;
  }
  .study-drawer {
    padding: 12px 10px;
  }
  .study-context-box,
  .module-card,
  .pitfall-box,
  .playbook-box {
    padding: 11px 12px;
  }
  .deep-grid {
    grid-template-columns: 1fr;
    gap: 16px;
  }
  .card-actions {
    flex-direction: column;
    align-items: stretch;
    gap: 10px;
  }
  .action-left {
    justify-content: flex-start;
    gap: 8px;
  }
  .action-left .source-caption {
    width: 100%;
    font-size: 0.77rem;
  }
  .action-buttons {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    gap: 6px;
  }
  .state-btn {
    min-height: 36px;
    padding: 6px 8px;
    text-align: center;
  }
  /* Convert 4-column tradeoff table into clean stacked mobile cards */
  .tradeoff-table-wrap {
    overflow-x: visible;
  }
  .tradeoff-table,
  .tradeoff-table tbody,
  .tradeoff-table tr,
  .tradeoff-table td {
    display: block;
    width: 100%;
  }
  .tradeoff-table {
    background: transparent;
  }
  .tradeoff-table thead {
    display: none;
  }
  .tradeoff-table tr {
    margin-bottom: 10px;
    padding: 10px 12px;
    border-radius: 8px;
    background: var(--surface);
    border: 1px solid var(--border);
  }
  .tradeoff-table td {
    border: none;
    padding: 5px 0;
    font-size: 0.86rem;
    line-height: 1.58;
  }
  .tradeoff-table td + td {
    border-top: 1px dashed var(--border);
    margin-top: 4px;
    padding-top: 7px;
  }
  .tradeoff-table td::before {
    content: attr(data-label);
    display: block;
    font-family: var(--font-mono);
    font-size: 0.71rem;
    font-weight: 600;
    color: var(--accent);
    margin-bottom: 2px;
  }
  /* Full-width bottom-sheet modal on mobile */
  .study-dialog {
    width: 100vw;
    max-width: 100vw;
    max-height: 92vh;
    margin: auto 0 0;
    border-radius: 16px 16px 0 0;
    border-left: none;
    border-right: none;
    border-bottom: none;
  }
  .study-dialog-head {
    flex-direction: column;
    gap: 10px;
    padding: 14px 16px;
  }
  .study-dialog-head h2 {
    font-size: 1.12rem;
    line-height: 1.38;
  }
  .study-dialog-head .dialog-btns {
    width: 100%;
    justify-content: space-between;
  }
  .study-dialog-body {
    padding: 14px 14px 28px;
    max-height: calc(92vh - 125px);
  }
}

/* Podcast Player Bar */
.podcast-card {
  margin-top: 16px;
  padding: 16px 18px;
  border-radius: 12px;
  background: var(--surface);
  border: 1px solid var(--border-strong);
  box-shadow: var(--shadow-card);
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.podcast-top {
  display: flex;
  align-items: center;
  gap: 14px;
  min-width: 0;
}

.podcast-cover {
  width: 76px;
  height: 76px;
  border-radius: 10px;
  object-fit: cover;
  flex-shrink: 0;
  border: 1px solid var(--border);
}

.podcast-head {
  min-width: 0;
  flex: 1;
}

.podcast-title {
  margin: 3px 0 0;
  font-family: var(--font-serif);
  font-size: 1.06rem;
  line-height: 1.38;
  font-weight: 600;
  color: var(--ink);
}

.podcast-summary {
  margin: 4px 0 0;
  font-size: 0.85rem;
  color: var(--ink-secondary);
  line-height: 1.5;
  display: -webkit-box;
  -webkit-line-clamp: 2;
  -webkit-box-orient: vertical;
  overflow: hidden;
}

.podcast-tools {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
}

.podcast-speeds {
  display: inline-flex;
  gap: 4px;
}

.speed-chip {
  border: 1px solid var(--border-strong);
  background: var(--surface-subtle);
  color: var(--ink-secondary);
  height: 28px;
  padding: 0 7px;
  border-radius: 999px;
  font-family: var(--font-mono);
  font-size: 0.71rem;
  cursor: pointer;
}

.speed-chip.active {
  background: var(--accent);
  border-color: var(--accent);
  color: #fff;
}

.podcast-audio {
  width: 100%;
  height: 40px;
}

.podcast-chapters {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
}

.pod-ch-btn {
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--ink-secondary);
  padding: 5px 10px;
  border-radius: 6px;
  font-size: 0.77rem;
  text-align: left;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

.pod-ch-btn:hover {
  border-color: var(--accent);
  color: var(--ink);
}

.pod-ch-ts {
  font-family: var(--font-mono);
  color: var(--accent);
  font-weight: 600;
  flex-shrink: 0;
}

@media (max-width: 640px) {
  .podcast-card {
    margin-top: 12px;
    padding: 13px 14px;
    gap: 9px;
  }
  .podcast-cover {
    width: 60px;
    height: 60px;
    border-radius: 8px;
  }
  .podcast-title {
    font-size: 0.96rem;
  }
  .podcast-summary {
    display: none;
  }
  .podcast-chapters {
    flex-wrap: nowrap;
    overflow-x: auto;
    -webkit-overflow-scrolling: touch;
    scrollbar-width: none;
    padding-bottom: 2px;
  }
  .pod-ch-btn {
    white-space: nowrap;
    flex-shrink: 0;
  }
}
"""


APP_JS = r"""(() => {
  const STORAGE_KEY = "ai_signal_daily_state_v1";
  const THEME_KEY = "ai_signal_daily_theme_v1";

  const state = {
    data: null,
    activeDate: null,
    track: "all",
    format: "all",
    readFilter: "all",
    query: "",
    marks: loadMarks(),
  };

  function loadMarks() {
    try {
      const parsed = JSON.parse(localStorage.getItem(STORAGE_KEY) || "{}");
      return {
        read: parsed.read || {},
        saved: parsed.saved || {},
        noisy: parsed.noisy || {},
      };
    } catch {
      return { read: {}, saved: {}, noisy: {} };
    }
  }

  function saveMarks() {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(state.marks));
  }

  function initTheme() {
    const saved = localStorage.getItem(THEME_KEY);
    const prefersDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    const theme = saved || (prefersDark ? "dark" : "light");
    applyTheme(theme);
  }

  function applyTheme(theme) {
    document.documentElement.setAttribute("data-theme", theme);
    localStorage.setItem(THEME_KEY, theme);
    const icon = document.getElementById("theme-icon");
    if (icon) icon.textContent = theme === "dark" ? "☀" : "☾";
  }

  function formatDuration(seconds) {
    if (!seconds || seconds <= 0) return "";
    const h = Math.floor(seconds / 3600);
    const m = Math.floor((seconds % 3600) / 60);
    if (h > 0) return `${h}h ${m}m`;
    return `${m}m`;
  }

  function formatDateShort(iso) {
    if (!iso) return "";
    const d = new Date(iso);
    if (Number.isNaN(d.getTime())) return iso.slice(0, 10);
    return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
  }

  function escapeHtml(str) {
    return String(str || "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function chapterHref(entry, seconds) {
    if (!entry.url) return "#";
    if (entry.url.includes("youtube.com/watch") && seconds > 0) {
      const sep = entry.url.includes("?") ? "&" : "?";
      return `${entry.url}${sep}t=${seconds}s`;
    }
    return entry.url;
  }

  function currentDigest() {
    const digests = state.data?.digests || [];
    return digests.find((d) => d.date === state.activeDate) || digests[0] || null;
  }

  function renderIssueSelector() {
    const select = document.getElementById("issue-select");
    const digests = state.data?.digests || [];
    select.innerHTML = digests
      .map(
        (d) =>
          `<option value="${escapeHtml(d.date)}"${d.date === state.activeDate ? " selected" : ""}>` +
          `${escapeHtml(d.date)} (#${String(d.issue_number).padStart(3, "0")})</option>`
      )
      .join("");
  }

  function renderHeader(digest) {
    const site = state.data?.site || {};
    document.getElementById("site-title").textContent = site.title || "AI Signal Daily";
    document.getElementById("site-subtitle").textContent = site.subtitle || "";
    if (!digest) {
      document.getElementById("issue-badge").textContent = "NO ISSUES YET";
      document.getElementById("editorial-overview").textContent = "尚未生成日报，请运行 ai-signal run 或 ai-signal seed-demo。";
      document.getElementById("pipeline-meta").innerHTML = "";
      return;
    }
    document.getElementById("issue-badge").textContent =
      `ISSUE #${String(digest.issue_number).padStart(3, "0")} · ${digest.date}`;
    document.getElementById("editorial-overview").textContent = digest.editorial_overview || "";

    const rmBox = document.getElementById("learning-roadmap-box");
    const rmBody = document.getElementById("learning-roadmap");
    if (digest.learning_roadmap) {
      rmBody.textContent = digest.learning_roadmap;
      rmBox.classList.remove("hidden");
      if (window.innerWidth > 720) {
        rmBox.setAttribute("open", "");
      } else {
        rmBox.removeAttribute("open");
      }
    } else {
      rmBox.classList.add("hidden");
    }

    const st = digest.stats || {};
    const dossierCount = (digest.entries || []).filter((e) => e.study_dossier).length;
    const pills = [
      `入选 ${digest.entries.length} 条`,
      dossierCount ? `含全文深度研学讲义 ${dossierCount} 篇` : "",
      st.ingested_total ? `抓取 ${st.ingested_total} → 初筛 ${st.after_stage1_triage} → 深度评估 ${st.stage2_evaluated}` : "",
      st.transcripts_fetched ? `字幕/逐字稿覆盖 ${st.transcripts_fetched} 条` : "",
      st.llm_model && st.llm_model !== "none" ? `Model: ${st.llm_model}` : "",
    ].filter(Boolean);
    document.getElementById("pipeline-meta").innerHTML = pills.map((p) => `<span>${escapeHtml(p)}</span>`).join("");
    renderPodcastPlayer(digest);
  }

  function renderPodcastPlayer(digest) {
    const card = document.getElementById("podcast-card");
    const ep = digest?.podcast;
    if (!card || !ep || !ep.audio_rel_path) {
      if (card) card.classList.add("hidden");
      return;
    }
    card.classList.remove("hidden");
    const mins = Math.max(1, Math.round((ep.duration_seconds || 0) / 60));
    document.getElementById("podcast-badge").textContent =
      `EP #${String(digest.issue_number).padStart(3, "0")} · 约 ${mins} 分钟 · 零废话音频版`;
    document.getElementById("podcast-title").textContent = ep.episode_title || `Issue #${digest.issue_number} 音频版`;
    document.getElementById("podcast-summary").textContent = ep.summary || "";

    const coverEl = document.getElementById("podcast-cover");
    const coverRel = state.data?.site?.podcast_cover || "assets/podcast-cover.jpg";
    if (coverEl) coverEl.setAttribute("src", `./${coverRel.replace(/^\/+/, "")}`);
    const audioEl = document.getElementById("podcast-audio");
    const srcPath = `./${ep.audio_rel_path.replace(/^\/+/, "")}`;
    if (audioEl.getAttribute("src") !== srcPath) {
      audioEl.setAttribute("src", srcPath);
    }

    const chWrap = document.getElementById("podcast-chapters");
    const chapters = ep.chapters || [];
    chWrap.innerHTML = chapters
      .map(
        (c) =>
          `<button type="button" class="pod-ch-btn" data-sec="${Number(c.seconds || 0)}">` +
          `<span class="pod-ch-ts">${escapeHtml(c.timestamp)}</span>` +
          `<span>${escapeHtml(c.title)}</span></button>`
      )
      .join("");
    chWrap.querySelectorAll(".pod-ch-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const sec = Number(btn.dataset.sec || 0);
        audioEl.currentTime = sec;
        audioEl.play().catch(() => {});
      });
    });

    document.querySelectorAll("#podcast-speeds .speed-chip").forEach((btn) => {
      btn.onclick = () => {
        const rate = Number(btn.dataset.rate || 1);
        document.querySelectorAll("#podcast-speeds .speed-chip").forEach((b) => b.classList.toggle("active", b === btn));
        audioEl.playbackRate = rate;
      };
    });

    const copyBtn = document.getElementById("copy-podcast-rss-btn");
    copyBtn.onclick = async () => {
      const base = (state.data?.site?.base_url || window.location.origin || "").replace(/\/+$/, "");
      const rssUrl = `${base}/podcast.xml`;
      try {
        await navigator.clipboard.writeText(rssUrl);
        copyBtn.textContent = "已复制 podcast.xml ✓";
        setTimeout(() => (copyBtn.textContent = "复制小宇宙 RSS"), 1800);
      } catch {
        window.open("./podcast.xml", "_blank");
      }
    };
  }

  function renderTrackTabs(digest) {
    const container = document.getElementById("track-filters");
    const entries = digest?.entries || [];
    const counts = { all: entries.length };
    for (const e of entries) {
      counts[e.track] = (counts[e.track] || 0) + 1;
    }

    const tracks = state.data?.tracks || {};
    const buttons = [
      { id: "all", label: "全部精选", count: counts.all },
      ...Object.entries(tracks).map(([id, cfg]) => ({
        id,
        label: cfg.label,
        count: counts[id] || 0,
      })),
    ];

    container.innerHTML = buttons
      .map(
        (b) =>
          `<button type="button" class="track-tab${state.track === b.id ? " active" : ""}" data-track="${escapeHtml(b.id)}">` +
          `${escapeHtml(b.label)} <span class="count">${b.count}</span></button>`
      )
      .join("");

    container.querySelectorAll(".track-tab").forEach((btn) => {
      btn.addEventListener("click", () => {
        state.track = btn.dataset.track;
        renderAll();
      });
    });
  }

  function matchesFilters(entry) {
    if (state.track !== "all" && entry.track !== state.track) return false;
    if (state.format === "video" && entry.media_format !== "video") return false;
    if (state.format === "podcast" && entry.media_format !== "podcast") return false;
    if (state.format === "paper" && entry.media_format !== "paper") return false;
    if (state.format === "news_digest" && entry.media_format !== "news_digest") return false;
    if (
      state.format === "radar" &&
      entry.discovery_layer !== "people_radar" &&
      entry.discovery_layer !== "topic_radar" &&
      entry.discovery_layer !== "community_hn"
    ) {
      return false;
    }
    if (state.readFilter === "unread" && state.marks.read[entry.item_id]) return false;
    if (state.readFilter === "saved" && !state.marks.saved[entry.item_id]) return false;

    if (state.query) {
      const q = state.query.toLowerCase();
      const blob = [
        entry.zh_title,
        entry.original_title,
        entry.one_line_thesis,
        entry.why_not_news,
        entry.source_name,
        entry.author,
        entry.matched_person,
        ...(entry.key_insights || []),
        ...(entry.tags || []),
      ]
        .join(" ")
        .toLowerCase();
      if (!blob.includes(q)) return false;
    }
    return true;
  }

  function renderRubricRows(rubric) {
    const dims = [
      ["研发养分", rubric.rd_nourishment],
      ["前沿深度", rubric.frontier_depth],
      ["第一性原理", rubric.first_principles],
      ["长期保鲜", rubric.longevity],
      ["信息密度", rubric.signal_density],
      ["引证讨论", rubric.community_citation ?? 7.0],
    ];
    return dims
      .map(([name, val]) => {
        const pct = Math.max(0, Math.min(100, Number(val || 0) * 10));
        return (
          `<div class="rubric-row">` +
          `<span class="rubric-name">${name}</span>` +
          `<div class="rubric-bar"><div class="rubric-fill" style="width:${pct}%"></div></div>` +
          `<span class="rubric-num">${Number(val || 0).toFixed(1)}</span>` +
          `</div>`
        );
      })
      .join("");
  }

  function transcriptBadgeLabel(entry) {
    const src = entry.transcript_source || "none";
    const words = Number(entry.transcript_words || 0);
    if (!words || src === "none" || src === "show_notes") return "";
    if (src === "news_rss_hn") return `全球一手源聚合`;
    const wLabel = words >= 1000 ? `${(words / 1000).toFixed(1)}k 词` : `${words} 词`;
    if (src === "arxiv_html") return `论文全文 · ${wLabel}`;
    if (src === "arxiv_abstract") return `论文摘要 · ${wLabel}`;
    if (src.startsWith("local_asr")) return `本地高精度转写 · ${wLabel}`;
    if (src.includes("podcast")) return `官方逐字稿 · ${wLabel}`;
    return `完整字幕 · ${wLabel}`;
  }

  function renderNewsDigestHtml(entry) {
    const items = entry.news_items || [];
    if (!items.length) return "";
    const grouped = {};
    items.forEach((ni) => {
      const cat = ni.category || "产业与动态";
      if (!grouped[cat]) grouped[cat] = [];
      grouped[cat].push(ni);
    });
    return (
      `<div class="news-digest-wrap">` +
      Object.entries(grouped)
        .map(
          ([cat, list]) =>
            `<div class="news-cat-box">` +
            `<div class="news-cat-title">${escapeHtml(cat)}（${list.length}）</div>` +
            `<ul class="news-item-list">` +
            list
              .map(
                (ni) =>
                  `<li class="news-item-row">` +
                  `<div class="news-item-head">` +
                  `<a href="${escapeHtml(ni.url)}" target="_blank" rel="noopener">${escapeHtml(ni.headline)} ↗</a>` +
                  `<span class="ref-metric">${escapeHtml(ni.heat_label || ni.source_name || "")}</span>` +
                  `</div>` +
                  `<p class="news-item-summary">${escapeHtml(ni.summary)}</p>` +
                  `</li>`
              )
              .join("") +
            `</ul></div>`
        )
        .join("") +
      `</div>`
    );
  }

  function renderStudyDossierHtml(entry) {
    const sd = entry.study_dossier;
    if (!sd) return "";

    const modulesHtml = (sd.deep_modules || [])
      .map((m, idx) => {
        const detHtml = (m.technical_details || []).map((d) => `<li>${escapeHtml(d)}</li>`).join("");
        const tsBadge = m.timestamp
          ? `<a class="chapter-link" href="${escapeHtml(chapterHref(entry, m.seconds || 0))}" target="_blank" rel="noopener"><span class="chapter-ts">[${escapeHtml(m.timestamp)}]</span></a>`
          : "";
        return (
          `<div class="module-card">` +
          `<div class="module-head"><h4 class="module-title">${String(idx + 1).padStart(2, "0")}. ${escapeHtml(m.heading)}</h4>${tsBadge}</div>` +
          `<p class="module-arg">${escapeHtml(m.core_argument)}</p>` +
          (detHtml ? `<ul class="insight-list">${detHtml}</ul>` : "") +
          (m.evidence_or_numbers ? `<div class="evidence-box"><strong>实证数据 / 案例：</strong>${escapeHtml(m.evidence_or_numbers)}</div>` : "") +
          `</div>`
        );
      })
      .join("");

    const tradeoffRows = (sd.tradeoff_matrix || [])
      .map(
        (c) =>
          `<tr>` +
          `<td data-label="议题"><strong>${escapeHtml(c.topic)}</strong></td>` +
          `<td data-label="方案 A">${escapeHtml(c.approach_a)}</td>` +
          `<td data-label="方案 B">${escapeHtml(c.approach_b)}</td>` +
          `<td data-label="工程结论">${escapeHtml(c.tradeoff_verdict)}</td>` +
          `</tr>`
      )
      .join("");

    const pitfallsHtml = (sd.pitfalls_and_antipatterns || []).map((p) => `<li>${escapeHtml(p)}</li>`).join("");
    const playbookHtml = (sd.engineering_playbook || []).map((p) => `<li>${escapeHtml(p)}</li>`).join("");
    const qaHtml = (sd.mastery_checks || [])
      .map(
        (mc, idx) =>
          `<details class="qa-item"><summary>Q${idx + 1}：${escapeHtml(mc.question)}</summary>` +
          `<p class="qa-answer"><strong>参考要点：</strong>${escapeHtml(mc.answer_key)}</p></details>`
      )
      .join("");
    const glossaryHtml = (sd.glossary || []).map((g) => `<div class="glossary-item">${escapeHtml(g)}</div>`).join("");
    const cs = entry.community_signals || {};
    const refs = cs.references || [];
    const reactions = (sd.community_reactions && sd.community_reactions.length)
      ? sd.community_reactions
      : [...(cs.hn_top_comments || []), ...(cs.x_top_posts || [])];
    const kindLabels = { paper: "论文", github: "开源", hn_discussion: "HN讨论", x_discussion: "X讨论", web: "引用" };
    const refsHtml = refs
      .map(
        (r) =>
          `<li class="ref-item">` +
          `<span class="ref-kind">${escapeHtml(kindLabels[r.kind] || "引用")}</span>` +
          `<a href="${escapeHtml(r.url)}" target="_blank" rel="noopener">${escapeHtml(r.title)}</a>` +
          (r.metric_label ? `<span class="ref-metric">${escapeHtml(r.metric_label)}</span>` : "") +
          `</li>`
      )
      .join("");
    const reactionsHtml = reactions.map((x) => `<li>${escapeHtml(x)}</li>`).join("");

    return (
      `<div class="study-content">` +
      (sd.problem_context
        ? `<div><div class="study-block-title">背景与卡点</div><div class="study-context-box">${escapeHtml(sd.problem_context)}</div></div>`
        : "") +
      (modulesHtml ? `<div><div class="study-block-title">正文精讲</div><div style="display:flex;flex-direction:column;gap:12px">${modulesHtml}</div></div>` : "") +
      (tradeoffRows
        ? `<div><div class="study-block-title">关键方案取舍</div><div class="tradeoff-table-wrap"><table class="tradeoff-table"><thead><tr><th>议题</th><th>方案 A</th><th>方案 B</th><th>工程结论</th></tr></thead><tbody>${tradeoffRows}</tbody></table></div></div>`
        : "") +
      (pitfallsHtml || playbookHtml
        ? `<div class="study-two-col">` +
          `<div class="pitfall-box"><div class="study-block-title" style="margin-bottom:6px">常见坑与反例</div><ul class="insight-list">${pitfallsHtml}</ul></div>` +
          `<div class="playbook-box"><div class="study-block-title" style="color:var(--track-agent-ink);margin-bottom:6px">项目实操建议</div><ul class="insight-list">${playbookHtml}</ul></div>` +
          `</div>`
        : "") +
      (qaHtml ? `<div><div class="study-block-title">自测题（点开看思路）</div>${qaHtml}</div>` : "") +
      (glossaryHtml ? `<div><div class="study-block-title">名词速查</div><div class="glossary-grid">${glossaryHtml}</div></div>` : "") +
      (refsHtml || reactionsHtml
        ? `<div><div class="study-block-title">引证来源与社区评议（References & Peer Discussion）</div>` +
          (refsHtml ? `<ul class="ref-list">${refsHtml}</ul>` : "") +
          (reactionsHtml ? `<ul class="insight-list" style="margin-top:8px">${reactionsHtml}</ul>` : "") +
          `</div>`
        : "") +
      `</div>`
    );
  }

  function buildStudyMarkdown(entry) {
    const sd = entry.study_dossier;
    const lines = [
      `# #${String(entry.rank).padStart(2, "0")} ${entry.zh_title}`,
      "",
      `- 原题: [${entry.original_title}](${entry.url})`,
      `- 来源: ${entry.source_name} | 方向: ${entry.track_label} | 综合分: ${Number(entry.composite_score).toFixed(1)}/10`,
      "",
      `> **核心命题**: ${entry.one_line_thesis}`,
      "",
    ];
    if (!sd) return lines.join("\n");
    if (sd.problem_context) lines.push("## 背景与卡点", "", sd.problem_context, "");
    if ((sd.deep_modules || []).length) {
      lines.push("## 正文精讲", "");
      sd.deep_modules.forEach((m, i) => {
        lines.push(`### ${i + 1}. ${m.heading}${m.timestamp ? ` (${m.timestamp})` : ""}`, "", m.core_argument, "");
        (m.technical_details || []).forEach((d) => lines.push(`- ${d}`));
        if (m.evidence_or_numbers) lines.push(`- **实证数据 / 案例**: ${m.evidence_or_numbers}`);
        lines.push("");
      });
    }
    if ((sd.tradeoff_matrix || []).length) {
      lines.push("## 关键方案取舍", "", "| 议题 | 方案 A | 方案 B | 工程结论 |", "| --- | --- | --- | --- |");
      sd.tradeoff_matrix.forEach((c) => lines.push(`| ${c.topic} | ${c.approach_a} | ${c.approach_b} | ${c.tradeoff_verdict} |`));
      lines.push("");
    }
    if ((sd.pitfalls_and_antipatterns || []).length) {
      lines.push("## 常见坑与反例", "");
      sd.pitfalls_and_antipatterns.forEach((p) => lines.push(`- ${p}`));
      lines.push("");
    }
    if ((sd.engineering_playbook || []).length) {
      lines.push("## 项目实操建议", "");
      sd.engineering_playbook.forEach((p) => lines.push(`- [ ] ${p}`));
      lines.push("");
    }
    if ((sd.mastery_checks || []).length) {
      lines.push("## 自测题", "");
      sd.mastery_checks.forEach((mc, i) => {
        lines.push(`- **Q${i + 1}**: ${mc.question}`);
        lines.push(`  - 参考思路: ${mc.answer_key}`);
      });
      lines.push("");
    }
    if ((sd.glossary || []).length) {
      lines.push("## 名词速查", "");
      sd.glossary.forEach((g) => lines.push(`- ${g}`));
      lines.push("");
    }
    const cs = entry.community_signals || {};
    if ((cs.references || []).length) {
      lines.push("## 引证来源（References）", "");
      cs.references.forEach((r) => lines.push(`- [${r.title}](${r.url}) — ${r.metric_label || r.kind}`));
      lines.push("");
    }
    if ((sd.community_reactions || []).length) {
      lines.push("## 社区同行评议", "");
      sd.community_reactions.forEach((x) => lines.push(`- ${x}`));
    }
    return lines.join("\n");
  }

  let activeStudyEntry = null;

  function openStudyDialog(entry) {
    activeStudyEntry = entry;
    const dialog = document.getElementById("study-dialog");
    document.getElementById("study-dialog-meta").textContent =
      `#${String(entry.rank).padStart(2, "0")} · ${entry.track_label} · 预计精读 ${entry.study_dossier?.estimated_study_minutes || 10} 分钟`;
    document.getElementById("study-dialog-title").textContent = entry.zh_title;
    document.getElementById("study-dialog-body").innerHTML =
      `<p class="thesis-line" style="margin-top:0">${escapeHtml(entry.one_line_thesis)}</p>` +
      renderStudyDossierHtml(entry);
    dialog.showModal();
  }

  function renderEntries(digest) {
    const listEl = document.getElementById("briefing-list");
    const emptyEl = document.getElementById("empty-state");
    const allEntries = digest?.entries || [];
    const filtered = allEntries.filter(matchesFilters);

    const readCount = allEntries.filter((e) => state.marks.read[e.item_id]).length;
    const savedCount = allEntries.filter((e) => state.marks.saved[e.item_id]).length;
    document.getElementById("results-count").textContent = `显示 ${filtered.length} / ${allEntries.length} 条精选`;
    document.getElementById("reading-progress").textContent =
      `已读 ${readCount}/${allEntries.length} · 收藏 ${savedCount}`;

    if (filtered.length === 0) {
      listEl.innerHTML = "";
      emptyEl.classList.remove("hidden");
      return;
    }
    emptyEl.classList.add("hidden");

    listEl.innerHTML = filtered
      .map((entry) => {
        const isRead = Boolean(state.marks.read[entry.item_id]);
        const isSaved = Boolean(state.marks.saved[entry.item_id]);
        const isNoisy = Boolean(state.marks.noisy[entry.item_id]);
        const dur = formatDuration(entry.duration_seconds);
        const fmtMap = { video: "VIDEO", podcast: "PODCAST", paper: "PAPER", news_digest: "NEWS" };
        const fmtLabel = fmtMap[entry.media_format] || String(entry.media_format || "").toUpperCase();
        const isRadar = entry.discovery_layer === "people_radar" || entry.discovery_layer === "topic_radar" || entry.discovery_layer === "community_hn";
        const trBadge = transcriptBadgeLabel(entry);
        const hasDossier = Boolean(entry.study_dossier && (entry.study_dossier.deep_modules || []).length);
        const hasNewsItems = Boolean(entry.news_items && entry.news_items.length);

        const insightsHtml = (entry.key_insights || [])
          .map((item) => `<li>${escapeHtml(item)}</li>`)
          .join("");
        const takeawaysHtml = (entry.rd_takeaways || [])
          .map((item) => `<li>${escapeHtml(item)}</li>`)
          .join("");
        const chaptersHtml = (entry.chapters || [])
          .map(
            (c) =>
              `<li><a class="chapter-link" href="${escapeHtml(chapterHref(entry, c.seconds))}" target="_blank" rel="noopener">` +
              `<span class="chapter-ts">[${escapeHtml(c.timestamp)}]</span>` +
              `<span>${escapeHtml(c.title)}</span></a></li>`
          )
          .join("");
        const tagsHtml = (entry.tags || [])
          .map((t) => `<span class="tag-chip">#${escapeHtml(t)}</span>`)
          .join("");

        return `
          <article class="briefing-card${isRead ? " is-read" : ""}${isNoisy ? " is-noisy" : ""}" data-id="${escapeHtml(entry.item_id)}">
            <div class="card-meta-row">
              <div class="meta-left">
                <span class="rank-num">#${String(entry.rank).padStart(2, "0")}</span>
                <span class="track-badge track-${escapeHtml(entry.track)}">${escapeHtml(entry.track_label)}</span>
                <span class="meta-pill">${fmtLabel}${dur ? " · " + dur : ""}</span>
                <span class="meta-pill">${escapeHtml(entry.language.toUpperCase())}</span>
                ${trBadge ? `<span class="grounding-pill">${escapeHtml(trBadge)}</span>` : ""}
                ${isRadar ? `<span class="radar-badge">${escapeHtml(entry.discovery_label || "动态雷达发现")}</span>` : ""}
              </div>
              <div class="score-box" title="六维加权综合信号分">
                <span class="score-val">${Number(entry.composite_score).toFixed(1)}</span>
                <span class="score-max">/ 10</span>
              </div>
            </div>

            <h2 class="card-title-zh">
              <a href="${escapeHtml(entry.url)}" target="_blank" rel="noopener">${escapeHtml(entry.zh_title)}</a>
            </h2>
            <p class="card-title-orig">${escapeHtml(entry.original_title)}</p>
            ${
              entry.community_signals && (entry.community_signals.proof_summary || entry.community_signals.x_search_url || entry.community_signals.hn_url)
                ? `<div class="proof-bar">` +
                  (entry.community_signals.proof_summary
                    ? `<span>引证与讨论：${escapeHtml(entry.community_signals.proof_summary)}</span>`
                    : `<span>社区讨论入口：</span>`) +
                  (entry.community_signals.hn_url
                    ? `<a href="${escapeHtml(entry.community_signals.hn_url)}" target="_blank" rel="noopener">HN 讨论 ↗</a>`
                    : "") +
                  (entry.community_signals.x_search_url
                    ? `<a href="${escapeHtml(entry.community_signals.x_search_url)}" target="_blank" rel="noopener">X 讨论 ↗</a>`
                    : "") +
                  `</div>`
                : ""
            }

            <p class="thesis-line">${escapeHtml(entry.one_line_thesis)}</p>

            <div class="why-not-news">
              <strong>为什么值得看：</strong>${escapeHtml(entry.why_not_news)}
            </div>

            <div class="section-head">要点速览</div>
            <ul class="insight-list">${insightsHtml}</ul>

            ${hasNewsItems ? renderNewsDigestHtml(entry) : ""}

            ${
              hasDossier
                ? `<details class="study-drawer">
                    <summary>
                      <span>📖 展开全文讲义（约 ${entry.study_dossier.estimated_study_minutes || 12} 分钟读完）</span>
                      <span class="mono-muted">${(entry.study_dossier.deep_modules || []).length} 节正文 · ${(entry.study_dossier.tradeoff_matrix || []).length} 组对比 · ${(entry.study_dossier.mastery_checks || []).length} 道自测</span>
                    </summary>
                    ${renderStudyDossierHtml(entry)}
                  </details>`
                : ""
            }

            <details class="deep-drawer">
              <summary>展开深度详情（可落地启发 · 六维评分${chaptersHtml ? " · 章节跳转" : ""}）</summary>
              <div class="deep-grid">
                <div>
                  ${takeawaysHtml ? `<div class="section-head" style="margin-top:0">可落地研发启发</div><ul class="insight-list">${takeawaysHtml}</ul>` : ""}
                  ${entry.notable_quote ? `<blockquote class="quote-block">“${escapeHtml(entry.notable_quote)}”</blockquote>` : ""}
                  ${entry.target_audience ? `<p class="source-caption" style="margin-top:12px"><strong>适合人群：</strong>${escapeHtml(entry.target_audience)}</p>` : ""}
                </div>
                <div>
                  <div class="section-head" style="margin-top:0">六维信号评估</div>
                  <div class="rubric-list">${renderRubricRows(entry.rubric || {})}</div>
                  ${chaptersHtml ? `<div class="section-head">关键章节</div><ul class="chapter-list">${chaptersHtml}</ul>` : ""}
                </div>
              </div>
              ${tagsHtml ? `<div class="tag-row">${tagsHtml}</div>` : ""}
            </details>

            <div class="card-actions">
              <div class="action-left">
                ${
                  hasDossier
                    ? `<button type="button" class="btn btn-primary open-study-btn" data-id="${escapeHtml(entry.item_id)}">📖 沉浸精读讲义</button>`
                    : ""
                }
                ${
                  entry.media_format !== "news_digest"
                    ? `<a class="btn ${hasDossier ? "btn-quiet" : "btn-primary"}" href="${escapeHtml(entry.url)}" target="_blank" rel="noopener">
                  ${
                    { video: "原视频 ↗", podcast: "原播客 ↗", paper: "原论文 ↗" }[entry.media_format] || "原文链接 ↗"
                  }
                </a>`
                    : ""
                }
                <span class="source-caption">${escapeHtml(entry.source_name)} · ${formatDateShort(entry.published_at)}</span>
              </div>
              <div class="action-buttons">
                <button type="button" class="state-btn${isRead ? " active-read" : ""}" data-action="read" data-id="${escapeHtml(entry.item_id)}">
                  ${isRead ? "✓ 已读" : "标为已读"}
                </button>
                <button type="button" class="state-btn${isSaved ? " active-saved" : ""}" data-action="saved" data-id="${escapeHtml(entry.item_id)}">
                  ${isSaved ? "★ 已收藏" : "☆ 收藏"}
                </button>
                <button type="button" class="state-btn${isNoisy ? " active-noisy" : ""}" data-action="noisy" data-id="${escapeHtml(entry.item_id)}">
                  ${isNoisy ? "✕ 已标太水" : "太水"}
                </button>
              </div>
            </div>
          </article>
        `;
      })
      .join("");

    listEl.querySelectorAll(".open-study-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const id = btn.dataset.id;
        const found = allEntries.find((e) => e.item_id === id);
        if (found) openStudyDialog(found);
      });
    });

    listEl.querySelectorAll(".state-btn").forEach((btn) => {
      btn.addEventListener("click", () => {
        const action = btn.dataset.action;
        const id = btn.dataset.id;
        if (state.marks[action][id]) {
          delete state.marks[action][id];
        } else {
          state.marks[action][id] = true;
          if (action === "saved") delete state.marks.noisy[id];
          if (action === "noisy") delete state.marks.saved[id];
        }
        saveMarks();
        renderEntries(currentDigest());
      });
    });
  }

  function buildFeedbackYaml() {
    const allEntries = (state.data?.digests || []).flatMap((d) => d.entries || []);
    const boostSet = new Set();
    const noisyChannels = new Set();
    const noisyTags = new Set();
    let savedN = 0;
    let noisyN = 0;

    for (const e of allEntries) {
      if (state.marks.saved[e.item_id]) {
        savedN += 1;
        (e.tags || []).forEach((t) => boostSet.add(t));
        if (e.matched_person) boostSet.add(e.matched_person);
      }
      if (state.marks.noisy[e.item_id]) {
        noisyN += 1;
        noisyChannels.add(e.source_name);
        (e.tags || []).slice(0, 2).forEach((t) => noisyTags.add(t));
      }
    }

    const fmtList = (items) =>
      items.length ? "\n" + items.map((x) => `    - "${x.replace(/"/g, '\\"')}"`).join("\n") : " []";

    const yamlText =
      `user_feedback:\n` +
      `  boost_keywords:${fmtList([...boostSet])}\n` +
      `  blocked_channels:${fmtList([...noisyChannels])}\n` +
      `  blocked_keywords:${fmtList([...noisyTags])}\n`;

    return { yamlText, savedN, noisyN };
  }

  function renderQualityDialog() {
    const body = document.getElementById("quality-spec-body");
    const qd = state.data?.quality_definition;
    if (!qd) {
      body.innerHTML = "<p class='dialog-desc'>尚未配置编审定义。</p>";
      return;
    }
    const dimsHtml = Object.values(qd.dimensions || {})
      .map(
        (d) =>
          `<div style="margin-bottom:12px;padding-bottom:10px;border-bottom:1px solid var(--border)">` +
          `<div style="font-weight:600;margin-bottom:3px">${escapeHtml(d.name)} <span class="mono-muted">(${Math.round((d.weight || 0) * 100)}%)</span></div>` +
          `<div style="font-size:0.86rem;color:var(--ink-secondary);margin-bottom:4px">${escapeHtml(d.question)}</div>` +
          `<div style="font-size:0.8rem;color:var(--track-agent-ink)">✓ 高分：${escapeHtml(d.anchor_high)}</div>` +
          `<div style="font-size:0.8rem;color:var(--accent)">✕ 低分：${escapeHtml(d.anchor_low)}</div>` +
          `</div>`
      )
      .join("");
    const goldHtml = (qd.calibration_anchors?.gold_9_5 || [])
      .map((x) => `<li>${escapeHtml(x)}</li>`)
      .join("");
    const rejectHtml = (qd.calibration_anchors?.reject_below_5 || [])
      .map((x) => `<li>${escapeHtml(x)}</li>`)
      .join("");
    body.innerHTML =
      `<p class="thesis-line" style="margin-top:0;margin-bottom:16px">${escapeHtml(qd.core_principle)}</p>` +
      `<div class="section-head" style="margin-top:0">六维量化标尺（综合分 ≥ 7.2 才入选）</div>` +
      dimsHtml +
      (goldHtml ? `<div class="section-head">9.5 分标杆示例</div><ul class="insight-list">${goldHtml}</ul>` : "") +
      (rejectHtml ? `<div class="section-head">5 分以下一票否决反例</div><ul class="insight-list">${rejectHtml}</ul>` : "");
  }

  function renderAll() {
    const digest = currentDigest();
    renderHeader(digest);
    renderTrackTabs(digest);
    renderEntries(digest);
  }

  function bindEvents() {
    document.getElementById("issue-select").addEventListener("change", (ev) => {
      state.activeDate = ev.target.value;
      renderAll();
    });

    document.querySelectorAll("[data-format]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-format]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.format = btn.dataset.format;
        renderEntries(currentDigest());
      });
    });

    document.querySelectorAll("[data-state]").forEach((btn) => {
      btn.addEventListener("click", () => {
        document.querySelectorAll("[data-state]").forEach((b) => b.classList.remove("active"));
        btn.classList.add("active");
        state.readFilter = btn.dataset.state;
        renderEntries(currentDigest());
      });
    });

    document.getElementById("search-input").addEventListener("input", (ev) => {
      state.query = ev.target.value.trim();
      renderEntries(currentDigest());
    });

    document.getElementById("reset-filters-btn").addEventListener("click", () => {
      state.track = "all";
      state.format = "all";
      state.readFilter = "all";
      state.query = "";
      document.getElementById("search-input").value = "";
      document.querySelectorAll("[data-format]").forEach((b) => b.classList.toggle("active", b.dataset.format === "all"));
      document.querySelectorAll("[data-state]").forEach((b) => b.classList.toggle("active", b.dataset.state === "all"));
      renderAll();
    });

    document.getElementById("theme-toggle").addEventListener("click", () => {
      const cur = document.documentElement.getAttribute("data-theme") || "light";
      applyTheme(cur === "dark" ? "light" : "dark");
    });

    const qDialog = document.getElementById("quality-dialog");
    document.getElementById("quality-spec-btn").addEventListener("click", () => {
      renderQualityDialog();
      qDialog.showModal();
    });
    document.getElementById("close-quality-btn").addEventListener("click", () => qDialog.close());

    const studyDialog = document.getElementById("study-dialog");
    document.getElementById("close-study-btn").addEventListener("click", () => studyDialog.close());
    document.getElementById("copy-study-md-btn").addEventListener("click", async () => {
      if (!activeStudyEntry) return;
      try {
        await navigator.clipboard.writeText(buildStudyMarkdown(activeStudyEntry));
        const btn = document.getElementById("copy-study-md-btn");
        btn.textContent = "已复制讲义 ✓";
        setTimeout(() => (btn.textContent = "复制完整 Markdown"), 1600);
      } catch {
        // Ignore clipboard errors
      }
    });

    const dialog = document.getElementById("feedback-dialog");
    document.getElementById("export-feedback-btn").addEventListener("click", () => {
      const { yamlText, savedN, noisyN } = buildFeedbackYaml();
      document.getElementById("feedback-yaml").textContent = yamlText;
      document.getElementById("feedback-summary").textContent = `基于 ${savedN} 条收藏 · ${noisyN} 条太水标记`;
      dialog.showModal();
    });
    document.getElementById("close-dialog-btn").addEventListener("click", () => dialog.close());
    document.getElementById("copy-yaml-btn").addEventListener("click", async () => {
      const text = document.getElementById("feedback-yaml").textContent;
      try {
        await navigator.clipboard.writeText(text);
        const btn = document.getElementById("copy-yaml-btn");
        btn.textContent = "已复制 ✓";
        setTimeout(() => (btn.textContent = "复制 YAML"), 1600);
      } catch {
        // Fallback selection
      }
    });
    document.getElementById("clear-feedback-btn").addEventListener("click", () => {
      state.marks = { read: {}, saved: {}, noisy: {} };
      saveMarks();
      renderEntries(currentDigest());
      const { yamlText, savedN, noisyN } = buildFeedbackYaml();
      document.getElementById("feedback-yaml").textContent = yamlText;
      document.getElementById("feedback-summary").textContent = `基于 ${savedN} 条收藏 · ${noisyN} 条太水标记`;
    });
  }

  async function boot() {
    initTheme();
    bindEvents();
    try {
      if (window.__AI_SIGNAL_DATA__) {
        state.data = window.__AI_SIGNAL_DATA__;
      } else {
        const resp = await fetch("./data/digests.json");
        state.data = await resp.json();
      }
      const digests = state.data?.digests || [];
      state.activeDate = digests[0]?.date || null;
      renderIssueSelector();
      renderAll();
    } catch (err) {
      document.getElementById("editorial-overview").textContent = `加载数据失败：${err}`;
    }
  }

  boot();
})();
"""
