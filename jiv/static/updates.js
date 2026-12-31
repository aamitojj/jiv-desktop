// Updates page + self-update chat card
const fmtTime = t => new Date(t * 1000).toLocaleString();

function updateCard(host, meta, opts = {}) {
  const m = meta.manifest || {};
  const box = document.createElement("div"); box.className = "upd-card"; box.dataset.id = meta.id;
  const diff = meta.diff || [];
  const sigTag = !meta.ok ? `<span class="tag bad">✗ Invalid</span>` : meta.signed ? `<span class="tag good">🔏 ${esc(meta.label)}</span>` : `<span class="tag warn">⚠ ${esc(meta.label || "Unsigned – created locally")}</span>`;
  const origin = { self: "written by Jiv", upload: "added from a file", github: "from GitHub" }[meta.origin] || meta.origin;
  box.innerHTML = `<div class="upd-head"><div><b>${esc(meta.title || m.name || "Update")}</b> <span class="badge">v${esc(m.version || "?")}</span> ${sigTag} <span class="muted small">${esc(origin)}${meta.applied ? " · applied" : ""}</span></div></div>
    ${meta.ok ? "" : `<div class="err">${esc(meta.error)}</div>`}
    ${m.changelog ? `<div class="md upd-log">${md(m.changelog)}</div>` : ""}
    ${(meta.checks || []).length ? `<div class="upd-checks">${meta.checks.map(c => `<details class="chk ${c.ok ? "ok" : "bad"}"><summary>${c.ok ? "✅" : "❌"} ${esc(c.name)}${c.seconds ? ` <span class="muted">(${c.seconds}s)</span>` : ""}</summary>${c.output ? `<pre>${esc(c.output)}</pre>` : ""}</details>`).join("")}</div>` : ""}
    ${(m.requirements || []).length ? `<div class="upd-reqs">📦 Also installs Python packages into Jiv's own Python: ${m.requirements.map(r => `<code>${esc(r)}</code>`).join(" ")}</div>` : ""}
    ${diff.length ? `<div class="upd-files"><div class="muted small">${diff.length} file(s):</div>${diff.map(f => `<details class="fdiff"><summary><span class="act ${f.action}">${f.action}</span> <code>${esc(f.path)}</code> <span class="plus">+${f.added}</span> <span class="minus">−${f.removed}</span>${f.core ? ' <span class="tag warn">core</span>' : ""}</summary><pre class="diff">${colorDiff(f.diff)}</pre></details>`).join("")}</div>` : ""}
    ${meta.touches_core && meta.touches_core.length && !meta.signed ? `<label class="hstack adv"><input type="checkbox" class="advanced" style="width:auto"> Advanced: allow this unsigned update to change the updater / permission core (${esc(meta.touches_core.join(", "))})</label>` : ""}
    ${meta.origin === "self" && meta.checks_ok === false ? `<label class="hstack adv"><input type="checkbox" class="advanced" style="width:auto"> Advanced: apply even though checks failed</label>` : ""}
    <div class="upd-perm"></div>
    <div class="hstack upd-btns">${meta.ok && !meta.applied ? '<button class="primary" data-upd-apply>Apply update…</button>' : ""}${opts.inChat ? '<button data-upd-open>Open in Updates</button>' : ""}${!meta.applied ? '<button class="ghost" data-upd-discard>Discard</button>' : ""}</div>`;
  host.append(box);
  const btn = box.querySelector("[data-upd-apply]");
  if (btn) btn.onclick = async () => {
    const adv = box.querySelector(".advanced")?.checked || false;
    const exact = `Install Jiv ${m.version} (${meta.signed ? "signed" : "UNSIGNED, created locally"})\n` +
      `• back up the app folder to <data>/backups first\n${(m.requirements || []).length ? "• pip install " + m.requirements.join(" ") + " into Jiv's Python\n" : ""}• ${diff.map(f => f.action + " " + f.path).join("\n• ")}\n• restart Jiv; auto-rollback if it isn't healthy within 30s\n(your settings, chats, agents and models are not touched)`;
    const ok = await askPermission(box.querySelector(".upd-perm"), "Apply this update to Jiv", exact, "apply_update", { id: meta.id });
    if (!ok) { api("/api/updates/deny/" + meta.id, { method: "POST" }); return; }
    try {
      const r = await api("/api/updates/apply/" + meta.id, { method: "POST", body: { approved: true, advanced: adv } });
      if (r.restarting) restartingOverlay(r.version); else { alert(r.message); openUpdates(); }
    } catch (e) { box.querySelector(".upd-perm").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
  };
  box.querySelector("[data-upd-discard]")?.addEventListener("click", async () => { await api("/api/updates/discard/" + meta.id, { method: "POST" }); box.remove(); });
  box.querySelector("[data-upd-open]")?.addEventListener("click", () => openUpdates(meta.id));
  return box;
}
function colorDiff(t) {
  return esc(t || "").split("\n").map(l => l.startsWith("+") && !l.startsWith("+++") ? `<span class="plus">${l}</span>` : l.startsWith("-") && !l.startsWith("---") ? `<span class="minus">${l}</span>` : l.startsWith("@@") ? `<span class="hunk">${l}</span>` : l).join("\n");
}
function restartingOverlay(version) {
  modal(`<div class="center"><div class="spinner"></div><h2>Updating to ${esc(version)}…</h2><p class="muted">Jiv is restarting. If the new version doesn't start properly within 30 seconds it is rolled back automatically.</p><p id="rsMsg" class="muted"></p></div>`);
  const t0 = Date.now(); let wentDown = false;
  const tick = async () => {
    try {
      const r = await fetch("/health", { cache: "no-store" }); const h = await r.json();
      if (h.version === version || (wentDown && Date.now() - t0 > 4000)) { location.reload(); return; }
    } catch { wentDown = true; $("#rsMsg") && ($("#rsMsg").textContent = "Waiting for Jiv to come back…"); }
    if (Date.now() - t0 < 90000) setTimeout(tick, 1000); else $("#rsMsg").textContent = "Jiv didn't come back. Start it again; your previous version is in Backups.";
  };
  setTimeout(tick, 1500);
}
function installerCard(inst) {
  $("#uInst")?.remove();
  const box = document.createElement("div"); box.className = "upd-card"; box.id = "uInst";
  box.innerHTML = `<div class="upd-head"><b>Full installer for ${esc(inst.version)}</b> <span class="badge">${esc(inst.name)}</span> <span class="muted small">${inst.size ? (inst.size / 1048576).toFixed(1) + " MB" : ""}</span></div>
    <div class="muted">Big updates (for example a new built-in Python) come as a new JivSetup.exe. It installs over this one and keeps your chats, agents and settings.</div>
    <div class="upd-perm"></div><div class="hstack upd-btns"><button class="primary" data-inst>Download & run installer…</button></div>`;
  $("#uStaged").prepend(box);
  box.querySelector("[data-inst]").onclick = async () => {
    const ok = await askPermission(box.querySelector(".upd-perm"), "Run the Jiv installer", `Download ${inst.name} from\n${inst.url}\nback up the app folder, close Jiv and run the installer (Windows may show a SmartScreen warning: More info → Run anyway).`, "run_installer", inst);
    if (!ok) return;
    const permBox = box.querySelector(".upd-perm"); permBox.innerHTML = `<div class="muted">Downloading…</div>`;
    const tick = setInterval(async () => { try { const s = await api("/api/updates/status"); const d = s.download || {}; if (d.state === "downloading") permBox.innerHTML = progressHtml(d); } catch { } }, 800);
    try { const r = await api("/api/updates/installer", { method: "POST", body: { approved: true } }); clearInterval(tick); box.querySelector(".upd-perm").innerHTML = `<div class="muted">${esc(r.message)}</div>`; }
    catch (e) { box.querySelector(".upd-perm").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
  };
  return box;
}

// ---------------------------------------------------------------- 1.8.1 automatic update checking UI
const UPD = { s: null, last: 0, timer: null };
const fmtBytes = n => n >= 1048576 ? (n / 1048576).toFixed(1) + " MB" : n >= 1024 ? Math.round(n / 1024) + " KB" : (n || 0) + " B";
function ago(t) {
  if (!t) return "never";
  const d = Math.max(0, Date.now() / 1000 - t);
  const rel = d < 60 ? "just now" : d < 3600 ? Math.round(d / 60) + " min ago" : d < 86400 ? Math.round(d / 3600) + " h ago" : Math.round(d / 86400) + " d ago";
  return `${rel} (${new Date(t * 1000).toLocaleString([], { dateStyle: "medium", timeStyle: "short" })})`;
}
function inFuture(t) {
  const d = t - Date.now() / 1000; if (d <= 5) return "any moment";
  return d < 3600 ? "in " + Math.ceil(d / 60) + " min" : "in " + (d / 3600).toFixed(d < 36000 ? 1 : 0) + " h";
}
function progressHtml(d) {
  const pct = Math.max(0, Math.min(100, d.pct || 0));
  return `<div class="upd-prog"><div class="bar"><span style="width:${pct}%"></span></div>
    <div class="muted small mono">${esc(d.name || "")} · ${pct.toFixed(0)}% · ${fmtBytes(d.done)}${d.total ? " / " + fmtBytes(d.total) : ""}${d.speed ? " · " + fmtBytes(d.speed) + "/s" : ""}${d.sha256_known ? " · SHA-256 will be verified" : ""}</div></div>`;
}
function updHudHtml(s) {
  const dl = s.download || {};
  let state, cls;
  if (s.checking) { state = "CHECKING GITHUB…"; cls = "busy"; }
  else if (dl.state === "downloading") { state = `DOWNLOADING ${esc(s.latest)}`; cls = "busy"; }
  else if (dl.state === "installing") { state = `INSTALLING ${esc(s.latest)}…`; cls = "busy"; }
  else if (dl.state === "installed") { state = `INSTALLED v${esc(s.latest)} · RESTART JIV TO FINISH`; cls = "ok"; }
  else if (s.available) { state = `UPDATE AVAILABLE · v${esc(s.latest)}${s.prerelease ? " (beta)" : ""}${s.skipped ? " · SKIPPED" : ""}`; cls = "new"; }
  else if (s.last_error && !s.latest) { state = "CHECK FAILED"; cls = "bad"; }
  else if (s.latest) { state = "UP TO DATE"; cls = "ok"; }
  else { state = "NOT CHECKED YET"; cls = ""; }
  const err = s.last_error;
  const meta = [
    `Installed <b>v${esc(s.current)}</b>`, `Channel <b>${esc(s.channel.toUpperCase())}</b>`,
    `Last checked <b>${esc(ago(s.last_checked))}</b>`,
    s.source ? `Source <b>${esc(s.source)}</b> · <code>${esc(s.repo)}</code>` : `Repo <code>${esc(s.repo)}</code>`,
    s.auto_check ? `Next automatic check <b>${esc(inFuture(s.next_check))}</b> (every ${s.interval_hours} h)` : `Automatic checks <b>OFF</b>`].join(" &nbsp;·&nbsp; ");
  const showErr = err && (!s.last_ok);
  const canUpdate = s.available && !["downloading", "installing", "installed"].includes(dl.state);
  const needInst = s.needs_installer;
  return `<div class="upd-hud ${cls}">
    <div class="upd-state">${icon(cls === "bad" ? "warn" : cls === "ok" ? "check" : cls === "new" ? "up" : "refresh")} <span>${state}</span></div>
    <div class="upd-meta small">${meta}</div>
    ${s.warning ? `<div class="notice">${icon("warn")} ${esc(s.warning)}</div>` : ""}
    ${showErr ? `<div class="err upd-err"><b>${esc(err.message)}</b>${err.hint && err.hint !== err.message ? `<div class="small">${esc(err.hint)}</div>` : ""}${err.detail ? `<div class="small muted mono">${esc(String(err.detail).slice(0, 160))}</div>` : ""}</div>` : ""}
    ${dl.state === "error" ? `<div class="err upd-err"><b>${esc(dl.message || "Download failed")}</b>${dl.retryable ? '<div class="small">You can press <b>Update now</b> to resume where it stopped.</div>' : ""}</div>` : ""}
    ${dl.state === "downloading" ? progressHtml(dl) : ""}
    ${dl.state === "installing" ? `<div class="notice">Verified. Backing up and installing — Jiv will restart by itself${(dl.apply || {}).message ? "" : ""}…</div>` : ""}
    ${dl.apply && !dl.apply.restarting && dl.apply.message ? `<div class="notice ok-note">${esc(dl.apply.message)}</div>` : ""}
    <div class="hstack upd-btns">
      <button class="primary" id="uCheck" ${s.checking ? "disabled" : ""}>${icon("refresh")} Check now</button>
      ${canUpdate && !needInst ? `<button class="primary pulse" id="uNow">${icon("up")} Update now → v${esc(s.latest)}</button>` : ""}
      ${canUpdate && needInst ? `<button class="primary" id="uInstNow">${icon("down")} Get installer for v${esc(s.latest)}</button>` : ""}
      ${canUpdate && !s.skipped ? `<button class="ghost" id="uSkip">${icon("ban")} Skip this version</button>` : ""}
      ${s.available && s.skipped ? `<button class="ghost" id="uUnskip">${icon("undo")} Undo skip</button>` : ""}
      <label class="filebtn"><input type="file" id="uFile" accept=".jivupdate,.zip" hidden><span class="btnlike">${icon("box")} Install update file…</span></label>
      <span id="uMsg" class="muted"></span></div>
    ${canUpdate && !needInst ? `<div class="muted small">One click: downloads in the background, checks the Jiv signature and SHA-256, backs up the app, installs and restarts — and rolls back by itself if the new version doesn't start.</div>` : ""}
    ${needInst && s.available ? `<div class="muted small">This version needs the full installer${s.min_version ? ` (it requires an installed Jiv ${esc(s.min_version)}+)` : s.package ? "" : " (the release has no update package)"}.</div>` : ""}
    ${s.available ? `<div class="upd-notes"><div class="small muted">RELEASE NOTES · v${esc(s.latest)} · <a href="${esc(s.url)}" target="_blank" rel="noopener">view on GitHub</a></div>${s.notes ? `<div class="md">${md(s.notes)}</div>` : `<div class="muted small">The release notes couldn't be loaded (GitHub's API is unavailable right now). Open the link above to read them.</div>`}</div>` : ""}
  </div>`;
}
function updStatusPoll() {
  clearInterval(UPD.timer);
  UPD.timer = setInterval(async () => {
    if (!$("#uPanel")) { clearInterval(UPD.timer); return; }
    try { const s = await api("/api/updates/status"); updRender(s); } catch { }
  }, 1000);
}
function updRender(s) {
  UPD.s = s; renderUpdBadge(s);
  const p = $("#uPanel"); if (!p) return;
  if (s.download && s.download.state === "installing" && s.download.apply && s.download.apply.restarting && !UPD.restarting) { UPD.restarting = true; clearInterval(UPD.timer); restartingOverlay(s.download.apply.version || s.latest); return; }
  const msg = $("#uMsg")?.textContent || ""; const sig = JSON.stringify([s.checking, s.last_checked, s.available, s.skipped, s.download, s.last_error, Math.floor(Date.now() / 30000)]);
  if (p.dataset.sig === sig) return; p.dataset.sig = sig;
  p.innerHTML = updHudHtml(s); const m = $("#uMsg"); if (m) m.textContent = msg; updWire(s);
}
function updWire(s) {
  const host = $("#uStaged");
  $("#uCheck").onclick = async () => {
    $("#uCheck").disabled = true; $("#uMsg").textContent = "Checking…";
    try { const r = await api("/api/updates/check", { method: "POST", body: { download: false } }); await pollUpdates(true); updRender(r.check || UPD.s); }
    catch (e) { $("#uMsg").textContent = e.message; }
  };
  const now = $("#uNow");
  if (now) now.onclick = async () => {
    now.disabled = true;
    try { await api("/api/updates/download", { method: "POST", body: { kind: "package", then_apply: true, approved: true } }); $("#uMsg").textContent = "Starting…"; updRender(await api("/api/updates/status")); }
    catch (e) { $("#uMsg").textContent = e.message; now.disabled = false; }
  };
  const ib = $("#uInstNow");
  if (ib) ib.onclick = () => { const i = s.installer; if (i) installerCard({ name: i.name, url: i.url, size: i.size, version: s.latest }).scrollIntoView(); else $("#uMsg").textContent = "This release has no installer."; };
  $("#uSkip")?.addEventListener("click", async () => { updRender(await api("/api/updates/skip", { method: "POST", body: { version: s.latest } })); });
  $("#uUnskip")?.addEventListener("click", async () => { updRender(await api("/api/updates/skip", { method: "POST", body: { version: "" } })); });
  $("#uFile").onchange = async e => {
    const f = e.target.files[0]; if (!f) return; $("#uMsg").textContent = "Verifying " + f.name + "…";
    const r = await fetch("/api/updates/upload", { method: "POST", headers: { "X-Jiv-Token": TOKEN, "Content-Type": "application/octet-stream", "X-Filename": f.name }, body: f });
    const meta = await r.json(); if (!r.ok) { $("#uMsg").textContent = meta.detail || "Upload failed"; return; }
    $("#uMsg").textContent = meta.ok ? "Verified ✓ — review and apply below." : "This file can't be installed.";
    host.querySelector(".muted")?.remove(); updateCard(host, meta).scrollIntoView();
  };
}

// badge on the sidebar's Updates button + toast + optional desktop notification
function renderUpdBadge(s) {
  const b = $("#updBadge"); if (!b) return;
  const dl = s.download || {};
  const on = s.notify || dl.state === "downloading";
  b.className = on ? "ubadge" : s.stale ? "ubadge warn" : "hidden";
  b.textContent = dl.state === "downloading" ? Math.round(dl.pct || 0) + "%" : s.notify ? "NEW" : s.stale ? "!" : "";
  b.title = s.notify ? `Update ${s.latest} available` : s.stale ? "Automatic update checks have been failing – open Updates" : "";
}
function toast(html, { ms = 0, cls = "" } = {}) {
  let host = $("#toasts"); if (!host) { host = document.createElement("div"); host.id = "toasts"; document.body.append(host); }
  const t = document.createElement("div"); t.className = "toast " + cls; t.setAttribute("role", "status");
  t.innerHTML = `<button class="icon toast-x" aria-label="Dismiss">${icon("x")}</button>${html}`; host.append(t);
  t.querySelector(".toast-x").onclick = () => t.remove(); if (ms) setTimeout(() => t.remove(), ms); return t;
}
function updToast(s) {
  if (!s.notify) return;
  let seen = ""; try { seen = localStorage.getItem("jiv_upd_seen") || ""; } catch { }
  if (seen === s.latest) return; try { localStorage.setItem("jiv_upd_seen", s.latest); } catch { }
  const first = (s.notes || "").split("\n").map(x => x.replace(/^[#*\-\s]+/, "").trim()).find(x => x && !/^what's changed/i.test(x)) || "";
  const t = toast(`<div class="toast-title">${icon("up")} UPDATE AVAILABLE</div><div><b>Jiv ${esc(s.latest)}</b>${s.prerelease ? ' <span class="tag warn">beta</span>' : ""} is ready${first ? ` — <span class="muted">${esc(first.slice(0, 90))}</span>` : ""}</div>
    <div class="hstack toast-btns"><button class="primary" data-v>View &amp; update</button><button class="ghost" data-s>Skip this version</button><button class="ghost" data-l>Later</button></div>`);
  t.querySelector("[data-v]").onclick = () => { t.remove(); openUpdates(); };
  t.querySelector("[data-s]").onclick = async () => { t.remove(); try { renderUpdBadge(await api("/api/updates/skip", { method: "POST", body: { version: s.latest } })); } catch { } };
  t.querySelector("[data-l]").onclick = () => t.remove();
  if (s.notify_desktop && "Notification" in window && Notification.permission === "granted") {
    try { const n = new Notification("Jiv update available", { body: `Version ${s.latest} is ready.${first ? " " + first.slice(0, 100) : ""}`, tag: "jiv-update" }); n.onclick = () => { window.focus(); openUpdates(); n.close(); }; } catch { }
  }
}
async function pollUpdates(force) {
  if (!force && Date.now() - UPD.last < 15000) return;
  UPD.last = Date.now();
  try { const s = await api("/api/updates/status"); UPD.s = s; renderUpdBadge(s); updToast(s); return s; } catch { }
}
setTimeout(() => pollUpdates(true), 2500); setTimeout(() => pollUpdates(true), 12000); setInterval(() => pollUpdates(true), 60000);

async function openUpdates(focusId) {
  const u = await api("/api/updates");
  const st = u.state || {}; const c = u.check;
  const stateMsg = st.status === "rolled_back" ? `<div class="err">${icon("undo")} ${esc(st.message)}</div>` : st.status === "ok" && st.message ? `<div class="notice ok-note">${icon("check")} ${esc(st.message)}</div>` : st.status === "failed" ? `<div class="err">${esc(st.message)}</div>` : "";
  const hrs = [[1, "every hour"], [3, "every 3 hours"], [6, "every 6 hours (default)"], [12, "every 12 hours"], [24, "daily"], [72, "every 3 days"], [168, "weekly"]];
  modal(`<div class="wiz-head"><h2>${icon("up")} About &amp; Updates</h2><button class="icon" data-close="1">${icon("x")}</button></div>
   <div class="jiv-about-card"><div class="jlogo3d-slot" data-logo3d="about" data-size="56"><img class="jlogo3d-fallback" src="/static/icon-ivory.png" alt=""></div><div class="about-meta"><b>Jiv Desktop v${esc(u.version)}</b><span>Local-first AI assistant · Live 3D hardware-accelerated emblems &amp; icons</span></div></div>
   <div class="statusline">Installed version <b>${esc(u.version)}</b>${u.layout && u.layout.installed ? ` <span class="muted small">· installed app in ${esc(u.layout.root)}</span>` : ""}${u.frozen ? ' <span class="tag warn">packaged .exe/.app – updates need a rebuild</span>' : ""}${!u.restart_supported && !u.frozen ? ' <span class="muted small">(restart manually after updating)</span>' : ""}</div>
   ${stateMsg}${u.notice && u.notice.message ? `<div class="notice">${icon("bell")} ${esc(u.notice.message)}</div>` : ""}
   <div id="uPanel"></div>
   <details class="usrc"><summary>${icon("gear")} Update settings <span class="muted small">· ${c.auto_check ? `auto-check every ${c.interval_hours} h` : "auto-check off"} · ${esc(c.channel)} channel</span></summary>
     <div class="row"><label>Automatic checks</label><label class="hstack"><input type="checkbox" id="uAutoCheck" style="width:auto" ${c.auto_check ? "checked" : ""}> Check for updates in the background (a few seconds after Jiv starts, then on this schedule)</label></div>
     <div class="row"><label>How often</label><select id="uHours">${hrs.map(([h, l]) => `<option value="${h}" ${Math.abs(c.interval_hours - h) < 0.01 ? "selected" : ""}>${l}</option>`).join("")}${hrs.some(([h]) => Math.abs(c.interval_hours - h) < 0.01) ? "" : `<option value="${c.interval_hours}" selected>every ${c.interval_hours} h</option>`}</select></div>
     <div class="row"><label>Channel</label><select id="uChan"><option value="stable" ${c.channel === "stable" ? "selected" : ""}>Stable (recommended)</option><option value="beta" ${c.channel === "beta" ? "selected" : ""}>Beta – also test pre-releases</option></select></div>
     <div class="row"><label>Notifications</label><label class="hstack"><input type="checkbox" id="uDesk" style="width:auto" ${c.notify_desktop ? "checked" : ""}> Also show a desktop notification when an update is found (your browser asks once)</label></div>
     <div class="row"><label>GitHub repo</label><input id="uRepo" placeholder="${esc(u.default_repo || "owner/repo")} (leave empty for the official repo)" value="${esc(u.repo_is_default ? "" : (u.repo || ""))}"></div>
     <div class="row"><label>Proxy</label><input id="uProxy" placeholder="empty = use this PC's proxy settings; or http://host:port" value="${esc(c.proxy || "")}"></div>
     <div class="row"><label>Install</label><label class="hstack"><input type="checkbox" id="uAuto" style="width:auto" ${u.auto_install_signed ? "checked" : ""}> Auto-install <b>signed</b> updates when Jiv is idle (off by default; otherwise you press Update now)</label></div>
     <div class="hstack" style="justify-content:flex-end"><span id="uSaveMsg" class="muted"></span><button id="uSaveSrc">Save settings</button></div></details>
   <h3>Ready to install</h3><div id="uStaged">${u.staged.filter(s => !s.applied).length ? "" : '<div class="muted">Nothing waiting. Press Check now, add a file, or ask Jiv to write one ("add a feature that…").</div>'}</div>
   <h3>Backups</h3>
   <div id="uPerm"></div>
   <table class="audit"><tr><th>Version</th><th>Created</th><th>Reason</th><th></th></tr>${u.backups.map((b, i) => `<tr><td><b>${esc(b.version)}</b></td><td>${fmtTime(b.created)}</td><td>${esc(b.reason)}</td><td><button data-rb="${esc(b.name)}" data-rbv="${esc(b.version)}" ${i === 0 ? 'class="primary"' : ""}>${i === 0 ? "↩ Roll back to previous version" : "Restore"}</button></td></tr>`).join("") || '<tr><td colspan="4" class="muted">No backups yet — one is made automatically before every update.</td></tr>'}</table>`);
  $("#modalCard").classList.add("wide");
  UPD.restarting = false; updRender(c); updStatusPoll();
  const host = $("#uStaged");
  for (const s of u.staged.filter(s => !s.applied)) { const full = await api("/api/updates/staged/" + s.id).catch(() => s); const cd = updateCard(host, full); if (s.id === focusId) cd.scrollIntoView(); }
  if (u.installer && u.installer.url && u.installer.version && u.installer.version !== u.version) installerCard(u.installer);
  $("#uDesk").onchange = e => { if (e.target.checked && "Notification" in window && Notification.permission === "default") Notification.requestPermission(); };
  $("#uSaveSrc").onclick = async () => {
    try {
      await api("/api/updates/settings", { method: "POST", body: { update_repo: $("#uRepo").value, auto_install_signed: $("#uAuto").checked, update_auto_check: $("#uAutoCheck").checked,
        update_check_hours: +$("#uHours").value, update_channel: $("#uChan").value, update_notify_desktop: $("#uDesk").checked, update_proxy: $("#uProxy").value } });
      $("#uSaveMsg").textContent = "Saved — checking…"; await api("/api/updates/check", { method: "POST", body: { download: false } }); await pollUpdates(true); openUpdates();
    } catch (e) { $("#uSaveMsg").textContent = e.message; }
  };
  document.querySelectorAll("[data-rb]").forEach(b => b.onclick = async () => {
    const ok = await askPermission($("#uPerm"), "Roll back Jiv", `Restore version ${b.dataset.rbv} from backup ${b.dataset.rb}\n(the current version is backed up first; settings, chats and models are untouched)\nthen restart Jiv`, "rollback", { backup: b.dataset.rb });
    if (!ok) return;
    try { const r = await api("/api/updates/rollback", { method: "POST", body: { approved: true, backup: b.dataset.rb } }); if (r.restarting) restartingOverlay(r.version); else { alert("Rolled back. Restart Jiv to finish."); openUpdates(); } }
    catch (e) { alert(e.message); }
  });
}
