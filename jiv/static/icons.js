// Jiv 1.8.0 icon set – one angular line-icon family (24x24, mitred joins, square caps), drawn for Jiv.
// Local and inline: an SVG sprite is injected once; icon(name) / <svg class="ic"><use href="#i-name"/></svg> reference it.
// Old emoji/glyph icons that other scripts still print are swapped for these automatically (see GLYPHS below).
const JIV_ICONS = {
  x: '<path d="M5 5l14 14M19 5L5 19"/>',
  check: '<path d="M4 12.5l5 5L20 6.5"/>',
  checkbox: '<path d="M4 4h16v16H4z"/><path d="M8 12.5l3 3 5-6"/>',
  ban: '<path d="M8 3h8l5 5v8l-5 5H8l-5-5V8z"/><path d="M6 6l12 12"/>',
  warn: '<path d="M12 3l10 17H2z"/><path d="M12 9.5v5M12 17v2"/>',
  bolt: '<path d="M13 2L5 13h6l-1 9 8-12h-6z"/>',
  edit: '<path d="M4 20l1-5L16 4l4 4L9 19z"/><path d="M14 6l4 4"/>',
  trash: '<path d="M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14M10 11v6M14 11v6"/>',
  search: '<path d="M9 4h5l4 4v5l-4 4H9l-4-4V8z"/><path d="M16 16l5 5"/>',
  lock: '<path d="M5 11h14v10H5z"/><path d="M8 11V7l3-4h2l3 4v4M12 15v3"/>',
  unlock: '<path d="M5 11h14v10H5z"/><path d="M8 11V7l3-4h2l3 4M12 15v3"/>',
  shield: '<path d="M12 2l8 3v7l-8 10-8-10V5z"/><path d="M9 12l2 2 4-4"/>',
  bell: '<path d="M6 17v-7l3-5h6l3 5v7l2 2H4z"/><path d="M10 21h4"/>',
  tool: '<path d="M14 3l7 7-3 1-8 8-5-5 8-8z"/><path d="M6 20l-3 1 1-3"/>',
  wand: '<path d="M4 20L16 8"/><path d="M17 3v5M14.5 5.5h5M20 12v4M18 14h4"/>',
  chip: '<path d="M7 7h10v10H7z"/><path d="M10 10h4v4h-4zM9 3v4M15 3v4M9 17v4M15 17v4M3 9h4M3 15h4M17 9h4M17 15h4"/>',
  box: '<path d="M12 3l8 4v10l-8 4-8-4V7z"/><path d="M4 7l8 4 8-4M12 11v10"/>',
  clip: '<path d="M19 10l-8.5 8.5L6 14l8.5-8.5L17 8l-8 8"/>',
  file: '<path d="M6 3h8l4 4v14H6z"/><path d="M14 3v4h4M9 12h6M9 16h6"/>',
  image: '<path d="M3 5h18v14H3z"/><path d="M3 16l5-5 4 4 3-3 6 5M15 8h2v2h-2z"/>',
  folder: '<path d="M3 6h7l2 3h9v11H3z"/>',
  folderopen: '<path d="M3 20V6h7l2 3h8v3"/><path d="M3 20l3-8h16l-3 8z"/>',
  cube: '<path d="M3 3h8v8H3zM13 3h8v8h-8zM3 13h8v8H3z"/><path d="M17 13l4 4-4 4-4-4z"/>',
  clock: '<path d="M9 3h6l6 6v6l-6 6H9l-6-6V9z"/><path d="M12 7v5l3 3"/>',
  hourglass: '<path d="M6 3h12v4l-4 5 4 5v4H6v-4l4-5-4-5z"/>',
  pause: '<path d="M7 5h3v14H7zM14 5h3v14h-3z"/>',
  play: '<path d="M7 4l13 8-13 8z"/>',
  stop: '<path d="M6 6h12v12H6z"/>',
  star: '<path d="M12 2l3 7 7 .5-5.5 4.5 2 7.5-6.5-4.5L5.5 21.5l2-7.5L2 9.5 9 9z"/>',
  spark: '<path d="M12 2l2.5 7.5L22 12l-7.5 2.5L12 22l-2.5-7.5L2 12l7.5-2.5z"/>',
  save: '<path d="M4 4h13l3 3v13H4z"/><path d="M8 4v6h8V4M8 20v-6h8v6"/>',
  clipboard: '<path d="M6 5h12v16H6z"/><path d="M9 3h6v4H9zM9 12h6M9 16h6"/>',
  refresh: '<path d="M20 4v6h-6M4 20v-6h6"/><path d="M5.5 9L9 5h6l4 4M18.5 15L15 19H9l-4-4"/>',
  flask: '<path d="M9 3h6M10 3v6l-6 11h16L14 9V3M7 15h10"/>',
  bulb: '<path d="M9 18h6M10 21h4"/><path d="M12 3l5 3 1 5-3 4v3H9v-3l-3-4 1-5z"/>',
  chat: '<path d="M3 4h18v13H10l-5 4v-4H3z"/><path d="M8 9h8M8 12h5"/>',
  undo: '<path d="M9 6L4 11l5 5"/><path d="M4 11h10l6 4v3"/>',
  up: '<path d="M12 20V5M5 12l7-7 7 7"/>',
  down: '<path d="M12 4v15M5 12l7 7 7-7"/>',
  right: '<path d="M4 12h16M13 5l7 7-7 7"/>',
  left: '<path d="M20 12H4M11 5l-7 7 7 7"/>',
  ext: '<path d="M14 4h6v6M20 4L10 14M18 14v6H4V6h6"/>',
  bot: '<path d="M5 8h14v11H5z"/><path d="M12 3v5M8 12h2v2H8zM14 12h2v2h-2zM9 17h6M2 12v3M22 12v3"/>',
  user: '<path d="M9 4h6v6H9z"/><path d="M4 21v-5l4-3h8l4 3v5z"/>',
  thumbup: '<path d="M3 11h4v10H3zM7 21V11l4-8 3 1v6h7l-2 11z"/>',
  thumbdown: '<g transform="rotate(180 12 12)"><path d="M3 11h4v10H3zM7 21V11l4-8 3 1v6h7l-2 11z"/></g>',
  broom: '<path d="M16 3l5 5-9 9-5-5z"/><path d="M7 12l-4 9 9-4"/>',
  gear: '<path d="M12 2l8 5v10l-8 5-8-5V7z"/><path d="M12 8.5l3.5 3.5-3.5 3.5L8.5 12z"/>',
  terminal: '<path d="M3 4h18v16H3z"/><path d="M7 9l3 3-3 3M12 15h5"/>',
  chart: '<path d="M3 3v18h18"/><path d="M7 15l4-4 3 3 6-7M16 7h4v4"/>',
  laptop: '<path d="M4 5h16v11H4zM2 19h20"/>',
  windows: '<path d="M3 3h8v8H3zM13 3h8v8h-8zM3 13h8v8H3zM13 13h8v8h-8z"/>',
  gpu: '<path d="M2 7h18v10H2z"/><path d="M20 9h2v6h-2zM6 10h5v4H6zM14 10h3v4h-3z"/>',
  ruler: '<path d="M3 15L15 3l6 6L9 21z"/><path d="M7 11l3 3M10 8l2 2M13 5l2 2"/>',
  code: '<path d="M8 6l-5 6 5 6M16 6l5 6-5 6M14 4l-4 16"/>',
  plus: '<path d="M12 4v16M4 12h16"/>',
  contrast: '<path d="M9 3h6l6 6v6l-6 6H9l-6-6V9z"/><path fill="currentColor" stroke="none" d="M12 3h3l6 6v6l-6 6h-3z"/>',
  target: '<path d="M9 9h6v6H9z"/><path d="M12 2v6M12 16v6M2 12h6M16 12h6"/>',
  jmark: '<path d="M8 4h12v4h-5v8l-3 4H7l-3-4v-4h4v2l1 1h2l1-1V8H8z"/>',
  mic: '<path d="M9 3h6v10H9z"/><path d="M6 11v2l3 3h6l3-3v-2M12 16v5M8 21h8"/>',
  micoff: '<path d="M9 3h6v9l-6-6z"/><path d="M6 11v2l3 3h5M12 16v5M8 21h8M4 4l16 16"/>',
  speaker: '<path d="M3 9h4l5-5v16l-5-5H3z"/><path d="M16 9l2 3-2 3M19 6l3 6-3 6"/>',
  speakeroff: '<path d="M3 9h4l5-5v16l-5-5H3z"/><path d="M16 9l6 6M22 9l-6 6"/>',
  wake: '<path d="M3 12h3M18 12h3M8 7v10M12 4v16M16 7v10"/>',
};
const JIV_ICON_ALIASES = { x: ["✕", "✗", "❌", "✖"], check: ["✓", "✔"], checkbox: ["✅", "☑"], ban: ["⛔", "🚫"], warn: ["⚠"], bolt: ["⚡"],
  edit: ["✎", "✏", "📝"], trash: ["🗑"], search: ["🔍", "🔎"], lock: ["🔐", "🔒"], unlock: ["🔓"], shield: ["🔏"], bell: ["🔔"],
  tool: ["🔧", "🛠"], wand: ["🧙"], chip: ["🧠"], box: ["📦", "🍺"], clip: ["📎"], file: ["📄", "📕", "📗", "📘", "📙", "📃"], image: ["🖼"],
  folder: ["📁"], folderopen: ["📂"], cube: ["🧱"], clock: ["⏱", "⏰"], hourglass: ["⏳"], pause: ["⏸"], play: ["▶"], stop: ["■"],
  star: ["★"], spark: ["✦", "✨", "🎉"], save: ["💾"], clipboard: ["📋"], refresh: ["↻", "🔄", "🔁"], flask: ["🧪"], bulb: ["💡"],
  chat: ["💭"], undo: ["↪", "↩"], up: ["⬆"], down: ["⬇", "⤓"], right: ["→"], left: ["←"], ext: ["↗"], bot: ["🤖"], user: ["🧑"],
  thumbup: ["👍"], thumbdown: ["👎"], broom: ["🧹"], gear: ["⚙"], terminal: ["📜", "🐧"], chart: ["📈"], laptop: ["💻", "🍎"],
  windows: ["🪟"], gpu: ["🎮"], ruler: ["📐"], code: ["{ }"], plus: ["＋"], contrast: ["◐"], mic: ["🎤", "🎙"], speaker: ["🔊", "🔈"], speakeroff: ["🔇"] };
const GLYPHS = {};
for (const [n, gs] of Object.entries(JIV_ICON_ALIASES)) for (const g of gs) GLYPHS[g] = n;

(function () {
  const sprite = `<svg xmlns="http://www.w3.org/2000/svg" id="jivSprite" width="0" height="0" style="position:absolute" aria-hidden="true">` +
    Object.entries(JIV_ICONS).map(([n, p]) => `<symbol id="i-${n}" viewBox="0 0 24 24">${p}</symbol>`).join("") + `</svg>`;
  document.body.insertAdjacentHTML("afterbegin", sprite);
})();

function icon(name, cls) { return `<svg class="jic ${cls || ""}" aria-hidden="true" focusable="false"><use href="#i-${name}"/></svg>`; }

// swap leftover glyph icons in rendered UI text (not in chat messages, memories or anything the user typed)
(function () {
  const keys = Object.keys(GLYPHS).filter(k => k !== "{ }").sort((a, b) => b.length - a.length);
  const RE = new RegExp("(" + keys.map(k => k.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")).join("|") + ")[\\uFE0F\\u200D]?", "g");
  const STRIP = new RegExp("[\\u{1F300}-\\u{1FAFF}\\u2600-\\u27BF\\u2B00-\\u2BFF\\uFE0F]\\s?", "gu");
  const SKIP = "script,style,textarea,input,select,code,pre,svg,.md,.msg.user .body,.lbl,.mem-table td.mt,[data-noicons]";
  function walk(root) {
    if (!root || root.nodeType === 8) return;
    if (root.nodeType === 3) return fix(root);
    if (root.nodeType !== 1 || root.closest?.(SKIP)) return;
    if (root.tagName === "OPTION") { root.textContent = root.textContent.replace(STRIP, ""); return; }
    for (const a of ["title", "placeholder", "aria-label"]) if (root.hasAttribute?.(a)) { const v = root.getAttribute(a); const s = v.replace(RE, "").replace(STRIP, ""); if (s !== v) root.setAttribute(a, s.trim()); }
    const w = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, { acceptNode: n => n.parentElement && !n.parentElement.closest(SKIP) ? NodeFilter.FILTER_ACCEPT : NodeFilter.FILTER_REJECT });
    const nodes = []; while (w.nextNode()) nodes.push(w.currentNode);
    nodes.forEach(fix);
    root.querySelectorAll?.("option").forEach(o => { const t = o.textContent.replace(STRIP, ""); if (t !== o.textContent) o.textContent = t; });
    root.querySelectorAll?.("[title],[placeholder],[aria-label]").forEach(e => { if (!e.closest(SKIP)) for (const a of ["title", "placeholder", "aria-label"]) { const v = e.getAttribute(a); if (v) { const s = v.replace(RE, "").replace(STRIP, ""); if (s !== v) e.setAttribute(a, s.trim()); } } });
  }
  function fix(t) {
    const s = t.nodeValue; RE.lastIndex = 0;
    if (!s || !RE.test(s)) return;
    RE.lastIndex = 0;
    const frag = document.createDocumentFragment(); let last = 0, m;
    while ((m = RE.exec(s))) {
      if (m.index > last) frag.append(s.slice(last, m.index));
      const sp = document.createElement("span"); sp.innerHTML = icon(GLYPHS[m[1]]); frag.append(sp.firstChild);
      last = m.index + m[0].length;
    }
    if (last < s.length) frag.append(s.slice(last));
    t.replaceWith(frag);
  }
  let queued = false;
  const pending = new Set();
  const mo = new MutationObserver(muts => {
    for (const m of muts) { m.addedNodes.forEach(n => pending.add(n)); if (m.type === "characterData") pending.add(m.target); }
    if (queued) return; queued = true;
    requestAnimationFrame(() => { queued = false; const todo = [...pending]; pending.clear(); mo.disconnect(); todo.forEach(n => { if (n.isConnected) walk(n); }); observe(); });
  });
  function observe() { mo.observe(document.body, { childList: true, subtree: true, characterData: true }); }
  window.jivIcons = { walk, scan: () => walk(document.body) };
  document.addEventListener("DOMContentLoaded", () => { walk(document.body); observe(); });
  if (document.readyState !== "loading") { walk(document.body); observe(); }
})();

// Jiv 1.16.0: optional 3D icon images. Line SVGs stay in the sprite and are the fallback.
(function () {
  let style = "3d";
  let glowSequence = 0;
  let iconTheme = document.documentElement.dataset.theme || "ivory";
  const known = new Set(Object.keys(JIV_ICONS));
  function baseDir() { return iconTheme === "jarvis" ? "/static/icons3d-cyan" : iconTheme === "ivory" ? "/static/icons3d-ivory" : "/static/icons3d"; }
  function srcFor(name, px) {
    const size = px <= 28 ? 24 : px <= 56 ? 48 : px <= 84 ? 72 : 96;
    return `${baseDir()}/${name}-${size}.webp`;
  }
  // Keep original layout dimensions while aligning glow layers to the larger 3D artwork.
  const glowPending = new Set();
  let glowFrame = 0;
  function flushGlowLayout() {
    glowFrame = 0;
    const writes = [];
    for (const wrap of glowPending) {
      if (!wrap.isConnected) continue;
      const img = wrap.querySelector(":scope > img.jic3d");
      if (!img) continue;
      const w = img.offsetWidth, h = img.offsetHeight;
      if (!w || !h) continue;
      writes.push([wrap, img.offsetLeft - wrap.clientLeft, img.offsetTop - wrap.clientTop, w, h]);
    }
    glowPending.clear();
    for (const [wrap, x, y, w, h] of writes) {
      wrap.style.setProperty("--art-x", x + "px");
      wrap.style.setProperty("--art-y", y + "px");
      wrap.style.setProperty("--art-w", w + "px");
      wrap.style.setProperty("--art-h", h + "px");
      wrap.style.setProperty("--glow-x", (x - w * .5) + "px");
      wrap.style.setProperty("--glow-y", (y - h * .5) + "px");
      wrap.style.setProperty("--glow-w", (w * 2) + "px");
      wrap.style.setProperty("--glow-h", (h * 2) + "px");
    }
  }
  function queueGlowLayout(wrap) {
    glowPending.add(wrap);
    if (!glowFrame) glowFrame = requestAnimationFrame(flushGlowLayout);
  }
  const glowObserver = typeof ResizeObserver !== "undefined"
    ? new ResizeObserver(entries => {
        for (const e of entries) {
          if (e.target.parentElement && e.target.parentElement.classList.contains("jic-3d"))
            queueGlowLayout(e.target.parentElement);
          else if (glowObserver) glowObserver.unobserve(e.target);
        }
      })
    : null;

  // 1.20.3: choose artwork by CSS size, not screen density. A small icon on a
  // high-DPI display must keep the same plate-free glyph as on a standard display.
  function setIconSources(img, dir, name, px) {
    if (img.dataset.iconSize === undefined) img.dataset.iconSize = String(px);
    px = Number(img.dataset.iconSize) || px;
    img.src = srcFor(name, px);
    img.srcset = px <= 28
      ? dir + "/" + name + "-24.webp 24w, " + dir + "/" + name + "-72-glyph.webp 72w"
      : dir + "/" + name + "-48.webp 48w, " + dir + "/" + name + "-72.webp 72w, " + dir + "/" + name + "-96.webp 96w";
  }
  function upgrade(svg) {
    if (!svg || svg.dataset.jiv3d === "1" || style !== "3d") return;
    const use = svg.querySelector("use");
    const href = use && (use.getAttribute("href") || use.getAttribute("xlink:href") || "");
    const name = href.startsWith("#i-") ? href.slice(3) : "";
    if (!known.has(name)) return;
    const wrap = document.createElement("span");
    const baseCls = (svg.getAttribute("class") || "jic").trim();
    wrap.className = baseCls + " jic-3d";
    wrap.setAttribute("aria-hidden", "true");
    wrap.dataset.iconName = name;
    wrap.dataset.jiv3d = "1";
    const img = document.createElement("img");
    img.className = "jic3d";
    img.alt = "";
    img.setAttribute("aria-hidden", "true");
    img.draggable = false;
    img.dataset.icon = name;
    img.dataset.jiv3d = "1";
    const px = Math.round(svg.getBoundingClientRect().width) || 20;
    const dir = baseDir(); setIconSources(img, dir, name, px);
    img.sizes = Math.max(16, px) + "px";
    img.onerror = () => { wrap.replaceWith(svg); svg.dataset.jiv3d = ""; };
    const glow = document.createElement("span");
    glow.className = "jic-glow";
    glow.setAttribute("aria-hidden", "true");
    const mask = "/static/icons3d-glow/" + name + (px <= 28 ? "-small.webp" : ".webp");
    glow.style.setProperty("--icon-mask", 'url("' + mask + '")');
    let phase = glowSequence++;
    for (let k = 0; k < name.length; k++) phase += name.charCodeAt(k);
    const duration = 3.1 + (phase % 9) * 0.23;
    glow.style.setProperty("--glow-duration", duration.toFixed(2) + "s");
    glow.style.setProperty("--glow-delay", (-((phase * 0.731) % duration)).toFixed(2) + "s");
    for (const cls of ["jic-glow-base", "jic-glow-flare", "jic-glow-flash"]) {
      const layer = document.createElement("span");
      layer.className = cls;
      glow.appendChild(layer);
    }
    const ring = document.createElement("span");
    ring.className = "jic-glow-ring";
    ring.setAttribute("aria-hidden", "true");
    wrap.appendChild(glow);
    wrap.appendChild(img);
    wrap.appendChild(ring);
    svg.replaceWith(wrap);
    if (glowObserver) glowObserver.observe(img);
    queueGlowLayout(wrap);
  }
  function restore(node) {
    const wrap = node.classList && node.classList.contains("jic-3d") ? node : node.closest && node.closest(".jic-3d");
    const target = wrap || node;
    const name = target.dataset.iconName || node.dataset.icon;
    if (!known.has(name)) return;
    const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
    svg.setAttribute("class", (target.getAttribute("class") || "jic").replace(/\bjic-3d\b|\bjic3d\b/g, "").trim() || "jic");
    svg.setAttribute("aria-hidden", "true");
    svg.setAttribute("focusable", "false");
    const use = document.createElementNS("http://www.w3.org/2000/svg", "use");
    use.setAttribute("href", "#i-" + name);
    svg.appendChild(use);
    const oldImage = target.querySelector(":scope > img.jic3d");
    if (glowObserver && oldImage) glowObserver.unobserve(oldImage);
    target.replaceWith(svg);
  }
  function apply(root) {
    const scope = root && root.querySelectorAll ? root : document;
    if (style === "3d") {
      if (scope.matches && scope.matches("svg.jic")) upgrade(scope);
      scope.querySelectorAll("svg.jic").forEach(upgrade);
    } else {
      if (scope.matches && scope.matches("img.jic3d")) restore(scope);
      scope.querySelectorAll("span.jic-3d, img.jic3d").forEach(restore);
    }
    document.querySelectorAll(".brand img, .boot-j").forEach(img => {
      img.src = style === "3d" ? (iconTheme === "jarvis" ? "/static/icon-cyan.png" : iconTheme === "ivory" ? "/static/icon-ivory.png" : "/static/icon.png") : "/static/icon.svg";
    });
  }
  function setStyle(next) {
    style = next === "line" ? "line" : "3d";
    document.documentElement.dataset.icons = style;
    apply(document);
  }
  function setTheme(next) {
    iconTheme = next || "ivory";
    const dir = baseDir();
    document.querySelectorAll("img.jic3d").forEach(img => {
      const name = img.dataset.icon;
      if (!name) return;
      const px = Math.round(img.getBoundingClientRect().width) || 20;
      setIconSources(img, dir, name, px);
    });
    document.querySelectorAll(".brand img, .boot-j").forEach(img => {
      img.src = style === "3d" ? (iconTheme === "jarvis" ? "/static/icon-cyan.png" : iconTheme === "ivory" ? "/static/icon-ivory.png" : "/static/icon.png") : "/static/icon.svg";
    });
  }
  const prev = window.jivIcons || {};
  const prevWalk = prev.walk;
  window.jivIcons = Object.assign(prev, {
    setStyle,
    setTheme,
    style: () => style,
    apply,
    walk(root) { if (prevWalk) prevWalk(root); apply(root || document); }
  });
  // Delegated clicks include keyboard activation of native buttons.
  const glowTimers = new WeakMap();
  document.addEventListener("click", e => {
    if (document.documentElement.dataset.reduceEffects === "1" ||
        (window.matchMedia && window.matchMedia("(prefers-reduced-motion: reduce)").matches)) return;
    const t = e.target;
    if (!t || !t.closest) return;
    let icon = t.closest(".jic-3d");
    if (!icon) {
      const host = t.closest("button, a, .item, .tab, .chip-att");
      icon = host && host.querySelector(".jic-3d");
    }
    if (!icon) return;
    icon.classList.remove("jic-flash");
    void icon.offsetWidth;
    icon.classList.add("jic-flash");
    clearTimeout(glowTimers.get(icon));
    const target = icon;
    glowTimers.set(target, setTimeout(() => target.classList.remove("jic-flash"), 550));
  }, true);
  document.addEventListener("visibilitychange", () => {
    document.documentElement.dataset.glowPaused = document.hidden ? "1" : "0";
  });

  document.documentElement.dataset.icons = style;
  const mo = new MutationObserver(muts => {
    for (const m of muts) m.addedNodes.forEach(n => { if (n.nodeType === 1) apply(n); });
  });
  function start() { apply(document); mo.observe(document.body, { childList: true, subtree: true }); }
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
