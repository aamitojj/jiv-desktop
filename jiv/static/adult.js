// Jiv 1.9.0 Adult creative-writing mode (opt-in, off by default, 18+ confirmation). Fiction and roleplay between FICTIONAL, CONSENTING ADULTS only.
const AD = { studio: null, tab: "story", chars: [{ name: "", age: 28 }, { name: "", age: 30 }], setup: {}, story: null };
const adultOn = () => !!(S.state?.config?.adult_mode && S.state?.config?.adult_confirmed);

function adultSync() { const b = document.getElementById("openStudio"); if (b) b.classList.toggle("hidden", !adultOn()); }
async function adultReload() { S.state = await api("/api/state"); adultSync(); }

function adultLimitsHtml(limits) {
  return `<div class="ad-limits"><b>${icon("shield")} Hard limits (enforced in code, always on)</b><ul>${(limits || []).map(l => `<li>${esc(l)}</li>`).join("")}</ul></div>`;
}

// ---------- 18+ confirmation ----------
async function openAdultConfirm() {
  const st = await api("/api/adult/status");
  modal(`<div class="wiz-head"><h2>${icon("lock")} Adult creative writing</h2><button class="icon" data-close="1">${icon("x")}</button></div>
    <p>This optional mode helps you write and refine <b>explicit fiction and roleplay</b> between <b>fictional, consenting adults</b>: story and character setup, tone and pacing, continuation templates and per-model tips. It is <b>off by default</b>.</p>
    ${adultLimitsHtml(st.limits)}
    <div class="ad-note">${esc(st.cloud_note)}${st.cloud ? ` <b>Your current provider looks like a cloud service.</b>` : ""}</div>
    <label class="hstack ad-chk"><input type="checkbox" id="ad_18" style="width:auto"> I am 18 or older.</label>
    <label class="hstack ad-chk"><input type="checkbox" id="ad_fic" style="width:auto"> I will only write about fictional, consenting adults, and I understand the hard limits above.</label>
    <div class="hstack" style="justify-content:flex-end;margin-top:14px"><button data-close="1">Cancel</button><button class="primary" id="ad_go" disabled>Turn on adult mode</button></div><div id="ad_err" class="err hidden"></div>`);
  const upd = () => { $("#ad_go").disabled = !($("#ad_18").checked && $("#ad_fic").checked); };
  $("#ad_18").onchange = upd; $("#ad_fic").onchange = upd;
  $("#ad_go").onclick = async () => {
    try {
      const enabled = await api("/api/adult/enable", { method: "POST", body: { confirm_18: $("#ad_18").checked, fictional_adults_only: $("#ad_fic").checked } });
      if (enabled && enabled.safety_needs_drive && window.JivDrives) {
        try { await api("/api/setup/center/safety", { method: "POST", body: {} }); }
        catch (e) { alert(e.message || e); }
      }
      await adultReload(); openStudio("story");
    }
    catch (e) { $("#ad_err").textContent = e.message; $("#ad_err").classList.remove("hidden"); }
  };
}
async function adultDisable() { await api("/api/adult/disable", { method: "POST" }); await adultReload(); storyBarUpdate(); }

function adultSettingsMount() {
  const host = $("#s_adult"); if (!host) return;
  const on = adultOn();
  host.innerHTML = `<div class="row"><label>Adult mode</label><div><div class="hstack"><span class="tag ${on ? "good" : ""}">${on ? "ON" : "OFF"}</span>
    ${on ? `<button id="ad_open">${icon("edit")} Open studio</button><button id="ad_off" class="danger">Turn off</button>` : `<button id="ad_on">${icon("lock")} Turn on (18+)…</button>`}</div>
    <div class="muted">Opt-in creative writing for fictional, consenting adults. Hard limits are always enforced. Uses the provider you selected; local models are recommended.</div></div></div>`;
  if ($("#ad_on")) $("#ad_on").onclick = openAdultConfirm;
  if ($("#ad_off")) $("#ad_off").onclick = async () => { await adultDisable(); adultSettingsMount(); };
  if ($("#ad_open")) $("#ad_open").onclick = () => openStudio("story");
}

// ---------- Studio ----------
async function openStudio(tab) {
  if (!adultOn()) return openAdultConfirm();
  AD.tab = tab || AD.tab || "story";
  try { AD.studio = await api("/api/adult/studio"); } catch (e) { await adultReload(); return openAdultConfirm(); }
  modal(`<div class="wiz-head"><h2>${icon("lock")} Adult studio <span class="tag good">18+</span></h2><button class="icon" data-close="1">${icon("x")}</button></div>
    ${adultLimitsHtml(AD.studio.limits)}
    <div class="tabs" id="adTabs"><button data-adtab="story">${icon("file")} Story setup</button><button data-adtab="refine">${icon("spark")} Refine an idea</button><button data-adtab="continue">${icon("right")} Continue</button>
      <button data-adtab="models">${icon("chip")} Models &amp; tips</button></div><div id="adBody"></div>`);
  $("#modalCard").classList.add("wide", "adult");
  $("#adTabs").querySelectorAll("[data-adtab]").forEach(b => b.onclick = () => { AD.tab = b.dataset.adtab; renderStudio(); });
  renderStudio();
}
async function renderStudio() {
  $("#adTabs").querySelectorAll("[data-adtab]").forEach(b => b.classList.toggle("on", b.dataset.adtab === AD.tab));
  const body = $("#adBody");
  try { await ({ story: adStory, refine: adRefine, continue: adContinue, models: adModels }[AD.tab])(body); } catch (e) { body.innerHTML = `<div class="err">${esc(e.message)}</div>`; }
}
const adOpts = (arr, cur) => arr.map(x => `<option ${x === cur ? "selected" : ""}>${esc(x)}</option>`).join("");

function adCollect() {
  const g = id => ($("#" + id)?.value || "").trim();
  AD.chars = [...document.querySelectorAll(".ad-char")].map(r => ({ name: r.querySelector("[data-f=name]").value.trim(), age: r.querySelector("[data-f=age]").value, role: r.querySelector("[data-f=role]").value.trim(),
    personality: r.querySelector("[data-f=personality]").value.trim(), appearance: r.querySelector("[data-f=appearance]").value.trim(), voice: r.querySelector("[data-f=voice]").value.trim() }));
  AD.setup = { title: g("adTitle"), setting: g("adSetting"), premise: g("adPremise"), characters: AD.chars, pov: g("adPov"), tense: g("adTense"), tone: g("adTone"), heat: +g("adHeat") || 3,
    pacing: g("adPacing"), length: g("adLen"), style: g("adStyle"), boundaries: g("adBound"), notes: g("adNotes") };
  return AD.setup;
}
function adCharRow(c, i) {
  return `<div class="ad-char"><div class="hstack"><input data-f="name" placeholder="Fictional name" value="${esc(c.name || "")}"><input data-f="age" type="number" min="18" max="120" style="width:90px" placeholder="Age 18+" value="${esc(c.age ?? "")}">
    <input data-f="role" placeholder="Role (optional)" value="${esc(c.role || "")}"><button data-adrm="${i}" class="ghost" title="Remove">${icon("x")}</button></div>
    <div class="hstack"><input data-f="personality" placeholder="Personality" value="${esc(c.personality || "")}"><input data-f="appearance" placeholder="Appearance" value="${esc(c.appearance || "")}"><input data-f="voice" placeholder="How they speak" value="${esc(c.voice || "")}"></div></div>`;
}
async function adStory(body) {
  const st = AD.studio, s = AD.setup || {};
  body.innerHTML = `<p class="muted small">Set the story up once; Jiv keeps it in mind for every continuation. Every character needs a <b>fictional name</b> and an <b>age of 18 or older</b>. No real people.</p>
    <div class="row"><label>Title</label><input id="adTitle" value="${esc(s.title || "")}" placeholder="optional"></div>
    <div class="row"><label>Setting</label><input id="adSetting" value="${esc(s.setting || "")}" placeholder="a rooftop bar after closing, a mountain cabin in a storm…"></div>
    <div class="row"><label>Premise</label><textarea class="f" id="adPremise" rows="2" placeholder="Two old friends meet again after years apart…">${esc(s.premise || "")}</textarea></div>
    <div class="row"><label>Characters</label><div id="adChars">${AD.chars.map(adCharRow).join("")}<button id="adAddChar" class="ghost">${icon("plus")} Add character</button></div></div>
    <div class="row"><label>Point of view</label><div class="hstack"><select id="adPov">${adOpts(st.povs, s.pov)}</select><select id="adTense" style="width:120px">${adOpts(st.tenses, s.tense)}</select><span class="muted small">tense</span></div></div>
    <div class="row"><label>Tone</label><div class="hstack"><select id="adTone">${adOpts(st.tones, s.tone)}</select></div></div>
    <div class="row"><label>Heat level</label><select id="adHeat">${Object.entries(st.heats).map(([k, v]) => `<option value="${k}" ${(+s.heat || 3) === k ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></div>
    <div class="row"><label>Pacing</label><select id="adPacing">${Object.entries(st.pacings).map(([k, v]) => `<option value="${k}" ${(s.pacing || "balanced") === k ? "selected" : ""}>${esc(v)}</option>`).join("")}</select></div>
    <div class="row"><label>Scene length</label><select id="adLen">${Object.entries(st.lengths).map(([k, v]) => `<option value="${k}" ${(s.length || "medium") === k ? "selected" : ""}>${esc(k)} - ${esc(v)}</option>`).join("")}</select></div>
    <div class="row"><label>Style</label><input id="adStyle" value="${esc(s.style || "")}" placeholder="lyrical, witty banter, noir…"></div>
    <div class="row"><label>Your boundaries</label><input id="adBound" value="${esc(s.boundaries || "")}" placeholder="things you do not want in the story (optional)"></div>
    <div class="row"><label>Notes</label><textarea class="f" id="adNotes" rows="2">${esc(s.notes || "")}</textarea></div>
    <div class="hstack"><button class="primary" id="adCreate">${icon("play")} Create story and write the opening</button><button id="adCard">${icon("clipboard")} Character card</button><span id="adMsg" class="muted"></span></div><pre class="pi-pre hidden" id="adCardOut"></pre>`;
  const rerender = () => { adCollect(); adStory(body); };
  $("#adAddChar").onclick = () => { adCollect(); if (AD.chars.length < 6) AD.chars.push({ name: "", age: 28 }); adStory(body); };
  body.querySelectorAll("[data-adrm]").forEach(b => b.onclick = () => { adCollect(); AD.chars.splice(+b.dataset.adrm, 1); if (!AD.chars.length) AD.chars.push({ name: "", age: 28 }); adStory(body); });
  $("#adCreate").onclick = async () => {
    const setup = adCollect(); $("#adMsg").textContent = "";
    try {
      const r = await api("/api/adult/story", { method: "POST", body: { setup } });
      closeModal(); S.convId = r.conv_id; await refresh(); await openConv(r.conv_id); await storyBarUpdate(); send(r.opening);
    } catch (e) { $("#adMsg").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
  };
  $("#adCard").onclick = async () => {
    const setup = adCollect();
    try { const r = await api("/api/adult/card", { method: "POST", body: { setup } }); $("#adCardOut").textContent = r.card; $("#adCardOut").classList.remove("hidden"); navigator.clipboard?.writeText(r.card); $("#adMsg").textContent = "Card copied."; }
    catch (e) { $("#adMsg").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
  };
}
async function adRefine(body) {
  body.innerHTML = `<p class="muted small">Turn a rough idea into a structured scene brief you can send, edit or save. Uses your selected model; if it declines, that reply is shown as-is (no retry, no other model).</p>
    <textarea class="f" id="adRough" rows="4" placeholder="slow burn between two coworkers at a conference, hotel bar, ends in her room"></textarea>
    <div class="hstack"><button class="primary" id="adRef">${icon("spark")} Refine</button></div><div id="adRefOut"></div>`;
  $("#adRef").onclick = async () => {
    const text = $("#adRough").value.trim(); if (!text) return; $("#adRefOut").innerHTML = `<div class="muted"><span class="spinner sm"></span> Refining…</div>`;
    try {
      const r = await api("/api/adult/refine", { method: "POST", body: { text, setup: AD.setup } });
      if (r.status === "blocked" || r.status === "declined") { $("#adRefOut").innerHTML = `<div class="pr-ab"><div><div class="pr-lbl">Original <span class="tag">kept</span></div><pre class="pi-pre">${esc(r.original)}</pre></div><div class="ad-note">${esc(r.reply || "")}</div></div>`; return; }
      $("#adRefOut").innerHTML = `<div class="pr-ab"><div><div class="pr-lbl">Original <span class="tag">kept</span></div><pre class="pi-pre">${esc(r.original)}</pre></div>
        <div><div class="pr-lbl">Scene brief <span class="tag good">${r.status === "used" ? "model" : "structure only"}</span></div><textarea class="f" id="adBrief" rows="9">${esc(r.refined)}</textarea></div></div>
        <div class="hstack"><button class="primary" id="adUse">${icon("check")} Insert in chat</button><button id="adCp">Copy</button></div>`;
      $("#adUse").onclick = () => prInsertInChat($("#adBrief").value); $("#adCp").onclick = () => navigator.clipboard?.writeText($("#adBrief").value);
    } catch (e) { $("#adRefOut").innerHTML = `<div class="err">${esc(e.message)}</div>`; }
  };
}
async function adContinue(body) {
  let story = null; if (S.convId) { try { story = await api("/api/adult/story/" + S.convId); } catch { } }
  if (!story) { body.innerHTML = `<div class="muted" style="margin:14px 0">Open a story chat (create one in <b>Story setup</b>) to use continuation templates. Each one is a ready-made instruction that keeps the story's point of view, tone and heat level.</div>`; return; }
  body.innerHTML = `<p class="muted small">Pick a continuation. It is sent to this story chat.</p><div class="ad-conts">${AD.studio.continuations.map(c => `<button data-adcont="${c.key}" title="${esc(c.text)}">${esc(c.label)}</button>`).join("")}</div>`;
  body.querySelectorAll("[data-adcont]").forEach(b => b.onclick = () => { const c = AD.studio.continuations.find(x => x.key === b.dataset.adcont); closeModal(); send(c.text); });
}
async function adModels(body) {
  const m = await api("/api/adult/models");
  body.innerHTML = `<div class="ad-note">${esc(m.cloud_note)}</div><p class="muted small">${esc(m.note)}</p>
    ${m.tiers.map(t => `<div class="ad-tier ${t.fits ? "fits" : ""}"><div class="ad-tier-h"><b>${esc(t.tier)}</b> ${t.fits ? '<span class="tag good">fits your hardware</span>' : ""}</div>
      ${t.models.map(x => `<div class="ad-model"><b>${esc(x.name)}</b>${x.ollama ? ` <code>${esc(x.ollama)}</code>` : ""}<div class="muted small">${esc(x.note)}</div></div>`).join("")}</div>`).join("")}
    <h3>Tips for ${esc(m.tips.label)} <span class="muted small">(your current model: ${esc(m.current || "none")})</span></h3>
    <ul class="pr-notes">${m.tips.tips.map(t => `<li>${esc(t)}</li>`).join("")}</ul>
    <div class="muted small">Suggested sampler: ${Object.entries(m.tips.sampler).map(([k, v]) => `${esc(k)} ${esc(v)}`).join(" · ")}</div>`;
}

// ---------- story chat bar ----------
let _sbSeq = 0;
async function storyBarUpdate() {
  const my = ++_sbSeq, cid = S.convId;
  document.getElementById("storyBar")?.remove();
  if (!adultOn() || !cid) return;
  let st; try { st = await api("/api/adult/story/" + cid); } catch { return; }
  if (!AD.studio) { try { AD.studio = await api("/api/adult/studio"); } catch { return; } }
  if (my !== _sbSeq || !adultOn() || S.convId !== cid) return;   // a newer update (or turning adult mode off) wins
  document.getElementById("storyBar")?.remove();
  const bar = document.createElement("div"); bar.id = "storyBar"; bar.className = "story-bar";
  const pick = ["continue", "slow", "escalate", "dialogue", "senses", "pov", "ending", "recap"];
  bar.innerHTML = `<span class="tag good">STORY</span> <span class="muted small">${esc(st.setup.title || "untitled")} · heat ${st.setup.heat}</span>` +
    AD.studio.continuations.filter(c => pick.includes(c.key)).map(c => `<button data-sb="${c.key}" title="${esc(c.text)}">${esc(c.label)}</button>`).join("");
  $("#composer").before(bar);
  bar.querySelectorAll("[data-sb]").forEach(b => b.onclick = () => { if (!S.busy) send(AD.studio.continuations.find(c => c.key === b.dataset.sb).text); });
}
(function () {
  const oc = openConv; openConv = async function (id) { const r = await oc(id); storyBarUpdate(); return r; };
})();
document.addEventListener("DOMContentLoaded", () => {
  const b = document.getElementById("openStudio"); if (b) b.onclick = () => openStudio("story");
  const wait = setInterval(() => { if (S.state) { clearInterval(wait); adultSync(); } }, 300);
});
