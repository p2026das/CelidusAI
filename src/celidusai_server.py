# -*- coding: utf-8 -*-
"""
CelidusAI launcher server
=======================
Local server that powers the text-to-CAD launcher flow:

    Browser (launcher page)  -->  this server  -->  FreeCAD GUI (driver macro)

The user types a CAD description in the browser. The server runs the agent
loop (LLM tool-calling), dispatches the resulting tool calls to a running
FreeCAD (via ``CelidusAI-Driver.FCMacro``), verifies the solidity of the build,
retries on failure, and streams the activity log back to the page.

Standard library only - no pip packages required.

Usage
-----
    python src/celidusai_server.py            # mock LLM (no API key)
    python src/celidusai_server.py --provider openrouter
    python src/celidusai_server.py --provider openai --port 9000
"""

import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

# Make ``import celidusai_core`` work whether this file is run directly or from
# the repo root.
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from celidusai_tools import TOOLS, tool_schemas, dispatch, ToolError  # noqa: E402
import celidusai_learn  # noqa: E402
import vision  # noqa: E402
from memory import Memory  # noqa: E402
from dfm import evaluate as dfm_evaluate, signature_from_history  # noqa: E402

PORT = int(os.environ.get("CELIDUSAI_PORT", "8123"))
HOST = os.environ.get("CELIDUSAI_HOST", "127.0.0.1")
MAX_RETRIES = int(os.environ.get("CELIDUSAI_MAX_RETRIES", "3"))
POLL_INTERVAL = 0.4

FREECAD_HINTS = [
    os.environ.get("FREECAD_EXE"),
    r"D:\FreeCAD_1.1.1-Windows-x86_64-py311\FreeCAD_1.1.1-Windows-x86_64-py311\bin\FreeCAD.exe",
    r"C:\Program Files\FreeCAD\bin\FreeCAD.exe",
    r"C:\Program Files\FreeCAD 1.0\bin\FreeCAD.exe",
]


def find_freecad():
    for hint in FREECAD_HINTS:
        if hint and os.path.isfile(hint):
            return hint
    return None


# ---------------------------------------------------------------------------
# Mock LLM - deterministic tool-call plans, no API key. Mirrors the intent
# table in preview/index.html so the launcher demos the same designs.
# ---------------------------------------------------------------------------

class MockCompleter(object):
    """Stand-in for the real provider clients. Returns canned tool-call plans
    for a fixed set of intents, and can script a failure to demo retries."""

    provider = "MockLLM"

    def __init__(self):
        self._retry_armed = False  # true while the "retry demo" is mid-fix

    def complete_with_tools(self, system, messages, tools):
        # messages[-1] is the user prompt on the first turn; afterwards it is
        # a tool result with an error/status we should respond to.
        last = messages[-1] if messages else {}
        if last.get("role") == "tool":
            return self._fix(last.get("content", ""))
        return self._plan(last.get("content", ""))

    def tool_result_message(self, tool_call_id, result):
        return {"role": "tool", "tool_call_id": tool_call_id, "content": result}

    def _plan(self, text):
        t = text.lower()
        if "stepped shaft" in t or ("shaft" in t and "stepped" in t):
            return self._stepped_shaft_plan()
        if "fan" in t or "propeller" in t or "impeller" in t or "rotor" in t:
            return self._fan_plan(t)
        if any(k in t for k in ("retry demo", "fail demo")):
            # Deliberately emit a bad tool call so the agent loop gets an
            # "error:" result back and retries - demonstrates the retry UX.
            self._retry_armed = True
            return {
                "text": "Starting the build... (mock: first attempt will fail)",
                "tool_calls": [
                    {"name": "create_box", "arguments": {"length": -100,
                                                          "width": 50,
                                                          "height": 15}},
                ],
            }
        if "sphere" in t and ("cylinder" in t or "connect" in t):
            return self._dumbbell_plan()
        if "table" in t:
            return self._table_plan()
        if "gearbox" in t or "housing" in t or "pump" in t:
            return self._gearbox_plan()
        if "flange" in t or ("bolt" in t and "hole" in t and "pattern" in t):
            return self._flange_plan()
        if "engine" in t or "machined" in t or "machining" in t:
            return self._engine_block_plan()
        if "slot" in t or "slotted" in t:
            return self._slotted_plate_plan()
        if "bracket" in t and ("l" in t or "l-shaped" in t or "angle" in t):
            return self._lbracket_plan()
        if "hole" in t or "drill" in t:
            return self._hole_plan()
        if "plate" in t or "box" in t or "block" in t or "design demo" in t:
            return self._box_plan()
        if "sphere" in t:
            return self._sphere_plan()
        if "cylinder" in t:
            return self._cylinder_plan()
        if "color" in t or "red" in t or "blue" in t or "green" in t:
            return self._color_plan(t)
        if "rotate" in t:
            return self._rotate_plan()
        if "move" in t:
            return self._move_plan()
        if "fuse" in t or "union" in t or "combine" in t:
            return self._fuse_plan()
        return self._greeting(t)

    def _fix(self, result_text):
        if "error:" in result_text:
            plan = self._box_plan()
            if self._retry_armed:
                self._retry_armed = False
                plan["text"] = ("I hit an error (length must be >= 0) - "
                                "retrying with a valid plate.")
            else:
                plan["text"] = "I hit an error - fixing the tool call and retrying."
            return plan
        return {
            "text": "Build complete and verified.",
            "tool_calls": [],
        }

    def _sphere_plan(self):
        return {
            "text": "Creating a 20 mm diameter sphere at the origin.",
            "params": {"radius": 10},
            "tool_calls": [
                {"name": "create_sphere", "arguments": {"radius": "${radius}"}},
            ],
        }

    def _cylinder_plan(self):
        return {
            "text": "Creating a 20 mm diameter, 100 mm tall cylinder.",
            "params": {"radius": 10, "height": 100},
            "tool_calls": [
                {"name": "create_cylinder",
                 "arguments": {"radius": "${radius}", "height": "${height}"}},
            ],
        }

    def _fan_plan(self, text):
        import re
        t = text.lower()

        def find(label, default):
            for clause in re.split(r"[;,]", t):
                if re.search(label, clause):
                    m = re.search(r"(\d+(?:\.\d+)?)", clause)
                    if m:
                        return float(m.group(1))
            m = re.search(label + r"\s*(?:of\s+)?(\d+(?:\.\d+)?)", t)
            if m:
                return float(m.group(1))
            return default

        outer = find(r"outer\s+diameter", 120)
        hub = find(r"central\s+hub", 20)
        hub_t = find(r"hub\s+thickness", 5)
        blen = find(r"blade\s+length", 45)
        width = find(r"blade\s+width", 20)
        thick = find(r"blade\s+thickness", 3)
        pitch = find(r"pitch\s+angle", 25)
        blades = 4
        m = re.search(r"(\d+)\s*(?:-| )?blade", t)
        if m:
            blades = int(m.group(1))
        args = {"outer_diameter": "${outer_diameter}",
                "hub_diameter": "${hub_diameter}",
                "hub_thickness": "${hub_thickness}",
                "num_blades": "${num_blades}",
                "blade_length": "${blade_length}",
                "blade_width": "${blade_width}",
                "blade_thickness": "${blade_thickness}",
                "pitch_angle": "${pitch_angle}"}
        params = {"outer_diameter": outer, "hub_diameter": hub,
                  "hub_thickness": hub_t, "num_blades": blades,
                  "blade_length": blen, "blade_width": width,
                  "blade_thickness": thick, "pitch_angle": pitch}
        return {
            "text": ("Building a parametric axial fan: %s mm outer diameter, "
                     "%s mm hub, %d blades at %s deg pitch.") % (
                outer, hub, blades, pitch),
            "params": params,
            "tool_calls": [{"name": "create_fan", "arguments": args}],
        }

    def _box_plan(self):
        return {
            "text": "Building a 100 x 50 x 15 mm plate as a parametric "
                    "Body -> Sketch -> Pad, like the design demo.",
            "params": {"length": 100, "width": 50, "height": 15},
            "tool_calls": [
                {"name": "new_body", "arguments": {"name": "PlateBody"}},
                {"name": "sketch_rectangle",
                 "arguments": {"body": "PlateBody", "length": "${length}",
                               "width": "${width}"}},
                {"name": "add_pad",
                 "arguments": {"body": "PlateBody", "sketch": "Sketch",
                               "length": "${height}"}},
            ],
        }

    def _dumbbell_plan(self):
        return {
            "text": "Two 20 mm spheres joined by a 200 mm long cylinder.",
            "tool_calls": [
                {"name": "create_sphere",
                 "arguments": {"radius": 10, "position": [-110, 0, 10]}},
                {"name": "create_sphere",
                 "arguments": {"radius": 10, "position": [110, 0, 10]}},
                {"name": "create_cylinder",
                 "arguments": {"radius": 10, "height": 200}},
            ],
        }

    def _hole_plan(self):
        return {
            "text": "Cutting a 12 mm diameter hole through a 100 x 50 x 10 mm "
                    "plate with a boolean cut.",
            "tool_calls": [
                {"name": "create_box",
                 "arguments": {"length": 100, "width": 50, "height": 10}},
                {"name": "add_hole",
                 "arguments": {"target": "Box", "radius": 6, "through": True}},
            ],
        }

    def _table_plan(self):
        return {
            "text": "Building a table: 1200 x 600 x 40 mm top with four "
                    "60 mm diameter, 700 mm tall legs.",
            "tool_calls": [
                {"name": "create_box",
                 "arguments": {"length": 1200, "width": 600, "height": 40,
                               "position": [0, 0, 700]}},
                {"name": "create_cylinder",
                 "arguments": {"radius": 30, "height": 700,
                               "position": [450, 200, 350]}},
                {"name": "create_cylinder",
                 "arguments": {"radius": 30, "height": 700,
                               "position": [-450, 200, 350]}},
                {"name": "create_cylinder",
                 "arguments": {"radius": 30, "height": 700,
                               "position": [450, -200, 350]}},
                {"name": "create_cylinder",
                 "arguments": {"radius": 30, "height": 700,
                               "position": [-450, -200, 350]}},
            ],
        }

    def _gearbox_plan(self):
        # Complex housing: base pad, through bores, face-attached boss with
        # bolted flange, polar pattern of bolt holes, chamfer + fillet.
        return {
            "text": "Building a gearbox housing: 120 x 80 x 40 mm base with "
                    "two through bores (r18, r10), a 60 x 20 x 12 mm boss "
                    "machined on the top face, four 8 mm through bolt holes "
                    "around it in a polar pattern, then chamfered and filleted.",
            "params": {"length": 120, "width": 80, "height": 40,
                       "bore_radius": 18, "shaft_radius": 10,
                       "boss_length": 60, "boss_width": 20, "boss_height": 12,
                       "bolt_radius": 4, "bolt_circle": 20, "num_bolts": 4,
                       "chamfer": 2, "fillet": 3},
            "tool_calls": [
                {"name": "new_body", "arguments": {"name": "Housing"}},
                {"name": "sketch_rectangle",
                 "arguments": {"body": "Housing", "length": "${length}",
                               "width": "${width}"}},
                {"name": "add_pad",
                 "arguments": {"body": "Housing", "sketch": "Sketch",
                               "length": "${height}"}},
                {"name": "sketch_circle",
                 "arguments": {"body": "Housing", "radius": "${bore_radius}",
                               "cx": 35, "cy": 0}},
                {"name": "add_pocket",
                 "arguments": {"body": "Housing", "sketch": "Sketch001",
                               "length": "${height}", "through": True}},
                {"name": "sketch_circle",
                 "arguments": {"body": "Housing", "radius": "${shaft_radius}",
                               "cx": -35, "cy": 0}},
                {"name": "add_pocket",
                 "arguments": {"body": "Housing", "sketch": "Sketch002",
                               "length": "${height}", "through": True}},
                {"name": "sketch_rectangle",
                 "arguments": {"body": "Housing",
                               "length": "${boss_length}",
                               "width": "${boss_width}", "attach": "Pad:6"}},
                {"name": "add_pad",
                 "arguments": {"body": "Housing", "sketch": "Sketch003",
                               "length": "${boss_height}"}},
                {"name": "sketch_circle",
                 "arguments": {"body": "Housing", "radius": "${bolt_radius}",
                               "cx": "${bolt_circle}", "cy": 0,
                               "attach": "Pad001:6"}},
                {"name": "add_pocket",
                 "arguments": {"body": "Housing", "sketch": "Sketch004",
                               "length": "${height}", "through": True}},
                {"name": "add_polar_pattern",
                 "arguments": {"body": "Housing", "feature": "Pocket002",
                               "angle": 360,
                               "occurrences": "${num_bolts}", "axis": "Z"}},
                {"name": "add_chamfer_feature",
                 "arguments": {"body": "Housing", "feature": "Pad",
                               "size": "${chamfer}"}},
                {"name": "add_fillet_feature",
                 "arguments": {"body": "Housing", "feature": "Pad",
                               "radius": "${fillet}"}},
            ],
        }

    def _engine_block_plan(self):
        # Part-workbench machining (EngineBlock style): stock box, drilled
        # bores via Cut, mirrored half, fused solid.
        return {
            "text": "Building an engine block by machining: a 100 x 60 x 40 mm "
                    "stock block, a 40 mm bore cut through it, two side "
                    "cylinders mirrored across the X axis, fused into one "
                    "solid.",
            "params": {"stock_length": 100, "stock_width": 60,
                       "stock_height": 40, "bore_radius": 20,
                       "side_radius": 8},
            "tool_calls": [
                {"name": "create_box",
                 "arguments": {"length": "${stock_length}",
                               "width": "${stock_width}",
                               "height": "${stock_height}"}},
                {"name": "create_cylinder",
                 "arguments": {"radius": "${bore_radius}",
                               "height": 80}},
                {"name": "place",
                 "arguments": {"target": "Cylinder",
                               "position": [30, 30, 0]}},
                {"name": "cut",
                 "arguments": {"base": "Box", "tool": "Cylinder"}},
                {"name": "create_cylinder",
                 "arguments": {"radius": "${side_radius}",
                               "height": 120}},
                {"name": "place",
                 "arguments": {"target": "Cylinder001",
                               "position": [0, 30, 20]}},
                {"name": "mirror_object",
                 "arguments": {"source": "Cylinder001", "axis": "X"}},
                {"name": "fuse_many",
                 "arguments": {"objects": ["Box", "Mirror"]}},
            ],
        }

    def _flange_plan(self):
        # Cylindrical hub with a polar pattern of through bolt holes.
        return {
            "text": "Building a flange: 60 mm diameter hub, 10 mm tall, with "
                    "6 bolt holes (8 mm diameter) around a 40 mm bolt circle.",
            "params": {"hub_radius": 30, "hub_height": 10,
                       "hole_radius": 4, "hole_diameter": 8,
                       "bolt_radius": 20, "num_holes": 6},
            "tool_calls": [
                {"name": "new_body", "arguments": {"name": "FlangeBody"}},
                {"name": "sketch_circle",
                 "arguments": {"body": "FlangeBody",
                               "radius": "${hub_radius}"}},
                {"name": "add_pad",
                 "arguments": {"body": "FlangeBody", "sketch": "Sketch",
                               "length": "${hub_height}"}},
                {"name": "sketch_circle",
                 "arguments": {"body": "FlangeBody",
                               "radius": "${hole_radius}",
                               "cx": "${bolt_radius}", "cy": 0}},
                {"name": "add_hole_feature",
                 "arguments": {"body": "FlangeBody", "sketch": "Sketch001",
                               "diameter": "${hole_diameter}",
                               "depth": "${hub_height}"}},
                {"name": "add_polar_pattern",
                 "arguments": {"body": "FlangeBody", "feature": "Hole",
                               "angle": 360, "occurrences": "${num_holes}",
                               "axis": "Z"}},
            ],
        }

    def _slotted_plate_plan(self):
        # Rectangular plate with a rounded slot pocketed through it.
        return {
            "text": "Building a 60 x 40 x 8 mm plate with a 30 mm long slot.",
            "params": {"length": 60, "width": 40, "thickness": 8,
                       "slot_radius": 4, "slot_length": 30},
            "tool_calls": [
                {"name": "new_body", "arguments": {"name": "PlateBody"}},
                {"name": "sketch_rectangle",
                 "arguments": {"body": "PlateBody", "length": "${length}",
                               "width": "${width}"}},
                {"name": "add_pad",
                 "arguments": {"body": "PlateBody", "sketch": "Sketch",
                               "length": "${thickness}"}},
                {"name": "sketch_slot",
                 "arguments": {"body": "PlateBody", "center": [0, 0],
                               "radius": "${slot_radius}",
                               "length": "${slot_length}", "angle": 0}},
                {"name": "add_pocket",
                 "arguments": {"body": "PlateBody", "sketch": "Sketch001",
                               "length": "${thickness}"}},
            ],
        }

    def _lbracket_plan(self):
        return {
            "text": "Building an L-shaped mounting bracket: two 10 x 70 mm "
                    "arms, 8 mm thick, with four through mounting holes.",
            "params": {"arm_length": 70, "arm_width": 10, "thickness": 8,
                       "hole_radius": 4},
            "tool_calls": [
                {"name": "create_box",
                 "arguments": {"length": "${arm_length}",
                               "width": "${arm_width}",
                               "height": "${thickness}",
                               "position": [35, 5, 4]}},
                {"name": "create_box",
                 "arguments": {"length": "${arm_width}",
                               "width": "${arm_length}",
                               "height": "${thickness}",
                               "position": [5, 35, 4]}},
                {"name": "fuse",
                 "arguments": {"base": "Box", "tool": "Box001",
                               "name": "Bracket"}},
                {"name": "add_hole",
                 "arguments": {"target": "Bracket", "radius": "${hole_radius}",
                               "through": True, "position": [25, 5]}},
                {"name": "add_hole",
                 "arguments": {"target": "Bracket", "radius": "${hole_radius}",
                               "through": True, "position": [55, 5]}},
                {"name": "add_hole",
                 "arguments": {"target": "Bracket", "radius": "${hole_radius}",
                               "through": True, "position": [5, 25]}},
                {"name": "add_hole",
                 "arguments": {"target": "Bracket", "radius": "${hole_radius}",
                               "through": True, "position": [5, 55]}},
            ],
        }

    def _color_plan(self, text):
        rgb = {"red": [1.0, 0.0, 0.0], "blue": [0.0, 0.0, 1.0],
               "green": [0.0, 1.0, 0.0]}
        color = next((v for k, v in rgb.items() if k in text), [0.0, 0.0, 1.0])
        return {
            "text": "Setting the first renderable object's color.",
            "tool_calls": [
                {"name": "create_box",
                 "arguments": {"length": 40, "width": 40, "height": 40,
                               "color": color}},
            ],
        }

    def _rotate_plan(self):
        return {
            "text": "Rotating the last object 90 degrees around the X axis.",
            "tool_calls": [
                {"name": "create_cylinder",
                 "arguments": {"radius": 10, "height": 100,
                               "rotation_axis": [1, 0, 0],
                               "rotation_angle": 90}},
            ],
        }

    def _move_plan(self):
        return {
            "text": "Moving the object to (100, 50, 20).",
            "tool_calls": [
                {"name": "create_box",
                 "arguments": {"length": 40, "width": 40, "height": 40,
                               "position": [100, 50, 20]}},
            ],
        }

    def _fuse_plan(self):
        return {
            "text": "Fusing the last two objects into one body.",
            "tool_calls": [
                {"name": "create_sphere", "arguments": {"radius": 10}},
                {"name": "create_sphere", "arguments": {"radius": 10}},
            ],
        }

    def _stepped_shaft_plan(self):
        # Three stacked cylinders: z = 0..30 (R20), 30..80 (R15), 80..120 (R10).
        return {
            "text": "Building a stepped shaft with three stacked cylindrical "
                    "sections: \u00d840 x 30 mm, \u00d830 x 50 mm and "
                    "\u00d820 x 40 mm, centred on the Z axis.",
            "tool_calls": [
                {"name": "create_cylinder",
                 "arguments": {"radius": 20, "height": 30,
                               "position": [0, 0, 15]}},
                {"name": "create_cylinder",
                 "arguments": {"radius": 15, "height": 50,
                               "position": [0, 0, 55]}},
                {"name": "create_cylinder",
                 "arguments": {"radius": 10, "height": 40,
                               "position": [0, 0, 100]}},
            ],
        }

    def _greeting(self, text):
        return {
            "text": "I'm CelidusAI (mock). Describe a CAD part and I'll build it "
                    "in FreeCAD. Try: sphere, cylinder, plate, two spheres + "
                    "cylinder, table, flange, slotted plate, hole in a plate, "
                    "make it red, or 'retry demo' to see the auto-retry.",
            "tool_calls": [],
        }


class RebuildCompleter(object):
    """Replays a previously-recorded design history. The plan comes from the
    server (not an LLM): a reset_doc call followed by the edited steps."""

    provider = "Rebuild"

    def __init__(self, plan, text):
        self.plan = plan
        self.text = text

    def complete_with_tools(self, system, messages, tools):
        last = messages[-1] if messages else {}
        if last.get("role") == "tool":
            return {"text": "Rebuild complete and verified.",
                    "tool_calls": []}
        return {"text": self.text, "tool_calls": self.plan}

    def tool_result_message(self, tool_call_id, result):
        return {"role": "tool", "tool_call_id": tool_call_id, "content": result}


class VisionCompleter(object):
    provider = "Vision"

    def __init__(self, plan, text):
        self.plan = plan
        self.text = text

    def complete_with_tools(self, system, messages, tools):
        last = messages[-1] if messages else {}
        if last.get("role") == "tool":
            return {"text": "Vision build complete and verified.",
                    "tool_calls": []}
        return {"text": self.text, "tool_calls": self.plan}

    def tool_result_message(self, tool_call_id, result):
        return {"role": "tool", "tool_call_id": tool_call_id, "content": result}


# ---------------------------------------------------------------------------
# Job / agent loop
# ---------------------------------------------------------------------------

class Job(object):
    def __init__(self, job_id, prompt, completer):
        self.id = job_id
        self.prompt = prompt
        self.completer = completer
        self.status = "queued"          # queued | planning | building | done | failed
        self.steps = []                 # [ {kind, text} ]
        self.messages = [{"role": "user", "content": prompt}]
        self.pending_batch = None       # tool batch waiting for the driver
        self.pending_results = None     # results just posted by the driver
        self.params = {}                # named params from the plan (${name})
        self.history = []               # [ {name, arguments, result} ] executed steps
        self._reset_sent = False        # reset_doc prepended to the first batch
        self._lock = threading.Lock()
        self.error = None
        self.summary = None
        self.metrics = None
        self.critique = []
        self.pattern = None

    def add_step(self, kind, text):
        with self._lock:
            self.steps.append({"kind": kind, "text": text})

    def snapshot(self):
        with self._lock:
            return {
                "id": self.id,
                "status": self.status,
                "steps": list(self.steps),
                "params": dict(self.params),
                "history": list(self.history),
                "error": self.error,
                "summary": self.summary,
                "critique": list(self.critique),
                "metrics": dict(self.metrics) if self.metrics else None,
            }


def run_agent(job, server):
    """The execute + verify + retry loop, in a worker thread."""
    system = (
        "You are CelidusAI, an AI copilot that turns plain-English CAD "
        "descriptions into FreeCAD models. You have access to a library of "
        "pre-tested FreeCAD tools. "
        "CRITICAL: You must emit a COMPLETE tool-call plan in one response. "
        "Do NOT stop after creating a Body or an empty sketch - a Body with "
        "no shape is not a finished part. Always add geometry: use "
        "create_box/create_cylinder/create_sphere for primitives, or "
        "new_body + sketch_* + add_pad/add_pocket for PartDesign features. "
        "Continue until a solid 3D shape with volume exists. "
        "Each create_* tool returns the object's name - reference it "
        "in later calls. Dimensions are millimetres. When the model is done, "
        "say so briefly. If a tool result contains 'error:', fix the call and "
        "retry."
    )
    job.status = "planning"
    job.add_step("info", "Planning with %s..." % job.completer.provider)

    for attempt in range(1, MAX_RETRIES + 2):
        try:
            reply = job.completer.complete_with_tools(
                system, job.messages, server.all_tool_schemas()
            )
        except Exception as exc:
            job.error = "LLM error: %s" % exc
            job.status = "failed"
            job.add_step("error", job.error)
            return

        calls = reply.get("tool_calls") or []
        if not calls:
            text = (reply.get("text") or "").strip()
            if text:
                job.add_step("assistant", text)
            job.summary = text or "Nothing to build."
            job.status = "done"
            try:
                server.critique_job(job.id)
            except Exception:
                pass
            return

        # Expand any learned composite tools into their primitive recipe.
        calls = server.expand_learned(calls)

        if reply.get("params"):
            job.params.update(reply["params"])

        if not job._reset_sent:
            # Every build starts from a clean document so the plan's fixed
            # object names (Sketch, Sketch001, Pad, ...) never collide with
            # leftovers from a previous job in the same session.
            job._reset_sent = True
            calls = [{"name": "reset_doc", "arguments": {}}] + calls

        # OpenRouter/OpenAI require a non-null string id on every tool call;
        # assign fallback ids so a replay after retry never sends null.
        for _i, c in enumerate(calls):
            if not c.get("id"):
                c["id"] = "call_%d" % _i

        resolved = [_resolve_args(c.get("arguments") or {}, job.params)
                    for c in calls]

        job.status = "building"
        if reply.get("text"):
            job.add_step("assistant", reply["text"])

        # hand the batch to the driver, wait for results
        with server.state_lock:
            job.pending_batch = [
                {"name": c["name"], "arguments": a}
                for c, a in zip(calls, resolved)
            ]
            job.status = "building"
        for c, a in zip(calls, resolved):
            label = _call_label({"name": c["name"], "arguments": a})
            job.add_step("call", label)

        results = _wait_for_results(job, server, timeout=180)
        if results is None:
            job.error = ("FreeCAD is not responding. Launch "
                         "CelidusAI-Driver.FCMacro manually and try again.")
            job.status = "failed"
            job.add_step("error", job.error)
            return

        job.messages.append({
            "role": "assistant",
            "content": reply.get("text") or "",
            "tool_calls": [
                {"id": c.get("id"), "type": "function",
                 "function": {"name": c["name"],
                              "arguments": json.dumps(c["arguments"])}}
                for c in calls
            ],
        })
        for c, r in zip(calls, results):
            job.messages.append(
                job.completer.tool_result_message(c.get("id"), r)
            )

        errors = [r for r in results if r.startswith("error:")]
        for r in errors:
            job.add_step("error", r)
        ok = [r for r in results if not r.startswith("error:")]
        for r in ok:
            job.add_step("ok", r)

        with job._lock:
            for c, a, r in zip(calls, resolved, results):
                if not r.startswith("error:"):
                    job.history.append({
                        "name": c["name"],
                        "arguments": c.get("arguments") or {},
                        "resolved": a,
                        "result": r,
                    })

        if not errors:
            job.summary = ("Build complete and verified - model created in "
                           "FreeCAD. \u2705")
            job.status = "done"
            try:
                server.critique_job(job.id)
            except Exception:
                pass
            job.add_step("info", "Done - model built and solid.")
            try:
                server.learn_from_job(job)
            except Exception:
                pass
            return

        job.add_step(
            "retry",
            "Fixing issue%s, attempt %d/%d..." % (
                "s" if len(errors) > 1 else "",
                attempt + 1, MAX_RETRIES + 1,
            ),
        )
    else:
        job.error = "Could not build a valid model after %d attempts." % (
            MAX_RETRIES + 1)
        job.status = "failed"
        job.add_step("error", job.error)


def _resolve_args(args, params):
    """Substitute ${name} placeholders in tool arguments using named params."""
    if isinstance(args, dict):
        return {k: _resolve_args(v, params) for k, v in args.items()}
    if isinstance(args, list):
        return [_resolve_args(v, params) for v in args]
    if isinstance(args, str):
        if args.startswith("${") and args.endswith("}") and len(args) > 3:
            name = args[2:-1]
            if name in params:
                return params[name]
        return args
    return args


def _recipe_signature(recipe):
    """Structural signature of a composite recipe: step names plus the set of
    argument keys per step. Used to dedupe synthesized tools."""
    return tuple(
        (s.get("name"), tuple(sorted((s.get("arguments") or {}).keys())))
        for s in (recipe or []))


def _call_label(call):
    args = dict(call.get("arguments") or {})
    name = call.get("name", "?")
    key = next((k for k in ("name", "target", "body", "base") if k in args), None)
    extra = args.get(key) or ""
    dims = ", ".join(
        "%s=%s" % (k, v) for k, v in args.items()
        if k not in ("position", "color", "rotation_axis", "rotation_angle",
                     "name", "target", "body", "base")
    )
    return "%s(%s%s%s)" % (
        name, extra + (", " if extra and dims else ""), dims,
        " at %s" % args["position"] if args.get("position") else "",
    )


def _wait_for_results(job, server, timeout):
    deadline = time.time() + timeout
    while time.time() < deadline:
        with server.state_lock:
            if job.pending_batch is None and job.status == "building":
                # a new batch may have been enqueued for retry; check
                pass
            if job.pending_results is not None:
                results = job.pending_results
                job.pending_results = None
                return results
        time.sleep(POLL_INTERVAL)
    return None


# ---------------------------------------------------------------------------
# HTTP server
# ---------------------------------------------------------------------------

class CelidusAIServer(object):
    def __init__(self, completer, launch_freecad=True):
        self.completer = completer
        self.launch_freecad = launch_freecad
        self.jobs = {}
        self.driver_connected = False
        self.driver_info = {}
        self.driver_last_seen = 0.0
        self.freecad_proc = None
        self.state_lock = threading.Lock()
        self._counter = 0
        self.memory = Memory()
        self.memory_path = self.memory.path
        # Self-authoring tool library: composite tools mined from successful
        # builds. name -> definition {name, description, recipe, params,
        # schema, keywords, times_used}.
        self.learned_tools = {}
        for defn in self.memory.list_learned_tools():
            self.learned_tools[defn["name"]] = defn
        self._learn_lock = threading.Lock()

    def new_job(self, prompt):
        self._counter += 1
        job_id = "job-%d" % self._counter
        job = Job(job_id, prompt, self.completer)
        self.jobs[job_id] = job
        if not self.driver_alive():
            job.add_step("info", "Opening FreeCAD...")
        threading.Thread(target=run_agent, args=(job, self), daemon=True).start()
        return job

    def rebuild_job(self, base_id, params, edits):
        """Create a new job that replays an earlier job's history with new
        params and step-level argument edits. Starts with reset_doc so the
        document is cleared before replay."""
        base = self.jobs.get(base_id)
        if base is None or not base.history:
            return None, "no design history found"
        merged = dict(base.params)
        merged.update(params or {})
        steps = [{"name": "reset_doc", "arguments": {}}]
        for i, step in enumerate(base.history):
            args = _resolve_args(step["arguments"], merged)
            step_edit = (edits or {}).get(str(i)) or (edits or {}).get(i)
            if step_edit:
                args.update(step_edit)
            steps.append({"name": step["name"], "arguments": args})
        text = "Rebuilding %s with custom parameters." % base.id
        self._counter += 1
        job_id = "job-%d" % self._counter
        job = Job(job_id, text, RebuildCompleter(steps, text))
        job.params = merged
        self.jobs[job_id] = job
        if not self.driver_alive():
            job.add_step("info", "Opening FreeCAD...")
        threading.Thread(target=run_agent, args=(job, self), daemon=True).start()
        return job, None

    def vision_job(self, image_b64):
        tools = tool_schemas()
        system = ("You are CelidusAI building FreeCAD models from images. Use "
                  "only the provided tools.")
        plan = vision.design_plan(image_b64, system, tools)
        text = plan.get("text") or "Building from image."
        self._counter += 1
        job_id = "job-%d" % self._counter
        job = Job(job_id, text, VisionCompleter(plan["tool_calls"], text))
        self.jobs[job_id] = job
        if not self.driver_alive():
            job.add_step("info", "Opening FreeCAD...")
        threading.Thread(target=run_agent, args=(job, self), daemon=True).start()
        return job_id

    # -- self-authoring tool library --------------------------------------

    def all_tool_schemas(self):
        """Base tool schemas plus schemas of any learned composite tools."""
        learned = sorted(
            (d["schema"] for d in self.learned_tools.values()
             if d.get("schema")),
            key=lambda s: s["function"]["name"])
        return tool_schemas() + learned

    def learn_from_job(self, job):
        """Mine a successful build's tool sequence; synthesize any new
        composite tool for idioms shared across >= 2 builds."""
        try:
            history = job.history or []
            seq = [h["name"] for h in history if h.get("name") != "reset_doc"]
            if len(seq) < celidusai_learn.MIN_SEQ_LEN:
                return
            with self._learn_lock:
                self.memory.record_build_seq(seq, job.prompt, recipe=[
                    {"name": h.get("name"),
                     "arguments": h.get("arguments") or {},
                     "resolved": h.get("resolved") or {}}
                    for h in history if h.get("name") != "reset_doc"])
                stored = [(r["id"], r["seq"]) for r in self.memory.all_build_seqs()]
            windows = celidusai_learn.find_recurring_windows(stored)
            new_tools = []
            for window, ids in windows:
                if window[0] == "reset_doc":
                    continue
                # recipe from the newest build that shares this window
                src_id = max(ids)
                steps = self._steps_for_seq(src_id)
                if not steps:
                    continue
                prompt = self._prompt_for_seq(src_id)
                keywords = celidusai_learn.keywords_from_text(prompt)
                name = self._tool_name_for(window, steps)
                defn = celidusai_learn.synthesize_composite(
                    name, window, steps, keywords=keywords)
                with self._learn_lock:
                    self.learned_tools[name] = defn
                    self.memory.upsert_learned_tool(defn)
                new_tools.append(name)
            if new_tools:
                job.add_step("info", "Learned %d new composite tool(s): %s"
                             % (len(new_tools), ", ".join(new_tools)))
        except Exception as exc:  # noqa: BLE001
            job.add_step("info", "tool learning skipped: %s" % exc)

    def _tool_name_for(self, window, steps):
        """Pick a name for a synthesized composite, reusing an existing tool
        when its recipe (step names + argument structure) already matches, so
        repeated builds with near-identical plans refresh the tool instead of
        duplicating it. Genuinely different recipes share the base slug with a
        numeric suffix."""
        base = celidusai_learn.slugify(window)
        sig = _recipe_signature(steps)
        for existing in self.learned_tools.values():
            if existing["name"] == base or existing["name"].startswith(base + "_"):
                if _recipe_signature(existing["recipe"]) == sig:
                    return existing["name"]
        name = base
        n = 2
        while name in self.learned_tools:
            name = "%s_%d" % (base, n)
            n += 1
        return name

    def _steps_for_seq(self, src_id):
        """Return concrete steps (name/arguments/resolved) for the stored
        build whose seq row id == src_id."""
        for r in self.memory.all_build_seqs():
            if r["id"] == src_id:
                return r["recipe"] or []
        return []

    def _prompt_for_seq(self, src_id):
        for r in self.memory.all_build_seqs():
            if r["id"] == src_id and r.get("prompt"):
                return r["prompt"]
        return ""

    def expand_learned(self, calls):
        """Expand composite-tool calls into their primitive recipe calls."""
        out = []
        for c in calls:
            name = c.get("name")
            defn = self.learned_tools.get(name)
            if defn is None:
                out.append(c)
                continue
            with self._learn_lock:
                self.memory.bump_learned_usage(name)
            out.extend(celidusai_learn.expand_composite(
                defn, c.get("arguments") or {}))
        return out

    def ensure_freecad(self):
        if self.driver_alive() or not self.launch_freecad:
            return False
        exe = find_freecad()
        if not exe:
            return False
        macro = os.path.join(_HERE, "CelidusAI-Driver.FCMacro")
        try:
            proc = subprocess.Popen([exe, macro],
                                    cwd=_HERE,
                                    creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
            with self.state_lock:
                self.freecad_proc = proc
            return True
        except Exception:
            return False

    def driver_register(self, info):
        with self.state_lock:
            self.driver_connected = True
            self.driver_last_seen = time.time()
            self.driver_info = info or {}

    def driver_alive(self, timeout=10):
        """True only while the driver has been polling recently. FreeCAD
        may exit (or be killed) without ever notifying the server, so the
        sticky driver_connected flag is not enough - we heartbeat instead.
        If we launched FreeCAD ourselves and that process has exited, the
        driver is dead immediately (no stale-heartbeat window)."""
        proc = self.freecad_proc
        if proc is not None:
            try:
                if proc.poll() is not None:
                    return False
            except Exception:  # noqa: BLE001
                pass
        return (self.driver_connected
                and (time.time() - self.driver_last_seen) < timeout)

    def driver_pending(self):
        """Called by the driver: return the next batch to execute, or None."""
        with self.state_lock:
            self.driver_last_seen = time.time()
            for job in self.jobs.values():
                if job.pending_batch is not None:
                    batch = job.pending_batch
                    job.pending_batch = None
                    return {"job_id": job.id, "batch": batch}
            return {"job_id": None, "batch": []}

    def driver_results(self, job_id, results, metrics=None):
        with self.state_lock:
            job = self.jobs.get(job_id)
            if job is None:
                return False
            job.pending_results = results
            if metrics:
                job.metrics = metrics
            # Compute critique from stored metrics so snapshot() exposes it
            try:
                self.critique_job(job_id)
            except Exception:
                pass
            return True

    def critique_job(self, job_id):
        job = self.jobs.get(job_id)
        if job is None:
            return None
        if not job.metrics:
            return []
        sig = signature_from_history(job.history)
        pattern = self.memory.match_pattern(sig)
        pattern_known_issues = None
        if pattern and pattern["known_issues"]:
            job.pattern = pattern
            pattern_known_issues = [k.strip() for k in
                                    pattern["known_issues"].split(",") if k.strip()]
        ranking = {}
        for it in ("THIN_WALL", "NON_STANDARD_HOLE", "SHARP_CORNER", "DRAFT"):
            rate = self.memory.fix_rate(it)
            if rate is not None:
                ranking[it] = rate
        pref_wall = self.memory.get_preference("default_min_wall")
        job.critique = dfm_evaluate(
            job.metrics, job.history, ranking=ranking or None,
            preference_wall=pref_wall,
            pattern_known_issues=pattern_known_issues)
        # Learn: store this build's issue types on the pattern so a future
        # build with the same signature gets a PATTERN_KNOWN_ISSUE warning.
        known = ",".join(sorted({i["issue_type"] for i in job.critique}))
        self.memory.upsert_pattern(sig, sig, "", known)
        return list(job.critique)

    def decide_issue(self, job_id, issue_type, action):
        action_map = {"fix": "fixed", "ignore": "ignored", "approve": "approved"}
        mapped_action = action_map.get(action, action)
        job = self.jobs.get(job_id)
        if job is None:
            return None
        if mapped_action not in ("fixed", "ignored", "approved"):
            return None
        issue = next((i for i in (job.critique or [])
                      if i["issue_type"] == issue_type), None)
        self.memory.record_decision(issue_type, issue.get("rule") if issue else "",
                                    mapped_action)
        if action != "fix" or issue is None or not issue.get("fix"):
            return True
        fix = issue["fix"]
        self._learn_fix_preference(fix)
        return self._rebuild_with_fix(job, fix)

    def _learn_fix_preference(self, fix):
        try:
            if fix["tool_call"] == "sketch_circle" and "radius" in fix["arguments"]:
                self.memory.set_preference("default_hole_radius",
                                           float(fix["arguments"]["radius"]),
                                           "fix:NON_STANDARD_HOLE")
        except Exception:
            pass

    def _rebuild_with_fix(self, job, fix):
        target = fix['tool_call']
        new_args = fix['arguments']
        steps = [{"name": "reset_doc", "arguments": {}}]
        replaced = False
        for h in job.history:
            args = dict(h.get("arguments") or {})
            if h["name"] == target and not replaced:
                args.update(new_args)
                replaced = True
            steps.append({"name": h["name"], "arguments": args})
        text = "Rebuilding %s applying fix %s." % (job.id, fix["tool_call"])
        self._counter += 1
        new_id = "job-%d" % self._counter
        newjob = Job(new_id, text, RebuildCompleter(steps, text))
        newjob.params = dict(job.params)
        # Populate history synchronously so it's available immediately
        newjob.history = steps
        self.jobs[new_id] = newjob
        if not self.driver_alive():
            newjob.add_step("info", "Opening FreeCAD...")
        threading.Thread(target=run_agent, args=(newjob, self), daemon=True).start()
        return new_id


def make_handler(server):

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, code, body, ctype="application/json"):
            if isinstance(body, (dict, list)):
                body = json.dumps(body).encode("utf-8")
            elif isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _read_json(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length == 0:
                return {}
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except ValueError:
                return {}

        def do_GET(self):
            if self.path == "/" or self.path == "/index.html":
                page = os.path.join(os.path.dirname(_HERE), "launcher", "index.html")
                if os.path.isfile(page):
                    self._send(200, open(page, "r", encoding="utf-8").read(),
                               "text/html; charset=utf-8")
                else:
                    self._send(404, "launcher/index.html not found", "text/plain")
            elif self.path == "/api/status":
                self._send(200, {
                    "driver_connected": server.driver_alive(),
                    "driver_info": server.driver_info,
                    "freecad_found": find_freecad() is not None,
                    "jobs": len(server.jobs),
                })
            elif self.path.startswith("/api/jobs/"):
                job_id = self.path.split("/")[-1]
                job = server.jobs.get(job_id)
                if job is None:
                    self._send(404, {"error": "job not found"})
                else:
                    self._send(200, job.snapshot())
            elif self.path == "/api/driver/pending":
                self._send(200, server.driver_pending())
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if self.path == "/api/build":
                data = self._read_json()
                prompt = (data.get("prompt") or "").strip()
                if not prompt:
                    self._send(400, {"error": "prompt is required"})
                    return
                if not server.driver_alive():
                    server.ensure_freecad()
                job = server.new_job(prompt)
                self._send(200, {"job_id": job.id})
            elif self.path == "/api/rebuild":
                data = self._read_json()
                job, err = server.rebuild_job(
                    data.get("job_id"), data.get("params"),
                    data.get("edits"))
                if err:
                    self._send(400, {"error": err})
                else:
                    if not server.driver_alive():
                        server.ensure_freecad()
                    self._send(200, {"job_id": job.id})
            elif self.path == "/api/driver/register":
                server.driver_register(self._read_json())
                self._send(200, {"ok": True})
            elif self.path == "/api/driver/results":
                data = self._read_json()
                ok = server.driver_results(
                    data.get("job_id"), data.get("results") or [],
                    data.get("metrics"))
                self._send(200, {"ok": ok})
            elif self.path == "/api/critique":
                data = self._read_json()
                crit = server.critique_job(data.get("job_id"))
                if crit is None:
                    self._send(404, {"error": "job not found"})
                else:
                    self._send(200, {"critique": crit})
            elif self.path == "/api/issues/decide":
                data = self._read_json()
                result = server.decide_issue(
                    data.get("job_id"), data.get("issue_type"), data.get("action"))
                if result is None:
                    self._send(400, {"error": "bad decide request"})
                elif isinstance(result, str):
                    self._send(200, {"job_id": result})
                else:
                    self._send(200, {"ok": True})
            elif self.path == "/api/vision/design":
                data = self._read_json()
                image = (data.get("image") or "").strip()
                if not image:
                    self._send(400, {"error": "image (base64) is required"})
                    return
                if os.environ.get("CELIDUSAI_VISION_ENABLED", "").lower() != "1":
                    self._send(200, {
                        "job_id": None,
                        "error": "vision is on hold: set CELIDUSAI_VISION_ENABLED=1 "
                                 "after adding OpenRouter credits to re-enable.",
                    })
                    return
                try:
                    if not server.driver_alive():
                        server.ensure_freecad()
                    job_id = server.vision_job(image)
                    self._send(200, {"job_id": job_id})
                except vision.VisionError as exc:
                    self._send(400, {"error": str(exc)})
            else:
                self._send(404, {"error": "not found"})

    return Handler


def build_completer(provider):
    provider = (provider or "mock").lower()
    if provider == "mock":
        return MockCompleter()
    import celidusai_core
    if provider in ("openai", "openrouter", "anthropic", "mistral"):
        cls = {
            "openai": celidusai_core.OpenAICompleter,
            "openrouter": celidusai_core.OpenRouterCompleter,
            "anthropic": celidusai_core.AnthropicCompleter,
            "mistral": celidusai_core.MistralCompleter,
        }[provider]
        return cls()
    raise SystemExit("Unknown provider: %s (mock, openai, openrouter, "
                     "anthropic, mistral)" % provider)


def main(argv=None):
    argv = list(argv if argv is not None else sys.argv[1:])
    provider = "mock"
    port = PORT
    no_launch = False
    i = 0
    while i < len(argv):
        a = argv[i]
        if a == "--provider" and i + 1 < len(argv):
            provider = argv[i + 1]; i += 1
        elif a == "--port" and i + 1 < len(argv):
            port = int(argv[i + 1]); i += 1
        elif a == "--no-launch":
            no_launch = True
        i += 1

    completer = build_completer(provider)
    server = CelidusAIServer(completer, launch_freecad=not no_launch)
    httpd = ThreadingHTTPServer((HOST, port), make_handler(server))
    print("CelidusAI launcher on http://%s:%d  (provider: %s)" % (
        HOST, port, completer.provider))
    print("FreeCAD: %s" % (find_freecad() or "NOT FOUND - set FREECAD_EXE"))
    print("Open the launcher page in your browser, then type a design.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
