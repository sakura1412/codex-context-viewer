"use strict";

(() => {
  const key = "codex-context-viewer:preferences";
  const prefs = { appearance: "system", palette: "purple", subscription: "" };
  try {
    const saved = JSON.parse(localStorage.getItem(key));
    for (const key of Object.keys(prefs)) {
      if (typeof saved?.[key] === "string") prefs[key] = saved[key];
    }
  } catch {
    // Some hosts disable storage in the app iframe.
  }
  if (!["system", "dark", "light"].includes(prefs.appearance)) prefs.appearance = "system";
  const subscription = Number(prefs.subscription);
  if (!Number.isFinite(subscription) || subscription < 0 || subscription > 1000000) prefs.subscription = "";
  window.setMeterPreferences(prefs.appearance, prefs.palette, prefs.subscription);

  const metaKey = "codex-context-viewer";
  const pending = new Map();
  let sequence = 0;
  let origin = "*";
  let ready = false;
  let inFlight = false;
  let chosenInitialTab = false;
  let overview = false;
  let lastSnapshotTime = 0;
  let schedule;
  let observer;
  let hostContext = { displayMode: "inline" };
  let lastSize = "";

  function post(message) {
    window.parent.postMessage({ jsonrpc: "2.0", ...message }, origin);
  }

  function request(method, params, timeout = 22000) {
    return new Promise((resolve, reject) => {
      const id = ++sequence;
      const timer = setTimeout(() => {
        pending.delete(id);
        reject(new Error("Codex response timed out"));
      }, timeout);
      pending.set(id, { resolve, reject, timer });
      post({ id, method, params });
    });
  }

  function applyContext(update) {
    hostContext = { ...hostContext, ...update };
    const fixed = "height" in (hostContext.containerDimensions ?? {});
    window.setMeterHostContext({
      theme: hostContext.theme,
      displayMode: fixed ? "fixed" : hostContext.displayMode
    });
    sendSize();
  }

  function sendSize() {
    if (!ready || hostContext.displayMode !== "inline" ||
        "height" in (hostContext.containerDimensions ?? {})) return;
    const width = document.documentElement.clientWidth;
    const height = Math.ceil(document.body.getBoundingClientRect().height);
    const size = width + "×" + height;
    if (size === lastSize) return;
    lastSize = size;
    post({ method: "ui/notifications/size-changed", params: { width, height } });
  }

  function accept(result) {
    const data = result?._meta?.[metaKey];
    if (!data?.snapshot || typeof data.snapshot.at !== "number") return false;
    if (data.initialTab && !chosenInitialTab) {
      chosenInitialTab = true;
      overview = data.initialTab === "history";
      window.showMeterTab(data.initialTab);
    }
    if (data.snapshot.at >= lastSnapshotTime) {
      lastSnapshotTime = data.snapshot.at;
      window.updateMeter(data.snapshot, overview ? "" : data.threadId);
    }
    return true;
  }

  async function refresh(refreshQuota = false) {
    if (!ready || inFlight) return;
    inFlight = true;
    const button = document.getElementById("refresh");
    button.disabled = true;
    if (refreshQuota) window.setMeterQuotaPending(true);
    try {
      const reply = await request("tools/call", {
        name: "read_usage_snapshot",
        arguments: { refreshQuota }
      });
      if (reply.isError || !accept(reply)) throw new Error("No usage snapshot");
    } catch {
      report("读取本地用量失败。点击刷新可重试。");
    } finally {
      inFlight = false;
      button.disabled = false;
      if (refreshQuota) window.setMeterQuotaPending(false);
    }
  }

  function report(message) {
    if (lastSnapshotTime) window.setMeterStatus(message);
    else window.updateMeter({ error: message });
  }

  function stop() {
    ready = false;
    clearInterval(schedule);
    observer?.disconnect();
    for (const { reject, timer } of pending.values()) {
      clearTimeout(timer);
      reject(new Error("Panel closed"));
    }
    pending.clear();
  }

  window.meterCommand = (method, value) => {
    if (method === "refresh") { refresh(); return; }
    if (method === "quota") { refresh(true); return; }
    if (Object.hasOwn(prefs, method)) {
      prefs[method] = value;
      try { localStorage.setItem(key, JSON.stringify(prefs)); } catch {}
    }
  };

  window.addEventListener("message", event => {
    if (event.source !== window.parent || (origin !== "*" && event.origin !== origin)) return;
    const message = event.data;
    if (!message || message.jsonrpc !== "2.0") return;
    if (pending.has(message.id)) {
      const { resolve, reject, timer } = pending.get(message.id);
      pending.delete(message.id);
      clearTimeout(timer);
      if (event.origin && event.origin !== "null") origin = event.origin;
      if (message.error) reject(new Error("Codex rejected the request"));
      else resolve(message.result);
      return;
    }
    switch (message.method) {
      case "ui/notifications/tool-result":
        if (!accept(message.params) && message.params?.isError) {
          report("读取本地用量失败。点击刷新可重试。");
        }
        break;
      case "ui/notifications/host-context-changed":
        applyContext(message.params);
        break;
      case "ui/notifications/tool-cancelled":
        report("读取本地用量已取消。点击刷新可重试。");
        break;
      case "ui/resource-teardown":
        stop();
        post({ id: message.id, result: {} });
        break;
      case "ping":
        if (message.id !== undefined) post({ id: message.id, result: {} });
        break;
    }
  });
  window.addEventListener("pagehide", stop);
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) refresh();
  });

  async function connect() {
    if (window.parent === window) {
      report("请从 Codex 的插件入口打开用量看板。");
      return;
    }
    if (ready) return;
    const button = document.getElementById("refresh");
    button.disabled = true;
    try {
      const result = await request("ui/initialize", {
        protocolVersion: "2026-01-26",
        appInfo: { name: "Codex Context Viewer", version: "2.0.0" },
        appCapabilities: { availableDisplayModes: ["inline", "fullscreen"] }
      }, 8000);
      ready = true;
      post({ method: "ui/notifications/initialized", params: {} });
      applyContext(result.hostContext);
      observer = new ResizeObserver(sendSize);
      observer.observe(document.body);
      schedule = setInterval(() => {
        if (!document.hidden) refresh();
      }, 10000);
      setTimeout(() => { if (!lastSnapshotTime) refresh(); }, 3000);
    } catch {
      report("暂时无法连接 Codex。点击刷新可重试。");
    } finally {
      button.disabled = false;
    }
  }

  const command = window.meterCommand;
  window.meterCommand = (method, value) => {
    if (method === "refresh" && !ready) connect();
    else command(method, value);
  };
  connect();
})();
