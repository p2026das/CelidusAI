import pytest

from validated_cad import requirements
from generators import freecad_generator


def test_context_clause_clipping():
    text = "thickness 10 mm, length 20 mm"
    idx = text.find("10 mm")
    span = (idx, idx + len("10 mm"))
    before, after = requirements._context(text, span)
    assert before and before[-1].lower() == "thickness"
    assert "length" not in before and "length" not in after


def test_extract_from_text_and_diameter_and_threads():
    text = "Drill Ø12 mm hole and M6 bolt; also 30 mm length."
    reqs = requirements.extract_from_text(text)
    kinds = {r.kind for r in reqs}
    assert "hole_diameter" in kinds
    assert any(r.unit == "mm" for r in reqs)
    assert any(r.name == "length" for r in reqs)


def test_extract_from_parameters_and_map_to_ir():
    params = {"hole_radius": 2, "length": 10, "width": 5}
    reqs = requirements.extract_from_parameters(params)
    assert any(r.name == "hole_diameter" and r.expected == 4.0 for r in reqs)

    record = {"operations": [
        {"type": "create_box", "parameters": {"length": 10, "width": 5, "height": 2}},
        {"type": "create_cylinder", "parameters": {"radius": 2, "height": 10}}
    ]}
    mapped = requirements.map_to_ir(reqs, record)
    hd = next((r for r in mapped if r.name == "hole_diameter"), None)
    assert hd is not None and (hd.param_key == "radius" or hd.param_key is None)
    l = next((r for r in mapped if r.name == "length"), None)
    assert l is not None and l.param_key in ("length", "height", None)


def test_generate_returns_verbatim_freecad_code_and_raises_unsupported():
    rec = {"freecad_code": "print('hello')"}
    out = freecad_generator.generate(rec)
    assert out == "print('hello')"
    with pytest.raises(freecad_generator.UnsupportedOperation):
        freecad_generator.generate({})
