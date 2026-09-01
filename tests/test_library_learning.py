import json
import os
import zipfile

import library_learning
from example_learning import category_from_path, keywords_from_path, \
    format_primer
from memory import Memory
import celidusai_server as server_mod


def _write_fcstd_bytes(objects, props):
    """Minimal .FCStd (zip + Document.xml) as bytes, for fake downloads."""
    parts = ["<?xml version='1.0'?><Document><Objects>"]
    for name, otype, oid in objects:
        parts.append('<Object type="%s" name="%s" id="%d" />'
                     % (otype, name, oid))
    parts.append("</Objects><ObjectData>")
    for name, ps in props.items():
        parts.append('<Object name="%s"><Properties>' % name)
        for pname, ptype, pval in ps:
            parts.append('<_Property name="%s" type="%s">%s</_Property>'
                         % (pname, ptype, pval))
        parts.append("</Properties></Object>")
    parts.append("</ObjectData></Document>")
    buf = zipfile.ZipFile.__new__(zipfile.ZipFile)  # placeholder
    import io
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as z:
        z.writestr("Document.xml", "".join(parts))
    return out.getvalue()


_BOX_BYTES = _write_fcstd_bytes(
    [("Box", "Part::Box", 1), ("Cut", "Part::Cut", 2)],
    {"Box": [("Length", "App::PropertyLength", "120.0"),
             ("Width", "App::PropertyLength", "80.0"),
             ("Height", "App::PropertyLength", "40.0")]})


class _FakeOpener(object):
    """Serves fixed bytes for every URL (no network in tests)."""

    def __init__(self, data):
        self.data = data

    def open(self, req, timeout=None):  # noqa: A002
        class Resp(object):
            def __init__(self, data):
                self._data = data

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def read(self):
                return self._data
        return Resp(self.data)


def _parts(n=3):
    out = []
    for i in range(n):
        out.append({"path": "Mechanical/Gear_%02d.FCStd" % (i + 1),
                    "size": 100, "sha": "sha%02d" % (i + 1),
                    "url": "https://example.invalid/Gear_%02d.FCStd" % (i + 1)})
    return out


def _server(mem):
    s = server_mod.CelidusAIServer.__new__(server_mod.CelidusAIServer)
    s.memory = mem
    s.learned_tools = {}
    s._learn_lock = __import__("threading").RLock()
    s.library = {"running": False, "status": "idle", "parts_total": 0,
                 "parts_learned": 0, "current": "", "errors": 0, "dir": ""}
    s._library_stop = __import__("threading").Event()
    return s


def test_library_parts_filters_and_quotes(tmp_path):
    tree = os.path.join(str(tmp_path), "tree.json")
    with open(tree, "w", encoding="utf-8") as fh:
        json.dump({"tree": [
            {"path": "A/B/Cabinet Sink.FCStd", "type": "blob", "sha": "s1",
             "size": 5},
            {"path": "A/sketch.py", "type": "blob", "sha": "s2", "size": 5},
            {"path": "B", "type": "tree", "sha": "s3", "size": 0},
        ]}, fh)
    parts = library_learning.load_library_parts(tree)
    assert len(parts) == 1
    assert parts[0]["path"] == "A/B/Cabinet Sink.FCStd"
    assert parts[0]["url"].endswith("A/B/Cabinet%20Sink.FCStd")
    assert library_learning.load_library_parts(
        os.path.join(str(tmp_path), "missing.json")) == []


def test_category_and_keywords_from_path():
    p = "Architectural Parts/Bathroom/Bathroom_cabinet_sink.FCStd"
    assert category_from_path(p) == "Architectural Parts"
    kw = keywords_from_path(p)
    assert "bathroom" in kw and "cabinet" in kw and "sink" in kw


def test_learn_round_downloads_and_records(tmp_path):
    mem = Memory(os.path.join(str(tmp_path), "mem.db"))
    parts = [{"path": "Mechanical/Gear_01.FCStd", "size": 1,
              "sha": "abcdef", "url": "https://x/Gear_01.FCStd"}]
    res = library_learning.learn_round(
        mem, parts, os.path.join(str(tmp_path), "lib"),
        batch=5, opener=_FakeOpener(_BOX_BYTES))
    assert res["learned"] == 1 and res["consumed"] == 1
    sums = mem.example_summaries()
    assert len(sums) == 1
    s = sums[0]
    assert s["file"] == "Mechanical/Gear_01.FCStd"
    assert s["category"] == "Mechanical"
    assert "gear" in s["keywords"]
    seqs = mem.all_build_seqs()
    assert seqs[0]["prompt"].startswith("FreeCAD library:")
    assert not os.listdir(os.path.join(str(tmp_path), "lib"))  # cleaned up


def test_learn_round_is_resumable_and_respects_budget(tmp_path):
    mem = Memory(os.path.join(str(tmp_path), "mem.db"))
    parts = _parts(3)
    opener = _FakeOpener(_BOX_BYTES)
    dest = os.path.join(str(tmp_path), "lib")
    r1 = library_learning.learn_round(mem, parts, dest, batch=2, opener=opener)
    assert r1["learned"] == 2 and r1["consumed"] == 2
    # second round: first part already learned -> skipped fast; budget
    # counts downloads, so part 3 gets downloaded too
    r2 = library_learning.learn_round(
        mem, parts[1:], dest, batch=2, opener=opener)
    assert r2["skipped"] == 1 and r2["learned"] == 1
    assert r2["consumed"] == 2
    # fully learned now: nothing left to do
    r3 = library_learning.learn_round(mem, parts, dest, batch=2, opener=opener)
    assert r3["learned"] == 0 and r3["skipped"] == 3 and r3["consumed"] == 3


def test_known_examples_matches_keywords(tmp_path):
    mem = Memory(os.path.join(str(tmp_path), "mem.db"))
    mem.record_example("A/Sink.FCStd", "h1", ["create_box"], {},
                       category="Plumbing", keywords=["sink", "kitchen"])
    mem.record_example("B/Gear.FCStd", "h2", ["create_cylinder"], {},
                       category="Mechanical", keywords=["gear", "motor"])
    hits = mem.known_examples(keywords=["sink"], limit=5)
    assert [h["file"] for h in hits] == ["A/Sink.FCStd"]
    # exact recipe match outranks keyword-only match
    hits2 = mem.known_examples(recipe=["create_cylinder"], keywords=["sink"])
    assert hits2[0]["file"] == "B/Gear.FCStd"
    assert mem.known_examples(keywords=["unrelated"]) == []


def test_related_designs_injects_learned_parts(tmp_path):
    mem = Memory(os.path.join(str(tmp_path), "mem.db"))
    mem.record_example("Architectural Parts/Kitchen/Sink.FCStd", "h1",
                       ["create_box", "create_cylinder"], {},
                       category="Architectural Parts",
                       keywords=["sink", "kitchen"])
    s = _server(mem)
    text = s.related_designs("build a kitchen sink cabinet")
    assert "RELATED DESIGNS" in text and "Sink.FCStd" in text
    assert s.related_designs("build a rocket") == ""


def test_primer_is_category_aware():
    summaries = [
        {"file": "A/Bolt.FCStd", "recipe": ["create_cylinder"],
         "dims": {"create_cylinder.radius": [5.0]}, "category": "Mechanical",
         "keywords": ["bolt"]},
        {"file": "C/Sink.FCStd", "recipe": ["create_box"],
         "dims": {"create_box.length": [500.0]}, "category": "Plumbing",
         "keywords": ["sink"]},
    ]
    primer = format_primer(summaries)
    assert "[Mechanical]" in primer and "[Plumbing]" in primer


def test_library_worker_cap_counts_new_learns_and_resumes(monkeypatch, tmp_path):
    """The per-run cap counts NEW downloads, so a paused run can always
    resume further (learned parts are skipped, never re-downloaded)."""
    import library_learning as ll
    mem = Memory(os.path.join(str(tmp_path), "mem.db"))
    s = _server(mem)
    monkeypatch.setattr(server_mod, "LIBRARY_PARTS_MAX", 3)
    monkeypatch.setattr(server_mod, "LIBRARY_BATCH", 1)
    monkeypatch.setattr(server_mod, "LIBRARY_ROUND_PAUSE", 0)
    calls = {"n": 0}

    def fake_round(memory, parts, dest_dir, batch=20, opener=None,
                   progress=None, poll=None):
        calls["n"] += 1
        if progress:
            progress(parts[0])
        return {"learned": 1, "skipped": 0, "errors": 0, "stopped": False,
                "consumed": 1}

    monkeypatch.setattr(ll, "learn_round", fake_round)
    parts = [{"path": "X/P%d.FCStd" % i} for i in range(10)]
    s._library_worker(parts)
    assert calls["n"] == 3            # capped at LIBRARY_PARTS_MAX new learns
    assert s.library["status"] == "paused"
    s._library_worker(parts)          # resume - keeps learning
    assert calls["n"] == 6
    # exhausted: all parts consumed -> done
    s2 = _server(Memory(os.path.join(str(tmp_path), "mem2.db")))
    calls["n"] = 0
    s2._library_worker([{"path": "Y/P%d.FCStd" % i} for i in range(2)])
    assert s2.library["status"] == "done"


def test_fetch_falls_back_to_curl_when_urllib_fails(monkeypatch):
    """GitHub's edge resets Python urllib TLS handshakes while curl works;
    _fetch must fall back to a curl subprocess (and never fall back when a
    test opener is injected, so test failures stay visible)."""
    import subprocess
    import urllib.request
    sentinel = b"PK\x03\x04 fake-fcstd-bytes"

    def boom(req, timeout=None):
        raise OSError("TLS handshake reset by remote")

    monkeypatch.setattr(urllib.request, "urlopen", boom)

    class FakeProc(object):
        returncode = 0
        stdout = sentinel

    monkeypatch.setattr(subprocess, "run",
                        lambda *a, **k: FakeProc())
    assert library_learning._fetch("https://example.invalid/x.FCStd") == sentinel

    # with an injected opener, urllib failure must raise, not fall back
    import pytest
    class _FailingOpener(object):
        def open(self, req, timeout=None):  # noqa: A002
            raise OSError("test opener failed")
    with pytest.raises(OSError):
        library_learning._fetch("https://example.invalid/x.FCStd",
                                opener=_FailingOpener())


def test_old_db_migrates_new_columns(tmp_path):
    """A database created before the category/keywords columns still works
    after connecting (ALTER TABLE migration), and new records carry them."""
    db = os.path.join(str(tmp_path), "old.db")
    import sqlite3
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE example_learnings (file TEXT PRIMARY KEY,"
                 " hash TEXT, recipe TEXT, dims TEXT, learned_at TEXT)")
    conn.execute("INSERT INTO example_learnings VALUES ('old','h','[]','{}','t')")
    conn.commit()
    conn.close()
    mem = Memory(db)
    mem.record_example("A/New.FCStd", "h2", ["create_box"], {},
                       category="Mechanical", keywords=["gear"])
    sums = mem.example_summaries()
    assert len(sums) == 2
    by_file = {s["file"]: s for s in sums}
    assert by_file["old"]["category"] == ""
    assert by_file["A/New.FCStd"]["category"] == "Mechanical"
