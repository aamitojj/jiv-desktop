// Jiv 1.11.0: refusal options (user-initiated), clarifying-question buttons, plan cards, command helper.
(function () {
  const esc2 = s => String(s == null ? "" : s).replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  async function post(path, body) {
    const r = await fetch(path, { method: "POST", headers: { "Content-Type": "application/json", "X-Jiv-Token": window.JIV_TOKEN || (document.querySelector('meta[name="jiv-token"]') || {}).content || "" }, body: JSON.stringify(body || {}) });
    return r;
  }
  async function streamInto(resp, box) {
    const reader = resp.body.getReader(); const dec = new TextDecoder(); let buf = "", text = "";
    const out = document.createElement("div"); out.className = "msg assistant sm-reply"; box.append(out);
    while (true) {
      const { done, value } = await reader.read(); if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split("\n"); buf = lines.pop();
      for (const l of lines) {
        if (!l.startsWith("data:")) continue;
        let ev; try { ev = JSON.parse(l.slice(5)); } catch (e) { continue; }
        if (ev.type === "text") { text += ev.delta; out.textContent = text; }
        else if (ev.type === "error") { out.textContent = ev.text; }
        else if (ev.type === "permission") { if (typeof permCard === "function") permCard(box, ev); }
        else if (ev.type === "permission_resolved") { const p = document.getElementById("perm-" + ev.id); if (p) { p.classList.add("done"); p.querySelector(".btns").innerHTML = `<span class="muted">${{ once: "✓ Allowed once", always: "✓ Always allowed", deny: "⛔ Denied" }[ev.decision]}</span>`; } }
        else if (ev.type === "refusal_options") showRefusal(box, ev);
        else if (ev.type === "result") { out.textContent = ev.text; }
      }
    }
    if (typeof scroll === "function") scroll(true);
  }
  function showRefusal(parent, ev) {
    if (document.getElementById("refusal-" + ev.id)) return;
    const d = document.createElement("div"); d.className = "sm-refusal"; d.id = "refusal-" + ev.id;
    let h = `<h4>The model declined</h4><div>${esc2(ev.explanation)}</div>`;
    if (ev.harmless && ev.suggestion) h += `<div class="sm-harmless">${esc2(ev.suggestion)}</div>`;
    if ((ev.options || []).length) {
      h += `<div class="btns">` + ev.options.map(o => `<button data-ropt="${o.id}">${esc2(o.label)}</button>`).join("") + `</div><div class="sm-ropt"></div>`;
      h += `<div class="muted">Nothing is retried or sent anywhere until you choose and confirm.</div>`;
    }
    d.innerHTML = h; parent.append(d);
    const area = d.querySelector(".sm-ropt");
    d.querySelectorAll("[data-ropt]").forEach(b => b.onclick = async () => {
      const k = b.dataset.ropt; area.innerHTML = "";
      if (k === "context") {
        area.innerHTML = `<textarea class="sm-note" rows="2" placeholder="Explain your purpose in your own words"></textarea><div class="btns"><button class="ok" data-send="context">Send with my note</button></div>`;
        area.querySelector("[data-send]").onclick = async () => {
          const note = area.querySelector(".sm-note").value.trim(); if (!note) return;
          const r = await post("/api/refusal/act", { id: ev.id, action: "context", note, user_click: true });
          if (!r.ok) { area.insertAdjacentHTML("beforeend", `<div class="muted">${esc2((await r.json()).detail || "failed")}</div>`); return; }
          streamInto(r, parent);
        };
      } else if (k === "clarify") {
        const pv = await (await post("/api/refusal/clarify", { id: ev.id })).json();
        area.innerHTML = `<div class="sm-side"><div><div class="muted">Your request</div><div class="cmd">${esc2(pv.original)}</div></div><div><div class="muted">Clearer wording (same meaning)</div><textarea class="sm-clar" rows="3">${esc2(pv.clarified)}</textarea></div></div><div class="btns"><button class="ok" data-send="clar">Send this wording</button></div>`;
        area.querySelector("[data-send]").onclick = async () => {
          const text = area.querySelector(".sm-clar").value.trim();
          const r = await post("/api/refusal/act", { id: ev.id, action: "clarify_send", text, approved: true, user_click: true });
          if (!r.ok) { area.insertAdjacentHTML("beforeend", `<div class="muted">${esc2((await r.json()).detail || "failed")}</div>`); return; }
          streamInto(r, parent);
        };
      } else if (k === "model") {
        const ml = await (await post("/api/refusal/models", {})).json();
        area.innerHTML = `<select class="sm-model">` + (ml.models || []).map(m => `<option${m === ml.current ? " disabled" : ""}>${esc2(m)}</option>`).join("") + `</select> <button class="ok" data-send="model">Ask this model</button>`;
        area.querySelector("[data-send]").onclick = async () => {
          const model = area.querySelector(".sm-model").value; if (!model) return;
          const r = await post("/api/refusal/act", { id: ev.id, action: "model", model, user_click: true });
          if (!r.ok) { area.insertAdjacentHTML("beforeend", `<div class="muted">${esc2((await r.json()).detail || "failed")}</div>`); return; }
          streamInto(r, parent);
        };
      }
    });
    if (typeof scroll === "function") scroll();
  }
  function showPlan(ev) {
    const m = document.getElementById("messages"); if (!m) return;
    const d = document.createElement("div"); d.className = "sm-plan";
    d.innerHTML = `<h4>Plan</h4><ol>` + (ev.steps || []).map(s => `<li>${esc2(s.label)} <span class="muted">(${esc2(s.tool)})</span></li>`).join("") + `</ol><div class="muted">Each step that changes something asks for your permission first.</div>`;
    m.append(d);
  }
  function showClarify(ev) {
    const m = document.getElementById("messages"); if (!m) return;
    const d = document.createElement("div"); d.className = "sm-clarify btns";
    (ev.options || []).forEach((label, i) => {
      const b = document.createElement("button"); b.textContent = `${i + 1}. ${label}`;
      b.onclick = () => { if (typeof send === "function") send(String(i + 1)); };
      d.append(b);
    });
    m.append(d);
  }
  window.jivSmartEvent = function (ev) {
    if (!ev || !ev.type) return;
    if (ev.type === "refusal_options") { const m = document.getElementById("messages"); if (m) showRefusal(m, ev); }
    else if (ev.type === "plan") showPlan(ev);
    else if (ev.type === "clarify_options") showClarify(ev);
  };
  // hook into the chat event stream without changing app.js: wrap JSON.parse for SSE events is fragile; use a MutationObserver-free approach:
  // app.js dispatches events through its own switch; we patch EventSource-like fetch by observing? Instead, intercept fetch responses for /api/chat.
  const origFetch = window.fetch;
  window.fetch = async function (input, init) {
    const resp = await origFetch.apply(this, arguments);
    const url = typeof input === "string" ? input : (input && input.url) || "";
    if (!url.includes("/api/chat") || !resp.body) return resp;
    const [a, b] = resp.body.tee();
    (async () => {
      const reader = b.getReader(); const dec = new TextDecoder(); let buf = "";
      while (true) {
        const { done, value } = await reader.read(); if (done) break;
        buf += dec.decode(value, { stream: true });
        const lines = buf.split("\n"); buf = lines.pop();
        for (const l of lines) if (l.startsWith("data:")) { try { window.jivSmartEvent(JSON.parse(l.slice(5))); } catch (e) {} }
      }
    })();
    return new Response(a, { status: resp.status, statusText: resp.statusText, headers: resp.headers });
  };

  // Command helper panel in Settings
  function mountHelper() {
    const host = document.getElementById("s_colibri"); if (!host) return;
    if (document.getElementById("smHelper")) return;
    const box = document.createElement("div"); box.id = "smHelper"; box.className = "sm-helper";
    box.innerHTML = `<h3>⌘ Command helper</h3><div class="muted">Describe a task in plain words (English or Hinglish). Jiv writes the exact command for this computer and explains it. A command runs only after you approve the permission card.</div>
      <div class="row"><input id="smCmdReq" placeholder="e.g. disk space kitni bachi hai"><button id="smCmdGo">Make command</button></div><div id="smCmdOut"></div><div id="smCmdRun"></div>`;
    host.parentNode.insertBefore(box, host.nextSibling);
    box.querySelector("#smCmdGo").onclick = async () => {
      const req = box.querySelector("#smCmdReq").value.trim(); if (!req) return;
      const r = await (await post("/api/commands/generate", { request: req })).json();
      const out = box.querySelector("#smCmdOut");
      if (!r.commands.length) { out.innerHTML = `<div class="muted">${esc2(r.note)}</div>`; return; }
      out.innerHTML = `<div class="muted">${esc2(r.shell)} on ${esc2(r.os)}</div>` + r.commands.map((c, i) => `<div class="sm-cmd"><div class="cmd">${esc2(c.command)}</div><div>${esc2(c.explain)}${c.destructive ? ' <b class="sm-danger">Destructive: runs only if you approve it.</b>' : ""}</div><button data-run="${i}">Run…</button></div>`).join("") + (r.note ? `<div class="muted">${esc2(r.note)}</div>` : "");
      out.querySelectorAll("[data-run]").forEach(btn => btn.onclick = async () => {
        const c = r.commands[+btn.dataset.run];
        const resp = await post("/api/commands/run", { command: c.command });
        streamInto(resp, box.querySelector("#smCmdRun"));
      });
    };
  }
  new MutationObserver(() => mountHelper()).observe(document.body, { childList: true, subtree: true });
})();
