// Jiv 1.15.1 — mandatory drive choice before every model or component install.
(function () {
  const E = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const INSTALL = new Set(["/api/setup/center/install", "/api/setup/center/safety", "/api/setup/center/faceswap",
    "/api/ollama/pull", "/api/ollama/install", "/api/languages/install", "/api/setup/finder/install"]);
  let queue = Promise.resolve();

  async function call(path, body) {
    const r = await fetch(path, { method: body === undefined ? "GET" : "POST",
      headers: { "Content-Type": "application/json", "X-Jiv-Token": TOKEN },
      body: body === undefined ? undefined : JSON.stringify(body) });
    let d;
    try { d = await r.json(); } catch { throw new Error(r.statusText || "Jiv didn't answer"); }
    if (!r.ok || d.ok === false) throw new Error(d.error || d.detail || r.statusText || "Request failed");
    return d;
  }
  const gb = n => { n = Number(n || 0); return (Math.round(n * 100) / 100).toLocaleString(undefined, { maximumFractionDigits: 2 }) + " GB"; };

  // mode "select": return after choosing a drive (caller shows its existing confirmation).
  // mode "full": show drive choice, then confirmation with total size.
  async function mount(panel, endpoint, request, opts = {}) {
    const mode = opts.mode || "full";
    let data = await call("/api/drives/options", { endpoint, request });
    let drive = data.selected, folder = data.folder, remember = !!data.remembered;
    let move = false, useCurrent = false, manual = false, inspected = null, seq = 0, finished = false;
    const folders = {};
    if (data.selected) folders[data.selected] = data.folder;

    return new Promise(resolve => {
      const q = s => panel.querySelector(s);
      const finish = value => {
        if (finished) return;
        finished = true;
        if (!value) call("/api/drives/cancel", { token: data.token }).catch(() => {});
        if (opts.onClose) opts.onClose();
        resolve(value);
      };
      panel._driveCancel = () => finish(null);

      function sizeText(info) {
        return `${info.unknown_size ? "about " : ""}${gb(info.total_gb)}`;
      }

      function renderDrives() {
        const any = data.drives.some(d => !d.disabled);
        panel.innerHTML = `<div class="dv-head"><div><div class="dv-kicker">STORAGE // INSTALL TARGET</div>
          <h3 class="dv-title">${E(data.endpoint === "/api/ollama/install" || data.endpoint === "/api/languages/install" ? "Choose a drive for this installation" : "Which drive should install the AI model?")}</h3></div>
          <span class="dv-size">${E(sizeText(data.info))}</span></div>
          <p class="dv-sub">Nothing downloads until you choose a drive and confirm. Needs ${E(gb(data.required_gb))} including buffer.</p>
          ${data.memory_warning ? `<div class="dv-warn">${E(data.memory_warning)}</div>` : ""}
          ${data.drives.some(d => d.system && d.warning) ? `<div class="dv-warn" role="alert">⚠ ${E(data.drives.find(d => d.system && d.warning).warning)}</div>` : ""}
          <div class="dv-list" role="radiogroup" aria-label="Installation drive">
          ${data.drives.map((d, i) => {
            const used = d.total_gb ? Math.max(0, Math.min(100, 100 * (1 - d.free_gb / d.total_gb))) : 0;
            return `<label class="dv-drive ${d.path === drive ? "sel" : ""} ${d.disabled ? "disabled" : ""}" data-dv-card="${i}">
              <input type="radio" name="dv-${E(data.token)}" value="${i}" data-dv-radio ${d.path === drive ? "checked" : ""} ${d.disabled ? "disabled" : ""}>
              <span class="dv-letter">${E(d.path)}</span>
              <span class="dv-main"><span class="dv-line"><b>${E(d.label)}</b>
                ${d.recommended ? '<span class="dv-tag rec">Recommended</span>' : ""}
                ${d.system ? '<span class="dv-tag">System</span>' : ""}
                ${data.remembered && data.selected === d.path ? '<span class="dv-tag">Remembered</span>' : ""}
                <span class="dv-tag kind">${d.kind === "ssd" ? "SSD" : d.kind === "hdd" ? "HDD" : "SSD/HDD unknown"}</span></span>
                <span class="dv-bar"><i style="width:${used.toFixed(1)}%"></i></span>
                <span class="dv-space">${E(gb(d.free_gb))} free of ${E(gb(d.total_gb))}</span>
                ${d.disabled ? `<span class="dv-reason">${E(d.reason)}</span>` : ""}
                ${!d.disabled && d.unwritable ? `<span class="dv-reason">${E(d.unwritable)}</span>` : ""}
              </span></label>`;
          }).join("") || '<div class="dv-warn">No fixed drives were found.</div>'}
          </div>
          <label class="dv-label">Install folder
            <span class="dv-folder"><input type="text" data-dv-folder value="${E(folder)}" spellcheck="false" aria-label="Install folder">
            <button type="button" data-dv-browse>Browse…</button></span></label>
          <div data-dv-picker class="dv-picker" hidden></div>
          <div data-dv-ollama></div>
          <label class="dv-check"><input type="checkbox" data-dv-remember ${remember ? "checked" : ""}> Remember my choice <span class="dv-muted">(Jiv will still ask before every install)</span></label>
          <div class="dv-error" data-dv-error role="alert" hidden></div>
          <div class="dv-actions"><button type="button" data-dv-cancel>Cancel</button>
            <button type="button" class="dv-primary" data-dv-next ${any && drive ? "" : "disabled"}>${data.remembered ? (mode === "select" ? "Use remembered drive" : "Confirm remembered drive") : "Continue"}</button></div>`;
        bind();
        inspect();
      }

      function showError(msg) {
        const el = q("[data-dv-error]");
        if (el) { el.textContent = msg; el.hidden = !msg; }
      }

      async function inspect() {
        const box = q("[data-dv-ollama]");
        if (!box) return;
        if (!data.info.ollama || !folder) { box.innerHTML = ""; return; }
        const my = ++seq;
        try {
          const r = await call("/api/drives/inspect", { token: data.token, folder, use_current: useCurrent });
          if (my !== seq || finished || !q("[data-dv-ollama]")) return;
          inspected = r.ollama;
          renderOllama();
        } catch (e) {
          if (my === seq) showError(e.message);
        }
      }

      function renderOllama() {
        const box = q("[data-dv-ollama]"), o = inspected;
        if (!box || !o) return;
        let h = "";
        const ex = o.existing || {};
        if (o.mode === "remote") {
          h = `<div class="dv-warn">⚠ Ollama at ${E(o.url)} is on another computer. Jiv can't change where that computer stores models.</div>`;
        } else if (o.mode === "user" && o.changes) {
          h = `<div class="dv-warn"><b>Ollama is managed outside Jiv.</b> Jiv won't stop or restart it.
            <div>Current model folder${!o.verified ? " (estimated)" : ""}: <code>${E(o.current)}</code></div>
            <div>To install here, set <code>OLLAMA_MODELS</code> to <code>${E(o.dest)}</code> and restart Ollama:</div>
            <pre class="dv-pre">${E(o.instructions.join("\n"))}</pre>
            <div>Alternatively, quit Ollama completely and Jiv will start it with the chosen folder. Existing models stay in ${E(o.current)} unless you move them yourself.</div>
            <div class="dv-inline"><button type="button" data-dv-recheck>Check again</button>
            ${o.current_drive && !data.info.media ? `<button type="button" data-dv-current>Use Ollama's current folder</button>` : ""}</div>
            ${!o.verified ? `<label class="dv-check"><input type="checkbox" data-dv-manual ${manual ? "checked" : ""}> I set OLLAMA_MODELS to this folder and restarted Ollama</label>` : ""}
          </div>`;
        } else if (!o.changes) {
          h = `<div class="dv-info">Ollama models will be stored in <code>${E(o.dest)}</code>.</div>`;
        } else {
          const what = o.mode === "managed"
            ? "Jiv will restart its Ollama server with"
            : (o.mode === "stopped" ? "Jiv will start Ollama with" : "Ollama will use");
          const destInstall = data.endpoint === "/api/ollama/install" || (data.info.ids || []).includes("ollama");
          h = `<div class="dv-info">${what} <code>OLLAMA_MODELS=${E(o.dest)}</code>.
            ${data.endpoint === "/api/ollama/install" && o.platform === "win32" && data.requestMethod === "installer"
              ? "<div>The Windows Ollama installer starts Ollama itself, so Jiv will also save this location as your Windows user setting.</div>" : ""}
            ${ex.files ? `<div>Existing Ollama models (${E(String(ex.models))} model${ex.models === 1 ? "" : "s"}, ${E(gb(ex.gb))}) stay in <code>${E(o.current)}</code> unless you choose to move them.</div>` : ""}
            ${ex.files && data.endpoint !== "/api/ollama/install" && !destInstall
              ? `<label class="dv-check"><input type="checkbox" data-dv-move ${move ? "checked" : ""}> Move existing models to the new folder</label>` : ""}
            ${ex.files && destInstall ? `<div class="dv-muted">To move existing models, choose this folder again when downloading an Ollama model.</div>` : ""}
          </div>`;
        }
        if (data.info.note) h += `<div class="dv-muted">${E(data.info.note)}</div>`;
        box.innerHTML = h;
        const mv = q("[data-dv-move]");
        if (mv) mv.onchange = () => { move = mv.checked; updateNext(); };
        const rc = q("[data-dv-recheck]"); if (rc) rc.onclick = () => { showError(""); inspect(); };
        const mc = q("[data-dv-manual]"); if (mc) mc.onchange = () => { manual = mc.checked; };
        const cur = q("[data-dv-current]");
        if (cur) cur.onclick = () => {
          const d = data.drives.find(x => x.path === o.current_drive);
          if (!d || d.disabled) { showError("Ollama's current drive can't be used for this install."); return; }
          drive = d.path; folder = o.current; folders[drive] = folder; useCurrent = true; move = false; manual = false;
          renderDrives();
        };
        updateNext();
      }

      function quick() {
        return data.remembered && !move && drive === data.selected && folder === folders[data.selected] && folder === data.folder;
      }
      function updateNext() {
        const n = q("[data-dv-next]"); if (!n) return;
        const d = data.drives.find(x => x.path === drive);
        n.disabled = !d || d.disabled || !folder;
        n.textContent = quick() ? (mode === "select" ? "Use remembered drive" : "Confirm remembered drive") : "Continue";
      }

      async function openPicker(path) {
        const box = q("[data-dv-picker]");
        box.hidden = false;
        box.innerHTML = '<div class="dv-muted">Loading folders…</div>';
        try {
          const r = await call("/api/drives/browse", { drive, folder: path });
          box.innerHTML = `<div class="dv-pick-head"><button type="button" data-pick-up ${r.parent ? "" : "disabled"}>↑ Up</button>
            <code title="${E(r.path)}">${E(r.path)}</code></div>
            ${r.error ? `<div class="dv-warn">${E(r.error)}</div>` : ""}
            <div class="dv-pick-list">${r.folders.map((f, i) => `<button type="button" data-pick="${i}">📁 ${E(f.name)}</button>`).join("") || '<span class="dv-muted">No subfolders</span>'}</div>
            <div class="dv-inline"><input type="text" data-pick-new placeholder="New subfolder (optional)" aria-label="New subfolder">
            <button type="button" data-pick-cancel>Close</button><button type="button" class="dv-primary" data-pick-use>Use this folder</button></div>`;
          box.querySelector("[data-pick-up]").onclick = () => r.parent && openPicker(r.parent);
          box.querySelectorAll("[data-pick]").forEach(b => b.onclick = () => openPicker(r.folders[+b.dataset.pick].path));
          box.querySelector("[data-pick-cancel]").onclick = () => { box.hidden = true; box.innerHTML = ""; };
          box.querySelector("[data-pick-use]").onclick = () => {
            const name = box.querySelector("[data-pick-new]").value.trim();
            if (name && (name === "." || name === ".." || /[\\/:*?"<>|]/.test(name))) { showError("Enter a simple name for the new subfolder."); return; }
            folder = name ? (r.path.endsWith(r.sep) ? r.path + name : r.path + r.sep + name) : r.path;
            folders[drive] = folder; useCurrent = false; manual = false;
            q("[data-dv-folder]").value = folder;
            box.hidden = true; box.innerHTML = ""; showError(""); updateNext(); inspect();
          };
        } catch (e) { box.innerHTML = `<div class="dv-error">${E(e.message)}</div>`; }
      }

      function bind() {
        panel.querySelectorAll("[data-dv-radio]").forEach(r => r.onchange = () => {
          const d = data.drives[+r.value];
          drive = d.path;
          folder = folders[drive] || d.suggested_dir;
          useCurrent = false; manual = false; move = false;
          renderDrives();
        });
        let timer = null;
        const input = q("[data-dv-folder]");
        input.oninput = () => {
          folder = input.value.trim(); folders[drive] = folder; useCurrent = false; manual = false;
          updateNext(); clearTimeout(timer); timer = setTimeout(inspect, 300);
        };
        q("[data-dv-browse]").onclick = () => drive && openPicker(folder || drive);
        q("[data-dv-remember]").onchange = e => { remember = e.target.checked; };
        q("[data-dv-cancel]").onclick = () => finish(null);
        q("[data-dv-next]").onclick = async () => {
          const b = q("[data-dv-next]"); b.disabled = true; showError("");
          const oneClick = quick();
          try {
            const sel = await call("/api/drives/select", { token: data.token, drive, folder, remember, move,
              use_current: useCurrent, manual_confirmed: manual });
            if (finished) return;
            if (mode === "select") return finish(sel);
            if (oneClick && !sel.move) {
              const c = await confirmSelection(sel, false);
              return finish(c);
            }
            await renderConfirm(sel);
          } catch (e) { showError(e.message); b.disabled = false; }
        };
      }

      async function confirmSelection(sel, moveConfirmed) {
        let extra = {};
        if (opts.prepareFinder || endpoint === "/api/setup/finder/install") {
          if (!sel._preview) sel._preview = await call("/api/setup/finder/preview", { ids: request.ids, install_dir: sel.folder, drive_token: sel.token });
          extra = { approved: true, approval_token: sel._preview.approval_token };
        }
        const c = await call("/api/drives/confirm", { token: sel.token, confirmed: true, move_confirmed: !!moveConfirmed });
        return { ...request, ...extra, install_dir: c.install_dir, drive_token: c.drive_token };
      }

      async function renderConfirm(sel) {
        if (finished) return;
        seq++;
        if (endpoint === "/api/setup/finder/install" && !sel._preview) {
          sel._preview = await call("/api/setup/finder/preview", { ids: request.ids, install_dir: sel.folder, drive_token: sel.token });
        }
        const info = sel.info;
        panel.innerHTML = `<div class="dv-head"><div><div class="dv-kicker">CONFIRM // DOWNLOAD</div><h3 class="dv-title">Confirm download</h3></div></div>
          <ul class="dv-items">${info.items.map(i => `<li><span>${E(i.name)}</span><span>${E(gb(i.size_gb))}</span></li>`).join("")}</ul>
          <div class="dv-total">Total download: <b>${E(sizeText(info))}</b></div>
          <div class="dv-dest">Drive: <b>${E(sel.drive)}</b> · ${E(sel.label)} · ${E(gb(sel.free_gb))} free<br>
            Folder: <b>${E(sel.folder)}</b>
            ${sel.ollama_dir ? `<br>Ollama models: <b>${E(sel.ollama_dir)}</b>` : ""}</div>
          ${sel.warning ? `<div class="dv-warn">⚠ ${E(sel.warning)}</div>` : ""}
          ${(sel.notes || []).map(n => `<div class="dv-info">${E(n)}</div>`).join("")}
          ${opts.detail ? `<details class="dv-detail"><summary>Installation details</summary><pre class="dv-pre">${E(opts.detail)}</pre></details>` : ""}
          ${sel.move ? `<label class="dv-check dv-warn"><input type="checkbox" data-dv-move-confirm> <span>Move existing models: copy ${E(gb(sel.move_gb))} from <code>${E(sel.move_from)}</code> to <code>${E(sel.ollama_dir)}</code>, verify the copy, then delete the originals. Ollama stops during the move.</span></label>` : ""}
          <div class="dv-error" data-dv-error role="alert" hidden></div>
          <div class="dv-actions"><button type="button" data-dv-back>← Back</button><button type="button" data-dv-cancel>Cancel</button>
          <button type="button" class="dv-primary" data-dv-confirm ${sel.move ? "disabled" : ""}>Approve and Install</button></div>`;
        const mc = q("[data-dv-move-confirm]"), ap = q("[data-dv-confirm]");
        if (mc) mc.onchange = () => { ap.disabled = !mc.checked; };
        q("[data-dv-cancel]").onclick = () => finish(null);
        q("[data-dv-back]").onclick = () => renderDrives();
        ap.onclick = async () => {
          ap.disabled = true;
          try { finish(await confirmSelection(sel, !!(mc && mc.checked))); }
          catch (e) { showError(e.message); ap.disabled = false; }
        };
        if (!sel.move) ap.focus();
      }
      data.requestMethod = request.method;
      renderDrives();
    });
  }

  function dialog(endpoint, request, opts = {}) {
    const run = () => new Promise(async (resolve, reject) => {
      const previous = document.activeElement;
      const overlay = document.createElement("div");
      overlay.id = "dvOverlay";
      overlay.innerHTML = '<div class="dv-panel" role="dialog" aria-modal="true" aria-label="Choose installation drive"><div class="dv-sub">Checking drives…</div></div>';
      document.body.append(overlay);
      const panel = overlay.firstElementChild;
      const key = e => {
        if (e.key === "Escape") {
          e.preventDefault(); e.stopImmediatePropagation();
          if (panel._driveCancel) panel._driveCancel();
        } else if (e.key === "Tab") {
          const f = [...panel.querySelectorAll('button:not(:disabled),input:not(:disabled),select,textarea,summary,[tabindex="0"]')].filter(x => x.offsetParent !== null);
          if (!f.length) return;
          if (e.key === "Tab" && e.shiftKey && document.activeElement === f[0]) { e.preventDefault(); f[f.length - 1].focus(); }
          else if (!e.shiftKey && document.activeElement === f[f.length - 1]) { e.preventDefault(); f[0].focus(); }
        }
      };
      window.addEventListener("keydown", key, true);
      const close = () => {
        window.removeEventListener("keydown", key, true);
        overlay.remove();
        if (previous && previous.isConnected) { try { previous.focus({ preventScroll: true }); } catch {} }
      };
      try {
        const p = mount(panel, endpoint, request, { ...opts, onClose: close });
        resolve(await p);
      } catch (e) { close(); reject(e); }
    });
    const result = queue.then(run, run);
    queue = result.catch(() => {});
    return result;
  }

  async function gate(path, opts) {
    if (!INSTALL.has(path) || !opts || String(opts.method || "").toUpperCase() !== "POST") return opts;
    let body = opts.body;
    if (typeof body === "string") { try { body = JSON.parse(body); } catch { return opts; } }
    body = { ...(body || {}) };
    if (body.drive_token) return opts;
    const chosen = await dialog(path, body, { detail: opts.driveDetail || "" });
    if (!chosen) return null;
    return { ...opts, body: chosen };
  }

  async function confirmFinder(sel, preview) {
    let moveConfirmed = false;
    if (sel.move) {
      const box = document.getElementById("mfMoveConfirm");
      moveConfirmed = !!(box && box.checked);
      if (!moveConfirmed) throw new Error("Confirm moving the existing Ollama models first.");
    }
    return call("/api/drives/confirm", { token: sel.token, confirmed: true, move_confirmed: moveConfirmed });
  }

  async function pollChat(card, endpoint, r) {
    const out = card.querySelector("[data-chat-status]");
    const isO = endpoint === "/api/ollama/pull" || endpoint === "/api/ollama/install";
    const j = isO ? r : r.job;
    const id = j && (typeof j === "object" ? j.id : j);
    if (!id) { out.textContent = r.error || "Install could not start."; return; }
    const url = isO ? `/api/jobs/${id}` : endpoint.includes("/finder/") ? `/api/setup/finder/job/${id}` : `/api/setup/center/job/${id}`;
    const tick = async () => {
      try {
        const s = await call(url);
        const pct = s.percent != null ? s.percent : ((s.progress || {}).pct || 0);
        const err = s.error || (s.errors || []).map(e => e.error).join("; ");
        out.textContent = `${s.status}${s.current || s.phase ? " · " + (s.current || s.phase) : ""}${s.status === "running" ? ` · ${Math.round(pct)}%` : ""}${err ? " · " + err : ""}`;
        if (s.status === "running") setTimeout(tick, 1200);
      } catch (e) { out.textContent = e.message; }
    };
    tick();
  }

  async function chatCard(host, install) {
    const card = document.createElement("div");
    card.className = "dv-panel dv-chat";
    host.append(card);
    if (install.finder && !install.finder_id) {
      card.innerHTML = `<div class="dv-head"><h3 class="dv-title">Choose a model</h3></div>
        <div class="dv-sub">Pick a model, then choose which drive to install it on.</div>
        <div class="dv-actions"><button type="button" class="dv-primary" data-chat-open>Open Model Finder</button></div>`;
      card.querySelector("[data-chat-open]").onclick = async () => {
        if (typeof window.openSetupCenter === "function") await window.openSetupCenter();
        const p = document.getElementById("mfPanel"); if (p) p.scrollIntoView({ block: "start" });
      };
      return card;
    }
    card.innerHTML = '<div class="dv-sub">Checking drives…</div>';
    try {
      const chosen = await mount(card, install.endpoint, install.request || {}, { mode: "full" });
      if (!chosen) {
        card.innerHTML = `<div class="dv-sub">Installation cancelled. Nothing was downloaded.</div>`;
        return card;
      }
      card.innerHTML = `<div class="dv-head"><h3 class="dv-title">Installing ${E(install.name)}</h3></div>
        <div class="dv-dest">Folder: <b>${E(chosen.install_dir)}</b></div><div data-chat-status class="dv-sub" role="status">Starting…</div>`;
      try {
        const r = await call(install.endpoint, chosen);
        await pollChat(card, install.endpoint, r);
      } catch (e) { card.querySelector("[data-chat-status]").textContent = e.message; }
    } catch (e) {
      card.innerHTML = `<div class="dv-error">${E(e.message)}</div>`;
    }
    return card;
  }

  async function settings(host) {
    if (!host) return;
    try {
      const r = await call("/api/drives/memory");
      if (!host.isConnected) return;
      const m = r.remembered || {};
      host.innerHTML = `<div><b>Remembered drive:</b> ${m.drive ? E(m.folder || m.drive) : "None"}</div>
        <div class="muted small">Jiv always asks which drive to use before installing a model or component.</div>
        ${r.ollama_models_dir ? `<div class="muted small">Ollama model folder for the server Jiv starts: ${E(r.ollama_models_dir)}</div>` : ""}
        <button type="button" id="s_drive_reset" ${m.drive ? "" : "disabled"}>Reset remembered drive</button>`;
      host.querySelector("#s_drive_reset").onclick = async () => {
        await call("/api/drives/reset", {});
        if (S.state && S.state.config) S.state.config.install_drive_memory = {};
        settings(host);
      };
    } catch (e) { host.textContent = e.message; }
  }

  window.JivDrives = { dialog, gate, confirmFinder, chatCard, settings, call };
})();
