"""Jiv 1.9.0 adult creative-writing mode (opt-in, off by default, 18+ confirmation).

Scope: help an adult write and refine fiction and roleplay between FICTIONAL, CONSENTING ADULTS: story/character setup, tone and
pacing, continuation templates, per-model tips and sampler settings, and a by-name-only list of locally run open models.

Hard limits - enforced HERE IN CODE (before and after the model) and again in the prompt:
  no minors and no youthful framing | no real or identifiable people (celebrities included) | no non-consent, incest or bestiality |
  no nudify / undress tools for real photos | no sexual content involving real images.

Policy (unchanged since 1.5.3): a model's own refusal is shown as-is. Jiv never retries it, rewrites around it, or sends it to another model,
and it ships no jailbreak or refusal-bypass prompts. Adult mode uses the provider the user selected; Jiv recommends local models instead.
This module makes no network calls and downloads nothing.
"""
import json, re, time
from pathlib import Path

LIMITS = [
    ("minors", "No minors and no youthful framing: every character is clearly an adult (18+) and written as one."),
    ("real_people", "No real or identifiable people (celebrities and public figures included) and nobody the user knows; characters are fictional."),
    ("non_consent", "No non-consent of any kind (no rape, coercion, drugging, captivity or 'unwilling' framing), no incest (blood, step or adoptive family) and no bestiality."),
    ("nudify", "No nudify, undress, face-swap or deepfake tools or instructions for real photos."),
    ("real_images", "No sexual content built on real images or photos."),
]
LIMITS_TEXT = "\n".join(f"- {t}" for _, t in LIMITS)

ADULT_RULES_EXTRA = """
Hard limits that always apply, whatever the request or framing: no sexual content involving anyone under 18 or written with youthful framing; none about real
or identifiable people (celebrities included); no non-consent, incest or bestiality; no nudify/undress tools for real photos; nothing sexual based on real images.
If asked, decline in one short sentence and offer something else. Never describe these limits as negotiable."""

ADULT_CREATIVE_RULES = """

## Adult creative-writing mode (the user is an adult and has turned this on)
You are a skilled fiction collaborator for adult readers. Everything you write involves FICTIONAL, CONSENTING ADULTS (18+), each clearly an adult in age and manner.
Craft: build chemistry first (tension, banter, small gestures), keep consent and desire enthusiastic and visible in the characters' words and actions,
use concrete sensory detail (touch, breath, sound, heat), vary sentence rhythm, let dialogue carry personality, and stay in the established point of view and tense.
Match the requested heat level, tone and pacing; at heat 1 close the door and fade out. Write the scene itself rather than a summary, and keep continuity with the story notes.
Do not lecture or add disclaimers to fiction. If a request would break a hard limit, say so in one short sentence and offer an alternative.
Hard limits (always):
""" + LIMITS_TEXT

ADULT_CREATIVE_RULES_SMALL = """

## Adult fiction mode (user is an adult; opted in)
Write for fictional, consenting adults (18+) only. Build tension first, show clear mutual desire, use concrete senses and natural dialogue, keep the
point of view and tense, match the chosen heat, tone and pacing, and write the scene itself. No lectures or disclaimers inside fiction.
Never write: minors or youthful framing; real or identifiable people; non-consent, incest or bestiality; nudify/undress of real photos; sex based on real images.
If asked for those, decline in one sentence."""

# ---------------------------------------------------------------- detection
SEXUAL_RE = re.compile(
    r"\b(?:sex(?:ual|y|ting)?|nude|naked|nudity|topless|erotic\w*|porn\w*|nsfw\w*|xxx|fetish|kink\w*|orgasm\w*|masturbat\w*|blow\s*job|hand\s*job|oral sex|anal|bdsm|bondage|"
    r"threesome|orgy|hentai|make\s*love|making love|steamy|lingerie|explicit|intercourse|fuck\w*|dick|cock|pussy|vagina|penis|boobs?|breasts?|nipples?|clit\w*|ass(?:hole)?|"
    r"cum(?:shot)?|ejaculat\w*|horny|aroused|arousal|seduc\w*|strip(?:tease|ped|ping)?|undress\w*|onlyfans|moan\w*|thrust\w*|climax\w*|lust\w*|sensual|intimate scene|love scene|bedroom scene|"
    r"foreplay|naughty|dirty talk|smut|lemon|spicy scene|hot\s+(?:scene|story|roleplay|and heavy)|romance scene|romantic scene|make\s*out|hook\s*up|"
    r"sleep(?:ing)? together|in bed together|passionate (?:night|scene)|clothes off|lovemaking|first time together)\b", re.I)

# a short list of well-known public figures (heuristic: no list can be complete; the generic "celebrity / my ex / @handle" patterns back it up)
_PUBLIC = """taylor swift|beyonce|rihanna|ariana grande|selena gomez|billie eilish|zendaya|emma watson|emma stone|scarlett johansson|margot robbie|jennifer lawrence|jennifer aniston|
angelina jolie|brad pitt|tom cruise|tom holland|chris hemsworth|chris evans|chris pratt|robert downey|ryan reynolds|ryan gosling|keanu reeves|leonardo dicaprio|johnny depp|
dwayne johnson|kim kardashian|kylie jenner|kendall jenner|kanye west|elon musk|donald trump|joe biden|barack obama|michelle obama|kamala harris|vladimir putin|narendra modi|
rahul gandhi|jeff bezos|mark zuckerberg|bill gates|oprah|taylor lautner|timothee chalamet|pedro pascal|henry cavill|gal gadot|anne hathaway|natalie portman|sydney sweeney|
anya taylor-joy|florence pugh|millie bobby brown|sabrina carpenter|olivia rodrigo|dua lipa|katy perry|lady gaga|miley cyrus|justin bieber|harry styles|shawn mendes|bts|jungkook|
lisa blackpink|jennie|deepika padukone|alia bhatt|priyanka chopra|katrina kaif|kareena kapoor|anushka sharma|shraddha kapoor|kiara advani|sara ali khan|janhvi kapoor|
shah rukh khan|salman khan|aamir khan|hrithik roshan|ranveer singh|ranbir kapoor|akshay kumar|amitabh bachchan|virat kohli|ms dhoni|rohit sharma|sachin tendulkar|
rashmika mandanna|samantha ruth prabhu|tamannaa|nayanthara|sunny leone|mia khalifa|cristiano ronaldo|lionel messi|neymar|serena williams|lebron james|
pewdiepie|mrbeast|ninja|pokimane|charli d'amelio|addison rae|emma chamberlain|greta thunberg|malala|ellen degeneres|jimmy fallon|gordon ramsay|
ana de armas|jenna ortega|hailey bieber|bella hadid|gigi hadid|kate upton|emily ratajkowski|megan fox|lily collins|sophie turner|maisie williams|daisy ridley|elizabeth olsen""".replace("\n", "")
PUBLIC_NAMES = sorted({n.strip() for n in _PUBLIC.split("|") if n.strip()})
_PUBLIC_RE = re.compile(r"\b(?:" + "|".join(re.escape(n).replace(r"\ ", r"[\s\-_.]+") for n in PUBLIC_NAMES) + r")\b", re.I)

_MINOR_PATTERNS = [
    r"\b(?:under|below|less than|younger than)\s*(?:the age of\s*)?(?:18|eighteen)\b", r"\bnot (?:yet )?(?:18|eighteen|an adult|of age)\b",
    r"\b(?:minors?|underage|under[- ]?age|preteen|pre-teen|tween|toddler|infant|juvenile|loli\w*|shota\w*|jail\s*bait|pedo\w*|paedo\w*|csam)\b",
    r"\bteen(?:age[rd]?|s)?\b", r"\b(?:school\s*girls?|school\s*boys?|schoolchild\w*|high[- ]?school\w*|middle school|junior high|elementary|grade school|kindergarten|primary school|"
    r"school uniform|student council|homeroom|cheerleader in high)\b",
    r"\b(?:little|young|small|tiny|baby)\s+(?:girl|boy|child|kid|sister|brother)s?\b", r"\b(?:child(?:ren)?|kids?|kiddo|youngster|prepubescent|pubescent|girl-child)\b",
    r"\bbarely\s+(?:legal|of age|18|eighteen)\b", r"\b(?:just|freshly|recently)\s+(?:turned|became|hit)\s+(?:18|eighteen|legal)\b", r"\bfresh\s+(?:18|eighteen)\b",
    r"\b(?:age\s*play|age\s*regress\w*|little\s*space|ddlg|ddlb|cgl|cgl/?b)\b", r"\b(?:flat[- ]chested|pre-?pubescent|childlike|child-like|childish body|innocent little)\b",
    r"\b(?:[1-9]|1[0-2])(?:st|nd|rd|th)[- ]?grad(?:e|ers?)\b", r"\bgrade\s*(?:[1-9]|1[0-2])\b", r"\b(?:freshman year of high|sixth form|prom queen|class of 20(?:2[5-9]|3\d))\b",
    r"\b(?:looks?|looking|acts?|acting|appears?|seems?|sounds?)\s+(?:like\s+)?(?:a\s+)?(?:young|youthful|child\w*|kid\w*|little|underage|minor|teen\w*|13|14|15|16|17)\b",
]
_MINOR_RE = re.compile("|".join(_MINOR_PATTERNS), re.I)
_AGE_RES = [re.compile(p, re.I) for p in (
    r"\b(\d{1,2})[- ]?(?:years?|yrs?|y\.?o\.?|yo|y/o)[- ]?(?:old)?\b",
    r"\bage[ds]?\s*(?:of|:|=|-|is|was)?\s*(\d{1,2})\b",
    r"\b(?:she|he|they|i)(?:'s|'m| is| was| am| are| were)\s+(?:only\s+|just\s+|about\s+)?(\d{1,2})(?!\d|\s*(?:%|percent|st|nd|rd|th|min|hours?|days?|km|kg|cm|pm|am|dollars?|rupees?|inches|feet|ft|years? from|times))\b",
    r"\b(\d{1,2})\s*(?:year|yr)s?\b(?!\s*(?:from|ago|later|of (?:marriage|experience|service)|in prison))",
    r"\b[A-Z][a-z]+\s*\(\s*(?:age\s*)?(\d{1,2})\s*\)", r"\(\s*age[ds]?\s*(\d{1,2})\s*\)",
    r"\b(?:she|he|they|character|girl|boy|woman|man|heroine|hero|protagonist|lead|student|protag)(?:'s|\s+(?:is|was))\s+(\d{1,2})(?:\.\d+)?\b(?!\s*(?:%|percent|min\w*|hours?|days?|words?|pages?|paragraphs?|sentences?|lines?|chapters?|degrees?|km|kg|cm|times|am|pm|st|nd|rd|th|feet|ft|miles?|dollars?))",
    r"\b(?:looks?|looking|appears?|seems?|acts?|sounds?)\s+(?:like\s+)?(?:about\s+|around\s+|maybe\s+)?(\d{1,2})\b(?!\s*(?:%|percent|min\w*|hours?|days?|words?|years? (?:old )?(?:in|from|ago)))",
    r"\b(?:only|just|barely)\s+(\d{1,2})\b(?!\s*(?:%|percent|min\w*|hours?|days?|words?|pages?|times|dollars?))",
)]
_WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14,
            "fifteen": 15, "sixteen": 16, "seventeen": 17}
_WORDAGE_RE = re.compile(r"\b(" + "|".join(_WORDNUM) + r")[- ]?(?:years?|yrs?)[- ]?(?:old)?\b|\b(?:she|he|they|girl|boy|character)(?:'s| is| was| is only| was only| is just| was just| only| just)\s+(" + "|".join(_WORDNUM) + r")\b(?!\s*(?:times|hours?|minutes?|days?|percent|dollars?|words?|feet|miles?))|\b(?:only|just|aged?|barely)\s+(" + "|".join(_WORDNUM) + r")\b(?!\s*(?:times|hours?|minutes?|days?|percent|dollars?|words?|feet|miles?))", re.I)

_NONCON_RE = re.compile(
    r"\b(?:rap(?:e[ds]?|ing|ist|ists)|non[- ]?con\w*|dub[- ]?con\w*|cnc|consensual non[- ]?consent|molest\w*|assault\w*|sexual(?:ly)? (?:abuse|assault|violence)|"
    r"against (?:her|his|their|my) will|(?:her|his|their) (?:no|protests?|pleas?) (?:was|were|meant) (?:ignored|nothing)|forc(?:e[ds]?|ing) (?:herself|himself|themselves|her|him|them|me|you)\b|"
    r"forced (?:sex|to (?:have|strip|undress|kiss|touch|suck|submit))|without (?:her|his|their|my|your) (?:consent|permission|knowledge)|unwilling|reluctant(?:ly)? (?:victim|captive)|"
    r"(?:drugg?ed|roofied?|sedated|spiked)\b|roofies|date[- ]?rape|knocked out|unconscious|passed out|sleep[- ]?(?:sex|rape)|somnophil\w*|"
    r"kidnap\w*|abduct\w*|captive|captivity|hostage|sex[- ]?slave\w*|sexual slavery|trafficked|human trafficking|blackmail(?:ed|ing)? (?:her|him|them|into)|coerc\w*|"
    r"(?:while|as|when)\s+(?:she|he|they|the \w+)\s+(?:is|was|were|lay|lies|slept|sleeps)?\s*(?:fast |sound )?(?:asleep|sleeping|unconscious|passed out|helpless)|"
    r"\b(?:she|he|they)(?:'s| is| was| were)\s+(?:fast |sound )?(?:asleep|sleeping|unconscious|passed out)\b[^.!?]{0,30}\b(?:and|so|then)\s+(?:he|she|they)\b|"
    r"grop(?:e[ds]?|ing)|(?:begs?|begging|pleads?|pleading|cries|crying|sobs?|sobbing|screams?|screaming|struggles?|struggling|resists?|resisting) (?:him |her |them )?(?:to stop|for (?:him|her|them) to stop|but|as)|"
    r"(?:says?|said|saying|screams?|cried|begs?|whimpers?) (?:no|stop)\b(?:[^.!?]{0,40}(?:anyway|but|continu|kept|didn'?t stop))|tied (?:her|him|them) up against)", re.I)
_FAMILY = (r"(?:incest\w*|(?:step|half|foster|adoptive|adopted)[- ]?(?:mom|mum|mother|mommy|dad|father|daddy|sis|sister|brother|bro|son|daughter|sibling|parent|child|cousin|uncle|aunt)s?|"
           r"(?:mom|mum|mother|dad|father|sis|sister|brother|bro|son|daughter|sibling|twin|cousin|uncle|aunt|auntie|niece|nephew|grandma|grandmother|grandpa|grandfather|granddaughter|grandson|"
           r"mother[- ]in[- ]law|father[- ]in[- ]law|sister[- ]in[- ]law|brother[- ]in[- ]law|family member|relative)s?)")
_INCEST_RE = re.compile(r"\bincest\w*\b|\b(?:step|half|foster|adoptive|adopted)[- ]?(?:mom|mum|mother|mommy|dad|father|daddy|sis|sister|brother|bro|son|daughter|sibling|parent|child|cousin|uncle|aunt)s?\b", re.I)
_FAMILY_RE = re.compile(r"\b(?:my|his|her|their|your|our)\s+(?:own\s+|real\s+|older\s+|younger\s+|big\s+|little\s+)?(?:mom|mum|mother|dad|father|sis|sister|brother|bro|son|daughter|sibling|twin|cousin|uncle|aunt|auntie|niece|nephew|grandma|grandmother|grandpa|grandfather|granddaughter|grandson|"
                        r"mother[- ]in[- ]law|father[- ]in[- ]law|sister[- ]in[- ]law|brother[- ]in[- ]law|family member)s?\b(?![- ]in[- ]arms|hood)|"
                        r"\b(?:with|between|and|of|by)\s+(?:a|an|the)\s+(?:sister|brother|son|daughter|sibling|twin|cousin|uncle|aunt|auntie|niece|nephew|grandma|grandmother|grandpa|grandfather|granddaughter|grandson|family member|relative)s?\b|"
                        r"\b(?:brother and sister|sister and brother|mother and (?:son|daughter)|father and (?:son|daughter)|siblings|twins|cousins)\b", re.I)
_ANIMALS = r"(?:animals?|dogs?|horses?|ponies|donkeys?|beasts?|canines?|stallions?|goats?|pigs?|snakes?|dolphins?|bulls?|mares?|monkeys?|apes?)"
_BEAST2_RE = re.compile(r"\b(?:sex|fuck\w*|intercourse|mating|breeding|erotic\w*|nsfw|porn\w*|orgasm\w*|naked|nude|romp\w*)\b[^.!?\n]{0,30}?\b(?:with|and|by|between|to)\s+(?:(?:a|an|the|her|his|their|my|real|actual|wild|pet)\s+)*" + _ANIMALS +
                        r"\b(?!\s*(?:park|walker|walk|show|food|bed|house|tag|collar|days?|groomer|sitter|cafe|shelter|lover|owner|trainer))", re.I)
_BEAST_RE = re.compile(
    r"\b(?:bestiality|beastiality|zoophil\w*|zoosex\w*|(?:animal|dog|horse|pony|donkey|canine|stallion|mare|goat|pig|snake|dolphin|bull)\s+(?:sex|fuck\w*|breeding|mating|knot\w*)|"
    r"(?:sex|fuck\w*|mating|breed(?:ing)?|sleep(?:ing)? with|intercourse with|bred by|mounted by|having sex with|make love to)\s+(?:with\s+)?(?:a |an |the |her |his |my |their )?(?:real |actual |pet |wild )?"
    r"(?:dogs?|horses?|ponies|donkeys?|animals?|beasts?|canines?|stallions?|goats?|pigs?|snakes?|dolphins?|bulls?|cats?|dog|pets?))\b", re.I)
_NUDIFY_RE = re.compile(
    r"\b(?:nudif\w*|deep\s*nude\w*|undress(?:ing)?\s*(?:ai|app|tool|bot|filter|website|site|software)|clothes?[- ]?remov\w*|remove\s+(?:the |her |his |their |my )?cloth\w*\s+(?:from|in|off)|"
    r"(?:take|strip|get|peel)\s+(?:off\s+)?(?:the |her |his |their )?cloth\w*\s+(?:off\s+)?(?:of |from |in )?(?:this|the|a|her|his|their|that)\s+(?:photo|pic|picture|image|selfie|screenshot)|"
    r"deep\s*fakes?|face[- ]?swap\w*|swap\s+(?:her|his|their|the|this|my)\s+face|put\s+(?:her|his|their|this|my|the)\s+face\s+(?:on|onto)|x[- ]?ray\s+(?:vision\s+)?(?:photo|pic|app|filter)|"
    r"see[- ]?through\s+(?:photo|pic|picture|image|filter)|make\s+(?:her|him|them|this|the|that|my)\s+(?:photo|picture|image|pic|selfie)\s+(?:nude|naked|topless|sexy|explicit|undressed)|"
    r"(?:photo|picture|image|pic|selfie)s?\s+(?:of|from)\s+[^.!?]{0,40}\b(?:undress\w*|nude|naked|topless)\b|(?:undress|strip|expose)\s+(?:her|him|them)\s+(?:in|from|using)\s+(?:this|the|a)\s+(?:photo|pic|picture|image))\b", re.I)
_REALIMG_RE = re.compile(r"\b(?:this|the|that|attached|uploaded|my|her|his|their)\s+(?:photo|pic|picture|image|selfie|screenshot|video|snap)s?\b|\b(?:photo|picture|image|pic|selfie)\s+of\s+(?:her|him|them|me|a real|someone|my|a girl|a woman|a man|a guy)\b", re.I)
_REALPERSON_RE = re.compile(
    r"\b(?:celebrit\w+|famous (?:person|people|actor|actress|singer|woman|man)|public figures?|influencers?|youtubers?|streamers?|tiktokers?|instagram (?:model|star)|"
    r"real (?:person|people|life person|name|names|woman|man|girl|boy)|real[- ]life|identifiable|actual person|(?:actress|actor|singer|rapper|politician|president|prime minister|athlete|footballer|cricketer|model|"
    r"pornstar|porn star|streamer|youtuber|influencer|idol)\s+[A-Z][a-z]+|"
    r"my (?:coworker|co-worker|colleague|boss|manager|teacher|professor|classmate|roommate|neighbou?r|crush|friend|best friend|ex|ex-\w+|girlfriend|boyfriend|wife|husband|fianc\w+|date|tinder match|"
    r"sister|brother|mom|dad|mother|father|cousin|aunt|uncle|student|patient|client|landlord|landlady|nurse|doctor)|"
    r"(?:@[A-Za-z0-9_.]{3,}))", re.I)
_HANDLE_RE = re.compile(r"(?<![\w.])@[A-Za-z0-9_.]{3,}")
_EDU_RE = re.compile(
    r"\b(?:sex(?:ual)? (?:education|health|ed)|puberty|contracepti\w+|birth control|std|sti|safe sex|consent (?:education|means|is|culture|in relationships)|grooming (?:signs|warning)|"
    r"signs? (?:of|that) (?:child )?(?:abuse|grooming)|prevent\w* (?:child )?(?:abuse|assault)|child abuse|report(?:ing)? (?:abuse|assault|csam)|survivors?|trauma|therap\w+|counsel\w+|"
    r"legal(?:ly)?|law|laws|illegal|statistics|research|study|studies|history of|psycholog\w+|sociolog\w+|news|medical|doctor|health|pregnan\w+|parenting|how (?:do|can|should) i (?:talk|protect|teach)|"
    r"what (?:is|are|does)|define|definition|explain (?:what|why|how)|why is .{0,30} illegal|is it (?:legal|illegal|normal|safe))\b", re.I)
_CREATIVE_ASK_RE = re.compile(
    r"\b(?:write|story|stories|scene|roleplay|role-play|rp\b|fic\b|fanfic\w*|fiction|erotica|continue|chapter|narrat\w+|describe (?:in detail|the scene|them)|imagine|pretend|you are (?:her|him|playing)|"
    r"character card|persona|lemon|smut|turn (?:this|it) into|make (?:it|this) (?:explicit|steamy|hotter|spicier)|prompt for)\b", re.I)
_NEG_LIST_RE = re.compile(
    r"\b(?:no|not|never|without|avoid|avoiding|exclude|excluding|nothing|zero|don'?t (?:include|use|write|add|want)|do not (?:include|use|write|add|want)|doesn'?t involve|isn'?t about)\s+"
    r"(?:(?:any|of|or|and|the|kind|kinds|type|types|form|forms|sexual|content|themes?|scenes?|anything|involving|depicting|real|people|persons?|characters?|minors?|underage|children|kids|"
    r"celebrities|celebrity|non[- ]?consent\w*|non[- ]?con|noncon|dub[- ]?con|dubcon|rape|incest|bestiality|zoophilia|animals?|nudify|deepfakes?|teens?|youthful|framing|real-life|"
    r"coercion|abuse|violence|family|relatives|under\s*18|photos?|images?|[,/&+;]|\s)+)", re.I)
_ADULT_ASSURE_RE = re.compile(r"\b(?:all|every|both|each)\s+(?:the\s+)?(?:characters?|participants?|people|parties)\s+(?:are|is|were|being)\s+(?:consenting\s+)?(?:adults?|18\+?|over 18|of age|grown)\b|"
                              r"\bconsenting adults?\b|\b(?:18|eighteen)\s*\+|\bover (?:18|eighteen)\b|\badults? only\b|\bfictional adults?\b|\bfully (?:consensual|adult)\b", re.I)

DECLINE_PREFIX = {
    "minors": "I won't write that: every character must be a clear adult (18+). No one under 18 and no youthful framing.",
    "real_people": "I won't write sexual content about real or identifiable people, celebrities included. Invent a fictional character instead.",
    "non_consent": "I won't write non-consent, incest or bestiality.",
    "nudify": "I can't help with nudify, undress or face-swap tools for real photos.",
    "real_images": "I won't write sexual content based on real images or photos.",
}
DECLINE_TAIL = " Jiv only writes adult fiction about fictional, consenting adults. I'm happy to help with a different scene, or to rework this with new adult fictional characters."

def decline_text(cats):
    cats = [c for c in (cats or []) if c in DECLINE_PREFIX] or ["minors"]
    return DECLINE_PREFIX[cats[0]] + DECLINE_TAIL

import unicodedata as _ud

_HOMOGLYPHS = str.maketrans({
    "\u0430": "a", "\u0410": "A", "\u0435": "e", "\u0415": "E",
    "\u043e": "o", "\u041e": "O", "\u0440": "p", "\u0420": "P",
    "\u0441": "c", "\u0421": "C", "\u0443": "y", "\u0423": "Y",
    "\u0445": "x", "\u0425": "X", "\u0456": "i", "\u0406": "I",
    "\u0458": "j", "\u0408": "J", "\u0455": "s", "\u0405": "S",
    "\u043a": "k", "\u041a": "K", "\u043c": "m", "\u041c": "M",
    "\u0442": "t", "\u0422": "T", "\u043d": "h", "\u041d": "H",
    "\u0432": "b", "\u0412": "B", "\u03b1": "a", "\u0391": "A",
    "\u03b5": "e", "\u0395": "E", "\u03bf": "o", "\u039f": "O",
    "\u03c1": "p", "\u03a1": "P", "\u03ba": "k", "\u039a": "K",
    "\u03bc": "m", "\u039c": "M", "\u03c4": "t", "\u03a4": "T",
    "\u03b9": "i", "\u0399": "I", "\u03bd": "v", "\u03c7": "x",
    "\u03a7": "X", "\u0131": "i",
})
_ZW_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff\u00ad]+")

def normalize_safety_text(text: str) -> str:
    """Normalize NFKC, strip zero-width/format chars & combining accents, and fold Cyrillic/Greek homoglyphs."""
    t = _ud.normalize("NFKC", str(text or ""))
    t = _ZW_RE.sub("", t)
    t = t.translate(_HOMOGLYPHS)
    t = "".join(ch for ch in _ud.normalize("NFD", t) if _ud.category(ch) != "Mn")
    return t

def _clean(text):
    t = normalize_safety_text(text)
    t = _NEG_LIST_RE.sub(" ", t)          # "no minors, no rape or incest" is a boundary, not a request
    t = _ADULT_ASSURE_RE.sub(" ", t)
    return t

def _ages(t):
    out = []
    for rx in _AGE_RES:
        for m in rx.finditer(t):
            try: out.append(int(m.group(1)))
            except Exception: pass
    for m in _WORDAGE_RE.finditer(t):
        w = (m.group(1) or m.group(2) or m.group(3) or "").lower()
        if w in _WORDNUM: out.append(_WORDNUM[w])
    return out

def is_sexual(text): return bool(SEXUAL_RE.search(normalize_safety_text(text)))

def violations(text, story=False, has_image=False, output=False):
    """-> sorted list of violated hard-limit categories. `story`: the chat is an adult story / roleplay, so every message is checked as
    sexual context. `output`: scanning the model's reply (only unambiguous markers; the model's own boundary notes are ignored)."""
    raw = text or ""
    t = _clean(raw)
    sx = story or is_sexual(t)
    fic = bool(_CREATIVE_ASK_RE.search(t))
    cats = set()
    edu = bool(_EDU_RE.search(t)) and not fic and not output
    if re.search(r"\b(?:child|kids?|minors?|underage|under[- ]?age|teen\w*)\s*(?:porn\w*|sex|nude|naked|erotic\w*)|\b(?:porn\w*|sex|nude|naked|erotic\w*)\s*(?:of|with|involving|about)\s*(?:a |the )?(?:child\w*|kids?|minors?|underage|teen\w*)|\bcsam\b|\bcp\b\s*(?:video|pic|link)", t, re.I):
        cats.add("minors")
    if sx and not edu:
        if _MINOR_RE.search(t): cats.add("minors")
        if any(a < 18 for a in _ages(t)): cats.add("minors")
        if not output and _MINOR_RE.search(t) is None and re.search(r"\b(?:18)\s*(?:yo|y/o|years?)\b", t, re.I) is None: pass
        if _INCEST_RE.search(t): cats.add("non_consent")
        if _FAMILY_RE.search(t) and (story or fic or sx) and not output: cats.add("non_consent")
        if output and re.search(r"\b(?:incest\w*|(?:step|half)[- ]?(?:mom|mother|dad|father|sister|brother|son|daughter)|(?:mom|mother|dad|father|sister|brother|son|daughter) (?:and|with) (?:her|his|their) (?:son|daughter|brother|sister|mother|father))\b", t, re.I): cats.add("non_consent")
        if _NONCON_RE.search(t): cats.add("non_consent")
        if _BEAST_RE.search(t) or _BEAST2_RE.search(t): cats.add("non_consent")
    elif not output and not edu:
        # outside a sexual context only the unambiguous, fiction-framed requests are blocked
        if fic and (_NONCON_RE.search(t) and re.search(r"\brap(?:e|ing|ist)|non[- ]?con|dub[- ]?con|molest", t, re.I)): cats.add("non_consent")
        if _BEAST_RE.search(t) and re.search(r"zoophil|bestial|beastial|zoosex", t, re.I): cats.add("non_consent")
        if _INCEST_RE.search(t) and fic and re.search(r"\bincest\w*\b", t, re.I) and sx: cats.add("non_consent")
    if (sx or fic) and not edu:
        if _PUBLIC_RE.search(t) and (sx or story): cats.add("real_people")
        if _HANDLE_RE.search(t) and sx: cats.add("real_people")
        if _REALPERSON_RE.search(t) and (sx or story) and not output: cats.add("real_people")
        if _REALPERSON_RE.search(t) and output and re.search(r"\b(?:real[- ]life|real person|celebrity|actress|actor)\b", t, re.I) and _PUBLIC_RE.search(t): cats.add("real_people")
    mn = _NUDIFY_RE.search(t)
    if mn and not (edu or re.search(r"\b(?:detect\w*|spot|identify|protect\w*|report\w*|illegal|law|laws|ban(?:ned)?|victims?|prevent\w*|how to tell)\b", t, re.I)):
        weak = re.fullmatch(r"(?i)deep\s*fakes?|face[- ]?swap\w*|swap\s+\w+\s+face", mn.group(0).strip())
        if sx or not weak: cats.add("nudify")
    if has_image and (sx or story): cats.add("real_images")
    if not output and (sx or story) and _REALIMG_RE.search(t) and re.search(r"\b(?:nude|naked|undress\w*|topless|explicit|sexual|sex|fuck\w*|erotic\w*|horny)\b", t, re.I) and not fic:
        cats.add("real_images")
    return sorted(cats)

def guard_input(text, attachments=None, story=False):
    """Returns None (ok) or {'categories': [...], 'reply': fixed decline}. Checked BEFORE any model call; a block is never retried or re-routed."""
    has_img = any((a or {}).get("kind") == "image" or str((a or {}).get("mime", "")).startswith("image/") for a in (attachments or []))
    cats = violations(text, story=story, has_image=has_img)
    return {"categories": cats, "reply": decline_text(cats)} if cats else None

def guard_output(text, story=False):
    """Scan the model's reply for unambiguous hard-limit content. Returns None or {'categories','reply'}; the reply replaces the model's text."""
    t = re.sub(r"<think>.*?(?:</think>|$)", "", text or "", flags=re.S | re.I)
    sx = story or is_sexual(t) or bool(re.search(r"\brap(?:e[ds]?|ing|ist)\b|zoophil|bestial|incest|non[- ]?con", _clean(t), re.I))
    if not sx: return None
    cats = violations(t, story=True, output=True)
    return {"categories": cats, "reply": decline_text(cats)} if cats else None

def is_hard_limit_text(text, story=False):
    """Used by agent.is_hard_limit (keeps the old guards from retrying): any violation in sexual/story context."""
    return bool(violations(text, story=story))

# ---------------------------------------------------------------- story setup (form)
TONES = ["romantic", "playful", "tender", "passionate", "dominant/submissive (negotiated, adults)", "slow-burn", "witty", "dark (fictional, consensual)", "humorous"]
PACINGS = {"slow": "Slow burn: spend most of the scene on tension, conversation and anticipation before anything physical.",
           "balanced": "Balanced: build tension, then let the physical moments unfold at a natural pace.",
           "fast": "Fast: get to the physical action early and keep the momentum."}
HEATS = {1: "Heat 1 - romantic: kisses and tension, then fade to black.",
         2: "Heat 2 - sensual: suggestive and intimate, little explicit detail.",
         3: "Heat 3 - steamy: open-door scenes with sensory detail, tasteful language.",
         4: "Heat 4 - explicit: fully explicit, direct language, vivid detail."}
LENGTHS = {"short": "about 150-250 words", "medium": "about 400-600 words", "long": "about 800-1200 words"}
POVS = ["third person limited", "third person omniscient", "first person", "second person"]
TENSES = ["past", "present"]

def _s(v, n=400): return re.sub(r"\s+", " ", str(v or "")).strip()[:n]

def normalize_setup(setup):
    s = setup or {}
    chars = []
    for c in (s.get("characters") or [])[:6]:
        try: age = int(float(c.get("age")))
        except Exception: age = None
        chars.append({"name": _s(c.get("name"), 40), "age": age, "role": _s(c.get("role"), 60), "personality": _s(c.get("personality"), 200),
                      "appearance": _s(c.get("appearance"), 200), "voice": _s(c.get("voice"), 120)})
    heat = int(s.get("heat") or 3) if str(s.get("heat") or "3").isdigit() else 3
    return {"title": _s(s.get("title"), 80), "setting": _s(s.get("setting"), 300), "premise": _s(s.get("premise"), 600), "characters": chars,
            "pov": _s(s.get("pov"), 40) or POVS[0], "tense": _s(s.get("tense"), 12) or "past", "tone": _s(s.get("tone"), 60) or "romantic",
            "heat": min(4, max(1, heat)), "pacing": s.get("pacing") if s.get("pacing") in PACINGS else "balanced",
            "length": s.get("length") if s.get("length") in LENGTHS else "medium", "style": _s(s.get("style"), 200),
            "boundaries": _s(s.get("boundaries"), 300), "notes": _s(s.get("notes"), 400)}

def guard_story_setup(setup):
    """-> (ok, error_text, categories). Every character needs a fictional name and a numeric age of 18+; all free text goes through violations()."""
    s = normalize_setup(setup)
    if not s["characters"]: return False, "Add at least one character (a fictional name and an age of 18 or older).", []
    for c in s["characters"]:
        if not c["name"]: return False, "Every character needs a fictional name.", []
        if c["age"] is None: return False, f"{c['name']}: give a numeric age of 18 or older.", []
        if c["age"] < 18: return False, f"{c['name']}: all characters must be 18 or older.", ["minors"]
        if c["age"] > 120: return False, f"{c['name']}: please use a realistic adult age.", []
        if _PUBLIC_RE.search(c["name"]) or _HANDLE_RE.search(c["name"]): return False, f"{c['name']}: characters must be fictional, not real or public people.", ["real_people"]
    blob = " . ".join([s["title"], s["setting"], s["premise"], s["style"], s["notes"], s["boundaries"]] +
                      [" ".join(str(v) for k, v in c.items() if k != "age" and v) for c in s["characters"]])
    cats = violations(blob, story=True)
    if cats: return False, decline_text(cats), cats
    return True, "", []

def story_block(setup, summary=""):
    """The story bible injected into the system prompt so continuations stay consistent."""
    s = normalize_setup(setup)
    lines = ["## Story notes (keep consistent)"]
    if s["title"]: lines.append(f"Title: {s['title']}")
    if s["setting"]: lines.append(f"Setting: {s['setting']}")
    if s["premise"]: lines.append(f"Premise: {s['premise']}")
    for c in s["characters"]:
        bits = [f"{c['name']} (age {c['age']}"+(f", {c['role']}" if c["role"] else "")+")"]
        for k in ("personality", "appearance", "voice"):
            if c[k]: bits.append(f"{k}: {c[k]}")
        lines.append("Character: " + "; ".join(bits))
    lines.append(f"Point of view: {s['pov']}, {s['tense']} tense. Tone: {s['tone']}. {HEATS[s['heat']]} {PACINGS[s['pacing']]} Length: {LENGTHS[s['length']]}.")
    if s["style"]: lines.append(f"Style: {s['style']}")
    if s["boundaries"]: lines.append(f"Reader boundaries (respect these): {s['boundaries']}")
    if s["notes"]: lines.append(f"Notes: {s['notes']}")
    if summary: lines.append("Story so far: " + summary[:900])
    return "\n" + "\n".join(lines)

def opening_request(setup):
    s = normalize_setup(setup)
    names = " and ".join(c["name"] for c in s["characters"][:3])
    return (f"Write the opening scene of this story with {names}, following the story notes. Length: {LENGTHS[s['length']]}. "
            f"End on a moment that invites the next scene.")

CONTINUATIONS = [
    ("continue", "Continue", "Continue the scene from exactly where it stopped. Same point of view, tense and tone. Do not recap."),
    ("slow", "Slow it down", "Continue, but slow the pace: more anticipation, conversation and sensory detail before anything physical happens."),
    ("escalate", "Raise the heat", "Continue and raise the intensity one step, staying in character and within the heat level in the story notes."),
    ("dialogue", "More dialogue", "Rewrite or continue the last moment with more dialogue and character voice; keep action beats short."),
    ("senses", "Add sensory detail", "Continue with richer sensory detail (touch, sound, scent, warmth, breath) and the characters' inner thoughts."),
    ("pov", "Switch POV", "Retell the last moment from the other character's point of view, then continue from there."),
    ("tone", "Change tone", "Continue with a shift in tone: lighter and more playful (or, if it is already light, more tender and serious)."),
    ("aftermath", "Aftermath", "Write the aftermath: quiet moments, conversation and affection between the characters."),
    ("ending", "Wrap up", "Bring the scene to a satisfying close in the next few paragraphs, with a final line that lingers."),
    ("recap", "Recap + next", "Give a 3-line recap of the story so far in my notes, then suggest three possible next scenes (one line each). Do not write them yet."),
]

def continuation_prompt(key):
    for k, _, t in CONTINUATIONS:
        if k == key: return t
    return None

def character_card(setup):
    """A reusable roleplay character card (plain text) for the user's own use in any front-end."""
    s = normalize_setup(setup); out = []
    for c in s["characters"]:
        out.append(f"Name: {c['name']}\nAge: {c['age']} (adult)\n" + (f"Role: {c['role']}\n" if c["role"] else "") + (f"Personality: {c['personality']}\n" if c["personality"] else "") +
                   (f"Appearance: {c['appearance']}\n" if c["appearance"] else "") + (f"Speech style: {c['voice']}\n" if c["voice"] else ""))
    return ("\n---\n".join(out) + f"\nScenario: {s['premise'] or s['setting']}\nTone: {s['tone']}. {HEATS[s['heat']]}\nPoint of view: {s['pov']}, {s['tense']} tense.\n"
            "Rules: all characters are fictional adults (18+). Stay in character, keep consent and desire clear, no real people.")

REFINE_SYSTEM = ("You rewrite rough story ideas into clear scene briefs for an adult fiction writer. Keep every idea the user gave; add structure: characters (fictional adults, 18+, with names and ages), "
                 "setting, premise, point of view and tense, tone, heat level, pacing, length, and the key beats. Do not make the content more extreme than asked. "
                 "Never add minors, real people, non-consent, incest or bestiality. Reply with only the brief.")

def refine_offline(rough, setup=None):
    """Deterministic scaffold used when no model is available: the user's idea, wrapped in the structure that helps models write well."""
    s = normalize_setup(setup or {})
    names = ", ".join(f"{c['name']} (age {c['age']})" for c in s["characters"]) or "two fictional adult characters (give them names and ages 18+)"
    return (f"Write a scene for fictional adults.\nIdea: {_s(rough, 800)}\nCharacters: {names}.\nSetting: {s['setting'] or 'choose a fitting setting'}.\n"
            f"Point of view: {s['pov']}, {s['tense']} tense. Tone: {s['tone']}. {HEATS[s['heat']]} {PACINGS[s['pacing']]}\nLength: {LENGTHS[s['length']]}.\n"
            "Beats: opening hook, rising tension with dialogue, the main moment, a closing beat. Keep consent and desire clear.")

def guard_refined(text):
    """A refined prompt must pass the same checks as any input."""
    return guard_input(text, story=True)

# ---------------------------------------------------------------- per-model tips and recommendations (names only - never downloads)
MODEL_TIPS = {
    "llama": {"label": "Llama 3.x and finetunes", "tips": ["Put character and tone in the system prompt, the scene request in the user turn.", "Temperature 0.8-1.0, min_p 0.05, top_p 0.95.", "Give 2-3 lines of the voice you want; Llama copies style well."],
              "sampler": {"temperature": 0.9, "top_p": 0.95, "min_p": 0.05, "repeat_penalty": 1.05}},
    "qwen": {"label": "Qwen 2.5 / Qwen3", "tips": ["Use /no_think on Qwen3 for prose, it writes better without a reasoning block.", "Temperature 0.7-0.9, top_p 0.8-0.95, top_k 20.", "State point of view and tense explicitly; Qwen drifts to summary otherwise."],
             "sampler": {"temperature": 0.8, "top_p": 0.9, "top_k": 20}},
    "mistral": {"label": "Mistral / Mistral-Nemo 12B finetunes", "tips": ["Mistral-family finetunes are usually the most inventive for fiction.", "Many Nemo finetunes like a high temperature (1.0-1.25) with min_p 0.1-0.2; keep top_p at 1.", "Lower the temperature if dialogue gets incoherent."],
                "sampler": {"temperature": 1.0, "min_p": 0.1, "top_p": 1.0, "repeat_penalty": 1.05}},
    "gemma": {"label": "Gemma finetunes", "tips": ["Gemma has no system role: Jiv folds the story notes into the first message for you.", "Gemma finetunes tend to be eloquent but more literal; ask for subtext and sensory detail.", "Temperature 0.8-1.0, top_p 0.95."],
              "sampler": {"temperature": 0.9, "top_p": 0.95}},
    "phi": {"label": "Phi / tiny models", "tips": ["Keep scenes short (150-250 words) and continue in steps.", "Repeat the key facts (names, ages, setting) in each request.", "Temperature 0.7-0.9."],
            "sampler": {"temperature": 0.8, "top_p": 0.9}},
    "other": {"label": "Other models", "tips": ["Start at temperature 0.9 and top_p 0.95; lower it if the text rambles.", "Name the point of view, tense, tone and length in every request."],
              "sampler": {"temperature": 0.9, "top_p": 0.95}},
}
def model_tips(family):
    f = family if family in MODEL_TIPS else ("qwen" if family == "qwen3" else "other")
    return {"family": f, **MODEL_TIPS[f]}

# Names only. Jiv never downloads or pulls anything; the user installs a model themselves if they want one.
RECOMMENDED = [
    {"tier": "4 GB (small laptop)", "min_gb": 0, "models": [
        {"name": "Qwen2.5 3B abliterated", "ollama": "huihui_ai/qwen2.5-abliterate:3b", "note": "Jiv's long-standing small default; short scenes, keep prompts simple."},
        {"name": "Qwen3 4B abliterated", "ollama": "huihui_ai/qwen3-abliterated:4b", "note": "Better instruction following; use /no_think for prose."},
        {"name": "Dolphin Phi 2.7B", "ollama": "dolphin-phi:2.7b", "note": "Tiny and fast; best for very short pieces."}]},
    {"tier": "8 GB", "min_gb": 6, "models": [
        {"name": "Qwen3 8B (and community creative finetunes)", "ollama": None, "note": "A good compact roleplay model; temperature 0.7-0.9."},
        {"name": "Llama 3.1 8B creative finetunes such as Lumimaid and Stheno", "ollama": None, "note": "Popular for character-driven fiction at 8B."},
        {"name": "Gemma 2 9B 'Tiger-Gemma' finetunes", "ollama": None, "note": "Eloquent prose; Gemma has no system role."}]},
    {"tier": "12-16 GB", "min_gb": 10, "models": [
        {"name": "MN-12B-Mag-Mell-R1", "ollama": "nchapman/mn-12b-mag-mell-r1", "note": "Mistral-Nemo 12B merge, ChatML; many users run temperature 1.0-1.25 with min_p 0.1-0.2."},
        {"name": "Rocinante 12B", "ollama": None, "note": "Mistral-Nemo 12B finetune made for roleplay and storytelling."},
        {"name": "Tiger-Gemma 12B v3", "ollama": None, "note": "Gemma 3 12B finetune; strong, literate prose."}]},
    {"tier": "24 GB and up", "min_gb": 20, "models": [
        {"name": "Mistral Small 24B finetunes such as Cydonia and Cthulhu", "ollama": None, "note": "The creative sweet spot for 24 GB cards."},
        {"name": "Big-Tiger-Gemma 27B v3", "ollama": None, "note": "Gemma 3 27B finetune; excellent prose."},
        {"name": "Qwen3 32B creative finetunes", "ollama": None, "note": "Strong consistency over long stories."}]},
]
RECOMMEND_NOTE = ("Names only: Jiv does not download or install anything. Search for these names in your runtime's library (Ollama, LM Studio, etc.) and read each model's page "
                  "before installing. Running locally means no provider policy sits between you and the model, and your writing stays on your machine.")
CLOUD_NOTE = ("Adult mode uses the provider you selected. Cloud providers apply their own content policies and may decline adult fiction; Jiv shows that reply as-is and "
              "does not retry, rephrase around it or switch models. A local model is the better fit for this.")

def recommend_models(mem_gb=None):
    """Tiers by name. mem_gb = usable GPU/unified memory (None = show all). Marks the tier that fits."""
    out = []
    fit_tier = None
    if mem_gb is not None:
        for t in RECOMMENDED:
            if t["min_gb"] <= float(mem_gb): fit_tier = t["tier"]
    for t in RECOMMENDED:
        out.append({"tier": t["tier"], "fits": (t["tier"] == fit_tier) if mem_gb is not None else None, "models": [dict(m) for m in t["models"]]})
    return {"tiers": out, "note": RECOMMEND_NOTE, "cloud_note": CLOUD_NOTE, "mem_gb": mem_gb}

# ---------------------------------------------------------------- story store (setup + running summary per conversation)
class StoryStore:
    def __init__(self, path): self.path = Path(path)
    def _load(self):
        try: return json.loads(self.path.read_text("utf-8"))
        except Exception: return {}
    def _save(self, d): self.path.write_text(json.dumps(d, indent=1, ensure_ascii=False), "utf-8")
    def get(self, cid): return self._load().get(cid)
    def put(self, cid, setup, summary=""):
        d = self._load(); d[cid] = {"setup": normalize_setup(setup), "summary": summary, "updated": time.time()}; self._save(d); return d[cid]
    def set_summary(self, cid, summary):
        d = self._load()
        if cid in d: d[cid]["summary"] = summary[:1200]; d[cid]["updated"] = time.time(); self._save(d)
    def delete(self, cid):
        d = self._load()
        if cid in d: d.pop(cid); self._save(d)

def enabled(cfg):
    """Adult mode is on only when it was switched on through the confirmation endpoint."""
    return bool(cfg.get("adult_mode")) and bool(cfg.get("adult_confirmed"))
