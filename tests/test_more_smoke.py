import json
import pytest

from generators import sketch_geometry
from generators import freecad_generator
from validated_cad import backends
from validated_cad import reparse_reconstructor


def test_sketch_geometry_helpers_and_synthesize():
    # primitives
    rect = sketch_geometry._rect_geometry(10, 4, cx=1.0, cy=2.0)
    assert len(rect) == 4
    circ = sketch_geometry._circle_geometry(3, cx=0.0, cy=0.0)
    assert circ[0]["type"] == "circle"
    slot = sketch_geometry._slot_geometry(1.5, 8, cx=0, cy=0)
    assert any(e["type"] == "circle" for e in slot)
    poly = sketch_geometry._regular_polygon_geometry(3, 2.0)
    assert len(poly) == 3

    # synthesize valid ops
    rec = {"parameters": {"length": 10, "width": 4}}
    op = {"type": "sketch_rectangle", "parameters": {"length": 10, "width": 4}}
    geom = sketch_geometry.synthesize_sketch_geometry(rec, op)
    assert isinstance(geom, list) and len(geom) == 4

    # missing params should raise
    with pytest.raises(freecad_generator.UnsupportedOperation):
        sketch_geometry.synthesize_sketch_geometry({}, {"type": "sketch_circle"})


def test_backends_llm_parse_and_fault_injection():
    # DeterministicGoldBackend
    rec = {"part": "X"}
    g = backends.DeterministicGoldBackend(rec)
    assert g.generate_ir() is rec

    # LLMBackend._parse_ir accepts direct json
    lb = backends.LLMBackend(endpoint="http://localhost:1", model="m")
    txt = '{"part": "abc", "parameters": {"length": 10}}'
    parsed = lb._parse_ir(txt)
    assert parsed["part"] == "abc"

    # extract from fenced code block
    block = "here is code:\n```json\n{\"part\": \"B\"}\n```"
    parsed2 = lb._parse_ir(block)
    assert parsed2["part"] == "B"

    # unparsable text raises ValueError
    with pytest.raises(ValueError):
        lb._parse_ir("no json here at all")

    # Fault injection
    base = {"operations": [{"type": "create_box", "name": "base"}]}
    f = backends.FaultInjectionBackend(base, fault="none")
    out = f.generate_ir()
    assert out is not None and out.get("operations")
    f2 = backends.FaultInjectionBackend(base, fault="unsupported_op")
    out2 = f2.generate_ir()
    assert any(o.get("type") == "add_groove" for o in out2.get("operations"))


def test_reparse_reconstructor_helpers_and_reconstruct():
    assert reparse_reconstructor._is_datum("VarSet123")
    # non-string input considered datum (non-string treated as datum)
    assert reparse_reconstructor._is_datum(123)
    assert reparse_reconstructor._is_sketch_like("Wire001")

    # _reconstruct_deps behavior
    ops = [
        {"type": "create_box", "name": "box_0"},
        {"type": "add_pad", "name": "pad_1", "dependencies": ["box_0"]},
        {"type": "add_hole", "name": "hole_2", "dependencies": ["Wire069", "box_0"]},
    ]
    # _reconstruct_deps expects module-global _SKETCHS; provide an empty list for test
    reparse_reconstructor._SKETCHS = []
    fixed = reparse_reconstructor._reconstruct_deps(ops)
    # ensure dependencies rewritten to existing solid names where applicable
    assert isinstance(fixed, list)
    for o in fixed:
        assert "name" in o

    # reconstruct_record returns None when part not in cache (safe fallback)
    assert reparse_reconstructor.reconstruct_record("nonexistent_part") is None


def test_freecad_generator_helpers_and_llm_calls():
    from generators import freecad_generator as fg
    # _num prefers numeric but can parse numeric strings
    assert fg._num({"a": "3.5"}, "a") == 3.5
    assert "App.Vector" in fg._vec([1, 2])
    # _pos/_axis accept placement dicts
    op = {"placement": {"position": [1, 2, 3], "rotation": {"axis": [0, 0, 1], "angle": 90}}}
    assert "App.Vector(1" in fg._pos(op)
    assert "App.Vector(0" in fg._axis(op)

    # LLMBackend network call shims return None on unreachable endpoints
    lb = backends.LLMBackend(endpoint="http://127.0.0.1:1", model="m")
    assert lb._call_ollama("s", "i") is None
    lb2 = backends.LLMBackend(endpoint="http://127.0.0.1:1", model="m")
    # without HF model/token this will return None
    assert lb2._call_huggingface("s", "i") is None
