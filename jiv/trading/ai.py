"""AI mode for trading: local Ollama (default) or a cloud provider the user picks.

* Providers: local (the model Jiv already uses), OpenAI, Google Gemini, Anthropic Claude, OpenRouter, or any
  OpenAI-compatible base URL. OpenAI-style providers go through Jiv's existing model layer (providers.stream_chat).
* API keys live only in the local config file. They are never logged, never put in alerts/state, and never packaged.
* Fallback order (optional, e.g. cloud -> local -> rules) is used ONLY on technical failures: connection errors,
  timeouts, HTTP errors, empty or malformed output, or output that fails the rules-engine checks.
  A content refusal is NEVER retried and never sent to another provider (Jiv's no-refusal-retry policy).
* Every AI setup is validated by the rules engine; if nothing valid comes back the rules engine takes over.
"""
import asyncio, json, re
import httpx
from .. import providers as P
from ..providers import ProviderError
from .setups import make_setup, check_levels, risk_reward
from .data import redact

PROVIDERS = {
    "local":      {"label": "Local (Ollama / your Jiv model)", "kind": "openai", "base_url": "", "key": False, "default_model": ""},
    "openai":     {"label": "OpenAI", "kind": "openai", "base_url": "https://api.openai.com/v1", "key": True, "default_model": "gpt-4.1-mini"},
    "gemini":     {"label": "Google Gemini", "kind": "openai", "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
                   "key": True, "default_model": "gemini-2.5-flash"},
    "anthropic":  {"label": "Anthropic Claude", "kind": "anthropic", "base_url": "https://api.anthropic.com/v1", "key": True,
                   "default_model": "claude-sonnet-4-5"},
    "openrouter": {"label": "OpenRouter", "kind": "openai", "base_url": "https://openrouter.ai/api/v1", "key": True,
                   "default_model": "openrouter/auto"},
    "custom":     {"label": "Custom OpenAI-compatible URL", "kind": "openai", "base_url": "", "key": False, "default_model": ""},
    "colibri":    {"label": "Colibri (local)", "kind": "openai", "base_url": "", "key": False, "default_model": ""},   # 1.10.0
}
LOCAL_KINDS = {"ollama", "lmstudio", "llamacpp", "vllm", "jan", "localai", "custom"}

TRADE_DECLINE_RE = re.compile(r"\b(?:financial advi[cs]e|investment advi[cs]e|not a (?:licensed |registered )?(?:financial )?advis[oe]r|"
                              r"can(?:no|')t (?:recommend|suggest|provide) (?:specific )?(?:trades?|stocks?|investments?)|"
                              r"(?:won't|will not|unable to) (?:recommend|suggest) (?:specific )?(?:trades?|stocks?))", re.I)
POLICY_ERR_RE = re.compile(r"content[_ ]?(?:policy|filter|management)|safety|blocked|refus", re.I)


class TechnicalFailure(Exception):
    pass


class Refused(Exception):
    pass


def spec_for(name, cfg_get, settings):
    """Resolved provider spec: {name,label,kind,base_url,key,model}. Never includes a key in str()."""
    name = name if name in PROVIDERS else "local"
    p = dict(PROVIDERS[name])
    models = settings.get("ai_models") or {}
    keys = settings.get("ai_keys") or {}
    if name == "local":
        if (cfg_get("provider") or "ollama") in LOCAL_KINDS and cfg_get("base_url"):
            p["base_url"], key = cfg_get("base_url"), cfg_get("api_key") or ""
        else:
            p["base_url"], key = (cfg_get("ollama_url") or "http://localhost:11434").rstrip("/") + "/v1", ""
        p["model"] = models.get("local") or cfg_get("model") or ""
    elif name == "colibri":
        from .. import colibri as COLI
        key = cfg_get("colibri_key") or ""
        p["base_url"] = COLI.norm_url(cfg_get("colibri_url") or COLI.DEFAULT_URL)
        p["model"] = models.get("colibri") or (cfg_get("model") if cfg_get("provider") == "colibri" else "") or ""
    else:
        key = keys.get(name, "")
        if name == "custom":
            p["base_url"] = settings.get("ai_base_url") or ""
        p["model"] = models.get(name) or p["default_model"]
    p["name"], p["_key"] = name, key
    return p


def chain(settings):
    """Provider order: the chosen provider, then the user's fallback list (deduplicated). 'rules' ends the chain."""
    order = [settings.get("ai_provider") or "local"]
    for f in settings.get("ai_fallback") or []:
        if f == "rules":
            break
        if f in PROVIDERS and f not in order:
            order.append(f)
    return order


async def _anthropic(spec, system, user, timeout, transport=None):
    body = {"model": spec["model"], "max_tokens": 2500, "temperature": 0.2, "system": system,
            "messages": [{"role": "user", "content": user}]}
    headers = {"x-api-key": spec["_key"], "anthropic-version": "2023-06-01", "content-type": "application/json"}
    async with httpx.AsyncClient(timeout=timeout, transport=transport) as c:
        r = await c.post(spec["base_url"].rstrip("/") + "/messages", json=body, headers=headers)
    if r.status_code >= 400:
        raise ProviderError(r.status_code, r.text[:600])
    d = r.json()
    if d.get("stop_reason") == "refusal":
        raise Refused("the model declined (stop_reason=refusal)")
    return "".join(b.get("text", "") for b in d.get("content") or [] if b.get("type") == "text")


async def _openai_style(spec, system, user, timeout):
    parts = []
    msgs = [{"role": "system", "content": system}, {"role": "user", "content": user}]
    async for kind, val in P.stream_chat(spec["base_url"], spec["_key"], spec["model"], msgs, temperature=0.2, timeout=timeout):
        if kind == "text":
            parts.append(val)
    return "".join(parts)


async def call_model(spec, system, user, timeout=120, transport=None):
    """Raw text from one provider. Raises TechnicalFailure / Refused. Errors are redacted of the key."""
    if not spec.get("base_url"):
        raise TechnicalFailure(f"{spec['label']}: no base URL set")
    if not spec.get("model") and spec.get("name") == "colibri" and spec.get("base_url"):
        try:   # Colibri serves one model: use the one it lists
            ms = await P.list_models(spec["base_url"], spec["_key"], timeout=8)
            if ms: spec = {**spec, "model": ms[0]}
        except Exception: pass
    if not spec.get("model"):
        raise TechnicalFailure(f"{spec['label']}: no model chosen")
    if spec.get("name") == "colibri": timeout = max(timeout, 600)   # Colibri can be slow (disk streaming, model loading)
    if PROVIDERS[spec["name"]]["key"] and not spec.get("_key"):
        raise TechnicalFailure(f"{spec['label']}: no API key saved")
    try:
        if spec["kind"] == "anthropic":
            text = await asyncio.wait_for(_anthropic(spec, system, user, timeout, transport), timeout + 5)
        else:
            text = await asyncio.wait_for(_openai_style(spec, system, user, timeout), timeout + 5)
    except Refused:
        raise
    except ProviderError as e:
        msg = redact(str(e), [spec.get("_key")])
        if e.status in (400, 403) and POLICY_ERR_RE.search(e.text or ""):
            raise Refused(msg)
        raise TechnicalFailure(msg)
    except (asyncio.TimeoutError, httpx.TimeoutException):
        raise TechnicalFailure(f"{spec['label']}: timed out after {timeout}s")
    except Exception as e:
        raise TechnicalFailure(redact(f"{spec['label']}: {type(e).__name__}: {e}", [spec.get("_key")]))
    if not (text or "").strip():
        raise TechnicalFailure(f"{spec['label']}: empty answer")
    return text


def extract_json(text):
    """First balanced JSON object in text (```json fences and <think> blocks are ignored)."""
    t = re.sub(r"<think>.*?(?:</think>|$)", "", text or "", flags=re.S | re.I)
    t = re.sub(r"```(?:json)?", "", t)
    start = t.find("{")
    while start >= 0:
        depth, ins, esc = 0, False, False
        for i in range(start, len(t)):
            ch = t[i]
            if ins:
                esc = (ch == "\\") and not esc
                if ch == '"' and not esc:
                    ins = False
                continue
            if ch == '"':
                ins = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        return json.loads(t[start:i + 1])
                    except Exception:
                        break
        start = t.find("{", start + 1)
    return None


def is_refusal(text):
    from ..agent import looks_like_refusal
    from ..reliability import is_safety_decline
    t = (text or "").strip()
    return bool(t) and (looks_like_refusal(t) or is_safety_decline(t) or bool(TRADE_DECLINE_RE.search(t[:800])))


def parse_output(text):
    """dict from the model's answer. Raises Refused (no JSON + decline wording) or TechnicalFailure (malformed)."""
    obj = extract_json(text)
    if obj is None:
        if is_refusal(text):
            raise Refused(text.strip()[:400])
        raise TechnicalFailure("answer was not valid JSON")
    if not isinstance(obj, dict):
        raise TechnicalFailure("answer JSON is not an object")
    return obj


# ---------------------------------------------------------------- prompts

SYSTEM = ("You are a trading analyst for Indian equities (NSE/BSE, NIFTY, BANKNIFTY). You never place orders; the user "
          "places orders by hand. Use only the data given. Reply with ONE JSON object and nothing else.")


def _fmt(x, nd=2):
    return "-" if x is None else f"{x:.{nd}f}"


def compact_data(snaps, cues, headlines, sentiment):
    lines = ["sym|last|gap%|prevH|prevL|prevC|ATR|EMA20|EMA50|RSI|trend|P|R1|S1" + ("|VWAP|ORH|ORL" if any(s.get("orb") for s in snaps) else "")]
    for s in snaps:
        pv = s["pivots"]
        row = [s["name"], _fmt(s["last"]), _fmt(s["gap_pct"]), _fmt(s["prev"]["h"]), _fmt(s["prev"]["l"]), _fmt(s["prev"]["c"]),
               _fmt(s["atr"]), _fmt(s["ema20"]), _fmt(s["ema50"]), _fmt(s["rsi"], 0), s["trend"], _fmt(pv["P"]), _fmt(pv["R1"]), _fmt(pv["S1"])]
        if s.get("orb"):
            row += [_fmt(s.get("vwap")), _fmt(s["orb"]["high"]), _fmt(s["orb"]["low"])]
        lines.append("|".join(row))
    cue = ", ".join(f"{c['name']} {c['change_pct']:+.2f}%" for c in cues[:9]) or "unavailable"
    news = "\n".join("- " + h["title"][:140] for h in headlines[:6]) or "- none"
    return f"DATA\n" + "\n".join(lines) + f"\nGlobal cues: {cue}\nRules sentiment: {sentiment}\nHeadlines:\n{news}"


def setups_prompt(snaps, cues, headlines, sentiment, n, rules_hint):
    hint = "\n".join(f"- {r['name']} {r['direction']} entry {r['entry']} stop {r['stop']} targets {r['targets']}" for r in rules_hint[:6])
    return (compact_data(snaps, cues, headlines, sentiment) +
            f"\n\nRules-engine candidates (you may improve, reorder or replace):\n{hint or '- none'}\n\n"
            f"TASK: give up to {n} intraday setups ranked best first, using only symbols from DATA. Stop must be on the "
            "correct side; risk-reward to the first target at least 1.5; entry within 3% of last; stop distance between "
            "0.15 and 2.5 x ATR.\nJSON: {\"market_view\": \"2-4 sentences\", \"setups\": [{\"symbol\": \"NAME\", "
            "\"direction\": \"long|short\", \"entry\": 0, \"stop\": 0, \"targets\": [0, 0], \"confidence\": 0-100, "
            "\"reason\": \"one sentence\"}]}")


def review_prompt(kind, payload):
    return (f"{kind.upper()} REVIEW DATA\n{json.dumps(payload, separators=(',', ':'))[:6000]}\n\n"
            "TASK: summarise the session for an Indian intraday trader and prepare tomorrow.\n"
            "JSON: {\"summary\": \"3-6 sentences\", \"next_day\": [\"short checklist items\"]}")


# ---------------------------------------------------------------- validation against the rules engine

def validate_setups(obj, snaps, settings, now=None, source="ai"):
    """(valid_setups, rejected_reasons). Each AI setup is re-sized and re-checked by the rules engine."""
    by_name = {}
    for s in snaps:
        by_name[s["name"].upper()] = s
        by_name[s["symbol"].upper()] = s
    raw = obj.get("setups") if isinstance(obj, dict) else None
    if not isinstance(raw, list):
        return [], ["'setups' list missing"]
    ok, bad = [], []
    min_rr = float(settings.get("min_rr", 1.5))
    for i, r in enumerate(raw[:20]):
        if not isinstance(r, dict):
            bad.append(f"#{i + 1}: not an object"); continue
        snap = by_name.get(str(r.get("symbol", "")).upper().replace(".NS", "")) or by_name.get(str(r.get("symbol", "")).upper())
        if not snap:
            bad.append(f"#{i + 1}: unknown symbol {r.get('symbol')!r}"); continue
        d = str(r.get("direction", "")).lower()
        d = {"buy": "long", "sell": "short"}.get(d, d)
        try:
            entry, stop = float(r.get("entry")), float(r.get("stop"))
            tg = r.get("targets") if isinstance(r.get("targets"), list) else [r.get("target")]
            targets = [float(t) for t in tg if t is not None][:3]
        except (TypeError, ValueError):
            bad.append(f"#{i + 1} {snap['name']}: non-numeric levels"); continue
        why = check_levels(d, entry, stop, targets)
        if why:
            bad.append(f"#{i + 1} {snap['name']}: {why}"); continue
        last, a = snap["last"], snap["atr"] or 0
        if last and abs(entry - last) / last > 0.03:
            bad.append(f"#{i + 1} {snap['name']}: entry {entry} is more than 3% from last {last:.2f}"); continue
        dist = abs(entry - stop)
        if a and not (0.15 * a <= dist <= 2.5 * a):
            bad.append(f"#{i + 1} {snap['name']}: stop distance {dist:.2f} outside 0.15–2.5 × ATR ({a:.2f})"); continue
        rr = risk_reward(d, entry, stop, targets[0])
        if rr < min_rr - 1e-9:
            bad.append(f"#{i + 1} {snap['name']}: risk-reward {rr} below {min_rr}"); continue
        try:
            conf = max(0.0, min(100.0, float(r.get("confidence", 60))))
        except (TypeError, ValueError):
            conf = 60.0
        st = make_setup(snap["symbol"], d, entry, stop, targets, "ai", str(r.get("reason") or "AI setup")[:300], settings,
                        score=100 - len(ok) * 2 - (100 - conf) * 0.1, source=source, now=now, extra={"confidence": conf})
        ok.append(st)
    return ok, bad


async def run_chain(settings, cfg_get, system, user, timeout=120, transport=None, log=None):
    """Try providers in order. Returns (obj, provider_label, attempts). Raises Refused at once on a refusal
    (no other provider is tried) and TechnicalFailure when every provider failed technically.
    `validate(obj)` may be attached by the caller through settings['_validate'] and should raise TechnicalFailure."""
    attempts = []
    validate = settings.get("_validate")
    for name in chain(settings):
        spec = spec_for(name, cfg_get, settings)
        tag = f"{spec['label']}" + (f" · {spec['model']}" if spec.get("model") else "")
        try:
            text = await call_model(spec, system, user, timeout, transport)
            obj = parse_output(text)
            if validate:
                obj = validate(obj)
            attempts.append({"provider": tag, "ok": True})
            return obj, tag, attempts
        except Refused as e:
            attempts.append({"provider": tag, "ok": False, "refused": True, "error": str(e)[:300]})
            e.attempts, e.provider = attempts, tag
            raise
        except TechnicalFailure as e:
            attempts.append({"provider": tag, "ok": False, "error": str(e)[:300]})
            if log:
                log(f"AI technical failure ({tag}): {e}")
    err = TechnicalFailure("; ".join(a.get("error", "") for a in attempts) or "no AI provider configured")
    err.attempts = attempts
    raise err
