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
async function acquire(job) {
  let old = (await chrome.storage.session.get("workspace")).workspace;
  let w =
    old &&
    (await chrome.windows.get(old.win, { populate: true }).catch(() => null));
  let t = w?.tabs.find((tab) => tab.id === old.tab);
  if (w && (!t || w.tabs.length !== 1)) throw Error("workspace_changed");
  if (w && w.state !== "minimized") throw Error("minimize_workspace");
  if (t && !(t.url || t.pendingUrl || "").startsWith(STUDIO + "/"))
    throw Error("workspace_changed");
  if (
    job.resume &&
    job.url &&
    old?.key === job.id &&
    t?.url?.split(/[?#]/)[0] === job.url
  )
    job.reuse = true;
  if (job.reuse && (!t || old.key !== job.id)) throw Error("no_saved_tab");
  if (old?.pending && t && old.key !== job.id)
    throw Error("pending_job:" + old.key);
  const dest =
    job.url ||
    STUDIO +
      (job.mode === "build"
        ? "/apps"
        : "/prompts/new_chat?model=" + encodeURIComponent(job.model));
  if (!w) {
    w = await chrome.windows.create({
      url: dest,
      type: "normal",
      state: "minimized",
      focused: false,
    });
    t = w.tabs[0];
    if (w.state !== "minimized")
      await chrome.windows.update(w.id, { state: "minimized", focused: false });
  } else if (!job.reuse) {
    if (t.url === dest) await chrome.tabs.reload(t.id);
    else await chrome.tabs.update(t.id, { url: dest });
  }
  current.space = { win: w.id, tab: t.id, key: job.id, pending: !!job.reuse };
  await chrome.storage.session.set({ workspace: current.space });
  const layout =
    ["image", "chat", "video", "agent"].includes(job.mode) &&
    !job.inspect &&
    !job.dry;
  if (!job.reuse) await sleep(layout ? 90 : 600);
  for (let i = 0; i < 110; i++) {
    const info = await chrome.tabs.get(t.id);
    if (info.url?.startsWith("https://accounts.google.com/"))
      throw Error("login_required");
    if (
      layout &&
      info.url?.startsWith(STUDIO + "/prompts/") &&
      (!job.url || info.url.startsWith(job.url)) &&
      (!current.layout || info.status === "complete")
    ) {
      const result = await chrome.scripting
        .executeScript({
          world: "MAIN",
          target: { tabId: t.id },
          injectImmediately: true,
          files: ["turn-layout.js"],
        })
        .catch(() => []);
      current.layout = !!result.length;
    }
    if (
      info.status === "complete" &&
      info.url?.startsWith(STUDIO + "/") &&
      (!job.url || info.url.startsWith(job.url))
    )
      return t.id;
    await sleep(400);
  }
  throw Error("page_timeout");
}
async function ensureQuiet() {
  const w = await chrome.windows.get(current.space.win, { populate: true });
  if (
    w.state !== "minimized" ||
    w.tabs.length !== 1 ||
    w.tabs[0].id !== current.space.tab
  )
    throw Error("minimize_workspace");
}
chrome.runtime.onMessage.addListener((msg, sender, reply) => {
  if (
    !current?.space ||
    sender.tab?.id !== current.space.tab ||
    sender.frameId !== 0 ||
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
    await ensureQuiet();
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
    await chrome.action.setBadgeText({ text: "…" });
    if (job.mode === "doctor") {
      const s = (await chrome.storage.session.get("workspace")).workspace;
      const w = s && (await chrome.windows.get(s.win).catch(() => null));
      await send("done", {
        connected: true,
        version: chrome.runtime.getManifest().version,
        window: w?.state || "not_open",
        pending: s?.pending && w ? s.key : null,
      });
      return;
    }
    if (job.mode === "release") {
      const { workspace } = await chrome.storage.session.get("workspace");
      if (!workspace || workspace.key !== job.id)
        throw Error("wrong_pending_id");
      workspace.pending = false;
      await chrome.storage.session.set({ workspace });
      await send("done", { released: job.id, submitted: false });
      return;
    }
    checkJob(job);
    timer = setInterval(() => send("heartbeat").catch(() => {}), 7000);
    const id = await acquire(job);
    await ensureQuiet();
    await chrome.scripting.executeScript({
      target: { tabId: id },
      files: ["studio.js"],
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
        chrome.tabs.sendMessage(id, { exec: job }, { frameId: 0 }),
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
    await send("done", data);
    current.space.pending = false;
    await chrome.storage.session.set({ workspace: current.space });
  } catch (e) {
    if (current) {
      let err = String(e.message || "bridge_error");
      if (!/^[a-zA-Z0-9_./: -]{1,130}$/.test(err))
        err = "edge_operation_failed";
      await send("error", { error: err }).catch(() => {});
      if (
        current.space &&
        [
          "permission_denied",
          "quota",
          "generation_failed",
          "blocked_by_model",
        ].includes(err)
      ) {
        current.space.pending = false;
        await chrome.storage.session.set({ workspace: current.space });
      }
    }
  } finally {
    if (timer) clearInterval(timer);
    if (current?.layout && current?.space) {
      await chrome.scripting
        .executeScript({
          target: { tabId: current.space.tab },
          world: "MAIN",
          func: () => {
            window[Symbol.for("ai-studio-cli.layout")]?.();
          },
        })
        .catch(() => {});
    }
    if (current) await chrome.action.setBadgeText({ text: "" });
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
setInterval(poll, 2000);
poll();
