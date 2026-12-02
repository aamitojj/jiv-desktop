// Jiv 1.9.0 Prompts: library + my prompts + Pro improve (original always visible) + compare / A-B (mock models) + per-model tuning
const PR = { tab: "library", lib: null, cat: "All", prof: null, fill: null };
const PR_TASKS = { code: "Code", math: "Maths", facts: "Facts", extract: "JSON extract", summarize: "Summarise", translate: "Translate", trading: "Trading", mcq: "MCQs", creative: "Creative", chat: "Chat" };

async function openPrompts(tab, prefill) {
  PR.tab = tab || PR.tab || "library"; PR.prefill = prefill || null;
  modal(`<div class="wiz-head"><h2>${icon("wand")} Prompts</h2><button class="icon" data-close="1">${icon("x")}</button></div>
   <p class="muted small">Better answers come from better prompts. Browse templates, rewrite a rough prompt (your original always stays visible), compare two prompts on your model, and see how Jiv tunes prompts and settings for it.</p>
   <div class="tabs" id="prTabs"><button data-prtab="library">${icon("file")} Library</button><button data-prtab="mine">${icon("star")} My prompts</button><button data-prtab="improve">${icon("spark")} Improve</button>
     <button data-prtab="compare">${icon("flask")} Compare &amp; A/B</button><button data-prtab="tuning">${icon("gear")} Tuning</button></div>
   <div id="prBody"></div>`);
  $("#modalCard").classList.add("wide", "prompts");
  $("#prTabs").querySelectorAll("[data-prtab]").forEach(b => b.onclick = () => { PR.tab = b.dataset.prtab; PR.prefill = null; renderPrompts(); });
  await renderPrompts();
}
async function prLib() { PR.lib = await api("/api/prompts/library"); return PR.lib; }
async function renderPrompts() {
  $("#prTabs").querySelectorAll("[data-prtab]").forEach(b => b.classList.toggle("on", b.dataset.prtab === PR.tab));
  const body = $("#prBody"); body.innerHTML = `<div class="muted">Loading…</div>`;
  try { await ({ library: prLibraryTab, mine: prMineTab, improve: prImproveTab, compare: prCompareTab, tuning: prTuningTab }[PR.tab])(body); }
  catch (e) { body.innerHTML = `<div class="err">${esc(e.message)}</div>`; }
}

// ---------- Library ----------
async function prLibraryTab(body) {
  const lib = await prLib(); const cats = ["All", ...new Set(lib.builtin.map(t => t.category))];
  body.innerHTML = `<div class="pr-cats">${cats.map(c => `<button data-prcat="${esc(c)}" class="${c === PR.cat ? "on" : ""}">${esc(c)}</button>`).join("")}</div>
    <div class="pr-grid">${lib.builtin.filter(t => PR.cat === "All" || t.category === PR.cat).map(t => `<div class="pr-card" data-prid="${t.id}">
      <div class="pr-title">${esc(t.title)}</div><div class="pr-meta"><span class="tag">${esc(PR_TASKS[t.task] || t.task)}</span><span class="muted small">${esc(t.category)}</span></div>
      <div class="pr-snip muted small">${esc(t.template.slice(0, 120))}${t.template.length > 120 ? "…" : ""}</div></div>`).join("")}</div>
    <div id="prFill"></div>`;
  body.querySelectorAll("[data-prcat]").forEach(b => b.onclick = () => { PR.cat = b.dataset.prcat; renderPrompts(); });
  body.querySelectorAll("[data-prid]").forEach(c => c.onclick = () => prFillForm(lib.builtin.find(t => t.id === c.dataset.prid)));
}
function prFillForm(t) {
  const host = $("#prFill"); PR.fill = t;
  host.innerHTML = `<div class="pr-fill"><h3>${esc(t.title)}</h3>
    ${(t.vars || []).map(v => `<div class="row"><label>${esc(v.name)}</label><input data-prvar="${esc(v.name)}" placeholder="${esc(v.default || "required")}"></div>`).join("") || `<div class="muted">No fields. Use it as is.</div>`}
    <div class="pr-preview"><div class="muted small">Preview (sent exactly like this)</div><pre class="pi-pre" id="prPrev"></pre><div id="prBlock" class="err hidden"></div></div>
    <div class="hstack"><button class="primary" id="prInsert">Insert in chat</button><button id="prCopy">Copy</button><button id="prImp">${icon("spark")} Improve this</button><span class="muted small" id="prMiss"></span></div></div>`;
  const vals = () => Object.fromEntries([...host.querySelectorAll("[data-prvar]")].map(i => [i.dataset.prvar, i.value]));
  let last = null;
  const upd = async () => {
    last = await api("/api/prompts/render", { method: "POST", body: { id: t.id, values: vals() } });
    $("#prPrev").textContent = last.text; $("#prMiss").textContent = last.missing.length ? "Fill in: " + last.missing.join(", ") : "";
    $("#prBlock").classList.toggle("hidden", !last.blocked); $("#prBlock").textContent = last.reply || "";
  };
  host.querySelectorAll("[data-prvar]").forEach(i => i.oninput = upd); upd();
  $("#prInsert").onclick = async () => { await upd(); if (last.blocked || last.missing.length) return; prInsertInChat(last.text); };
  $("#prCopy").onclick = async () => { await upd(); navigator.clipboard?.writeText(last.text); $("#prMiss").textContent = "Copied."; };
  $("#prImp").onclick = async () => { await upd(); openPrompts("improve", { text: last.text }); };
  host.scrollIntoView({ behavior: "smooth", block: "nearest" });
}
function prInsertInChat(text) { closeModal(); const i = $("#input"); i.value = text; if (typeof autosize === "function") autosize(); i.focus(); }

// ---------- My prompts ----------
async function prMineTab(body) {
  const lib = await prLib(); const mine = lib.mine;
  body.innerHTML = `<div class="hstack"><button class="primary" id="prNew">${icon("plus")} New prompt</button><span class="muted small">Stored on this PC (prompts.json). Use {{name}} or {{name|default}} for fields.</span></div>
    <div id="prEdit"></div>
    ${mine.length ? mine.map(p => `<div class="pr-row"><div><b>${esc(p.title)}</b> <span class="tag">${esc(PR_TASKS[p.task] || p.task)}</span> <span class="muted small">used ${p.uses || 0}x</span>
      <div class="muted small pr-snip">${esc(p.template.slice(0, 140))}</div></div>
      <div class="hstack"><button data-pruse="${p.id}">Use</button><button data-predit="${p.id}">${icon("edit")}</button><button data-prdel="${p.id}" class="danger">${icon("trash")}</button></div></div>`).join("")
      : `<div class="muted" style="margin:14px 0">Nothing saved yet. Save a prompt you like from here, or from the Improve tab.</div>`}`;
  const edit = p => {
    $("#prEdit").innerHTML = `<div class="pr-fill"><div class="row"><label>Title</label><input id="prT" value="${esc(p?.title || "")}"></div>
      <div class="row"><label>Task type</label><select id="prK">${Object.entries(PR_TASKS).map(([k, v]) => `<option value="${k}" ${(p?.task || "chat") === k ? "selected" : ""}>${v}</option>`).join("")}</select></div>
      <div class="row"><label>Prompt</label><textarea class="f" id="prX" rows="6">${esc(p?.template || PR.prefill?.text || "")}</textarea></div>
      <div class="hstack"><button class="primary" id="prSave">Save</button><button id="prCancel">Cancel</button><span id="prErr" class="err hidden"></span></div></div>`;
    $("#prCancel").onclick = () => $("#prEdit").innerHTML = "";
    $("#prSave").onclick = async () => { try { await api("/api/prompts/mine", { method: "POST", body: { id: p?.id, title: $("#prT").value, template: $("#prX").value, task: $("#prK").value } }); renderPrompts(); } catch (e) { $("#prErr").textContent = e.message; $("#prErr").classList.remove("hidden"); } };
  };
  $("#prNew").onclick = () => edit(null); if (PR.prefill?.text) edit(null);
  body.querySelectorAll("[data-predit]").forEach(b => b.onclick = () => edit(mine.find(p => p.id === b.dataset.predit)));
  body.querySelectorAll("[data-prdel]").forEach(b => b.onclick = async () => { if (confirm("Delete this prompt?")) { await api("/api/prompts/mine/" + b.dataset.prdel, { method: "DELETE" }); renderPrompts(); } });
  body.querySelectorAll("[data-pruse]").forEach(b => b.onclick = async () => {
    const p = mine.find(x => x.id === b.dataset.pruse); const r = await api("/api/prompts/render", { method: "POST", body: { id: p.id, values: {} } });
    if (!r.vars.length || confirm("This prompt has fields ({{...}}); insert it as a template to edit in the chat box?")) prInsertInChat(r.text);
  });
}

// ---------- Improve (original always visible, side by side) ----------
async function prImproveTab(body) {
  body.innerHTML = `<div class="row"><label>Your prompt</label><textarea class="f" id="prIn" rows="4" placeholder="Paste or type a rough prompt, for example: write mcqs on heart failure"></textarea></div>
    <div class="hstack"><button class="primary" id="prGo">${icon("spark")} Improve</button><span class="muted small">Jiv never changes your original and never answers it here. A model that declines is shown as-is.</span></div><div id="prOut"></div>`;
  $("#prIn").value = PR.prefill?.text || ($("#input")?.value || "");
  $("#prGo").onclick = async () => {
    const text = $("#prIn").value.trim(); if (!text) return; $("#prOut").innerHTML = `<div class="muted"><span class="spinner sm"></span> Improving…</div>`;
    let r; try { r = await api("/api/prompts/improve", { method: "POST", body: { text } }); } catch (e) { $("#prOut").innerHTML = `<div class="err">${esc(e.message)}</div>`; return; }
    const note = { used: "Rewritten", unchanged: "Already clear, nothing to change", blocked: "Not rewritten", failed: "Not rewritten", timeout: "The model timed out, structure added only", offline: "No model answered, structure added only" }[r.status] || r.status;
    $("#prOut").innerHTML = `<div class="pr-ab"><div><div class="pr-lbl">Original <span class="tag">kept</span></div><pre class="pi-pre" id="prO">${esc(r.original)}</pre></div>
      <div><div class="pr-lbl">Improved <span class="tag good">${esc(note)}</span> <span class="tag">${esc(PR_TASKS[r.task] || r.task)}</span></div><textarea class="f" id="prI" rows="7">${esc(r.improved)}</textarea></div></div>
      ${(r.changes || []).length ? `<ul class="pr-notes">${r.changes.map(c => `<li>${esc(c)}</li>`).join("")}</ul>` : ""}
      ${(r.questions || []).length ? `<div class="pr-q"><b>Worth deciding first:</b><ul>${r.questions.map(c => `<li>${esc(c)}</li>`).join("")}</ul></div>` : ""}
      <div class="hstack"><button class="primary" id="prUse" ${r.status === "blocked" || r.status === "failed" ? "disabled" : ""}>${icon("check")} Use improved</button><button id="prOrig">Use original</button><button id="prSv">${icon("save")} Save to My prompts</button><button id="prCp">Copy improved</button></div>`;
    $("#prUse").onclick = () => prInsertInChat($("#prI").value); $("#prOrig").onclick = () => prInsertInChat(r.original);
    $("#prSv").onclick = () => openPrompts("mine", { text: $("#prI").value }); $("#prCp").onclick = () => navigator.clipboard?.writeText($("#prI").value);
  };
  if (PR.prefill?.text) $("#prGo").click();
}

// ---------- Compare + A/B ----------
async function prCompareTab(body) {
  body.innerHTML = `<h3>Compare two prompts on your model</h3>
    <div class="pr-ab"><div><div class="pr-lbl">Prompt A</div><textarea class="f" id="prA" rows="4" placeholder="write about dogs"></textarea></div>
      <div><div class="pr-lbl">Prompt B</div><textarea class="f" id="prB" rows="4" placeholder="Write 3 short facts about dogs as a bullet list, one line each."></textarea></div></div>
    <div class="hstack"><button class="primary" id="prRun">${icon("flask")} Run both</button><span class="muted small" id="prRunMsg">Uses ${esc(S.state.config.model || "your selected model")} with the same per-task settings Jiv uses in chat.</span></div><div id="prCmp"></div>
    <h3 style="margin-top:22px">A/B test harness</h3>
    <p class="muted small">Variants × cases × models with automatic checks (valid JSON, required words, length, MCQ count…). The demo runs on <b>mock models</b> (deterministic, no AI needed) so you can see how it scores a plain prompt against a structured one. From a terminal: <code>python tools/ab_test.py --demo</code>.</p>
    <div class="hstack"><button id="prAB">${icon("play")} Run demo on mock models</button><button id="prABreal">${icon("play")} Run demo on my model</button></div><div id="prABout"></div>`;
  $("#prRun").onclick = async () => {
    const a = $("#prA").value.trim(), b = $("#prB").value.trim(); if (!a || !b) return; $("#prCmp").innerHTML = `<div class="muted"><span class="spinner sm"></span> Running both…</div>`;
    try {
      const r = await api("/api/prompts/compare", { method: "POST", body: { a, b } });
      if (r.blocked) { $("#prCmp").innerHTML = `<div class="err">${esc(r.reply)}</div>`; return; }
      const col = (k, x) => `<div><div class="pr-lbl">Prompt ${k} <span class="tag">${x.metrics.words} words</span>${x.metrics.json ? '<span class="tag good">valid JSON</span>' : ""}</div>${x.error ? `<div class="err">${esc(x.error)}</div>` : ""}<div class="md pr-out">${md(x.output || "")}</div></div>`;
      $("#prCmp").innerHTML = `<div class="pr-ab">${col("A", r.a)}${col("B", r.b)}</div><div class="muted small">Task type detected: ${esc(PR_TASKS[r.task] || r.task)} · model: ${esc(r.model || "")}</div>`;
    } catch (e) { $("#prCmp").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
  };
  const ab = async models => {
    $("#prABout").innerHTML = `<div class="muted"><span class="spinner sm"></span> Running…</div>`;
    try {
      const r = await api("/api/prompts/ab", { method: "POST", body: { models } });
      $("#prABout").innerHTML = `<table class="pr-tbl"><tr><th>Variant</th><th>Score</th><th>Pass rate</th><th>Avg words</th><th>Errors</th></tr>${Object.entries(r.summary).sort((a, b) => b[1].score - a[1].score).map(([v, s]) =>
        `<tr class="${r.winner?.variant === v ? "win" : ""}"><td>${esc(v)}${r.winner?.variant === v ? ' <span class="tag good">winner</span>' : ""}</td><td>${s.score.toFixed(2)}</td><td>${Math.round(s.pass_rate * 100)}%</td><td>${s.avg_words}</td><td>${s.errors}</td></tr>`).join("")}</table>
        <div class="muted small">${Object.entries(r.per_model).map(([m, d]) => esc(m) + ": " + Object.entries(d).map(([v, s]) => esc(v) + " " + s.toFixed(2)).join(", ")).join(" · ")}${r.mock ? " · mock models" : ""}</div>`;
    } catch (e) { $("#prABout").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
  };
  $("#prAB").onclick = () => ab("mock"); $("#prABreal").onclick = () => ab("selected");
}

// ---------- Tuning ----------
async function prTuningTab(body) {
  const p = await api("/api/prompts/profile"); const f = p.profile, s = p.settings;
  const sel = (id, v, opts) => `<select id="${id}">${opts.map(([k, l]) => `<option value="${k}" ${String(v) === k ? "selected" : ""}>${esc(l)}</option>`).join("")}</select>`;
  body.innerHTML = `<div class="pr-prof"><b>${esc(p.model || "No model selected")}</b> <span class="tag">${esc(f.label)}</span> ${f.cloud ? '<span class="tag">cloud</span>' : f.small ? '<span class="tag">small local</span>' : '<span class="tag">local</span>'}
    <ul class="pr-notes"><li>${f.system_in_user ? "This family has no system role: Jiv puts the instructions at the start of your first message." : "System prompt sent as a normal system message."}</li>
    <li>${f.few_shot ? "One short worked example is added when it helps (and fits the budget)." : "Zero-shot: no examples are added for this model."}</li>
    <li>${f.cot === "internal" ? "Reasons internally: Jiv does not ask it to think step by step." : f.cot === "switch" ? "Uses the /think and /no_think switches." : f.cot === "thorough" ? "Asked to think thoroughly." : "Plans briefly in a think block for multi-part questions."}</li>
    <li>${f.no_sampling ? "Temperature and top_p are left to the server for this model." : "Sampling is tuned per task."} System prompt budget: about ${p.prompt_budget_chars} characters; chat context before summarising: about ${p.context_budget_chars} characters.</li>
    ${f.tip ? `<li>Style tip sent to the model: <i>${esc(f.tip)}</i></li>` : ""}</ul></div>
    <table class="pr-tbl"><tr><th>Task</th><th>Temperature</th><th>top_p</th></tr>${Object.entries(p.tuned).map(([k, v]) => `<tr><td>${esc(PR_TASKS[k] || k)}</td><td>${v.temperature ?? "server"}</td><td>${v.top_p ?? "server"}</td></tr>`).join("")}</table>
    <h3>Settings</h3>
    <div class="row"><label>Prompt upgrades</label><label class="hstack"><input type="checkbox" id="pk_en" style="width:auto" ${s.pk_enabled !== false ? "checked" : ""}> Family tips, task guides and examples (fitted to a budget)</label></div>
    <div class="row"><label>Tune settings</label><label class="hstack"><input type="checkbox" id="pk_tu" style="width:auto" ${s.pk_tune !== false ? "checked" : ""}> Per-task temperature / top_p (code and facts low, creative high)</label></div>
    <div class="row"><label>Answer length</label>${sel("pk_len", s.answer_length || "auto", [["auto", "Auto"], ["short", "Short"], ["normal", "Normal"], ["detailed", "Detailed"]])}</div>
    <div class="row"><label>Plan first</label>${sel("pk_plan", s.plan_mode || "auto", [["auto", "Auto - multi-part requests"], ["on", "Always"], ["off", "Never"]])}</div>
    <div class="row"><label>Self-check</label>${sel("pk_ver", s.verify_mode || "off", [["off", "Off (type /check to check one answer)"], ["auto", "Auto - maths, code, facts, summaries"], ["always", "Every answer (slower)"]])}</div>
    <div class="row"><label>Long chats</label><label class="hstack"><input type="checkbox" id="pk_sum" style="width:auto" ${s.summarize_history !== false ? "checked" : ""}> Summarise older messages when the chat outgrows the model's context</label></div>
    <div class="row"><label>Max answer tokens</label><input id="pk_max" type="number" min="0" max="32768" value="${s.max_tokens || 0}" style="width:140px"> <span class="muted small">0 = no cap</span></div>
    <div class="hstack"><button class="primary" id="pk_save">Save</button><span id="pk_msg" class="muted"></span></div>
    <p class="muted small">In the chat box: <code>/short</code> or <code>/detailed</code> sets the length for one message, <code>/check</code> verifies one answer, <code>/plan</code> plans first.</p>`;
  $("#pk_save").onclick = async () => {
    await api("/api/settings", { method: "POST", body: { pk_enabled: $("#pk_en").checked, pk_tune: $("#pk_tu").checked, answer_length: $("#pk_len").value, plan_mode: $("#pk_plan").value, verify_mode: $("#pk_ver").value, summarize_history: $("#pk_sum").checked, max_tokens: +$("#pk_max").value || 0 } });
    S.state = await api("/api/state"); $("#pk_msg").textContent = "Saved."; setTimeout(() => renderPrompts(), 600);
  };
}

document.addEventListener("click", e => { const b = e.target.closest("[data-openprompts]"); if (b) { e.preventDefault(); openPrompts(b.dataset.openprompts || "library"); } });
document.addEventListener("DOMContentLoaded", () => {
  const b = document.getElementById("openPrompts"); if (b) b.onclick = () => openPrompts("library");
  const w = document.getElementById("improveBtn"); if (w) w.onclick = () => openPrompts("improve", { text: $("#input").value });
});
