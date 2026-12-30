"""Jiv 1.11.0: command generator. Turns a natural-language request into exact shell / PowerShell commands for this OS,
each with a plain explanation. Commands are only ever RUN through the normal permission card, and destructive ones
are never auto-approved. Works without a model (rules); a model may add suggestions, which are checked the same way."""
import re, sys
from .intent import OS_NAME, is_destructive, _canon_app, app_target, _expand

def _c(windows, macos, linux):
    return {"windows": windows, "macos": macos, "linux": linux}[OS_NAME]

SHELL_NAME = {"windows": "PowerShell", "macos": "zsh", "linux": "bash"}[OS_NAME]

RULES = [
    (r"\b(?:ip|network)\b.*\b(?:address|config|details|dikhao|batao)?|\bmera ip\b",
     lambda m: [(_c("Get-NetIPConfiguration", "ifconfig", "ip addr"), "Shows the network adapters and IP addresses.")]),
    (r"\b(?:disk|storage|drive)\b.*\b(?:space|free|usage|kitni|kitna)|\bfree space\b|\bjagah\b",
     lambda m: [(_c("Get-PSDrive -PSProvider FileSystem", "df -h", "df -h"), "Shows free and used space on each drive.")]),
    (r"\b(?:running\s+)?process(?:es)?\b|\bchal\s*rahe\s+program",
     lambda m: [(_c("Get-Process | Sort-Object WS -Descending | Select-Object -First 25 Name,Id,WS", "ps -Ao pid,pcpu,pmem,comm -r | head -25",
                    "ps -eo pid,pcpu,pmem,comm --sort=-pmem | head -25"), "Lists the processes using the most memory.")]),
    (r"\b(?:temp|temporary)\b.*\b(?:files?|folder)\b|\btemp\b",
     lambda m: [(_c("Get-ChildItem $env:TEMP | Sort-Object Length -Descending | Select-Object -First 30 Name,Length", "ls -lhS \"$TMPDIR\" | head -30",
                    "du -sh /tmp/* 2>/dev/null | sort -rh | head -30"), "Lists temporary files, largest first. Nothing is deleted.")]),
    (r"\b(?:system|os|computer|pc|laptop)\b.*\b(?:info|version|details|specs?)\b|\bspecs\b",
     lambda m: [(_c("Get-ComputerInfo | Select-Object CsName,OsName,OsVersion,CsProcessors,CsTotalPhysicalMemory", "sw_vers; sysctl -n machdep.cpu.brand_string; sysctl -n hw.memsize",
                    "uname -a; lscpu | head -20; free -h"), "Shows the OS version, CPU and memory.")]),
    (r"\b(?:battery)\b",
     lambda m: [(_c("Get-CimInstance Win32_Battery | Select-Object EstimatedChargeRemaining,BatteryStatus", "pmset -g batt",
                    "upower -i $(upower -e | grep BAT | head -1)"), "Shows the battery charge.")]),
    (r"\b(?:wifi|wi-fi|wireless)\b",
     lambda m: [(_c("netsh wlan show interfaces", "networksetup -getairportnetwork en0", "nmcli dev wifi list"), "Shows the Wi-Fi connection or nearby networks.")]),
    (r"\bports?\b",
     lambda m: [(_c("Get-NetTCPConnection -State Listen | Select-Object LocalAddress,LocalPort,OwningProcess", "lsof -nP -iTCP -sTCP:LISTEN",
                    "ss -ltnp"), "Lists the ports programs are listening on.")]),
    (r"\b(?:largest|biggest|bade|badi)\b.*\b(?:files?|folders?)\b",
     lambda m: [(_c("Get-ChildItem -Recurse -File -ErrorAction SilentlyContinue | Sort-Object Length -Descending | Select-Object -First 20 FullName,Length",
                    "find . -type f -exec ls -l {} + 2>/dev/null | sort -k5 -nr | head -20", "find . -type f -printf '%s %p\\n' 2>/dev/null | sort -nr | head -20"),
                 "Lists the largest files under the current folder.")]),
    (r"\b(?:uptime|kitni der se chal)\b",
     lambda m: [(_c("(Get-Date) - (Get-CimInstance Win32_OperatingSystem).LastBootUpTime", "uptime", "uptime"), "Shows how long the computer has been running.")]),
    (r"\b(?:python|node|git|java)\b.*\bversion\b|\bversion\b.*\b(?:python|node|git|java)\b",
     lambda m: [(f"{re.search(r'python|node|git|java', m.group(0)).group(0)} --version", "Prints the installed version.")]),
    (r"\b(?:environment variables?|env vars?)\b",
     lambda m: [(_c("Get-ChildItem Env:", "printenv", "printenv"), "Lists environment variables.")]),
    (r"\b(?:list|show|dikhao)\b.*\b(?:files|folder|directory)\b",
     lambda m: [(_c("Get-ChildItem", "ls -la", "ls -la"), "Lists the files in the current folder.")]),
]

OPEN_RE = re.compile(r"\b(?:open|kholo|launch|start)\b\s+(.+)$|^(.+?)\s+(?:kholo|khol do)$", re.I)

def generate(request, os_name=None):
    """Return {"os", "shell", "commands": [{"command", "explain", "destructive"}], "note"}."""
    q = " ".join((request or "").lower().split())
    cmds = []
    m = OPEN_RE.search(q)
    if m:
        name = (m.group(1) or m.group(2) or "").strip(" .!?")
        app = _canon_app(name)
        if app:
            t = app_target(app)
            cmd = {"windows": f"Start-Process '{t}'", "macos": f"open -a '{t}'", "linux": f"{t} >/dev/null 2>&1 &"}[OS_NAME]
            cmds.append((cmd, f"Opens {app}."))
    if not cmds:
        for pat, fn in RULES:
            if re.search(pat, q):
                cmds = fn(re.search(pat, q)); break
    out = [{"command": c, "explain": e, "destructive": is_destructive(c)} for c, e in cmds]
    note = "" if out else "I don't have a ready command for that. Try naming the task, for example \"show free disk space\" or \"list running processes\"."
    if any(c["destructive"] for c in out):
        note = "This includes a destructive command. It will only run if you approve it on the permission card."
    return {"os": OS_NAME, "shell": SHELL_NAME, "request": request, "commands": out, "note": note}

FROM_MODEL_SYSTEM = ("You translate a request into commands for {shell} on {os}. Reply with JSON only: "
                     "{{\"commands\": [{{\"command\": \"...\", \"explain\": \"one short sentence\"}}]}}. "
                     "Prefer read-only commands. Never add commands the user did not ask for.")

def check_model_commands(items):
    out = []
    for it in items or []:
        c = str((it or {}).get("command") or "").strip()
        if not c or len(c) > 500: continue
        out.append({"command": c, "explain": str(it.get("explain") or "")[:200], "destructive": is_destructive(c)})
    return out[:5]
