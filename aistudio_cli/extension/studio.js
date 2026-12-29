/* Isolated-world content script. No arbitrary code, no account or network inspection. */
(() => {
  if (typeof globalThis.__studioListener === "function")
    chrome.runtime.onMessage.removeListener(globalThis.__studioListener);
  const all = (q, r = document) => Array.from(r.querySelectorAll(q));
  const visible = (e) =>
    !!(
      e &&
      e.getClientRects().length &&
      getComputedStyle(e).visibility !== "hidden" &&
      !e.closest("[aria-hidden=true],[inert]")
    );
  const clean = (s) => (s || "").replace(/\s+/g, " ").trim();
  const label = (e) =>
    clean(
      e?.getAttribute("aria-label") ||
        e?.getAttribute("title") ||
        e?.innerText ||
        e?.getAttribute("placeholder"),
    );
  const text = (e) => clean(e?.innerText);
  const vis = (q, r = document) => all(q, r).filter(visible);
  const one = (q, r = document) => vis(q, r)[0];
  const matches = (e, key) =>
    key instanceof RegExp ? key.test(label(e)) : label(e) === key;
  const btn = (key, r = document) =>
    vis("button,[role=button],[role=switch],mat-slide-toggle", r).find((x) =>
      matches(x, key),
    );
  const disabled = (e) =>
    !e || e.disabled || e.getAttribute("aria-disabled") === "true";
  const fail = (e) => {
    throw Error(e);
  };
  const click = (e, msg = "control_unavailable") => {
    if (disabled(e)) fail(msg);
    e.click();
  };
  const delay = (ms) => new Promise((r) => setTimeout(r, ms));
  async function until(fn, reason = "control_timeout", limit = 12500) {
    const end = Date.now() + limit;
    for (;;) {
      const v = fn();
      if (v) return v;
      if (Date.now() >= end) fail(reason);
      // Hidden tabs throttle timers. Wake on actual DOM changes, while keeping
      // a timer for controls whose value changes without mutating the DOM.
      await changed(300);
    }
  }
  function changed(ms) {
    return new Promise(resolve => {
      let timer;
      const observer = new MutationObserver(finish);
      function finish() {
        clearTimeout(timer);
        observer.disconnect();
        resolve();
      }
      observer.observe(document.documentElement, {
        childList: true, subtree: true,
        attributes: true, attributeFilter: ["disabled", "aria-disabled", "aria-selected"],
      });
      timer = setTimeout(finish, ms);
    });
  }
  let requestId;
  async function rpc(kind, data = {}) {
    const r = await chrome.runtime.sendMessage({ kind, data, requestId });
    if (!r || r.error) fail(r?.error || "bridge_lost");
    return r.result;
  }
  const strictModel = (id) =>
    vis("[data-test-id=model-name],button").find((e) =>
      (" " + text(e) + " ").includes(" " + id + " "),
    );
  const keyless = () =>
    !!btn(/^(No API key selected|未选择 API 密钥|未选择 API 密钥。)$/i);
  const guard = (job) => {
    if (location.origin !== "https://aistudio.google.com") fail("wrong_site");
    if (!keyless()) fail("billing_unknown");
    if (!strictModel(job.model)) fail("model_mismatch");
  };
  function field(key, r = document) {
    return vis(
      "textarea,input:not([type=hidden]),[contenteditable=true]",
      r,
    ).find((e) => matches(e, key));
  }
  function setField(e, v) {
    if (disabled(e) || e.readOnly) fail("input_disabled");
    const s = String(v);
    if (e.isContentEditable) {
      e.innerText = s;
    } else {
      const proto =
        e.tagName === "TEXTAREA"
          ? HTMLTextAreaElement.prototype
          : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(proto, "value").set.call(e, s);
    }
    e.dispatchEvent(
      new InputEvent("input", {
        data: s,
        inputType: "insertText",
        bubbles: true,
        composed: true,
      }),
    );
    e.dispatchEvent(new Event("change", { bubbles: true }));
    e.dispatchEvent(new FocusEvent("blur"));
    e.dispatchEvent(new FocusEvent("focusout", { bubbles: true }));
    if (clean(e.isContentEditable ? e.innerText : e.value) !== clean(s))
      fail("input_readback_failed");
  }
  const selectList = () =>
    vis("mat-select,select,[role=combobox]").filter(
      (x) => !x.closest("mat-select") || x.matches("mat-select"),
    );
  function combo(name) {
    return selectList().find(
      (c) => matches(c, name) || label(c).toLowerCase() === name.toLowerCase(),
    );
  }
  const opts = () => vis("mat-option,[role=option]");
  async function choose(name, val) {
    const c = combo(name);
    if (!c) fail("setting_missing:" + name);
    if (text(c) === val) return;
    click(c, "setting_disabled:" + name);
    const opt = await until(
      () => opts().find((x) => text(x).toLowerCase() === val.toLowerCase()),
      "unsupported_value:" + name,
      4500,
    );
    click(opt);
    await until(
      () => text(combo(name)).toLowerCase() === val.toLowerCase(),
      "readback_failed:" + name,
    );
  }
  function setToggle(name, on) {
    const matches = vis(
      "button,[role=switch],input[type=checkbox],mat-slide-toggle",
    ).filter(
      (c) =>
        label(c) === name &&
        (c.hasAttribute("aria-checked") ||
          c.hasAttribute("aria-pressed") ||
          c.type === "checkbox"),
    );
    const b = matches.at(-1);
    if (!b) fail("toggle_missing:" + name);
    const state = () =>
      b.checked === true ||
      b.getAttribute("aria-checked") === "true" ||
      b.getAttribute("aria-pressed") === "true";
    if (state() !== on) click(b, "toggle_disabled:" + name);
    return state;
  }
  const pickRadio = (v) =>
    vis("mat-radio-button,label,[role=radio],input[type=radio]").find(
      (c) => label(c) === v || label(c).endsWith(" " + v) || c.value === v,
    );
  function dialog() {
    return one("mat-dialog-container,[role=dialog],.cdk-overlay-pane");
  }
  async function controls(detailed) {
    const result = [];
    for (const c of selectList()) {
      const info = { name: label(c), value: text(c), disabled: !!disabled(c) };
      if (detailed && !info.disabled && c.tagName === "MAT-SELECT") {
        click(c);
        await until(() => opts().length, "option_list_missing", 3000);
        info.options = opts().map((e) => ({
          name: text(e),
          disabled: !!disabled(e),
        }));
        const old = opts().find(
          (e) =>
            e.getAttribute("aria-selected") === "true" ||
            text(e) === info.value,
        );
        if (old && !disabled(old)) click(old);
        else document.querySelector(".cdk-overlay-backdrop")?.click();
        await until(() => !opts().length, "options_not_closed", 4000);
      }
      result.push(info);
    }
    for (const c of vis(
      "input[type=range],input[role=spinbutton],[role=switch],button[aria-pressed],mat-radio-button",
    )) {
      result.push({
        name: label(c),
        type: c.getAttribute("role") || c.type || c.tagName,
        value:
          c.value ??
          c.getAttribute("aria-checked") ??
          c.getAttribute("aria-pressed"),
        disabled: !!disabled(c),
        min: c.min || undefined,
        max: c.max || undefined,
      });
    }
    return result;
  }
  async function catalog() {
    const pick = await until(
      () =>
        one("[data-test-id=model-name]")?.closest("button") ||
        strictModel("gemini-4-hydrogen"),
      "picker_missing",
      25000,
    );
    click(pick);
    const menu = await until(() => btn(/^All$|^全部$/), "catalog_missing");
    click(menu);
    await delay(700);
    const list = await until(() => {
      const cards = vis("button")
        .map((b) => {
          const s = text(b),
            m = s.match(
              /(?:^|\s)((?:gemini|gemma|lyria|deep-research|antigravity|genie|veo)-[a-z0-9.-]+)(?:\s|$)/,
            );
          return m && s.length > m[1].length + 6
            ? {
                id: m[1],
                title: s.split(m[1])[0].trim(),
                paid: /\bPaid\b|付费/.test(s.split(m[1])[0]),
                disabled: !!disabled(b),
              }
            : null;
        })
        .filter(Boolean);
      return cards.length ? cards : null;
    }, "model_list_unavailable");
    const rows = [...new Map(list.map((x) => [x.id, x])).values()];
    btn(/关闭面板|Close panel/)?.click();
    return { models: rows, submitted: false, scope: "picker" };
  }
  async function inputFile(f) {
    const chunks = [];
    for (let i = 0; i < f.parts; i++) {
      const { data } = await rpc("input", { index: f.index, part: i });
      chunks.push(Uint8Array.from(atob(data), (x) => x.charCodeAt(0)));
    }
    return new File(chunks, f.name, { type: f.mime });
  }
  async function attach(job) {
    if (!job.files?.length) return;
    for (const meta of job.files) {
      const file = await inputFile(meta);
      const candidates = () =>
        all("input[type=file]").find(
          (e) =>
            !disabled(e) &&
            (!e.accept ||
              e.accept.includes("*/*") ||
              e.accept.includes(meta.mime.split("/")[0]) ||
              e.accept.includes("." + meta.name.split(".").pop())),
        );
      let input = candidates();
      if (!input) {
        const open = btn(/^(Insert images|Add audio to the prompt|插入)/i);
        click(open, "upload_control_missing");
        await delay(350);
        input = candidates();
        if (!input) {
          // Never open a system picker. Only use a file input already on the page.
          input = await until(
            candidates,
            "file_picker_requires_foreground",
            3000,
          );
        }
      }
      const dt = new DataTransfer();
      dt.items.add(file);
      input.files = dt.files;
      input.dispatchEvent(new Event("change", { bubbles: true }));
      await until(
        () =>
          document.body.innerText.includes(file.name) ||
          vis("img").some((e) => e.alt === file.name) ||
          vis("button").filter((c) =>
            /Remove media|Remove file|移除媒体/i.test(label(c)),
          ).length >=
            meta.index + 1,
        "attachment_not_verified",
        45000,
      );
    }
  }
  const promptBox = (mode) =>
    field(
      mode === "music"
        ? /Describe the music|music prompt/i
        : mode === "tts"
          ? /Speech block text|Text to speak/i
          : /^Enter a prompt|^Start typing a prompt/i,
    ) ||
    (["music", "tts"].includes(mode)
      ? null
      : one("ms-prompt-box textarea,ms-prompt-input-wrapper textarea"));
  const runButton = (mode) =>
    one("ms-run-button button") ||
    btn(mode === "music" ? /^Generate(\s|$)/i : /^Run(\s|$)/i);
  async function configure(job) {
    const s = job.settings;
    if (job.mode === "tts" && !field("Speech block text")) {
      click(await until(() => btn(/(?:^| )Create new dialog$/i), "tts_start"));
      await until(() => field("Speech block text"), "tts_editor");
    }
    if (
      job.mode === "tts" &&
      s.temperature !== undefined &&
      !one("input[role=spinbutton]")
    ) {
      click(btn("Expand or collapse Model settings"));
      await delay(320);
    }
    if (job.mode === "tts" && s.voice) {
      click(
        btn(/^Speaker 1 - /) || btn("Open voice settings"),
        "voice_menu_missing",
      );
      await delay(400);
      const voice = vis("[role=option],button,[role=radio],mat-option").find(
        (e) =>
          label(e)
            .toLowerCase()
            .split(/[\s,-]/)[0] === s.voice.toLowerCase(),
      );
      click(voice, "voice_not_found");
      await delay(400);
      if (
        !btn(/^Speaker 1 - /)
          ?.innerText?.toLowerCase()
          .includes(s.voice.toLowerCase()) &&
        !text(document.body).toLowerCase().includes(s.voice.toLowerCase())
      )
        fail("voice_readback");
    }
    if (job.mode === "tts" && s.style) {
      click(btn("Style"));
      const input = await until(() => field("Describe the voice style"));
      setField(input, s.style);
      input.dispatchEvent(
        new KeyboardEvent("keydown", {
          key: "Enter",
          code: "Enter",
          bubbles: true,
        }),
      );
      await delay(250);
      one(".cdk-overlay-backdrop")?.click();
    }
    if (s.system) {
      click(btn(/^System instructions/), "system_not_supported");
      const box = await until(
        () =>
          one("textarea", dialog() || document) || field(/System instruction/i),
        "system_editor_missing",
      );
      if (box === promptBox(job.mode)) fail("system_editor_missing");
      setField(box, s.system);
      const done = btn(
        /^(Save|保存|Done|确定|Close|关闭)/,
        dialog() || document,
      );
      if (done) click(done);
      else one(".cdk-overlay-backdrop")?.click();
    }
    if (s.task && !combo("Video Task")) {
      const advanced = btn(/^(高级设置|Advanced settings)(?:\s|$)/i);
      if (advanced && advanced.getAttribute("aria-expanded") !== "true") {
        click(advanced);
        await until(() => combo("Video Task"), "setting_missing:Video Task", 4500);
      }
    }
    if (s.task) await choose("Video Task", s.task);
    if (s.format || s.background) {
      for (const v of [s.format, s.background].filter(Boolean)) {
        const radio = pickRadio(v);
        click(radio, "radio_missing");
        await delay(300);
        const actual = radio.control || radio.querySelector("input") || radio;
        if (!actual.checked && actual.getAttribute("aria-checked") !== "true")
          fail("radio_readback");
      }
    }
    const combos = {
      aspect: "Aspect ratio",
      resolution: job.mode === "video" ? "Video Resolution" : "Resolution",
      thinking: "Thinking Level",
      media_resolution: "Media resolution",
      language: "Detect",
    };
    for (const [k, name] of Object.entries(combos))
      if (s[k] !== undefined) await choose(name, s[k]);
    const toggleNames = {
      search: "Grounding with Google Search",
      image_search: "Image search",
      code: "Code execution",
      url_context: "Browse the url context",
      structured: "Structured outputs",
      timestamps: "Word timestamps",
      speakers: "Speaker labels",
      smart: "Smart transcription",
    };
    for (const [k, name] of Object.entries(toggleNames))
      if (k in s) {
        const state = setToggle(name, s[k]);
        await until(() => state() === s[k], "toggle_readback:" + k, 2500);
      }
    const nums = {
      duration: "Video duration in seconds",
      temperature: "Temperature",
      max_tokens: "Maximum output tokens",
      top_p: "Top P",
    };
    for (const [k, name] of Object.entries(nums)) {
      if (!(k in s)) continue;
      let box = vis("input:not([type=range])").find(
        (c) => label(c).toLowerCase() === name.toLowerCase(),
      );
      if (!box && k === "temperature" && job.mode === "tts")
        box = one("input[role=spinbutton],input[type=number]");
      if (!box) fail("numeric_setting_missing:" + name);
      setField(box, s[k]);
      await delay(200);
      const slider = vis("input[type=range]").find((c) => label(c) === name);
      if (
        Number(box.value) !== s[k] ||
        (slider && Number(slider.value) !== s[k])
      )
        fail("numeric_readback:" + k);
    }
    if (s.vocabulary) setField(field("Custom vocabulary"), s.vocabulary);
    await attach(job);
    if (job.mode !== "transcribe") {
      const box = await until(
        () => promptBox(job.mode),
        "prompt_box_missing",
        8000,
      );
      if (clean(box.value || box.innerText)) fail("prompt_not_empty");
      setField(box, job.prompt);
      await delay(400);
      if (clean(box.value || box.innerText) !== clean(job.prompt))
        fail("prompt_changed");
    }
    for (const [k, name] of Object.entries(combos))
      if (k in s && text(combo(name)).toLowerCase() !== s[k].toLowerCase())
        fail("settings_changed:" + k);
    guard(job);
    // Large reference sheets can take substantially longer than thumbnails to process.
    const run = await until(
      () => {
        const b = runButton(job.mode);
        return b && !disabled(b) ? b : null;
      },
      "run_unavailable",
      job.files?.length ? (job.dry ? 68000 : 180000) : 25000,
    );
    if (job.files?.length && job.mode === "video") {
      const media = vis("ms-prompt-media");
      if (media.length !== job.files.length) fail("attachment_count_mismatch");
      if (s.task && text(combo("Video Task")) !== s.task) fail("settings_changed:task");
      for (const [k, name] of Object.entries(combos))
        if (k in s && text(combo(name)).toLowerCase() !== s[k].toLowerCase())
          fail("settings_changed:" + k);
      if (s.duration && Number(one('input[type=range][aria-label="Video duration in seconds"]')?.value) !== s.duration) fail("settings_changed:duration");
    }
    return run;
  }
  function saved() {
    const u = location.origin + location.pathname;
    return /^https:\/\/aistudio\.google\.com\/(?:prompts|music)\/[A-Za-z0-9_-]{10,160}$/.test(
      u,
    ) && !u.endsWith("/new_chat")
      ? u
      : undefined;
  }
  function bringLastTurnIntoView() {
    // AIstudioProxyAPI config/selectors.py, operations.py virtualized turn handling.
    for (const el of all("ms-autoscroll-container,.chat-session-content")) {
      el.scrollTop = el.scrollHeight;
      el.dispatchEvent(new Event("scroll"));
    }
    const last = all("ms-chat-turn").at(-1);
    if (last && last.querySelector(".model") && !text(last)) {
      last.scrollIntoView({ behavior: "instant", block: "center" });
      window.dispatchEvent(new Event("resize"));
    }
  }
  function responseArea() {
    return vis(
      'ms-chat-turn .chat-turn-container.model,ms-chat-turn.model,[data-turn-role=model],ms-chat-turn:has([aria-label="Good response"])',
    ).at(-1);
  }
  function readText(root) {
    if (!root) return "";
    const nodes = vis(
      'ms-cmark-node.cmark-node,ms-markdown,.markdown-body,[data-test-id="response-text"],ms-text-chunk',
      root,
    ).filter(
      (x) =>
        !x.closest(
          "ms-thought-chunk,ms-thoughts,ms-thought-chunk-v2,[data-test-id*=thought]",
        ),
    );
    return nodes
      .filter((n) => !nodes.some((m) => m !== n && m.contains(n)))
      .map((n) => n.innerText.trim())
      .filter(Boolean)
      .join("\n");
  }
  async function ship(blob) {
    if (!blob || blob.size < 32 || blob.size > 768 * 1024 * 1024)
      fail("invalid_media_size");
    for (let pos = 0; pos < blob.size; pos += 524288) {
      const data = await new Promise((resolve, reject) => {
        const fr = new FileReader();
        fr.onload = () => resolve(fr.result.split(",")[1]);
        fr.onerror = () => reject(Error("read_failed"));
        fr.readAsDataURL(blob.slice(pos, pos + 524288));
      });
      await rpc("chunk", { pos, data });
    }
    return { bytes: blob.size, mime: blob.type.split(";")[0] };
  }
  function usableSource(el, kind) {
    const src = el.currentSrc || el.src;
    return (
      !!src &&
      src !== location.href &&
      (src.startsWith("data:" + kind + "/") ||
        src.startsWith("blob:https://aistudio.google.com/") ||
        (/^https:\/\//.test(src) && !!el.getAttribute("src")?.trim()))
    );
  }
  async function media(job) {
    const area = responseArea() || all("ms-chat-turn.agent-turn").at(-1);
    if (["image", "video"].includes(job.mode) && !area) return null;
    const kind = job.mode;
    if (kind === "image") {
      // Lazy images in minimized tabs may never receive a viewport callback.
      for (const img of all("img", area)) {
        if (!img.complete && img.loading === "lazy") img.loading = "eager";
      }
      const candidates = all("img", area).filter(
        (x) =>
          x.complete &&
          x.naturalWidth >= 192 &&
          (/generated image|生成的图片/i.test(x.alt) ||
            x.closest("ms-image-chunk,ms-generated-image") ||
            (x.naturalWidth >= 512 && usableSource(x, "image"))),
      );
      return candidates.at(-1);
    }
    if (kind === "video")
      return all("video", area).find((e) => usableSource(e, "video"));
    if (
      ["tts", "music"].includes(kind) &&
      btn(/^(下载|Download|Download audio)$/i)
    ) {
      const player = all("audio")
        .filter((x) => usableSource(x, "audio"))
        .at(-1);
      const src = player?.currentSrc || player?.src || "";
      if (src.startsWith("data:audio/") && src.length > 3000) return player;
      if (Number.isFinite(player?.duration) && player.duration >= 0.15)
        return player;
      if (!job.audioReadyAt) job.audioReadyAt = Date.now();
      if (Date.now() - job.audioReadyAt < 1800) return null;
      const { url } = await rpc("exportAudio");
      return { src: url };
    }
  }
  // Only inspect app diagnostics, never the prompt or generated prose.
  const notices = () => vis(
    "mat-snack-bar-container,[role=alert],ms-error,.error-message,.error-container,[data-test-id*=error]",
  ).filter(node => !node.closest("ms-prompt-box,ms-prompt-input-wrapper,ms-markdown,ms-thought-chunk,[contenteditable=true]"));
  const isRunning = () => btn(
    /^(?:Stop(?: generating| generation)?|Cancel generation|停止(?:生成)?|取消生成)(?:\s|$)/i,
  );
  async function imageBlob(src) {
    // Retry just one read of the same allowed media URL, never the generation.
    for (let attempt = 0; attempt < 2; attempt++) {
      if (attempt) await delay(900);
      const response = await fetch(src, {signal: AbortSignal.timeout(25000)}).catch(() => null);
      if (response?.ok) {
        const blob = await response.blob().catch(() => null);
        if (blob) return blob;
      } else if (response && response.status < 500) {
        if (response.status === 429) fail("quota");
        if (response.status === 401 || response.status === 403) fail("media_access_denied");
        break;
      }
    }
    fail("media_fetch_failed");
  }
  async function collect(job, prior = new Map()) {
    let savedIdle = 0, failedSince = 0;
    const image = job.mode === "image";
    let last = "",
      stable = 0,
      link;
    const end = Date.now() + 1000 * job.timeout;
    while (Date.now() < end) {
      bringLastTurnIntoView();
      if (job.mode === "image" && document.hidden) {
        const turn = responseArea() || all("ms-chat-turn.agent-turn").at(-1);
        if (turn && !turn.querySelector("img")) {
          turn.scrollIntoView({ behavior: "instant", block: "center" });
          window.dispatchEvent(new Event("resize"));
        }
      }
      const url = saved();
      if ((job.url && url && job.url !== url) ||
          (image && link && url && link !== url)) fail("wrong_conversation");
      if (url && url !== link) {
        await rpc("progress", { url });
        link = url;
      }
      const status = notices()
        .filter(node => prior.get(node) !== text(node))
        .map(text).join(" ");
      const blocked = /Input blocked:\s*Sorry|can't create videos with real people's names or likenesses|输入内容已被阻止|输入被拦截|blocked (?:for|by|due to) safety|safety (?:filter|policy) violation|因安全原因被阻止/i;
      if (blocked.test(status) ||
          (job.mode === "video" && blocked.test(document.body.innerText))) {
        fail("blocked_by_model");
      }
      if (/permission denied|权限遭拒|权限不足/i.test(status))
        fail("permission_denied");
      if (/quota|rate limit|配额|额度已/i.test(status)) fail("quota");
      const running = isRunning();
      const failed = /failed|失败|internal error|something went wrong|出错/i.test(status);
      if (!image && (failed || /safety/i.test(status))) fail("generation_failed");
      if (image) {
        // A snackbar can be unrelated to Run (e.g. autosave) or disappear
        // before the image loads. Keep polling while generation is active.
        if (/safety|安全策略|安全过滤/i.test(status)) fail("blocked_by_model");
        if (failed && !running) failedSince ||= Date.now();
        else failedSince = 0;
      }
      if (
        !image && !running &&
        vis("ms-chat-turn.agent-turn").length &&
        !text(responseArea()) &&
        !one("ms-chat-turn.agent-turn video,ms-chat-turn.agent-turn img") &&
        document.visibilityState === "hidden" &&
        Date.now() > end - job.timeout * 1000 + 24000 &&
        !btn(/^Stop/) &&
        btn(/^Run Ctrl/)
      ) {
        if (saved()) fail("foreground_required_render");
      }
      if (["chat", "agent", "decision", "transcribe"].includes(job.mode)) {
        const result =
          readText(responseArea()) ||
          (job.mode === "transcribe"
            ? vis(
                "ms-transcript,[class*=transcript-text],[data-test-id=transcript]",
              )
                .map(text)
                .join("\n")
            : "");
        if (result && !running) {
          if (last === result) stable++;
          else stable = 0;
          last = result;
          if (stable >= 2) return { text: result, url: link };
        }
      } else {
        const el = await media(job);
        if (image && !el && failedSince && Date.now() - failedSince >= 8500) {
          // Unknown status is recoverable. The worker must keep the tab even
          // when AI Studio has not assigned a persistent conversation URL.
          fail("generation_failed");
        }
        if (image && !job.resume && link && !running && !el && document.hidden) {
          savedIdle ||= Date.now();
          if (Date.now() - savedIdle > 15000) fail("foreground_required_render");
        } else savedIdle = 0;
        if (el && !running) {
          const src = el.currentSrc || el.src;
          if (
            !/^(blob:https:\/\/aistudio\.google\.com\/|data:(?:image|audio|video)\/|https:\/\/(?:[a-z0-9.-]+\.)?(?:googleusercontent\.com|aistudio\.google\.com|googleapis\.com)\/)/i.test(
              src,
            )
          )
            fail("unsupported_media_source");
          if (el.tagName === "AUDIO") el.pause();
          let blob;
          if (image) {
            blob = await imageBlob(src);
          } else {
            const res = await fetch(src);
            if (!res.ok) fail("media_fetch_failed");
            blob = await res.blob();
          }
          const type = ["tts", "music"].includes(job.mode) ? "audio" : job.mode;
          if (
            blob.type &&
            !blob.type.startsWith(type + "/") &&
            !blob.type.startsWith("application/octet-stream")
          )
            fail("unexpected_media_type");
          if (type === "audio" && blob.size < 2048) fail("placeholder_audio");
          const result = await ship(blob);
          return { ...result, url: link || saved() };
        }
      }
      // Keep the text stability interval even during streaming. Only wake
      // immediately on media changes while an image or video is pending.
      if (job.mode === "image" || job.mode === "video") await changed(700);
      else await delay(700);
    }
    fail("timeout");
  }
  async function doJob(job) {
    if (job.mode === "models") return catalog();
    if (job.resume) {
      if (job.url && job.url !== saved()) fail("wrong_conversation");
      if (job.mode === "image" && job.reloadSaved && job.url && job.url === saved()) {
        if (isRunning()) fail("still_generating");
        if (await media(job)) return collect(job);
        setTimeout(() => location.reload(), 500);
        fail("saved_view_reloading");
      }
      return collect(job);
    }
    await until(
      () =>
        strictModel(job.model) ||
        (job.mode === "build" && one("textarea,[contenteditable=true]")),
      "model_unavailable",
      30000,
    );
    if (job.inspect) await delay(250);
    if (job.inspect)
      return {
        submitted: false,
        model: job.model,
        keyless: keyless(),
        controls: await controls(true),
      };
    if (job.mode === "live") fail("foreground_required_live");
    if (job.mode === "build") fail("build_review_required");
    await until(keyless, "billing_unknown", 6000);
    if (job.mode === "image" || job.mode === "video")
      await until(() => combo("Aspect ratio"), "setting_missing:Aspect ratio", 8000);
    guard(job);
    const run = await configure(job);
    if (job.dry)
      return {
        submitted: false,
        model: job.model,
      };
    const prior = new Map();
    if (job.mode === "image") {
      for (const node of notices()) {
        const message = text(node);
        if (/quota|rate limit|配额|额度已/i.test(message)) fail("quota");
        if (/permission denied|权限遭拒|权限不足/i.test(message)) fail("permission_denied");
        if (/upload failed|failed to upload|上传失败/i.test(message)) fail("upload_failed");
        if (!/safety|blocked|拦截|阻止|安全策略/i.test(message)) prior.set(node, message);
      }
    }
    await rpc("commit");
    guard(job);
    click(run);
    if (job.mode === "image") await rpc("progress", {phase: "run_clicked", url: saved()});
    return collect(job, prior);
  }
  globalThis.__studioListener = (m, sender, send) => {
    if (!m.exec || sender.id !== chrome.runtime.id) return false;
    requestId = m.requestId;
    doJob(m.exec).then(send, (e) =>
      send({ error: e.message || "studio_error" }),
    );
    return true;
  };
  chrome.runtime.onMessage.addListener(globalThis.__studioListener);
})();
