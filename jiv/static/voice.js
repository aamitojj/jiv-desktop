// Jiv 1.17.0 — Offline Voice Commands (STT), Wake Word ("Hey Jiv"), Hands-Free Mode, and Speech Output (TTS).
// Audio stays 100% local on this PC. Voice commands run through the exact same chat & approval pipeline as typed text.
(function () {
  const V = {
    cfg: {
      voice_enabled: true,
      voice_speak_replies: 'voice_only',
      voice_stt_engine: 'auto',
      voice_stt_model: 'auto',
      voice_language: 'auto',
      voice_tts_engine: 'auto',
      voice_tts_voice: 'auto',
      voice_speed: 1.0,
      voice_input_device: 'default',
      voice_wake_word: false,
      voice_hands_free: false,
      voice_vad_silence_ms: 1300,
    },
    status: null,
    listening: false,
    speaking: false,
    wakeActive: false,
    wakeBusy: false,
    transcribing: false,
    _stream: null, _ctx: null, _proc: null, _chunks: [], _sampleRate: 48000,
    _hadSpeech: false, _lastSpeechAt: 0, _startedAt: 0,
    _audioEl: null, _audioUrl: null,
    _wakeStream: null, _wakeCtx: null, _wakeProc: null, _wakeBuf: [], _wakeSpeechAt: 0,
    _holdTimer: null, _isHold: false,
  };

  function el(id) { return document.getElementById(id); }
  function escHtml(s) { return String(s || '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c])); }
  function token() { return typeof TOKEN !== 'undefined' ? TOKEN : (window.JIV_TOKEN || ''); }

  async function vApi(url, opts) {
    opts = opts || {};
    const headers = Object.assign({ 'X-Jiv-Token': token() }, opts.headers || {});
    let body = opts.body;
    if (body && !(body instanceof Blob) && !(body instanceof ArrayBuffer) && !(body instanceof Uint8Array) && typeof body !== 'string') {
      headers['Content-Type'] = 'application/json';
      body = JSON.stringify(body);
    }
    const r = await fetch(url, { method: opts.method || 'GET', headers: headers, body: body });
    if (!r.ok) {
      let msg = r.statusText;
      try { const j = await r.json(); msg = j.error || j.detail || msg; } catch (e) {}
      throw new Error(msg);
    }
    return r;
  }

  function downsampleTo16k(chunks, srcRate) {
    let total = 0;
    for (const c of chunks) total += c.length;
    const merged = new Float32Array(total);
    let off = 0;
    for (const c of chunks) { merged.set(c, off); off += c.length; }
    if (srcRate === 16000) return merged;
    const ratio = srcRate / 16000;
    const outLen = Math.max(1, Math.floor(merged.length / ratio));
    const out = new Float32Array(outLen);
    for (let i = 0; i < outLen; i++) {
      const start = Math.floor(i * ratio);
      const end = Math.min(merged.length, Math.floor((i + 1) * ratio));
      let sum = 0;
      for (let j = start; j < end; j++) sum += merged[j];
      out[i] = end > start ? sum / (end - start) : (merged[start] || 0);
    }
    return out;
  }

  function encodeWav16k(chunks, srcRate) {
    const samples = downsampleTo16k(chunks, srcRate);
    const buf = new ArrayBuffer(44 + samples.length * 2);
    const view = new DataView(buf);
    const writeStr = (o, s) => { for (let i = 0; i < s.length; i++) view.setUint8(o + i, s.charCodeAt(i)); };
    writeStr(0, 'RIFF'); view.setUint32(4, 36 + samples.length * 2, true);
    writeStr(8, 'WAVE'); writeStr(12, 'fmt ');
    view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
    view.setUint32(24, 16000, true); view.setUint32(28, 32000, true);
    view.setUint16(32, 2, true); view.setUint16(34, 16, true);
    writeStr(36, 'data'); view.setUint32(40, samples.length * 2, true);
    let idx = 44;
    for (let i = 0; i < samples.length; i++) {
      const s = Math.max(-1, Math.min(1, samples[i]));
      view.setInt16(idx, s < 0 ? s * 0x8000 : s * 0x7fff, true);
      idx += 2;
    }
    return new Blob([buf], { type: 'audio/wav' });
  }

  function setBar(mode, text, extraHtml) {
    const bar = el('voiceBar');
    if (!bar) return;
    if (!mode) { bar.classList.add('hidden'); bar.dataset.mode = ''; return; }
    bar.classList.remove('hidden');
    bar.dataset.mode = mode;
    const label = el('voiceBarText'); if (label) label.textContent = text || '';
    const extra = el('voiceBarExtra'); if (extra) extra.innerHTML = extraHtml || '';
  }

  function setLevel(rms) {
    const lvl = el('voiceLevel');
    if (lvl) lvl.style.width = Math.min(100, Math.round(rms * 450)) + '%';
    window.dispatchEvent(new CustomEvent('jiv:voice-level', { detail: { rms: rms } }));
  }

  function syncButtons() {
    const mic = el('micBtn'), hf = el('handsFreeBtn'), stopSp = el('stopSpeakBtn'), wakeInd = el('wakeIndicator');
    if (mic) {
      mic.classList.toggle('voice-live', V.listening);
      mic.setAttribute('aria-pressed', V.listening ? 'true' : 'false');
      mic.title = V.listening ? 'Stop listening (Ctrl+Space or Esc)' : 'Speak a command — click or hold (Ctrl+Space)';
    }
    if (hf) {
      hf.classList.toggle('voice-on', !!V.cfg.voice_hands_free);
      hf.setAttribute('aria-pressed', V.cfg.voice_hands_free ? 'true' : 'false');
      hf.title = V.cfg.voice_hands_free ? 'Hands-free ON — listens again after Jiv speaks' : 'Hands-free OFF — click to listen again after Jiv speaks';
    }
    if (stopSp) stopSp.classList.toggle('hidden', !V.speaking);
    if (wakeInd) wakeInd.classList.toggle('hidden', !V.wakeActive);
    const orbState = V.listening ? 'listening' : (V.speaking ? 'speaking' : 'idle');
    window.dispatchEvent(new CustomEvent('jiv:voice-state', { detail: { state: orbState } }));
  }

  function stopSpeaking(userCancelled) {
    if (userCancelled === undefined) userCancelled = true;
    const was = V.speaking;
    V.speaking = false;
    if (V._audioEl) { try { V._audioEl.pause(); V._audioEl.currentTime = 0; } catch (e) {} V._audioEl = null; }
    if (V._audioUrl) { try { URL.revokeObjectURL(V._audioUrl); } catch (e) {} V._audioUrl = null; }
    try { if ('speechSynthesis' in window) window.speechSynthesis.cancel(); } catch (e) {}
    if (was && userCancelled) setBar('', '');
    syncButtons();
  }

  async function speakText(text, opts) {
    opts = opts || {};
    if (!text || !text.trim()) return;
    stopSpeaking(false);
    V.speaking = true;
    syncButtons();
    setBar('speaking', 'Speaking… (Esc or Stop to interrupt)');
    const onFinish = (cancelled) => {
      V.speaking = false;
      syncButtons();
      if (!V.listening) setBar('', '');
      if (!cancelled && V.cfg.voice_hands_free && !opts.noFollowUp && !(typeof S !== 'undefined' && S.busy)) {
        setTimeout(() => { if (V.cfg.voice_hands_free && !V.listening && !V.speaking) startListening({ auto: true }); }, 350);
      }
    };
    try {
      const resp = await vApi('/api/voice/speak', {
        method: 'POST',
        body: {
          text: text,
          voice: opts.voice || V.cfg.voice_tts_voice,
          speed: opts.speed || V.cfg.voice_speed,
          language: opts.language || V.cfg.voice_language,
          engine: opts.engine || V.cfg.voice_tts_engine,
        },
      });
      if (!V.speaking) return;
      const ct = (resp.headers.get('content-type') || '').toLowerCase();
      if (ct.includes('audio/')) {
        const blob = await resp.blob();
        if (!V.speaking) return;
        const url = URL.createObjectURL(blob);
        V._audioUrl = url;
        const audio = new Audio(url);
        V._audioEl = audio;
        audio.onended = () => { if (V._audioUrl === url) { URL.revokeObjectURL(url); V._audioUrl = null; } V._audioEl = null; onFinish(false); };
        audio.onerror = () => onFinish(true);
        await audio.play();
        return;
      }
      const data = await resp.json();
      if (!V.speaking || data.empty || !data.clean_text) { onFinish(false); return; }
      if ('speechSynthesis' in window) {
        const u = new SpeechSynthesisUtterance(data.clean_text);
        u.rate = Math.max(0.6, Math.min(1.8, Number(data.speed || V.cfg.voice_speed || 1.0)));
        u.lang = data.language === 'hi' ? 'hi-IN' : 'en-US';
        u.onend = () => onFinish(false);
        u.onerror = () => onFinish(true);
        window.speechSynthesis.cancel();
        window.speechSynthesis.speak(u);
      } else { onFinish(true); }
    } catch (e) { onFinish(true); }
  }

  async function getMicStream() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error('Microphone access is not available in this window.');
    }
    const dev = V.cfg.voice_input_device;
    const audioConstraint = dev && dev !== 'default'
      ? { deviceId: { exact: dev }, echoCancellation: true, noiseSuppression: true }
      : { echoCancellation: true, noiseSuppression: true };
    try { return await navigator.mediaDevices.getUserMedia({ audio: audioConstraint }); }
    catch (e) {
      if (dev && dev !== 'default') return await navigator.mediaDevices.getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true } });
      throw e;
    }
  }

  async function startListening(opts) {
    opts = opts || {};
    if (V.listening || V.transcribing) return;
    if (V.speaking) stopSpeaking(false);
    const resumeWake = V.wakeActive;
    if (resumeWake) stopWakeLoop(false);
    try {
      const stream = await getMicStream();
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioCtx();
      const src = ctx.createMediaStreamSource(stream);
      const proc = ctx.createScriptProcessor(4096, 1, 1);
      V._stream = stream; V._ctx = ctx; V._proc = proc; V._chunks = [];
      V._sampleRate = ctx.sampleRate || 48000; V._hadSpeech = false;
      V._startedAt = Date.now(); V._lastSpeechAt = Date.now(); V.listening = true;
      syncButtons();
      setBar('listening', opts.auto ? 'Listening for follow-up… (Esc to cancel)' : 'Listening… speak now (Esc to cancel)');
      const silenceMs = Math.max(600, Number(V.cfg.voice_vad_silence_ms || 1300));
      proc.onaudioprocess = (ev) => {
        if (!V.listening) return;
        const input = ev.inputBuffer.getChannelData(0);
        V._chunks.push(new Float32Array(input));
        let sq = 0; for (let i = 0; i < input.length; i++) sq += input[i] * input[i];
        const rms = Math.sqrt(sq / input.length);
        setLevel(rms);
        const now = Date.now();
        if (rms >= 0.015) { V._hadSpeech = true; V._lastSpeechAt = now; }
        if (!V._isHold && V._hadSpeech && (now - V._lastSpeechAt) >= silenceMs) stopListening(true);
        else if (!V._isHold && !V._hadSpeech && (now - V._startedAt) >= 8000) stopListening(false);
        else if ((now - V._startedAt) >= 45000) stopListening(true);
      };
      src.connect(proc); proc.connect(ctx.destination);
    } catch (e) {
      V.listening = false; syncButtons();
      setBar('error', 'Mic error: ' + (e.message || e));
      setTimeout(() => { if (!V.listening && !V.speaking) setBar('', ''); }, 5000);
      if (resumeWake && V.cfg.voice_wake_word) startWakeLoop();
    }
  }

  async function stopListening(transcribe) {
    if (transcribe === undefined) transcribe = true;
    if (!V.listening) return;
    V.listening = false; V._isHold = false;
    const chunks = V._chunks, sr = V._sampleRate; V._chunks = [];
    if (V._proc) { try { V._proc.disconnect(); } catch (e) {} V._proc = null; }
    if (V._ctx) { try { V._ctx.close(); } catch (e) {} V._ctx = null; }
    if (V._stream) { try { V._stream.getTracks().forEach(t => t.stop()); } catch (e) {} V._stream = null; }
    setLevel(0); syncButtons();
    if (!transcribe || !chunks.length) { setBar('', ''); if (V.cfg.voice_wake_word) startWakeLoop(); return; }
    V.transcribing = true;
    setBar('transcribing', 'Transcribing locally…');
    try {
      const wavBlob = encodeWav16k(chunks, sr);
      const resp = await vApi('/api/voice/transcribe?language=' + encodeURIComponent(V.cfg.voice_language || 'auto'), {
        method: 'POST', headers: { 'Content-Type': 'audio/wav' }, body: wavBlob,
      });
      const data = await resp.json();
      V.transcribing = false;
      if (data.needs_install) {
        setBar('error', data.error || 'Install an offline speech model first.',
          ' <button type="button" class="primary small" id="voiceQuickInstall">Install Voice Model</button>');
        const btn = el('voiceQuickInstall'); if (btn) btn.onclick = () => promptInstallVoiceModels();
        if (V.cfg.voice_wake_word) startWakeLoop();
        return;
      }
      if (!data.ok || data.empty || !data.text) {
        setBar('info', 'Did not catch that — try speaking a little closer to the mic.');
        setTimeout(() => { if (!V.listening && !V.speaking) setBar('', ''); }, 3000);
        if (V.cfg.voice_wake_word) startWakeLoop();
        return;
      }
      handleTranscript(data.text, data.confirmation);
    } catch (e) {
      V.transcribing = false;
      setBar('error', 'Transcription failed: ' + (e.message || e));
      setTimeout(() => { if (!V.listening && !V.speaking) setBar('', ''); }, 4500);
    }
    if (V.cfg.voice_wake_word) startWakeLoop();
  }

  function handleTranscript(text, confirmation) {
    const clean = (text || '').trim();
    if (!clean) return;
    const pendingPerm = document.querySelector('.perm:not(.done)');
    if (pendingPerm && (confirmation === 'allow' || confirmation === 'deny')) {
      const targetBtn = pendingPerm.querySelector(confirmation === 'allow' ? '[data-perm="once"]' : '[data-perm="deny"]');
      if (targetBtn && !targetBtn.disabled) {
        const label = confirmation === 'allow' ? 'Allow once' : 'Deny';
        setBar('info', 'Heard: "' + clean + '" -> ' + label);
        const badge = document.createElement('div');
        badge.className = 'muted small voice-confirm-note';
        badge.textContent = 'Voice confirmation heard: "' + clean + '" (' + label + ')';
        pendingPerm.appendChild(badge);
        targetBtn.click();
        setTimeout(() => { if (!V.listening && !V.speaking) setBar('', ''); }, 3500);
        return;
      }
    }
    setBar('info', 'Heard: "' + clean + '"');
    const inp = el('input');
    if (inp) { inp.value = clean; if (typeof autosize === 'function') autosize(); }
    setTimeout(() => {
      if (typeof send === 'function') send(clean, { voice: true });
      if (!V.listening && !V.speaking) setBar('', '');
    }, 150);
  }

  async function startWakeLoop() {
    if (!V.cfg.voice_wake_word || V.wakeActive || V.listening) return;
    try {
      const stream = await getMicStream();
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      const ctx = new AudioCtx();
      const src = ctx.createMediaStreamSource(stream);
      const proc = ctx.createScriptProcessor(4096, 1, 1);
      V._wakeStream = stream; V._wakeCtx = ctx; V._wakeProc = proc; V._wakeBuf = []; V._wakeSpeechAt = 0; V.wakeActive = true;
      syncButtons();
      const maxFrames = Math.ceil((ctx.sampleRate || 48000) * 2.2 / 4096);
      proc.onaudioprocess = (ev) => {
        if (!V.wakeActive || V.listening || V.speaking || V.wakeBusy) return;
        const input = ev.inputBuffer.getChannelData(0);
        V._wakeBuf.push(new Float32Array(input));
        if (V._wakeBuf.length > maxFrames) V._wakeBuf.shift();
        let sq = 0; for (let i = 0; i < input.length; i++) sq += input[i] * input[i];
        const rms = Math.sqrt(sq / input.length);
        const now = Date.now();
        if (rms >= 0.018) V._wakeSpeechAt = now;
        if (V._wakeSpeechAt && (now - V._wakeSpeechAt) >= 650 && V._wakeBuf.length >= 4) {
          const clip = V._wakeBuf.slice(); V._wakeBuf = []; V._wakeSpeechAt = 0;
          checkWakeClip(clip, ctx.sampleRate || 48000);
        }
      };
      src.connect(proc); proc.connect(ctx.destination);
    } catch (e) { V.wakeActive = false; syncButtons(); }
  }

  function stopWakeLoop(updateCfg) {
    V.wakeActive = false;
    if (V._wakeProc) { try { V._wakeProc.disconnect(); } catch (e) {} V._wakeProc = null; }
    if (V._wakeCtx) { try { V._wakeCtx.close(); } catch (e) {} V._wakeCtx = null; }
    if (V._wakeStream) { try { V._wakeStream.getTracks().forEach(t => t.stop()); } catch (e) {} V._wakeStream = null; }
    V._wakeBuf = [];
    if (updateCfg) V.cfg.voice_wake_word = false;
    syncButtons();
  }

  async function checkWakeClip(chunks, sr) {
    if (V.wakeBusy || V.listening) return;
    V.wakeBusy = true;
    try {
      const wavBlob = encodeWav16k(chunks, sr);
      const resp = await vApi('/api/voice/wake', { method: 'POST', headers: { 'Content-Type': 'audio/wav' }, body: wavBlob });
      const data = await resp.json();
      if (data.detected) {
        if (data.remainder && data.remainder.trim()) handleTranscript(data.remainder.trim(), null);
        else startListening({ auto: false });
      }
    } catch (e) {}
    V.wakeBusy = false;
  }

  async function promptInstallVoiceModels(items) {
    const recId = (V.status && V.status.recommended && V.status.recommended.component_id) || 'whisper_base';
    const list = items && items.length ? items : ['voice_stt_engine', recId, 'piper_en'];
    if (window.JivDrives && typeof window.JivDrives.ask === 'function') {
      const choice = await window.JivDrives.ask('/api/setup/center/voice', { items: list });
      if (!choice) return null;
      const resp = await vApi('/api/setup/center/voice', { method: 'POST', body: Object.assign({ items: list }, choice) });
      const data = await resp.json();
      if (!data.ok) { alert(data.error || 'Voice install failed.'); return null; }
      setBar('info', 'Installing offline voice models in Setup Center…');
      pollVoiceJob(data.job && data.job.id);
      return data.job;
    }
    alert('Open Setup Center to install local voice models.');
    return null;
  }

  async function pollVoiceJob(jid) {
    if (!jid) return;
    const tick = async () => {
      try {
        const r = await vApi('/api/setup/center/job/' + encodeURIComponent(jid));
        const j = await r.json();
        if (j.status === 'running') {
          const pct = (j.progress && j.progress.pct) ? ' (' + Math.round(j.progress.pct) + '%)' : '';
          setBar('transcribing', 'Installing ' + (j.current || 'voice models') + pct + '…');
          setTimeout(tick, 1000);
        } else if (j.status === 'done') {
          await loadVoiceStatus();
          setBar('info', 'Offline voice models installed and ready.');
          setTimeout(() => { if (!V.listening && !V.speaking) setBar('', ''); }, 4000);
        } else {
          setBar('error', (j.errors && j.errors[0] && j.errors[0].error) || 'Voice install did not finish.');
        }
      } catch (e) {}
    };
    tick();
  }

  async function loadVoiceStatus() {
    try {
      const r = await vApi('/api/voice/status');
      const data = await r.json();
      V.status = data;
      if (data.settings) Object.assign(V.cfg, data.settings);
      syncButtons();
      if (V.cfg.voice_wake_word && !V.wakeActive) startWakeLoop();
      else if (!V.cfg.voice_wake_word && V.wakeActive) stopWakeLoop(false);
    } catch (e) {}
  }

  async function saveVoiceSettings(patch) {
    Object.assign(V.cfg, patch);
    try {
      const r = await vApi('/api/voice/settings', { method: 'POST', body: patch });
      const data = await r.json();
      if (data.settings) Object.assign(V.cfg, data.settings);
    } catch (e) {}
    syncButtons();
    if (V.cfg.voice_wake_word && !V.wakeActive) startWakeLoop();
    else if (!V.cfg.voice_wake_word && V.wakeActive) stopWakeLoop(false);
  }

  window.voiceSettingsMount = async function () {
    const card = el('modalCard');
    if (!card || el('s_voice_section')) return;
    await loadVoiceStatus();
    const c = V.cfg, st = V.status || {};
    const rec = st.recommended || { model: 'base', size_mb: 145 };
    const sttInstalled = (st.stt && st.stt.installed_models) || [];
    const piperInstalled = (st.tts && st.tts.installed_voices) || [];
    const sel = (cur, val) => cur === val ? 'selected' : '';

    const sec = document.createElement('div');
    sec.id = 's_voice_section';
    sec.innerHTML = [
      '<h3>Voice (offline speech &amp; listening)</h3>',
      '<div class="muted small" style="margin-bottom:8px">100% local on your PC (faster-whisper + Piper / Windows SAPI). Audio never leaves your computer. Recommended for this PC: <b>Whisper ' + escHtml((rec.model || 'base').toUpperCase()) + '</b> (~' + escHtml(rec.size_mb || 145) + ' MB).</div>',
      '<div class="row"><label>Speak replies</label><select id="sv_speak">' +
        '<option value="off" ' + sel(c.voice_speak_replies, 'off') + '>Off</option>' +
        '<option value="voice_only" ' + sel(c.voice_speak_replies || 'voice_only', 'voice_only') + '>Voice-initiated only (default)</option>' +
        '<option value="always" ' + sel(c.voice_speak_replies, 'always') + '>Always speak replies</option></select></div>',
      '<div class="row"><label>Language</label><select id="sv_lang">' +
        '<option value="auto" ' + sel(c.voice_language || 'auto', 'auto') + '>Auto-detect (English / Hindi / Hinglish)</option>' +
        '<option value="en" ' + sel(c.voice_language, 'en') + '>English</option>' +
        '<option value="hi" ' + sel(c.voice_language, 'hi') + '>Hindi</option>' +
        '<option value="hinglish" ' + sel(c.voice_language, 'hinglish') + '>Hinglish (Hindi + English)</option></select></div>',
      '<div class="row"><label>Speech model (STT)</label><select id="sv_stt_model">' +
        '<option value="auto" ' + sel(c.voice_stt_model || 'auto', 'auto') + '>Auto (recommended: ' + escHtml(rec.model || 'base') + ')</option>' +
        '<option value="tiny" ' + sel(c.voice_stt_model, 'tiny') + '>Whisper Tiny (~75 MB)' + (sttInstalled.includes('tiny') ? ' — installed' : '') + '</option>' +
        '<option value="base" ' + sel(c.voice_stt_model, 'base') + '>Whisper Base (~145 MB)' + (sttInstalled.includes('base') ? ' — installed' : '') + '</option>' +
        '<option value="small" ' + sel(c.voice_stt_model, 'small') + '>Whisper Small (~465 MB)' + (sttInstalled.includes('small') ? ' — installed' : '') + '</option></select></div>',
      '<div class="row"><label>Voice (TTS)</label><select id="sv_tts_voice">' +
        '<option value="auto" ' + sel(c.voice_tts_voice || 'auto', 'auto') + '>Auto (Piper → Windows SAPI → Browser)</option>' +
        '<option value="en_US-lessac-medium" ' + sel(c.voice_tts_voice, 'en_US-lessac-medium') + '>Piper English — Lessac (~63 MB)' + (piperInstalled.includes('en_US-lessac-medium') ? ' — installed' : '') + '</option>' +
        '<option value="hi_IN-pratham-medium" ' + sel(c.voice_tts_voice, 'hi_IN-pratham-medium') + '>Piper Hindi — Pratham (~63 MB)' + (piperInstalled.includes('hi_IN-pratham-medium') ? ' — installed' : '') + '</option></select></div>',
      '<div class="row"><label>TTS engine</label><select id="sv_tts_engine">' +
        '<option value="auto" ' + sel(c.voice_tts_engine || 'auto', 'auto') + '>Auto (Piper → Windows SAPI → Browser)</option>' +
        '<option value="piper" ' + sel(c.voice_tts_engine, 'piper') + '>Piper neural voice (local)</option>' +
        '<option value="sapi" ' + sel(c.voice_tts_engine, 'sapi') + '>Windows SAPI / System voice (zero-download)</option>' +
        '<option value="browser" ' + sel(c.voice_tts_engine, 'browser') + '>Browser speechSynthesis</option></select></div>',
      '<div class="row"><label>Speech speed</label><div class="hstack" style="gap:10px">' +
        '<input type="range" id="sv_speed" min="0.6" max="1.8" step="0.05" value="' + escHtml(c.voice_speed || 1.0) + '" style="flex:1">' +
        '<span id="sv_speed_val" class="mono small">' + Number(c.voice_speed || 1.0).toFixed(2) + '×</span></div></div>',
      '<div class="row"><label>Microphone</label><div class="hstack" style="gap:6px">' +
        '<select id="sv_device" style="flex:1"><option value="default">Default microphone</option></select>' +
        '<button type="button" id="sv_refresh_dev" class="ghost small">Refresh</button></div></div>',
      '<div class="row"><label>Wake word</label><label class="hstack"><input type="checkbox" id="sv_wake" style="width:auto" ' + (c.voice_wake_word ? 'checked' : '') + '> ' +
        '<span>Listen for <b>"Hey Jiv"</b> (OFF by default · local only · shows a live mic badge while active)</span></label></div>',
      '<div class="row"><label>Hands-free mode</label><label class="hstack"><input type="checkbox" id="sv_hf" style="width:auto" ' + (c.voice_hands_free ? 'checked' : '') + '> ' +
        '<span>Listen again automatically after Jiv finishes speaking</span></label></div>',
      '<div class="row"><label>Offline models</label><div class="hstack" style="gap:8px;flex-wrap:wrap">' +
        '<button type="button" id="sv_install_rec" class="primary small">Install recommended voice pack</button>' +
        '<button type="button" id="sv_install_hi" class="ghost small">+ Hindi Piper voice (~63 MB)</button>' +
        '<button type="button" id="sv_test_tts" class="ghost small">Test voice</button></div></div>',
      '<div class="muted small" id="sv_status_line">STT: ' + (sttInstalled.length ? 'Whisper ' + escHtml(sttInstalled.join(', ')) : 'Not installed yet (click Install above)') +
        ' · TTS: ' + (piperInstalled.length ? 'Piper (' + escHtml(piperInstalled.join(', ')) + ')' : 'Windows SAPI / Browser fallback ready') + '</div>',
    ].join('');

    const saveBtn = el('s_save');
    const footer = saveBtn && saveBtn.closest('.hstack');
    if (footer && footer.parentNode) footer.parentNode.insertBefore(sec, footer);
    else card.appendChild(sec);

    async function populateDevices() {
      const selEl = el('sv_device'); if (!selEl) return;
      try {
        if (navigator.mediaDevices && navigator.mediaDevices.enumerateDevices) {
          const devs = await navigator.mediaDevices.enumerateDevices();
          const mics = devs.filter(d => d.kind === 'audioinput');
          selEl.innerHTML = '<option value="default">Default microphone</option>' + mics.map((m, i) =>
            '<option value="' + escHtml(m.deviceId) + '" ' + (c.voice_input_device === m.deviceId ? 'selected' : '') + '>' + escHtml(m.label || ('Microphone ' + (i + 1))) + '</option>').join('');
        }
      } catch (e) {}
    }
    populateDevices();

    const spd = el('sv_speed'), spdVal = el('sv_speed_val');
    if (spd && spdVal) spd.oninput = () => { spdVal.textContent = Number(spd.value).toFixed(2) + '×'; };
    const refBtn = el('sv_refresh_dev'); if (refBtn) refBtn.onclick = populateDevices;
    const testBtn = el('sv_test_tts');
    if (testBtn) testBtn.onclick = () => speakText('Hello! Jiv offline voice is ready.', {
      voice: el('sv_tts_voice') && el('sv_tts_voice').value,
      speed: Number((el('sv_speed') && el('sv_speed').value) || 1.0),
      engine: el('sv_tts_engine') && el('sv_tts_engine').value,
      noFollowUp: true,
    });
    const instRec = el('sv_install_rec'); if (instRec) instRec.onclick = () => promptInstallVoiceModels();
    const instHi = el('sv_install_hi'); if (instHi) instHi.onclick = () => promptInstallVoiceModels(['piper_hi']);

    if (saveBtn && !saveBtn.dataset.voiceHooked) {
      saveBtn.dataset.voiceHooked = '1';
      saveBtn.addEventListener('click', () => {
        saveVoiceSettings({
          voice_speak_replies: (el('sv_speak') && el('sv_speak').value) || 'voice_only',
          voice_language: (el('sv_lang') && el('sv_lang').value) || 'auto',
          voice_stt_model: (el('sv_stt_model') && el('sv_stt_model').value) || 'auto',
          voice_tts_voice: (el('sv_tts_voice') && el('sv_tts_voice').value) || 'auto',
          voice_tts_engine: (el('sv_tts_engine') && el('sv_tts_engine').value) || 'auto',
          voice_speed: Number((el('sv_speed') && el('sv_speed').value) || 1.0),
          voice_input_device: (el('sv_device') && el('sv_device').value) || 'default',
          voice_wake_word: !!(el('sv_wake') && el('sv_wake').checked),
          voice_hands_free: !!(el('sv_hf') && el('sv_hf').checked),
        });
      }, true);
    }
  };

  function bindUI() {
    const mic = el('micBtn');
    if (mic) {
      mic.addEventListener('pointerdown', () => {
        if (V.listening) return;
        V._isHold = false;
        V._holdTimer = setTimeout(() => { V._isHold = true; startListening({ auto: false }); }, 320);
      });
      mic.addEventListener('pointerup', () => {
        if (V._holdTimer) { clearTimeout(V._holdTimer); V._holdTimer = null; }
        if (V._isHold && V.listening) stopListening(true);
      });
      mic.addEventListener('click', (e) => {
        e.preventDefault();
        if (V._isHold) { V._isHold = false; return; }
        if (V.listening) stopListening(true); else startListening({ auto: false });
      });
    }
    const hf = el('handsFreeBtn');
    if (hf) {
      hf.addEventListener('click', () => {
        const next = !V.cfg.voice_hands_free;
        saveVoiceSettings({ voice_hands_free: next });
        setBar('info', next ? 'Hands-free conversation ON' : 'Hands-free conversation OFF');
        setTimeout(() => { if (!V.listening && !V.speaking) setBar('', ''); }, 2500);
      });
    }
    const stopSp = el('stopSpeakBtn'); if (stopSp) stopSp.addEventListener('click', () => stopSpeaking(true));
    const barStop = el('voiceBarStop');
    if (barStop) barStop.addEventListener('click', () => { if (V.listening) stopListening(false); if (V.speaking) stopSpeaking(true); setBar('', ''); });

    document.addEventListener('keydown', (e) => {
      if (e.ctrlKey && !e.altKey && !e.metaKey && e.code === 'Space') {
        e.preventDefault();
        if (V.listening) stopListening(true); else startListening({ auto: false });
      } else if (e.key === 'Escape') {
        if (V.listening) { e.preventDefault(); stopListening(false); }
        else if (V.speaking) { e.preventDefault(); stopSpeaking(true); }
      }
    });

    window.addEventListener('jiv:reply-done', (ev) => {
      const detail = (ev && ev.detail) || {};
      const text = detail.text || '';
      const voiceInitiated = !!detail.voiceInitiated;
      const mode = V.cfg.voice_speak_replies || 'voice_only';
      if (!text.trim()) return;
      if (mode === 'always' || (mode === 'voice_only' && (voiceInitiated || V.cfg.voice_hands_free))) speakText(text);
    });

    window.JivVoice = {
      state: V, startListening: startListening, stopListening: stopListening,
      speakText: speakText, stopSpeaking: stopSpeaking, handleTranscript: handleTranscript,
      loadVoiceStatus: loadVoiceStatus, saveVoiceSettings: saveVoiceSettings,
      promptInstallVoiceModels: promptInstallVoiceModels, encodeWav16k: encodeWav16k,
    };
    loadVoiceStatus();
  }

  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', bindUI);
  else bindUI();
})();
