"""OpenAI-compatible client: model listing, auto-detect, streaming chat with tool calls."""
import asyncio, json
import httpx
from .config import PROVIDERS

LOCAL_PORTS = [("ollama", 11434), ("lmstudio", 1234), ("llamacpp", 8080), ("vllm", 8000), ("colibri", 8000),
               ("jan", 1337), ("localai", 8080), ("custom", 5000), ("custom", 5001)]

def _headers(key):
    h = {"Content-Type": "application/json"}
    if key: h["Authorization"] = f"Bearer {key}"
    h["HTTP-Referer"] = "http://127.0.0.1"; h["X-Title"] = "Jiv Desktop"
    return h

async def list_models(base_url, key="", timeout=6.0):
    base = base_url.rstrip("/")
    async with httpx.AsyncClient(timeout=timeout) as c:
        try:
            r = await c.get(base + "/models", headers=_headers(key)); r.raise_for_status()
            data = r.json()
            return sorted({m.get("id") for m in data.get("data", []) if m.get("id")})
        except Exception:
            # Ollama native fallback
            if "11434" in base:
                r = await c.get(base.replace("/v1", "") + "/api/tags"); r.raise_for_status()
                return sorted(m["name"] for m in r.json().get("models", []))
            raise

async def autodetect():
    found, seen = [], set()
    async def probe(name, port):
        url = f"http://localhost:{port}/v1"
        try:
            models = await list_models(url, timeout=1.5)
            return {"provider": name, "label": PROVIDERS[name]["label"], "base_url": url, "models": models}
        except Exception:
            return None
    res = await asyncio.gather(*(probe(n, p) for n, p in LOCAL_PORTS))
    # 1.10.0: port 8000 is the default for both vLLM and Colibri; Colibri identifies itself (Server: colibri / owned_by colibri)
    coli = None
    try:
        from . import colibri as COLI
        coli = await COLI.probe("http://127.0.0.1:8000/v1", timeout=1.5)
    except Exception: coli = None
    for r in res:
        if not r: continue
        if r["base_url"].endswith(":8000/v1"):
            if coli and coli.get("colibri"):
                if r["provider"] != "colibri": continue
                r["base_url"] = "http://127.0.0.1:8000/v1"
            elif r["provider"] == "colibri": continue
        if r["base_url"] not in seen:
            seen.add(r["base_url"]); found.append(r)
    return found

NO_USAGE: set[str] = set()   # servers that rejected stream_options

async def stream_chat(base_url, key, model, messages, temperature=0.7, tools=None, timeout=300, extra=None):
    """Yield events: ("text", str) / ("tool_calls", [..]) / ("usage", {..}) / ("done", None).
    1.9.0: `extra` = optional sampling fields (top_p, max_tokens, seed, response_format...). temperature=None leaves sampling to the server
    (reasoning models). A server that rejects a field we added (400/422 naming it) gets the request again without that field."""
    extra = {k: v for k, v in (extra or {}).items() if v is not None}
    drop = set()
    for _ in range(4):
        use_extra = {k: v for k, v in extra.items() if k not in drop}
        temp = None if "temperature" in drop else temperature
        try:
            async for ev in _stream_chat(base_url, key, model, messages, temp, tools, base_url not in NO_USAGE, timeout, use_extra): yield ev
            return
        except ProviderError as e:
            if e.status not in (400, 422): raise
            if base_url not in NO_USAGE and "stream_options" in e.text:
                NO_USAGE.add(base_url); continue
            low = e.text.lower()
            bad = [k for k in list(use_extra) + (["temperature"] if temp is not None else []) if k.lower() in low]
            if not bad: raise
            drop.update(bad)
    raise ProviderError(400, "request rejected after removing unsupported options")

async def _stream_chat(base_url, key, model, messages, temperature, tools, want_usage, timeout=300, extra=None):
    body = {"model": model, "messages": messages, "stream": True}
    if temperature is not None: body["temperature"] = temperature
    for k, v in (extra or {}).items(): body[k] = v
    if want_usage: body["stream_options"] = {"include_usage": True}
    if tools: body["tools"] = tools; body["tool_choice"] = "auto"
    calls = {}
    async with httpx.AsyncClient(timeout=httpx.Timeout(float(timeout or 300), connect=10)) as c:
        async with c.stream("POST", base_url.rstrip("/") + "/chat/completions",
                            headers=_headers(key), json=body) as r:
            if r.status_code >= 400:
                txt = (await r.aread()).decode("utf-8", "replace")[:800]
                raise ProviderError(r.status_code, txt)
            async for line in r.aiter_lines():
                line = line.strip()
                if not line.startswith("data:"): continue
                payload = line[5:].strip()
                if payload == "[DONE]": break
                try: chunk = json.loads(payload)
                except Exception: continue
                if isinstance(chunk.get("usage"), dict) and chunk["usage"].get("completion_tokens"): yield ("usage", chunk["usage"])
                for ch in chunk.get("choices") or []:
                    d = ch.get("delta") or ch.get("message") or {}
                    if d.get("content"): yield ("text", d["content"])
                    for tc in d.get("tool_calls") or []:
                        i = tc.get("index", len(calls))
                        cur = calls.setdefault(i, {"id": tc.get("id") or f"call_{i}", "name": "", "arguments": ""})
                        if tc.get("id"): cur["id"] = tc["id"]
                        f = tc.get("function") or {}
                        if f.get("name"): cur["name"] += f["name"]
                        if f.get("arguments"):
                            a = f["arguments"]; cur["arguments"] += a if isinstance(a, str) else json.dumps(a)
    if calls: yield ("tool_calls", [calls[k] for k in sorted(calls)])
    yield ("done", None)

class ProviderError(Exception):
    def __init__(self, status, text):
        super().__init__(f"HTTP {status}: {text}"); self.status = status; self.text = text
    @property
    def tools_unsupported(self):
        t = self.text.lower()
        return self.status in (400, 422, 500) and ("tool" in t or "function" in t)
