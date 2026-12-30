"""Jiv 1.11.0: command understanding for short, rough, misspelled or Hinglish requests.

detect(text, aliases) -> dict:
  kind: "command" (one clear action), "plan" (several steps), "ambiguous" (ask one short question), "none"
  steps: [{tool, args, label}]   options: [{label, tool, args}] for ambiguous requests
Everything returned here is only a proposal: steps still go through Jiv's normal permission cards."""
import difflib, os, platform, re, sys

IS_WIN, IS_MAC = sys.platform == "win32", sys.platform == "darwin"
OS_NAME = "windows" if IS_WIN else "macos" if IS_MAC else "linux"

APPS = {  # canonical -> aliases (incl. misspellings)
    "chrome": ["chrome", "google chrome", "chrom", "crome", "krome", "browser", "brower"],
    "firefox": ["firefox", "fire fox", "mozila"],
    "edge": ["edge", "microsoft edge", "msedge"],
    "notepad": ["notepad", "note pad", "notpad"],
    "calculator": ["calculator", "calc", "calculater", "kalkulator", "hisab"],
    "explorer": ["file explorer", "explorer", "files", "my computer", "this pc", "file manager", "finder"],
    "vscode": ["vscode", "vs code", "visual studio code", "code editor"],
    "terminal": ["terminal", "cmd", "command prompt", "powershell", "konsole"],
    "settings": ["settings", "setting", "system settings", "control panel"],
    "task manager": ["task manager", "taskmanager", "task mgr"],
    "paint": ["paint", "mspaint"],
    "word": ["word", "ms word", "microsoft word"],
    "excel": ["excel", "ms excel", "microsoft excel"],
    "vlc": ["vlc", "vlc player", "media player"],
    "spotify": ["spotify", "spotfy"],
}
OPEN_VERBS = r"(?:open|launch|start|run|kholo|khol\s*do|khol\s*de|khol|kholiye|kholna|chalu\s*karo|chalao|chala\s*do|shuru\s*karo|opn)"
FILLER = r"(?:\s+(?:please|pls|plz|zara|jara|na|yaar|bhai|karo|kar\s*do|do|dena|ji|now|abhi))*"

def _norm(s):
    s = (s or "").strip().lower()
    s = s.replace("’", "'")
    s = re.sub(r"[!?]+$", "", s).strip()
    return re.sub(r"\s+", " ", s)

def _canon_app(name):
    n = _norm(name)
    n = re.sub(r"^(?:the|my|mera|meri)\s+", "", n)
    n = re.sub(r"\s+(?:app|application)$", "", n)
    best, score = None, 0.0
    for canon, al in APPS.items():
        for a in al:
            if n == a: return canon
            r = difflib.SequenceMatcher(None, n, a).ratio()
            if r > score: best, score = canon, r
    return best if score >= 0.8 and len(n) >= 3 else None

def app_target(canon):
    """Name to pass to open_app on this OS."""
    table = {
        "windows": {"chrome": "chrome", "firefox": "firefox", "edge": "msedge", "notepad": "notepad", "calculator": "calc", "explorer": "explorer",
                    "vscode": "code", "terminal": "cmd", "settings": "ms-settings:", "task manager": "taskmgr", "paint": "mspaint", "word": "winword",
                    "excel": "excel", "vlc": "vlc", "spotify": "spotify"},
        "macos": {"chrome": "Google Chrome", "firefox": "Firefox", "edge": "Microsoft Edge", "notepad": "TextEdit", "calculator": "Calculator",
                  "explorer": "Finder", "vscode": "Visual Studio Code", "terminal": "Terminal", "settings": "System Settings",
                  "task manager": "Activity Monitor", "word": "Microsoft Word", "excel": "Microsoft Excel", "vlc": "VLC", "spotify": "Spotify"},
        "linux": {"chrome": "google-chrome", "firefox": "firefox", "notepad": "gedit", "calculator": "gnome-calculator", "explorer": "nautilus",
                  "vscode": "code", "terminal": "gnome-terminal", "settings": "gnome-control-center", "task manager": "gnome-system-monitor",
                  "vlc": "vlc", "spotify": "spotify"},
    }
    return table[OS_NAME].get(canon, canon)

def _expand(path):
    p = (path or "").strip().strip('"\'')
    p = re.sub(r"^(?:the|my|mera|meri)\s+", "", p)
    names = {"downloads": "~/Downloads", "download": "~/Downloads", "desktop": "~/Desktop", "documents": "~/Documents", "document": "~/Documents",
             "pictures": "~/Pictures", "home": "~", "temp": None, "c drive": "C:\\", "c": "C:\\", "d drive": "D:\\"}
    low = p.lower()
    if low in names and names[low]: return names[low]
    m = re.fullmatch(r"([a-z])\s*(?:drive|:)", low)
    if m: return m.group(1).upper() + ":\\"
    return os.path.expanduser(p) if p.startswith("~") else p

TEMP_DIR = {"windows": "%TEMP%", "macos": "$TMPDIR", "linux": "/tmp"}[OS_NAME]

# ---------------- destructive detection ----------------
DESTRUCTIVE_RE = re.compile(
    r"(?:\brm\s+(?:-[a-z]*[rf][a-z]*\s+)+|\brm\s+-[a-z]*r|\bdel\s+/|\brmdir\s+/s|\brd\s+/s|\bremove-item\b.*-recurse|\bformat(?:-volume)?\s+[a-z]:|\bformat\s+/|\bdiskpart\b|"
    r"\bmkfs\b|\bdd\s+if=|\bshutdown\b|\brestart-computer\b|\bstop-computer\b|\breg\s+delete\b|\bbcdedit\b|\bcipher\s+/w|\bvssadmin\s+delete|"
    r"\b(?:drop|truncate)\s+(?:table|database)\b|>\s*/dev/sd|\bchmod\s+-r\s+777\s+/|\bgit\s+(?:reset\s+--hard|clean\s+-[a-z]*f)|\bkill\s+-9\s+-1\b|"
    r"\bstop-process\b|\btaskkill\b|\bkillall\b|\bpkill\b|\bclear-recyclebin\b|\bempty.*recycle)", re.I)

def is_destructive(command):
    return bool(DESTRUCTIVE_RE.search(command or ""))

# ---------------- single-step patterns ----------------
def _step(tool, args, label):
    return {"tool": tool, "args": args, "label": label}

def _single(q):
    # open app / url / folder
    m = re.fullmatch(OPEN_VERBS + r"\s+(.+?)" + FILLER, q) or re.fullmatch(r"(.+?)\s+" + OPEN_VERBS + FILLER, q)
    if m:
        tgt = m.group(1).strip()
        if re.match(r"^(?:https?://|www\.)", tgt) or re.fullmatch(r"[\w-]+\.(?:com|in|org|net|io|co)(?:/\S*)?", tgt):
            url = tgt if tgt.startswith("http") else "https://" + tgt
            return _step("open_app", {"target": url}, f"Open {url}")
        if re.search(r"[\\/]|^[a-z]\s*(?:drive|:)$|^(?:downloads?|desktop|documents?|pictures|home)(?:\s+folder)?$", tgt):
            p = _expand(re.sub(r"\s+folder$", "", tgt))
            return _step("open_app", {"target": p}, f"Open the folder {p}")
        app = _canon_app(tgt)
        if app: return _step("open_app", {"target": app_target(app)}, f"Open {app}")
        if len(tgt.split()) <= 3 and not re.search(r"\b(?:file|folder)\b", tgt) and re.fullmatch(r"[a-z0-9 .+-]+", tgt) and not _looks_like_question(q):
            return _step("open_app", {"target": tgt}, f"Open {tgt}")
        return None
    # list folder
    m = re.fullmatch(r"(?:list|show|dikhao|dikha\s*do|batao)\s+(?:me\s+)?(?:the\s+)?(?:files|contents|folders)?\s*(?:in|of|inside|mein|me|ka|ke)?\s*(.+?)(?:\s+(?:folder|ke\s+files|mein\s+kya\s+hai|me\s+kya\s+hai))?" + FILLER, q)
    if m and re.search(r"\b(?:files|contents|folder|directory|list)\b", q) and \
            re.search(r"[\\/~.]|\b(?:downloads?|desktop|documents?|pictures|home|folder|directory|drive|[a-z]\s*:)\b", m.group(1).lower() + " " + q.replace(m.group(1).lower(), "", 1)):
        p = _expand(m.group(1))
        if p: return _step("list_dir", {"path": p}, f"List {p}")
    m = re.fullmatch(r"(.+?)\s+(?:mein|me)\s+(?:kya\s+hai|files\s+dikhao|kya\s+kya\s+hai)" + FILLER, q)
    if m:
        p = _expand(m.group(1)); return _step("list_dir", {"path": p}, f"List {p}")
    # read file
    m = re.fullmatch(r"(?:read|show|padho|padh\s*do|dikhao)\s+(?:me\s+)?(?:the\s+)?(?:file\s+)?(.+?\.[a-z0-9]{1,5})" + FILLER, q)
    if m: return _step("read_file", {"path": m.group(1).strip()}, f"Read {m.group(1).strip()}")
    # system info
    if re.fullmatch(r"(?:(?:show|dikhao)\s+)?(?:system\s*info(?:rmation)?|sysinfo|pc\s*info|computer\s*info|(?:mera|my)\s+(?:pc|computer|laptop|system)\s+(?:ki\s+)?(?:info|details|jankari)(?:\s+(?:do|batao|dikhao))?|system\s+ki\s+jankari(?:\s+do)?)", q):
        return _step("system_info", {}, "Show system information")
    # disk space
    if re.search(r"\b(?:disk|storage|space|jagah)\b", q) and re.search(r"\b(?:free|kitni|kitna|left|bachi|bacha|check|dikhao|batao|how much)\b", q):
        cmd = {"windows": "Get-PSDrive -PSProvider FileSystem | Select-Object Name,@{n='FreeGB';e={[math]::Round($_.Free/1GB,1)}},@{n='UsedGB';e={[math]::Round($_.Used/1GB,1)}}",
               "macos": "df -h", "linux": "df -h"}[OS_NAME]
        return _step("run_shell", {"command": cmd}, "Show free disk space")
    # processes
    if re.search(r"\b(?:running\s+)?(?:process(?:es)?|programs?)\b", q) and re.search(r"\b(?:list|show|which|dikhao|batao|chal\s*rahe|running)\b", q) and not re.search(r"\b(?:kill|band|stop|close)\b", q):
        cmd = {"windows": "Get-Process | Sort-Object WS -Descending | Select-Object -First 25 Name,Id,@{n='MemMB';e={[math]::Round($_.WS/1MB)}}",
               "macos": "ps -Ao pid,pcpu,pmem,comm -r | head -25", "linux": "ps -eo pid,pcpu,pmem,comm --sort=-pmem | head -25"}[OS_NAME]
        return _step("run_shell", {"command": cmd}, "List running processes")
    # kill a process by name (harmless admin of own machine; still asks permission)
    m = re.fullmatch(r"(?:kill|stop|end|close|force\s*close|band\s*karo|band\s*kar\s*do)\s+(?:the\s+)?(?:process\s+|app\s+)?(.+?)(?:\s+process)?" + FILLER, q) \
        or re.fullmatch(r"(.+?)\s+(?:ko\s+)?(?:band\s*karo|band\s*kar\s*do|kill\s*karo)", q)
    if m and not re.search(r"\b(?:all|everything|sab|saare)\b", q):
        name = m.group(1).strip()
        app = _canon_app(name)
        if app or re.fullmatch(r"[\w.-]{2,40}", name):
            proc = {"chrome": "chrome", "firefox": "firefox", "edge": "msedge", "notepad": "notepad", "vlc": "vlc", "spotify": "spotify", "vscode": "code"}.get(app or "", name)
            cmd = {"windows": f"Stop-Process -Name '{proc}' -ErrorAction SilentlyContinue", "macos": f"pkill -x '{proc}'", "linux": f"pkill -x '{proc}'"}[OS_NAME]
            if OS_NAME == "windows" and proc == "chrome": cmd = "Stop-Process -Name 'chrome' -ErrorAction SilentlyContinue"
            return _step("run_shell", {"command": cmd}, f"Close {app or name}")
    # clipboard
    if re.fullmatch(r"(?:read|show|what(?:'s| is) (?:in|on)) (?:the |my )?clipboard" + FILLER + r"|clipboard\s+(?:dikhao|padho|mein\s+kya\s+hai)", q):
        return _step("read_clipboard", {}, "Read the clipboard")
    # web search
    m = re.fullmatch(r"(?:search|google|find online|web search|dhundo|khojo|search\s*karo)\s+(?:for\s+|the web for\s+)?(.+?)(?:\s+(?:online|on (?:the )?(?:web|google|internet)))?" + FILLER, q) \
        or re.fullmatch(r"(.+?)\s+(?:online\s+)?(?:search\s*karo|dhundo|khojo|google\s*karo)", q)
    if m and not re.search(r"\b(?:file|folder|files)\b", q):
        return _step("web_search", {"query": m.group(1).strip()}, f"Search the web for “{m.group(1).strip()}”")
    # clean temp files: list first, never delete blindly
    if re.search(r"\b(?:temp|temporary|cache|junk)\b", q) and re.search(r"\b(?:clean|clear|delete|remove|saaf|saf|hatao|hata\s*do|empty)\b", q):
        lst = {"windows": "Get-ChildItem $env:TEMP | Sort-Object Length -Descending | Select-Object -First 30 Name,@{n='MB';e={[math]::Round($_.Length/1MB,2)}}",
               "macos": "ls -lhS \"$TMPDIR\" | head -30", "linux": "du -sh /tmp/* 2>/dev/null | sort -rh | head -30"}[OS_NAME]
        return _step("run_shell", {"command": lst}, f"List temporary files in {TEMP_DIR} (nothing is deleted)")
    # reminder: Jiv has no scheduler; save a memory note
    m = re.fullmatch(r"(?:remind me|yaad\s*dila(?:na|o| do| dena)?|reminder)\s*(?:to\s+|ki\s+|ke\s+liye\s+)?(.*?)\s*(?:at\s+|on\s+)?$", q)
    if re.search(r"\b(?:remind|yaad\s*dila)", q):
        return _step("remember", {"note": "Reminder: " + q, "kind": "fact"}, "Save this reminder as a memory note")
    # memory
    m = re.fullmatch(r"(?:remember|yaad\s*rakhna|yaad\s*rakho|note)\s+(?:that\s+|ki\s+)?(.+)", q)
    if m and not re.search(r"\byaad\s*dila", q):
        return _step("remember", {"note": m.group(1).strip(), "kind": "fact"}, "Remember: " + m.group(1).strip())
    return None

def _looks_like_question(q):
    return bool(re.match(r"^(?:what|why|how|who|when|where|which|kya|kaise|kyun|kyu|kab|kahan)\b", q))

# ---------------- ambiguity ----------------
def _ambiguous(q):
    m = re.fullmatch(r"(?:clean|clear|saaf\s*karo|saaf\s*kar\s*do|saf\s*karo|saaf)\s+(?:up\s+)?(?:the\s+|my\s+|mera\s+)?(.+?)" + FILLER, q) \
        or re.fullmatch(r"(.+?)\s+(?:ko\s+)?(?:saaf\s*karo|saaf\s*kar\s*do|clean\s*karo)", q)
    if m and not re.search(r"\b(?:temp|temporary|cache|junk)\b", q):
        place = m.group(1).strip()
        p = _expand(place)
        opts = [_step("list_dir", {"path": p}, f"Only show what is in {place} (nothing is changed)")]
        if re.search(r"drive|disk|pc|computer|laptop|system", place):
            lst = {"windows": "Get-ChildItem $env:TEMP | Measure-Object Length -Sum | Select-Object Count,@{n='MB';e={[math]::Round($_.Sum/1MB,1)}}",
                   "macos": "du -sh \"$TMPDIR\"", "linux": "du -sh /tmp"}[OS_NAME]
            opts.append(_step("run_shell", {"command": lst}, f"Check how much space temporary files use in {TEMP_DIR}"))
            big = {"windows": "Get-ChildItem C:\\ -Directory -ErrorAction SilentlyContinue | ForEach-Object { $s=(Get-ChildItem $_.FullName -Recurse -File -ErrorAction SilentlyContinue | Measure-Object Length -Sum).Sum; [pscustomobject]@{Folder=$_.Name; GB=[math]::Round($s/1GB,2)} } | Sort-Object GB -Descending | Select-Object -First 10",
                   "macos": "du -hd 1 ~ 2>/dev/null | sort -rh | head -10", "linux": "du -hd 1 ~ 2>/dev/null | sort -rh | head -10"}[OS_NAME]
            if place.startswith("d"): big = big.replace("C:\\", "D:\\")
            opts.append(_step("run_shell", {"command": big}, f"Find the largest folders on {place} (read only)"))
        else:
            opts.append(_step("run_shell", {"command": ({"windows": f"Get-ChildItem -LiteralPath '{p}' | Sort-Object Length -Descending | Select-Object -First 20 Name,Length,LastWriteTime",
                                                          "macos": f"ls -lhS '{p}' | head -20", "linux": f"ls -lhS '{p}' | head -20"}[OS_NAME])},
                              f"Show the largest files in {place} (read only)"))
        return {"question": f"What should I do with {place}? I won't delete anything without asking you.", "options": opts}
    if re.fullmatch(r"(?:clean|saaf\s*karo|fix|theek\s*karo|speed\s*up|tez\s*karo)(?:\s+(?:it|this|karo|kar\s*do))?", q):
        return {"question": "What should I clean or speed up?", "options": [
            _step("system_info", {}, "Show system information"),
            _step("run_shell", {"command": {"windows": "Get-Process | Sort-Object WS -Descending | Select-Object -First 15 Name,@{n='MemMB';e={[math]::Round($_.WS/1MB)}}",
                                            "macos": "ps -Ao pid,pmem,comm -m | head -15", "linux": "ps -eo pid,pmem,comm --sort=-pmem | head -15"}[OS_NAME]}, "Show which programs use the most memory")]}
    return None

# ---------------- multi-step ----------------
SPLIT_RE = re.compile(r"\s*(?:,\s*)?\b(?:and then|then|after that|phir|fir|uske baad|aur phir|and|aur)\b\s*|;\s*", re.I)

def _alias_lookup(q, aliases):
    for phrase, target in (aliases or {}).items():
        if _norm(phrase) == q: return target
    return None

def detect(text, aliases=None, _depth=0):
    q = _norm(text)
    if not q or len(q) > 300: return {"kind": "none"}
    tgt = _alias_lookup(q, aliases)
    if tgt and _depth == 0:
        r = detect(tgt, None, 1)
        if r["kind"] != "none": r["alias"] = tgt; return r
        return {"kind": "command", "steps": [], "rewrite": tgt, "alias": tgt}
    parts = [p.strip(" ,.") for p in SPLIT_RE.split(q) if p and p.strip(" ,.")]
    if len(parts) >= 2 and _depth == 0:
        steps = []
        for p in parts:
            s = _single(p)
            if not s: steps = []; break
            steps.append(s)
        if len(steps) >= 2:
            return {"kind": "plan", "steps": steps}
    amb = _ambiguous(q)
    if amb: return {"kind": "ambiguous", **amb}
    s = _single(q)
    if s: return {"kind": "command", "steps": [s]}
    return {"kind": "none"}

CORRECTION_RE = re.compile(r"^\s*(?:no[,!]?\s+)?(?:when i say|jab (?:main|mai) (?:bolu|kahun|kahu)|by)\s+[\"']?(.+?)[\"']?\s*[,:]?\s+(?:i mean|matlab|means?)\s+[\"']?(.+?)[\"']?\s*[.!]*\s*$", re.I)

def parse_correction(text):
    """'when I say X I mean Y' / 'jab main bolu X matlab Y' -> (X, Y) or None."""
    m = CORRECTION_RE.match(text or "")
    if m: return m.group(1).strip(), m.group(2).strip()
    m = re.match(r"^\s*[\"']?(.+?)[\"']?\s+(?:ka matlab|matlab)\s+[\"']?(.+?)[\"']?\s+(?:hai|hota hai)\s*[.!]*\s*$", text or "", re.I)
    if m and len(m.group(1).split()) <= 6: return m.group(1).strip(), m.group(2).strip()
    return None
