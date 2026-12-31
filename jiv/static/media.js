// Jiv 1.12.0: Setup Center (hardware-aware local AI installer) + Images & Video (ComfyUI)
(function () {
  const esc = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmtSec = s => s < 60 ? `${Math.round(s)}s` : `${Math.floor(s / 60)}m ${Math.round(s % 60)}s`;
  let scPoll = null, medPoll = null;

  // ---------------- Setup Center ----------------
  async function openSetupCenter(customDir) {
    if (scPoll) { clearInterval(scPoll); scPoll = null; }
    const q = customDir ? ("?install_dir=" + encodeURIComponent(customDir)) : "";
    const p = await api("/api/setup/center" + q);
    renderSetupCenter(p);
  }
  window.openSetupCenter = openSetupCenter;

  function renderSetupCenter(p) {
    const gpus = (p.gpus || []).length
      ? p.gpus.map(g => `<li><b>${esc(g.name)}</b> (${esc(g.vendor)} · ${g.integrated ? "integrated, shared memory" : "dedicated"}${g.mem_gb ? `, ${g.mem_gb} GB` : ""} · ${(g.backends || []).join("/")})</li>`).join("")
      : "<li>No dedicated GPU detected (CPU-only mode)</li>";
    const drives = (p.drives || []).map(d =>
      `<button type="button" class="ghost sm-drv" data-dir="${esc(d.suggested_dir)}">${esc(d.path)} (${d.free_gb} GB free / ${d.total_gb} GB)</button>`
    ).join(" ");
    const rows = (p.items || []).map(it => {
      const checked = it.recommended && !it.installed ? "checked" : "";
      const tag = it.installed ? `<span class="tag ok">Installed</span>` : (it.required ? `<span class="tag warn">Required</span>` : (it.recommended ? `<span class="tag">Recommended</span>` : `<span class="tag muted">Optional</span>`));
      const adultTag = it.adult_only ? ` <span class="tag warn">18+ Adult Studio</span>` : "";
      const warn = it.warning ? `<div class="md-warn">${esc(it.warning)}</div>` : "";
      const unBtn = it.installed && it.kind !== "ollama" && it.kind !== "ollama_model"
        ? ` <button type="button" class="danger ghost sc-uninst" data-id="${esc(it.id)}">Uninstall</button>` : "";
      return `<tr>
        <td><input type="checkbox" class="sc-chk" data-id="${esc(it.id)}" data-gb="${it.size_gb}" ${checked} ${it.installed || it.required ? "disabled" : ""}></td>
        <td><b>${esc(it.name)}</b> ${tag}${adultTag}<div class="muted small">${esc(it.note || "")} · Licence: ${esc(it.license || "Open")}</div>${warn}</td>
        <td style="white-space:nowrap">${it.size_gb} GB</td>
        <td>${unBtn}</td>
      </tr>`;
    }).join("");

    modal(`<div class="md-wrap">
      <div class="wiz-head"><h2>⚡ Setup Center — Automated Local AI</h2><button class="icon" data-close="1" title="Close">✕</button></div>
      <div class="md-card">
        <div class="md-tier">Tier: <b>${esc(p.tier.label)}</b> · Backend: <b>${esc(p.tier.backend)}</b></div>
        <div class="muted small">RAM: ${p.hardware.ram_total_gb || "?"} GB · Drive type: ${esc(p.hardware.disk_kind || "unknown")} · Free in chosen folder: <b>${p.disk_free_gb} GB</b></div>
        <ul class="md-gpulist">${gpus}</ul>
      </div>
      <div class="md-card">
        <h4>Install drive &amp; folder (models are never bundled; pick a drive with space)</h4>
        <div class="md-drives">${drives}</div>
        <div class="row" style="margin-top:8px">
          <input id="scDir" value="${esc(p.install_dir)}" placeholder="e.g. D:\\JivAI">
          <button type="button" id="scDirSave">Use folder</button>
        </div>
        <div class="row" style="margin-top:6px">
          <input id="scCiv" type="password" placeholder="${p.civitai_token_set ? "Civitai token saved (leave blank to keep)" : "Optional Civitai API token (only if you use Civitai links)"}">
          <button type="button" id="scCivSave" class="ghost">Save token</button>
        </div>
        ${!p.disk_ok ? `<div class="md-err">Not enough free disk space in ${esc(p.install_dir)}: need ~${p.disk_needed_gb} GB, only ${p.disk_free_gb} GB free. Choose another drive above.</div>` : ""}
      </div>
      ${p.safety_classifier ? `<div class="md-card" id="scSafety"><b>Local safety check:</b> ${p.safety_classifier.ready ? "Installed and ready." : `<span class="md-warn">${esc(p.safety_classifier.reason)}</span>`}
        <div class="muted small">Required for Adult Studio images and videos and for normal-mode image input. ${p.adult_enabled ? "Adult Studio is on, so Setup Center installs it automatically with your image and video tools." : ""} About 0.9 GB${p.safety_classifier.comfy_python ? "" : ", plus ComfyUI (about 2 GB download) if it is not installed"}.</div>
        ${!p.safety_classifier.ready ? `<div class="md-actions"><button type="button" class="md-install-safety" data-from="setup">Install safety check</button></div>` : ""}
        <div class="md-safety-status muted small"></div></div>` : ""}
      <div class="md-card">
        <h4>Components (sizes shown up front — nothing downloads until you click Install)</h4>
        <table class="md-tbl"><thead><tr><th></th><th>Component</th><th>Size</th><th></th></tr></thead><tbody>${rows}</tbody></table>
        <div class="md-actions">
          <button type="button" id="scInstRec" class="primary">Install recommended (${p.recommended_download_gb} GB)</button>
          <button type="button" id="scInstSel">Install selected</button>
          <button type="button" id="scOpenMedia" class="ghost">Open Images &amp; Video →</button>
        </div>
        <div id="scProg"></div>
      </div>
      <div class="md-card">
        <h4>Colibri (optional, link-only)</h4>
        <div class="muted small">${esc(p.colibri.note)} ${p.colibri.installed ? "<b>Detected on this computer.</b>" : ""}</div>
        <a href="${esc(p.colibri.releases_url)}" target="_blank" rel="noreferrer" class="md-link">Official Colibri GitHub releases ↗</a>
      </div>
    </div>`);
    $("#modalCard").classList.add("wide");

    document.querySelectorAll(".sm-drv").forEach(b => b.onclick = () => openSetupCenter(b.dataset.dir));
    $("#scDirSave").onclick = async () => {
      const d = $("#scDir").value.trim(); if (!d) return;
      await api("/api/setup/center/dir", { method: "POST", body: { install_dir: d } });
      openSetupCenter(d);
    };
    $("#scCivSave").onclick = async () => {
      const t = $("#scCiv").value.trim();
      await api("/api/setup/center/dir", { method: "POST", body: { civitai_token: t } });
      $("#scCiv").value = ""; $("#scCiv").placeholder = t ? "Civitai token saved" : "Civitai token cleared";
    };
    document.querySelectorAll(".sc-uninst").forEach(b => b.onclick = async () => {
      if (!confirm("Uninstall and remove this component from disk?")) return;
      await api("/api/setup/center/uninstall", { method: "POST", body: { id: b.dataset.id, install_dir: $("#scDir").value.trim() } });
      openSetupCenter($("#scDir").value.trim());
    });
    bindSafety();
    const sf = p.safety_classifier || {};
    if (sf.job && sf.job.status === "running") pollInstall(sf.job.id);
    else if (p.adult_enabled && !sf.ready && sf.comfy_python && !sf.job && p.install_dir === p.configured_dir) {
      autoInstallSetupSafety(p.install_dir);
    }
    $("#scOpenMedia").onclick = () => openMedia();
    $("#scInstRec").onclick = () => startInstall(true);
    $("#scInstSel").onclick = () => startInstall(false);
  }

  async function startInstall(recommended) {
    const idir = $("#scDir").value.trim();
    const ids = recommended ? [] : [...document.querySelectorAll(".sc-chk:checked")].map(x => x.dataset.id);
    const r = await api("/api/setup/center/install", { method: "POST", body: { install_dir: idir, recommended, items: ids } });
    const host = $("#scProg");
    if (!host) return;
    if (r.cancelled) { host.innerHTML = '<div class="muted small">Installation cancelled. Nothing was downloaded.</div>'; return; }
    if (!r.ok) { host.innerHTML = `<div class="md-err">${esc(r.error || "Install could not start")}</div>`; return; }
    pollInstall(r.job.id);
  }

  function pollInstall(jid) {
    if (scPoll) clearInterval(scPoll);
    const tick = async () => {
      const host = $("#scProg"); if (!host) { clearInterval(scPoll); return; }
      const j = await api("/api/setup/center/job/" + jid);
      const pr = j.progress || {};
      const pct = pr.pct || 0;
      const errs = (j.errors || []).map(e => `<div class="md-err">${esc(e.id)}: ${esc(e.error)}</div>`).join("");
      host.innerHTML = `<div class="md-prog">
        <div><b>Status:</b> ${esc(j.status)} ${j.current ? `· ${esc(j.current)}` : ""} (${pct}%${pr.mb_s ? ` · ${pr.mb_s} MB/s · ETA ${fmtSec(pr.eta_s || 0)}` : ""})</div>
        <div class="md-bar"><div style="width:${Math.min(100, pct)}%"></div></div>
        ${j.status === "running" ? `<button type="button" id="scCancel" class="danger ghost">Cancel</button>` : ""}
        ${errs}
      </div>`;
      const cb = $("#scCancel"); if (cb) cb.onclick = () => api("/api/setup/center/job/" + jid + "/cancel", { method: "POST" });
      if (j.status !== "running") { clearInterval(scPoll); scPoll = null; }
    };
    tick(); scPoll = setInterval(tick, 1200);
  }

  function safetyNotice(reason) {
    const comfy = !!(medState.status && medState.status.safety_classifier && medState.status.safety_classifier.comfy_python);
    return `<div class="md-card md-safety-notice">
      <div class="md-err">The local safety check is required for this mode, and generation is blocked until it works. ${esc(reason || "")}</div>
      <div class="muted small">Offline NSFW and age check · about 0.9 GB${comfy ? "" : " plus ComfyUI (about 2 GB download)"}.</div>
      <div class="md-actions"><button type="button" class="md-install-safety">Install safety check</button></div>
      <div class="md-safety-status muted small"></div>
    </div>`;
  }

  async function autoInstallSetupSafety(idir) {
    // Ask once per session; the manual Install safety check button remains available.
    if (window._jivAskedSafety) return;
    window._jivAskedSafety = true;
    try {
      const r = await api("/api/setup/center/safety", {method: "POST", body: {install_dir: idir, automatic: true}});
      if (r.cancelled) return;
      if (r.ok && $("#scProg")) pollInstall(r.job.id);
      else if (!r.ok && $("#scProg")) $("#scProg").innerHTML = `<div class="md-err">${esc(r.error || "Safety check install could not start")}</div>`;
    } catch (e) {
      if ($("#scProg")) $("#scProg").innerHTML = `<div class="md-err">${esc(e.message || e)}</div>`;
    }
  }

  function bindSafety() {
    document.querySelectorAll(".md-install-safety").forEach(b => b.onclick = async () => {
      const out = b.parentElement && b.parentElement.parentElement
        ? b.parentElement.parentElement.querySelector(".md-safety-status") : null;
      const say = t => { if (out) out.textContent = t; };
      b.disabled = true;
      say("Starting safety check installation…");
      try {
        const body = {};
        if (b.dataset.from === "setup" && $("#scDir")) body.install_dir = $("#scDir").value.trim();
        const r = await api("/api/setup/center/safety", {method: "POST", body});
        if (r.cancelled) { say("Installation cancelled. Nothing was downloaded."); b.disabled = false; return; }
        if (!r.ok) throw new Error(r.error || "Safety check install could not start.");
        const timer = setInterval(async () => {
          if (!b.isConnected) { clearInterval(timer); return; }
          try {
            const j = await api("/api/setup/center/job/" + r.job.id);
            say(`${j.status}${j.current ? " · " + j.current : ""} · ${Math.round((j.progress || {}).pct || 0)}%`);
            if (j.status !== "running") {
              clearInterval(timer);
              if ((j.done || []).includes("safety_classifier")) {
                say("Safety check installed.");
                if (b.dataset.from === "setup") openSetupCenter(); else openMedia();
              } else {
                const e = (j.errors || []).map(x => x.error).join("; ");
                say("Safety check installation failed" + (e ? ": " + e : "."));
                b.disabled = false;
              }
            }
          } catch (e) { clearInterval(timer); say(String(e.message || e)); b.disabled = false; }
        }, 1000);
      } catch (e) {
        say(String(e.message || e));
        b.disabled = false;
      }
    });
  }

  function bindFaceswapInstall() {
    document.querySelectorAll(".fs-install-btn").forEach(b => b.onclick = async () => {
      const box = b.closest(".md-card") || b.parentElement.parentElement;
      const out = box ? box.querySelector(".fs-inst-status") : null;
      const say = t => { if (out) out.textContent = t; };
      b.disabled = true;
      say("Starting Face Swap installation…");
      try {
        const body = { enhancer: b.dataset.enh === "1", only_enhancer: b.dataset.onlyEnh === "1" };
        const r = await api("/api/setup/center/faceswap", { method: "POST", body });
        if (r.cancelled) { say("Installation cancelled. Nothing was downloaded."); b.disabled = false; return; }
        if (!r.ok) throw new Error(r.error || "Face Swap installation could not start.");
        const timer = setInterval(async () => {
          if (!b.isConnected) { clearInterval(timer); return; }
          try {
            const j = await api("/api/setup/center/job/" + r.job.id);
            say(`${j.status}${j.current ? " · " + j.current : ""} · ${Math.round((j.progress || {}).pct || 0)}%`);
            if (j.status !== "running") {
              clearInterval(timer);
              if ((j.done || []).some(x => x === "faceswap_engine" || x === "faceswap_enhancer")) {
                say("Face Swap installed.");
                openMedia();
              } else {
                const e = (j.errors || []).map(x => x.error).join("; ");
                say("Installation failed" + (e ? ": " + e : "."));
                b.disabled = false;
              }
            }
          } catch (e) { clearInterval(timer); say(String(e.message || e)); b.disabled = false; }
        }, 1000);
      } catch (e) { say(String(e.message || e)); b.disabled = false; }
    });
  }

  // ---------------- Images & Video ----------------
  let medState = { mode: "txt2img", adult: false, inputPath: "", status: null };
  let fsState = {
    sourcePath: "", sourceName: "", sourceUrl: "", sourceKind: "upload",
    targetPath: "", targetName: "", targetUrl: "", targetKind: "image", videoInfo: null,
    consent: false, enhance: false, startFrame: 0, endFrame: "", previewUrl: "", stream: null,
  };
  function stopCam() {
    if (fsState.stream) {
      try { fsState.stream.getTracks().forEach(t => t.stop()); } catch {}
      fsState.stream = null;
    }
  }

  async function openMedia() {
    if (medPoll) { clearInterval(medPoll); medPoll = null; }
    medState.status = await api("/api/media/status");
    renderMedia();
  }
  window.openMedia = openMedia;

  function renderMedia() {
    const st = medState.status; if (!st) return;
    const adultOn = st.adult_enabled && medState.adult;
    stopCam();
    const modes = [
      ["txt2img", "Text to Image", false],
      ["img2img", "Variations", true],
      ["upscale", "Upscale 4×", true],
      ["txt2vid", "Text to Video", false],
      ["img2vid", "Image to Video", true],
      ["faceswap", "Face Swap", true],
    ];
    if (adultOn && (medState.mode === "faceswap" || modes.find(m => m[0] === medState.mode && m[2]))) medState.mode = "txt2img";

    const tabs = modes.filter(([id]) => !(adultOn && id === "faceswap")).map(([id, lbl, usesImg]) => {
      const dis = adultOn && usesImg;
      return `<button type="button" class="md-tab ${medState.mode === id ? "active" : ""}" data-mode="${id}" ${dis ? "disabled title='Input images are disabled in Adult Studio'" : ""}>${esc(lbl)}</button>`;
    }).join("");

    const models = (st.local_models || []).filter(m => !m.adult_only || adultOn);
    const ckpts = (st.checkpoints || []).map(c => ({ filename: c, name: c + " (ComfyUI)", family: /flux/i.test(c) ? "flux" : /xl/i.test(c) ? "sdxl" : "sd15" }));
    const allModels = [...ckpts, ...models.filter(m => !ckpts.some(c => c.filename === m.filename))];
    const modelOpts = allModels.map(m => `<option value="${esc(m.filename || m.id)}" data-fam="${esc(m.family || "sd15")}">${esc(m.name)}${m.installed === false ? " (not downloaded yet)" : ""}</option>`).join("");
    const presetOpts = (st.presets || []).map(pr => `<option value="${esc(pr.id)}">${esc(pr.label)}</option>`).join("");
    const isVid = medState.mode === "txt2vid" || medState.mode === "img2vid";
    const needsImg = medState.mode === "img2img" || medState.mode === "upscale" || medState.mode === "img2vid";

    const gal = (st.gallery || []).length
      ? st.gallery.map(it => `<div class="md-gal-item">
          ${it.kind === "video" && /\.(mp4|webm|mov|m4v)$/i.test(it.file || it.url || "") ? `<video src="${esc(it.url)}?t=${encodeURIComponent(TOKEN)}" controls muted playsinline></video>` : `<img src="${esc(it.url)}?t=${encodeURIComponent(TOKEN)}" alt="${esc(it.prompt)}">`}
          <div class="muted small">${esc(it.prompt.slice(0, 70))}</div>
          <div class="muted small">Seed ${it.seed} · ${esc(it.mode)}</div>
          <div class="hstack"><a href="${esc(it.url)}?t=${encodeURIComponent(TOKEN)}" download class="md-link">Save</a> <button type="button" class="danger ghost md-del" data-id="${esc(it.id)}">Delete</button></div>
        </div>`).join("")
      : `<div class="muted small">No generated images or videos yet.</div>`;

    const qHtml = (st.jobs || []).slice(-5).reverse().map(j =>
      `<div class="md-qrow"><b>${esc(j.mode)}</b> · ${esc(j.status)} (${j.progress || 0}%) · ${esc(j.prompt.slice(0, 50))} ${j.error ? `<span class="md-err">${esc(j.error)}</span>` : ""}${j.needs_safety_install && !(st.safety_classifier && st.safety_classifier.ready) ? `<div class="md-actions"><button type="button" class="md-install-safety">Install safety check</button></div><div class="md-safety-status muted small"></div>` : ""}</div>`
    ).join("") || `<div class="muted small">Queue is empty.</div>`;

    modal(`<div class="md-wrap">
      <div class="wiz-head"><h2>🎨 Images &amp; Video (Local ComfyUI)</h2><button class="icon" data-close="1" title="Close">✕</button></div>
      <div class="md-bar-top">
        <span>ComfyUI: ${st.comfy.reachable ? `<b class="ok">Connected (${esc(st.comfy.url)})</b>` : `<b class="warn">Not running</b>`}</span>
        <span>Tier: <b>${esc(st.tier.label)}</b></span>
        ${!st.comfy.reachable && st.comfy_installed ? `<button type="button" id="mdStartComfy">Start ComfyUI</button>` : ""}
        <button type="button" id="mdToSetup" class="ghost">Setup Center</button>
        ${st.adult_enabled ? `<label class="hstack"><input type="checkbox" id="mdAdult" style="width:auto" ${adultOn ? "checked" : ""}> <b>Adult Studio (18+)</b></label>` : ""}
      </div>
      ${(() => {
        const gp = st.gpu_plan || {};
        const avail = gp.available_modes || ["single"];
        const labels = { single: "Single GPU (default)", offload: "Offload (CLIP + VAE)", parallel: "Parallel (2 GPUs)" };
        const opts = `<option value="auto" ${st.media_gpu_mode === "auto" ? "selected" : ""}>Auto (${esc(labels[gp.effective_mode] || gp.effective_mode || "Single")})</option>` +
          avail.map(m => `<option value="${m}" ${st.media_gpu_mode === m ? "selected" : ""}>${esc(labels[m] || m)}</option>`).join("");
        return `<div class="md-card">
          <div class="hstack" style="justify-content:space-between;flex-wrap:wrap;gap:8px">
            <div class="hstack" style="gap:8px"><b>Image/Video GPU Mode:</b> <select id="mdGpuMode" style="width:auto">${opts}</select></div>
            <button type="button" id="mdBench" class="ghost">⏱ Benchmark GPUs</button>
          </div>
          <div class="muted small" style="margin-top:4px">${esc(gp.explanation || "")}</div>
          ${gp.warning ? `<div class="md-warn">${esc(gp.warning)}</div>` : ""}
          <div id="mdBenchOut"></div>
        </div>`;
      })()}
      ${adultOn ? `<div class="md-warn">18+ Adult Studio active: fictional adults only. Minors, real/identifiable people and non-consent are strictly blocked. Input images (img2img, img2video, upscaling, face reference) are disabled.</div>` : ""}
      ${(adultOn || needsImg || medState.mode === "faceswap") && st.safety_classifier && !st.safety_classifier.ready
        ? safetyNotice(st.safety_classifier.reason) : ""}
      <div class="md-tabs">${tabs}</div>
      ${medState.mode === "faceswap" && !adultOn ? (() => {
        const fs = st.faceswap || {};
        const vi = fsState.videoInfo || {};
        const isTgtVid = fsState.targetKind === "video";
        return `${!fs.ready ? `<div class="md-card" id="fsInstallCard">
          <div class="md-warn">Face Swap engine is not installed yet (${esc(fs.reason || "missing")}).</div>
          <div class="muted small">Downloads GHOST 256 (Apache-2.0), YuNet (MIT), ArcFace (InsightFace Non-Commercial, personal/research) &amp; ONNX Runtime (~0.75 GB) plus the required local safety check.</div>
          <div class="md-actions">
            <button type="button" class="primary fs-install-btn" data-enh="0">Install Face Swap</button>
            <button type="button" class="ghost fs-install-btn" data-enh="1">Install with GFPGAN Enhancer (+0.34 GB)</button>
          </div>
          <div class="fs-inst-status muted small"></div>
        </div>` : ""}
        <div class="md-card" id="fsPanel">
          <h4>Face Swap (Photo &amp; Video · Non-Sexual Only)</h4>
          <div class="md-grid">
            <div>
              <label>1. Source face (photo or webcam)</label>
              <div class="hstack" style="gap:6px;flex-wrap:wrap">
                <input type="file" id="fsSrcFile" accept="image/png,image/jpeg,image/webp" style="flex:1">
                <button type="button" id="fsWebcamBtn" class="ghost">📷 Use my face</button>
              </div>
              <div id="fsCamBox" class="fs-prev-box" style="display:none">
                <video id="fsCamVid" autoplay playsinline muted></video>
                <div class="md-actions" style="justify-content:center">
                  <button type="button" id="fsCamSnap" class="primary">Capture my face</button>
                  <button type="button" id="fsCamCancel" class="ghost">Cancel</button>
                </div>
              </div>
              ${fsState.sourceUrl ? `<div class="fs-prev-box"><img src="${esc(fsState.sourceUrl)}" alt="Source face"><div class="muted small">${fsState.sourceKind === "webcam" ? "Webcam capture (Use my face)" : esc(fsState.sourceName)}</div></div>` : `<div class="muted small" style="margin-top:6px">Choose a clear frontal photo or click "Use my face".</div>`}
              ${fsState.sourceKind !== "webcam" ? `<div class="fs-consent"><label><input type="checkbox" id="fsConsent" style="width:auto" ${fsState.consent ? "checked" : ""}> <span>I confirm I own this image or have explicit permission from the person shown. (Recorded in audit log.)</span></label></div>` : `<div class="muted small" style="margin-top:6px">Self-capture via webcam confirmed.</div>`}
            </div>
            <div>
              <label>2. Target photo or video</label>
              <input type="file" id="fsTgtFile" accept="image/png,image/jpeg,image/webp,video/mp4,video/webm,video/quicktime,video/x-matroska,video/x-msvideo">
              ${fsState.targetUrl ? `<div class="fs-prev-box">${isTgtVid ? `<video src="${esc(fsState.targetUrl)}" controls muted playsinline></video>` : `<img src="${esc(fsState.targetUrl)}" alt="Target media">`}<div class="muted small">${esc(fsState.targetName)}${isTgtVid && vi.frames ? ` · ${vi.frames} frames · ${vi.fps} fps · ${vi.duration_s}s` : ""}</div></div>` : `<div class="muted small" style="margin-top:6px">Choose a PNG/JPG/WEBP photo or MP4/MOV/WEBM video.</div>`}
              ${isTgtVid ? `<div class="md-grid" style="margin-top:8px">
                <div><label>Start frame</label><input id="fsStartFrame" type="number" min="0" value="${fsState.startFrame || 0}"></div>
                <div><label>End frame (blank = end)</label><input id="fsEndFrame" type="number" min="0" value="${esc(fsState.endFrame)}" placeholder="${vi.frames ? vi.frames - 1 : ""}"></div>
              </div><div class="muted small" style="margin-top:4px">Original audio for the trimmed range is preserved automatically.</div>` : ""}
            </div>
          </div>
          <div class="md-actions" style="margin-top:10px;justify-content:space-between">
            <label class="hstack" style="margin:0;color:var(--text)"><input type="checkbox" id="fsEnhance" style="width:auto" ${fsState.enhance ? "checked" : ""}> <span>Enhance face (GFPGAN v1.4)</span> ${fs.enhancer_ready ? `<span class="tag ok">Installed</span>` : `<button type="button" class="ghost fs-install-btn" data-only-enh="1" style="padding:2px 8px;font-size:11px">Install Enhancer (0.34 GB)</button>`}</label>
            <div class="fs-inst-status muted small"></div>
          </div>
          <div class="fs-note">Safeguards enforced: non-sexual content only (NSFW &amp; minor checks on source, target, and output), unavailable in Adult Studio, permanent visible <b>"AI-edited"</b> watermark + EXIF/XMP/MP4 metadata, and full audit logging. Celebrity filename/text checks are best-effort.</div>
          <div class="md-actions">
            <button type="button" id="fsPreviewBtn" class="ghost">Preview</button>
            <button type="button" id="fsRunBtn" class="primary">Swap Face</button>
            <span id="fsStatus" class="muted small"></span>
          </div>
          <div id="fsMsg"></div>
          ${fsState.previewUrl ? `<div class="fs-prev-box" id="fsPreviewBox"><div class="muted small">Watermarked preview (AI-edited)</div><img src="${esc(fsState.previewUrl)}" alt="Face swap preview"></div>` : ""}
        </div>`;
      })() : `<div class="md-card">
        <div class="md-grid">
          <div><label>Preset</label><select id="mdPreset">${presetOpts}</select></div>
          <div><label>Model</label><select id="mdModel">${modelOpts || "<option value='v1-5-pruned-emaonly.safetensors'>v1-5-pruned-emaonly.safetensors</option>"}</select></div>
        </div>
        <div style="margin-top:8px"><label>Prompt</label><textarea id="mdPrompt" rows="2" placeholder="Describe the scene, subject, lighting and style…"></textarea></div>
        <div style="margin-top:6px"><label>Negative prompt</label><input id="mdNeg" placeholder="blurry, low quality, deformed"></div>
        ${needsImg ? `<div style="margin-top:8px"><label>Input image (normal mode only, safety checker forced on)</label><input type="file" id="mdImgFile" accept="image/png,image/jpeg,image/webp"><div id="mdImgStat" class="muted small">${medState.inputPath ? "Uploaded: " + esc(medState.inputPath) : "Choose a PNG, JPG or WEBP image."}</div></div>` : ""}
        <div class="md-grid4" style="margin-top:8px">
          <div><label>Width</label><input id="mdW" type="number" value="512" step="64"></div>
          <div><label>Height</label><input id="mdH" type="number" value="512" step="64"></div>
          <div><label>Steps</label><input id="mdSteps" type="number" value="20" min="1" max="80"></div>
          <div><label>Seed (-1 random)</label><input id="mdSeed" type="number" value="-1"></div>
        </div>
        ${isVid ? `<div class="md-grid" style="margin-top:6px"><div><label>Frames</label><input id="mdFrames" type="number" value="25" min="9" max="97"></div><div><label>FPS</label><input id="mdFps" type="number" value="12" min="6" max="30"></div></div>` : ""}
        <div class="md-actions">
          <button type="button" id="mdGo" class="primary">Generate</button>
          <span id="mdEta" class="muted small">Estimating ETA…</span>
        </div>
        <div id="mdMsg"></div>
      </div>`}
      <div class="md-card"><h4>Queue</h4><div id="mdQueue">${qHtml}</div></div>
      <div class="md-card"><h4>Local gallery</h4><div class="md-gal">${gal}</div></div>
    </div>`);
    $("#modalCard").classList.add("wide");

    bindSafety();
    bindFaceswapInstall();
    document.querySelectorAll(".md-tab").forEach(b => b.onclick = () => { medState.mode = b.dataset.mode; renderMedia(); });
    $("#mdToSetup").onclick = () => openSetupCenter();
    if ($("#mdStartComfy")) $("#mdStartComfy").onclick = async () => {
      const r = await api("/api/media/start", { method: "POST" });
      $("#mdMsg").innerHTML = r.ok ? `<div class="muted">Starting ComfyUI (PID ${r.pid})… wait a few seconds and refresh.</div>` : `<div class="md-err">${esc(r.error)}</div>`;
    };
    if ($("#mdAdult")) $("#mdAdult").onchange = e => { medState.adult = e.target.checked; renderMedia(); };
    if ($("#mdGpuMode")) $("#mdGpuMode").onchange = async e => {
      await api("/api/media/gpu-mode", { method: "POST", body: { media_gpu_mode: e.target.value } });
      openMedia();
    };
    if ($("#mdBench")) $("#mdBench").onclick = async () => {
      const out = $("#mdBenchOut"); out.innerHTML = `<div class="muted small">Running Single vs Offload vs Parallel benchmark…</div>`;
      const r = await api("/api/media/benchmark", { method: "POST", body: { model: $("#mdModel")?.value || "v1-5-pruned-emaonly.safetensors" } });
      if (!r.ok) { out.innerHTML = `<div class="md-err">${esc(r.error || "Benchmark failed")}</div>`; return; }
      const rows = Object.entries(r.results || {}).map(([k, v]) =>
        v.status === "ok"
          ? `<tr><td><b>${esc(k)}</b></td><td>${v.images}</td><td>${v.seconds}s</td><td>${v.images_per_min}/min</td><td>${v.speedup}×</td></tr>`
          : `<tr><td><b>${esc(k)}</b></td><td colspan="4" class="muted small">Skipped: ${esc(v.reason || "")}</td></tr>`
      ).join("");
      out.innerHTML = `<table class="md-tbl" style="margin-top:6px"><thead><tr><th>Mode</th><th>Images</th><th>Time</th><th>Throughput</th><th>vs Single</th></tr></thead><tbody>${rows}</tbody></table>`;
    };
    if ($("#mdPreset")) $("#mdPreset").onchange = () => {
      const pr = (st.presets || []).find(x => x.id === $("#mdPreset").value);
      if (!pr) return;
      if (pr.width) $("#mdW").value = pr.width;
      if (pr.height) $("#mdH").value = pr.height;
      if (pr.steps) $("#mdSteps").value = pr.steps;
      if (pr.frames && $("#mdFrames")) $("#mdFrames").value = pr.frames;
      updateEta();
    };
    if ($("#mdImgFile")) $("#mdImgFile").onchange = async e => {
      const f = e.target.files[0]; if (!f) return;
      const r = await fetch("/api/media/upload", { method: "POST", headers: { "X-Jiv-Token": TOKEN, "X-Filename": f.name, "X-Adult-Mode": adultOn ? "1" : "0" }, body: f });
      const d = await r.json();
      if (!r.ok) { $("#mdImgStat").textContent = d.detail || "Upload rejected"; return; }
      medState.inputPath = d.path; $("#mdImgStat").textContent = "Uploaded: " + d.name;
    };
    ["#mdW", "#mdH", "#mdSteps", "#mdModel", "#mdFrames"].forEach(sel => { if ($(sel)) $(sel).onchange = updateEta; });
    if ($("#mdGo")) { updateEta(); $("#mdGo").onclick = generateNow; }
    if (medState.mode === "faceswap" && !adultOn) bindFaceswapPanel();
    document.querySelectorAll(".md-del").forEach(b => b.onclick = async () => {
      await api("/api/media/item/" + b.dataset.id, { method: "DELETE" });
      openMedia();
    });
  }

  async function updateEta() {
    const opt = $("#mdModel") && $("#mdModel").selectedOptions[0];
    const fam = (opt && opt.dataset.fam) || "sd15";
    const r = await api("/api/media/eta", { method: "POST", body: {
      mode: medState.mode, family: fam, steps: +($("#mdSteps")?.value || 20),
      width: +($("#mdW")?.value || 512), height: +($("#mdH")?.value || 512), frames: +($("#mdFrames")?.value || 25)
    } });
    if ($("#mdEta")) $("#mdEta").textContent = `Estimated time on ${r.tier_label}: ~${fmtSec(r.eta_s)}`;
  }

  function bindFaceswapPanel() {
    if ($("#fsConsent")) $("#fsConsent").onchange = e => { fsState.consent = e.target.checked; };
    if ($("#fsEnhance")) $("#fsEnhance").onchange = e => { fsState.enhance = e.target.checked; };
    if ($("#fsStartFrame")) $("#fsStartFrame").onchange = e => { fsState.startFrame = Math.max(0, +e.target.value || 0); };
    if ($("#fsEndFrame")) $("#fsEndFrame").onchange = e => { fsState.endFrame = e.target.value.trim(); };

    async function uploadFs(file, role, name) {
      const r = await fetch("/api/faceswap/upload", {
        method: "POST",
        headers: { "X-Jiv-Token": TOKEN, "X-Filename": name || file.name || "upload.png", "X-Role": role, "X-Adult-Mode": "0" },
        body: file,
      });
      const d = await r.json();
      if (!r.ok) throw new Error(d.detail || d.error || "Upload rejected");
      return d;
    }

    if ($("#fsSrcFile")) $("#fsSrcFile").onchange = async e => {
      const f = e.target.files[0]; if (!f) return;
      try {
        const d = await uploadFs(f, "source", f.name);
        fsState.sourcePath = d.path; fsState.sourceName = d.name; fsState.sourceUrl = d.url + "?t=" + encodeURIComponent(TOKEN);
        fsState.sourceKind = "upload"; fsState.previewUrl = "";
        renderMedia();
      } catch (err) { $("#fsMsg").innerHTML = `<div class="md-err">${esc(err.message || err)}</div>`; }
    };

    if ($("#fsTgtFile")) $("#fsTgtFile").onchange = async e => {
      const f = e.target.files[0]; if (!f) return;
      try {
        const d = await uploadFs(f, "target", f.name);
        fsState.targetPath = d.path; fsState.targetName = d.name; fsState.targetUrl = d.url + "?t=" + encodeURIComponent(TOKEN);
        fsState.targetKind = d.kind; fsState.videoInfo = d.video_info || null;
        fsState.startFrame = 0; fsState.endFrame = ""; fsState.previewUrl = "";
        renderMedia();
      } catch (err) { $("#fsMsg").innerHTML = `<div class="md-err">${esc(err.message || err)}</div>`; }
    };

    if ($("#fsWebcamBtn")) $("#fsWebcamBtn").onclick = async () => {
      if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
        $("#fsMsg").innerHTML = `<div class="md-err">Webcam capture is not available in this browser.</div>`;
        return;
      }
      try {
        stopCam();
        fsState.stream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "user" }, audio: false });
        $("#fsCamBox").style.display = "block";
        $("#fsCamVid").srcObject = fsState.stream;
      } catch (err) {
        $("#fsMsg").innerHTML = `<div class="md-err">Could not open webcam: ${esc(err.message || err)}</div>`;
      }
    };
    if ($("#fsCamCancel")) $("#fsCamCancel").onclick = () => { stopCam(); if ($("#fsCamBox")) $("#fsCamBox").style.display = "none"; };
    if ($("#fsCamSnap")) $("#fsCamSnap").onclick = async () => {
      const v = $("#fsCamVid"); if (!v || !v.videoWidth) return;
      const c = document.createElement("canvas");
      c.width = v.videoWidth; c.height = v.videoHeight;
      c.getContext("2d").drawImage(v, 0, 0);
      stopCam();
      const blob = await new Promise(res => c.toBlob(res, "image/jpeg", 0.92));
      try {
        const d = await uploadFs(blob, "webcam", "webcam_self.jpg");
        fsState.sourcePath = d.path; fsState.sourceName = "webcam_self.jpg"; fsState.sourceUrl = d.url + "?t=" + encodeURIComponent(TOKEN);
        fsState.sourceKind = "webcam"; fsState.consent = true; fsState.previewUrl = "";
        renderMedia();
      } catch (err) { $("#fsMsg").innerHTML = `<div class="md-err">${esc(err.message || err)}</div>`; }
    };

    function fsPayload() {
      return {
        source_path: fsState.sourcePath, source_name: fsState.sourceName, source_kind: fsState.sourceKind,
        target_path: fsState.targetPath, target_name: fsState.targetName,
        consent_confirmed: fsState.sourceKind === "webcam" ? true : !!fsState.consent,
        enhance: !!fsState.enhance,
        start_frame: +($("#fsStartFrame")?.value ?? fsState.startFrame ?? 0),
        end_frame: ($("#fsEndFrame")?.value ?? fsState.endFrame ?? "").toString().trim() === "" ? -1 : +($("#fsEndFrame")?.value ?? fsState.endFrame),
        adult_mode: false,
      };
    }

    function showFsErr(d) {
      const err = esc(d.error || d.detail || "Face Swap blocked or failed.");
      let extra = "";
      if (d.needs_safety_install) extra = `<div class="md-actions"><button type="button" class="md-install-safety">Install safety check</button></div><div class="md-safety-status muted small"></div>`;
      else if (d.needs_faceswap_install) extra = `<div class="md-actions"><button type="button" class="primary fs-install-btn" data-enh="0">Install Face Swap</button></div><div class="fs-inst-status muted small"></div>`;
      $("#fsMsg").innerHTML = `<div class="md-err">${err}</div>${extra}`;
      bindSafety(); bindFaceswapInstall();
    }

    if ($("#fsPreviewBtn")) $("#fsPreviewBtn").onclick = async () => {
      $("#fsStatus").textContent = "Checking safety and generating preview…";
      $("#fsMsg").innerHTML = "";
      const r = await fetch("/api/faceswap/preview", {
        method: "POST", headers: { "Content-Type": "application/json", "X-Jiv-Token": TOKEN },
        body: JSON.stringify(fsPayload()),
      });
      const d = await r.json();
      $("#fsStatus").textContent = "";
      if (!r.ok || !d.ok) { showFsErr(d); return; }
      fsState.previewUrl = d.url + "?t=" + encodeURIComponent(TOKEN) + "&v=" + Date.now();
      renderMedia();
    };

    if ($("#fsRunBtn")) $("#fsRunBtn").onclick = async () => {
      $("#fsStatus").textContent = "Checking safety and starting swap…";
      $("#fsMsg").innerHTML = "";
      const r = await fetch("/api/faceswap/run", {
        method: "POST", headers: { "Content-Type": "application/json", "X-Jiv-Token": TOKEN },
        body: JSON.stringify(fsPayload()),
      });
      const d = await r.json();
      if (!r.ok || !d.ok) { $("#fsStatus").textContent = ""; showFsErr(d); return; }
      $("#fsStatus").textContent = `Queued ${d.job.id} (ETA ~${fmtSec(d.job.eta_s)})…`;
      if (medPoll) clearInterval(medPoll);
      medPoll = setInterval(async () => {
        if (!$("#mdQueue")) { clearInterval(medPoll); medPoll = null; return; }
        const j = await api("/api/media/job/" + d.job.id);
        if (j.status === "done" || j.status === "error" || j.status === "discarded") {
          clearInterval(medPoll); medPoll = null;
          await openMedia();
          if (j.status !== "done" && $("#fsMsg")) showFsErr({ error: j.error, needs_safety_install: j.needs_safety_install });
        } else if ($("#fsStatus")) {
          $("#fsStatus").textContent = `Swapping (${j.progress || 0}% · ETA ~${fmtSec(j.eta_s || 0)})…`;
        }
      }, 900);
    };
  }

  async function generateNow() {
    const opt = $("#mdModel") && $("#mdModel").selectedOptions[0];
    const fam = (opt && opt.dataset.fam) || "sd15";
    const body = {
      mode: medState.mode, prompt: ($("#mdPrompt")?.value || "").trim(), negative_prompt: ($("#mdNeg")?.value || "").trim(),
      model: $("#mdModel")?.value || "v1-5-pruned-emaonly.safetensors", family: fam,
      width: +($("#mdW")?.value || 512), height: +($("#mdH")?.value || 512), steps: +($("#mdSteps")?.value || 20),
      seed: +($("#mdSeed")?.value ?? -1), frames: +($("#mdFrames")?.value || 25), fps: +($("#mdFps")?.value || 12),
      input_image: medState.inputPath, adult_mode: !!(medState.status?.adult_enabled && medState.adult), safety_checker: true,
    };
    const r = await fetch("/api/media/generate", { method: "POST", headers: { "Content-Type": "application/json", "X-Jiv-Token": TOKEN }, body: JSON.stringify(body) });
    const d = await r.json();
    if (!r.ok || !d.ok) {
      const err = esc(d.error || d.detail || "Generation blocked or failed.");
      $("#mdMsg").innerHTML = d.needs_safety_install
        ? `<div class="md-err">${err}</div><div class="md-actions"><button type="button" class="md-install-safety">Install safety check</button></div><div class="md-safety-status muted small"></div>`
        : `<div class="md-err">${err}</div>`;
      bindSafety();
      return;
    }
    $("#mdMsg").innerHTML = `<div class="muted">Queued job ${esc(d.job.id)} (seed ${d.job.seed}, ETA ~${fmtSec(d.job.eta_s)})…</div>`;
    if (medPoll) clearInterval(medPoll);
    medPoll = setInterval(async () => {
      if (!$("#mdQueue")) { clearInterval(medPoll); medPoll = null; return; }
      const j = await api("/api/media/job/" + d.job.id);
      if (j.status === "done" || j.status === "error" || j.status === "discarded") {
        clearInterval(medPoll); medPoll = null;
        await openMedia();
        if (j.needs_safety_install && $("#mdMsg")) {
          $("#mdMsg").innerHTML = safetyNotice(j.error);
          bindSafety();
        }
      } else {
        $("#mdMsg").innerHTML = `<div class="muted">Job ${esc(j.id)}: ${esc(j.status)} (${j.progress || 0}%)…</div>`;
      }
    }, 1000);
  }

  window.addEventListener("load", () => {
    const b1 = document.getElementById("openSetupCenter"); if (b1) b1.onclick = () => openSetupCenter();
    const b2 = document.getElementById("openMedia"); if (b2) b2.onclick = () => openMedia();
    if (location.hash === "#setup") setTimeout(() => openSetupCenter(), 900);
  });
})();
