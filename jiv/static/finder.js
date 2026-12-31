// Jiv 1.15.0: Model Finder — find uncensored models and install missing ones after approval.
(function () {
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtNum = n => !n ? "—" : n >= 1e6 ? (n / 1e6).toFixed(1) + "M" : n >= 1e3 ? (n / 1e3).toFixed(1) + "K" : String(n);
  const FIT = { fits: '<span class="tag ok">Fits</span>', tight: '<span class="tag warn">Tight</span>', wont_fit: '<span class="tag bad">Won\'t fit</span>' };
  let state = { q: "", missing: false, data: null, sel: new Set(), poll: null, job: null };

  function panelHtml() {
    return `<section class="md-card mf-panel upd-hud" id="mfPanel" aria-labelledby="mfTitle">
      <h4 id="mfTitle">🔎 Model Finder — uncensored models</h4>
      <p class="muted small">Searches the Ollama library, Hugging Face (GGUF for Ollama, plus image checkpoints) and Civitai (optional, uses your saved token).
        Nothing downloads until you approve. Uncensored chat models are marked <b>uncensored</b>. NSFW image/video checkpoints appear only when Adult Studio's 18+ opt-in is on.</p>
      <div class="row mf-controls">
        <input id="mfQuery" type="search" aria-label="Search uncensored models" placeholder="Search, e.g. abliterated, dolphin, hermes" value="${esc(state.q)}">
        <button type="button" id="mfSearch">Search</button>
        <button type="button" id="mfMissing" class="ghost">Find missing</button>
        <button type="button" id="mfRefresh" class="ghost" title="Ignore the cache and search live sources again">Refresh live</button>
      </div>
      <div id="mfStatus" class="muted small" role="status" aria-live="polite">Loading…</div>
      <div id="mfResults"></div>
      <div class="md-actions" id="mfActions" hidden>
        <button type="button" id="mfAll" class="ghost">Select all that fit</button>
        <button type="button" id="mfNone" class="ghost">Clear selection</button>
        <button type="button" id="mfInstall" class="primary">Install selected…</button>
        <span id="mfSelCount" class="muted small"></span>
      </div>
      <div id="mfConfirm"></div>
      <div id="mfProg" aria-live="polite"></div>
    </section>`;
  }

  function rowsHtml(models) {
    if (!models.length) return `<p class="muted">No models to show.</p>`;
    return `<div class="mf-scroll"><table class="md-tbl mf-tbl"><thead><tr><th scope="col"><span class="sr-only">Select</span></th><th scope="col">Model</th><th scope="col">Size</th><th scope="col">Fit</th><th scope="col">Status</th><th scope="col"></th></tr></thead><tbody>` +
      models.map(m => {
        const canPick = !m.installed && m.fit !== "wont_fit";
        const tags = `${m.uncensored ? ' <span class="tag">uncensored</span>' : ""}${m.adult_only ? ' <span class="tag warn">18+ NSFW</span>' : ""}`;
        const st = m.installed ? '<span class="tag ok">Installed</span>' : '<span class="tag muted">Missing</span>';
        const un = m.installed ? `<button type="button" class="danger ghost mf-un" data-id="${esc(m.id)}">Uninstall</button>` : "";
        return `<tr>
          <td><input type="checkbox" class="mf-chk" data-id="${esc(m.id)}" aria-label="Select ${esc(m.name)}" ${state.sel.has(m.id) ? "checked" : ""} ${canPick ? "" : "disabled"}></td>
          <td><b>${esc(m.name)}</b>${tags}<div class="muted small">${esc(m.kind)} · ${esc(m.source)} · ${esc(m.variant || "")} · Licence: ${esc(m.license || "See model page")}
            · Downloads: ${fmtNum(m.downloads)} · Likes: ${fmtNum(m.likes)}${m.updated ? ` · Updated: ${esc(m.updated)}` : ""}${m.sha256 ? " · sha256 available" : ""}</div></td>
          <td style="white-space:nowrap">${m.size_gb} GB</td>
          <td>${FIT[m.fit] || esc(m.fit)}</td>
          <td>${st}</td>
          <td>${un}</td></tr>`;
      }).join("") + `</tbody></table></div>`;
  }

  function dir() { const d = document.getElementById("scDir"); return d ? d.value.trim() : ""; }

  async function load(opts = {}) {
    const st = document.getElementById("mfStatus"); if (!st) return;
    st.textContent = "Searching…";
    const p = new URLSearchParams({ q: state.q, install_dir: dir() });
    if (opts.refresh) p.set("refresh", "1");
    if (state.missing) p.set("missing", "1");
    let r;
    try { r = await api("/api/setup/finder?" + p.toString()); } catch (e) { st.textContent = "Model Finder could not load: " + e; return; }
    if (!document.getElementById("mfPanel")) return;
    if (!r.ok) { st.textContent = r.error || "Search failed"; document.getElementById("mfResults").innerHTML = ""; return; }
    state.data = r;
    const ids = new Set(r.models.map(m => m.id));
    state.sel = new Set([...state.sel].filter(x => ids.has(x)));
    const src = r.meta.sources || {};
    const srcTxt = Object.keys(src).map(k => `${k}: ${src[k] ? "ok" : "unavailable"}`).join(" · ");
    st.textContent = `${r.models.length} model${r.models.length === 1 ? "" : "s"}${state.missing ? " missing that fit this computer" : ""} · Tier: ${r.tier.label}` +
      `${r.meta.offline ? " · offline: showing the built-in curated list" : ""}${r.meta.cached ? " · cached results" : ""}` +
      `${srcTxt ? " · " + srcTxt : ""}${r.excluded ? ` · ${r.excluded} excluded by safety filters` : ""}` +
      `${r.adult_enabled ? " · Adult Studio is on: NSFW checkpoints included" : ""}`;
    document.getElementById("mfResults").innerHTML = rowsHtml(r.models);
    document.getElementById("mfActions").hidden = false;
    bindRows(); updateSel();
  }

  function updateSel() {
    const c = document.getElementById("mfSelCount"); if (!c) return;
    const models = (state.data && state.data.models) || [];
    const gb = models.filter(m => state.sel.has(m.id)).reduce((a, m) => a + Number(m.size_gb || 0), 0);
    c.textContent = `${state.sel.size} selected · ${gb.toFixed(2)} GB`;
    const b = document.getElementById("mfInstall"); if (b) b.disabled = state.sel.size === 0;
  }

  function bindRows() {
    document.querySelectorAll(".mf-chk").forEach(cb => cb.onchange = () => { cb.checked ? state.sel.add(cb.dataset.id) : state.sel.delete(cb.dataset.id); updateSel(); });
    document.querySelectorAll(".mf-un").forEach(b => b.onclick = async () => {
      if (!confirm("Uninstall this model from this computer?")) return;
      const r = await api("/api/setup/finder/uninstall", { method: "POST", body: { id: b.dataset.id, install_dir: dir() } });
      if (!r.ok) alert(r.error || "Uninstall failed");
      load();
    });
  }

  async function preview() {
    const box = document.getElementById("mfConfirm");
    const ids = [...state.sel];
    const chosen = await JivDrives.dialog("/api/setup/finder/install", { ids }, { mode: "select" });
    if (!chosen) { box.innerHTML = ""; return; }
    const r = await api("/api/setup/finder/preview", { method: "POST", body: { ids, install_dir: chosen.folder, drive_token: chosen.token } });
    if (!r.ok) { box.innerHTML = `<div class="md-err">${esc(r.error || "Could not prepare the install")}</div>`; return; }
    const list = r.items.map(m => `<li>${esc(m.name)} <span class="muted small">${esc(m.variant || "")} · ${m.size_gb} GB · ${esc(m.source)}${m.adult_only ? " · 18+ NSFW" : ""}</span></li>`).join("");
    const rej = (r.rejected || []).map(x => `<div class="muted small">Skipped ${esc(x.id)}: ${esc(x.error)}</div>`).join("");
    box.innerHTML = `<div class="md-card mf-confirm" role="alertdialog" aria-labelledby="mfConfirmTitle">
      <h4 id="mfConfirmTitle">Confirm download</h4>
      <ul>${list}</ul>${rej}
      <div>Total download: <b>${r.total_gb} GB</b>${r.extra_required_gb ? ` + <b>${r.extra_required_gb} GB</b> for the required local safety check${r.classifier_required ? " (and ComfyUI if missing)" : ""}` : ""}</div>
      <div>Target folder: <b>${esc(r.install_dir)}</b> (drive ${esc(r.drive)}) · ${r.disk_free_gb} GB free</div>
      ${r.classifier_required ? `<div class="muted small">NSFW checkpoints always install the required local safety check first. If it fails, no NSFW checkpoint is downloaded.</div>` : ""}
      ${chosen.ollama_dir ? `<div>Ollama models: <b>${esc(chosen.ollama_dir)}</b></div>` : ""}
      ${(chosen.notes || []).map(n => `<div class="muted small">${esc(n)}</div>`).join("")}
      ${chosen.move ? `<label class="muted small"><input type="checkbox" id="mfMoveConfirm" style="width:auto"> Move existing Ollama models (${esc(chosen.move_gb)} GB) from ${esc(chosen.move_from)} to ${esc(chosen.ollama_dir)} and delete the originals after verifying the copy.</label>` : ""}
      ${!r.disk_ok ? `<div class="md-err">Not enough free space: need about ${r.disk_needed_gb} GB. Choose another drive in Setup Center.</div>` : ""}
      <div class="md-actions">
        <button type="button" id="mfApprove" class="primary" ${r.disk_ok ? "" : "disabled"}>Approve and Install</button>
        <button type="button" id="mfCancelConfirm" class="ghost">Cancel</button>
      </div></div>`;
    const ap = document.getElementById("mfApprove");
    ap.focus();
    ap.onclick = async () => {
      ap.disabled = true;
      try { await JivDrives.confirmFinder(chosen, r); }
      catch (e) { box.insertAdjacentHTML("beforeend", `<div class="md-err">${esc(e.message || e)}</div>`); ap.disabled = false; return; }
      const res = await api("/api/setup/finder/install", { method: "POST", body: { ids: r.items.map(m => m.id), install_dir: r.install_dir, approved: true, approval_token: r.approval_token, drive_token: chosen.token } });
      if (!res.ok) { box.insertAdjacentHTML("beforeend", `<div class="md-err">${esc(res.error || "Install could not start")}</div>`); return; }
      box.innerHTML = "";
      poll(res.job.id);
    };
    document.getElementById("mfCancelConfirm").onclick = () => { box.innerHTML = ""; JivDrives.call("/api/drives/cancel", { token: chosen.token }).catch(() => {}); };
  }

  function poll(jid) {
    if (state.poll) clearInterval(state.poll);
    const tick = async () => {
      const host = document.getElementById("mfProg"); if (!host) { clearInterval(state.poll); return; }
      const j = await api("/api/setup/finder/job/" + jid);
      const pr = j.progress || {};
      const errs = (j.errors || []).map(e => `<div class="md-err">${esc(e.id)}: ${esc(e.error)}</div>`).join("");
      host.innerHTML = `<div class="md-prog"><div><b>Model Finder:</b> ${esc(j.status)} ${j.current ? "· " + esc(j.current) : ""} (${pr.pct || 0}%) · ${j.done.length}/${j.items.length} installed</div>
        <div class="md-bar"><div style="width:${Math.min(100, pr.pct || 0)}%"></div></div>
        ${j.status === "running" ? `<button type="button" id="mfJobCancel" class="danger ghost">Cancel</button>` : ""}${errs}</div>`;
      const cb = document.getElementById("mfJobCancel"); if (cb) cb.onclick = () => api("/api/setup/finder/job/" + jid + "/cancel", { method: "POST" });
      if (j.status !== "running") { clearInterval(state.poll); state.poll = null; state.sel.clear(); load(); }
    };
    tick(); state.poll = setInterval(tick, 1200);
  }

  function mount() {
    const wrap = document.querySelector("#modalCard .md-wrap");
    if (!wrap || document.getElementById("mfPanel")) return;
    const cards = wrap.querySelectorAll(".md-card");
    const anchor = cards.length ? cards[cards.length - 1] : null;
    if (anchor) anchor.insertAdjacentHTML("beforebegin", panelHtml()); else wrap.insertAdjacentHTML("beforeend", panelHtml());
    const q = document.getElementById("mfQuery");
    document.getElementById("mfSearch").onclick = () => { state.q = q.value.trim(); state.missing = false; load(); };
    q.onkeydown = e => { if (e.key === "Enter") { e.preventDefault(); state.q = q.value.trim(); state.missing = false; load(); } };
    document.getElementById("mfMissing").onclick = () => { state.q = q.value.trim(); state.missing = true; load(); };
    document.getElementById("mfRefresh").onclick = () => { state.q = q.value.trim(); load({ refresh: true }); };
    document.getElementById("mfAll").onclick = () => {
      ((state.data && state.data.models) || []).forEach(m => { if (!m.installed && (m.fit === "fits" || m.fit === "tight")) state.sel.add(m.id); });
      document.querySelectorAll(".mf-chk").forEach(cb => { if (state.sel.has(cb.dataset.id)) cb.checked = true; });
      updateSel();
    };
    document.getElementById("mfNone").onclick = () => { state.sel.clear(); document.querySelectorAll(".mf-chk").forEach(cb => cb.checked = false); updateSel(); };
    document.getElementById("mfInstall").onclick = preview;
    load();
    const lj = null;
  }

  const orig = window.openSetupCenter;
  if (typeof orig === "function") {
    window.openSetupCenter = async function (...a) { const r = await orig.apply(this, a); mount(); return r; };
  }
})();
