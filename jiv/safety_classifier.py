"""Jiv 1.12.1: managed local NSFW and age-estimation classifier."""
import atexit, json, os, queue, subprocess, sys, threading
from pathlib import Path

COMPONENT = "safety_classifier"
VIDEO_SAMPLE_EVERY = 5
MANIFEST = {'nsfw': [{'file': 'config.json',
           'url': 'https://huggingface.co/Falconsai/nsfw_image_detection/resolve/96cb0d0342c7afb80cab76ecc58b265fa44da256/config.json',
           'size': 724,
           'sha256': 'cd8c0a19566f199b5c64da402f1d6a9daf80d094fe6536befb060a2cc59449c2'},
          {'file': 'preprocessor_config.json',
           'url': 'https://huggingface.co/Falconsai/nsfw_image_detection/resolve/96cb0d0342c7afb80cab76ecc58b265fa44da256/preprocessor_config.json',
           'size': 325,
           'sha256': 'a34861a24e781942424ad790b82bc99348404a2e64ea882de88c40905851698d'},
          {'file': 'model.safetensors',
           'url': 'https://huggingface.co/Falconsai/nsfw_image_detection/resolve/96cb0d0342c7afb80cab76ecc58b265fa44da256/model.safetensors',
           'size': 343223968,
           'sha256': '97b2ce64ec146884b37f98ee7944ca4891aa72f6827dc0cb10684a1cbecd5830'}],
 'age': [{'file': 'config.json',
          'url': 'https://huggingface.co/dima806/fairface_age_image_detection/resolve/4e02ab8057ea7fd74b1670940995c5dfda3e6ec0/config.json',
          'size': 967,
          'sha256': '1ce878a77395b4a6a4da291a09b2b627d7d9b31bbe3be1fb1a37ad4d63f1a7e2'},
         {'file': 'preprocessor_config.json',
          'url': 'https://huggingface.co/dima806/fairface_age_image_detection/resolve/4e02ab8057ea7fd74b1670940995c5dfda3e6ec0/preprocessor_config.json',
          'size': 351,
          'sha256': '445c77049d082004aa07593344d5e1f521f1198228bf586196f70ce7ae021414'},
         {'file': 'model.safetensors',
          'url': 'https://huggingface.co/dima806/fairface_age_image_detection/resolve/4e02ab8057ea7fd74b1670940995c5dfda3e6ec0/model.safetensors',
          'size': 343245508,
          'sha256': '1265d8e5a8a363a615898be873c224aebc6f310654bf23b1745da0975a7b7555'}],
 'face': [{'file': 'face_detection_yunet_2023mar.onnx',
           'url': 'https://media.githubusercontent.com/media/opencv/opencv_zoo/48b10fa505aeb51fbd127fc60a5c660040e823b7/models/face_detection_yunet/face_detection_yunet_2023mar.onnx',
           'size': 232589,
           'sha256': '8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4'}]}

class ClassifierUnavailable(RuntimeError):
    pass


def classifier_dir(install_dir):
    return Path(install_dir) / "ComfyUI" / "jiv-safety"


def comfy_python(install_dir):
    py = _local_comfy_python(install_dir)
    if py:
        return py
    from .drives import other_media_dirs
    for other in other_media_dirs(install_dir):
        py = _local_comfy_python(other)
        if py:
            return py
    return None


def _local_comfy_python(install_dir):
    root = Path(install_dir) / "ComfyUI"
    for c in (root / "python_embeded" / "python.exe", root / "python_embedded" / "python.exe",
              root / ".venv" / "Scripts" / "python.exe", root / ".venv" / "bin" / "python",
              root / "venv" / "Scripts" / "python.exe", root / "venv" / "bin" / "python",
              root / "ComfyUI" / "python_embeded" / "python.exe"):
        if c.exists():
            return str(c)
    return None


def _classifier_location(install_dir):
    """Use the classifier in this folder, or reuse a ready one from a previous folder if this folder has none."""
    if not install_dir:
        return install_dir
    if classifier_dir(install_dir).exists():
        return install_dir
    from .drives import other_media_dirs
    for other in other_media_dirs(install_dir):
        if classifier_dir(other).exists() and _status_local(other)["ready"]:
            return other
    return install_dir


def status(install_dir):
    return _status_local(_classifier_location(install_dir))


def _status_local(install_dir):
    """Fast file-level status. ensure() additionally loads and exercises the models."""
    if not install_dir:
        return {"ready": False, "reason": "The local safety classifier is not installed."}
    d = classifier_dir(install_dir)
    py = comfy_python(install_dir)
    if not py:
        return {"ready": False, "reason": "ComfyUI's Python environment for the safety classifier is missing."}
    for group, files in MANIFEST.items():
        for f in files:
            p = d / group / f["file"]
            if not p.is_file() or p.stat().st_size != f["size"]:
                return {"ready": False, "reason": f"Safety classifier file is missing or damaged: {group}/{f['file']}."}
    try:
        marker = json.loads((d / "installed.json").read_text("utf-8"))
        manifest = json.loads((d / "manifest.json").read_text("utf-8"))
        if marker.get("version") != 1 or manifest != MANIFEST:
            raise ValueError("invalid manifest")
    except Exception:
        return {"ready": False, "reason": "The local safety classifier installation is incomplete."}
    with _LOCK:
        broken = _BROKEN.get(str(d))
    if broken:
        return {"ready": False, "reason": broken}
    return {"ready": True, "reason": ""}


_LOCK = threading.RLock()
_WORKER = None
_BROKEN: dict[str, str] = {}


def _stop():
    global _WORKER
    w, _WORKER = _WORKER, None
    if w:
        p = w["proc"]
        try:
            if p.stdin:
                p.stdin.close()
        except Exception:
            pass
        try:
            if p.poll() is None:
                p.terminate()
                try:
                    p.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    p.kill()
                    p.wait(timeout=2)
        except Exception:
            pass
        for s in (p.stdout, p.stderr):
            try:
                s.close()
            except Exception:
                pass


def reset(install_dir=None):
    with _LOCK:
        _stop()
        if install_dir is None:
            _BROKEN.clear()
        else:
            _BROKEN.pop(str(classifier_dir(install_dir)), None)


atexit.register(_stop)


def _signature(d, py):
    paths = [Path(py), d / "installed.json"]
    for group, files in MANIFEST.items():
        paths += [d / group / f["file"] for f in files]
    out = []
    for p in paths:
        st = p.stat()
        out.append((str(p), st.st_size, st.st_mtime_ns))
    return tuple(out)


def _start(d, py, sig):
    global _WORKER
    env = dict(os.environ)
    env.update({"HF_HUB_OFFLINE": "1", "TRANSFORMERS_OFFLINE": "1", "PYTHONIOENCODING": "utf-8"})
    env.pop("PYTHONPATH", None)
    worker = Path(__file__).with_name("safety_worker.py")
    kw = {"creationflags": 0x08000000} if sys.platform == "win32" else {}
    p = subprocess.Popen([py, "-u", str(worker), str(d)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                         stderr=subprocess.PIPE, text=True, encoding="utf-8", errors="replace", bufsize=1, env=env, **kw)
    q = queue.Queue()
    errors = []

    def read_out():
        try:
            for line in p.stdout:
                q.put(line)
        except Exception:
            pass
        q.put(None)

    def read_err():
        try:
            for line in p.stderr:
                errors.append(line.rstrip())
                del errors[:-20]
        except Exception:
            pass

    threading.Thread(target=read_out, daemon=True).start()
    threading.Thread(target=read_err, daemon=True).start()
    _WORKER = {"proc": p, "q": q, "errors": errors, "sig": sig}
    return _WORKER


def _read(w, timeout):
    try:
        line = w["q"].get(timeout=timeout)
    except queue.Empty:
        raise ClassifierUnavailable("The local safety classifier timed out.")
    if line is None:
        detail = w["errors"][-1] if w["errors"] else ""
        raise ClassifierUnavailable("The local safety classifier stopped unexpectedly." + (f" {detail}" if detail else ""))
    try:
        msg = json.loads(line)
    except ValueError:
        raise ClassifierUnavailable("The local safety classifier returned an invalid response.")
    if not msg.get("ok"):
        raise RuntimeError(msg.get("error") or "The local safety classifier failed.")
    return msg


def request(install_dir, payload=None):
    with _LOCK:
        install_dir = _classifier_location(install_dir)
        st = status(install_dir)
        if not st["ready"]:
            raise ClassifierUnavailable(st["reason"])
        d = classifier_dir(install_dir)
        py = comfy_python(install_dir)
        try:
            sig = _signature(d, py)
            if _WORKER and (_WORKER["sig"] != sig or _WORKER["proc"].poll() is not None):
                _stop()
            if not _WORKER:
                w = _start(d, py, sig)
                _read(w, 180)
            if payload is None:
                payload = {"action": "ping"}
            w = _WORKER
            w["proc"].stdin.write(json.dumps(payload) + "\n")
            w["proc"].stdin.flush()
            return _read(w, 300)["result"]
        except ClassifierUnavailable as e:
            _BROKEN[str(d)] = str(e)
            _stop()
            raise
        except OSError as e:
            msg = f"The local safety classifier could not run: {e}"
            _BROKEN[str(d)] = msg
            _stop()
            raise ClassifierUnavailable(msg) from e
        except RuntimeError as e:
            # A single undecodable file is not necessarily a broken classifier.
            # Verify the worker can still run its self-check before keeping it.
            try:
                w = _WORKER
                w["proc"].stdin.write(json.dumps({"action": "ping"}) + "\n")
                w["proc"].stdin.flush()
                _read(w, 30)
            except Exception:
                _BROKEN[str(d)] = f"The local safety classifier is broken: {e}"
                _stop()
                raise ClassifierUnavailable(_BROKEN[str(d)]) from e
            raise
        except KeyError as e:
            _BROKEN[str(d)] = "The local safety classifier returned an invalid response."
            _stop()
            raise ClassifierUnavailable(_BROKEN[str(d)]) from e
