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
