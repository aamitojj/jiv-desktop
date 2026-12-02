// Jiv 1.7.0 Trading – analysis and trade setups only. Jiv never places orders; you place them in Kite yourself.
const TR = { tab: "today", st: null, poll: null, seen: 0, clockSkew: 0, clockTimer: null, badgePoll: null };
const trFmt = n => n == null ? "–" : Number(n).toLocaleString("en-IN", { maximumFractionDigits: 2 });
const trGL = v => v == null ? "–" : `<span class="${v > 0 ? "gain" : v < 0 ? "loss" : "flat"}">${v > 0 ? "+" : ""}${v}</span>`;   // ▲ gain (neon) / ▼ loss (red) – symbol added by CSS
const trCls = st => ({ pending: "", triggered: "ok", target1: "ok", target2: "ok", stopped: "bad", invalidated: "bad", skipped: "bad", expired: "bad", closed_be: "" }[st] || "");

async function openTrading(tab) {
  if (tab) TR.tab = tab;
  modal(`<div class="wiz-head"><h2>📈 Trading</h2><button class="icon" data-close="1">✕</button></div>
    <div class="tr-disc" role="note">⚠ Not financial advice. Jiv only analyses and prepares setups – <b>you place every order yourself</b> in Kite. Free data can be delayed.<div class="tr-legend"><span class="gain">gain / target hit</span> · <span class="loss">loss / stop hit</span> – always shown with a symbol, never by colour alone.</div></div>
    <div class="tr-top">
      <div id="trClock" class="tr-clock"></div>
      <div class="hstack">
        <span class="muted small">Mode</span>
        <div class="tr-toggle"><button data-trmode="rules">Rules only</button><button data-trmode="ai">AI</button></div>
        <label class="small tr-chk"><input type="checkbox" id="trAuto"> Auto-run on trading days</label>
      </div>
    </div>
    <div class="tabs" id="trTabs">
      <button data-trtab="today">Today</button><button data-trtab="pre">Pre-market</button>
      <button data-trtab="reports">Closing & next day</button><button data-trtab="alerts">Alerts</button><button data-trtab="settings">Settings</button>
    </div>
    <div id="trBody"><div class="muted">Loading…</div></div>`);
  $("#modalCard").classList.add("wide", "trading");
  $("#trTabs").querySelectorAll("[data-trtab]").forEach(b => b.onclick = () => { TR.tab = b.dataset.trtab; renderTrading(); });
  document.querySelectorAll("[data-trmode]").forEach(b => b.onclick = async () => { await trSave({ trade_mode: b.dataset.trmode }); });
  $("#trAuto").onchange = e => trSave({ trade_auto: e.target.checked });
  await trLoad();
  clearInterval(TR.poll); TR.poll = setInterval(() => { if ($("#trBody")) trLoad(true); else clearInterval(TR.poll); }, 3000);
  clearInterval(TR.clockTimer); TR.clockTimer = setInterval(trClock, 1000);
}

async function trLoad(quiet) {
  try { TR.st = await api("/api/trade/state"); } catch (e) { if (!quiet && $("#trBody")) $("#trBody").innerHTML = `<div class="err">${esc(e.message)}</div>`; return; }
  TR.clockSkew = TR.st.session.epoch * 1000 - Date.now();
  trBadge(TR.st.alert_seq);
  if (!$("#trBody")) return;
  const s = TR.st.settings;
  document.querySelectorAll("[data-trmode]").forEach(b => b.classList.toggle("on", b.dataset.trmode === (s.mode || "rules")));
  $("#trAuto").checked = !!s.auto;
  trClock();
  if (quiet && (TR.tab === "settings" || document.activeElement?.closest?.("#trBody"))) return;   // don't wipe a form being edited
  renderTrading();
}

function trClock() {
  const el = $("#trClock"); if (!el || !TR.st) return;
  const now = new Date(Date.now() + TR.clockSkew);
  const ist = new Date(now.getTime() + (330 + now.getTimezoneOffset()) * 60000);
  const ses = TR.st.session, ne = ses.next_event;
  let cd = "";
  if (ne) { const s = Math.max(0, Math.round((new Date(ne.at).getTime() - now.getTime()) / 1000));
    const h = Math.floor(s / 3600), m = Math.floor(s % 3600 / 60), sec = s % 60;
    cd = `next: <b>${esc({ premarket: "pre-market scan 9:00", open: "open 9:15", closing: "closing 15:00", post_close: "post-close 15:30" }[ne.name] || ne.name)}</b> in ${h ? h + "h " : ""}${m}m ${sec}s`; }
  el.innerHTML = `<span class="tr-time">${ist.toTimeString().slice(0, 8)} IST</span>
    <span class="tag ${ses.monitoring ? "ok" : ""}">${esc(ses.label)}${ses.sub ? " · " + esc(ses.sub) : ""}</span>
    <span class="muted small">${cd}</span>${TR.st.busy ? ` <span class="tag warn">running ${esc(TR.st.busy)}…</span>` : ""}
    ${ses.holiday_note ? `<div class="muted small">${esc(ses.holiday_note)}</div>` : ""}`;
}

function renderTrading() {
  $("#trTabs").querySelectorAll("[data-trtab]").forEach(b => b.classList.toggle("on", b.dataset.trtab === TR.tab));
  const f = { today: trToday, pre: trPre, reports: trReports, alerts: trAlerts, settings: trSettings }[TR.tab] || trToday;
  $("#trBody").innerHTML = f(TR.st);
  if (TR.tab === "settings") trBindSettings();
}

function trSetup(x, label) {
  if (!x) return "";
  const sz = x.size || {};
  return `<div class="tr-setup ${trCls(x.status)}">
    <div class="hstack"><b>${esc(label)}</b> <b>${esc(x.name)}</b>
      <span class="tag ${x.direction === "long" ? "ok" : "bad"}">${x.direction === "long" ? "▲ LONG" : "▼ SHORT"}</span>
      <span class="tag ${x.status === "stopped" || x.status === "invalidated" || x.status === "skipped" ? "bad" : (["triggered", "target1", "target2"].includes(x.status) ? "ok" : "")}">${{ target1: "▲ ", target2: "▲ ", triggered: "▲ ", stopped: "▼ ", invalidated: "▼ ", skipped: "▼ " }[x.status] || ""}${esc(x.status)}</span><span class="muted small">${esc(x.kind)} · ${esc(x.source)} · score ${x.score}</span></div>
    <div class="tr-levels"><span>Entry <b>${trFmt(x.entry)}</b></span><span>SL <b>${trFmt(x.stop)}</b></span>
      <span>Targets <b>${x.targets.map(trFmt).join(" / ")}</b></span><span>R:R <b>${x.rr}</b>${x.rr_final !== x.rr ? " – " + x.rr_final : ""}</span>
      <span>${x.index ? `Lots <b>${sz.lots}</b> (×${sz.lot_size})` : `Qty <b>${sz.qty}</b>`}</span><span>Max loss <b>₹${trFmt(sz.max_loss)}</b></span>
      ${x.last_price != null ? `<span class="muted">LTP ${trFmt(x.last_price)}</span>` : ""}</div>
    ${sz.note ? `<div class="small" style="color:var(--warn)">⚠ ${esc(sz.note)}</div>` : ""}
    <div class="muted small">${esc(x.reason)}${x.fail_reason ? ` · <b>${esc(x.fail_reason)}</b>` : ""}</div>
    <details class="small"><summary>Validity conditions</summary><ul>${(x.validity.text || []).map(t => `<li>${esc(t)}</li>`).join("")}</ul></details>
    <div class="hstack"><button class="ghost small" data-trcopy="${esc(x.id)}">📋 Copy order details for Zerodha</button>
      ${["pending", "triggered", "target1"].includes(x.status) && label.startsWith("Active") ? `<button class="ghost small" data-trskip="${esc(x.id)}">Skip → next backup</button>` : ""}</div>
  </div>`;
}

function trToday(st) {
  const ai = st.ai;
  const head = `<div class="hstack tr-actions">
      <button class="primary" data-trrun="premarket">⟳ Prepare setups now</button>
      <button class="ghost" data-trrun="open">▶ Start monitoring (open)</button>
      <button class="ghost" data-trrun="monitor">↻ Check prices now</button>
      <span class="muted small">Mode used: <b>${esc(st.mode_used || "–")}</b> · quotes: ${esc(st.data_sources.quotes)} · every ${st.settings.poll_seconds}s</span></div>
    ${ai && ai.status && ai.status !== "ok" ? `<div class="tr-note warn">${esc(ai.message || "")}</div>` : ""}
    ${ai && ai.status === "ok" ? `<div class="tr-note">🤖 <b>${esc(ai.provider)}</b>: ${esc(ai.market_view || "")}${ai.rejected?.length ? `<div class="muted small">Rules engine rejected ${ai.rejected.length} AI setup(s): ${esc(ai.rejected.slice(0, 3).join("; "))}</div>` : ""}</div>` : ""}`;
  if (!st.slots.length) return head + `<p class="muted">No setups yet. Jiv prepares them automatically at 9:00 IST on trading days (Auto-run on), or press <b>Prepare setups now</b>.</p>`;
  return head + st.slots.map(sl => `<div class="tr-slot"><h3>Slot ${sl.slot}</h3>
      ${sl.active_setup ? trSetup(sl.active_setup, "Active:") : `<div class="muted">No active setup – all backups used.</div>`}
      ${sl.backups.length ? `<details ${sl.backups.length ? "open" : ""}><summary class="small">Backups (${sl.backups.length}) – promoted automatically if the active one fails</summary>${sl.backups.map((b, i) => trSetup(b, `Backup ${i + 1}:`)).join("")}</details>` : ""}
      ${sl.past.length ? `<details><summary class="small muted">Earlier in this slot (${sl.past.length})</summary>${sl.past.map(b => trSetup(b, "Was:")).join("")}</details>` : ""}
    </div>`).join("");
}

function trPre(st) {
  const p = st.premarket;
  if (!p) return `<p class="muted">Pre-market analysis runs at 9:00 IST. <button class="primary" data-trrun="premarket">Run it now</button></p>`;
  const s = p.sentiment;
  return `<p class="muted small">Ran at ${esc(p.at)} IST in ${p.took_ms} ms. ${esc(p.data_note)}</p>
    <div class="tr-note"><b>Sentiment: ${esc(s.label)}</b> (${s.score}) – ${esc(s.reasons.join(" · ") || "no inputs")}</div>
    <h3>Global cues</h3><div class="hstack">${p.global_cues.map(c => `<span class="chip">${esc(c.name)} ${trGL(c.change_pct).replace("</span>", "%</span>")}</span>`).join("") || '<span class="muted">unavailable</span>'}</div>
    <h3>Watchlist & key levels</h3><div class="tr-table"><table><tr><th>Symbol</th><th>Price</th><th>Gap</th><th>Trend</th><th>RSI</th><th>ATR</th><th>PDH</th><th>PDL</th><th>Pivot</th><th>R1</th><th>S1</th></tr>
    ${p.rows.map(r => r.error ? `<tr><td>${esc(r.name)}</td><td colspan="10" class="err">${esc(r.error)}</td></tr>` : `<tr><td><b>${esc(r.name)}</b></td><td>${trFmt(r.last)}<div class="muted small">${esc(r.price_source)}</div></td>
      <td>${r.gap_pct != null ? (r.gap_pct > 0 ? "+" : "") + r.gap_pct + "% " : ""}<span class="muted small">${esc(r.gap)}</span></td><td>${esc(r.trend)}</td><td>${r.rsi ?? "–"}</td><td>${trFmt(r.atr)}</td>
      <td>${trFmt(r.pdh)}</td><td>${trFmt(r.pdl)}</td><td>${trFmt(r.levels.P)}</td><td>${trFmt(r.levels.R1)}</td><td>${trFmt(r.levels.S1)}</td></tr>`).join("")}</table></div>
    <h3>Headlines</h3><ul class="small">${p.headlines.map(h => `<li>${esc(h.title)} <span class="muted">(${esc(h.source)})</span></li>`).join("") || '<li class="muted">No free news source reachable.</li>'}</ul>`;
}

function trResults(r) {
  return `<table><tr><th>Slot</th><th>Setup</th><th>Outcome</th><th>R</th><th>₹</th></tr>${r.map(x => `<tr><td>${x.slot}</td><td>${esc(x.name)} ${esc(x.direction)}</td><td>${esc(x.status)} <span class="muted small">${esc(x.reason || "")}</span></td><td>${trGL(x.r)}</td><td>${x.rupees != null ? trGL(x.rupees) : "–"}</td></tr>`).join("")}</table>`;
}

function trAiBox(a) {
  if (!a) return "";
  if (a.status) return `<div class="tr-note warn">${esc(a.message)}</div>`;
  return `<div class="tr-note">🤖 <b>${esc(a.provider)}</b>: ${esc(a.summary)}${a.next_day?.length ? `<ul>${a.next_day.map(x => `<li>${esc(x)}</li>`).join("")}</ul>` : ""}</div>`;
}

function trReports(st) {
  const c = st.closing, p = st.post_close;
  let h = `<div class="hstack"><button class="ghost" data-trrun="closing">Run closing analysis</button><button class="ghost" data-trrun="post_close">Run post-close summary</button></div>`;
  if (c) h += `<h3>Closing analysis (${esc(c.at)} IST)</h3>${trAiBox(c.ai)}<div class="tr-table"><table><tr><th>Symbol</th><th>Last</th><th>Chg</th><th>vs VWAP</th><th>Range position</th><th>Read</th></tr>
      ${c.rows.map(r => `<tr><td>${esc(r.name)}</td><td>${trFmt(r.last)}</td><td>${r.change_pct == null ? "–" : trGL(r.change_pct).replace("</span>", "%</span>")}</td><td>${esc(r.vs_vwap || "–")}</td><td>${r.range_pos}%</td><td>${esc(r.note)}</td></tr>`).join("")}</table></div>
      <h4>Setups so far: ${trGL(c.total_r).replace("</span>", "R</span>")}</h4>${trResults(c.results)}`;
  if (p) h += `<h3>Post-close summary (${esc(p.at)} IST)</h3>${trAiBox(p.ai)}
      <div class="tr-note"><b>Day: ${trGL(p.total_r).replace("</span>", "R</span>")} ≈ ${trGL(p.total_rupees).replace("</span>", " ₹</span>")}</b> <span class="muted small">${esc(p.basis)}</span></div>${trResults(p.results)}
      <h3>Prep list for ${esc(p.next_day)}</h3><ul>${p.checklist.map(x => `<li>${esc(x)}</li>`).join("")}</ul>
      <div class="tr-table"><table><tr><th>Symbol</th><th>Bias</th><th>PDH</th><th>PDL</th><th>Pivot</th><th>R1</th><th>S1</th><th>ATR</th><th>Watch</th></tr>
      ${p.prep.map(r => `<tr><td><b>${esc(r.name)}</b></td><td>${esc(r.bias)}</td><td>${trFmt(r.pdh)}</td><td>${trFmt(r.pdl)}</td><td>${trFmt(r.pivot)}</td><td>${trFmt(r.r1)}</td><td>${trFmt(r.s1)}</td><td>${trFmt(r.atr)}</td><td class="small">${esc(r.watch)}</td></tr>`).join("")}</table></div>
      <h4>Early candidates for tomorrow</h4><ul class="small">${p.candidates.map(x => `<li><b>${esc(x.name)}</b> ${esc(x.direction)} above/below ${trFmt(x.entry)}, SL ${trFmt(x.stop)}, T ${x.targets.map(trFmt).join(" / ")} (R:R ${x.rr}) – ${esc(x.reason)}</li>`).join("")}</ul>`;
  if (!c && !p) h += `<p class="muted">Closing analysis runs at 15:00 IST and the post-close summary at 15:30 IST.</p>`;
  return h;
}

function trAlerts(st) {
  const a = [...st.alerts].reverse();
  return a.length ? `<div class="tr-alerts">${a.map(x => `<div class="tr-alert ${esc(x.level)}"><span class="muted small">${esc(x.t)}</span> ${esc(x.text)}</div>`).join("")}</div>`
    : `<p class="muted">No alerts today.</p>`;
}

function trSettings(st) {
  const s = st.settings, P = st.providers, keys = s.ai_keys_set || {};
  const opt = (v, cur) => Object.entries(P).map(([k, p]) => `<option value="${k}" ${k === cur ? "selected" : ""}>${esc(p.label)}</option>`).join("");
  const fb = s.ai_fallback || [];
  const fbSel = i => `<select id="trFb${i}"><option value="">– none –</option>${opt(0, fb[i])}</select>`;
  return `<div class="tr-set">
    <h3>Watchlist & risk</h3>
    <div class="row"><label>Watchlist</label><textarea id="trWl" rows="2" placeholder="NIFTY, BANKNIFTY, RELIANCE, TCS">${esc((s.watchlist || []).map(x => x.replace(".NS", "").replace("^NSEI", "NIFTY").replace("^NSEBANK", "BANKNIFTY").replace("^BSESN", "SENSEX")).join(", "))}</textarea></div>
    <div class="row"><label>Capital (₹)</label><input id="trCap" type="number" min="0" value="${s.capital}"></div>
    <div class="row"><label>Risk per trade (%)</label><input id="trRisk" type="number" step="0.1" min="0.05" max="10" value="${s.risk_pct}"></div>
    <div class="row"><label>Max leverage (stocks)</label><input id="trLev" type="number" step="0.5" min="0.1" max="10" value="${s.max_leverage}"> </div>
    <div class="row"><label>Setups / backups</label><div class="hstack"><input id="trPrim" type="number" min="1" max="6" value="${s.primaries}" style="width:70px"> primaries, <input id="trBk" type="number" min="0" max="6" value="${s.backups}" style="width:70px"> backups each</div></div>
    <div class="row"><label>Min risk-reward</label><input id="trRR" type="number" step="0.1" value="${s.min_rr}"></div>
    <div class="row"><label>Entry window</label><div class="hstack">trigger within <input id="trTw" type="number" min="5" value="${s.trigger_window_min}" style="width:70px"> min · no entries after <input id="trNe" value="${esc(s.no_entry_after)}" style="width:70px"> · square-off alert <input id="trSq" value="${esc(s.square_off)}" style="width:70px"></div></div>
    <div class="row"><label>Check prices every</label><div class="hstack"><input id="trPoll" type="number" min="3" value="${s.poll_seconds}" style="width:70px"> seconds</div></div>
    <div class="row"><label>Index lot sizes</label><input id="trLots" value="${esc(Object.entries(s.lot_sizes || {}).map(([k, v]) => k + "=" + v).join(", "))}"></div>
    <div class="row"><label>Extra holidays</label><input id="trHol" placeholder="2027-03-22, …" value="${esc((s.extra_holidays || []).join(", "))}"></div>
    <div class="row"><label>News headlines</label><label class="tr-chk"><input type="checkbox" id="trNews" ${s.news ? "checked" : ""}> use free RSS (Google News, Economic Times)</label></div>
    <div class="row"><label>Desktop notifications</label><label class="tr-chk"><input type="checkbox" id="trNotify" ${s.notify ? "checked" : ""}> pop up alerts while Jiv is open</label></div>

    <h3>AI mode</h3>
    <p class="muted small">Local is the default and uses your Ollama model. Cloud keys stay in Jiv's config file on this computer only. Fallbacks are used only when a provider fails technically (error, timeout, broken output) – never after a refusal. The rules engine always checks AI setups and is the last fallback.</p>
    <div class="row"><label>Provider</label><select id="trProv">${opt(0, s.ai_provider)}</select></div>
    <div class="row"><label>Model</label><div class="hstack"><input id="trModel" list="trModels" placeholder="${esc(P[s.ai_provider]?.default_model || "(your Jiv chat model)")}" value="${esc((s.ai_models || {})[s.ai_provider] || "")}"><datalist id="trModels"></datalist>
      <button class="ghost small" id="trList">List models</button><button class="ghost small" id="trTest">Test</button></div></div>
    <div class="row" id="trKeyRow"><label>API key</label><input id="trKey" type="password" autocomplete="off" placeholder="${keys[s.ai_provider] ? "•••• saved – type to replace, '-' to remove" : "paste key"}"></div>
    <div class="row" id="trUrlRow"><label>Base URL</label><input id="trUrl" placeholder="https://host/v1" value="${esc(s.ai_base_url || "")}"></div>
    <div class="row"><label>Fallback order</label><div class="hstack">then ${fbSel(0)} then ${fbSel(1)} then <b>Rules engine</b></div></div>
    <div class="row"><label>AI timeout (s)</label><input id="trAiTo" type="number" min="10" value="${s.ai_timeout}"></div>
    <div id="trAiMsg" class="small"></div>

    <h3>Market data</h3>
    <p class="muted small">Free Yahoo Finance data is used by default (yfinance when installed). It can be delayed. Optional: your own Zerodha Kite Connect app (paid by Zerodha) for live quotes – Jiv uses it <b>read-only</b> and has no order code at all.</p>
    <div class="row"><label>Quotes from</label><select id="trSrc"><option value="auto" ${s.data_source === "auto" ? "selected" : ""}>Kite if connected, else Yahoo</option><option value="yahoo" ${s.data_source === "yahoo" ? "selected" : ""}>Yahoo only</option></select></div>
    <div class="row"><label>Kite API key</label><input id="trKk" value="${esc(s.kite_api_key || "")}" autocomplete="off"></div>
    <div class="row"><label>Kite API secret</label><input id="trKs" type="password" autocomplete="off" placeholder="${s.kite_secret_set ? "•••• saved" : "optional – needed to log in from Jiv"}"></div>
    <div class="row"><label>Access token</label><div class="hstack"><input id="trKt" type="password" autocomplete="off" placeholder="${s.kite_token_set ? "•••• saved " + esc(s.kite_token_date || "") + " (expires ~6 AM daily)" : "paste, or use request token below"}">
      ${s.kite_api_key ? `<a href="https://kite.zerodha.com/connect/login?v=3&api_key=${encodeURIComponent(s.kite_api_key)}" target="_blank" rel="noopener">Log in to Kite ↗</a>` : ""}</div></div>
    <div class="row"><label>Request token</label><div class="hstack"><input id="trKr" placeholder="request_token from the redirect URL"><button class="ghost small" id="trKgo">Get access token</button></div></div>
    <div class="hstack"><button class="primary" id="trSaveBtn">Save settings</button><span id="trSaved" class="muted small"></span></div>
  </div>`;
}

function trBindSettings() {
  const prov = () => $("#trProv").value;
  const upd = () => { const p = TR.st.providers[prov()]; $("#trKeyRow").style.display = p.key || prov() === "custom" ? "" : "none";
    $("#trUrlRow").style.display = prov() === "custom" ? "" : "none";
    $("#trModel").value = (TR.st.settings.ai_models || {})[prov()] || ""; $("#trModel").placeholder = p.default_model || "(your Jiv chat model)";
    $("#trKey").placeholder = (TR.st.settings.ai_keys_set || {})[prov()] ? "•••• saved – type to replace, '-' to remove" : "paste key"; $("#trKey").value = ""; };
  $("#trProv").onchange = upd; upd();
  $("#trList").onclick = async () => { await trSaveForm(true); try { const r = await api("/api/trade/ai/models", { method: "POST", body: { provider: prov() } });
      $("#trModels").innerHTML = r.models.map(m => `<option value="${esc(m)}">`).join(""); $("#trAiMsg").innerHTML = `<span class="ok-note">${r.models.length} models found – pick one in the Model box.</span>`; }
    catch (e) { $("#trAiMsg").innerHTML = `<span class="err">${esc(e.message)}</span>`; } };
  $("#trTest").onclick = async () => { await trSaveForm(true); $("#trAiMsg").textContent = "Testing…"; const r = await api("/api/trade/ai/test", { method: "POST", body: { provider: prov() } });
    $("#trAiMsg").innerHTML = r.ok ? `<span class="ok-note">✓ ${esc(r.provider)} · ${esc(r.model)} answered.</span>` : `<span class="err">✗ ${esc(r.error)}</span>`; };
  $("#trSaveBtn").onclick = () => trSaveForm();
  $("#trKgo").onclick = async () => { await trSaveForm(true); try { await api("/api/trade/kite/session", { method: "POST", body: { request_token: $("#trKr").value } });
      $("#trSaved").innerHTML = '<span class="ok-note">Kite connected (read-only quotes).</span>'; trLoad(); } catch (e) { $("#trSaved").innerHTML = `<span class="err">${esc(e.message)}</span>`; } };
}

async function trSaveForm(quiet) {
  const p = $("#trProv").value, lots = {};
  $("#trLots").value.split(",").forEach(x => { const [k, v] = x.split("="); if (k && v) lots[k.trim().toUpperCase()] = v.trim(); });
  const body = { trade_watchlist: $("#trWl").value, trade_capital: $("#trCap").value, trade_risk_pct: $("#trRisk").value, trade_max_leverage: $("#trLev").value,
    trade_primaries: $("#trPrim").value, trade_backups: $("#trBk").value, trade_min_rr: $("#trRR").value, trade_trigger_window_min: $("#trTw").value,
    trade_no_entry_after: $("#trNe").value, trade_square_off: $("#trSq").value, trade_poll_seconds: $("#trPoll").value, trade_lot_sizes: lots,
    trade_extra_holidays: $("#trHol").value, trade_news: $("#trNews").checked, trade_notify: $("#trNotify").checked,
    trade_ai_provider: p, trade_ai_models: { [p]: $("#trModel").value }, trade_ai_keys: { [p]: $("#trKey").value }, trade_ai_base_url: $("#trUrl").value,
    trade_ai_fallback: [$("#trFb0").value, $("#trFb1").value].filter(Boolean), trade_ai_timeout: $("#trAiTo").value,
    trade_data_source: $("#trSrc").value, trade_kite_api_key: $("#trKk").value, trade_kite_api_secret: $("#trKs").value, trade_kite_access_token: $("#trKt").value };
  try { TR.st = await api("/api/trade/settings", { method: "POST", body }); $("#trKey").value = ""; $("#trKs").value = ""; $("#trKt").value = "";
    if (!quiet) { $("#trSaved").innerHTML = '<span class="ok-note">Saved.</span>'; }
    if (body.trade_notify && "Notification" in window && Notification.permission === "default") Notification.requestPermission();
  } catch (e) { $("#trSaved").innerHTML = `<span class="err">${esc(e.message)}</span>`; }
}

async function trSave(body) { try { TR.st = await api("/api/trade/settings", { method: "POST", body }); } catch (e) { } trLoad(); }

function trBadge(seq) {
  const b = $("#trBadge"); if (!b) return;
  const last = +localStorage.getItem("jivTradeSeen") || 0, date = localStorage.getItem("jivTradeDate");
  if (TR.st && date !== TR.st.date) { localStorage.setItem("jivTradeDate", TR.st.date); localStorage.setItem("jivTradeSeen", 0); }
  const n = Math.max(0, seq - (date === TR.st?.date ? last : 0));
  b.className = n ? "tag warn clickable" : "hidden"; b.textContent = `📈 ${n} trading alert${n > 1 ? "s" : ""}`;
  if (n && TR.st?.settings?.notify && "Notification" in window && Notification.permission === "granted") {
    (TR.st.alerts || []).filter(a => a.id > TR.seen && a.id > last).slice(-3).forEach(a => new Notification("Jiv trading", { body: a.text }));
  }
  TR.seen = Math.max(TR.seen, seq);
  if (TR.tab === "alerts" && $("#trBody")) localStorage.setItem("jivTradeSeen", seq);
}

document.addEventListener("click", async e => {
  const t = e.target.closest("[data-trrun],[data-trcopy],[data-trskip],#trBadge");
  if (!t) return;
  if (t.id === "trBadge") { localStorage.setItem("jivTradeSeen", TR.st?.alert_seq || 0); openTrading("alerts"); return; }
  if (t.dataset.trrun) { t.disabled = true; t.textContent = "Working…"; try { const r = await api("/api/trade/run/" + t.dataset.trrun, { method: "POST" });
      if (r.busy) alert("Jiv is already running " + r.busy + " – try again in a moment."); } catch (err) { alert(err.message); } await trLoad(); return; }
  if (t.dataset.trskip) { await api(`/api/trade/setups/${encodeURIComponent(t.dataset.trskip)}/skip`, { method: "POST" }); await trLoad(); return; }
  if (t.dataset.trcopy) {
    const st = Object.values(TR.st.slots).flatMap(s => [s.active_setup, ...s.backups, ...s.past]).find(x => x && x.id === t.dataset.trcopy);
    if (!st) return;
    try { await navigator.clipboard.writeText(st.order_text); } catch { const ta = document.createElement("textarea"); ta.value = st.order_text; document.body.appendChild(ta); ta.select(); document.execCommand("copy"); ta.remove(); }
    t.textContent = "✓ Copied – paste into Kite yourself"; setTimeout(() => { t.textContent = "📋 Copy order details for Zerodha"; }, 2500);
  }
});

document.addEventListener("DOMContentLoaded", () => {
  const b = document.getElementById("openTrading"); if (b) b.onclick = () => openTrading();
  const poll = async () => { if ($("#trBody")) return; try { const st = await api("/api/trade/state?since=" + (TR.st?.alert_seq || 0)); TR.st = { ...(TR.st || {}), ...st, alerts: st.alerts }; trBadge(st.alert_seq); } catch { } };
  setTimeout(poll, 2500); TR.badgePoll = setInterval(poll, 15000);
});
