#!/usr/bin/env python3
"""Download only the recordings the kits use, into <folder>/<repository>/files/ (the repositories are listed with git, no checkout).
usage: fetch.py <download folder>"""
import json
import re
import subprocess
import sys
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from kits import KITS

DL = Path(sys.argv[1]).resolve()


def repo_dir(key):
    k = KITS[key]
    return DL / k.get("dir", k["repo"].rsplit("/", 1)[1])


def tree(d, url):
    if not (d / ".git").is_dir():
        subprocess.run(["git", "clone", "-q", "--depth", "1", "--filter=blob:none", "--no-checkout", url, str(d)], check=True)
    return subprocess.run(["git", "-C", str(d), "ls-tree", "-r", "HEAD", "--name-only"],
                          check=True, capture_output=True, text=True).stdout.splitlines()


def pick(files, pattern):
    rx = re.compile(pattern)
    found = [(int((m.groupdict().get("v") or 0)), f) for f in files if (m := rx.search(f))]
    if not found:
        raise SystemExit(f"nothing matches {pattern}")
    top = max(v for v, _ in found)
    return sorted(f for v, f in found if v == top)[0]


def get(job):
    url, dest = job
    if dest.is_file() and dest.stat().st_size:
        return 0
    dest.parent.mkdir(parents=True, exist_ok=True)
    with urllib.request.urlopen(url, timeout=120) as r:
        data = r.read()
    if data.startswith(b"version https://git-lfs"):
        with urllib.request.urlopen(url.replace("raw.githubusercontent.com/", "media.githubusercontent.com/media/"), timeout=120) as r:
            data = r.read()
    dest.write_bytes(data)
    return len(data)


def main():
    DL.mkdir(parents=True, exist_ok=True)
    jobs, plan = {}, {}
    for key, k in KITS.items():
        d = repo_dir(key)
        files = tree(d, k["repo"])
        slug = k["repo"].split("github.com/")[1]
        plan[key] = {}
        for slot, parts in k["slots"].items():
            plan[key][slot] = []
            for pattern, gain in parts:
                f = pick(files, pattern)
                dest = d / "files" / f
                jobs[dest] = f"https://raw.githubusercontent.com/{slug}/HEAD/{urllib.parse.quote(f)}"
                plan[key][slot].append((str(dest.relative_to(DL)), gain))
    with ThreadPoolExecutor(8) as ex:
        got = sum(ex.map(get, [(u, d) for d, u in jobs.items()]))
    (DL / "plan.json").write_text(json.dumps(plan, indent=1))
    print(f"{len(jobs)} files, {got / 1e6:.0f} MB downloaded")


if __name__ == "__main__":
    main()
