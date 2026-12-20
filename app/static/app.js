/* InsightSQL 前端：原生 ES Module + 本地 ECharts，无构建步骤。 */

const state = {
  catalog: null,
  health: null,
  runs: [],
  currentRunId: null,
  streaming: false,
  charts: [],
};

const dom = {
  messages: document.getElementById("messages"),
  form: document.getElementById("ask-form"),
  question: document.getElementById("question"),
  sendBtn: document.getElementById("send-btn"),
  composerHint: document.getElementById("composer-hint"),
  examples: document.getElementById("examples"),
  metrics: document.getElementById("metrics"),
  tables: document.getElementById("tables"),
  runs: document.getElementById("runs"),
  health: document.getElementById("health-status"),
  providerBadge: document.getElementById("provider-badge"),
  version: document.getElementById("version"),
  traceDrawer: document.getElementById("trace-drawer"),
  traceMeta: document.getElementById("trace-meta"),
  traceSteps: document.getElementById("trace-steps"),
  traceEmpty: document.getElementById("trace-empty"),
  toast: document.getElementById("toast"),
  sidebar: document.getElementById("sidebar"),
  btnSidebar: document.getElementById("btn-sidebar"),
  btnTrace: document.getElementById("btn-trace"),
  btnTraceClose: document.getElementById("btn-trace-close"),
};

/* ------------------------------------------------------------------ 基础工具 */

function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

async function fetchJSON(url, options) {
  const response = await fetch(url, options);
  const payload = await response.json().catch(() => null);
  if (!response.ok || !payload) {
    const message = payload && payload.message ? payload.message : `HTTP ${response.status}`;
    throw new Error(message);
  }
  return payload.data;
}

let toastTimer = null;
function toast(message) {
  dom.toast.textContent = message;
  dom.toast.classList.add("show");
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => dom.toast.classList.remove("show"), 1800);
}

function formatNumber(value, digits = 2) {
  if (typeof value !== "number" || !Number.isFinite(value)) return String(value ?? "");
  return value.toLocaleString("zh-CN", {
    maximumFractionDigits: digits,
    minimumFractionDigits: Number.isInteger(value) ? 0 : Math.min(digits, 2),
  });
}

const RATE_PATTERN = /(rate|ratio|pct|percent|占比|率)/i;

function isRateColumn(name) {
  return RATE_PATTERN.test(name || "");
}

function formatCell(value, columnName) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "number" && isRateColumn(columnName) && Math.abs(value) <= 1.5) {
    return `${(value * 100).toFixed(2)}%`;
  }
  if (typeof value === "number") return formatNumber(value);
  return String(value);
}

function formatCost(cost) {
  if (!cost) return "$0";
  return `$${Number(cost).toFixed(6)}`;
}

function timeRangeLabel(isoString) {
  if (!isoString) return "";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return isoString;
  return date.toLocaleString("zh-CN", { hour12: false });
}

function scrollToBottom() {
  dom.messages.scrollTop = dom.messages.scrollHeight;
}

/* ------------------------------------------------------------------ 首屏数据 */

async function loadHealth() {
  try {
    const data = await fetchJSON("/api/health");
    state.health = data;
    const ready = data.business_db_ready;
    dom.health.textContent = ready ? "服务正常 · 业务库就绪" : "缺少业务库 · 请先 seed";
    dom.health.classList.add(ready ? "ok" : "degraded");
    const isMock = data.provider === "mock";
    dom.providerBadge.textContent = isMock ? "MOCK 规则引擎" : data.model;
    dom.providerBadge.classList.add(isMock ? "mock" : "live");
    dom.providerBadge.title = `provider=${data.provider} model=${data.model}`;
    dom.version.textContent = `v${data.version}`;
    if (!ready) {
      dom.composerHint.textContent =
        "业务库未生成：先运行 python scripts/seed_demo.py，再刷新页面";
    }
  } catch (error) {
    dom.health.textContent = "服务不可用";
    dom.health.classList.add("degraded");
    toast(`健康检查失败：${error.message}`);
  }
}

async function loadCatalog() {
  try {
    const data = await fetchJSON("/api/catalog");
    state.catalog = data;
    renderExamples(data.examples || []);
    renderMetrics(data.metrics || []);
    renderTables(data.tables || []);
  } catch (error) {
    dom.examples.innerHTML = "";
    dom.examples.appendChild(el("p", "muted", `加载失败：${error.message}`));
  }
}

function renderExamples(examples) {
  clear(dom.examples);
  if (!examples.length) {
    dom.examples.appendChild(el("p", "muted", "暂无示例"));
    return;
  }
  for (const question of examples) {
    const button = el("button", "example-btn", question);
    button.type = "button";
    button.addEventListener("click", () => {
      if (state.streaming) {
        toast("当前问题仍在执行，请稍候");
        return;
      }
      ask(question);
      if (window.innerWidth <= 1100) document.body.classList.remove("sidebar-open");
    });
    dom.examples.appendChild(button);
  }
}

function renderMetrics(metrics) {
  clear(dom.metrics);
  for (const metric of metrics) {
    const card = el("div", "metric-card");
    const head = el("div", "metric-name");
    head.appendChild(el("span", null, `${metric.label} · ${metric.name}`));
    head.appendChild(el("span", "metric-unit", metric.unit || "—"));
    card.appendChild(head);
    card.appendChild(el("p", null, metric.description || ""));
    dom.metrics.appendChild(card);
  }
}

function renderTables(tables) {
  clear(dom.tables);
  for (const table of tables) {
    const details = document.createElement("details");
    const summary = document.createElement("summary");
    summary.appendChild(el("span", null, `${table.label} · ${table.name}`));
    summary.appendChild(el("span", "table-count", `${(table.columns || []).length} 列`));
    details.appendChild(summary);
    details.appendChild(el("p", "table-desc", table.description || ""));
    const list = document.createElement("ul");
    for (const column of table.columns || []) {
      const item = document.createElement("li");
      item.appendChild(el("span", null, column.name));
      item.appendChild(el("span", "muted", column.type));
      list.appendChild(item);
    }
    details.appendChild(list);
    dom.tables.appendChild(details);
  }
}

async function loadRuns() {
  try {
    const data = await fetchJSON("/api/runs?limit=8");
    state.runs = data.runs || [];
    renderRuns(state.runs);
  } catch (error) {
    clear(dom.runs);
    dom.runs.appendChild(el("p", "muted", `加载失败：${error.message}`));
  }
}

function renderRuns(runs) {
  clear(dom.runs);
  if (!runs.length) {
    dom.runs.appendChild(el("p", "muted", "暂无运行记录"));
    return;
  }
  for (const run of runs) {
    const item = el("button", "run-item");
    item.type = "button";
    const question = el("span", "run-question", run.question);
    const meta = el("span", "run-meta");
    const dot = el("span", `status-dot ${run.status}`);
    meta.appendChild(dot);
    meta.appendChild(el("span", null, `${run.latency_ms}ms`));
    meta.appendChild(el("span", null, `${run.total_tokens} tok`));
    meta.appendChild(el("span", null, timeRangeLabel(run.created_at)));
    item.appendChild(question);
    item.appendChild(meta);
    item.addEventListener("click", () => replayRun(run.id));
    dom.runs.appendChild(item);
  }
}

/* ------------------------------------------------------------------ Trace 抽屉 */

function openTrace() {
  dom.traceDrawer.classList.add("open");
  dom.traceDrawer.setAttribute("aria-hidden", "false");
}

function closeTrace() {
  dom.traceDrawer.classList.remove("open");
  dom.traceDrawer.setAttribute("aria-hidden", "true");
}

function toggleTrace() {
  if (dom.traceDrawer.classList.contains("open")) closeTrace();
  else openTrace();
}

function summarizeDetail(detail) {
  if (!detail) return "";
  const interesting = [
    "tables",
    "metrics",
    "dimensions",
    "matched_terms",
    "linked_tokens",
    "full_tokens",
    "saved_percent",
    "attempt",
    "row_count",
    "elapsed_ms",
    "limit_applied",
    "was_wrapped",
    "model",
    "prompt_tokens",
    "completion_tokens",
    "chars",
  ];
  const summary = {};
  for (const key of interesting) {
    if (detail[key] !== undefined && detail[key] !== null) summary[key] = detail[key];
  }
  const text = Object.keys(summary).length ? JSON.stringify(summary, null, 0) : "";
  return text.length > 260 ? `${text.slice(0, 260)}…` : text;
}

async function loadTrace(runId) {
  if (!runId) return;
  try {
    const detail = await fetchJSON(`/api/runs/${runId}`);
    renderTrace(detail);
  } catch (error) {
    toast(`Trace 加载失败：${error.message}`);
  }
}

function renderTrace(detail) {
  const run = detail.run;
  state.currentRunId = run.id;
  dom.traceMeta.textContent =
    `#${run.id} · ${run.status} · ${run.provider}/${run.model} · ` +
    `${run.latency_ms}ms · ${run.total_tokens} tokens`;
  clear(dom.traceSteps);
  const steps = detail.steps || [];
  dom.traceEmpty.hidden = steps.length > 0;
  const durations = steps.map((step) => step.duration_ms || 0);
  const maxDuration = Math.max(1, ...durations);
  for (const step of steps) {
    const item = document.createElement("li");
    item.className = `trace-step${step.status === "error" ? " error" : ""}`;
    const head = el("div", "trace-step-head");
    head.appendChild(el("span", `status-dot ${step.status === "error" ? "error" : "success"}`));
    head.appendChild(el("span", null, step.label || step.name));
    head.appendChild(el("span", "trace-ms", `${step.duration_ms || 0}ms`));
    item.appendChild(head);
    const bar = el("div", "trace-bar");
    const fill = el("span");
    fill.style.width = `${Math.max(4, ((step.duration_ms || 0) / maxDuration) * 100)}%`;
    bar.appendChild(fill);
    item.appendChild(bar);
    const text = summarizeDetail(step.detail);
    if (text) item.appendChild(el("p", "trace-detail", text));
    if (step.error) item.appendChild(el("p", "trace-error", `错误：${step.error}`));
    dom.traceSteps.appendChild(item);
  }
}

/* ------------------------------------------------------------------ 提问与 SSE */

function isStreaming() {
  return state.streaming;
}

function setStreaming(value) {
  state.streaming = value;
  dom.sendBtn.disabled = value;
  dom.sendBtn.textContent = value ? "执行中…" : "提问";
}

function appendUserMessage(question) {
  const wrapper = el("div", "message user");
  wrapper.appendChild(el("div", "user-bubble", question));
  dom.messages.appendChild(wrapper);
  scrollToBottom();
}

function createAssistantCard() {
  const wrapper = el("div", "message");
  const card = el("div", "assistant-card");
  const head = el("div", "assistant-head");
  const spinner = el("span", "spinner");
  head.appendChild(spinner);
  const headTitle = el("span", "head-title", "正在分析问题…");
  const headStatus = el("span", "head-status", "语义检索中");
  head.appendChild(headTitle);
  head.appendChild(headStatus);
  const body = el("div", "assistant-body");
  const timeline = el("div", "step-timeline");
  body.appendChild(timeline);
  const content = el("div");
  body.appendChild(content);
  card.appendChild(head);
  card.appendChild(body);
  wrapper.appendChild(card);
  dom.messages.appendChild(wrapper);
  scrollToBottom();
  return { wrapper, spinner, headTitle, headStatus, timeline, content };
}

function addStepChip(ctx, step) {
  const chip = el("span", `step-chip ${step.status || "ok"}`);
  chip.appendChild(el("span", "dot"));
  chip.appendChild(el("span", null, step.label || step.name || "步骤"));
  if (step.duration_ms) chip.appendChild(el("span", "step-ms", `${step.duration_ms}ms`));
  ctx.timeline.appendChild(chip);
  scrollToBottom();
}

function finishCard(ctx, statusText) {
  ctx.spinner.remove();
  ctx.headStatus.textContent = statusText;
}

async function ask(question) {
  const text = (question ?? dom.question.value).trim();
  if (!text) return;
  if (isStreaming()) {
    toast("当前问题仍在执行，请稍候");
    return;
  }
  dom.question.value = "";
  dom.question.style.height = "";
  appendUserMessage(text);
  const ctx = createAssistantCard();
  setStreaming(true);

  try {
    const response = await fetch("/api/query/stream", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question: text }),
    });
    if (!response.ok || !response.body) {
      const payload = await response.json().catch(() => null);
      throw new Error((payload && payload.message) || `HTTP ${response.status}`);
    }
    ctx.headTitle.textContent = "正在生成查询…";
    await consumeSSE(response.body, ctx);
  } catch (error) {
    finishCard(ctx, "请求失败");
    renderError(ctx, { message: error.message || "请求失败" });
  } finally {
    setStreaming(false);
    scrollToBottom();
  }
}

async function consumeSSE(body, ctx) {
  const reader = body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let boundary = buffer.indexOf("\n\n");
    while (boundary >= 0) {
      const frame = buffer.slice(0, boundary);
      buffer = buffer.slice(boundary + 2);
      handleFrame(frame, ctx);
      boundary = buffer.indexOf("\n\n");
    }
  }
  if (buffer.trim()) handleFrame(buffer, ctx);
}

function handleFrame(frame, ctx) {
  let eventName = "message";
  const dataLines = [];
  for (const rawLine of frame.split("\n")) {
    const line = rawLine.trimEnd();
    if (line.startsWith("event:")) eventName = line.slice(6).trim();
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trim());
  }
  if (!dataLines.length) return;
  let payload;
  try {
    payload = JSON.parse(dataLines.join("\n"));
  } catch (error) {
    return;
  }
  if (eventName === "step") {
    addStepChip(ctx, payload);
    if (payload.status === "error") {
      ctx.headStatus.textContent = "步骤失败，尝试自纠错…";
    }
  } else if (eventName === "result") {
    renderResult(ctx, payload);
  } else if (eventName === "error") {
    renderError(ctx, payload);
  }
}

/* ------------------------------------------------------------------ 结果渲染 */

function metaTag(label, value) {
  const tag = el("span", "meta-tag");
  tag.appendChild(el("span", null, `${label} `));
  tag.appendChild(el("strong", null, String(value)));
  return tag;
}

function renderResult(ctx, result) {
  finishCard(ctx, `完成 · ${result.latency_ms}ms`);
  ctx.headTitle.textContent = result.title || "查询结果";
  clear(ctx.content);

  const title = el("h3", "result-title", result.title || "查询结果");
  const summary = el("p", "result-summary", result.summary || "查询已完成。");
  ctx.content.appendChild(title);
  ctx.content.appendChild(summary);

  const meta = el("div", "result-meta");
  const providerLabel =
    result.provider === "mock" ? "MOCK 规则引擎" : `${result.provider} · ${result.model}`;
  meta.appendChild(metaTag("来源", providerLabel));
  meta.appendChild(metaTag("耗时", `${result.latency_ms}ms`));
  meta.appendChild(metaTag("tokens", `${result.tokens.total}（${result.tokens.prompt}+${result.tokens.completion}）`));
  const costText = result.tokens.cost_usd
    ? formatCost(result.tokens.cost_usd)
    : result.provider === "mock"
      ? "$0（mock 不计费）"
      : "$0（未知模型/免费）";
  meta.appendChild(metaTag("成本", costText));
  meta.appendChild(metaTag("尝试", `${result.attempts} 次`));
  if (result.schema_link) {
    meta.appendChild(
      metaTag(
        "Schema Linking",
        `${result.schema_link.tables.length} 表 · 节省 ${result.schema_link.saved_percent}% token`,
      )
    );
  }
  ctx.content.appendChild(meta);

  if (result.attempts > 1) {
    const notice = el(
      "div",
      "notice-box",
      `本次请求经过 ${result.attempts} 次尝试：执行失败后已把错误回填给模型完成自纠错，最终 SQL 通过安全校验。`
    );
    ctx.content.appendChild(notice);
  }

  ctx.content.appendChild(el("div", "section-label", "SQL"));
  const sqlBlock = el("div", "sql-block");
  const pre = el("pre", null, result.sql);
  const copyBtn = el("button", "copy-btn", "复制");
  copyBtn.type = "button";
  copyBtn.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(result.sql);
      toast("SQL 已复制");
    } catch (error) {
      toast("复制失败，请手动选择");
    }
  });
  sqlBlock.appendChild(pre);
  sqlBlock.appendChild(copyBtn);
  ctx.content.appendChild(sqlBlock);

  ctx.content.appendChild(el("div", "section-label", `结果 · ${result.row_count} 行`));
  if (!result.rows.length) {
    ctx.content.appendChild(el("div", "notice-box", "没有查询到符合条件的数据。"));
  } else {
    ctx.content.appendChild(buildTable(result));
  }

  if (result.chart) {
    ctx.content.appendChild(el("div", "section-label", "图表"));
    if (result.chart.type === "kpi") {
      ctx.content.appendChild(buildKpi(result));
    } else {
      const container = el("div", "chart-container");
      ctx.content.appendChild(container);
      requestAnimationFrame(() => renderEChart(container, result));
    }
  }

  if (result.explanation) {
    ctx.content.appendChild(el("p", "explanation", `SQL 说明：${result.explanation}`));
  }

  if (result.run_id) {
    state.currentRunId = result.run_id;
    loadTrace(result.run_id);
    loadRuns();
  }
  scrollToBottom();
}

function buildTable(result) {
  const wrapper = el("div", "table-wrap");
  const table = el("table", "data-table");
  const thead = el("thead");
  const headRow = el("tr");
  for (const column of result.columns) headRow.appendChild(el("th", null, column.name));
  thead.appendChild(headRow);
  table.appendChild(thead);
  const tbody = el("tbody");
  const rows = result.rows.slice(0, 100);
  for (const row of rows) {
    const tr = el("tr");
    for (let index = 0; index < result.columns.length; index += 1) {
      const column = result.columns[index];
      tr.appendChild(el("td", null, formatCell(row[index], column.name)));
    }
    tbody.appendChild(tr);
  }
  table.appendChild(tbody);
  wrapper.appendChild(table);
  const foot = el(
    "p",
    "table-foot",
    result.row_count > rows.length
      ? `共 ${result.row_count} 行，表格仅展示前 ${rows.length} 行${result.truncated ? "（服务端已截断至 200 行）" : ""}`
      : `共 ${result.row_count} 行${result.truncated ? "（服务端已截断至 200 行）" : ""}`
  );
  const container = el("div");
  container.appendChild(wrapper);
  container.appendChild(foot);
  return container;
}

function buildKpi(result) {
  const grid = el("div", "kpi-grid");
  const row = result.rows[0] || [];
  for (const columnName of result.chart.y) {
    const index = result.columns.findIndex((column) => column.name === columnName);
    if (index < 0) continue;
    const card = el("div", "kpi-card");
    card.appendChild(el("div", "kpi-label", columnName));
    card.appendChild(el("div", "kpi-value", formatCell(row[index], columnName)));
    grid.appendChild(card);
  }
  return grid;
}

function escapeEChartLabel(text) {
  return String(text);
}

function renderEChart(container, result) {
  if (typeof echarts === "undefined") {
    container.textContent = "图表库加载失败（vendor/echarts.min.js 缺失）";
    return;
  }
  const chart = result.chart;
  const names = result.columns.map((column) => column.name);
  const xIndex = names.indexOf(chart.x);
  if (xIndex < 0) return;
  const ySeries = chart.y
    .map((name) => ({ name, index: names.indexOf(name) }))
    .filter((item) => item.index >= 0);
  const categories = result.rows.map((row) => escapeEChartLabel(row[xIndex] ?? "—"));
  const rateAxis = isRateColumn(chart.y[0] || "");
  const option = {
    backgroundColor: "transparent",
    color: ["#3b82f6", "#22d3ee", "#a78bfa", "#f59e0b", "#34d399", "#f472b6"],
    textStyle: { color: "#c9d4e0", fontFamily: "inherit" },
    tooltip: {
      trigger: chart.type === "pie" ? "item" : "axis",
      backgroundColor: "#151e28",
      borderColor: "#243141",
      textStyle: { color: "#e6edf3" },
    },
    grid: { left: 56, right: 26, top: 24, bottom: categories.length > 10 ? 84 : 48 },
  };
  if (chart.type === "pie") {
    const valueIndex = names.indexOf(chart.y[0]);
    option.tooltip.formatter = "{b}: {c} ({d}%)";
    option.series = [
      {
        type: "pie",
        radius: ["40%", "70%"],
        center: ["50%", "52%"],
        avoidLabelOverlap: true,
        itemStyle: { borderColor: "#0b0f14", borderWidth: 2 },
        label: { color: "#c9d4e0" },
        data: result.rows.map((row) => ({
          name: escapeEChartLabel(row[xIndex]),
          value: row[valueIndex],
        })),
      },
    ];
    option.legend = { bottom: 0, textStyle: { color: "#8b98a9" }, type: "scroll" };
  } else {
    option.xAxis = {
      type: "category",
      data: categories,
      axisLabel: {
        color: "#8b98a9",
        rotate: categories.length > 12 ? 32 : 0,
        hideOverlap: true,
      },
      axisLine: { lineStyle: { color: "#243141" } },
      axisTick: { show: false },
    };
    option.yAxis = {
      type: "value",
      axisLabel: {
        color: "#8b98a9",
        formatter: rateAxis ? (value) => `${(value * 100).toFixed(1)}%` : (value) => formatNumber(value, 0),
      },
      splitLine: { lineStyle: { color: "#1b2532" } },
    };
    option.series = ySeries.map((item) => ({
      name: item.name,
      type: chart.type === "line" ? "line" : "bar",
      smooth: chart.type === "line",
      showSymbol: categories.length <= 30,
      symbolSize: 6,
      barMaxWidth: 38,
      emphasis: { focus: "series" },
      data: result.rows.map((row) => row[item.index]),
    }));
    if (categories.length > 30) {
      option.dataZoom = [
        { type: "inside", start: 0, end: 100 },
        {
          type: "slider",
          bottom: 8,
          height: 16,
          borderColor: "#243141",
          fillerColor: "rgba(59,130,246,0.18)",
          textStyle: { color: "#8b98a9" },
        },
      ];
    }
    option.legend =
      ySeries.length > 1
        ? { top: 0, textStyle: { color: "#8b98a9" } }
        : undefined;
  }
  const instance = echarts.init(container, null, { renderer: "canvas" });
  instance.setOption(option);
  state.charts.push(instance);
}

window.addEventListener("resize", () => {
  for (const chart of state.charts) {
    if (chart && !chart.isDisposed()) chart.resize();
  }
});

/* ------------------------------------------------------------------ 错误与历史回放 */

function renderError(ctx, payload) {
  finishCard(ctx, "失败");
  ctx.headTitle.textContent = "请求被中止";
  clear(ctx.content);
  const box = el("div", "error-box");
  box.appendChild(el("strong", null, `错误码 ${payload.code ?? "—"}`));
  box.appendChild(el("p", null, payload.message || "请求失败"));
  if (payload.run_id) {
    box.appendChild(el("p", "table-foot", `Trace 已记录：run #${payload.run_id}`));
  }
  const tips = el("p", "explanation");
  tips.textContent =
    "提示：系统只允许对白名单表执行单条 SELECT / UNION 查询；非法 SQL 会被护栏拒绝并记录到 Trace。";
  ctx.content.appendChild(box);
  ctx.content.appendChild(tips);
  if (payload.run_id) {
    state.currentRunId = payload.run_id;
    loadTrace(payload.run_id);
    loadRuns();
  }
  scrollToBottom();
}

async function replayRun(runId) {
  try {
    const detail = await fetchJSON(`/api/runs/${runId}`);
    renderTrace(detail);
    const run = detail.run;
    appendUserMessage(`（历史回放）${run.question}`);
    const ctx = createAssistantCard();
    finishCard(ctx, `历史运行 #${run.id}`);
    ctx.headTitle.textContent = run.title || "历史运行结果";
    clear(ctx.content);
    ctx.content.appendChild(el("h3", "result-title", run.title || "历史运行结果"));
    if (run.status !== "success") {
      const box = el("div", "error-box");
      box.appendChild(el("strong", null, `该次运行失败（code ${detail.error_code ?? "—"}）`));
      box.appendChild(el("p", null, detail.error_message || "未知错误"));
      ctx.content.appendChild(box);
      scrollToBottom();
      return;
    }
    ctx.content.appendChild(el("p", "result-summary", detail.summary || ""));
    ctx.content.appendChild(el("div", "section-label", "SQL"));
    const sqlBlock = el("div", "sql-block");
    sqlBlock.appendChild(el("pre", null, detail.sql || ""));
    ctx.content.appendChild(sqlBlock);
    if (detail.columns && detail.rows) {
      ctx.content.appendChild(el("div", "section-label", `结果 · ${detail.rows.length} 行`));
      ctx.content.appendChild(
        buildTable({
          columns: detail.columns,
          rows: detail.rows,
          row_count: detail.rows.length,
          truncated: false,
        })
      );
    }
    if (detail.chart && detail.chart.type && detail.chart.type !== "kpi") {
      const container = el("div", "chart-container");
      ctx.content.appendChild(container);
      requestAnimationFrame(() => renderEChart(container, { chart: detail.chart, columns: detail.columns || [], rows: detail.rows || [] }));
    }
    openTrace();
    scrollToBottom();
  } catch (error) {
    toast(`历史记录加载失败：${error.message}`);
  }
}

/* ------------------------------------------------------------------ 事件绑定 */

function bindEvents() {
  dom.form.addEventListener("submit", (event) => {
    event.preventDefault();
    ask();
  });

  dom.question.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      ask();
    }
  });

  dom.question.addEventListener("input", () => {
    dom.question.style.height = "auto";
    dom.question.style.height = `${Math.min(dom.question.scrollHeight, 180)}px`;
  });

  dom.btnTrace.addEventListener("click", toggleTrace);
  dom.btnTraceClose.addEventListener("click", closeTrace);

  dom.btnSidebar.addEventListener("click", () => {
    document.body.classList.toggle("sidebar-open");
  });

  document.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeTrace();
      document.body.classList.remove("sidebar-open");
    }
  });
}

async function init() {
  bindEvents();
  await Promise.all([loadHealth(), loadCatalog(), loadRuns()]);
}

init();