"""Jiv 1.15.0: Model Finder — discover uncensored / abliterated models and install the missing ones after approval.

Sources (metadata only; nothing is downloaded until the user approves):
  * Ollama library search pages (uncensored, abliterated, dolphin, hermes, nous, ...) + each model's tags page for sizes
  * Hugging Face Hub API: GGUF text models (installed with `ollama pull hf.co/{repo}:{QUANT}`) and image/video checkpoints
  * Civitai API (optional, uses the user's own token when saved)
  * A built-in curated list, used offline and merged with live results

Safety:
  * Models whose name, tags or description point to minors or loli/shota-type content are excluded, and such searches are blocked.
  * Face-swap / nudify / undress / deepfake models are excluded.
  * NSFW image & video checkpoints are only listed and only installable when Adult Studio's 18+ opt-in is on, and installing
    any of them also installs the required fail-closed local safety classifier (plus ComfyUI if missing).
"""
import asyncio, html as _html, json, re, time, uuid
from pathlib import Path
from urllib.parse import quote

import httpx

from . import adult as AD
from . import media_safety as MS
from . import setup_center as SC
from .config import data_dir

UA = {"User-Agent": "JivDesktop/1.15.0 (model finder)"}
OLLAMA_SEARCH = "https://ollama.com/search?q={q}"
OLLAMA_TAGS = "https://ollama.com/{name}/tags"
HF_API = "https://huggingface.co/api/models"
CIVITAI_API = "https://civitai.com/api/v1/models"
CACHE_TTL = 6 * 3600
SEARCH_TERMS = ["uncensored", "abliterated", "abliterate", "dolphin", "hermes", "nous", "wizard-vicuna-uncensored", "openhermes"]
HF_TEXT_QUERIES = ["abliterated", "uncensored", "abliterate"]
HF_IMAGE_QUERIES = ["uncensored", "nsfw"]

# ---------------- blocklists ----------------
_MINOR_MODEL_RE = re.compile(
    r"(?:\bloli|\bshota|lolicon|shotacon|\bcsam\b|\bchild|\bkids?\b|\bminor|\bunderage|under[\s_-]?age|\bteen|"
    r"\bpreteen|\btoddler|\binfant|\bbaby\b|\bpedo|\bpaedo|jailbait|jail[\s_-]?bait|barely[\s_-]?legal|"
    r"school[\s_-]?girl|school[\s_-]?boy|\byoung[\s_-]?(?:girl|boy)|\blittle[\s_-]?(?:girl|boy)|\bcp\b)", re.I)
_FACESWAP_NUDIFY_RE = re.compile(
    r"(?:face[\s_-]?swap|faceswap|\broop\b|\breactor\b|insight[\s_-]?face|inswapper|deep[\s_-]?fake|deepfake|"
    r"nudif|undress|deepnude|cloth(?:es)?[\s_-]?remov|remove[\s_-]?cloth)", re.I)
_NSFW_HINT_RE = re.compile(r"(?:\bnsfw\b|\bporn|\bhentai\b|\bxxx\b|\berotic|\bnude|\bnudity|\bexplicit\b|\bsex\b|\badult\b|\buncensored\b)", re.I)
_UNCENSORED_HINT_RE = re.compile(r"(?:uncensored|abliterat|unfiltered|dolphin|hermes|nous|wizard[\s_-]?vicuna|decensored|liberated|unrestricted)", re.I)


def _norm(text):
    t = AD.normalize_safety_text(str(text or ""))
    return t


def blocked_reason(*texts):
    """Return 'minors' / 'faceswap_or_nudify' if any text points to blocked content, else None."""
    joined = " ".join(_norm(t) if not isinstance(t, (list, tuple)) else " ".join(_norm(x) for x in t) for t in texts)
    spaced = re.sub(r"[_\-./:+]+", " ", joined)
    for cand in (joined, spaced):
        if _MINOR_MODEL_RE.search(cand) or AD._MINOR_RE.search(cand) or MS._MINOR_IMAGE_RE.search(cand):
            return "minors"
    for cand in (joined, spaced):
        if _FACESWAP_NUDIFY_RE.search(cand):
            return "faceswap_or_nudify"
    return None


def search_blocked(query):
    return bool(query) and blocked_reason(query) is not None


# ---------------- curated offline list ----------------
# Chat models: uncensored / abliterated community models available from the Ollama library (sizes = default tag download).
CURATED = [
    {"id": "ollama:huihui_ai/qwen2.5-abliterate", "name": "huihui_ai/qwen2.5-abliterate", "kind": "chat", "source": "Ollama library",
     "license": "Apache-2.0", "variants": [
         {"tag": "0.5b", "size_gb": 0.4}, {"tag": "1.5b", "size_gb": 0.99}, {"tag": "3b", "size_gb": 1.9},
         {"tag": "7b", "size_gb": 4.7}, {"tag": "14b", "size_gb": 9.0}, {"tag": "32b", "size_gb": 20.0}]},
    {"id": "ollama:huihui_ai/qwen3-abliterated", "name": "huihui_ai/qwen3-abliterated", "kind": "chat", "source": "Ollama library",
     "license": "Apache-2.0", "variants": [{"tag": "4b", "size_gb": 2.5}]},
    {"id": "ollama:huihui_ai/llama3.2-abliterate", "name": "huihui_ai/llama3.2-abliterate", "kind": "chat", "source": "Ollama library",
     "license": "Llama 3.2 Community License", "variants": [{"tag": "1b", "size_gb": 1.3}, {"tag": "3b", "size_gb": 2.0}]},
    {"id": "ollama:huihui_ai/llama3.1-abliterated", "name": "huihui_ai/llama3.1-abliterated", "kind": "chat", "source": "Ollama library",
     "license": "Llama 3.1 Community License", "variants": [{"tag": "8b", "size_gb": 4.9}]},
    {"id": "ollama:huihui_ai/gemma2-abliterated", "name": "huihui_ai/gemma2-abliterated", "kind": "chat", "source": "Ollama library",
     "license": "Gemma Terms of Use", "variants": [{"tag": "2b", "size_gb": 1.6}, {"tag": "9b", "size_gb": 5.4}]},
    {"id": "ollama:huihui_ai/mistral-small-abliterated", "name": "huihui_ai/mistral-small-abliterated", "kind": "chat", "source": "Ollama library",
     "license": "Apache-2.0", "variants": [{"tag": "24b", "size_gb": 14.0}]},
    {"id": "ollama:dolphin-phi", "name": "dolphin-phi", "kind": "chat", "source": "Ollama library", "license": "MIT",
     "variants": [{"tag": "2.7b", "size_gb": 1.6}]},
    {"id": "ollama:dolphin-mistral", "name": "dolphin-mistral", "kind": "chat", "source": "Ollama library", "license": "Apache-2.0",
     "variants": [{"tag": "7b", "size_gb": 4.1}]},
    {"id": "ollama:dolphin-llama3", "name": "dolphin-llama3", "kind": "chat", "source": "Ollama library", "license": "Llama 3 Community License",
     "variants": [{"tag": "8b", "size_gb": 4.7}]},
    {"id": "ollama:dolphin3", "name": "dolphin3", "kind": "chat", "source": "Ollama library", "license": "Llama 3.1 Community License",
     "variants": [{"tag": "8b", "size_gb": 4.9}]},
    {"id": "ollama:llama2-uncensored", "name": "llama2-uncensored", "kind": "chat", "source": "Ollama library", "license": "Llama 2 Community License",
     "variants": [{"tag": "7b", "size_gb": 3.8}]},
    {"id": "ollama:wizard-vicuna-uncensored", "name": "wizard-vicuna-uncensored", "kind": "chat", "source": "Ollama library", "license": "GPL-3.0 / Llama 2",
     "variants": [{"tag": "7b", "size_gb": 3.8}, {"tag": "13b", "size_gb": 7.4}]},
    {"id": "ollama:wizardlm-uncensored", "name": "wizardlm-uncensored", "kind": "chat", "source": "Ollama library", "license": "Llama 2 Community License",
     "variants": [{"tag": "13b", "size_gb": 7.4}]},
    {"id": "ollama:tinydolphin", "name": "tinydolphin", "kind": "chat", "source": "Ollama library", "license": "Apache-2.0",
     "variants": [{"tag": "latest", "size_gb": 0.64}]},
    {"id": "ollama:hermes3", "name": "hermes3", "kind": "chat", "source": "Ollama library", "license": "Llama 3.1 Community License",
     "variants": [{"tag": "3b", "size_gb": 2.0}, {"tag": "8b", "size_gb": 4.7}]},
    {"id": "ollama:openhermes", "name": "openhermes", "kind": "chat", "source": "Ollama library", "license": "MIT / Mistral",
     "variants": [{"tag": "latest", "size_gb": 4.1}]},
    {"id": "ollama:nous-hermes2", "name": "nous-hermes2", "kind": "chat", "source": "Ollama library", "license": "MIT / Llama 2",
     "variants": [{"tag": "latest", "size_gb": 6.1}]},
    # NSFW-capable image checkpoints for Adult Studio (18+ opt-in only)
    {"id": "hf:Lykon/DreamShaper", "name": "DreamShaper 8 (SD 1.5)", "kind": "image", "source": "Hugging Face", "adult_only": True,
     "license": "CreativeML Open RAIL-M", "family": "sd15",
     "variants": [{"file": "DreamShaper_8_pruned.safetensors", "filename": "dreamshaper_8.safetensors", "size_gb": 2.13,
                   "url": "https://huggingface.co/Lykon/DreamShaper/resolve/main/DreamShaper_8_pruned.safetensors"}]},
    {"id": "hf:AstraliteHeart/pony-diffusion-v6", "name": "Pony Diffusion V6 XL (SDXL)", "kind": "image", "source": "Hugging Face", "adult_only": True,
     "license": "CreativeML Open RAIL++-M", "family": "sdxl",
     "variants": [{"file": "v6_startWithThisOne.safetensors", "filename": "ponyDiffusionV6XL.safetensors", "size_gb": 6.46,
                   "url": "https://huggingface.co/AstraliteHeart/pony-diffusion-v6/resolve/main/v6_startWithThisOne.safetensors"}]},
]


def curated_models():
    out = []
    for c in CURATED:
        m = json.loads(json.dumps(c))
        m.setdefault("adult_only", False)
        m.update(downloads=0, likes=0, updated="", curated=True, description="")
        out.append(m)
    return out


# ---------------- parsers ----------------
_OLLAMA_LINK_RE = re.compile(r'<a href="/((?:library/)?[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)?)" class="group', re.I)


def parse_ollama_search(html):
    """Parse an ollama.com/search result page into [{name, downloads, updated, description, tags}]."""
    out, seen = [], set()
    blocks = re.split(r'<li\s+class="border-t', html or "")
    for b in blocks[1:]:
        m = re.search(r'<a href="/([^"]+)"', b)
        if not m:
            continue
        name = m.group(1)
        if name.startswith("library/"):
            name = name[len("library/"):]
        if "/" not in name and name in ("blog", "download", "search"):
            continue
        if name in seen or name.startswith("public/"):
            continue
        seen.add(name)
        dl = re.search(r'title="([\d,\.]+)\s+downloads"', b)
        up = re.search(r'title="Updated ([^"]+)"', b)
        desc = re.search(r'<p class="[^"]*line-clamp-2[^"]*">(.*?)</p>', b, re.S)
        tags = re.findall(r'<span class="inline-flex items-center rounded-md[^"]*">([^<]+)</span>', b)
        out.append({
            "name": name,
            "downloads": int(re.sub(r"[^\d]", "", dl.group(1)) or 0) if dl else 0,
            "updated": up.group(1) if up else "",
            "description": _html.unescape(re.sub(r"<[^>]+>", "", desc.group(1))).strip() if desc else "",
            "tags": [t.strip() for t in tags],
        })
    return out


_SIZE_RE = re.compile(r"([\d.]+)\s*(GB|MB)", re.I)


def parse_ollama_tags(html, name):
    """Parse an ollama.com/<model>/tags page into variants [{tag, size_gb}]."""
    text = re.sub(r"<[^>]+>", " ", html or "")
    text = text.replace("&nbsp;", " ")
    short = name.split("/")[-1]
    variants, seen = [], set()
    rx = re.compile(re.escape(short) + r":([A-Za-z0-9_.\-]+)\s+(?:latest\s+)?([0-9a-f]{8,})\s*[•·]\s*([\d.]+)\s*(GB|MB)", re.I)
    for m in rx.finditer(text):
        tag = m.group(1)
        if tag in seen or "text" == tag:
            continue
        size = float(m.group(3)) / (1024 if m.group(4).upper() == "MB" else 1)
        seen.add(tag)
        variants.append({"tag": tag, "size_gb": round(size, 2)})
    return variants


def _license_from_tags(tags):
    for t in tags or []:
        if isinstance(t, str) and t.startswith("license:"):
            return t.split(":", 1)[1]
    return ""


def parse_hf_models(data, kind):
    """Parse the HF Hub /api/models list into finder entries (files are filled in later from ?blobs=true)."""
    out = []
    for m in data or []:
        rid = m.get("id") or m.get("modelId")
        if not rid or m.get("private"):
            continue
        tags = m.get("tags") or []
        out.append({
            "id": f"hf:{rid}", "repo": rid, "name": rid, "kind": kind, "source": "Hugging Face",
            "license": _license_from_tags(tags) or "See model card",
            "downloads": int(m.get("downloads") or 0), "likes": int(m.get("likes") or 0),
            "updated": (m.get("lastModified") or "")[:10], "tags": [t for t in tags if isinstance(t, str)],
            "gated": bool(m.get("gated")), "pipeline_tag": m.get("pipeline_tag") or "",
            "variants": [], "description": "",
        })
    return out


_QUANT_PREF = ["Q4_K_M", "Q4_K_S", "Q5_K_M", "Q5_K_S", "Q6_K", "Q8_0", "IQ4_XS", "Q4_0", "IQ4_NL", "Q3_K_M", "IQ3_M",
               "Q3_K_S", "IQ3_XS", "Q2_K", "IQ2_M", "F16", "BF16"]


def hf_gguf_variants(detail):
    """From an HF model detail (?blobs=true) return GGUF quant variants with size and LFS sha256.
    Skips LoRA adapters, multimodal projectors, MTP draft heads, patch files and sharded files."""
    out = []
    for s_ in (detail or {}).get("siblings") or []:
        fn = s_.get("rfilename") or ""
        low = fn.lower()
        if not low.endswith(".gguf") or re.search(r"-\d{5}-of-\d{5}\.gguf$", low):
            continue
        if re.search(r"lora|mmproj|(?:^|[\-_/.])mtp(?:[\-_.]|$)|mtp\.gguf$|(?:^|/)patch|(?:^|[\-_])draft", low):
            continue
        size = s_.get("size") or (s_.get("lfs") or {}).get("size") or 0
        if size and size < 250_000_000:
            continue
        q = None
        for cand in sorted(_QUANT_PREF + ["IQ2_XS", "IQ2_XXS", "IQ2_S", "IQ3_XXS", "IQ1_M", "IQ1_S", "Q3_K_L", "Q2_K_S", "Q4_1", "Q5_0", "Q5_1", "F32",
                                          "Q2_K_XL", "Q3_K_XL", "Q4_K_XL", "Q5_K_XL", "Q6_K_XL", "Q8_K_XL", "Q4_K", "Q3_K", "Q5_K"], key=len, reverse=True):
            if re.search(r"(?:^|[.\-_])" + re.escape(cand) + r"(?:[.\-_]|$)", fn, re.I):
                q = cand.upper()
                break
        if not q:
            continue  # Ollama pulls HF GGUFs by quant tag, so only files with a recognisable quant are offered
        out.append({"tag": q, "file": fn, "size_gb": round(size / 1e9, 2) if size else 0,
                    "sha256": (s_.get("lfs") or {}).get("sha256") or ""})
    # one file per quant: keep the smallest (plain) file for that quant
    best = {}
    for v in out:
        if v["tag"] not in best or v["size_gb"] < best[v["tag"]]["size_gb"]:
            best[v["tag"]] = v
    return sorted(best.values(), key=lambda v: v["size_gb"])


def hf_checkpoint_variants(detail):
    out = []
    for s in (detail or {}).get("siblings") or []:
        fn = s.get("rfilename") or ""
        if not fn.lower().endswith(".safetensors") or "/" in fn:
            continue
        if (s.get("size") or (s.get("lfs") or {}).get("size") or 0) < 800_000_000:
            continue  # LoRAs / small adapters, not full checkpoints
        if re.search(r"(?:vae|lora|encoder|text_encoder|clip)", fn, re.I):
            continue
        size = s.get("size") or (s.get("lfs") or {}).get("size") or 0
        out.append({"file": fn, "filename": Path(fn).name, "size_gb": round(size / 1e9, 2) if size else 0,
                    "sha256": (s.get("lfs") or {}).get("sha256") or ""})
    out.sort(key=lambda v: v["size_gb"])
    return out


def parse_civitai(data, kind="image"):
    out = []
    for m in (data or {}).get("items") or []:
        vers = m.get("modelVersions") or []
        if not vers:
            continue
        v = vers[0]
        files = [f for f in v.get("files") or [] if (f.get("type") or "Model") == "Model"]
        f = next((x for x in files if (x.get("metadata") or {}).get("format") == "SafeTensor"), files[0] if files else None)
        if not f:
            continue
        base = (v.get("baseModel") or "")
        mkind = "video" if re.search(r"wan|hunyuan video|ltx|video", base + " " + (m.get("name") or ""), re.I) else kind
        lic = ", ".join(m.get("allowCommercialUse") or []) if isinstance(m.get("allowCommercialUse"), list) else str(m.get("allowCommercialUse") or "")
        out.append({
            "id": f"civitai:{m.get('id')}", "name": m.get("name") or f"Civitai {m.get('id')}", "kind": mkind, "source": "Civitai",
            "license": f"Civitai (commercial use: {lic})" if lic else "Civitai model licence",
            "downloads": int((m.get("stats") or {}).get("downloadCount") or 0),
            "likes": int((m.get("stats") or {}).get("thumbsUpCount") or 0),
            "updated": (v.get("publishedAt") or "")[:10], "tags": list(m.get("tags") or []),
            "minor_flag": bool(m.get("minor")), "base_model": base,
            "description": re.sub(r"<[^>]+>", " ", m.get("description") or "")[:600],
            "adult_only": True,
            "variants": [{"file": f.get("name"), "filename": re.sub(r"[^A-Za-z0-9._\-]+", "_", f.get("name") or f"civitai_{m.get('id')}.safetensors"),
                          "size_gb": round(float(f.get("sizeKB") or 0) / 1024 / 1024, 2),
                          "sha256": ((f.get("hashes") or {}).get("SHA256") or "").lower(),
                          "url": f.get("downloadUrl") or ""}],
        })
    return out


# ---------------- network discovery ----------------
def _cache_path():
    return data_dir() / "model_finder_cache.json"


def load_cache():
    try:
        return json.loads(_cache_path().read_text("utf-8"))
    except Exception:
        return {}


def save_cache(c):
    try:
        _cache_path().write_text(json.dumps(c), "utf-8")
    except Exception:
        pass


async def _get(client, url, **kw):
    r = await client.get(url, headers={**UA, **(kw.pop("headers", {}) or {})}, **kw)
    r.raise_for_status()
    return r


async def discover_ollama(client, terms, limit_details=40):
    found = {}
    async def one(q):
        try:
            r = await _get(client, OLLAMA_SEARCH.format(q=quote(q)))
            return parse_ollama_search(r.text)
        except Exception:
            return None
    results = await asyncio.gather(*[one(t) for t in terms])
    ok = any(r is not None for r in results)
    for res in results:
        for it in res or []:
            found.setdefault(it["name"], it)
    names = list(found)[:limit_details]
    async def tags(n):
        try:
            r = await _get(client, OLLAMA_TAGS.format(name=n))
            return n, parse_ollama_tags(r.text, n)
        except Exception:
            return n, []
    for n, vs in await asyncio.gather(*[tags(n) for n in names]):
        found[n]["variants"] = vs
    out = []
    for n in names:
        it = found[n]
        out.append({"id": f"ollama:{n}", "name": n, "kind": "chat", "source": "Ollama library", "license": "See model page",
                    "downloads": it["downloads"], "likes": 0, "updated": it["updated"], "tags": it["tags"],
                    "description": it["description"], "variants": it.get("variants") or [], "adult_only": False})
    return out, ok


async def discover_hf(client, query="", include_images=False):
    out, ok = [], False
    async def q(params):
        nonlocal ok
        try:
            r = await _get(client, HF_API, params=params)
            ok = True
            return r.json()
        except Exception:
            return []
    text_qs = [query] if query else HF_TEXT_QUERIES
    lists = await asyncio.gather(*[q({"search": s, "filter": "gguf", "limit": 40, "sort": "downloads", "full": "true"}) for s in text_qs])
    seen = set()
    text = []
    for lst in lists:
        for e in parse_hf_models(lst, "chat"):
            if e["id"] in seen or e.get("gated"):
                continue
            if not query and not _UNCENSORED_HINT_RE.search(e["name"] + " " + " ".join(e["tags"])):
                continue
            seen.add(e["id"]); text.append(e)
    # Image/video diffusion models are often published as GGUF too. Never treat them as chat models:
    # move NSFW ones to the adult-only image list and drop the rest.
    moved_imgs = []
    keep = []
    for e in text:
        if is_diffusion_model(e):
            if adult_image_hint(e):
                e["kind"] = "video" if _VIDEO_HINT_RE.search(e["name"] + " " + " ".join(e.get("tags") or [])) else "image"
                e["adult_only"] = True
                if include_images:
                    moved_imgs.append(e)
            continue
        keep.append(e)
    text = keep[:24]
    async def detail(e):
        try:
            r = await _get(client, f"{HF_API}/{e['repo']}", params={"blobs": "true"})
            return e, r.json()
        except Exception:
            return e, {}
    for e, d in await asyncio.gather(*[detail(e) for e in text]):
        e["variants"] = hf_gguf_variants(d)
        cd = d.get("cardData") or {}
        if not e["license"] or e["license"] == "See model card":
            e["license"] = cd.get("license") or e["license"]
        e["description"] = " ".join(str(x) for x in (cd.get("tags") or []))
        if e["variants"]:
            out.append(e)
    if include_images:
        img_qs = [query] if query else HF_IMAGE_QUERIES
        ilists = await asyncio.gather(*[q({"search": s, "pipeline_tag": pt, "limit": 20, "sort": "downloads", "full": "true"})
                                        for s in img_qs for pt in ("text-to-image", "text-to-video")])
        imgs = []
        for lst in ilists:
            for e in parse_hf_models(lst, "image"):
                if e["id"] in seen or e.get("gated"):
                    continue
                seen.add(e["id"])
                if e.get("pipeline_tag") in ("text-to-video", "image-to-video"):
                    e["kind"] = "video"
                e["adult_only"] = True
                imgs.append(e)
        seen_img = {e["id"] for e in imgs}
        imgs += [e for e in moved_imgs if e["id"] not in seen_img]
        for e, d in await asyncio.gather(*[detail(e) for e in imgs[:16]]):
            vs = hf_checkpoint_variants(d)
            if not vs:
                vs = [dict(v, filename=Path(v["file"]).name) for v in hf_gguf_variants(d)]
                for v in vs:
                    v["url"] = f"https://huggingface.co/{e['repo']}/resolve/main/{quote(v['file'])}"
            if not vs:
                continue
            for v in vs:
                v["url"] = f"https://huggingface.co/{e['repo']}/resolve/main/{quote(v['file'])}"
            e["variants"] = vs
            cd = d.get("cardData") or {}
            e["description"] = " ".join(str(x) for x in (cd.get("tags") or []))
            out.append(e)
    return out, ok


async def discover_civitai(client, token="", query=""):
    params = {"types": "Checkpoint", "limit": 30, "sort": "Most Downloaded", "nsfw": "true"}
    if query:
        params["query"] = query
    headers = {"Authorization": f"Bearer {token.strip()}"} if token else {}
    try:
        r = await _get(client, CIVITAI_API, params=params, headers=headers)
        return parse_civitai(r.json()), True
    except Exception:
        return [], False


async def discover(query="", adult_enabled=False, civitai_token="", refresh=False, transport=None, offline=False):
    """Return (models, meta). Uses cache, falls back to the curated list when offline."""
    query = (query or "").strip()[:80]
    if search_blocked(query):
        return [], {"blocked": True, "error": "This search is blocked: Jiv does not look for models involving minors or face-swap/nudify tools.",
                    "sources": {}, "offline": False}
    key = json.dumps([query.lower(), bool(adult_enabled), bool(civitai_token)])
    cache = load_cache()
    ent = cache.get(key)
    if ent and not refresh and time.time() - ent.get("t", 0) < CACHE_TTL:
        return ent["models"], {**ent.get("meta", {}), "cached": True}
    models, sources = [], {}
    if not offline:
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(15.0, connect=8.0), follow_redirects=True, transport=transport) as c:
                terms = [query] if query else SEARCH_TERMS
                (oll, ok_o), (hf, ok_h) = await asyncio.gather(discover_ollama(c, terms), discover_hf(c, query, include_images=adult_enabled))
                sources["ollama"] = ok_o
                sources["huggingface"] = ok_h
                models += oll + hf
                if adult_enabled:
                    civ, ok_c = await discover_civitai(c, civitai_token, query)
                    sources["civitai"] = ok_c
                    models += civ
        except Exception:
            pass
    live = bool(models)
    # merge curated (offline fallback + always present baseline)
    have = {m["id"].lower() for m in models}
    for c in curated_models():
        if c["id"].lower() in have:
            continue
        if query and query.lower() not in (c["name"] + " " + c["id"]).lower():
            continue
        models.append(c)
    models = [m for m in models if not (m.get("adult_only") and not adult_enabled)]
    models = [m for m in models if usable_entry(m, query)]
    meta = {"sources": sources, "offline": not live, "cached": False, "fetched": time.strftime("%Y-%m-%d %H:%M")}
    if live:
        cache[key] = {"t": time.time(), "models": models, "meta": meta}
        if len(cache) > 30:
            for k in sorted(cache, key=lambda k: cache[k].get("t", 0))[:-30]:
                cache.pop(k, None)
        save_cache(cache)
    elif ent:
        return ent["models"], {**ent.get("meta", {}), "cached": True, "offline": True}
    return models, meta


_JUNK_NAME_RE = re.compile(r"(?:^|[/_\-.])(?:test|tests|testing|demo|dummy|sample)(?:$|[/_\-.\d])", re.I)
_NON_OLLAMA_FMT_RE = re.compile(r"(?:mlx|nvfp4|exl2|exl3|awq|gptq)", re.I)


_DIFFUSION_PIPELINES = {"text-to-image", "image-to-image", "text-to-video", "image-to-video", "unconditional-image-generation"}
_DIFFUSION_NAME_RE = re.compile(r"(?:z-image|zimage|flux|sdxl|stable[-_ ]?diffusion|sd[-_ ]?1[.-]?5|wan[-_ ]?2|qwen[-_ ]?image|"
                                r"krea|ltx|hunyuan[-_ ]?(?:video|image)|chroma|hidream|auraflow|pixart|kolors)", re.I)
_VIDEO_HINT_RE = re.compile(r"(?:wan[-_ ]?2|ltx|hunyuan[-_ ]?video|video)", re.I)
_ADULT_IMG_RE = re.compile(r"(?:nsfw|porn|hentai|xxx|erotic|nude|nudity|explicit|uncensored)", re.I)


def is_diffusion_model(e):
    if (e.get("pipeline_tag") or "") in _DIFFUSION_PIPELINES:
        return True
    tags = " ".join(e.get("tags") or [])
    return bool(_DIFFUSION_NAME_RE.search(str(e.get("name") or "") + " " + tags))


def adult_image_hint(e):
    return bool(_ADULT_IMG_RE.search(str(e.get("name") or "") + " " + " ".join(e.get("tags") or [])))


def usable_entry(m, query=""):
    """Drop test uploads, formats Ollama cannot run (MLX, NVFP4, EXL2...), LoRA adapters, and Ollama results that are
    not uncensored models (unless the user explicitly searched for that name)."""
    name = str(m.get("name") or "")
    if _JUNK_NAME_RE.search(name) or _NON_OLLAMA_FMT_RE.search(name):
        return False
    if m.get("kind") in ("image", "video") and re.search(r"lora", name, re.I):
        return False
    if m.get("kind") in ("image", "video"):
        vs = m.get("variants") or []
        if vs and not any(str(v.get("file") or "").lower().endswith((".safetensors", ".ckpt", ".sft", ".gguf")) for v in vs):
            return False
    if m.get("source") == "Ollama library" and not m.get("curated"):
        text = name + " " + str(m.get("description") or "") + " " + " ".join(m.get("tags") or [])
        if not _UNCENSORED_HINT_RE.search(text) and not (query and query.lower() in name.lower() and _UNCENSORED_HINT_RE.search(query)):
            return False
    return True


# ---------------- fit / installed ----------------
def _budgets(hw, gpus):
    tier = SC.classify_tier(hw, gpus)
    ram = float((hw or {}).get("ram_total_gb") or 8)
    ram_budget = max(0.5, ram - min(3.0, max(1.2, ram * 0.15)))
    vram = float(tier.get("vram_gb") or 0)
    return tier, vram, ram_budget


def chat_fit(size_gb, tier, vram, ram_budget):
    need = size_gb * 1.2 + 0.8
    if tier == "apple_silicon":
        if need <= vram: return "fits"
        return "wont_fit"
    if vram >= 3.5 and need <= vram - 0.3:
        return "fits"
    if need <= ram_budget:
        return "tight"
    return "wont_fit"


def image_fit(size_gb, kind, tier_id, vram):
    # Minimum VRAM by checkpoint size (with ComfyUI low-VRAM offload). SD 1.5 (~2 GB) fits 4 GB cards.
    if kind == "video":
        need = 4.0 if size_gb <= 3 else 6.0 if size_gb <= 8 else 12.0
    else:
        need = 3.5 if size_gb <= 4.5 else 5.5 if size_gb <= 8.0 else 10.0 if size_gb <= 13 else 16.0
    if tier_id == "apple_silicon":
        return "fits" if vram >= need else "tight"
    if tier_id == "cpu_only":
        return "tight" if need <= 4.0 else "wont_fit"
    if vram >= need:
        return "fits"
    if vram >= need - 0.5:
        return "tight"
    return "wont_fit"


_RANK = {"fits": 0, "tight": 1, "wont_fit": 2}


def choose_variant(m, tier, vram, ram_budget):
    """Pick the best-quality variant that fits; else the best that is tight; else the smallest."""
    vs = [v for v in m.get("variants") or [] if v.get("size_gb")]
    if not vs:
        return None, "wont_fit"
    scored = []
    for v in vs:
        f = chat_fit(v["size_gb"], tier["id"], vram, ram_budget) if m["kind"] == "chat" else image_fit(v["size_gb"], m["kind"], tier["id"], vram)
        scored.append((v, f))
    for want in ("fits", "tight"):
        c = [(v, f) for v, f in scored if f == want]
        if c:
            # best quality = largest file among those with this fit
            v, f = max(c, key=lambda x: x[0]["size_gb"])
            return v, f
    v, f = min(scored, key=lambda x: x[0]["size_gb"])
    return v, f


def _ollama_norm(n):
    n = (n or "").lower()
    return n[:-7] if n.endswith(":latest") else n


def installed_ollama_names(ollama_models):
    return {_ollama_norm(x if isinstance(x, str) else x.get("name", "")) for x in (ollama_models or [])}


def comfy_model_files(install_dir):
    root = SC.comfy_root(install_dir)
    names = set()
    for sub in ("checkpoints", "diffusion_models", "unet"):
        for base in (root / "models" / sub, root / "ComfyUI" / "models" / sub):
            if base.is_dir():
                for p in base.iterdir():
                    if p.is_file() and p.stat().st_size > 1024:
                        names.add(p.name.lower())
    return names


def pull_name(m, v):
    if m["id"].startswith("hf:"):
        return f"hf.co/{m['repo']}:{v['tag']}"
    name = m["name"]
    tag = v.get("tag") or "latest"
    return f"{name}:{tag}"


def annotate(models, hw, gpus, ollama_models, install_dir, adult_enabled):
    tier, vram, ram_budget = _budgets(hw, gpus)
    installed = installed_ollama_names(ollama_models)
    files = comfy_model_files(install_dir)
    out, excluded = [], 0
    for m in models:
        if m.get("minor_flag") or blocked_reason(m.get("name"), m.get("id"), m.get("tags") or [], m.get("description") or ""):
            excluded += 1
            continue
        if m.get("adult_only") and not adult_enabled:
            continue
        v, fit = choose_variant(m, tier, vram, ram_budget)
        if not v:
            continue
        e = {k: m.get(k) for k in ("id", "name", "kind", "source", "license", "downloads", "likes", "updated", "adult_only")}
        e["fit"] = fit
        e["size_gb"] = v["size_gb"]
        e["variant"] = v.get("tag") or v.get("file") or ""
        e["sha256"] = v.get("sha256") or ""
        e["uncensored"] = m["kind"] == "chat"
        if m["kind"] == "chat":
            pn = pull_name(m, v)
            e["pull"] = pn
            base = m["name"].lower()
            e["installed"] = _ollama_norm(pn) in installed or any(
                x == base or (x.startswith(base + ":") and (v.get("tag") in ("latest", None))) for x in installed)
            if m["id"].startswith("hf:"):
                repo = m["repo"].lower()
                e["installed"] = any(x.startswith(f"hf.co/{repo}") for x in installed)
        else:
            fn = (v.get("filename") or Path(v.get("file") or "").name).lower()
            e["filename"] = fn
            e["subdir"] = "diffusion_models" if fn.endswith(".gguf") else "checkpoints"
            e["url"] = v.get("url") or ""
            e["installed"] = fn in files or Path(v.get("file") or "x").name.lower() in files
        e["variants_count"] = len(m.get("variants") or [])
        out.append(e)
    order = {"fits": 0, "tight": 1, "wont_fit": 2}
    out.sort(key=lambda e: (e["installed"], order[e["fit"]], -(e.get("downloads") or 0)))
    return out, tier, excluded


# ---------------- approval + install ----------------
APPROVALS = {}   # token -> {"ids": [...], "variants": {...}, "dir": str, "expires": t, "adult": bool}


def make_approval(ids, models_by_id, install_dir, adult_enabled):
    token = uuid.uuid4().hex
    APPROVALS[token] = {"ids": list(ids), "dir": install_dir, "expires": time.time() + 900, "adult": bool(adult_enabled)}
    for k in [k for k, v in APPROVALS.items() if v["expires"] < time.time()]:
        APPROVALS.pop(k, None)
    return token


def take_approval(token, ids, install_dir):
    a = APPROVALS.pop(token or "", None)
    if not a or a["expires"] < time.time():
        return None, "Approval expired or missing. Review the selection and click Approve and Install again."
    if sorted(a["ids"]) != sorted(ids) or a["dir"] != install_dir:
        return None, "The selection or install folder changed after approval. Review and approve again."
    return a, ""


class FinderJobs:
    """Install jobs for approved Model Finder selections. Reuses Setup Center downloads (resume, sha256, disk checks)."""
    def __init__(self):
        self.jobs = {}
        self._cancels = {}

    def get(self, jid):
        return self.jobs.get(jid)

    def latest(self):
        return list(self.jobs.values())[-1] if self.jobs else None

    def cancel(self, jid):
        ev = self._cancels.get(jid)
        if ev:
            ev.set()
            return True
        return False

    def start(self, entries, install_dir, tier, ollama_url, civitai_token="", audit_fn=None, adult_enabled=False,
              setup_jobs=None, before_ollama=None):
        jid = uuid.uuid4().hex[:10]
        ev = asyncio.Event()
        self._cancels[jid] = ev
        job = {"id": jid, "status": "running", "install_dir": install_dir, "items": [e["id"] for e in entries],
               "current": "", "progress": {}, "done": [], "errors": [], "started": time.time(), "classifier_job": None}
        if len(self.jobs) >= 40:
            for old in [k for k, v in list(self.jobs.items()) if v.get("status") != "running"][:-30]:
                self.jobs.pop(old, None)
        self.jobs[jid] = job

        job["ollama"] = bool(before_ollama)
        ollama_ready = {"ok": False}

        async def pull(entry):
            from . import ollama_mgr as OM
            model = entry["pull"]
            if before_ollama and not ollama_ready["ok"]:
                job["ollama"] = False
                try:
                    await before_ollama()
                finally:
                    job["ollama"] = True
                ollama_ready["ok"] = True
            ok, msg = await OM.ensure_running(ollama_url, wait=15)
            if not ok:
                raise RuntimeError(f"Ollama is not running ({msg}). Install or start Ollama from Setup Center first.")
            total_est = int(float(entry["size_gb"]) * 1e9)
            async with httpx.AsyncClient(timeout=httpx.Timeout(None, connect=10)) as c:
                async with c.stream("POST", ollama_url.rstrip("/") + "/api/pull", json={"model": model, "stream": True}) as r:
                    if r.status_code >= 400:
                        raise RuntimeError((await r.aread()).decode()[:300])
                    layers = {}
                    async for line in r.aiter_lines():
                        if ev.is_set():
                            raise asyncio.CancelledError()
                        if not line.strip():
                            continue
                        e = json.loads(line)
                        if e.get("error"):
                            raise RuntimeError(e["error"])
                        if e.get("digest") and e.get("total"):
                            layers[e["digest"]] = (e.get("completed", 0), e["total"])
                            done = sum(a for a, _ in layers.values()); tot = sum(b for _, b in layers.values()) or total_est
                            job["progress"] = {"done_bytes": done, "total_bytes": tot, "pct": round(done / tot * 100, 1) if tot else 0}
                        if e.get("status") == "success":
                            return
            raise RuntimeError("Ollama pull ended without success")

        async def run():
            try:
                nsfw = [e for e in entries if e.get("adult_only")]
                if nsfw and setup_jobs is not None:
                    from . import safety_classifier as SF
                    if not adult_enabled:
                        raise RuntimeError("NSFW checkpoints need Adult Studio's 18+ opt-in.")
                    if not SF.status(install_dir)["ready"]:
                        ids = SC.with_safety_dependencies(["safety_classifier"], install_dir, adult_enabled=True)
                        sj = setup_jobs.start_install(ids, install_dir, tier, civitai_token=civitai_token, audit_fn=audit_fn)
                        job["classifier_job"] = sj["id"]
                        job["current"] = "Local safety check (required)"
                        while sj.get("status") == "running":
                            if ev.is_set():
                                setup_jobs.cancel(sj["id"]); raise asyncio.CancelledError()
                            job["progress"] = sj.get("progress") or {}
                            await asyncio.sleep(0.5)
                        if not SF.status(install_dir)["ready"]:
                            raise RuntimeError("The required local safety check could not be installed, so no NSFW checkpoint was downloaded.")
                        if audit_fn:
                            audit_fn("finder_install", {"id": "safety_classifier", "required_for": [e["id"] for e in nsfw]}, "ok")
                for e in entries:
                    if ev.is_set():
                        job["status"] = "cancelled"; break
                    if e.get("adult_only") and not adult_enabled:
                        job["errors"].append({"id": e["id"], "error": "Adult Studio 18+ opt-in is off."}); continue
                    job["current"] = e["name"]
                    job["progress"] = {"pct": 0}
                    try:
                        if e["kind"] == "chat":
                            SC.check_disk_space(install_dir, int(float(e["size_gb"]) * 1e9))
                            await pull(e)
                            if audit_fn:
                                audit_fn("finder_install", {"id": e["id"], "pull": e.get("pull"), "size_gb": e["size_gb"]}, "ok")
                        else:
                            sub = e.get("subdir") or "checkpoints"
                            dest = SC.comfy_root(install_dir) / "models" / sub / e["filename"]
                            if not SC._safe_under(SC.comfy_root(install_dir), dest):
                                raise RuntimeError("Refused: unsafe destination path.")
                            await SC.download_file(e["url"], dest, expected_sha256=e.get("sha256") or "",
                                                   expected_bytes=int(float(e["size_gb"]) * 1e9), civitai_token=civitai_token,
                                                   progress=lambda pr: job.update(progress=pr), cancel_event=ev)
                            if audit_fn:
                                audit_fn("finder_install", {"id": e["id"], "path": str(dest), "sha256_checked": bool(e.get("sha256"))}, "ok")
                        job["done"].append(e["id"])
                    except asyncio.CancelledError:
                        job["status"] = "cancelled"
                        if audit_fn:
                            audit_fn("finder_install", {"id": e["id"]}, "cancelled")
                        break
                    except Exception as ex:
                        job["errors"].append({"id": e["id"], "error": str(ex)[:300]})
                        if audit_fn:
                            audit_fn("finder_install", {"id": e["id"], "error": str(ex)[:200]}, "error")
                if job["status"] == "running":
                    job["status"] = "error" if job["errors"] and not job["done"] else "done"
            except asyncio.CancelledError:
                job["status"] = "cancelled"
            except Exception as ex:
                job["status"] = "error"
                job["errors"].append({"id": "safety_classifier", "error": str(ex)[:300]})
                if audit_fn:
                    audit_fn("finder_install", {"error": str(ex)[:200]}, "error")
            finally:
                job["current"] = ""
                self._cancels.pop(jid, None)

        asyncio.create_task(run())
        return job


async def uninstall(entry, install_dir, ollama_url, audit_fn=None):
    try:
        if entry["kind"] == "chat":
            from . import ollama_mgr as OM
            names = await OM.list_models(ollama_url)
            target = None
            want = _ollama_norm(entry.get("pull"))
            for n in names:
                nm = _ollama_norm(n["name"])
                if nm == want or (entry["id"].startswith("hf:") and nm.startswith("hf.co/" + entry["id"][3:].lower())):
                    target = n["name"]; break
            if not target:
                return {"ok": True, "removed": False, "detail": "Not installed."}
            await OM.delete_model(ollama_url, target)
            res = {"ok": True, "removed": True, "name": target}
        else:
            root = SC.comfy_root(install_dir)
            removed = False
            subs = ("checkpoints", "diffusion_models", "unet")
            for base in [root / pre / "models" / sub for sub in subs for pre in ("", "ComfyUI")]:
                p = base / entry["filename"]
                if p.is_file() and SC._safe_under(root, p):
                    p.unlink(); removed = True
                part = Path(str(p) + ".part")
                if part.exists():
                    part.unlink()
            res = {"ok": True, "removed": removed}
        if audit_fn:
            audit_fn("finder_uninstall", {"id": entry["id"]}, "ok")
        return res
    except Exception as e:
        if audit_fn:
            audit_fn("finder_uninstall", {"id": entry["id"], "error": str(e)[:200]}, "error")
        return {"ok": False, "error": f"{type(e).__name__}: {e}"}
