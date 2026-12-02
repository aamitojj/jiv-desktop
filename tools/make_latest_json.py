"""Write latest.json - the optional release manifest Jiv uses when the GitHub API is rate-limited or blocked.
Publish it as a release asset of EVERY release (the stable 'releases/latest/download/latest.json' URL then always works).

  python tools/make_latest_json.py --tag v1.8.1 --package jiv-1.8.1-all-in-one.jivupdate --installer JivSetup.exe \
      --notes-file notes.md --repo aamitojj/jiv-desktop --min-version 1.5.1 -o latest.json [--prerelease]

sha256 and size are computed from the real files, so run it on the exact files you upload."""
import argparse, hashlib, json, time
from pathlib import Path

def entry(path, repo, tag):
    p = Path(path); data = p.read_bytes()
    return {"name": p.name, "url": f"https://github.com/{repo}/releases/download/{tag}/{p.name}", "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--tag", required=True); ap.add_argument("--repo", default="aamitojj/jiv-desktop")
    ap.add_argument("--package"); ap.add_argument("--installer"); ap.add_argument("--notes-file"); ap.add_argument("--min-version", default="")
    ap.add_argument("--prerelease", action="store_true"); ap.add_argument("-o", "--out", default="latest.json")
    a = ap.parse_args()
    out = {"schema": 1, "version": a.tag.lstrip("vV"), "tag": a.tag, "prerelease": a.prerelease,
           "published": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "min_version": a.min_version,
           "url": f"https://github.com/{a.repo}/releases/tag/{a.tag}",
           "notes": Path(a.notes_file).read_text("utf-8") if a.notes_file else ""}
    if a.package: out["package"] = entry(a.package, a.repo, a.tag)
    if a.installer: out["installer"] = entry(a.installer, a.repo, a.tag)
    Path(a.out).write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", "utf-8"); print("wrote", a.out)

if __name__ == "__main__": main()
