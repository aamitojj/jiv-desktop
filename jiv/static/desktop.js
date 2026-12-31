// Jiv 1.16.0: external links leave the app window, and notifications fall back to in-app toasts.
(function () {
  function local(url) {
    try {
      const u = new URL(url, location.href);
      return u.origin === location.origin;
    } catch { return true; }
  }
  function openExternal(url) {
    const a = document.createElement("a");
    a.href = url; a.target = "_blank"; a.rel = "noopener";
    document.body.appendChild(a); a.click(); a.remove();
  }
  document.addEventListener("click", e => {
    const a = e.target.closest && e.target.closest("a[href]");
    if (!a) return;
    const href = a.href;
    if (!/^https?:/i.test(href) || local(href)) return;
    if (!window.pywebview) return;
    e.preventDefault();
    openExternal(href);
  }, true);
  const open = window.open;
  window.open = function (url, target, features) {
    if (window.pywebview && url && /^https?:/i.test(url) && !local(url)) {
      openExternal(url);
      return null;
    }
    return open.call(window, url, target, features);
  };

  function toast(title, body) {
    let host = document.getElementById("jivToasts");
    if (!host) {
      host = document.createElement("div");
      host.id = "jivToasts";
      host.style.cssText = "position:fixed;right:16px;bottom:16px;z-index:100000;display:flex;flex-direction:column;gap:8px";
      document.body.appendChild(host);
    }
    const el = document.createElement("div");
    el.className = "toast";
    el.setAttribute("role", "status");
    el.textContent = body ? `${title}: ${body}` : title;
    host.appendChild(el);
    setTimeout(() => el.remove(), 6000);
  }

  if ("Notification" in window) {
    const Native = window.Notification;
    function Wrapped(title, opts) {
      try {
        if (Native.permission === "granted") return new Native(title, opts);
      } catch (e) { }
      toast(title, opts && opts.body);
      return { close() {}, onclick: null };
    }
    Wrapped.requestPermission = function () {
      try { return Native.requestPermission.apply(Native, arguments); }
      catch (e) { return Promise.resolve("denied"); }
    };
    Object.defineProperty(Wrapped, "permission", { get() { try { return Native.permission; } catch { return "denied"; } } });
    try { window.Notification = Wrapped; } catch (e) { }
  }

  // 1.18.1: if Jiv fell back to the browser, say why and offer to retry the app window.
  async function desktopApi(path, opts) {
    const token = (document.querySelector('meta[name="jiv-token"]') || {}).content || "";
    const r = await fetch(path, Object.assign({ headers: { "Content-Type": "application/json", "X-Jiv-Token": token } }, opts || {}));
    let body = {};
    try { body = await r.json(); } catch (e) { }
    if (!r.ok) throw new Error(body.detail || body.error || r.statusText);
    return body;
  }
  function showFallbackBanner(st) {
    if (document.getElementById("jivWindowBanner")) return;
    const bar = document.createElement("div");
    bar.id = "jivWindowBanner";
    bar.setAttribute("role", "alert");
    bar.style.cssText = "position:fixed;left:50%;transform:translateX(-50%);top:10px;z-index:100001;max-width:min(920px,94vw);display:flex;gap:10px;align-items:center;flex-wrap:wrap;padding:10px 14px;border-radius:10px;background:#0b1a2b;color:#e8f7ff;border:1px solid #00d8ff;box-shadow:0 6px 24px rgba(0,0,0,.45);font:13px/1.4 system-ui,sans-serif";
    const text = document.createElement("div");
    text.style.cssText = "flex:1 1 320px";
    const reason = st.reason || "the app window could not be started";
    text.textContent = "Jiv opened in the browser because " + reason + ".";
    if (st.log) text.title = "Details: " + st.log;
    bar.appendChild(text);
    const mk = (label, fn) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = label;
      b.style.cssText = "cursor:pointer;border:1px solid #00d8ff;background:#00d8ff;color:#031018;border-radius:8px;padding:6px 10px;font-weight:600";
      b.addEventListener("click", fn);
      bar.appendChild(b);
      return b;
    };
    const note = document.createElement("div");
    note.style.cssText = "flex-basis:100%;opacity:.85";
    if (st.webview2_missing) {
      mk("Install WebView2", async (e) => {
        const b = e.currentTarget; b.disabled = true; note.textContent = "Downloading and installing WebView2...";
        try {
          const r = await desktopApi("/api/desktop/install-webview2", { method: "POST", body: "{}" });
          note.textContent = r.message || "";
        } catch (err) { note.textContent = err.message; b.disabled = false; }
      });
    }
    mk("Retry in app window", async (e) => {
      const b = e.currentTarget; b.disabled = true; note.textContent = "Restarting Jiv in the app window...";
      try {
        const r = await desktopApi("/api/desktop/retry-window", { method: "POST", body: "{}" });
        note.textContent = r.message || "";
      } catch (err) { note.textContent = err.message; b.disabled = false; }
    });
    const close = document.createElement("button");
    close.type = "button";
    close.textContent = "Dismiss";
    close.style.cssText = "cursor:pointer;border:1px solid #4a6a80;background:transparent;color:#e8f7ff;border-radius:8px;padding:6px 10px";
    close.addEventListener("click", () => bar.remove());
    bar.appendChild(close);
    bar.appendChild(note);
    document.body.appendChild(bar);
  }
  async function checkFallback() {
    if (window.pywebview) return;
    try {
      const st = await desktopApi("/api/desktop/status");
      if (st && st.fallback) showFallbackBanner(st);
    } catch (e) { }
  }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", checkFallback);
  else checkFallback();
})();
