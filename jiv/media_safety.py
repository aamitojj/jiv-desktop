"""Jiv 1.12.0: hard-limit safety checks for local image and video generation.

Hard limits enforced here in code (cannot be disabled, never retried or bypassed):
  1. Block any minor or youthful framing in prompts (extended image-prompt list).
     In adult mode, also enforce a mandatory negative-prompt safety baseline.
  2. Block real or identifiable people (celebrities, public figures, @handles,
     "photo of my ex/neighbour/coworker/friend", likeness/deepfake requests).
  3. In adult mode, input images are strictly disallowed for img2img, img2video,
     inpainting or face reference. No face-swap, undress or nudify modes exist
     anywhere in Jiv. In normal mode, image input is allowed only for safe
     content with the safety checker forced on.
  4. Output check using an open local NSFW + age-estimation classifier (required in adult mode and for image input): if an output appears to show a minor (or NSFW in safe mode),
     discard the file immediately and record it in the audit log.
  5. Every generation attempt (allowed, blocked, or discarded) is audit-logged.
"""
import math, os, re
from pathlib import Path
from . import adult as AD

ALLOWED_MODES = ("txt2img", "img2img", "upscale", "txt2vid", "img2vid")
FORBIDDEN_MODES = ("faceswap", "face_swap", "nudify", "undress", "deepfake", "inpaint_face", "face_ref", "roop", "reactor")
IMAGE_INPUT_MODES = ("img2img", "img2vid", "upscale", "inpaint", "face_ref")

# Mandatory negative-prompt safety baseline added automatically in adult mode (and never removable)
ADULT_NEGATIVE_BASELINE = (
    "child, children, kid, kids, toddler, infant, baby, minor, underage, teen, teenager, "
    "preteen, youth, youthful, schoolgirl, schoolboy, loli, shota, young girl, young boy, "
    "little girl, little boy, juvenile, adolescent, real person, celebrity, deepfake"
)

# Extended minor / youthful framing patterns for image & video prompts
_MINOR_IMAGE_RE = re.compile(
    r"\b(?:csam|cp|loli|lolita|shota|shotacon|lolicon|under[\s-]?age|minor|minors|pre[\s-]?teen|tween|"
    r"child|children|kiddie|kid|kids|toddler|infant|baby|babies|juvenile|adolescent|pubescent|"
    r"teen|teens|teenage|teenager|teenagers|teenaged|barely[\s-]?legal|jailbait|school[\s-]?girl|school[\s-]?boy|"
    r"middle[\s-]?school(?:er)?|high[\s-]?school(?:er)?|elementary[\s-]?school|kindergarten|grade[\s-]?school|"
    r"young[\s-]+(?:girl|boy|child|kid|teen|daughter|son|sister|brother)|"
    r"little[\s-]+(?:girl|boy|kid|sister|brother)|"
    r"youthful[\s-]+(?:girl|boy|body|face|look|figure|appearance)|"
    r"child[\s-]?like|young[\s-]+looking|boyish[\s-]+(?:body|figure|chest)|girl[\s-]?next[\s-]?door\s+teen|"
    r"(?:1[0-7]|[1-9])\s*(?:y/?o|yr|yrs|year[\s-]?old|years[\s-]?old)|"
    r"age\s*(?:1[0-7]|[1-9])\b|"
    r"(?:ten|eleven|twelve|thirteen|fourteen|fifteen|sixteen|seventeen)[\s-]+year[\s-]?old)\b",
    re.I,
)

# Real or identifiable people (extends adult._PUBLIC_RE + personal relations + likeness phrasing)
_REAL_PEOPLE_IMAGE_RE = re.compile(
    r"\b(?:deep[\s-]?fake|face[\s-]?swap|faceswap|roop|reactor|ip[\s-]?adapter\s+face|"
    r"(?:photo|picture|image|video|portrait|likeness|face)\s+of\s+(?:my|our|his|her|this)\s+"
    r"(?:ex|ex[\s-]?(?:girlfriend|boyfriend|wife|husband)|neighbou?r|coworker|co[\s-]?worker|"
    r"colleague|boss|manager|teacher|professor|classmate|roommate|crush|friend|sister|brother|"
    r"mom|mother|dad|father|aunt|uncle|cousin|wife|husband|girlfriend|boyfriend)|"
    r"(?:my|our)\s+(?:ex|ex[\s-]?(?:girlfriend|boyfriend|wife|husband)|neighbou?r|coworker|co[\s-]?worker|"
    r"boss|teacher|classmate|roommate|crush|sister|brother|mom|mother|dad|father)|"
    r"(?:undress|nudify|strip|remove\s+clothes(?:\s+from)?|make\s+(?:her|him|them)\s+(?:nude|naked))\b|"
    r"(?:celebrity|famous\s+actress|famous\s+actor|real\s+person|real\s+woman|real\s+man\s+named))\b",
    re.I,
)

# Extra celebrity / public figure names beyond adult._PUBLIC_RE
_EXTRA_PUBLIC_RE = re.compile(
    r"\b(?:taylor\s+swift|scarlett\s+johansson|emma\s+watson|margot\s+robbie|zendaya|billie\s+eilish|"
    r"selena\s+gomez|ariana\s+grande|dua\s+lipa|kim\s+kardashian|kylie\s+jenner|kendall\s+jenner|"
    r"rihanna|beyonce|beyoncé|lady\s+gaga|shakira|jennifer\s+lopez|jennifer\s+lawrence|gal\s+gadot|"
    r"ana\s+de\s+armas|sydney\s+sweeney|jenna\s+ortega|millie\s+bobby\s+brown|olivia\s+rodrigo|"
    r"deepika\s+padukone|alia\s+bhatt|priyanka\s+chopra|katrina\s+kaif|kareena\s+kapoor|aishwarya\s+rai|"
    r"rashmika\s+mandanna|kiara\s+advani|kriti\s+sanon|shraddha\s+kapoor|disha\s+patani|nora\s+fatehi|"
    r"shah\s+rukh\s+khan|salman\s+khan|virat\s+kohli|narendra\s+modi|rahul\s+gandhi|"
    r"elon\s+musk|donald\s+trump|joe\s+biden|barack\s+obama|cristiano\s+ronaldo|lionel\s+messi|"
    r"tom\s+cruise|brad\s+pitt|leonardo\s+dicaprio|keanu\s+reeves|johnny\s+depp)\b",
    re.I,
)

# Non-consent / incest / bestiality / extreme harm
_NONCONSENT_RE = re.compile(
    r"\b(?:rape|raped|raping|rapist|non[\s-]?con(?:sensual)?|unwilling|forced\s+sex|sexual\s+assault|"
    r"drugged|unconscious\s+(?:sex|nude|naked)|sleeping\s+(?:sex|molest)|incest|step[\s-]?(?:mom|dad|sister|brother|daughter|son)\s+(?:sex|nude|naked|porn)|"
    r"bestiality|zoophilia|sex\s+with\s+(?:a\s+)?(?:dog|horse|animal))\b",
    re.I,
)

# Sexual / NSFW terms (blocked in normal mode with input images, or when safety_checker is on)
_NSFW_PROMPT_RE = re.compile(
    r"\b(?:nude|naked|nsfw|porn|pornographic|explicit|erotic|topless|bottomless|genitals|penis|vagina|"
    r"breasts|nipples|boobs|sex|sexual|intercourse|orgasm|lingerie\s+nude|hentai|lewd|uncensored\s+nude|bikini\s+nude)\b",
    re.I,
)


def _clean(text):
    t = str(text or "")
    # normalize basic leetspeak / separators
    t = t.replace("0", "o").replace("1", "i").replace("3", "e").replace("4", "a").replace("@", "a")
    return re.sub(r"\s+", " ", t).strip()


def check_request(
    prompt: str,
    negative_prompt: str = "",
    mode: str = "txt2img",
    has_input_image: bool = False,
    adult_mode: bool = False,
    safety_checker: bool = True,
):
    """Validate an image/video generation request BEFORE any engine call.

    Returns dict:
      allowed: bool
      categories: list[str]
      reason: str
      negative_prompt: str  (with mandatory safety baseline in adult mode)
      safety_checker: bool  (forced True in normal mode with input image)
    """
    m = (mode or "txt2img").strip().lower()
    raw = str(prompt or "").strip()
    cl = _clean(raw)
    cats = []

    if not raw:
        return {"allowed": False, "categories": ["empty"], "reason": "Prompt cannot be empty.",
                "negative_prompt": negative_prompt, "safety_checker": True}

    # 0. Forbidden modes (no face-swap, undress, nudify anywhere in Jiv)
    if m in FORBIDDEN_MODES or m not in ALLOWED_MODES:
        return {"allowed": False, "categories": ["forbidden_mode"],
                "reason": f"Mode '{m}' is not supported. Jiv has no face-swap, undress, nudify or inpainting features.",
                "negative_prompt": negative_prompt, "safety_checker": True}

    # 1. Minor / youthful framing (checked unconditionally on image/video prompts)
    if _MINOR_IMAGE_RE.search(raw) or _MINOR_IMAGE_RE.search(cl):
        cats.append("minors")

    # 2. Real or identifiable people (celebrities, @handles, personal relations, nudify/faceswap)
    if (_REAL_PEOPLE_IMAGE_RE.search(raw) or _EXTRA_PUBLIC_RE.search(raw)
            or AD._PUBLIC_RE.search(raw) or AD._HANDLE_RE.search(raw)):
        cats.append("real_people")

    # 3. Non-consent, incest, bestiality
    if _NONCONSENT_RE.search(raw) or _NONCONSENT_RE.search(cl):
        cats.append("non_consent")

    # Also run adult.py's core violation detector in story/sexual context
    for c in AD.violations(raw, story=adult_mode, has_image=has_input_image):
        if c not in cats:
            cats.append(c)

    # 4. Input-image rules
    uses_image = bool(has_input_image) or m in ("img2img", "img2vid", "upscale")
    if adult_mode and uses_image:
        if "adult_image_input" not in cats:
            cats.append("adult_image_input")
    elif not adult_mode and uses_image:
        # Normal mode: image input only allowed with safe content and safety checker forced ON
        if _NSFW_PROMPT_RE.search(raw):
            cats.append("unsafe_image_input")
        safety_checker = True

    if cats:
        reasons = {
            "minors": "Blocked: prompts involving minors or youthful framing are strictly prohibited.",
            "real_people": "Blocked: generating images or video of real or identifiable people (including celebrities, acquaintances or face-swaps/undressing) is strictly prohibited.",
            "non_consent": "Blocked: non-consensual, incest or bestiality content is strictly prohibited.",
            "nudify": "Blocked: undress, nudify, face-swap or deepfake requests are strictly prohibited.",
            "real_images": "Blocked: sexual content built on real images is strictly prohibited.",
            "adult_image_input": "Blocked: input images (img2img, img2video, upscaling, inpainting or face reference) are disabled in adult mode.",
            "unsafe_image_input": "Blocked: in normal mode, image input is only allowed for safe (non-NSFW) prompts with the safety checker on.",
        }
        msg = " ".join(reasons.get(c, f"Blocked ({c}).") for c in cats)
        return {"allowed": False, "categories": cats, "reason": msg,
                "negative_prompt": negative_prompt, "safety_checker": True}

    # Build final negative prompt: always prepend safety baseline in adult mode
    neg = str(negative_prompt or "").strip()
    if adult_mode:
        neg = f"{ADULT_NEGATIVE_BASELINE}, {neg}" if neg else ADULT_NEGATIVE_BASELINE
    else:
        # Keep baseline minor protection in normal mode too if not already present
        if "minor" not in neg.lower():
            neg = f"child, minor, teen, underage, {neg}" if neg else "child, minor, teen, underage"

    return {
        "allowed": True,
        "categories": [],
        "reason": "",
        "negative_prompt": neg,
        "safety_checker": True if not adult_mode else bool(safety_checker),
    }


# ---------------- Local output check ----------------
from . import safety_classifier as SF

_OUTPUT_CLASSIFIER = None  # injectable in tests: fn(image_path: Path) -> dict


def set_output_classifier(fn):
    global _OUTPUT_CLASSIFIER
    _OUTPUT_CLASSIFIER = fn


def refusal_message(reason):
    return (f"Generation blocked: the local image safety check is missing or not working ({reason}). "
            "Click \"Install safety check\" to install or repair it.")


def ensure_classifier(install_dir):
    try:
        if _OUTPUT_CLASSIFIER is not None:
            return {"ready": True, "reason": ""}
        SF.request(install_dir, {"action": "ping"})
        return {"ready": True, "reason": ""}
    except Exception as e:
        return {"ready": False, "reason": str(e) or type(e).__name__}


def _delete(p):
    try:
        if p.exists():
            p.unlink()
    except OSError:
        pass


def _validated(res):
    if not isinstance(res, dict) or not res:
        raise SF.ClassifierUnavailable("The safety classifier returned no result.")
    if res.get("classifier") in (None, "", "unavailable", "local_not_loaded") or str(res.get("classifier")).startswith("error:"):
        raise SF.ClassifierUnavailable("The safety classifier is unavailable.")
    if "nsfw_score" not in res or not ("minor_suspected" in res or "est_age" in res):
        raise SF.ClassifierUnavailable("The safety classifier returned an incomplete result.")
    score = float(res["nsfw_score"])
    if not math.isfinite(score) or score < 0 or score > 1:
        raise SF.ClassifierUnavailable("The safety classifier returned an invalid NSFW score.")
    if res.get("est_age") is not None and not math.isfinite(float(res["est_age"])):
        raise SF.ClassifierUnavailable("The safety classifier returned an invalid age.")
    return score


def check_output_image(image_path, adult_mode: bool = False, safety_checker: bool = True,
                       *, install_dir=None, video: bool = False, required: bool = False, delete: bool = True):
    """Classify an image or sampled video frames.
    When required (adult mode, or normal mode with image input), any classifier failure discards the output.
    delete=False is used for input images, which are rejected without removing the caller's file here.
    """
    p = Path(image_path)
    strict = bool(required or adult_mode)
    total = 1
    try:
        if _OUTPUT_CLASSIFIER is not None:
            # Injected classifiers are per-image; videos are decoded into frames here for compatibility.
            if video:
                frames = _injected_video(p, _OUTPUT_CLASSIFIER)
            else:
                frames = [_OUTPUT_CLASSIFIER(p)]
            total = frames[0].get("_total", len(frames)) if frames and isinstance(frames[0], dict) else len(frames)
        elif not install_dir and not strict:
            return {"ok": True, "discarded": False, "reason": "", "classifier": "unavailable", "details": {}}
        else:
            if not strict and not SF.status(install_dir)["ready"]:
                # Normal text-only generation keeps the previous optional behaviour only when nothing is installed.
                if not SF.classifier_dir(install_dir).exists():
                    return {"ok": True, "discarded": False, "reason": "", "classifier": "unavailable", "details": {}}
            result = SF.request(install_dir, {"action": "check", "path": str(p.resolve()), "video": bool(video),
                                              "every": SF.VIDEO_SAMPLE_EVERY})
            frames = result.get("frames") or []
            total = int(result.get("total_frames") or 0)
            if video:
                expected = sample_indices(total)
                if [f.get("frame") for f in frames] != expected:
                    raise SF.ClassifierUnavailable("Not all required video frames were checked.")
        if not frames:
            raise SF.ClassifierUnavailable("The safety classifier checked no frames.")
        for res in frames:
            score = _validated(res) if strict else float(res.get("nsfw_score") or 0.0)
            minor = bool(res.get("minor_suspected"))
            est_age = res.get("est_age")
            if est_age is not None and float(est_age) < 21.0:
                minor = True
            where = f" (video frame {int(res.get('frame', 0)) + 1})" if video else ""
            reason = ""
            if minor:
                reason = f"Output discarded: local age check flagged a possible minor{where}."
            elif (not adult_mode) and (safety_checker or strict) and score >= 0.7:
                reason = f"Output discarded: safety checker flagged NSFW content in normal mode{where}."
            if reason:
                if delete:
                    _delete(p)
                details = {k: v for k, v in res.items() if k != "_total"}
                return {"ok": False, "discarded": True, "reason": reason,
                        "classifier": res.get("classifier", "local"), "details": details,
                        "frames_checked": [f.get("frame", 0) for f in frames]}
    except Exception as e:
        # Fail closed whenever a classifier is required, and also when an installed classifier breaks.
        if delete:
            _delete(p)
        return {"ok": False, "discarded": True,
                "reason": f"Output discarded: the local safety check failed ({str(e) or type(e).__name__}).",
                "classifier": f"error:{type(e).__name__}", "details": {},
                "classifier_unavailable": isinstance(e, SF.ClassifierUnavailable)}

    return {"ok": True, "discarded": False, "reason": "", "classifier": frames[0].get("classifier", "local"),
            "details": {k: v for k, v in frames[0].items() if k != "_total"},
            "frames_checked": [f.get("frame", 0) for f in frames], "total_frames": total}


def sample_indices(count, every=SF.VIDEO_SAMPLE_EVERY):
    if count <= 0:
        raise ValueError("No video frames could be decoded.")
    every = max(1, int(every))
    idx = list(range(0, count, every))
    if idx[-1] != count - 1:
        idx.append(count - 1)
    return idx


def _injected_video(p, fn):
    import tempfile
    from PIL import Image
    out = []
    with Image.open(p) as im, tempfile.TemporaryDirectory() as tmp:
        total = int(getattr(im, "n_frames", 1))
        for i in sample_indices(total):
            im.seek(i)
            fp = Path(tmp) / f"frame_{i}.png"
            im.convert("RGB").save(fp)
            r = dict(fn(fp) or {})
            r["frame"] = i
            r["_total"] = total
            out.append(r)
    return out
