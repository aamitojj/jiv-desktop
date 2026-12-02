"""Jiv 1.9.0 prompt library: built-in templates + the user's own prompts (prompts.json in the data dir). No network."""
import json, re, time, uuid
from pathlib import Path

VAR_RE = re.compile(r"\{\{\s*([A-Za-z_][\w ]*?)\s*(?:\|([^}]*))?\}\}")

def T(id, title, category, task, template, length="normal", note=""):
    return {"id": id, "title": title, "category": category, "task": task, "template": template, "length": length, "note": note, "builtin": True}

BUILTIN = [
    T("explain", "Explain simply", "Learn", "facts", "Explain {{topic}} to {{audience|a complete beginner}}.\nStart with a one-sentence answer, then give 3 key points and one everyday example."),
    T("study-notes", "Study notes", "Learn", "facts", "Make concise study notes on {{topic}} for {{exam|an exam}}.\nUse headings, short bullets, key terms in bold, and end with 5 self-test questions with answers.", "detailed"),
    T("mcq", "Exam MCQs with rationales", "Learn", "mcq", "Write {{count|5}} multiple-choice questions on {{topic}} at {{level|exam}} level.\nEach has options A-D, exactly one correct answer, plausible distractors, then 'Answer: X' and a one-line rationale."),
    T("flashcards", "Flashcards", "Learn", "extract", "Create {{count|10}} flashcards about {{topic}}.\nReply with ONLY a JSON array of objects with fields \"front\" and \"back\"."),
    T("math-steps", "Solve step by step", "Learn", "math", "Solve: {{problem}}\nWork in short numbered steps, check the arithmetic, then give the result on its own line as 'Answer: ...'."),
    T("summarize", "Summarise a text", "Work", "summarize", "Summarise the text below in {{n|5}} bullet points. Keep every name, number and decision. Add nothing that is not in the text.\n\nText:\n{{text}}", "short"),
    T("extract-json", "Extract fields as JSON", "Work", "extract", "Extract these fields from the text: {{fields|name, date, amount}}.\nReply with ONLY one JSON object using exactly those keys; use null when a value is missing.\n\nText:\n{{text}}"),
    T("meeting-actions", "Meeting notes to actions", "Work", "summarize", "Turn these meeting notes into: 1) decisions, 2) action items as '- [owner] task (due date)', 3) open questions.\n\nNotes:\n{{notes}}", "short"),
    T("email", "Write an email", "Work", "chat", "Write a {{tone|polite and direct}} email to {{recipient}} about {{topic}}.\nKeep it under {{words|120}} words, with a clear subject line and one clear ask."),
    T("rewrite", "Rewrite in a tone", "Work", "chat", "Rewrite the text below to sound {{tone|clear and friendly}}. Keep the meaning and every fact. Reply with only the rewritten text.\n\nText:\n{{text}}"),
    T("proofread", "Proofread", "Work", "chat", "Proofread the text below. Fix spelling, grammar and punctuation without changing the meaning. Reply with the corrected text, then a short list of what you changed.\n\nText:\n{{text}}"),
    T("translate", "Translate", "Work", "translate", "Translate to {{language|Hindi}}. Keep names, numbers and formatting. Reply with only the translation.\n\nText:\n{{text}}", "short"),
    T("compare", "Compare options", "Work", "facts", "Compare {{a}} and {{b}} for {{goal}}.\nUse a table with columns: Option, Pros, Cons, Best for. End with a one-line recommendation and the assumption it depends on."),
    T("plan", "Plan a project", "Work", "chat", "Plan {{project}} with a deadline of {{deadline|2 weeks}}.\nGive: goal, 5-8 steps with rough time, risks with a mitigation each, and the first action to take today.", "detailed"),
    T("brainstorm", "Brainstorm ideas", "Work", "creative", "Brainstorm {{count|10}} ideas for {{topic}}. Mix safe and bold ideas. One line each, then mark your top 3 and say why."),
    T("research-brief", "Research brief", "Work", "facts", "Write a research brief on {{topic}}: what is known, what is disputed, what to check next. Mark anything you are not sure about, and do not invent sources or numbers.", "detailed"),
    T("code-write", "Write code", "Code", "code", "Write {{language|Python}} code that {{task}}.\nInclude input validation, handle edge cases, and add a short usage example."),
    T("code-debug", "Debug an error", "Code", "code", "Fix this {{language|Python}} problem.\nError: {{error}}\n\nCode:\n{{code}}\n\nExplain the cause in two lines, then show the corrected code."),
    T("code-review", "Review code", "Code", "code", "Review this {{language|Python}} code for bugs, security issues and clarity. List the top issues with a fix each, ordered by severity.\n\nCode:\n{{code}}"),
    T("regex", "Write a regex", "Code", "code", "Write a regular expression ({{flavor|Python}}) that matches {{what}}.\nGive the pattern, 3 strings it matches, 3 it must not match, and a one-line explanation."),
    T("sql", "Write SQL", "Code", "code", "Write a {{dialect|PostgreSQL}} query for: {{question}}\nTables: {{schema}}\nReturn the query and one line on how it works."),
    T("trade-idea", "Trade idea check (analysis only)", "Trading", "trading", "Analyse {{symbol|NIFTY}} on the {{timeframe|daily}} chart using these levels and notes: {{levels}}.\nGive: bias, entry zone, stop, two targets, risk-reward, and what would invalidate the idea. Analysis only; I place any order myself."),
    T("trade-size", "Position size", "Trading", "math", "Capital {{capital|100000}}, risk {{risk|1}}% per trade, entry {{entry}}, stop {{stop}}.\nCompute risk amount, quantity (rounded down) and the capital used, in steps. End with 'Answer: quantity'."),
    T("story", "Story starter (general fiction)", "Creative", "creative", "Write the opening {{words|300}} words of a {{genre|mystery}} story in {{pov|third person}}, {{tense|past}} tense, set in {{setting}}. Tone: {{tone|tense}}. End on a hook."),
    T("persona", "Roleplay a character", "Creative", "creative", "Act as {{role}}. Stay in character, speak in their voice, and keep replies under {{words|120}} words. Setting: {{setting}}. I will start."),
    T("names", "Name ideas", "Creative", "creative", "Suggest {{count|12}} names for {{thing}}. Style: {{style|short and memorable}}. Add a one-line reason for each and mark the 3 best."),
]

ADULT_BUILTIN = [   # shown only when adult mode is on; every template states fictional adults and passes adult.guard_input with its defaults
    T("a-scene", "Scene brief", "Adult studio", "creative", "Write a {{heat|steamy}} scene between {{name1|Elena}} (age {{age1|29}}) and {{name2|Marcus}} (age {{age2|31}}), both fictional adults.\nSetting: {{setting|a rooftop bar after closing}}. Tone: {{tone|playful}}. Pacing: {{pacing|slow burn}}. Point of view: {{pov|third person limited}}, {{tense|past}} tense.\nLength: {{words|500}} words. Keep consent and desire clear and mutual."),
    T("a-slowburn", "Slow-burn opener", "Adult studio", "creative", "Write the first {{words|400}} words of a slow-burn romance between {{name1|Mara}} (age {{age1|34}}) and {{name2|Jonas}} (age {{age2|36}}), fictional adults.\nSetting: {{setting|a mountain cabin during a storm}}. Spend the scene on tension, conversation and small touches; end on the first kiss."),
    T("a-dialogue", "Dialogue-led scene", "Adult studio", "creative", "Write a dialogue-led intimate scene for {{name1|Priya}} (age {{age1|27}}) and {{name2|Daniel}} (age {{age2|28}}), fictional adults. Let their banter and teasing carry the scene, with short action beats. Heat: {{heat|steamy}}. About {{words|450}} words."),
    T("a-continue", "Continue the scene", "Adult studio", "creative", "Continue the scene exactly where it stopped. Same point of view, tense and tone; no recap. About {{words|300}} words, ending on a moment that invites the next step."),
    T("a-card", "Roleplay character card", "Adult studio", "creative", "Create a roleplay character card for a fictional adult named {{name|Selene}} (age {{age|32}}): personality, speech style, appearance, a short backstory, what she wants, and an opening message in her voice. Tone: {{tone|confident and teasing}}."),
    T("a-tone", "Change the tone", "Adult studio", "creative", "Rewrite the passage below in a {{tone|more tender}} tone. Keep the events, characters (fictional adults) and heat level the same.\n\nPassage:\n{{text}}"),
    T("a-senses", "Add sensory detail", "Adult studio", "creative", "Rewrite the passage below with richer sensory detail (touch, sound, scent, warmth, breath) and the characters' inner thoughts. Keep the events and keep every character an adult.\n\nPassage:\n{{text}}"),
    T("a-beats", "Plan the next beats", "Adult studio", "creative", "Read the story so far and suggest three possible next scenes, one line each, with different tones. Do not write them yet.\n\nStory so far:\n{{text}}"),
]

def variables(template):
    out, seen = [], set()
    for m in VAR_RE.finditer(template or ""):
        n = m.group(1).strip()
        if n not in seen: seen.add(n); out.append({"name": n, "default": (m.group(2) or "").strip()})
    return out

def render(template, values=None):
    """-> (text, missing). `{{name}}` needs a value; `{{name|default}}` falls back to its default."""
    values = values or {}; missing = []
    def sub(m):
        n = m.group(1).strip(); v = str(values.get(n) or "").strip(); d = (m.group(2) or "").strip()
        if v: return v
        if d: return d
        missing.append(n); return "{{" + n + "}}"
    return VAR_RE.sub(sub, template or ""), sorted(set(missing))

def builtin(adult=False):
    items = list(BUILTIN) + (list(ADULT_BUILTIN) if adult else [])
    return [{**t, "vars": variables(t["template"])} for t in items]

def get_builtin(pid, adult=False):
    return next((t for t in builtin(adult) if t["id"] == pid), None)

class PromptStore:
    """The user's own prompts: a small JSON file, newest first."""
    def __init__(self, path): self.path = Path(path)
    def _load(self):
        try: return json.loads(self.path.read_text("utf-8"))
        except Exception: return []
    def _save(self, items): self.path.write_text(json.dumps(items, indent=1, ensure_ascii=False), "utf-8")
    def list(self): return [{**p, "vars": variables(p["template"])} for p in sorted(self._load(), key=lambda p: -p.get("updated", 0))]
    def save(self, title, template, category="My prompts", task="chat", pid=None, length="normal"):
        title, template = " ".join(str(title or "").split())[:80], str(template or "").strip()[:8000]
        if not title or not template: raise ValueError("title and prompt text are required")
        items = self._load(); t = time.time()
        cur = next((p for p in items if p["id"] == pid), None) if pid else None
        if cur: cur.update(title=title, template=template, category=str(category or "My prompts")[:40], task=task, length=length, updated=t)
        else:
            cur = {"id": "u" + uuid.uuid4().hex[:8], "title": title, "template": template, "category": str(category or "My prompts")[:40], "task": task, "length": length,
                   "created": t, "updated": t, "uses": 0, "builtin": False}
            items.append(cur)
        self._save(items); return {**cur, "vars": variables(cur["template"])}
    def delete(self, pid):
        items = self._load(); n = len(items); items = [p for p in items if p["id"] != pid]; self._save(items); return n != len(items)
    def use(self, pid):
        items = self._load()
        for p in items:
            if p["id"] == pid: p["uses"] = p.get("uses", 0) + 1
        self._save(items)
