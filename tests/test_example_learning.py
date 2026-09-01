import os
import tempfile
import zipfile

from example_learning import extract_example, format_primer
from memory import Memory
import celidusai_server as server_mod
from celidusai_server import CelidusAIServer  # noqa: F401  (sanity import)


def _write_fcstd(path, objects, props):
    """Write a minimal .FCStd (zip + Document.xml) for tests."""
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
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Document.xml", "".join(parts))


_BOX = [("Box", "Part::Box", 1), ("Cylinder", "Part::Cylinder", 2),
        ("Fusion", "Part::MultiFuse", 3), ("Cut", "Part::Cut", 4)]


def _box_props():
    return {
        "Box": [("Length", "App::PropertyLength", "120.0"),
                ("Width", "App::PropertyLength", "80.0"),
                ("Height", "App::PropertyLength", "40.0")],
        "Cylinder": [("Radius", "App::PropertyLength", "15.0"),
                     ("Height", "App::PropertyLength", "60.0")],
    }


def test_extract_example_recipe_and_dims(tmp_path):
    p = str(tmp_path / "EngineLike.FCStd")
    _write_fcstd(p, _BOX, _box_props())
    s = extract_example(p)
    assert s["recipe"] == ["create_box", "create_cylinder", "fuse_many", "cut"]
    box = s["steps"][0]["arguments"]
    assert box == {"length": 120.0, "width": 80.0, "height": 40.0}
    assert s["dims"]["create_box.length"] == [120.0]


def test_learn_from_examples_is_idempotent_and_mines(tmp_path):
    ex1 = os.path.join(str(tmp_path), "A.FCStd")
    ex2 = os.path.join(str(tmp_path), "B.FCStd")
    _write_fcstd(ex1, _BOX, _box_props())
    _write_fcstd(ex2, _BOX, _box_props())
    mem = Memory(os.path.join(str(tmp_path), "mem.db"))
    s = server_mod.CelidusAIServer.__new__(server_mod.CelidusAIServer)
    s.memory = mem
    s.learned_tools = {}
    s._learn_lock = __import__("threading").RLock()
    files, tools = s.learn_from_examples(str(tmp_path))
    assert files == 2
    assert len(tools) >= 1     # the shared Box->Cylinder->Fuse idiom
    assert len(mem.example_summaries()) == 2
    seqs = mem.all_build_seqs()
    assert len(seqs) == 2 and seqs[0]["prompt"].startswith("FreeCAD example:")
    # second run learns nothing new
    files2, _ = s.learn_from_examples(str(tmp_path))
    assert files2 == 0
    assert len(mem.example_summaries()) == 2


def test_sketch_only_windows_are_not_packaged(tmp_path):
    """A recurring window with no numeric dimensions must NOT become a
    composite tool (nothing to parameterize) - guards against junk tools
    like build_sketch / build_cut_sketch."""
    for name in ("A", "B"):
        p = os.path.join(str(tmp_path), name + ".FCStd")
        _write_fcstd(p, [(name + "Sk", "Sketcher::SketchObject", i)
                         for i in (1, 2, 3)], {})
    mem = Memory(os.path.join(str(tmp_path), "mem.db"))
    s = server_mod.CelidusAIServer.__new__(server_mod.CelidusAIServer)
    s.memory = mem
    s.learned_tools = {}
    s._learn_lock = __import__("threading").RLock()
    files, tools = s.learn_from_examples(str(tmp_path))
    assert files == 2
    assert tools == []  # shared window exists but has zero parameters


def test_format_primer(tmp_path):
    summaries = [{"file": "A", "recipe": ["create_box", "create_cylinder"],
                  "dims": {"create_box.length": [120.0],
                           "create_cylinder.radius": [15.0, 25.0]}}]
    primer = format_primer(summaries)
    assert "DESIGN PRIMER" in primer and "A" in primer
    assert "create_box.length 120/120/120" in primer
    assert "create_cylinder.radius 15/20/25" in primer
    assert format_primer([]) == ""


def test_format_primer_percentiles_and_evidence_ordering():
    """Percentiles (min/median/max) come from ALL samples, and the most
    common dimensions are listed first regardless of alphabetical order."""
    # alpha-first would be create_box; evidence-first is create_cylinder
    # (7 samples vs 1). median of 1..7 is 4, min 1, max 7.
    summaries = [
        {"file": "A", "recipe": ["create_cylinder"],
         "dims": {"create_cylinder.radius": list(range(1, 8))}},
        {"file": "B", "recipe": ["create_box"],
         "dims": {"create_box.length": [100.0]}},
    ]
    primer = format_primer(summaries)
    assert "create_cylinder.radius 1/4/7 (n=7)" in primer
    assert "create_box.length 100/100/100 (n=1)" in primer
    assert primer.index("create_cylinder") < primer.index("create_box")
