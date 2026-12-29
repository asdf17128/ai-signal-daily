(() => {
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

    const st = digest.stats || {};
    const pills = [
      `入选 ${digest.entries.length} 条`,
      st.ingested_total ? `抓取 ${st.ingested_total} → 初筛 ${st.after_stage1_triage} → 深度评估 ${st.stage2_evaluated}` : "",
      st.transcripts_fetched ? `字幕/逐字稿覆盖 ${st.transcripts_fetched} 条` : "",
      st.llm_model && st.llm_model !== "none" ? `Model: ${st.llm_model}` : "",
    ].filter(Boolean);
    document.getElementById("pipeline-meta").innerHTML = pills.map((p) => `<span>${escapeHtml(p)}</span>`).join("");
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
    if (state.format === "radar" && entry.discovery_layer !== "people_radar" && entry.discovery_layer !== "topic_radar") {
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
        const fmtLabel = entry.media_format === "video" ? "VIDEO" : "PODCAST";
        const isRadar = entry.discovery_layer === "people_radar" || entry.discovery_layer === "topic_radar" || entry.discovery_layer === "community_hn";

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
                ${isRadar ? `<span class="radar-badge">${escapeHtml(entry.discovery_label || "动态雷达发现")}</span>` : ""}
              </div>
              <div class="score-box" title="五维加权综合信号分">
                <span class="score-val">${Number(entry.composite_score).toFixed(1)}</span>
                <span class="score-max">/ 10</span>
              </div>
            </div>

            <h2 class="card-title-zh">
              <a href="${escapeHtml(entry.url)}" target="_blank" rel="noopener">${escapeHtml(entry.zh_title)}</a>
            </h2>
            <p class="card-title-orig">${escapeHtml(entry.original_title)}</p>

            <p class="thesis-line">${escapeHtml(entry.one_line_thesis)}</p>

            <div class="why-not-news">
              <strong>为什么值得投入时间（非新闻判定）：</strong>${escapeHtml(entry.why_not_news)}
            </div>

            <div class="section-head">核心研发养分</div>
            <ul class="insight-list">${insightsHtml}</ul>

            <details class="deep-drawer">
              <summary>展开深度详情（可落地启发 · 五维评分 · 章节跳转）</summary>
              <div class="deep-grid">
                <div>
                  ${takeawaysHtml ? `<div class="section-head" style="margin-top:0">可落地研发启发</div><ul class="insight-list">${takeawaysHtml}</ul>` : ""}
                  ${entry.notable_quote ? `<blockquote class="quote-block">“${escapeHtml(entry.notable_quote)}”</blockquote>` : ""}
                  ${entry.target_audience ? `<p class="source-caption" style="margin-top:12px"><strong>适合人群：</strong>${escapeHtml(entry.target_audience)}</p>` : ""}
                </div>
                <div>
                  <div class="section-head" style="margin-top:0">五维信号评估</div>
                  <div class="rubric-list">${renderRubricRows(entry.rubric || {})}</div>
                  ${chaptersHtml ? `<div class="section-head">关键章节</div><ul class="chapter-list">${chaptersHtml}</ul>` : ""}
                </div>
              </div>
              ${tagsHtml ? `<div class="tag-row">${tagsHtml}</div>` : ""}
            </details>

            <div class="card-actions">
              <div class="action-left">
                <a class="btn btn-primary" href="${escapeHtml(entry.url)}" target="_blank" rel="noopener">
                  ${entry.media_format === "video" ? "观看原视频 ↗" : "收听原播客 ↗"}
                </a>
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
      `<div class="section-head" style="margin-top:0">五维量化标尺（综合分 ≥ 7.2 才入选）</div>` +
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
