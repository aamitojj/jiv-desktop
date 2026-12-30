"""Jiv 1.11.0: fast path for trivial asks (greetings, thanks, arithmetic, date/time) answered without a model call,
plus helpers for keeping Ollama models warm and picking a smaller context where it is safe."""
import ast, datetime, operator, re

GREET_RE = re.compile(r"^\s*(?:hi+|hello+|hey+|heya|yo|namaste|namaskar|salaam|hola|good\s+(?:morning|afternoon|evening|night)|"
                      r"(?:hi|hello|hey)\s+(?:jiv|there|buddy|bro)|kaise\s+ho|kya\s+haal(?:\s+hai)?|kese\s+ho)\s*[!.?]*\s*$", re.I)
THANKS_RE = re.compile(r"^\s*(?:thanks?(?:\s+(?:you|a lot|so much))?|thx|ty|shukriya|dhanyavaad|dhanyawad|thanku)\s*[!.]*\s*$", re.I)
BYE_RE = re.compile(r"^\s*(?:bye+|goodbye|see\s+you|alvida|phir\s+milenge)\s*[!.]*\s*$", re.I)
TIME_RE = re.compile(r"^\s*(?:(?:what(?:'s| is)?\s+(?:the\s+)?)?(?:current\s+)?time(?:\s+is\s+it)?(?:\s+now)?|time\s+now|abhi\s+(?:kya\s+)?(?:time|samay|kitne\s+baje)(?:\s+(?:hai|hua|hain))?|"
                     r"(?:kitne|kya)\s+baje\s+(?:hai|hain|hue))\s*[?.!]*\s*$", re.I)
DATE_RE = re.compile(r"^\s*(?:(?:what(?:'s| is)?\s+)?(?:today'?s\s+date|the\s+date(?:\s+today)?|date\s+today)|aaj\s+(?:ki\s+)?(?:kya\s+)?(?:tarikh|tareekh|date)(?:\s+(?:kya\s+)?hai)?|"
                     r"(?:what\s+)?day\s+is\s+(?:it\s+)?today|aaj\s+(?:kaun\s*sa|konsa)\s+din\s+hai)\s*[?.!]*\s*$", re.I)

_OPS = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv,
        ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod, ast.Pow: operator.pow, ast.USub: operator.neg, ast.UAdd: operator.pos}
_WORDS = [(r"\bplus\b|\bjod\b|\bjodo\b", "+"), (r"\bminus\b|\bghata\b", "-"), (r"\bmultiplied\s+by\b|\btimes\b|\binto\b|\bgun[ae]\b", "*"),
          (r"\bdivided\s+by\b|\bbh(?:a|aa)g\b", "/"), (r"\bx\b", "*")]

def _eval(node):
    if isinstance(node, ast.Expression): return _eval(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)) and not isinstance(node.value, bool): return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _OPS:
        a, b = _eval(node.left), _eval(node.right)
        if isinstance(node.op, ast.Pow) and (abs(b) > 12 or abs(a) > 1e6): raise ValueError("too big")
        if isinstance(node.op, (ast.Div, ast.FloorDiv, ast.Mod)) and b == 0: raise ValueError("division by zero")
        return _OPS[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp) and type(node.op) in _OPS: return _OPS[type(node.op)](_eval(node.operand))
    raise ValueError("unsupported")

def _fmt(x):
    if isinstance(x, float):
        if x.is_integer(): return str(int(x))
        return f"{x:.6g}"
    return str(x)

def math_answer(q):
    """Return (expression, result) for a plain arithmetic question, else None. Never uses eval()."""
    s = (q or "").strip().lower().rstrip("?.!= ")
    s = re.sub(r"^(?:what(?:'s| is)|calculate|compute|solve|how much is|kitna hota hai|batao)\s+", "", s).strip()
    s = re.sub(r"\s+(?:kitna hota hai|kya hota hai|equals|is)$", "", s).strip()
    m = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(?:%|percent)\s+(?:of|ka|ki)\s+(\d+(?:\.\d+)?)", s)
    if m:
        a, b = float(m.group(1)), float(m.group(2)); return f"{m.group(1)}% of {m.group(2)}", _fmt(a * b / 100)
    m = re.fullmatch(r"(?:square root of|sqrt(?: of)?)\s+(\d+(?:\.\d+)?)", s)
    if m:
        return f"square root of {m.group(1)}", _fmt(float(m.group(1)) ** 0.5)
    for pat, rep in _WORDS: s = re.sub(pat, rep, s)
    s = s.replace("^", "**").replace("×", "*").replace("÷", "/").replace(",", "")
    if not re.fullmatch(r"[\d\s+\-*/().%*]+", s) or not re.search(r"\d\s*(?:[-+*/%]|//|\*\*)\s*[\d(]", s): return None
    if len(s) > 80: return None
    expr = s.replace("%", "/100") if re.search(r"\d\s*%(?!\s*(?:of|ka))", s) else s
    try:
        val = _eval(ast.parse(expr, mode="eval"))
    except Exception:
        return None
    return s, _fmt(val)

def answer(query, now=None, name=""):
    """A local answer for a trivial ask, or None. `kind` is returned as the second item."""
    q = (query or "").strip()
    if not q or len(q) > 80: return None
    now = now or datetime.datetime.now()
    if GREET_RE.search(q):
        h = now.hour
        part = "morning" if h < 12 else "afternoon" if h < 17 else "evening"
        who = f", {name}" if name else ""
        return (f"Good {part}{who}! I'm Jiv. What would you like to do?", "greeting")
    if THANKS_RE.search(q): return ("You're welcome! Anything else I can help with?", "thanks")
    if BYE_RE.search(q): return ("Goodbye! Come back any time.", "bye")
    if TIME_RE.search(q): return (f"It's {now.strftime('%I:%M %p').lstrip('0')} (local time on this computer).", "time")
    if DATE_RE.search(q): return (f"Today is {now.strftime('%A, %d %B %Y')}.", "date")
    m = math_answer(q)
    if m: return (f"{m[0]} = **{m[1]}**", "math")
    return None

def is_ollama(base_url):
    u = (base_url or "").lower()
    return "11434" in u or "ollama" in u

def ollama_root(base_url):
    return re.sub(r"/v1/?$", "", (base_url or "").rstrip("/"))

def model_params_b(model):
    m = (model or "").lower()
    nums = re.findall(r"(\d+(?:\.\d+)?)b\b", m)
    return float(nums[-1]) if nums else None

def safe_num_ctx(model, prompt_chars, configured=0):
    """Smaller context for short prompts on small local models, only when the prompt clearly fits. 0 = leave the server default."""
    if configured: return int(configured)
    p = model_params_b(model)
    if p is None or p > 8: return 0
    need = prompt_chars / 3.0 + 1024          # ~3 chars per token, plus room for the answer
    for n in (2048, 4096, 8192):
        if need <= n: return n if n < 8192 else 0
    return 0

async def preload(base_url, model, keep_alive="30m"):
    """Load an Ollama model into memory without generating text. Returns a short status string."""
    import httpx
    if not model or not base_url: return "skipped"
    try:
        async with httpx.AsyncClient(timeout=120) as c:
            r = await c.post(ollama_root(base_url) + "/api/generate", json={"model": model, "keep_alive": keep_alive or "30m"})
            return "loaded" if r.status_code < 400 else f"HTTP {r.status_code}"
    except Exception as e:
        return f"unavailable ({type(e).__name__})"
