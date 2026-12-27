# -*- coding: utf-8 -*-
"""Tests for the modular data ingestion (scripts/parsers/) and the CAD IR
schema (schemas/cad_schema.json)."""

import json
import os
import tempfile

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

from scripts.parsers import PARSERS, parse_any, parser_names  # noqa: E402
from scripts.parsers.build123d_parser import parse as bparse  # noqa: E402
from scripts.parsers.python_cad_parser import parse as pparse  # noqa: E402
from scripts.parsers.freecad_parser import (  # noqa: E402
    parse as fparse, CONSTRAINT_NAMES)


# ---------------------------------------------------------------------------
# registry
# ---------------------------------------------------------------------------

def test_registry_has_three_canonical_parsers():
    assert {"freecad_fcstd", "freecad_macro", "build123d"} <= set(parser_names())


def test_parse_any_dispatches_by_extension():
    import zipfile
    with tempfile.TemporaryDirectory() as d:
        fc = os.path.join(d, "a.FCStd")
        py = os.path.join(d, "b.py")
        # a real (if empty) zip so the parser reaches its xml step
        with zipfile.ZipFile(fc, "w") as z:
            z.writestr("Document.xml",
                        '<Document><Objects/><ObjectData/></Document>')
        open(py, "w").write("x = 1")
        name, _ = parse_any(fc)
        assert name == "freecad_fcstd"
        name, _ = parse_any(py)
        assert name == "freecad_macro"


# ---------------------------------------------------------------------------
# build123d parser
# ---------------------------------------------------------------------------

_B123D_SRC = """
from build123d import *

with BuildPart() as plate:
    Box(100, 60, 10)
    with PolarLocations(radius=40, count=4):
        Hole(radius=4)
    fillet(plate.edges().filter_by(Axis.Z), radius=2)
"""


def test_build123d_parser_extracts_ops_and_patterns():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "plate.py")
        with open(p, "w") as fh:
            fh.write(_B123D_SRC)
        recs = bparse(p)
    assert len(recs) == 1
    r = recs[0]
    ops = [o["type"] for o in r["operations"]]
    assert ops == ["create_box", "add_fillet", "add_hole"]
    assert r["parameters"]["length"] == 100.0
    assert r["parameters"]["width"] == 60.0
    assert r["parameters"]["height"] == 10.0
    assert r["patterns"][0]["type"] == "polar"
    assert r["patterns"][0]["count"] == 4
    assert r["source"]["kind"] == "build123d"
    assert r["expected_geometry"]["volume"] == "unknown"  # never invented


def test_build123d_parser_skips_unparseable():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "bad.py")
        with open(p, "w") as fh:
            fh.write("def broken(:\n")
        assert bparse(p) == []


def test_build123d_grid_locations():
    src = ("from build123d import *\n"
           "with BuildPart() as b:\n"
           "    Box(50, 50, 5)\n"
           "    with GridLocations(20, 20, 2, 2):\n"
           "        Hole(radius=2)\n")
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "grid.py")
        with open(p, "w") as fh:
            fh.write(src)
        r = bparse(p)[0]
    assert r["patterns"][0]["type"] == "grid"
    assert r["patterns"][0]["parameters"]["x_spacing"] == 20.0


# ---------------------------------------------------------------------------
# FreeCAD Python / macro parser
# ---------------------------------------------------------------------------

_MACRO_SRC = """
import FreeCAD, Part
doc = App.newDocument("Box")
box = doc.addObject("Part::Box", "MyBox")
box.Length = 100
box.Width = 60
box.Height = 10
doc.recompute()
"""


def test_python_cad_parser_extracts_box_and_params():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "box_macro.FCMacro")
        with open(p, "w") as fh:
            fh.write(_MACRO_SRC)
        recs = pparse(p)
    assert len(recs) == 1
    r = recs[0]
    assert r["operations"][0]["type"] == "create_box"
    assert r["operations"][0]["name"] == "MyBox"
    assert r["parameters"]["length"] == 100
    assert r["parameters"]["width"] == 60
    assert r["parameters"]["height"] == 10
    assert r["source"]["kind"] == "freecad_macro"


def test_python_cad_parser_empty_returns_nothing():
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "empty.py")
        with open(p, "w") as fh:
            fh.write("print('hello')\n")
        assert pparse(p) == []


# ---------------------------------------------------------------------------
# FreeCAD .FCStd parser
# ---------------------------------------------------------------------------

from celidusai_paths import find_freecad_examples_dir  # noqa: E402

_FREECAD_EXAMPLES_DIR = find_freecad_examples_dir()
FREECAD_EXAMPLES = (
    os.path.join(_FREECAD_EXAMPLES_DIR, "PartDesignExample.FCStd")
    if _FREECAD_EXAMPLES_DIR else "")


@pytest.mark.skipif(not os.path.exists(FREECAD_EXAMPLES),
                    reason="FreeCAD examples not installed")
def test_fcstd_parser_full_extraction():
    recs = fparse(FREECAD_EXAMPLES, measure=False)
    assert len(recs) == 1
    r = recs[0]
    # operations in build order with the agent vocabulary
    op_types = [o["type"] for o in r["operations"]]
    assert "new_body" in op_types
    assert "add_pad" in op_types
    assert "add_pocket" in op_types
    pad = next(o for o in r["operations"] if o["type"] == "add_pad")
    assert pad["parameters"]["length"] == 100.0
    # placements are extracted (identity placement here)
    assert pad["placement"]["position"] == [0.0, 0.0, 0.0]
    # sketches carry geometry + constraints
    assert r["sketches"], "expected sketches"
    first = r["sketches"][0]
    assert first["geometry"], "expected sketch geometry"
    assert first["constraints"], "expected sketch constraints"
    assert first["constraints"][0]["type"] in CONSTRAINT_NAMES.values() or \
        first["constraints"][0]["type"] == "unknown"
    # dependencies graph
    assert r["dependencies"].get("Body")
    # expected geometry never invents values without FreeCAD
    assert r["expected_geometry"]["volume"] == "unknown"
    assert r["expected_geometry"]["bounding_box"]["length_x"] == "unknown"
    # provenance
    assert r["source"]["kind"] == "freecad_fcstd"
    assert r["source"]["content_hash"]


# ---------------------------------------------------------------------------
# IR schema conformance
# ---------------------------------------------------------------------------

def test_ir_records_conform_to_schema():
    schema_path = os.path.join(ROOT, "schemas", "cad_schema.json")
    with open(schema_path, encoding="utf-8") as fh:
        schema = json.load(fh)
    assert schema["title"]
    assert "operation" in schema["definitions"]
    assert "placement" in schema["definitions"]
    required = schema["required"]
    assert {"part", "source", "parameters", "operations",
            "expected_geometry"} <= set(required)
    # "unknown" is a first-class value, never invented numbers
    assert "unknown" in json.dumps(schema)


def test_all_parser_outputs_have_required_keys():
    with tempfile.TemporaryDirectory() as d:
        py = os.path.join(d, "plate.py")
        with open(py, "w") as fh:
            fh.write(_B123D_SRC)
        recs = bparse(py)
    required = {"part", "source", "parameters", "operations",
                "expected_geometry"}
    for r in recs:
        assert required <= set(r)
        for op in r["operations"]:
            assert "type" in op
            assert "parameters" in op
