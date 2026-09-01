# -*- coding: utf-8 -*-
"""Parser registry for the modular data ingestion system.

Each parser exposes ``parse(path, **opts) -> list[dict]`` returning IR
records that conform to ``schemas/cad_schema.json``. Register new sources in
``PARSERS`` so the ingestion CLI and dataset pipeline discover them without
touching existing code.
"""

import os

PARSERS = {}


def _lazy(name, module, fn="parse"):
    """Register a parser that imports its module on first use (keeps the
    registry importable even when optional deps like FreeCAD are missing)."""
    def parse(path, **opts):
        mod = __import__(module, fromlist=[fn])
        return getattr(mod, fn)(path, **opts)
    PARSERS[name] = parse
    return parse


# Canonical parsers (Phase 2). Each maps to a data_sources/<kind>/ folder.
_lazy("freecad_fcstd", "scripts.parsers.freecad_parser")   # SOURCE A + library
_lazy("freecad_macro", "scripts.parsers.python_cad_parser")  # SOURCE B (.py/.FCMacro)
_lazy("build123d", "scripts.parsers.build123d_parser")       # SOURCE C


def parse_any(path, **opts):
    """Pick a parser from the file extension. Returns (parser_name, records)."""
    ext = os.path.splitext(path)[1].lower()
    if ext == ".fcstd":
        return "freecad_fcstd", PARSERS["freecad_fcstd"](path, **opts)
    if ext in (".py", ".fcmacro"):
        return "freecad_macro", PARSERS["freecad_macro"](path, **opts)
    if ext == ".py" and opts.get("source") == "build123d":
        return "build123d", PARSERS["build123d"](path, **opts)
    raise ValueError("no parser for extension %r (path=%s)" % (ext, path))


def parser_names():
    return sorted(PARSERS)
