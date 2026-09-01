# -*- coding: utf-8 -*-
"""Download missing original FCStd files (resumable, parallel)."""
import json
import os
import subprocess
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UA = "CelidusAI-Learner/1.0"


def fetch(item):
    part, m = item
    if not m.get("needs_download"):
        return None
    if os.path.exists(m["file"]) and os.path.getsize(m["file"]) > 0:
        return (part, True, "cached")
    url = ("https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/master/"
           + urllib.parse.quote(m["lib_path"]))
    tmp = m["file"] + ".tmp"
    try:
        r = subprocess.run(
            ["curl", "-sS", "--max-time", "180", "-A", UA, "-o", tmp, url],
            capture_output=True, timeout=200)
        if r.returncode == 0 and os.path.exists(tmp) and \
                os.path.getsize(tmp) > 0:
            os.replace(tmp, m["file"])
            return (part, True, "downloaded")
        if os.path.exists(tmp):
            os.remove(tmp)
        return (part, False, "curl rc=%d" % r.returncode)
    except Exception as e:  # noqa: BLE001
        if os.path.exists(tmp):
            os.remove(tmp)
        return (part, False, str(e)[:80])


def main():
    mapping = json.load(open(os.path.join(ROOT, "data", "audit",
                                          "part_file_map.json"),
                             encoding="utf-8"))
    need = [(p, m) for p, m in mapping.items() if m.get("needs_download")]
    print("to fetch:", len(need))
    ok = fail = 0
    with ThreadPoolExecutor(max_workers=6) as ex:
        for part, good, msg in ex.map(fetch, need):
            if good:
                ok += 1
            else:
                fail += 1
                print("FAIL", part, msg)
    print("ok:", ok, "fail:", fail)


if __name__ == "__main__":
    main()
