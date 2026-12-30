// Jiv 1.10.0: Settings -> Colibri panel (detect / test / use, setup guide, optional start, hardware heads-up, GPU devices).
const CB = { st: null, gpu: null };

function cbGpuRows(gpus) {
  if (!gpus || !gpus.length) return `<div class="muted small">No GPU detected. Models run on the CPU.</div>`;
  return `<table class="pr-tbl cb-gpus"><tr><th>GPU</th><th>Vendor</th><th>Memory</th><th>Backends</th></tr>${gpus.map(g => `<tr><td>${esc(g.name)}</td><td>${esc(g.vendor)}</td>
    <td>${g.integrated ? "integrated, shared system memory" : "dedicated"}${g.mem_gb ? " · " + esc(String(g.mem_gb)) + " GB" : ""}</td><td>${esc((g.backends || []).join(", ") || "none")}</td></tr>`).join("")}</table>`;
}

function cbHeadsUp(hw, hidden) {
  if (!hw) return "";
  const items = (hw.heads_up || []).map(h => `<li><b>${esc(h.text)}</b><br><span class="muted">${esc(h.suggestion)}</span></li>`).join("");
  const facts = `Detected on this computer: ${esc(String(hw.ram_gb))} GB RAM, ${esc(String(hw.vram_gb))} GB dedicated VRAM (${esc(String(hw.combined_gb))} GB combined), ${esc(String(hw.disk_free_gb))} GB free on ${esc(hw.disk_path || "the disk")}, drive: ${esc(hw.disk_kind === "unknown" ? "type not detected" : hw.disk_kind.toUpperCase() + (hw.disk_bus ? " (" + hw.disk_bus + ")" : ""))}.`;
  if (hidden) return `<div class="muted small">${facts} <button class="ghost small" id="cbShowHw">Show hardware heads-up again</button></div>`;
  return `<div class="cb-hw ${hw.level}" id="cbHw"><div><b>${icon("chip")} Hardware heads-up (information only, nothing is blocked)</b></div>
    <div class="small">${facts}</div>
    <div class="small">Compared with Colibri's figures for: <b>${esc(hw.requirements.label)}</b>. ${esc(hw.summary)}</div>
    ${items ? `<ul class="cb-list">${items}</ul>` : ""}
    <label class="hstack small"><input type="checkbox" id="cbHideHw" style="width:auto"> Don't show this heads-up again</label></div>`;
}

function cbPlanLine(name, p) {
  if (!p) return "";
  return `<div class="cb-plan"><b>${esc(name)}</b>: ${esc(p.summary || "")}${p.command ? ` <code>${esc(p.command)}</code>` : ""}
    ${(p.notes || []).map(n => `<div class="muted small">${esc(n)}</div>`).join("")}</div>`;
}

async function colibriSettingsMount() {
  const host = $("#s_colibri"); if (!host) return;
  host.innerHTML = `<div class="muted small">Loading Colibri status…</div>`;
  let st, gpu;
  try { st = await api("/api/colibri/status"); gpu = await api("/api/gpu"); } catch (e) { host.innerHTML = `<div class="err">${esc(e.message)}</div>`; return; }
  CB.st = st; CB.gpu = gpu;
  const best = st.detect.best;
  const found = st.detect.found;
  const statusTxt = best ? (best.state === "ready" ? "Colibri is running" : best.state === "loading" ? "Colibri is running, model still loading" : "Colibri is running but needs its API key") + " at " + best.url
    : "No running Colibri found on the default ports.";
  host.innerHTML = `
  <div class="cb-status ${best ? "on" : ""}" id="cbStatus">${icon("chip")} ${esc(statusTxt)}${st.active ? ' <span class="tag good">IN USE</span>' : ""}</div>
  <div class="row"><label>Colibri URL</label><input id="cbUrl" value="${esc(st.configured_url)}" placeholder="http://127.0.0.1:8000/v1"></div>
  <div class="row"><label>API key <span class="muted">(optional)</span></label><input id="cbKey" type="password" autocomplete="off" placeholder="${st.key_set ? "saved - type to replace" : "only if Colibri was started with an API key"}"></div>
  <div class="row"><label>Model</label><select id="cbModel"><option value="">${best && best.models.length ? "" : "(detect first)"}</option>${(best ? best.models : []).map(m => `<option>${esc(m)}</option>`).join("")}</select></div>
  <div class="row"><label></label><div class="hstack"><button id="cbDetect">${icon("refresh")} Detect</button><button id="cbTest">${icon("bolt")} Test connection</button><button class="primary" id="cbUse">Use Colibri for chat</button>
    ${st.active ? '<button id="cbUnuse">Stop using Colibri</button>' : ""}</div></div>
  <div id="cbFound" class="small">${found.length > 1 ? "Also found: " + found.slice(1).map(f => esc(f.url)).join(", ") : ""}</div>
  <div id="cbMsg" class="small"></div>
  <div class="row"><label>Slow responses</label><div class="hstack"><input id="cbTo" type="number" min="60" max="3600" value="${esc(String(st.timeout || 900))}" style="width:110px"><span class="muted small">seconds Jiv waits for Colibri (it can be slow when streaming from disk)</span></div></div>
  <div class="row"><label>Fallback</label><label class="hstack"><input type="checkbox" id="cbFb" style="width:auto" ${st.fallback ? "checked" : ""}> If another model fails technically, Jiv may fall back to a running Colibri (never after a refusal)</label></div>
  <div class="row"><label></label><button id="cbSave">Save Colibri settings</button></div>
  <div id="cbHwHost">${cbHeadsUp(st.hardware, st.hide_heads_up)}</div>
  <h4 class="cb-h">Graphics devices</h4>
  <div id="cbGpuList">${cbGpuRows(st.hardware.gpu_list)}</div>
  <div class="row"><label>GPU mode</label><select id="cbGpuMode">${[["auto", "Auto"], ["single", "Best single GPU"], ["split", "Split over several GPUs"]].map(([k, l]) => `<option value="${k}" ${gpu.mode === k ? "selected" : ""}>${l}</option>`).join("")}</select></div>
  <div class="row"><label>Devices <span class="muted">(manual)</span></label><div class="hstack" id="cbGpuDevs">${gpu.gpus.map(g => `<label class="hstack small"><input type="checkbox" data-gpudev="${g.id}" style="width:auto" ${gpu.devices.includes(g.id) ? "checked" : ""}> ${esc(g.name)}</label>`).join("") || '<span class="muted small">none</span>'}</div></div>
  <div class="row"><label>Split ratio <span class="muted">(llama.cpp)</span></label><input id="cbRatio" value="${esc(gpu.ratio || "")}" placeholder="e.g. 3,1" style="width:120px"> <span class="muted small">Colibri and Ollama have no ratio setting.</span></div>
  <div class="row"><label></label><div class="hstack"><button id="cbGpuSave">Save GPU choice</button><button id="cbBench">${icon("chart")} Benchmark single GPU vs split</button></div></div>
  <div id="cbPlans">${cbPlanLine("Colibri", gpu.plans.colibri)}${cbPlanLine("Ollama", gpu.plans.ollama)}${cbPlanLine("llama.cpp", gpu.plans.llamacpp)}</div>
  <div class="muted small">${esc(gpu.note)}</div>
  <div id="cbBenchOut"></div>
  <h4 class="cb-h">Setup guide</h4>
  <ol class="cb-list small">${st.guide.steps.map(s => `<li>${esc(s)}</li>`).join("")}</ol>
  <div class="small"><a href="${esc(st.guide.releases)}" target="_blank" rel="noopener">Official Colibri releases on GitHub</a> · ${esc(st.guide.note)}</div>
  <div class="row"><label>Start Colibri</label><div><div class="hstack"><button id="cbStart" ${st.start.can_start ? "" : "disabled"}>${icon("bolt")} Start Colibri</button><span class="muted small" id="cbStartWhy">${esc(st.start.why)}</span></div></div></div>`;

  const msg = t => { const e = $("#cbMsg"); if (e) e.textContent = t; };
  const body = () => ({ url: $("#cbUrl").value.trim(), key: $("#cbKey").value, model: $("#cbModel").value });
  const fillModels = ms => { $("#cbModel").innerHTML = (ms || []).map(m => `<option>${esc(m)}</option>`).join("") || `<option value="">(none listed)</option>`; };
  $("#cbDetect").onclick = async () => {
    msg("Looking for Colibri…");
    try {
      const r = await api("/api/colibri/detect", { method: "POST", body: body() });
      if (r.best) { $("#cbUrl").value = r.best.url; fillModels(r.best.models); msg(`Found Colibri at ${r.best.url} (${r.best.state}). Models: ${r.best.models.join(", ") || "none listed"}.`); }
      else msg("No Colibri found. " + (r.checked.find(c => c.reachable) ? "Something else answers on a checked port." : "Is it running? See the setup guide below."));
      await cbRefreshHw();
    } catch (e) { msg("Detect failed: " + e.message); }
  };
  $("#cbTest").onclick = async () => {
    msg("Testing… (Colibri can take a while to answer)");
    try {
      const r = await api("/api/colibri/test", { method: "POST", body: body() });
      if (r.models && r.models.length) fillModels(r.models);
      msg(r.ok ? `Connected. ${r.model} replied: ${r.reply} (${r.seconds} s)` : "Not connected: " + (r.error || "unknown error"));
    } catch (e) { msg("Test failed: " + e.message); }
  };
  $("#cbUse").onclick = async () => {
    try { await api("/api/colibri/use", { method: "POST", body: body() }); await refresh(); closeModal(); } catch (e) { msg("Could not switch: " + e.message); }
  };
  if ($("#cbUnuse")) $("#cbUnuse").onclick = async () => { msg("Pick another provider in AI connection above and save."); };
  $("#cbSave").onclick = async () => {
    try {
      await api("/api/colibri/settings", { method: "POST", body: { url: $("#cbUrl").value.trim(), key: $("#cbKey").value, timeout: $("#cbTo").value, fallback: $("#cbFb").checked } });
      msg("Saved.");
    } catch (e) { msg("Save failed: " + e.message); }
  };
  const wireHw = () => {
    if ($("#cbHideHw")) $("#cbHideHw").onchange = async e => { await api("/api/colibri/settings", { method: "POST", body: { hide_heads_up: e.target.checked } }); await cbReloadHw(); };
    if ($("#cbShowHw")) $("#cbShowHw").onclick = async () => { await api("/api/colibri/settings", { method: "POST", body: { hide_heads_up: false } }); await cbReloadHw(); };
  };
  const cbReloadHw = async () => {
    const s = await api("/api/colibri/status?model=" + encodeURIComponent($("#cbModel").value || ""));
    $("#cbHwHost").innerHTML = cbHeadsUp(s.hardware, s.hide_heads_up); wireHw();
  };
  const cbRefreshHw = cbReloadHw;
  wireHw();
  $("#cbModel").onchange = cbReloadHw;
  $("#cbGpuSave").onclick = async () => {
    const devs = [...document.querySelectorAll("[data-gpudev]")].filter(x => x.checked).map(x => +x.dataset.gpudev);
    try {
      const g = await api("/api/gpu/settings", { method: "POST", body: { mode: $("#cbGpuMode").value, devices: devs, ratio: $("#cbRatio").value } });
      CB.gpu = g;
      $("#cbPlans").innerHTML = cbPlanLine("Colibri", g.plans.colibri) + cbPlanLine("Ollama", g.plans.ollama) + cbPlanLine("llama.cpp", g.plans.llamacpp);
    } catch (e) { msg("Could not save GPU choice: " + e.message); }
  };
  $("#cbBench").onclick = async () => {
    if (!confirm("The benchmark restarts Colibri several times and can take many minutes. Continue?")) return;
    $("#cbBenchOut").innerHTML = `<div class="muted small"><span class="spinner sm"></span> Benchmarking… Colibri is restarted for each run.</div>`;
    try {
      const r = await api("/api/gpu/benchmark", { method: "POST", body: {} });
      if (!r.ok) { $("#cbBenchOut").innerHTML = `<div class="err small">${esc(r.error)}</div>`; return; }
      $("#cbBenchOut").innerHTML = `<table class="pr-tbl"><tr><th>Run</th><th>Devices</th><th>First token (s)</th><th>Tokens/s (est.)</th></tr>${r.results.map(x => `<tr><td>${esc(x.mode)}</td><td>${esc(x.plan || "")}</td><td>${x.ok ? x.first_token_s : "-"}</td><td>${x.ok ? x.tokens_per_s : esc(x.error || "failed")}</td></tr>`).join("")}</table><div class="small">${esc(r.verdict || "")} ${esc(r.note || "")}</div>`;
    } catch (e) { $("#cbBenchOut").innerHTML = `<div class="err small">${esc(e.message)}</div>`; }
  };
  $("#cbStart").onclick = async () => {
    $("#cbStartWhy").textContent = "Starting…";
    try { const r = await api("/api/colibri/start", { method: "POST", body: {} }); $("#cbStartWhy").textContent = r.ok ? "Start command sent (" + (r.cmd || "") + "). Press Detect in a moment." : (r.why || r.error || "Could not start."); }
    catch (e) { $("#cbStartWhy").textContent = e.message; }
  };
}
