# -*- coding: utf-8 -*-
"""Deterministic compiler (architecture section 2).

The AI never produces FreeCAD Python directly. The model's output is a
structured CAD IR record; this module converts IR -> FreeCAD Python via
``generators.freecad_generator`` (the single, controlled code path). The LLM
has no way to inject arbitrary Python, filesystem or system operations.

The compiled code is returned as text only - execution happens in
``executor.py`` and only ever runs compiler output.
"""

from generators.freecad_generator import generate, UnsupportedOperation


class CompileResult:
    def __init__(self, ok, code="", error_type=None, message=""):
        self.ok = ok
        self.code = code
        self.error_type = error_type
        self.message = message

    def to_dict(self):
        return {"ok": self.ok, "error_type": self.error_type,
                "message": self.message}


def compile_ir(record):
    """IR -> deterministic FreeCAD Python. Never executes anything."""
    try:
        code = generate(record)
    except UnsupportedOperation as exc:
        return CompileResult(False, error_type="unsupported_operation",
                             message=str(exc))
    except Exception as exc:  # noqa: BLE001
        return CompileResult(False, error_type="compile_error",
                             message="%s: %s" % (type(exc).__name__, exc))
    return CompileResult(True, code=code)