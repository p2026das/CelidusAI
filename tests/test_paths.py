# -*- coding: utf-8 -*-
"""Portability helpers must respect environment overrides and repo location."""

import os

from celidusai_paths import (
    find_freecad_examples_dir,
    find_freecad_exe,
    find_freecad_python,
    repo_root,
)


def test_repo_root_points_to_checkout():
    root = repo_root()
    assert os.path.isfile(os.path.join(root, "src", "celidusai_server.py"))
    assert os.path.isdir(os.path.join(root, "scripts"))


def test_freecad_env_overrides(tmp_path, monkeypatch):
    exe = tmp_path / "FreeCAD.exe"
    exe.write_text("")
    py = tmp_path / "python.exe"
    py.write_text("")
    examples = tmp_path / "data" / "examples"
    examples.mkdir(parents=True)
    monkeypatch.setenv("FREECAD_EXE", str(exe))
    monkeypatch.setenv("FREECAD_PYTHON", str(py))
    monkeypatch.setenv("CELIDUSAI_EXAMPLES_DIR", str(examples))

    assert find_freecad_exe() == str(exe)
    assert find_freecad_python() == str(py)
    assert find_freecad_examples_dir() == str(examples)
