"use strict";

const content = document.getElementById("content");
const status = document.getElementById("status");
const appearance = document.getElementById("appearance");
const fmt = new Intl.NumberFormat("zh-CN");
const cash = new Intl.NumberFormat("en-US", { style: "currency", currency: "USD" });
const calendar = new Intl.DateTimeFormat("zh-CN", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
const labels = { desktop: "桌面端", cli: "CLI", other: "其他来源", all: "全部" };
const tabs = ["context", "quota", "history", "cost"];
const zero = [0, 0, 0, 0, 0, 0];
const state = { tab: "context", source: "all", period: "daily", page: 0,
  selectedDay: null, pinned: "", thread: "", data: null, audit: false, palette: "purple",
  subscription: "", hostTheme: null, quotaPending: false };
let lastMarkup;

function send(method, value = null) {
  window.meterCommand?.(method, value);
}
function safe(value) {
  return String(value ?? "").replace(/[&<>"']/g, ch => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[ch]);
}
function compact(value) {
  if (value === undefined || value === null || !Number.isFinite(value)) return "—";
  for (const [limit, unit] of [[1e9, "B"], [1e6, "M"], [1e3, "K"]]) {
    if (value >= limit) return (value / limit).toFixed(1).replace(/\.0$/, "") + unit;
  }
  return fmt.format(value);
}
function dateTime(value) { return value ? calendar.format(new Date(value * 1000)) : "—"; }
function percent(value) { return Number.isFinite(value) ? value.toFixed(1).replace(/\.0$/, "") + "%" : "—"; }
function duration(value) { return typeof value === "number" ? (value / 1000).toFixed(2) + " s" : "—"; }
function sum(rows) { return zero.map((_, i) => rows.reduce((result, row) => result + row[i], 0)); }
function dateFor(key) { return new Date(key + "T12:00:00Z"); }
function keyFor(date) { return date.toISOString().slice(0, 10); }
function shift(date, days) { return new Date(date.getTime() + days * 86400000); }
function tile(label, value, detail = "") {
  return `<div class="tile"><span>${safe(label)}</span><strong>${safe(value)}</strong>${detail ? `<span>${safe(detail)}</span>` : ""}</div>`;
}
function tiles(values) { return `<div class="numbers" style="--columns:${values.length}">${values.map(x => tile(...x)).join("")}</div>`; }
function card(title, hint, body) {
  return `<section class="card"><div class="section-title"><h2>${safe(title)}</h2><small>${safe(hint)}</small></div>${body}</section>`;
}
function track(value, style) { return `<div class="track" aria-hidden="true"><div class="${style}" style="width:${Math.min(100, Math.max(0, value))}%"></div></div>`; }
function caption(text) { return `<p class="caption">${safe(text)}</p>`; }
function empty(text) { return `<p class="empty">${safe(text)}</p>`; }
function tokenRows(value) {
  return [
    ["输入 Token", fmt.format(value[0])], ["缓存命中输入", fmt.format(value[1])],
    ["缓存写入输入", fmt.format(value[2])], ["输出 Token", fmt.format(value[3])],
    ["推理 Token", fmt.format(value[4])]
  ];
}
function rows(entries) {
  return entries.map(([label, value]) => `<div class="row"><span class="muted">${safe(label)}</span><strong>${safe(value)}</strong></div>`).join("");
}
function selectedSession() {
  const sessions = state.data?.sessions ?? [];
  const manual = sessions.find(session => session.id === state.pinned);
  if (manual) return manual;
  if (state.thread) return sessions.find(session => session.id === state.thread);
  return sessions.find(session => session.source === "desktop") || sessions[0];
}
function contextView() {
  const session = selectedSession();
  const mode = state.pinned === session?.id ? "手动选择" : state.thread ? "当前聊天" : "最近有记录的会话";
  const options = state.data.sessions.map(item => `<option value="${safe(item.id)}" ${state.pinned === item.id ? "selected" : ""}>${safe(item.title)} · ${labels[item.source]}</option>`).join("");
  const automatic = state.thread ? "自动 · 当前聊天" : "自动 · 最近有记录的会话";
  const choice = `<div class="row"><select id="session" class="session-select" aria-label="选择会话"><option value="">${automatic}</option>${options}</select><small>${mode}</small></div>`;
  if (!session) {
    const message = state.thread ? "当前聊天暂无本地用量记录。完成一次请求后可刷新。" : "本机暂无可统计的会话。";
    return `<div class="stack">${choice}${empty(message)}</div>`;
  }
  const context = session.context;
  const timing = session.timing;
  const used = context ? 100 * context.used / context.max : 0;
  const contextCard = card("上下文窗口", context?.model || session.model || "", context
    ? track(used, used >= 95 ? "red" : used >= 80 ? "amber" : "") + tiles([
      ["当前已用", compact(context.used), percent(used)], ["上下文上限", compact(context.max)],
      ["剩余空间", compact(Math.max(0, context.max - context.used))]
    ]) + caption("最近一次模型请求 · " + dateTime(context.at))
    : empty("这条会话尚未记录上下文窗口。"));
  const timingCard = card("生成速度与耗时", session.active ? "最近完成回合 · 当前回合进行中" : "最近完成回合", timing
    ? tiles([["平均输出速度", timing.speed ? timing.speed.toFixed(1) + " tok/s" : "—"],
      ["回合耗时", duration(timing.duration)], ["首 Token 延迟", duration(timing.ttft)],
      ["回合输出", compact(timing.output)]]) + caption("平均速度包含等待与工具执行时间。")
    : empty("这条会话暂无回合耗时记录。"));
  const detail = session.detail ?? {};
  const audit = `<details class="card" id="audit" ${state.audit ? "open" : ""}><summary>会话明细 · ${compact(session.total[5])} Token</summary>${rows([
    ...tokenRows(session.total), ["用户消息", fmt.format(detail.user ?? 0)],
    ["助手消息", fmt.format(detail.assistant ?? 0)], ["推理记录", fmt.format(detail.reasoning ?? 0)],
    ["工具调用", fmt.format(detail.tools ?? 0)], ["日志可识别附件", fmt.format(detail.attachments ?? 0)]
  ])}${caption("缓存输入是输入的子集，推理是输出的子集。附件按日志中的图片和文件项计数。")}</details>`;
  return `<div class="stack">${choice}${contextCard}${timingCard}${audit}</div>`;
}
function quotaView() {
  const rates = state.data.rates ?? [];
  const parsed = rates.map(rate => {
    const bands = rate.windows.map(window => {
      const reset = window.resets_at ?? window.resetsAt;
      const mins = window.window_minutes ?? window.windowDurationMins;
      const expired = reset && reset <= state.data.at;
      const left = Math.max(0, Math.min(100, 100 - (window.used_percent ?? window.usedPercent)));
      const name = mins >= 10080 && mins % 10080 === 0 ? mins / 10080 + " 周"
        : mins >= 60 && mins % 60 === 0 ? mins / 60 + " 小时" : mins ? mins + " 分钟" : "额度窗口";
      return `<div class="quota"><div class="row"><span>${name}</span><strong class="${left <= 15 ? "attention" : "good"}">${expired ? "等待新快照" : "剩余 " + percent(left)}</strong></div>
        ${expired || !Number.isFinite(left) ? "" : track(left, left <= 15 ? "amber" : "accent")}
        ${caption((expired ? "最后记录的重置时间 " : "重置于 ") + dateTime(reset))}</div>`;
    }).join("");
    return card(rate.name || (rate.id === "codex" ? "Codex 共享额度" : rate.id), dateTime(rate.at), bands);
  });
  const message = state.quotaPending ? "正在查询账号额度…" : state.data.quotaStatus || "会话日志会随新请求更新额度。";
  return `<div class="stack">${rates.length ? parsed.join("") : empty("本机暂无可用的额度快照。")}
    <section class="card"><div class="row"><p class="muted">${safe(message)}</p>
    <button type="button" id="quota-refresh" ${state.quotaPending ? "disabled" : ""}>查询账号额度</button></div></section></div>`;
}
function sourceOptions() {
  return `<label class="filters"><span class="muted">来源</span><select id="source">${Object.entries(labels).map(([key, label]) =>
    `<option value="${key}" ${state.source === key ? "selected" : ""}>${label}</option>`).join("")}</select></label>`;
}
function matching(group) {
  return state.source === "all" ? Object.values(group ?? {}) : group?.[state.source] ? [group[state.source]] : [];
}
function dayUsage(key) { return sum(matching(state.data.days[key]).map(row => row.usage)); }
function chart() {
  const today = dateFor(state.data.today);
  const end = state.page ? shift(today, -today.getUTCDay() - 365 - 371 * (state.page - 1)) : today;
  const start = shift(end, -end.getUTCDay() - 364);
  const weekly = state.period === "weekly";
  const keys = Object.keys(state.data.days).filter(key => matching(state.data.days[key]).length).sort();
  let total = state.period === "cumulative" ? sum(keys.filter(x => x < keyFor(start)).map(dayUsage))[5] : 0;
  const values = [];
  const step = weekly ? 7 : 1;
  for (let i = 0; i < 371; i += step) {
    const key = keyFor(shift(start, i));
    if (key > keyFor(end)) {
      values.push(null);
      continue;
    }
    const bucket = Array.from({ length: step }, (_, offset) => keyFor(shift(start, i + offset)))
      .filter(value => value <= keyFor(end));
    const usage = sum(bucket.map(dayUsage));
    const count = usage[5];
    total += count;
    values.push({ key, usage, value: state.period === "cumulative" ? total : count });
  }
  const nonzero = values.filter(d => d?.value).map(d => d.value).sort((a, b) => a - b);
  const cutoffs = [.25, .5, .75].map(q => nonzero[Math.floor(q * Math.max(0, nonzero.length - 1))]);
  const cells = values.map(item => {
    if (!item) return "<i></i>";
    const level = item.value ? 1 + cutoffs.filter(limit => item.value > limit).length : 0;
    const label = item.key + (weekly ? " 当周" : "") + " · " + fmt.format(item.value) + " Token";
    return `<button type="button" data-day="${item.key}" data-level="${level}" title="${label}" aria-label="${label}" aria-pressed="${item.key === state.selectedDay}"></button>`;
  }).join("");
  let lastMonth = -1;
  const months = Array.from({ length: 53 }, (_, i) => {
    const month = shift(start, i * 7).getUTCMonth();
    const label = lastMonth !== month ? month + 1 + "月" : "";
    lastMonth = month;
    return `<span>${label}</span>`;
  }).join("");
  const period = [["daily", "每天"], ["weekly", "每周"], ["cumulative", "累计"]].map(([key, label]) =>
    `<button type="button" data-period="${key}" aria-pressed="${state.period === key}">${label}</button>`).join("");
  const picked = state.selectedDay && values.find(d => d?.key === state.selectedDay);
  const selection = picked ? picked.key + (weekly ? " 当周" : "") + " · " + fmt.format(picked.value) + " Token" : "点选格子查看用量";
  const allowOlder = keys.some(key => key < keyFor(start));
  return `<section class="card"><div class="section-title chart-head"><h2>Token 活动</h2><div class="filters">${period}</div></div>
    <div class="row"><small>${keyFor(start)} 至 ${keyFor(end)}</small><div><button type="button" id="older" aria-label="上一年" ${allowOlder ? "" : "disabled"}>‹</button>
    <button type="button" id="newer" aria-label="下一年" ${state.page ? "" : "disabled"}>›</button></div></div>
    <div class="heat-scroll" data-palette="${state.palette}"><div class="months">${months}</div><div class="heat ${weekly ? "weekly" : ""}">${cells}</div>
    <div class="chart-caption caption"><span id="day-label">${selection}</span><span class="legend">少 <i></i><i data-level="1"></i><i data-level="2"></i><i data-level="3"></i><i data-level="4"></i> 多</span></div></div>
    ${picked && state.period !== "cumulative" ? `<div class="caption">${rows(tokenRows(picked.usage))}</div>` : ""}
    <div class="row caption"><span>${keys.length ? "最早记录 " + keys[0] : "暂无活动记录"}</span>
    <label>色阶 <select id="palette">${[["purple", "紫色"], ["blue", "蓝色"], ["green", "绿色"], ["orange", "橙色"]].map(([key, label]) => `<option value="${key}" ${state.palette === key ? "selected" : ""}>${label}</option>`).join("")}</select></label></div></section>`;
}
function historyView() {
  const day = state.data.today;
  const keys = Object.keys(state.data.days);
  const all = sum(keys.map(dayUsage));
  const now = dayUsage(day);
  const month = sum(keys.filter(x => x.startsWith(day.slice(0, 7))).map(dayUsage));
  const year = sum(keys.filter(x => x.startsWith(day.slice(0, 4))).map(dayUsage));
  return `<div class="stack"><div class="row"><h2>Token 总览</h2>${sourceOptions()}</div>
    ${tiles([["全部累计", compact(all[5]), fmt.format(all[5]) + " Token"], ["今日使用", compact(now[5])],
      ["本月使用", compact(month[5])], ["本年使用", compact(year[5])]])}${chart()}
    ${card("Token 构成", "本机累计", rows(tokenRows(all)) + (state.data.missingMainRollouts
      ? caption(state.data.missingMainRollouts + " 条本机会话索引缺少用量日志。") : ""))}</div>`;
}
function costView() {
  const models = Object.entries(state.data.models).map(([model, sources]) => {
    const records = matching(sources);
    return { model, total: sum(records.map(row => row.usage))[5],
      priced: records.reduce((result, row) => result + row.priced, 0),
      usd: records.reduce((result, row) => result + row.usd, 0),
      monthUsd: records.reduce((result, row) => result + (row.monthUsd || 0), 0),
      monthPriced: records.reduce((result, row) => result + (row.monthPriced || 0), 0) };
  }).filter(x => x.total).sort((a, b) => b.total - a.total);
  const total = models.reduce((n, item) => n + item.total, 0);
  const priced = models.reduce((n, item) => n + item.priced, 0);
  const usd = models.reduce((n, item) => n + item.usd, 0);
  const monthUsd = models.reduce((n, item) => n + item.monthUsd, 0);
  const monthPriced = models.reduce((n, item) => n + item.monthPriced, 0);
  const subscription = state.subscription === "" ? null : Number(state.subscription);
  const table = models.length ? `<table><thead><tr><th>模型</th><th>Token</th><th>API 估算</th></tr></thead><tbody>${models.map(item =>
    `<tr><td class="model">${safe(item.model)}</td><td>${compact(item.total)}</td><td>${item.priced ? cash.format(item.usd) : "无价目"}</td></tr>`).join("")}</tbody></table>` : empty("当前来源暂无用量记录。");
  return `<div class="stack"><div class="row"><h2>按标准 API 价格估算</h2>${sourceOptions()}</div>${tiles([
    ["估算费用", priced ? cash.format(usd) : "—"], ["可计价 Token", compact(priced), total ? percent(100 * priced / total) + " 覆盖" : ""],
    ["缺少价目", compact(total - priced)]
  ])}${card("本月 API 与订阅参考", "USD", tiles([
    ["本月 API 估算", monthPriced ? cash.format(monthUsd) : "—"],
    ["填写的月订阅费", subscription === null ? "—" : cash.format(subscription)],
    ["API 估算减月费", monthPriced && subscription !== null ? cash.format(monthUsd - subscription) : "—"]
  ]) + `<label class="row caption"><span>每月订阅费（USD）</span>
    <input id="subscription" type="number" min="0" max="1000000" step="0.01" placeholder="输入参考金额" value="${safe(state.subscription)}"></label>`)
  }${card("按模型", "本机累计 · USD", table + caption("按 2026-11-27 的标准 API 价目、长上下文费率与 30 分钟缓存写入价估算。ChatGPT 实际扣费和账单以账号为准。"))}</div>`;
}
function render() {
  document.querySelectorAll("[data-tab]").forEach(button => button.setAttribute("aria-pressed", button.dataset.tab === state.tab));
  const snapshot = state.data;
  if (!snapshot) return;
  if (snapshot.error) {
    lastMarkup = undefined;
    content.textContent = typeof snapshot.error === "string" ? snapshot.error : "读取本地用量失败。可点击右上角重试。";
    return;
  }
  status.textContent = "本地日志 · " + snapshot.files + " 个记录文件 · " +
    new Date(snapshot.at * 1000).toLocaleTimeString("zh-CN", { hour: "2-digit", minute: "2-digit" });
  const view = { context: contextView, quota: quotaView, history: historyView, cost: costView }[state.tab];
  const markup = view();
  if (markup !== lastMarkup) {
    lastMarkup = markup;
    const offset = content.scrollTop;
    const focused = content.contains(document.activeElement) ? document.activeElement : null;
    const focusId = focused?.id;
    const day = focused?.dataset.day;
    const input = focusId === "subscription" ? focused.value : null;
    content.innerHTML = markup;
    content.scrollTop = offset;
    const replacement = document.getElementById("subscription");
    if (input !== null && replacement) replacement.value = input;
    if (focusId) document.getElementById(focusId)?.focus({ preventScroll: true });
    if (day) content.querySelector('[data-day="' + day + '"]')?.focus({ preventScroll: true });
  }
}
function showTab(tab) {
  if (!tabs.includes(tab)) return;
  if (state.tab !== tab) content.scrollTop = 0;
  state.tab = tab;
  render();
}
function setAppearance(theme) {
  appearance.value = theme;
  const active = theme === "system" ? state.hostTheme : theme;
  if (active) document.documentElement.dataset.theme = active;
  else delete document.documentElement.dataset.theme;
}
window.updateMeter = (data, thread) => {
  state.data = data;
  if (typeof thread === "string") state.thread = thread;
  render();
};
window.showMeterTab = showTab;
window.setMeterHostContext = context => {
  if (["dark", "light"].includes(context.theme)) {
    state.hostTheme = context.theme;
    setAppearance(appearance.value);
  }
  if (context.displayMode) document.documentElement.dataset.display = context.displayMode;
};
window.setMeterQuotaPending = active => {
  state.quotaPending = active;
  render();
};
window.setMeterStatus = message => { status.textContent = message; };
window.setMeterPreferences = (theme, palette, subscription) => {
  setAppearance(theme);
  if (["purple", "blue", "green", "orange"].includes(palette)) state.palette = palette;
  state.subscription = subscription || "";
  render();
};
document.addEventListener("click", event => {
  const button = event.target.closest("button");
  if (!button) return;
  if (button.dataset.tab) showTab(button.dataset.tab);
  if (button.id === "refresh") send("refresh");
  if (button.id === "quota-refresh") send("quota");
  if (button.dataset.period) {
    state.period = button.dataset.period;
    state.selectedDay = null;
    render();
  }
  if (button.dataset.day) { state.selectedDay = button.dataset.day; render(); }
  if (button.id === "older" || button.id === "newer") {
    state.page += button.id === "older" ? 1 : -1;
    state.selectedDay = null;
    render();
  }
});
document.addEventListener("change", event => {
  const { id, value } = event.target;
  if (id === "session") state.pinned = value;
  if (id === "source") { state.source = value; state.selectedDay = null; state.page = 0; }
  if (id === "appearance") { setAppearance(value); send("appearance", value); }
  if (id === "palette") { state.palette = value; send("palette", value); }
  if (id === "subscription") {
    if (value !== "" && !event.target.validity.valid) {
      event.target.reportValidity();
      return;
    }
    state.subscription = value;
    send("subscription", value);
  }
  render();
});
content.addEventListener("toggle", event => {
  if (event.target.id === "audit") state.audit = event.target.open;
}, true);
