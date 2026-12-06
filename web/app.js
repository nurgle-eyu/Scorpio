/* Companion Core — Zero-Dependency Static Web Debug Console */
(function () {
  "use strict";

  const state = {
    token: "",
    connected: false,
    companionId: "",
    mode: "chat",
    activeFile: "soul",
    activeTab: "xray",
    ws: null,
    activeTurnId: null,
    streamingBubbles: new Map(), // key: `${turnId}:${idx}` -> DOM node
    currentTraceId: null,
    memoryMaxLines: 180,
  };

  const $ = (id) => document.getElementById(id);

  function escapeHtml(text) {
    return String(text ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  let toastTimer = null;
  function showToast(message, kind = "info") {
    const el = $("toast");
    el.textContent = message;
    el.className = `toast ${kind}`;
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.hidden = true;
    }, 3400);
  }

  function setStatus(text, dotState) {
    $("conn-status").textContent = text;
    const dot = $("ws-status-dot");
    dot.className = "brand-dot" + (dotState ? ` ${dotState}` : "");
  }

  async function apiFetch(path, options = {}) {
    if (!state.token) {
      throw new Error("未设置 Bearer Token");
    }
    const headers = new Headers(options.headers || {});
    headers.set("Authorization", `Bearer ${state.token}`);
    if (options.body && !(options.body instanceof FormData) && !headers.has("Content-Type")) {
      headers.set("Content-Type", "application/json");
    }
    const resp = await fetch(path, { ...options, headers });
    if (!resp.ok) {
      let detail = `HTTP ${resp.status}`;
      try {
        const err = await resp.json();
        if (err && err.detail) detail = `${resp.status}: ${err.detail}`;
      } catch (_ignored) {}
      throw new Error(detail);
    }
    const contentType = resp.headers.get("content-type") || "";
    if (contentType.includes("application/json")) {
      return resp.json();
    }
    return resp.text();
  }

  function setControlsEnabled(enabled) {
    const ids = [
      "companion-select",
      "btn-refresh-companions",
      "btn-open-create",
      "btn-open-import",
    ];
    ids.forEach((id) => {
      $(id).disabled = !enabled;
    });
  }

  function setCompanionControlsEnabled(enabled) {
    const ids = [
      "btn-tt-2am",
      "btn-tt-reset",
      "chat-input",
      "btn-send",
      "btn-interrupt",
      "trace-select",
      "btn-refresh-traces",
      "hot-file-editor",
      "btn-save-file",
      "btn-run-dream",
      "btn-rebuild-index",
      "mem-search-input",
      "mem-status-filter",
      "btn-search-memories",
      "ws-select",
      "ws-new-id",
      "ws-doc-name",
      "btn-load-ws-doc",
      "btn-save-ws-doc",
      "ws-doc-editor",
      "btn-save-features",
      "state-version-select",
      "btn-rollback-state",
      "btn-refresh-state",
    ];
    ids.forEach((id) => {
      $(id).disabled = !enabled;
    });
    document.querySelectorAll(".tt-btn").forEach((b) => {
      b.disabled = !enabled;
    });
  }

  /* ---------------- Auth & Connection ---------------- */
  async function connect() {
    const rawToken = $("token-input").value.trim();
    if (!rawToken) {
      showToast("请输入 COMPANION_SERVER_TOKEN", "error");
      return;
    }
    state.token = rawToken;
    try {
      await loadCompanions();
      await loadTemplates();
      state.connected = true;
      try {
        sessionStorage.setItem("companion_core_token", rawToken);
      } catch (_ignored) {}
      $("btn-connect").hidden = true;
      $("btn-disconnect").hidden = false;
      $("token-input").disabled = true;
      setControlsEnabled(true);
      setStatus("已鉴权连接", "connected");
      showToast("已连接 Companion Core 服务", "success");
    } catch (err) {
      state.token = "";
      state.connected = false;
      setStatus(`连接失败: ${err.message}`, "error");
      showToast(`鉴权失败: ${err.message}`, "error");
    }
  }

  function disconnect() {
    closeWebSocket();
    state.token = "";
    state.connected = false;
    state.companionId = "";
    try {
      sessionStorage.removeItem("companion_core_token");
    } catch (_ignored) {}
    $("token-input").disabled = false;
    $("btn-connect").hidden = false;
    $("btn-disconnect").hidden = true;
    setControlsEnabled(false);
    setCompanionControlsEnabled(false);
    $("companion-select").innerHTML = '<option value="">(请先连接)</option>';
    setStatus("已断开连接", "");
  }

  async function loadTemplates() {
    try {
      const data = await apiFetch("/api/v1/templates");
      const sel = $("new-companion-template");
      sel.innerHTML = '<option value="">空白默认模板</option>';
      (data.templates || []).forEach((tpl) => {
        const opt = document.createElement("option");
        opt.value = tpl.template_id;
        opt.textContent = `${tpl.template_id} — ${tpl.title}`;
        sel.appendChild(opt);
      });
    } catch (_ignored) {}
  }

  async function loadCompanions() {
    const data = await apiFetch("/api/v1/companions");
    const list = data.companions || [];
    const sel = $("companion-select");
    const prev = state.companionId;
    sel.innerHTML = "";
    if (!list.length) {
      sel.innerHTML = '<option value="">(暂无伴侣，请点击「+ 新建 / 模板」)</option>';
      state.companionId = "";
      setCompanionControlsEnabled(false);
      closeWebSocket();
      return;
    }
    list.forEach((c) => {
      const opt = document.createElement("option");
      opt.value = c.companion_id;
      opt.textContent = c.companion_id;
      sel.appendChild(opt);
    });
    const nextId = list.some((c) => c.companion_id === prev) ? prev : list[0].companion_id;
    sel.value = nextId;
    await selectCompanion(nextId);
  }

  async function selectCompanion(companionId) {
    state.companionId = companionId;
    if (!companionId) {
      setCompanionControlsEnabled(false);
      closeWebSocket();
      return;
    }
    setCompanionControlsEnabled(true);
    openWebSocket();
    await Promise.allSettled([
      refreshVirtualClock(),
      loadHotFile(state.activeFile),
      refreshTracesList(),
      loadMemories(),
      refreshWorkspaces(),
      loadStateAndFeatures(),
    ]);
  }

  /* ---------------- WebSocket Real-Time Chat ---------------- */
  function closeWebSocket() {
    if (state.ws) {
      try {
        state.ws.onclose = null;
        state.ws.close();
      } catch (_ignored) {}
      state.ws = null;
    }
  }

  function openWebSocket() {
    closeWebSocket();
    if (!state.token || !state.companionId) return;
    const sessionId = $("session-id-input").value.trim() || "debug_web";
    const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
    const wsUrl = `${proto}//${window.location.host}/api/v1/ws/${encodeURIComponent(
      state.companionId
    )}/${encodeURIComponent(sessionId)}`;
    const ws = new WebSocket(wsUrl, [`companion.bearer.${state.token}`]);
    state.ws = ws;

    ws.onopen = () => {
      setStatus(`WS 已连接 · ${state.companionId} (${sessionId})`, "connected");
    };
    ws.onclose = (ev) => {
      if (state.connected) {
        setStatus(`WS 已断开 (code=${ev.code}${ev.reason ? ` ${ev.reason}` : ""})`, "error");
      }
    };
    ws.onerror = () => {
      setStatus("WS 连接异常", "error");
    };
    ws.onmessage = (ev) => {
      try {
        handleWsEvent(JSON.parse(ev.data));
      } catch (_ignored) {}
    };
  }

  function clearEmptyState() {
    const stream = $("chat-messages");
    const empty = stream.querySelector(".empty-state");
    if (empty) empty.remove();
  }

  function appendUserBubble(text) {
    clearEmptyState();
    const row = document.createElement("div");
    row.className = "bubble-row user";
    row.innerHTML = `<div class="bubble">${escapeHtml(text)}</div>`;
    $("chat-messages").appendChild(row);
    $("chat-messages").scrollTop = $("chat-messages").scrollHeight;
  }

  function ensureAssistantBubble(turnId, bubbleIndex) {
    const key = `${turnId}:${bubbleIndex}`;
    let bubbleEl = state.streamingBubbles.get(key);
    if (!bubbleEl) {
      clearEmptyState();
      const row = document.createElement("div");
      row.className = "bubble-row assistant";
      row.dataset.turnId = turnId;
      const bubble = document.createElement("div");
      bubble.className = "bubble";
      row.appendChild(bubble);
      $("chat-messages").appendChild(row);
      state.streamingBubbles.set(key, bubble);
      bubbleEl = bubble;
    }
    return bubbleEl;
  }

  function handleWsEvent(ev) {
    const stream = $("chat-messages");
    if (ev.type === "turn_started") {
      state.activeTurnId = ev.turn_id;
      if (Array.isArray(ev.coalesced_msg_ids) && ev.coalesced_msg_ids.length > 1) {
        const note = document.createElement("div");
        note.className = "bubble-meta";
        note.textContent = `⚡ 已防抖聚合 ${ev.coalesced_msg_ids.length} 条连发消息`;
        stream.appendChild(note);
      }
      return;
    }

    if (ev.type === "bubble_delta") {
      const el = ensureAssistantBubble(ev.turn_id, ev.bubble_index);
      el.textContent += ev.delta || "";
      stream.scrollTop = stream.scrollHeight;
      return;
    }

    if (ev.type === "bubble_done") {
      const el = ensureAssistantBubble(ev.turn_id, ev.bubble_index);
      el.textContent = ev.content || el.textContent;
      stream.scrollTop = stream.scrollHeight;
      return;
    }

    if (ev.type === "tool_event") {
      clearEmptyState();
      const card = document.createElement("div");
      card.className = "tool-card";
      card.innerHTML = `<div><strong>🔧 MCP Tool:</strong> <code>${escapeHtml(
        ev.tool_name
      )}</code> · <span class="tag">${escapeHtml(ev.status)}</span></div>
      ${ev.detail ? `<div style="margin-top:4px;opacity:0.85;">${escapeHtml(ev.detail)}</div>` : ""}`;
      if (ev.status === "pending_confirm") {
        const actions = document.createElement("div");
        actions.className = "tool-card-actions";
        const approveBtn = document.createElement("button");
        approveBtn.className = "btn btn-xs btn-primary";
        approveBtn.textContent = "允许执行";
        const rejectBtn = document.createElement("button");
        rejectBtn.className = "btn btn-xs btn-danger";
        rejectBtn.textContent = "拒绝";
        const sendDecision = (approved) => {
          if (state.ws && state.ws.readyState === WebSocket.OPEN) {
            state.ws.send(
              JSON.stringify({ type: "tool_confirm", call_id: ev.call_id, approved })
            );
          }
          approveBtn.disabled = true;
          rejectBtn.disabled = true;
        };
        approveBtn.onclick = () => sendDecision(true);
        rejectBtn.onclick = () => sendDecision(false);
        actions.append(approveBtn, rejectBtn);
        card.appendChild(actions);
      }
      stream.appendChild(card);
      stream.scrollTop = stream.scrollHeight;
      return;
    }

    if (ev.type === "turn_completed") {
      state.activeTurnId = null;
      const summary = ev.trace_summary || {};
      const usage = summary.llm_usage || {};
      const meta = document.createElement("div");
      meta.className = "bubble-meta";
      const xrayBtn = document.createElement("button");
      xrayBtn.className = "xray-link";
      xrayBtn.textContent = `🔍 X-Ray · ${summary.latency_ms ?? "-"}ms · ${
        usage.prompt_tokens ?? 0
      }+${usage.completion_tokens ?? 0} tok`;
      xrayBtn.onclick = () => {
        switchTab("xray");
        loadTraceDetail(ev.turn_id);
      };
      meta.appendChild(xrayBtn);
      if (summary.crisis_triggered) {
        const badge = document.createElement("span");
        badge.className = "tag tag-conflict";
        badge.textContent = "🛡️ 心理危机温和护栏已触发";
        meta.appendChild(badge);
      }
      stream.appendChild(meta);
      stream.scrollTop = stream.scrollHeight;
      refreshTracesList(ev.turn_id);
      loadStateAndFeatures();
      return;
    }

    if (ev.type === "turn_interrupted") {
      state.activeTurnId = null;
      const note = document.createElement("div");
      note.className = "bubble-meta";
      note.textContent = "⏹ 本轮生成已被打断";
      stream.appendChild(note);
      return;
    }

    if (ev.type === "error") {
      showToast(ev.detail || "WebSocket 错误", "error");
    }
  }

  function sendChatMessage() {
    const input = $("chat-input");
    const content = input.value.trim();
    if (!content) return;
    if (!state.ws || state.ws.readyState !== WebSocket.OPEN) {
      openWebSocket();
      showToast("正在重连 WebSocket，请稍后再试", "error");
      return;
    }
    const wsId =
      state.mode !== "chat" ? $("workspace-id-input").value.trim() || null : null;
    const msgId = `msg_${Date.now()}_${Math.random().toString(16).slice(2, 6)}`;
    state.ws.send(
      JSON.stringify({
        type: "user_message",
        msg_id: msgId,
        content,
        mode: state.mode,
        workspace_id: wsId,
        attachments: [],
      })
    );
    appendUserBubble(content);
    input.value = "";
  }

  /* ---------------- Context X-Ray ---------------- */
  async function refreshTracesList(autoSelectTurnId = null) {
    if (!state.companionId) return;
    try {
      const data = await apiFetch(
        `/api/v1/companions/${encodeURIComponent(state.companionId)}/traces?limit=25`
      );
      const traces = data.traces || [];
      const sel = $("trace-select");
      sel.innerHTML = "";
      if (!traces.length) {
        sel.innerHTML = '<option value="">暂无对话 Trace</option>';
        return;
      }
      traces.forEach((t) => {
        const opt = document.createElement("option");
        opt.value = t.turn_id;
        opt.textContent = `${t.turn_id} [${t.mode}] · ${t.latency_ms}ms · recall:${t.recalled_count} · commit:${t.committed_count}`;
        sel.appendChild(opt);
      });
      const target = autoSelectTurnId || state.currentTraceId || traces[0].turn_id;
      if (traces.some((t) => t.turn_id === target)) {
        sel.value = target;
        await loadTraceDetail(target);
      }
    } catch (err) {
      $("xray-content").innerHTML = `<div class="empty-state">无法读取 Context X-Ray：${escapeHtml(
        err.message
      )}</div>`;
    }
  }

  async function loadTraceDetail(turnId) {
    if (!state.companionId || !turnId) return;
    state.currentTraceId = turnId;
    $("trace-select").value = turnId;
    try {
      const data = await apiFetch(
        `/api/v1/companions/${encodeURIComponent(state.companionId)}/traces/${encodeURIComponent(
          turnId
        )}`
      );
      renderXRay(data.trace);
    } catch (err) {
      showToast(`加载 Trace 失败: ${err.message}`, "error");
    }
  }

  function renderXRay(trace) {
    const usage = trace.llm_usage || {};
    const promptTok = Number(usage.prompt_tokens || 0);
    const cachedTok = Number(usage.cached_tokens || 0);
    const cachePct = promptTok > 0 ? ((cachedTok / promptTok) * 100).toFixed(1) : "0.0";
    const seg = trace.segments || {};
    const tokReport = trace.token_report || {};
    const recalled = trace.recalled_memories || [];
    const lore = trace.triggered_lore || [];
    const committed = trace.committed_memories || [];
    const receipt = trace.commit_receipt || {};

    let html = `
      <div class="card">
        <div class="card-header">
          <h3>轮次概览 · <code>${escapeHtml(trace.turn_id)}</code></h3>
          <span class="tag">${escapeHtml(trace.mode)} / ${escapeHtml(trace.scope)}</span>
        </div>
        <div class="kpi-grid">
          <div class="kpi-box"><div class="kpi-label">总耗时</div><div class="kpi-val">${escapeHtml(
            trace.latency_ms
          )} ms</div></div>
          <div class="kpi-box"><div class="kpi-label">Prompt / Out</div><div class="kpi-val">${promptTok} / ${
      usage.completion_tokens || 0
    }</div></div>
          <div class="kpi-box"><div class="kpi-label">KV Cache 命中</div><div class="kpi-val">${cachePct}% (${cachedTok})</div></div>
          <div class="kpi-box"><div class="kpi-label">冷召回 / Lore</div><div class="kpi-val">${
            recalled.length
          } / ${lore.length}</div></div>
        </div>
        <div style="margin-top:8px;font-size:11.5px;color:var(--text-muted);">
          Hooks: ${(trace.hook_trace || [])
            .map((h) => `<span class="tag">${escapeHtml(h)}</span>`)
            .join(" ")}
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3>Prompt Cache 四段结构（严格静态 → 动态排序）</h3>
          <span class="muted-meta">总估算 ${tokReport.total_tokens ?? "-"} / ${
      tokReport.budget_limit ?? "-"
    } tok</span>
        </div>
        <details class="seg-box">
          <summary>[段1] static_prefix（静态前缀 · ${seg.static_prefix_len ?? 0} chars / ${
      tokReport.static_prefix_tokens ?? 0
    } tok）</summary>
          <pre class="seg-pre">${escapeHtml(seg.static_prefix || "")}</pre>
        </details>
        <details class="seg-box">
          <summary>[段2] semi_static_hot（半静态热层 · ${seg.semi_static_hot_len ?? 0} chars / ${
      tokReport.semi_static_hot_tokens ?? 0
    } tok）</summary>
          <pre class="seg-pre">${escapeHtml(seg.semi_static_hot || "")}</pre>
        </details>
        <details class="seg-box">
          <summary>[段3] dynamic_inject（动态时间/状态/召回 · ${
            seg.dynamic_inject_len ?? 0
          } chars / ${tokReport.dynamic_inject_tokens ?? 0} tok）</summary>
          <pre class="seg-pre">${escapeHtml(seg.dynamic_inject || "")}</pre>
        </details>
        <div style="margin-top:6px;font-size:12px;color:var(--text-muted);">
          [段4] recent_window：${seg.recent_window_count ?? 0} 条近期消息（${
      tokReport.recent_window_tokens ?? 0
    } tok）
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <h3>冷层混合召回与 1~2 跳关联（${recalled.length}）</h3>
        </div>
        ${
          recalled.length
            ? recalled
                .map((r) => {
                  const item = r.item || {};
                  return `<div class="mem-card">
                    <div class="mem-card-top">
                      <span><span class="tag">${escapeHtml(
                        r.source
                      )}</span> <span class="tag">hop=${escapeHtml(
                    r.hop_depth
                  )}</span> <span class="tag">${escapeHtml(item.clarity_level)}</span></span>
                      <span>score=${Number(r.score || 0).toFixed(3)}</span>
                    </div>
                    <div class="mem-content">${escapeHtml(item.content)}</div>
                    ${
                      item.persona_note
                        ? `<div class="mem-note">印象备注：${escapeHtml(item.persona_note)}</div>`
                        : ""
                    }
                  </div>`;
                })
                .join("")
            : '<div class="muted-meta">本轮无冷层召回命中。</div>'
        }
      </div>

      <div class="card">
        <div class="card-header">
          <h3>后台入库 / 候选记忆（支持驳回与 Append-Only 编辑）</h3>
          <span class="tag">${
            receipt.anti_junk_blocked
              ? `Anti-Junk 拦截 (${escapeHtml(receipt.anti_junk_reason || "")})`
              : `已写入 ${committed.length} 条`
          }</span>
        </div>
        <div id="xray-committed-list"></div>
      </div>
    `;

    $("xray-content").innerHTML = html;
    const container = $("xray-committed-list");
    if (!committed.length) {
      container.innerHTML = '<div class="muted-meta">本轮无新增记忆条目。</div>';
    } else {
      committed.forEach((item) => {
        container.appendChild(createMemoryCardNode(item, () => loadTraceDetail(trace.turn_id)));
      });
    }
  }

  function createMemoryCardNode(item, onChanged) {
    const card = document.createElement("div");
    card.className = "mem-card";
    const statusClass =
      item.status === "conflict"
        ? "tag-conflict"
        : item.status === "retracted" || item.status === "superseded"
        ? `tag-${item.status}`
        : "";
    card.innerHTML = `
      <div class="mem-card-top">
        <span><code>${escapeHtml(item.id)}</code> · <span class="tag">${escapeHtml(
      item.category
    )}</span> <span class="tag ${statusClass}">${escapeHtml(item.status)}</span></span>
        <span>${escapeHtml(item.scope)} · ${escapeHtml(item.clarity_level)}</span>
      </div>
      <div class="mem-content">${escapeHtml(item.content)}</div>
      ${
        item.persona_note
          ? `<div class="mem-note">印象备注：${escapeHtml(item.persona_note)}</div>`
          : ""
      }
    `;

    if (item.status === "active" || item.status === "conflict") {
      const actions = document.createElement("div");
      actions.className = "mem-actions";

      const editBtn = document.createElement("button");
      editBtn.className = "btn btn-xs";
      editBtn.textContent = "✏️ 编辑 (Append-Only)";
      editBtn.onclick = async () => {
        const updatedText = window.prompt("输入修订后的客观记忆内容：", item.content);
        if (updatedText === null || !updatedText.trim()) return;
        try {
          await apiFetch(
            `/api/v1/companions/${encodeURIComponent(
              state.companionId
            )}/memories/${encodeURIComponent(item.id)}`,
            {
              method: "PUT",
              body: JSON.stringify({
                content: updatedText.trim(),
                persona_note: item.persona_note,
                reason: "debug_console_edit",
              }),
            }
          );
          showToast("已通过 Append-Only 生成修订版本并失效旧条目", "success");
          if (onChanged) onChanged();
        } catch (err) {
          showToast(`编辑失败: ${err.message}`, "error");
        }
      };

      const retractBtn = document.createElement("button");
      retractBtn.className = "btn btn-xs btn-danger";
      retractBtn.textContent = "🗑️ 驳回 / 撤回";
      retractBtn.onclick = async () => {
        try {
          await apiFetch(
            `/api/v1/companions/${encodeURIComponent(
              state.companionId
            )}/memories/${encodeURIComponent(item.id)}/retract`,
            {
              method: "POST",
              body: JSON.stringify({ reason: "debug_console_reject" }),
            }
          );
          showToast(`已撤回记忆 ${item.id}（不会再被召回）`, "success");
          if (onChanged) onChanged();
        } catch (err) {
          showToast(`撤回失败: ${err.message}`, "error");
        }
      };

      actions.append(editBtn, retractBtn);
      card.appendChild(actions);
    }
    return card;
  }

  /* ---------------- Hot Files & Auto Dream ---------------- */
  function updateLineCounter() {
    const text = $("hot-file-editor").value;
    const lines = text ? text.split(/\r?\n/).length : 0;
    const el = $("file-line-counter");
    if (state.activeFile === "memory") {
      el.textContent = `${lines} / ${state.memoryMaxLines} 行`;
      el.className = lines > state.memoryMaxLines ? "muted-meta over-limit" : "muted-meta";
    } else {
      el.textContent = `${lines} 行`;
      el.className = "muted-meta";
    }
  }

  async function loadHotFile(fileType) {
    state.activeFile = fileType;
    document.querySelectorAll(".subtab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.file === fileType);
    });
    if (!state.companionId) return;
    try {
      const data = await apiFetch(
        `/api/v1/companions/${encodeURIComponent(state.companionId)}/files/${fileType}`
      );
      $("hot-file-editor").value = data.content || "";
      updateLineCounter();
    } catch (err) {
      showToast(`读取 ${fileType} 失败: ${err.message}`, "error");
    }
  }

  async function saveHotFile() {
    if (!state.companionId) return;
    try {
      const res = await apiFetch(
        `/api/v1/companions/${encodeURIComponent(state.companionId)}/files/${state.activeFile}`,
        {
          method: "PUT",
          body: JSON.stringify({ content: $("hot-file-editor").value }),
        }
      );
      showToast(`已保存 ${state.activeFile.toUpperCase()}.md 并同步 SQLite 索引`, "success");
      const out = $("maintenance-output");
      out.hidden = false;
      out.textContent = JSON.stringify(res.rebuild || res, null, 2);
      await loadHotFile(state.activeFile);
    } catch (err) {
      showToast(`保存失败: ${err.message}`, "error");
    }
  }

  async function triggerAutoDream() {
    if (!state.companionId) return;
    try {
      const res = await apiFetch(
        `/api/v1/companions/${encodeURIComponent(state.companionId)}/maintenance/dream`,
        { method: "POST" }
      );
      const out = $("maintenance-output");
      out.hidden = false;
      out.textContent = "🌙 Auto Dream Report:\n" + JSON.stringify(res.report, null, 2);
      showToast(
        `Auto Dream 完成：消冲突 ${res.report.conflicts_resolved}，合并 ${res.report.merged_count}，MEMORY.md ${res.report.memory_md_lines} 行`,
        "success"
      );
      if (state.activeFile === "memory") await loadHotFile("memory");
      await loadMemories();
    } catch (err) {
      showToast(`Auto Dream 失败: ${err.message}`, "error");
    }
  }

  async function triggerRebuildIndex() {
    if (!state.companionId) return;
    try {
      const res = await apiFetch(
        `/api/v1/companions/${encodeURIComponent(state.companionId)}/maintenance/rebuild-index`,
        { method: "POST" }
      );
      const out = $("maintenance-output");
      out.hidden = false;
      out.textContent = "🔄 Rebuild Index Report:\n" + JSON.stringify(res.report, null, 2);
      showToast("SQLite 索引重建完成", "success");
    } catch (err) {
      showToast(`重建索引失败: ${err.message}`, "error");
    }
  }

  /* ---------------- Memories Browser ---------------- */
  async function loadMemories() {
    if (!state.companionId) return;
    const q = $("mem-search-input").value.trim();
    const statusVal = $("mem-status-filter").value;
    const params = new URLSearchParams();
    if (q) params.set("q", q);
    if (statusVal) params.set("status", statusVal);
    try {
      const data = await apiFetch(
        `/api/v1/companions/${encodeURIComponent(state.companionId)}/memories?${params.toString()}`
      );
      const list = data.memories || [];
      const container = $("memories-list");
      container.innerHTML = "";
      if (!list.length) {
        container.innerHTML = '<div class="empty-state">未找到符合条件的记忆条目。</div>';
        return;
      }
      list.forEach((item) => {
        container.appendChild(createMemoryCardNode(item, () => loadMemories()));
      });
    } catch (err) {
      showToast(`查询记忆失败: ${err.message}`, "error");
    }
  }

  /* ---------------- Workspace Editor ---------------- */
  async function refreshWorkspaces() {
    if (!state.companionId) return;
    try {
      const data = await apiFetch(
        `/api/v1/companions/${encodeURIComponent(state.companionId)}/workspaces`
      );
      const list = data.workspaces || [];
      const sel = $("ws-select");
      sel.innerHTML = '<option value="">选择已有工作区...</option>';
      list.forEach((ws) => {
        const opt = document.createElement("option");
        opt.value = ws.workspace_id;
        opt.textContent = `${ws.workspace_id} (${(ws.docs || []).join(", ") || "empty"})`;
        sel.appendChild(opt);
      });
      if (list.length) {
        sel.value = list[0].workspace_id;
        $("ws-new-id").value = list[0].workspace_id;
        if (list[0].docs && list[0].docs.length) {
          $("ws-doc-name").value = list[0].docs[0];
        }
        await loadWorkspaceDoc();
      } else {
        $("ws-doc-editor").value = "";
      }
    } catch (_ignored) {}
  }

  async function loadWorkspaceDoc() {
    const wsId = ($("ws-new-id").value || $("ws-select").value || "").trim();
    const docName = $("ws-doc-name").value.trim() || "canon_sheet.md";
    if (!state.companionId || !wsId) return;
    try {
      const data = await apiFetch(
        `/api/v1/companions/${encodeURIComponent(state.companionId)}/workspaces/${encodeURIComponent(
          wsId
        )}/docs/${encodeURIComponent(docName)}`
      );
      $("ws-doc-editor").value = data.content || "";
    } catch (err) {
      showToast(`加载工作区文档失败: ${err.message}`, "error");
    }
  }

  async function saveWorkspaceDoc() {
    const wsId = ($("ws-new-id").value || $("ws-select").value || "").trim();
    const docName = $("ws-doc-name").value.trim() || "canon_sheet.md";
    if (!state.companionId || !wsId) {
      showToast("请先输入工作区 ID（例如 novel_01）", "error");
      return;
    }
    try {
      await apiFetch(
        `/api/v1/companions/${encodeURIComponent(state.companionId)}/workspaces/${encodeURIComponent(
          wsId
        )}/docs/${encodeURIComponent(docName)}`,
        {
          method: "PUT",
          body: JSON.stringify({ content: $("ws-doc-editor").value }),
        }
      );
      showToast(`已保存 workspace/${wsId}/${docName}`, "success");
      await refreshWorkspaces();
    } catch (err) {
      showToast(`保存工作区文档失败: ${err.message}`, "error");
    }
  }

  /* ---------------- State Rollback & Feature Toggles ---------------- */
  async function loadStateAndFeatures() {
    if (!state.companionId) return;
    try {
      const [stateRes, cfgRes] = await Promise.all([
        apiFetch(`/api/v1/companions/${encodeURIComponent(state.companionId)}/state`),
        apiFetch(`/api/v1/companions/${encodeURIComponent(state.companionId)}/config`),
      ]);
      $("state-json-view").textContent = JSON.stringify(stateRes.state, null, 2);
      const sel = $("state-version-select");
      sel.innerHTML = "";
      (stateRes.versions || []).forEach((v) => {
        const opt = document.createElement("option");
        opt.value = v.version;
        opt.textContent = `v${v.version} (${v.reason || "commit"})`;
        sel.appendChild(opt);
      });

      const feats = cfgRes.features || {};
      $("feat-relationship-friction").checked = !!feats.relationship_friction;
      $("feat-multi-bubble").checked = !!feats.multi_bubble_pacing;
      $("feat-lorebook").checked = !!feats.character_lorebook;
      $("feat-crisis-guard").checked = !!feats.mental_crisis_guard;
      $("feat-temporal").checked = !!feats.temporal_awareness;
      $("feat-debounce-ms").value = feats.input_debounce_ms ?? 1200;
      $("feat-character-strategy").value = feats.character_strategy || "skill_injected";
      if (cfgRes.memory && cfgRes.memory.memory_md_max_lines) {
        state.memoryMaxLines = cfgRes.memory.memory_md_max_lines;
      }
    } catch (_ignored) {}
  }

  async function saveFeatures() {
    if (!state.companionId) return;
    const payload = {
      relationship_friction: $("feat-relationship-friction").checked,
      multi_bubble_pacing: $("feat-multi-bubble").checked,
      character_lorebook: $("feat-lorebook").checked,
      mental_crisis_guard: $("feat-crisis-guard").checked,
      temporal_awareness: $("feat-temporal").checked,
      input_debounce_ms: Number($("feat-debounce-ms").value || 0),
      character_strategy: $("feat-character-strategy").value,
    };
    try {
      await apiFetch(`/api/v1/companions/${encodeURIComponent(state.companionId)}/config`, {
        method: "PATCH",
        body: JSON.stringify(payload),
      });
      showToast("功能开关已实时更新", "success");
    } catch (err) {
      showToast(`更新开关失败: ${err.message}`, "error");
    }
  }

  async function rollbackState() {
    const ver = $("state-version-select").value;
    if (!state.companionId || !ver) return;
    try {
      await apiFetch(
        `/api/v1/companions/${encodeURIComponent(
          state.companionId
        )}/state/rollback/${encodeURIComponent(ver)}`,
        { method: "POST" }
      );
      showToast(`状态已回滚至版本 v${ver}`, "success");
      await loadStateAndFeatures();
    } catch (err) {
      showToast(`状态回滚失败: ${err.message}`, "error");
    }
  }

  /* ---------------- Time-Travel ---------------- */
  async function refreshVirtualClock() {
    if (!state.companionId) return;
    try {
      const data = await apiFetch(
        `/api/v1/companions/${encodeURIComponent(state.companionId)}/debug/time`
      );
      $("virtual-clock-display").textContent = data.current_time || "--:--:--";
    } catch (_ignored) {}
  }

  async function applyTimeTravel(payload) {
    if (!state.companionId) return;
    try {
      const data = await apiFetch(
        `/api/v1/companions/${encodeURIComponent(state.companionId)}/debug/time-travel`,
        {
          method: "POST",
          body: JSON.stringify(payload),
        }
      );
      $("virtual-clock-display").textContent = data.current_time;
      showToast(`虚拟时钟已更新：${data.current_time}`, "success");
    } catch (err) {
      showToast(`Time-Travel 失败: ${err.message}`, "error");
    }
  }

  function next2AmIso() {
    const curText = $("virtual-clock-display").textContent;
    const base = Date.parse(curText) ? new Date(curText) : new Date();
    const target = new Date(base.getTime());
    if (target.getHours() >= 2) {
      target.setDate(target.getDate() + 1);
    }
    target.setHours(2, 0, 0, 0);
    const pad = (n) => String(n).padStart(2, "0");
    return `${target.getFullYear()}-${pad(target.getMonth() + 1)}-${pad(
      target.getDate()
    )}T02:00:00+08:00`;
  }

  /* ---------------- Tabs & Event Wiring ---------------- */
  function switchTab(tabName) {
    state.activeTab = tabName;
    document.querySelectorAll(".tab-btn").forEach((b) => {
      b.classList.toggle("active", b.dataset.tab === tabName);
    });
    document.querySelectorAll(".tab-panel").forEach((p) => {
      p.classList.toggle("active", p.id === `tab-${tabName}`);
    });
  }

  function initEvents() {
    $("btn-connect").onclick = connect;
    $("btn-disconnect").onclick = disconnect;
    $("token-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter") connect();
    });

    $("companion-select").onchange = (e) => selectCompanion(e.target.value);
    $("btn-refresh-companions").onclick = loadCompanions;
    $("session-id-input").onchange = () => {
      if (state.connected && state.companionId) openWebSocket();
    };

    document.querySelectorAll(".mode-pill").forEach((btn) => {
      btn.onclick = () => {
        state.mode = btn.dataset.mode;
        document.querySelectorAll(".mode-pill").forEach((p) => {
          p.classList.toggle("active", p === btn);
        });
        $("workspace-id-input").hidden = state.mode === "chat";
      };
    });

    $("btn-clear-chat").onclick = () => {
      $("chat-messages").innerHTML = "";
      state.streamingBubbles.clear();
    };

    $("chat-form").onsubmit = (e) => {
      e.preventDefault();
      sendChatMessage();
    };
    $("chat-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendChatMessage();
      }
    });
    $("btn-interrupt").onclick = () => {
      if (state.ws && state.ws.readyState === WebSocket.OPEN) {
        state.ws.send(JSON.stringify({ type: "interrupt", turn_id: state.activeTurnId || "" }));
      }
    };

    document.querySelectorAll(".tab-btn").forEach((btn) => {
      btn.onclick = () => switchTab(btn.dataset.tab);
    });
    document.querySelectorAll(".subtab-btn").forEach((btn) => {
      btn.onclick = () => loadHotFile(btn.dataset.file);
    });

    $("hot-file-editor").addEventListener("input", updateLineCounter);
    $("btn-save-file").onclick = saveHotFile;
    $("btn-run-dream").onclick = triggerAutoDream;
    $("btn-rebuild-index").onclick = triggerRebuildIndex;

    $("trace-select").onchange = (e) => loadTraceDetail(e.target.value);
    $("btn-refresh-traces").onclick = () => refreshTracesList();

    $("btn-search-memories").onclick = loadMemories;
    $("mem-search-input").addEventListener("keydown", (e) => {
      if (e.key === "Enter") loadMemories();
    });

    $("ws-select").onchange = (e) => {
      if (e.target.value) {
        $("ws-new-id").value = e.target.value;
        loadWorkspaceDoc();
      }
    };
    $("btn-load-ws-doc").onclick = loadWorkspaceDoc;
    $("btn-save-ws-doc").onclick = saveWorkspaceDoc;

    $("btn-save-features").onclick = saveFeatures;
    $("btn-rollback-state").onclick = rollbackState;
    $("btn-refresh-state").onclick = loadStateAndFeatures;

    document.querySelectorAll(".tt-btn").forEach((btn) => {
      btn.onclick = () => applyTimeTravel({ offset_seconds: Number(btn.dataset.offset) });
    });
    $("btn-tt-2am").onclick = () => applyTimeTravel({ fixed_time: next2AmIso() });
    $("btn-tt-reset").onclick = () => applyTimeTravel({ reset: true });

    // Create Companion Modal
    $("btn-open-create").onclick = () => $("modal-create").showModal();
    $("btn-close-create").onclick = () => $("modal-create").close();
    $("create-companion-form").onsubmit = async (e) => {
      e.preventDefault();
      const cid = $("new-companion-id").value.trim();
      const tpl = $("new-companion-template").value.trim() || null;
      const display = $("new-companion-display").value.trim() || null;
      if (!cid) return;
      try {
        await apiFetch("/api/v1/companions", {
          method: "POST",
          body: JSON.stringify({
            companion_id: cid,
            display_name: display,
            template: tpl,
          }),
        });
        $("modal-create").close();
        $("new-companion-id").value = "";
        showToast(`伴侣 '${cid}' 创建成功`, "success");
        state.companionId = cid;
        await loadCompanions();
      } catch (err) {
        showToast(`创建失败: ${err.message}`, "error");
      }
    };

    // Import Character Card Modal
    $("btn-open-import").onclick = () => $("modal-import").showModal();
    $("btn-close-import").onclick = () => $("modal-import").close();
    $("import-card-form").onsubmit = async (e) => {
      e.preventDefault();
      const fileInput = $("import-file-input");
      if (!fileInput.files || !fileInput.files.length) return;
      const formData = new FormData();
      formData.append("file", fileInput.files[0]);
      const cid = $("import-companion-id").value.trim();
      if (cid) formData.append("companion_id", cid);
      try {
        const res = await apiFetch("/api/v1/companions/import", {
          method: "POST",
          body: formData,
        });
        $("modal-import").close();
        fileInput.value = "";
        $("import-companion-id").value = "";
        const importedId = res.result && res.result.companion_id;
        showToast(`角色卡导入成功：${importedId}`, "success");
        if (importedId) state.companionId = importedId;
        await loadCompanions();
      } catch (err) {
        showToast(`导入失败: ${err.message}`, "error");
      }
    };

    // Restore session token if present in current tab sessionStorage
    try {
      const saved = sessionStorage.getItem("companion_core_token");
      if (saved) {
        $("token-input").value = saved;
      }
    } catch (_ignored) {}
  }

  window.addEventListener("DOMContentLoaded", initEvents);
})();
