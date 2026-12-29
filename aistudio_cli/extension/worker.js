"use strict";
importScripts("pair.js", "audio-export.js");
const BASE = "http://127.0.0.1:31947",
  STUDIO = "https://aistudio.google.com";
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let busy = false,
  current = null;
const hex = (a) =>
  Array.from(new Uint8Array(a), (x) => x.toString(16).padStart(2, "0")).join(
    "",
  );
const enc = new TextEncoder();
async function mac(s) {
  const k = await crypto.subtle.importKey(
    "raw",
    enc.encode(PAIR),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"],
  );
  return hex(await crypto.subtle.sign("HMAC", k, enc.encode(s)));
}
async function claim() {
  const nonce = crypto.randomUUID();
  const r = await fetch(BASE + "/hello?nonce=" + nonce, {
    cache: "no-store", redirect: "error", credentials: "omit",
    signal: AbortSignal.timeout(1600),
  });
  if (!r.ok) return;
  const a = await r.json();
  if (a.proof !== (await mac("server:" + nonce + ":" + a.id))) return;
  const auth = await mac("edge:" + nonce + ":" + a.id);
  const response = await fetch(BASE + "/claim", {
    method: "POST", redirect: "error", credentials: "omit", cache: "no-store",
    headers: { "X-Studio-Session": auth, "X-Studio-Nonce": nonce },
    signal: AbortSignal.timeout(5000),
  });
  if (!response.ok) return;
  return { auth, job: await response.json() };
}
async function send(kind, body = {}) {
  if (!current) throw Error("client_gone");
  const res = await fetch(BASE + "/" + kind, {
    method: "POST", redirect: "error", credentials: "omit", cache: "no-store",
    headers: {
      "X-Studio-Session": current.auth,
      "Content-Type": "application/json",
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(20000),
  });
  if (!res.ok) throw Error("client_gone");
  return res.json();
}
function checkJob(job) {
  if (!/^[a-z0-9.-]{2,80}$/.test(job.model)) throw Error("invalid_model");
  if (
    job.url &&
    !/^https:\/\/aistudio\.google\.com\/(?:prompts|music)\/[A-Za-z0-9_-]{10,160}$/.test(
      job.url,
    )
  )
    throw Error("invalid_link");
  if (
    ![
      "chat",
      "video",
      "image",
      "tts",
      "music",
      "transcribe",
      "decision",
      "live",
      "build",
      "models",
      "agent",
    ].includes(job.mode)
  )
    throw Error("invalid_mode");
}
// The only permitted target is an inactive tab created by this worker.
// An existing Edge window is required. Never create, focus or resize a window.
async function lookup(space) {
  if (!space) return null;
  return chrome.tabs.get(space.tab).catch(() => null);
}
function studioURL(url) {
  return !!url?.startsWith(STUDIO + "/");
}
async function checkWorkspace(space, collecting = false) {
  const t = await lookup(space);
  if (!t || t.incognito || t.windowId !== space.win || !space.temporary ||
      !studioURL(t.url) || (t.pendingUrl && !studioURL(t.pendingUrl)))
    throw Error("workspace_changed");
  if (t.active && !collecting) throw Error("background_tab_active");
  return t;
}
async function forget(space) {
  const stored = (await chrome.storage.session.get("workspace")).workspace;
  if (!stored || stored.tab !== space.tab || stored.key !== space.key) return "detached";
  await chrome.storage.session.remove("workspace");
  // Keep user-activated, moved or navigated tabs. Verify an isolated-world
  // ownership marker in the very document that received the command.
  try {
    const t = await checkWorkspace(space);
    if (t.pendingUrl || t.pinned || space.touched) return "detached";
    const [owner] = await chrome.scripting.executeScript({
      target: { tabId: t.id },
      func: () => globalThis.__studioOwner,
    });
    if (!space.owner || owner?.result !== space.owner) return "detached";
    const fresh = await checkWorkspace(space);
    if (fresh.pendingUrl || fresh.pinned || fresh.url !== t.url) return "detached";
    await chrome.tabs.remove(t.id);
    return "closed";
  } catch {
    return "detached";
  }
}
async function acquire(job) {
  const old = (await chrome.storage.session.get("workspace")).workspace;
  let t = await lookup(old);
  if (old?.pending && (!job.resume || old.key !== job.id))
    throw Error("pending_job:" + old.key);
  const same = t && old.key === job.id && job.resume;
  if (same && !job.url) {
    await checkWorkspace(old);
    const [mark] = await chrome.scripting.executeScript({
      target: { tabId: t.id }, func: () => globalThis.__studioOwner,
    });
    if (!old.owner || mark?.result !== old.owner) throw Error("no_saved_tab");
  }
  if (job.reuse && !same && !job.url) throw Error("no_saved_tab");
  if (t && !same) {
    await forget(old);
    t = null;
  }
  const dest = job.url || STUDIO + (job.mode === "build"
    ? "/apps" : "/prompts/new_chat?model=" + encodeURIComponent(job.model));
  if (t) {
    await checkWorkspace(old);
    // Failed downloads stay bound to the same conversation, never navigate
    // an unrelated document. Recovery is read-only and cannot press Run.
    if (job.url && t.url.split(/[?#]/)[0] !== job.url) throw Error("wrong_conversation");
    current.space = old;
    current.space.delivered = false;
    current.space.pending = true;
    await chrome.storage.session.set({workspace: current.space});
  } else {
    const windows = await chrome.windows.getAll({ windowTypes: ["normal"] });
    const normal = windows.filter(w => !w.incognito);
    const w = normal.find(w => w.focused) || normal[0];
    if (!w) throw Error("edge_window_required");
    t = await chrome.tabs.create({ windowId: w.id, url: dest, active: false });
    current.space = { tab: t.id, win: w.id, temporary: true, key: job.id,
      pending: !!job.resume, owner: crypto.randomUUID() };
    await chrome.storage.session.set({ workspace: current.space });
    if (t.active) throw Error("background_tab_active");
    if (["tts", "music", "video"].includes(job.mode)) await chrome.tabs.update(t.id, { muted: true });
  }
  const layout = ["image", "chat", "video", "agent"].includes(job.mode)
    && !job.inspect && !job.dry;
  const deadline = Date.now() + 45000;
  let injected;
  while (Date.now() < deadline) {
    const info = await chrome.tabs.get(t.id);
    if (info.active) throw Error("background_tab_active");
    if (info.url?.startsWith("https://accounts.google.com/")) throw Error("login_required");
    if (studioURL(info.url) && !info.pendingUrl &&
        (!job.url || info.url.split(/[?#]/)[0] === job.url)) {
      if (layout && info.url.startsWith(STUDIO + "/prompts/") && !injected) {
        const result = await chrome.scripting.executeScript({
          world: "MAIN", target: { tabId: t.id }, injectImmediately: true,
          files: ["turn-layout.js"],
        }).catch(() => []);
        injected = result[0]?.documentId;
        current.layout = !!injected;
      }
      // The app often has interactive controls long before the last resource loads.
      const [doc] = await chrome.scripting.executeScript({
        target: { tabId: t.id }, injectImmediately: true,
        func: owner => {
          globalThis.__studioOwner = owner;
          return document.readyState !== "loading";
        }, args: [current.space.owner],
      }).catch(() => []);
      if (doc?.result) {
        if (injected && injected !== doc.documentId) { injected = null; continue; }
        current.documentId = doc.documentId;
        return t.id;
      }
    }
    await sleep(180);
  }
  throw Error("page_timeout");
}
chrome.tabs.onActivated.addListener(({tabId}) => {
  if (current?.space?.tab === tabId) current.space.touched = true;
});
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (
    !current?.space ||
    sender.tab?.id !== current.space.tab ||
    sender.frameId !== 0 ||
    sender.documentId !== current.documentId ||
    msg.requestId !== current.requestId ||
    !sender.url?.startsWith(STUDIO + "/")
  )
    return false;
  if (
    ![
      "commit",
      "progress",
      "chunk",
      "input",
      "heartbeat",
      "exportAudio",
    ].includes(msg.kind)
  )
    return false;
  (async () => {
    const reading = ["progress", "chunk", "heartbeat"].includes(msg.kind) &&
      (current.space.pending || current.job.resume);
    if (msg.kind !== "chunk" || !reading) await checkWorkspace(current.space, reading);
    if (!current || msg.requestId !== current.requestId) throw Error("stale_message");
    if (msg.kind === "exportAudio") {
      if (
        !["tts", "music"].includes(current.job.mode) ||
        !current.space.pending ||
        current.job.dry ||
        current.job.inspect ||
        current.exporting
      )
        throw Error("export_denied");
      current.exporting = true;
      const data = await chrome.scripting.executeScript({
        target: { tabId: current.space.tab },
        world: "MAIN",
        func: audioExport,
      });
      const url = data[0]?.result;
      if (!url?.startsWith("blob:" + STUDIO + "/"))
        throw Error("audio_export_unavailable");
      return { url };
    }
    if (msg.kind === "commit") {
      if (current.job.resume || current.job.dry || current.job.inspect || current.space.pending)
        throw Error("duplicate");
      current.space.pending = true;
      await chrome.storage.session.set({ workspace: current.space });
    }
    return send(msg.kind, msg.data);
  })().then(
    (result) => reply({ result }),
    (err) => reply({ error: err.message }),
  );
  return true;
});
async function poll() {
  if (busy) return;
  busy = true;
  let timer;
  try {
    current = await claim();
    if (!current) return;
    const job = current.job;
    current.requestId = crypto.randomUUID();
    hotUntil = Date.now() + 15000;
    await chrome.action.setBadgeText({ text: "…" });
    if (job.mode === "doctor") {
      const s = (await chrome.storage.session.get("workspace")).workspace;
      const tab = await lookup(s);
      await send("done", {
        connected: true, version: chrome.runtime.getManifest().version,
        route: "background-tab", window: !tab ? "not_open" : tab.active ? "active" : "background",
        pending: s?.pending ? s.key : null, awaitingVerification: !!s?.delivered,
      });
      return;
    }
    if (job.mode === "release" || job.mode === "verified") {
      const { workspace } = await chrome.storage.session.get("workspace");
      if (!workspace && job.mode === "verified") {
        await send("done", {cleanup: "absent"});
        return;
      }
      if (!workspace || workspace.key !== job.id ||
          (job.mode === "verified" && !workspace.delivered))
        throw Error("wrong_pending_id");
      const cleanup = await forget(workspace);
      await send("done", { released: job.id, submitted: false, cleanup });
      return;
    }
    checkJob(job);
    timer = setInterval(() => send("heartbeat").catch(() => {}), 7000);
    const id = await acquire(job);
    await checkWorkspace(current.space, false);
    await chrome.scripting.executeScript({
      target: { tabId: id, documentIds: [current.documentId] },
      injectImmediately: true, files: ["studio.js"],
    });
    const limit =
      job.dry || job.inspect || job.mode === "models"
        ? job.files?.length
          ? 95
          : 65
        : (job.timeout || 60) + 90;
    let deadline;
    let data;
    try {
      data = await Promise.race([
        chrome.tabs.sendMessage(id, { exec: job, requestId: current.requestId }, { documentId: current.documentId }),
        new Promise((_, reject) => {
          deadline = setTimeout(
            () => reject(Error("page_stalled")),
            limit * 1000,
          );
        }),
      ]);
    } finally {
      clearTimeout(deadline);
    }
    if (!data || data.error) throw Error(data?.error || "empty_result");
    if (current.space.pending && job.verifyLocal) {
      current.space.delivered = true;
      await chrome.storage.session.set({ workspace: current.space });
      data.awaitingVerification = true;
      await send("done", data);
    } else {
      if (!current.space.pending) data.cleanup = await forget(current.space);
      await send("done", data);
      if (current.space.pending) await forget(current.space);
    }
  } catch (e) {
    if (current) {
      let err = String(e.message || "bridge_error");
      if (!/^[a-zA-Z0-9_./: -]{1,130}$/.test(err))
        err = "edge_operation_failed";
      if (current.space && (!current.space.pending ||
          ["permission_denied", "quota", "blocked_by_model"].includes(err) ||
          (err === "generation_failed" && current.job.mode !== "image"))) {
        await forget(current.space).catch(() => {});
      }
      await send("error", { error: err }).catch(() => {});
    }
  } finally {
    if (timer) clearInterval(timer);
    if (current?.layout && current?.space && current.documentId) {
      await chrome.scripting
        .executeScript({
          target: { tabId: current.space.tab, documentIds: [current.documentId] },
          world: "MAIN",
          func: () => {
            window[Symbol.for("ai-studio-cli.layout")]?.();
          },
        })
        .catch(() => {});
    }
    if (current) {
      hotUntil = Date.now() + 15000;
      await chrome.action.setBadgeText({ text: "" }).catch(() => {});
    }
    current = null;
    busy = false;
  }
}
function start() {
  chrome.alarms.create("check", { periodInMinutes: 0.5 });
  poll();
}
chrome.runtime.onInstalled.addListener(start);
chrome.runtime.onStartup.addListener(start);
chrome.alarms.onAlarm.addListener(poll);
chrome.action.onClicked.addListener(poll);
let hotUntil = 0;
async function tick() {
  try { await poll(); } finally {
    setTimeout(tick, Date.now() < hotUntil ? 220 : 1800);
  }
}
tick();
