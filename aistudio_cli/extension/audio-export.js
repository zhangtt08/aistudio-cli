/* Called only by our worker on the dedicated, minimized speech/music page.
   Copy the file offered by the visible audio Download action to a short-lived
   object URL. No browser download API and no saved account data. */
async function audioExport() {
  if (
    location.origin !== "https://aistudio.google.com" ||
    !document.hidden ||
    !/^\/(generate-speech|new_music|music)(\/|$)/.test(location.pathname)
  )
    return null;
  const buttons = [...document.querySelectorAll("button")].filter(
    (b) =>
      /^(下载|下载音频|Download|Download audio)$/i.test(
        b.getAttribute("aria-label") || b.title || "",
      ) &&
      b.getClientRects().length &&
      !b.disabled &&
      !b.closest("[inert],[aria-hidden=true]"),
  );
  if (buttons.length !== 1) return null;
  const linkProto = HTMLAnchorElement.prototype;
  const prev = Object.getOwnPropertyDescriptor(linkProto, "click");
  const orig = linkProto.click;
  let finish,
    used = false;
  const output = new Promise((resolve) => {
    finish = resolve;
  });
  async function receive(a) {
    if (used) return;
    used = true;
    try {
      if (
        !/^(blob:https:\/\/aistudio\.google\.com\/|data:audio\/)/i.test(a.href)
      )
        return finish(null);
      // Start reading the offered URL synchronously, before the app revokes it.
      const response = await fetch(a.href);
      const file = await response.blob();
      if (
        !response.ok ||
        file.size < 2048 ||
        file.size > 768 * 1024 * 1024 ||
        (file.type && !/^(audio\/|application\/octet-stream)/i.test(file.type))
      )
        return finish(null);
      const copy = URL.createObjectURL(file);
      setTimeout(() => URL.revokeObjectURL(copy), 90000);
      finish(copy);
    } catch {
      finish(null);
    }
  }
  const handle = (e) => {
    const a = e.target.closest?.("a[download]");
    if (a) {
      e.preventDefault();
      receive(a);
    }
  };
  function route() {
    if (
      this.hasAttribute("download") ||
      /^(blob:|data:audio\/)/.test(this.href)
    ) {
      receive(this);
      return;
    }
    return orig.call(this);
  }
  let timer;
  try {
    Object.defineProperty(linkProto, "click", {
      value: route,
      writable: true,
      configurable: true,
    });
    document.addEventListener("click", handle, true);
    timer = setTimeout(() => finish(null), 5500);
    buttons[0].click();
    return await output;
  } finally {
    clearTimeout(timer);
    document.removeEventListener("click", handle, true);
    if (linkProto.click === route) {
      if (prev) Object.defineProperty(linkProto, "click", prev);
      else delete linkProto.click;
    }
  }
}
