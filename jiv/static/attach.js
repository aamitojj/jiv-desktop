// Chat attachments (1.19.0): multi-file picker, drag & drop, paste, red 3D type icons, parse status & encrypted file unlock.
const ATT = { list: [] };  // {key, name, size, status: uploading|ready|needs_password|error, meta, error}
const KIND_ICON_NAME = {
  archive: "box", pdf: "file", docx: "file", doc: "file", odt: "file", rtf: "file", epub: "file",
  xlsx: "chart", xls: "chart", ods: "chart", pptx: "cube", odp: "cube",
  eml: "chat", msg: "chat", audio: "mic", video: "mic", image: "image", text: "code", binary: "chip"
};
function fmtSize(n) { return n < 1024 ? n + " B" : n < 1048576 ? (n / 1024).toFixed(0) + " KB" : (n / 1048576).toFixed(1) + " MB"; }
function rawUrl(id) { return `/api/uploads/${id}/raw?t=${encodeURIComponent(TOKEN)}`; }
function typeIconHtml(kind) {
  const name = KIND_ICON_NAME[kind] || "file";
  return `<span class="ic"><svg class="jic"><use href="#i-${name}"/></svg></span>`;
}
function chipHtml(a, removable) {
  const m = a.meta || a; const kind = m.kind || "binary";
  const st = a.status === "uploading" ? "uploading" : (m.needs_password ? "needs_password" : (a.status || m.status || "ready"));
  const thumb = kind === "image" && m.id ? `<img src="${rawUrl(m.id)}" alt="">` : typeIconHtml(kind);
  let sub = "";
  if (st === "uploading") sub = "parsing…";
  else if (st === "error") sub = esc(a.error || m.error || "failed");
  else if (st === "needs_password") sub = "locked · password needed";
  else if (m.error && !m.chars) sub = "⚠ " + esc(m.error);
  else if (kind === "image") {
    const dims = m.image_info && m.image_info.width ? `${m.image_info.width}×${m.image_info.height}` : "image";
    const ocr = m.ocr_text ? " · OCR ready" : "";
    sub = m.vision === false ? `${dims}${ocr} · no vision model` : `${dims}${ocr}`;
  } else {
    const parts = [fmtSize(m.size || 0)];
    if (m.archive_files != null) parts.push(`${m.archive_files} files`);
    if (m.language) parts.push(m.language);
    if (m.chars != null) parts.push(Number(m.chars).toLocaleString() + " chars");
    if (m.chunk_count > 0) parts.push(`${m.chunk_count} chunks`);
    sub = parts.join(" · ");
  }
  const pwdRow = removable && st === "needs_password" && m.id
    ? `<div class="att-pwd"><input type="password" placeholder="Password…" data-pwdin="${a.key}" aria-label="Archive or PDF password"><button type="button" class="primary" data-unlock="${a.key}">Unlock</button></div>` : "";
  const cls = `chip-att ${st === "needs_password" ? "needs-password" : st} ${m.error && !m.needs_password ? "warn" : ""}`;
  return `<div class="${cls}" title="${esc(m.summary || m.name || a.name)}">${thumb}<div class="ct"><b>${esc(m.name || a.name)}</b><small>${sub}</small>${pwdRow}</div>${removable ? `<button type="button" class="x" data-rmatt="${a.key}" title="Remove">✕</button>` : ""}</div>`;
}
function renderChips() {
  const box = $("#attachChips"); box.classList.toggle("hidden", !ATT.list.length);
  box.innerHTML = ATT.list.map(a => chipHtml(a, true)).join("");
  const vis = ATT.list.find(a => a.meta && a.meta.kind === "image" && a.meta.vision === false);
  if (vis) box.insertAdjacentHTML("beforeend", `<div class="att-tip"><svg class="jic"><use href="#i-image"/></svg> The current model can't see images directly. Install a local vision model such as <b>qwen2.5vl:3b</b> or <b>llava:7b</b> in Models / Model Finder, then pick it in Settings.</div>`);
  if (window.jivIcons && window.jivIcons.apply) window.jivIcons.apply(box);
}
async function addFiles(files) {
  for (const f of files) {
    if (ATT.list.length >= 10) { alert("Up to 10 files per message."); break; }
    const a = { key: Math.random().toString(36).slice(2), name: f.name || "pasted-file", size: f.size, status: "uploading" };
    ATT.list.push(a); renderChips();
    try {
      const r = await fetch("/api/uploads", { method: "POST", headers: { "X-Jiv-Token": TOKEN, "Content-Type": "application/octet-stream", "X-Filename": encodeURIComponent(a.name) }, body: f });
      const j = await r.json(); if (!r.ok) throw new Error(j.detail || j.error || r.statusText);
      a.meta = j; a.status = j.needs_password ? "needs_password" : "ready";
    } catch (e) { a.status = "error"; a.error = e.message; }
    renderChips();
  }
}
async function unlockAttachment(key) {
  const a = ATT.list.find(x => x.key === key);
  if (!a || !a.meta || !a.meta.id) return;
  const inp = document.querySelector(`[data-pwdin="${key}"]`);
  const pwd = inp ? inp.value : "";
  if (!pwd) return;
  a.status = "uploading"; renderChips();
  try {
    const r = await fetch(`/api/uploads/${a.meta.id}/unlock`, { method: "POST", headers: { "X-Jiv-Token": TOKEN, "Content-Type": "application/json" }, body: JSON.stringify({ password: pwd }) });
    const j = await r.json(); if (!r.ok) throw new Error(j.detail || j.error || r.statusText);
    a.meta = j; a.status = j.needs_password ? "needs_password" : "ready";
  } catch (e) { a.status = "error"; a.error = e.message; }
  renderChips();
}
function takeAttachments() {
  const ready = ATT.list.filter(a => a.status === "ready"); ATT.list = []; renderChips();
  return ready.map(a => a.meta);
}
function attachmentsBusy() { return ATT.list.some(a => a.status === "uploading"); }
function attachmentsHtml(metas) {
  if (!metas || !metas.length) return "";
  return `<div class="msg-atts">${metas.map(m => m.kind === "image" && m.id ? `<a class="img-att" href="${rawUrl(m.id)}" target="_blank" rel="noopener"><img src="${rawUrl(m.id)}" alt="${esc(m.name)}"></a>` : chipHtml({ meta: m, status: m.needs_password ? "needs_password" : "ready" }, false)).join("")}</div>`;
}
document.addEventListener("click", e => {
  const origin = e.target instanceof Element ? e.target : (e.target && e.target.parentElement);
  if (!origin) return;
  const rm = origin.closest("[data-rmatt]");
  const k = rm && rm.dataset.rmatt;
  if (k) { ATT.list = ATT.list.filter(a => a.key !== k); renderChips(); return; }
  const un = origin.closest("[data-unlock]");
  const uk = un && un.dataset.unlock;
  if (uk) unlockAttachment(uk);
});
document.addEventListener("keydown", e => {
  if (e.key === "Enter" && e.target && e.target.dataset && e.target.dataset.pwdin) {
    e.preventDefault(); unlockAttachment(e.target.dataset.pwdin);
  }
});
document.addEventListener("DOMContentLoaded", () => {
  $("#attachBtn").onclick = () => $("#attachInput").click();
  $("#attachInput").onchange = e => { addFiles([...e.target.files]); e.target.value = ""; };
  let depth = 0; const dz = $("#dropZone");
  const hasFiles = e => [...(e.dataTransfer?.types || [])].includes("Files");
  window.addEventListener("dragenter", e => { if (!hasFiles(e)) return; depth++; dz.classList.remove("hidden"); e.preventDefault(); });
  window.addEventListener("dragover", e => { if (hasFiles(e)) e.preventDefault(); });
  window.addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; dz.classList.add("hidden"); } });
  window.addEventListener("drop", e => { if (!hasFiles(e)) return; e.preventDefault(); depth = 0; dz.classList.add("hidden"); addFiles([...e.dataTransfer.files]); });
  $("#input").addEventListener("paste", e => {
    const files = [...(e.clipboardData?.files || [])];
    if (files.length) { e.preventDefault(); addFiles(files.map((f, i) => f.name && f.name !== "image.png" ? f : new File([f], `pasted-${Date.now()}-${i}.${(f.type.split("/")[1] || "png").replace("jpeg", "jpg")}`, { type: f.type }))); }
  });
});
