def test_smoke_import_and_helpers():
    # Import generator helpers and light-weight modules and exercise a few
    import importlib

    fg = importlib.import_module('generators.freecad_generator')
    sg = importlib.import_module('generators.sketch_geometry')

    # Basic helper invocation (no FreeCAD runtime required)
    assert fg._num({}, 'missing', default=3) == 3
    assert isinstance(fg._pos({}), str) and 'App.Vector' in fg._pos({})
    assert isinstance(fg._axis({}), str) and 'App.Vector' in fg._axis({})
    assert 'import FreeCAD' in fg.HEADER

    # _vec behaviour for 2D and 3D
    assert 'App.Vector' in fg._vec([1, 2])
    assert 'App.Vector' in fg._vec([1, 2, 3])

    # _num_any with a minimal context object
    class Ctx:
        def __init__(self):
            self.record = {'parameters': {'a': '2'}}
    ctx = Ctx()
    # when params contains the key
    assert fg._num_any(ctx, {'a': '2'}, 'a') == 2.0

    # Synthesize a few simple sketch geometry types
    rec = {'parameters': {}}
    rect_op = {'type': 'sketch_rectangle', 'parameters': {'length': 2, 'width': 1}}
    circ_op = {'type': 'sketch_circle', 'parameters': {'radius': 0.5}}
    slot_op = {'type': 'sketch_slot', 'parameters': {'radius': 0.25, 'length': 2}}
    poly_op = {'type': 'sketch_regular_polygon', 'parameters': {'sides': 4, 'radius': 1}}

    r = sg.synthesize_sketch_geometry(rec, rect_op)
    assert isinstance(r, list) and len(r) >= 4
    c = sg.synthesize_sketch_geometry(rec, circ_op)
    assert isinstance(c, list) and any(e.get('type') == 'circle' for e in c)
    s = sg.synthesize_sketch_geometry(rec, slot_op)
    assert isinstance(s, list)
    p = sg.synthesize_sketch_geometry(rec, poly_op)
    assert isinstance(p, list)

    # Exercise freecad generator profile edge emission using a minimal context
    ctx = fg._Context({'sketches': []})
    edges = fg._emit_profile_edges(ctx, 'rect', r)
    assert isinstance(edges, list) and len(edges) >= 4
    # emitted lines should contain makeLine for rectangle
    assert any('makeLine' in ln or 'makePolygon' in ln or 'makeCircle' in ln for ln in ctx.lines)
