// Jiv 1.18.0 — Jarvis Holographic HUD controller: centerpiece orb, topbar orb, live telemetry, butler greeting.
(function () {
  const J = {
    state: 'idle',
    hw: null,
    hwPromise: null,
    clockTimer: null,
  };

  function esc(s) { return String(s || '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
  function token() { return typeof TOKEN !== 'undefined' ? TOKEN : (window.JIV_TOKEN || ''); }

  function orbSvg(large) {
    if (!large) {
      return '<svg viewBox="0 0 40 40" aria-hidden="true">' +
        '<circle class="orb-ring-outer" cx="20" cy="20" r="17" fill="none" stroke="var(--accent)" stroke-width="1.4" stroke-dasharray="7 4 2 4" opacity="0.85"/>' +
        '<circle class="orb-ring-inner" cx="20" cy="20" r="12" fill="none" stroke="var(--accent2)" stroke-width="1.2" stroke-dasharray="4 3" opacity="0.75"/>' +
        '<circle class="orb-core" cx="20" cy="20" r="6.5" fill="var(--accent)" opacity="0.92"/>' +
        '<circle cx="20" cy="20" r="3" fill="#e6f7ff"/></svg>';
    }
    // Original geometric concentric HUD reactor rings + tick marks
    let ticks = '';
    for (let i = 0; i < 36; i++) {
      const deg = i * 10;
      const len = i % 3 === 0 ? 8 : 4;
      ticks += '<line x1="100" y1="10" x2="100" y2="' + (10 + len) + '" stroke="var(--accent)" stroke-width="' + (i % 3 === 0 ? '1.6' : '0.9') + '" opacity="0.65" transform="rotate(' + deg + ' 100 100)"/>';
    }
    return '<svg viewBox="0 0 200 200" aria-hidden="true">' +
      '<defs><radialGradient id="jivOrbGrad" cx="50%" cy="50%" r="50%">' +
        '<stop offset="0%" stop-color="#ffffff" stop-opacity="0.98"/>' +
        '<stop offset="35%" stop-color="var(--accent2)" stop-opacity="0.92"/>' +
        '<stop offset="70%" stop-color="var(--accent)" stop-opacity="0.55"/>' +
        '<stop offset="100%" stop-color="var(--accent)" stop-opacity="0"/>' +
      '</radialGradient></defs>' +
      '<circle class="orb-halo" cx="100" cy="100" r="94" fill="url(#jivOrbGrad)" opacity="0.28"/>' +
      '<g class="orb-ring-outer">' + ticks +
        '<circle cx="100" cy="100" r="88" fill="none" stroke="var(--accent)" stroke-width="1.4" stroke-dasharray="26 10 8 10" opacity="0.8"/>' +
      '</g>' +
      '<g class="orb-ring-mid">' +
        '<circle cx="100" cy="100" r="70" fill="none" stroke="var(--accent2)" stroke-width="2.2" stroke-dasharray="18 8 4 8" opacity="0.88"/>' +
        '<circle cx="100" cy="100" r="62" fill="none" stroke="var(--accent)" stroke-width="1" stroke-dasharray="3 5" opacity="0.65"/>' +
      '</g>' +
      '<g class="orb-ring-inner">' +
        '<circle cx="100" cy="100" r="48" fill="none" stroke="var(--accent)" stroke-width="2.6" stroke-dasharray="22 12" opacity="0.92"/>' +
        '<polygon points="100,62 133,119 67,119" fill="none" stroke="var(--accent2)" stroke-width="1.3" opacity="0.55"/>' +
      '</g>' +
      '<g class="orb-core">' +
        '<circle cx="100" cy="100" r="34" fill="url(#jivOrbGrad)"/>' +
        '<circle cx="100" cy="100" r="20" fill="none" stroke="#e6f7ff" stroke-width="1.6" opacity="0.9"/>' +
        '<circle cx="100" cy="100" r="10" fill="#e6f7ff" opacity="0.95"/>' +
      '</g>' +
    '</svg>';
  }

  function butlerGreeting(cfg, agentName) {
    cfg = cfg || {};
    const name = agentName || 'Jiv';
    if (cfg.butler_greeting === false) return "Hi, I'm " + name + '.';
    const hr = new Date().getHours();
    const part = hr < 12 ? 'Good morning' : hr < 17 ? 'Good afternoon' : 'Good evening';
    const addr = String(cfg.form_of_address !== undefined ? cfg.form_of_address : 'sir').trim();
    return addr ? (part + ', ' + addr + '.') : (part + '.');
  }

  function formatLocalClock() {
    const now = new Date();
    const time = now.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: true });
    const date = now.toLocaleDateString([], { weekday: 'short', day: '2-digit', month: 'short', year: 'numeric' });
    let tz = '';
    try {
      const offMin = -now.getTimezoneOffset();
      tz = offMin === 330 ? 'IST' : (Intl.DateTimeFormat().resolvedOptions().timeZone || 'Local').split('/').pop();
    } catch (e) { tz = 'Local'; }
    return { time: time, date: date, tz: tz };
  }

  async function fetchHardware() {
    if (J.hw) return J.hw;
    if (J.hwPromise) return J.hwPromise;
    J.hwPromise = fetch('/api/setup/hardware', { headers: { 'X-Jiv-Token': token() } })
      .then(r => r.ok ? r.json() : null)
      .then(d => { J.hw = d; updateHudReadouts(); return d; })
      .catch(() => null);
    return J.hwPromise;
  }

  function updateHudReadouts() {
    const hw = J.hw && (J.hw.hardware || J.hw);
    const cpuEl = document.getElementById('hudCpu');
    const ramEl = document.getElementById('hudRam');
    const gpuEl = document.getElementById('hudGpu');
    if (hw) {
      if (cpuEl) {
        const c = hw.cpu || {};
        const cores = c.cores ? (c.cores + ' cores') : '';
        const model = (c.name || c.brand || c.arch || 'CPU').replace(/\(R\)|\(TM\)|CPU|Processor/gi, '').trim();
        cpuEl.textContent = (model.slice(0, 18) + (cores ? ' · ' + cores : '')).trim() || 'Detected';
        cpuEl.title = model;
      }
      if (ramEl) {
        const r = hw.ram || {};
        const totVal = r.total_gb || hw.ram_gb || hw.ram_total_gb || 0;
        const availVal = r.available_gb || r.free_gb || hw.ram_free_gb || 0;
        const tot = totVal ? Number(totVal).toFixed(1) + ' GB' : '—';
        const avail = availVal ? ' (' + Number(availVal).toFixed(1) + ' free)' : '';
        ramEl.textContent = tot + avail;
      }
      if (gpuEl) {
        const gs = (hw.gpus && hw.gpus.length) ? hw.gpus : (hw.gpu ? [hw.gpu] : []);
        const best = gs[0];
        if (best && (best.name || best.vram_gb)) {
          const gname = String(best.name || 'GPU').replace(/NVIDIA GeForce |AMD Radeon /i, '').slice(0, 16);
          const vram = best.vram_gb ? (' · ' + Number(best.vram_gb).toFixed(0) + ' GB') : '';
          gpuEl.textContent = gname + vram;
          gpuEl.title = (best.name || '') + vram;
        } else { gpuEl.textContent = 'Integrated / CPU'; }
      }
    }
    const modEl = document.getElementById('hudModel');
    if (modEl && typeof S !== 'undefined' && S.state && S.state.config) {
      modEl.textContent = S.state.config.model || 'No model selected';
    }
    const stEl = document.getElementById('hudVoiceState');
    if (stEl) stEl.textContent = J.state.toUpperCase();
    const clk = formatLocalClock();
    const tEl = document.getElementById('hudTime'); if (tEl) tEl.textContent = clk.time + ' ' + clk.tz;
    const dEl = document.getElementById('hudDate'); if (dEl) dEl.textContent = clk.date;
  }

  function setOrbState(next) {
    J.state = next || 'idle';
    const top = document.getElementById('topOrb');
    if (top) top.dataset.state = J.state;
    const main = document.getElementById('jarvisOrb');
    if (main) main.dataset.state = J.state;
    const tag = document.getElementById('orbStateTag');
    if (tag) tag.textContent = { idle: 'STANDBY · CLICK TO SPEAK', listening: 'LISTENING…', thinking: 'PROCESSING…', speaking: 'SPEAKING…' }[J.state] || J.state.toUpperCase();
    const stEl = document.getElementById('hudVoiceState');
    if (stEl) stEl.textContent = J.state.toUpperCase();
    window.dispatchEvent(new CustomEvent('jiv:orb-state', { detail: { state: J.state } }));
  }

  function setOrbLevel(rms) {
    const main = document.getElementById('jarvisOrb');
    if (!main) return;
    const scale = (1.0 + Math.min(0.28, (Number(rms) || 0) * 1.9)).toFixed(3);
    main.style.setProperty('--orb-scale', scale);
    window.dispatchEvent(new CustomEvent('jiv:orb-state', { detail: { state: J.state, level: Number(rms) || 0 } }));
  }

  function onOrbClick() {
    if (!window.JivVoice) return;
    if (window.JivVoice.state && window.JivVoice.state.listening) window.JivVoice.stopListening(true);
    else window.JivVoice.startListening({ auto: false });
  }

  function mountTopOrb() {
    const top = document.getElementById('topOrb');
    if (!top || top.dataset.mounted) return;
    top.dataset.mounted = '1';
    top.dataset.state = J.state;
    top.innerHTML = orbSvg(false);
    top.addEventListener('click', onOrbClick);
  }

  function renderHome(container, cfg, agentName) {
    if (!container) return;
    const greeting = butlerGreeting(cfg, agentName);
    const clk = formatLocalClock();
    const modelName = (cfg && cfg.model) || 'Not configured';
    const needSetup = !(cfg && cfg.model);
    const suggs = ["What's my system info?", 'List the files in my Downloads folder', 'Create an agent called Scout that researches topics on the web', 'Search the web for the latest Ollama release'];
    container.innerHTML = '<div class="jarvis-hero" id="jarvisHero">' +
      '<div class="jarvis-hud-grid">' +
        '<div class="hud-panel" aria-label="System telemetry">' +
          '<div class="hud-title">SYS // TELEMETRY</div>' +
          '<div class="hud-row"><span class="hud-k">CPU</span><span class="hud-v" id="hudCpu">Scanning…</span></div>' +
          '<div class="hud-row"><span class="hud-k">RAM</span><span class="hud-v" id="hudRam">Scanning…</span></div>' +
          '<div class="hud-row"><span class="hud-k">GPU</span><span class="hud-v" id="hudGpu">Scanning…</span></div>' +
        '</div>' +
        '<div class="jarvis-orb-wrap">' +
          '<button type="button" id="jarvisOrb" class="jarvis-orb" data-state="' + esc(J.state) + '" title="Click to speak a command (Ctrl+Space)" aria-label="Jiv voice orb — click to speak">' + orbSvg(true) + '</button>' +
          '<div class="orb-state-tag" id="orbStateTag">STANDBY · CLICK TO SPEAK</div>' +
        '</div>' +
        '<div class="hud-panel" aria-label="Active core status">' +
          '<div class="hud-title">CORE // STATUS</div>' +
          '<div class="hud-row"><span class="hud-k">MODEL</span><span class="hud-v" id="hudModel">' + esc(modelName) + '</span></div>' +
          '<div class="hud-row"><span class="hud-k">TIME</span><span class="hud-v" id="hudTime">' + esc(clk.time + ' ' + clk.tz) + '</span></div>' +
          '<div class="hud-row"><span class="hud-k">DATE</span><span class="hud-v" id="hudDate">' + esc(clk.date) + '</span></div>' +
          '<div class="hud-row"><span class="hud-k">VOICE</span><span class="hud-v" id="hudVoiceState">' + esc(J.state.toUpperCase()) + '</span></div>' +
        '</div>' +
      '</div>' +
      '<h1 class="jarvis-greeting">' + esc(greeting) + '</h1>' +
      '<div class="jarvis-sub">Jiv is online and local on your PC. Click the orb, press <b>Ctrl+Space</b>, or type below — I will always ask before changing anything.</div>' +
      (needSetup ? '<p><button class="primary" data-setupcenter="1">Automated Setup Center →</button> <button data-wizard="1">Quick Chat Wizard</button> <button data-opensettings="1">Settings</button></p>' : '') +
      '<div class="sugg">' + suggs.map(s => '<button data-sugg="' + esc(s) + '">' + esc(s) + '</button>').join('') + '</div>' +
    '</div>';
    const orb = document.getElementById('jarvisOrb');
    if (orb) orb.addEventListener('click', onOrbClick);
    fetchHardware();
    updateHudReadouts();
    if (!J.clockTimer) J.clockTimer = setInterval(updateHudReadouts, 1000);
  }

  function applyTheme(theme, reduceEffects) {
    const t = (theme === 'ivory' || theme === 'dark' || theme === 'light' || theme === 'jarvis') ? theme : 'ivory';
    document.documentElement.dataset.theme = t;
    document.documentElement.dataset.reduceEffects = reduceEffects ? '1' : '0';
    if (window.jivIcons && typeof window.jivIcons.setTheme === 'function') window.jivIcons.setTheme(t);
    const fav = document.querySelector('link[rel="icon"]');
    if (fav) fav.href = t === 'jarvis' ? '/static/favicon-cyan.png' : t === 'ivory' ? '/static/favicon-ivory.png' : '/static/favicon.png';
    const tc = document.querySelector('meta[name="theme-color"]');
    if (tc) tc.content = t === 'ivory' ? '#FAF9F6' : t === 'light' ? '#e9e6e5' : t === 'jarvis' ? '#030812' : '#0a0a0a';
  }

  window.addEventListener('jiv:voice-state', (ev) => {
    const st = ev && ev.detail && ev.detail.state;
    if (st) setOrbState(st);
  });
  window.addEventListener('jiv:voice-level', (ev) => {
    setOrbLevel(ev && ev.detail && ev.detail.rms);
  });
  window.addEventListener('jiv:thinking', (ev) => {
    const busy = !!(ev && ev.detail && ev.detail.busy);
    if (busy) setOrbState('thinking');
    else if (J.state === 'thinking') setOrbState('idle');
  });

  window.JivJarvis = {
    renderHome: renderHome,
    applyTheme: applyTheme,
    setOrbState: setOrbState,
    setOrbLevel: setOrbLevel,
    butlerGreeting: butlerGreeting,
    mountTopOrb: mountTopOrb,
  };

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', mountTopOrb);
  else mountTopOrb();
})();
