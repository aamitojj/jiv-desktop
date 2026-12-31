"""Jiv 1.15.1: recognize requests in chat to install a model or AI component."""
import re

from . import setup_center as SC

_PREFIX = (r"^(?:(?:hey|hi|hello)\s+)?(?:jiv[\s,:]+)?(?:(?:please|pls|kindly)\s+)?"
           r"(?:(?:can|could|would|will)\s+you\s+(?:please\s+)?)?"
           r"(?:(?:i\s+want|i\s+need|i'd\s+like|i\s+would\s+like)\s+(?:you\s+)?to\s+|let's\s+|go\s+ahead\s+and\s+)?")
_REQ = re.compile(_PREFIX + r"(install|download|pull|set\s*up|setup|get)\s+(?:me\s+)?(.+?)\s*[.!?]*$", re.I)
_HING = re.compile(r"^(?:jiv[\s,:]+)?(?:please\s+)?(.+?)\s+(?:install|download)\s+(?:karo|kar\s*do|kardo|karein|karna)(?:\s+please)?[.!?]*$", re.I)

_ALIASES = {
    "stable diffusion": "img_sd15", "stable diffusion 1.5": "img_sd15", "sd 1.5": "img_sd15", "sd15": "img_sd15",
    "sd 1.5": "img_sd15", "sdxl": "img_sdxl", "sdxl lightning": "img_sdxl_lightning",
    "flux": "img_flux_q4", "wan": "vid_wan13b", "wan 2.1": "vid_wan13b", "wan2.1": "vid_wan13b",
    "ltx": "vid_ltx2b", "ltx video": "vid_ltx2b", "realesrgan": "img_upscaler",
    "comfy ui": "comfyui", "comfy": "comfyui",
}
_FAMILIES = re.compile(r"^(llama[\d.]*|qwen[\d.]*|mistral[\w.-]*|mixtral|gemma[\d.]*|phi[\d.-]*|deepseek[\w.-]*|"
                       r"dolphin[\w.-]*|tinydolphin|hermes[\d.]*|nomic-embed-text|codellama|llava|nemotron[\w.-]*|"
                       r"granite[\d.]*|smollm[\d.]*|yi|cogito|gpt-oss|huihui_ai/.*|hf\.co/.*|huggingface\.co/.*)$", re.I)


def blocked_tool_install(command):
    """Detect a shell/code command that itself downloads an AI model or AI engine."""
    c = str(command or "")
    pats = [
        r"\bollama(?:\.exe)?\s+(?:pull|run)\s+\S+",
        r"/api/pull\b",
        r"\bollama(?:\.com)?/install(?:\.sh)?",
        r"\bOllamaSetup\.exe\b",
        r"\b(?:winget|brew|choco|scoop)\s+install\b[^\n;&|]*\bollama\b",
        r"\b(?:hf|huggingface-cli)\s+download\b",
        r"\b(?:snapshot_download|hf_hub_download)\s*\(",
        r"\bgit\s+clone\b[^\n;&|]*ComfyUI",
        r"https?://[^\s'\"]+\.(?:safetensors|gguf|ckpt|onnx)(?:[?\s'\"]|$)",
    ]
    return any(re.search(p, c, re.I) for p in pats)


def _clean(t):
    t = t.strip().strip("`'\"“”‘’ ")
    # Remove a trailing drive phrase; the user still chooses in the card.
    t = re.sub(r"\s+(?:on|to|in|into)\s+(?:drive\s+)?[a-z]:(?:\\[^\s]*)?(?:\s+drive)?$", "", t, flags=re.I)
    t = re.sub(r"\s+(?:for me|on (?:my|this) (?:pc|computer|laptop)|locally|now|please)$", "", t, flags=re.I)
    t = re.sub(r"^(?:the|a|an|some|one|my)\s+", "", t, flags=re.I)
    t = re.sub(r"^(?:local|ai)\s+(?=(?:model|chat model|image model|video model)\b)", "", t, flags=re.I)
    return t.strip().strip("`'\" ")


def parse(query, cfg=None):
    """Return a card description, or None if this isn't an install request."""
    q = " ".join(str(query or "").strip().split())
    if not q or len(q) > 300 or "\n" in str(query or "").strip():
        return None
    m = re.fullmatch(r"(?:please\s+)?ollama\s+pull\s+([A-Za-z0-9._:/-]+)", q, re.I)
    if m:
        verb, target = "pull", m.group(1)
    else:
        m = _REQ.match(q)
        if m:
            verb, target = m.group(1).lower(), m.group(2)
        else:
            m = _HING.match(q)
            if not m:
                return None
            verb, target = "install", m.group(1)
    target = _clean(target)
    low = target.lower()
    from . import adult as AD, model_finder as MF

    adult_on = bool(AD.enabled(cfg)) if cfg is not None else False

    def card(name, endpoint=None, request=None, **kw):
        return {"name": name, "endpoint": endpoint, "request": request or {}, **kw}

    if re.search(r"\b(face[\s-]?swap|faceswap)\b", low):
        if adult_on:
            return card("Face Swap", blocked="Face Swap is not available in Adult Studio.")
        if re.search(r"nudif|undress|deepnude|deepfake", low):
            return card("Face Swap", blocked="Jiv won't install nudify or deepfake tools.")
        return card("Face Swap Engine", "/api/setup/center/faceswap", {"enhancer": "enhancer" in low, "only_enhancer": False})

    reason = MF.blocked_reason(target)

    if re.fullmatch(r"(?:all\s+)?(?:the\s+)?recommended(?:\s+(?:ai\s+)?(?:components|models|setup|tools))?", low):
        return card("Recommended components", "/api/setup/center/install", {"recommended": True, "items": []})
    if re.fullmatch(r"(?:local\s+)?safety(?:\s+(?:check|checker|classifier))?", low):
        return card("Local safety check", "/api/setup/center/safety", {})

    stripped = re.sub(r"\s+(?:ai\s+)?(?:model|llm|checkpoint|engine|component)$", "", target, flags=re.I).strip()
    stripped = re.sub(r"^(?:(?:image|video|chat|ai)\s+)?(?:model|llm|checkpoint)\s+", "", stripped, flags=re.I).strip()
    sl = stripped.lower()
    mentions_model = bool(re.search(r"\b(model|models|llm|checkpoint|ollama|comfyui)\b", low))

    if reason and (mentions_model or reason == "minors" or MF._FACESWAP_NUDIFY_RE.search(target.replace("_", "-"))):
        return card(target, blocked="This install is blocked by Jiv's safety rules.")

    if sl in ("", "ai", "new", "new ai", "another", "model", "models", "local", "uncensored", "uncensored ai",
              "abliterated", "image", "video", "chat") or re.fullmatch(r"(?:an?\s+)?(?:uncensored|abliterated)(?:\s+(?:ai|chat|image|video))?", sl):
        if mentions_model or sl == "ai":
            return card("an AI model", finder=True)
        return None

    by_id = {c["id"]: c for c in SC.COMPONENTS}
    cid = _ALIASES.get(sl) or (sl if sl in by_id else None)
    if not cid:
        for c in SC.COMPONENTS:
            name = c["name"].lower()
            short = re.sub(r"\s*\(.*\)$", "", name)
            if sl in (name, short) or sl == str(c.get("ollama_name") or "").lower():
                cid = c["id"]
                break
    if cid:
        c = by_id[cid]
        if c.get("adult_only") and not adult_on:
            return card(c["name"], blocked=f"{c['name']} needs Adult Studio's 18+ opt-in.")
        return card(c["name"], "/api/setup/center/install", {"recommended": False, "items": [cid]})

    from . import models_catalog as MC
    known = {m["name"].lower(): m["name"] for m in MC.CATALOG}
    if sl in known:
        return card(known[sl], "/api/ollama/pull", {"model": known[sl], "approved": True})

    tagged = bool(re.fullmatch(r"[a-z0-9][a-z0-9._/-]*:[a-z0-9][a-z0-9._-]*", sl))
    for c in MF.CURATED:
        n = c["name"].lower()
        if sl == n or (c["kind"] == "chat" and sl.startswith(n + ":")):
            if c.get("adult_only") and not adult_on:
                return card(c["name"], blocked=f"{c['name']} needs Adult Studio's 18+ opt-in.")
            if sl == n:
                return card(c["name"], "/api/setup/finder/install", {"ids": [c["id"]]}, finder=True, finder_id=c["id"])
            return card(stripped, "/api/ollama/pull", {"model": stripped, "approved": True})
        if c["kind"] != "chat" and sl in ("dreamshaper", "pony diffusion", "pony") and n.startswith(sl.split()[0]):
            if not adult_on:
                return card(c["name"], blocked=f"{c['name']} needs Adult Studio's 18+ opt-in.")
            return card(c["name"], "/api/setup/finder/install", {"ids": [c["id"]]}, finder=True, finder_id=c["id"])

    base = sl.split(":", 1)[0]
    valid = bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]{0,199}", stripped))
    if valid and (tagged or _FAMILIES.match(base) or (mentions_model and verb in ("install", "download", "pull"))):
        if reason:
            return card(stripped, blocked="This install is blocked by Jiv's safety rules.")
        # An unknown file-like download without model wording shouldn't be treated as an AI model.
        if not tagged and not _FAMILIES.match(base) and not mentions_model:
            return None
        return card(stripped, "/api/ollama/pull", {"model": stripped, "approved": True})
    if mentions_model and verb in ("install", "download", "pull"):
        return card(target, finder=True)
    return None
