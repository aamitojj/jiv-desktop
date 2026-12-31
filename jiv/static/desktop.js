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
})();
