# -*- coding: utf-8 -*-
"""Learn design patterns from the FreeCAD community parts library
(https://github.com/FreeCAD/FreeCAD-library) in the background.

The library repo is ~5.8 GB, so we never clone it. Instead:

1. A one-time GitHub API fetch gives the full file tree (3,201 .FCStd
   parts, ~900 MB total, median 11 KB) - already saved as fclib_tree.json.
2. Parts are downloaded one-by-one from raw.githubusercontent.com, parsed
   with the same .FCStd parser used for FreeCAD's built-in examples, and
   recorded into memory with a category + keywords derived from their path
   (e.g. "Architectural Parts/Bathroom/Cabinet.FCStd" -> category
   "Architectural Parts", keywords [bathroom, cabinet, sink]).
3. Learning runs in resumable, capped rounds (never blocking the server),
   is idempotent per part (content hash), and writes files under a safe
   local dir keyed by blob sha (never trusting the remote path).

Pure stdlib (urllib) so the server can learn without FreeCAD installed.
"""

import json
import os
import re
import subprocess
import time
import urllib.parse
import urllib.request

import example_learning

RAW_BASE = "https://raw.githubusercontent.com/FreeCAD/FreeCAD-library/master/"
USER_AGENT = "CelidusAI-Learner/1.0"


def load_library_parts(tree_path=None):
    """All .FCStd parts from the saved GitHub tree JSON.

    Returns [{"path", "size", "sha", "url"}] sorted by path. Returns []
    when the tree file is missing (learning simply never starts)."""
    if tree_path is None:
        tree_path = os.environ.get("CELIDUSAI_LIBRARY_TREE", "fclib_tree.json")
    try:
        with open(tree_path, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return []
    parts = []
    for e in data.get("tree") or []:
        path = e.get("path") or ""
        if e.get("type") != "blob" or not path.lower().endswith(".fcstd"):
            continue
        parts.append({
            "path": path,
            "size": e.get("size", 0),
            "sha": e.get("sha", ""),
            "url": RAW_BASE + urllib.parse.quote(path),
        })
    parts.sort(key=lambda p: p["path"])
    return parts


def _fetch(url, opener=None, timeout=60):
    """Fetch a URL's bytes. Primary path is urllib (testable via a custom
    opener); if urllib fails (e.g. GitHub's edge resets Python 3.14 TLS
    handshakes while curl works fine) we fall back to curl via subprocess."""
    try:
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        if opener is not None:
            resp = opener.open(req, timeout=timeout)
        else:
            resp = urllib.request.urlopen(req, timeout=timeout)
        try:
            return resp.read()
        finally:
            try:
                resp.close()
            except Exception:  # noqa: BLE001
                pass
    except Exception as urllib_err:  # noqa: BLE001 - fall back to curl
        if opener is not None:
            raise  # tests inject an opener; don't hide their failures
        try:
            proc = subprocess.run(
                ["curl", "-sS", "--max-time", str(timeout), "-A", USER_AGENT,
                 "-o", "-", url],
                capture_output=True, timeout=timeout + 15)
            if proc.returncode != 0:
                raise urllib_err
            return proc.stdout
        except Exception:  # noqa: BLE001 - both paths failed
            raise urllib_err


def download_part(part, dest_dir, opener=None):
    """Download one part to ``dest_dir/<sha>.FCStd`` (sha key keeps the
    remote path from ever touching the filesystem). Returns the local path
    or None on failure."""
    sha = part.get("sha") or ""
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,64}", sha):
        return None
    os.makedirs(dest_dir, exist_ok=True)
    local = os.path.join(dest_dir, sha + ".FCStd")
    try:
        data = _fetch(part["url"], opener=opener)
        tmp = local + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, local)
        return local
    except Exception:  # noqa: BLE001 - network hiccup, skip this part
        try:
            if os.path.exists(local + ".tmp"):
                os.remove(local + ".tmp")
        except OSError:
            pass
        return None


def learn_one(memory, path, h, summary, category=None, keywords=None):
    """Record one learned part (mirrors the built-in-example flow, tagged
    'FreeCAD library:' so startup mining can tell the two apart)."""
    memory.record_example(path, h, summary["recipe"], summary["dims"],
                          category=category, keywords=keywords)
    memory.record_build_seq(
        summary["recipe"],
        prompt="FreeCAD library: %s" % path,
        recipe=summary["steps"])
    memory.upsert_pattern(
        "|".join(summary["recipe"]), path,
        json.dumps(summary["steps"]), "")


def learn_round(memory, parts, dest_dir, batch=20, opener=None,
                progress=None, poll=None):
    """Learn parts in one resumable round.

    Returns {"learned", "skipped", "errors", "stopped", "consumed"}.
    ``consumed`` = how many parts were examined, so the caller can advance
    its scan index (skips and errors advance the position without counting
    against the ``batch`` download budget). ``progress(part)`` is called
    before each part (for UI state); ``poll()`` returning False aborts the
    round (server shutting down). Already-learned parts (same path + content
    hash) are skipped with no download, so restarts waste nothing."""
    result = {"learned": 0, "skipped": 0, "errors": 0, "stopped": False,
              "consumed": 0}
    downloads = 0
    for part in parts:
        if poll is not None and not poll():
            result["stopped"] = True
            break
        if downloads >= batch:
            break
        result["consumed"] += 1
        path = part["path"]
        if progress is not None:
            progress(part)
        # The git blob sha IS a content hash, so a part already learned with
        # this sha needs no download at all (resumable across restarts).
        h = part["sha"] or ""
        if not h:
            result["errors"] += 1
            continue
        try:
            if memory.has_example(path, h):
                result["skipped"] += 1
                continue
        except Exception:  # noqa: BLE001
            pass
        downloads += 1
        local = download_part(part, dest_dir, opener=opener)
        if not local:
            result["errors"] += 1
            continue
        try:
            summary = example_learning.extract_example(local)
            if not summary["recipe"]:
                result["skipped"] += 1  # unparseable/empty part
                continue
            learn_one(memory, path, h, summary,
                      category=example_learning.category_from_path(path),
                      keywords=example_learning.keywords_from_path(path))
            result["learned"] += 1
        except Exception:  # noqa: BLE001 - bad file, skip it
            result["errors"] += 1
            continue
        finally:
            try:
                os.remove(local)  # keep only what memory needs, not 900 MB
            except OSError:
                pass
        time.sleep(0.1)  # be polite to the host
    return result
