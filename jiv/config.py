"""Config + paths. On Windows data lives in %APPDATA%/JivDesktop."""
import json, os, sys, secrets, threading
from pathlib import Path

def data_dir() -> Path:
    if os.environ.get("JIV_DATA_DIR"):
        p = Path(os.environ["JIV_DATA_DIR"])
    elif sys.platform == "win32":
        p = Path(os.environ.get("APPDATA", Path.home())) / "JivDesktop"
    elif sys.platform == "darwin":
        p = Path.home() / "Library" / "Application Support" / "JivDesktop"
    else:
        p = Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "JivDesktop"
    p.mkdir(parents=True, exist_ok=True)
    return p

DEFAULTS = {
    "provider": "ollama",
    "base_url": "http://localhost:11434/v1",
    "api_key": "",
    "model": "",
    "temperature": 0.7,
    "theme": "ivory",           # 1.19.0: ivory (default) | jarvis | dark | light
    "ivory_migrated": False,
    "ivory_notice_pending": False,
    "reduce_effects": False,
    "glow_intensity": "high",   # 1.20.2: low | medium | high     # 1.18.0: GPU-cheap mode (disables animations/scanlines/blur)
    "butler_greeting": True,     # 1.18.0: toggleable butler greeting ("Good morning, sir.")
    "form_of_address": "sir",    # 1.18.0: editable form of address for butler greeting
    "icon_style": "3d",          # 1.16.0: 3d (default) | line
    "open_in": "window",         # 1.16.0: window (default) | browser
    "port": 8765,
    "user_name": "",
    "native_tools": True,      # try native tool calling first
    "auto_reads": True,        # read-only tools run without asking
    "auto_approve_all": False, # 1.4.1: Settings → "Auto-approve all actions (no permission prompts)"
    "refusal_guard": True,     # 1.4.1: retry once when the model refuses a task it can do
    "quality_guard": True,     # 1.5: also retry once on an empty / too short / wrong-format answer
    "think_mode": "auto",      # 1.5: "off" | "auto" (reasoning questions) | "on" - think in <think>..</think>, then answer
    "clarity_nudge": True,     # 1.5: on a very short first message, answer + ask one clarifying question
    "tips_dismissed": False,   # 1.5: the "tips for small models" strip
    "adult_model_suggested": False,  # 1.5.1: one-time banner suggesting the abliterated default
    "fallback_enabled": True,    # 1.5.3: on a technical failure (error/timeout/empty/garbled) answer once with another INSTALLED Ollama model
    "fallback_models": [],       # 1.5.3: preferred fallback models (installed only); empty = smallest installed model under fallback_max_gb
    "fallback_max_gb": 3.5,      # 1.5.3: auto-pick only models up to this size (8 GB RAM friendly)
    "stall_timeout": 180,
    "colibri_url": "http://127.0.0.1:8000/v1",  # 1.10.0: Colibri's OpenAI-compatible API (default port 8000)
    "colibri_key": "",            # 1.10.0: only needed if Colibri was started with COLI_API_KEY
    "colibri_timeout": 900,       # 1.10.0: seconds without data before a Colibri request counts as stalled (it can be slow)
    "colibri_fallback": True,
    "colibri_hide_heads_up": False,
    "gpu_mode": "auto",           # 1.10.0: auto | single | split
    "gpu_devices": [],            # 1.10.0: manual device ids (empty = automatic)
    "fast_path": True,            # 1.11.0: answer greetings, thanks, arithmetic and date/time locally, without a model call
    "command_understanding": True, # 1.11.0: fuzzy / Hinglish command layer, clarifying questions and plans
    "parallel_tools": True,       # 1.11.0: run independent read-only tool calls together
    "ollama_keep_alive": "30m",    # 1.11.0: keep Ollama models loaded between messages
    "preload_model": True,        # 1.11.0: load the selected Ollama model at startup
    "small_num_ctx": True,        # 1.11.0: smaller num_ctx for small local models when the prompt clearly fits
    "command_aliases": {},        # 1.11.0: phrases the user taught ("when I say X I mean Y")
    "comfyui_url": "http://127.0.0.1:8188",
    "comfyui_secondary_url": "http://127.0.0.1:8189",
    "media_gpu_mode": "auto",  # 1.12.0: local ComfyUI API address
    "install_drive_memory": {},              # 1.15.1: remembered {drive, folder}; Jiv still asks before every install
    "ollama_program_dir": "",                # 1.15.1: Windows location of the Ollama program installed by Jiv
    "ollama_models_dir": "",                 # 1.15.1: OLLAMA_MODELS for the Ollama server Jiv starts
    "media_install_dirs": [],                # 1.15.1: previous media install dirs
    "voice_enabled": True,                   # 1.17.0: show mic button & voice controls
    "voice_speak_replies": "voice_only",     # 1.17.0: off | voice_only (default) | always
    "voice_stt_engine": "auto",              # 1.17.0: auto | faster_whisper | vosk | browser
    "voice_stt_model": "auto",               # 1.17.0: auto | tiny | base | small
    "voice_language": "auto",                # 1.17.0: auto | en | hi | hinglish
    "voice_tts_engine": "auto",              # 1.17.0: auto | piper | sapi | browser
    "voice_tts_voice": "auto",               # 1.17.0: auto | en_US-lessac-medium | hi_IN-pratham-medium | system voice
    "voice_speed": 1.0,                      # 1.17.0: 0.6 - 1.8
    "voice_input_device": "default",         # 1.17.0: browser audioinput deviceId
    "voice_wake_word": False,                # 1.17.0: OFF by default; opt-in "Hey Jiv"
    "voice_hands_free": False,               # 1.17.0: OFF by default; listen again after speaking
    "voice_vad_silence_ms": 1300,            # 1.17.0: silence ms before ending utterance
    "voice_install_dir": "",                 # 1.17.0: user-chosen drive/folder for voice models
    "media_install_dir": "",                 # 1.12.0: chosen drive/folder for ComfyUI and image/video models
    "civitai_token": "",                     # 1.12.0: optional user-supplied Civitai API token (never required)
    "gpu_ratio": "",              # 1.10.0: llama.cpp --tensor-split, e.g. "3,1"  # 1.10.0: "don't show again" for the hardware heads-up     # 1.10.0: a technical failure of the selected model may fall back to a running Colibri (never on a refusal)
    "prompt_improve": True,     # 1.5.4: clarify rough wording once before answering (original stays in chat)
    "prompt_improve_timeout": 25,  # 1.5.4: seconds for the improve call; on timeout answer the original
        # 1.5.3: seconds without any data from the model before it counts as a timeout
    "custom_system_prompt": "",  # 1.5.2: Settings → Custom system prompt (advanced); appended when set
    "batch_parallel": 1,       # 1.5: Batch items processed at once (1 or 2)
    "always_allow": [],        # tool names that never ask
    "max_steps": 12,
    "ollama_url": "http://localhost:11434",
    "setup_done": False,
    "update_repo": "",            # empty = official aamitojj/jiv-desktop; or "yourname/jiv-desktop" – GitHub Releases with a .jivupdate asset
    "auto_install_signed": False, # install SIGNED updates from that repo automatically (when idle)
    "update_auto_check": True,    # 1.8.1: check GitHub in the background (a few seconds after launch, then every update_check_hours)
    "update_check_hours": 6,
    "update_channel": "stable",   # "stable" (releases) or "beta" (also pre-releases)
    "update_notify_desktop": False,  # 1.8.1: browser/desktop notification when an update is found
    "update_skipped_version": "",
    "update_proxy": "",           # empty = system proxy settings (HTTP(S)_PROXY / Windows / macOS)
    "update_test_cmd": "",        # test command for self-made updates ("" = default)
    # 1.6.1 search / summarise
    "searx_url": "",              # optional SearXNG base URL, e.g. http://127.0.0.1:8080
    "search_cache_ttl": 3600,     # seconds to keep search/page cache on disk
    "search_timeout": 12,
    "fetch_timeout": 15,
    "fetch_max_bytes": 1500000,
    "fetch_max_chars": 14000,
    "fetch_concurrency": 4,
    "summary_sentences": 8,
    "summary_mode": "extractive", # extractive works with no AI
    "polish_english": True,       # 1.6.2: polish Jiv's own replies (not user text)
    # 1.9.0 prompt engineering
    "pk_enabled": True,           # per-model-family prompt tips, task guides, examples (fitted to a character budget)
    "pk_tune": True,              # per-task sampling (code/facts low, creative high; Qwen3/R1/OpenAI-reasoning aware)
    "answer_length": "auto",      # auto | short | normal | detailed   (also inline: /short /detailed)
    "plan_mode": "auto",          # auto | on | off  - plan briefly before answering multi-part requests
    "verify_mode": "off",         # off | auto | always - optional self-check pass (also inline: /check)
    "summarize_history": True,    # summarise older turns when the chat outgrows the context budget
    "summarize_with_model": True, # use the model for that summary (extractive fallback when it fails)
    "context_budget_chars": 0,    # 0 = automatic by model size
    "max_tokens": 0,              # 0 = no cap
    "adult_mode": False,          # 1.9.0: adult creative-writing mode - opt-in, off by default, needs the 18+ confirmation endpoint
    "adult_confirmed": False,
    "adult_confirmed_at": 0,
    # 1.7.0 trading analysis (analysis only – Jiv never places orders)
    "trade_auto": True,           # wake at 9:00 / 9:15 / 15:00 / 15:30 IST on NSE trading days while Jiv is open
    "trade_watchlist": ["NIFTY", "BANKNIFTY", "RELIANCE", "HDFCBANK", "ICICIBANK", "INFY", "TCS", "SBIN"],
    "trade_capital": 100000,      # ₹ used for position sizing
    "trade_risk_pct": 1.0,        # % of capital risked per setup
    "trade_max_leverage": 1.0,    # 1 = size stocks within capital (no MIS leverage)
    "trade_primaries": 3,
    "trade_backups": 3,
    "trade_min_rr": 1.5,
    "trade_trigger_window_min": 60,
    "trade_no_entry_after": "14:45",
    "trade_square_off": "15:10",
    "trade_poll_seconds": 10,     # intraday monitoring interval (min 3)
    "trade_mode": "rules",        # "rules" | "ai"
    "trade_ai_provider": "local", # local | openai | gemini | anthropic | openrouter | custom
    "trade_ai_models": {},        # provider -> model ("" local = the chat model)
    "trade_ai_keys": {},          # provider -> API key (stored only in this local file; never logged or packaged)
    "trade_ai_base_url": "",      # for "custom" (any OpenAI-compatible URL)
    "trade_ai_fallback": [],      # e.g. ["local"] – tried only on TECHNICAL failures; rules engine is always last
    "trade_ai_timeout": 120,
    "trade_data_source": "auto",  # auto (Kite if connected, else Yahoo) | yahoo
    "trade_use_yfinance": True,   # used for history when the yfinance package is installed
    "trade_kite_api_key": "", "trade_kite_api_secret": "", "trade_kite_access_token": "", "trade_kite_token_date": "",
    "trade_lot_sizes": {"NIFTY": 65, "BANKNIFTY": 30, "FINNIFTY": 60, "MIDCPNIFTY": 120},
    "trade_extra_holidays": [],
    "trade_news": True,
    "trade_notify": True,
}
SECRET_KEYS = ("api_key", "colibri_key", "civitai_token", "trade_ai_keys", "trade_kite_api_secret", "trade_kite_access_token")

PROVIDERS = {
    "ollama":    {"label": "Ollama",        "base_url": "http://localhost:11434/v1", "key": False},
    "lmstudio":  {"label": "LM Studio",     "base_url": "http://localhost:1234/v1",  "key": False},
    "llamacpp":  {"label": "llama.cpp server", "base_url": "http://localhost:8080/v1", "key": False},
    "vllm":      {"label": "vLLM",          "base_url": "http://localhost:8000/v1",  "key": False},
    "colibri":   {"label": "Colibri",       "base_url": "http://127.0.0.1:8000/v1",  "key": False},   # 1.10.0
    "jan":       {"label": "Jan",           "base_url": "http://localhost:1337/v1",  "key": False},
    "localai":   {"label": "LocalAI",       "base_url": "http://localhost:8080/v1",  "key": False},
    "openrouter":{"label": "OpenRouter",    "base_url": "https://openrouter.ai/api/v1", "key": True},
    "groq":      {"label": "Groq",          "base_url": "https://api.groq.com/openai/v1", "key": True},
    "together":  {"label": "Together AI",   "base_url": "https://api.together.xyz/v1", "key": True},
    "custom":    {"label": "Custom OpenAI-compatible", "base_url": "", "key": False},
}

_lock = threading.Lock()

class Config:
    def __init__(self):
        self.path = data_dir() / "config.json"
        self.data = dict(DEFAULTS)
        existed = self.path.exists()
        if existed:
            try:
                self.data.update(json.loads(self.path.read_text("utf-8")))
            except Exception:
                pass
            if not self.data.get("ivory_migrated"):
                # 1.19.0: switch existing users to the new Ivory soft theme once, with a one-time notice.
                self.data["theme"] = "ivory"
                self.data["ivory_migrated"] = True
                self.data["ivory_notice_pending"] = True
        else:
            self.data["ivory_migrated"] = True
            self.data["ivory_notice_pending"] = False
        self.save()

    def get(self, k, d=None):
        return self.data.get(k, d)

    def update(self, upd: dict):
        with _lock:
            for k, v in upd.items():
                if k in DEFAULTS:
                    self.data[k] = v
            self.save()

    def save(self):
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, indent=2), "utf-8")
        os.replace(tmp, self.path)
        try:
            os.chmod(self.path, 0o600)
        except Exception:
            pass

    def public(self):
        d = dict(self.data)
        d["civitai_token_set"] = bool(d.get("civitai_token"))
        d["civitai_token"] = ("••••" + d["civitai_token"][-4:]) if d.get("civitai_token") else ""
        d["colibri_key_set"] = bool(d.get("colibri_key"))
        d["colibri_key"] = ("••••" + d["colibri_key"][-4:]) if d.get("colibri_key") else ""
        d["api_key_set"] = bool(d.get("api_key"))
        d["api_key"] = ("••••" + d["api_key"][-4:]) if d.get("api_key") else ""
        d["trade_ai_keys"] = {k: bool(v) for k, v in (d.get("trade_ai_keys") or {}).items()}
        for k in ("trade_kite_api_secret", "trade_kite_access_token"):
            d[k] = "••••" if d.get(k) else ""
        return d

SESSION_TOKEN = secrets.token_urlsafe(32)
