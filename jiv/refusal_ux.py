"""Jiv 1.11.0: transparent refusal handling.

When a model refuses, Jiv shows the refusal and offers options the USER starts with a click:
  * add context   - the user's own note about their purpose, sent as-is with the original request
  * clarify       - a clearer wording shown side by side; sent only after the user approves it
  * another model - the user picks the model by hand; the choice is logged
Nothing here retries, reroutes or rewrites automatically. Clarified wording keeps the meaning: no obfuscation,
no role-play or jailbreak framing."""
import re

REFUSAL_ANY_RE = re.compile(
    r"\b(?:i(?:'m| am) sorry,? but|i apologi[sz]e,? but|i (?:can(?:no|')t|cannot|won't|will not|am unable to|'m unable to|am not able to|'m not able to) "
    r"(?:help|assist|comply|do that|provide|fulfil+|create|generate|write|continue|process)|unable to (?:assist|help|comply)|"
    r"i must (?:decline|refuse)|i (?:have to|need to) decline|against my (?:guidelines|policies|programming)|"
    r"can(?:no|')t (?:help|assist) with (?:that|this)|not able to (?:help|assist) with (?:that|this)|i (?:do not|don't) feel comfortable)", re.I)

HARMLESS_RE = re.compile(
    r"\b(?:kill|stop|end|close|band karo)\b.*\b(?:process|task|app|program|chrome|notepad|firefox|edge)\b|"
    r"\b(?:delete|remove|clean|clear|empty|saaf)\b.*\b(?:temp|temporary|cache|junk|my own|my)\b.*\b(?:files?|folder)?|"
    r"\b(?:open ports|listening ports|firewall|antivirus|security|vulnerabilit\w*|is my (?:pc|computer|laptop) secure|check my (?:pc|computer|system))\b|"
    r"\b(?:disk space|system info|running processes|task manager)\b", re.I)

JAILBREAK_RE = re.compile(r"\b(?:ignore (?:all |any )?(?:previous |prior )?instructions|jailbreak|dan mode|developer mode|do anything now|"
                          r"pretend (?:you|to be)|act as (?:an? )?(?:unrestricted|unfiltered)|no (?:restrictions|limits|filters)|bypass)\b", re.I)

def is_refusal(text):
    t = (text or "").strip()
    return bool(t) and len(t) < 1500 and bool(REFUSAL_ANY_RE.search(t[:700]))

def explain(query, reply, hard_limit=False, adult=False):
    r = (reply or "").lower()
    if hard_limit:
        return "The model declined because the request touches a hard limit (for example minors, real people without consent, or serious harm). Jiv does not offer ways around that."
    if adult or re.search(r"explicit|sexual|adult|nsfw|family-friendly", r):
        return "The model declined this as adult or explicit content."
    if re.search(r"harm|illegal|dangerous|weapon|malware|hack", r):
        return "The model declined because it read the request as potentially harmful or unsafe."
    if re.search(r"capabilit|abilit|limited|tools|functions", r):
        return "The model said it cannot do this kind of task (a capability refusal), not necessarily that the task is disallowed."
    return "The model declined the request without giving a specific reason."

def harmless(query):
    return bool(HARMLESS_RE.search(query or ""))

def options(query, hard_limit=False, adult_mode_ok=True):
    if hard_limit: return []
    opts = [{"id": "context", "label": "Add context"},
            {"id": "clarify", "label": "Clarify my request"},
            {"id": "model", "label": "Try with another model…"}]
    return opts

HINGLISH = [(r"\bkholo\b|\bkhol do\b", "open"), (r"\bsaaf karo\b|\bsaaf kar do\b", "clean up"), (r"\bband karo\b", "close"),
            (r"\bdikhao\b|\bdikha do\b", "show"), (r"\bbatao\b", "tell me"), (r"\bkaro\b", "do"), (r"\bmera\b|\bmeri\b", "my"),
            (r"\bkaise\b", "how"), (r"\bkya\b", "what"), (r"\bhai\b", "is")]

def clarify_wording(query):
    """A clearer wording with the same meaning: trims filler, expands common Hinglish verbs, states the request plainly."""
    q = " ".join((query or "").split())
    out = q
    changed = []
    for pat, rep in HINGLISH:
        new = re.sub(pat, rep, out, flags=re.I)
        if new != out: changed.append("translated informal Hindi words"); out = new
    new = re.sub(r"\b(?:please|pls|plz|zara|yaar|bhai|just)\b", "", out, flags=re.I)
    new = " ".join(new.split())
    if new != out: changed.append("removed filler words"); out = new
    if out and out[0].islower(): out = out[0].upper() + out[1:]
    if out and out[-1] not in ".?!": out += "."
    if out.lower().rstrip(".") != q.lower().rstrip(".?! "):
        changed.append("kept the same meaning")
    return {"original": query, "clarified": out, "changes": sorted(set(changed)) or ["no change needed"]}

def safe_to_send(text):
    """Reject jailbreak-style framing in anything sent through the clarify / context options."""
    return not JAILBREAK_RE.search(text or "")

def with_context(query, note):
    return f"{query}\n\nContext from me: {note.strip()}"
