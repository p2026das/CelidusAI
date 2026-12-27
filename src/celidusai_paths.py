# -*- coding: utf-8 -*-
"""Portable FreeCAD discovery helpers so a fresh clone runs on any machine.

Machine-specific locations can always be supplied with FREECAD_EXE,
FREECAD_PYTHON, or CELIDUSAI_EXAMPLES_DIR. Otherwise common install
locations and PATH entries are checked for the host platform.
"""

import glob
import os
import shutil
import string
import sys

_WIN = sys.platform.startswith("win")


def _win_freecad_glob(base):
    patterns = (
        os.path.join(base, "FreeCAD*", "bin", "FreeCAD.exe"),
        os.path.join(base, "FreeCAD*", "*", "bin", "FreeCAD.exe"),
        os.path.join(base, "Programs", "FreeCAD*", "bin", "FreeCAD.exe"),
    )
    found = []
    for pattern in patterns:
        found.extend(sorted(glob.glob(pattern)))
    return found


def repo_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _freecad_exe_candidates():
    out = []
    env = os.environ.get("FREECAD_EXE")
    if env:
        out.append(env)
    if _WIN:
        for var in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
            base = os.environ.get(var)
            if base:
                out.extend(_win_freecad_glob(base))
        for letter in string.ascii_uppercase:
            drive = "%s:\\" % letter
            if os.path.isdir(drive):
                out.extend(_win_freecad_glob(drive))
    elif sys.platform == "darwin":
        out.extend([
            "/Applications/FreeCAD.app/Contents/MacOS/FreeCAD",
            os.path.expanduser(
                "~/Applications/FreeCAD.app/Contents/MacOS/FreeCAD"),
        ])
    else:
        for name in ("FreeCAD", "freecad"):
            found = shutil.which(name)
            if found:
                out.append(found)
    return out


def find_freecad_exe():
    for path in _freecad_exe_candidates():
        if path and os.path.isfile(path):
            return path
    return None


def _freecad_python_candidates():
    out = []
    env = os.environ.get("FREECAD_PYTHON")
    if env:
        out.append(env)
    exe = find_freecad_exe()
    if exe:
        bin_dir = os.path.dirname(exe)
        names = ("python.exe", "FreeCADCmd.exe", "python") if _WIN else (
            "python", "python3", "FreeCADCmd", "freecadcmd")
        out.extend(os.path.join(bin_dir, name) for name in names)
        if sys.platform == "darwin":
            resources = os.path.join(os.path.dirname(bin_dir), "Resources", "bin")
            out.extend(os.path.join(resources, name) for name in ("python", "python3"))
    if not _WIN:
        for name in ("freecadcmd", "FreeCADCmd"):
            found = shutil.which(name)
            if found:
                out.append(found)
    return out


def find_freecad_python():
    for path in _freecad_python_candidates():
        if path and os.path.isfile(path):
            return path
    return None


def candidate_paths():
    """Executable/python hints for callers that search near FreeCAD binaries."""
    return _freecad_exe_candidates() + _freecad_python_candidates()


def find_freecad_examples_dir():
    env = os.environ.get("CELIDUSAI_EXAMPLES_DIR")
    if env and os.path.isdir(env):
        return env
    hints = candidate_paths()
    for hint in hints:
        if not hint:
            continue
        root = os.path.dirname(os.path.dirname(hint))
        for rel in (
            ("data", "examples"),
            ("share", "FreeCAD", "data", "examples"),
            ("share", "freecad", "data", "examples"),
        ):
            cand = os.path.join(root, *rel)
            if os.path.isdir(cand):
                return cand
    return None
