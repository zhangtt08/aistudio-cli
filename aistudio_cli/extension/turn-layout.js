/* Minimized Chromium sometimes defers IntersectionObserver notifications forever.
   Only measure in-viewport chat turns in the CLI tab. Keep page visibility,
   user actions and native observers for all other elements unchanged. */
(() => {
  if (
    location.origin !== "https://aistudio.google.com" ||
    !location.pathname.startsWith("/prompts/") ||
    !document.hidden
  )
    return;
  const key = Symbol.for("ai-studio-cli.layout");
  if (window[key]) return;
  const Native = window.IntersectionObserver;
  const targets = new Map();
  const now = () => performance.now();
  class Layout extends Native {
    constructor(cb, opts) {
      const waiting = new Set();
      super((entries, observer) => {
        for (const entry of entries)
          if (entry.isIntersecting) waiting.delete(entry.target);
        cb(entries, observer);
      }, opts);
      this.watchTurn = (el) => {
        if (
          el instanceof Element &&
          (el.closest("ms-chat-turn") ||
            el.matches("ms-chat-turn,.turn-content,.virtual-scroll-container"))
        ) {
          waiting.add(el);
          targets.set(this, { waiting, cb });
        }
      };
      this.forgetTurn = (el) => waiting.delete(el);
    }
    observe(el) {
      super.observe(el);
      this.watchTurn(el);
    }
    unobserve(el) {
      super.unobserve(el);
      this.forgetTurn(el);
    }
    disconnect() {
      super.disconnect();
      targets.delete(this);
    }
  }
  const stop = () => {
    clearInterval(timer);
    targets.clear();
    if (window.IntersectionObserver === Layout)
      window.IntersectionObserver = Native;
    delete window[key];
    document.removeEventListener("visibilitychange", stop);
  };
  const start = now();
  const timer = setInterval(() => {
    if (!document.hidden || now() - start > 600000) return stop();
    for (const [obs, { waiting, cb }] of targets) {
      for (const el of [...waiting]) {
        if (!el.isConnected) {
          waiting.delete(el);
          continue;
        }
        const b = el.getBoundingClientRect();
        const root =
          obs.root instanceof Element
            ? obs.root.getBoundingClientRect()
            : new DOMRectReadOnly(0, 0, innerWidth, innerHeight);
        const x = Math.max(root.left, b.left),
          y = Math.max(root.top, b.top);
        const w = Math.min(root.right, b.right) - x,
          h = Math.min(root.bottom, b.bottom) - y;
        if (w < 0 || h < 0) continue;
        const ratio = b.width * b.height ? (w * h) / (b.width * b.height) : 1;
        if (ratio < obs.thresholds[0]) continue;
        waiting.delete(el);
        cb(
          [
            Object.freeze({
              target: el,
              time: now(),
              rootBounds: root,
              boundingClientRect: b,
              intersectionRect: new DOMRectReadOnly(x, y, w, h),
              intersectionRatio: ratio,
              isIntersecting: true,
            }),
          ],
          obs,
        );
      }
      if (!waiting.size) targets.delete(obs);
    }
  }, 500);
  window[key] = stop;
  document.addEventListener("visibilitychange", stop, { once: true });
  window.IntersectionObserver = Layout;
})();
