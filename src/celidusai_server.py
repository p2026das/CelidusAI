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

import glob
import hashlib
import ipaddress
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
from self_healing import SelfHealingLearner  # noqa: E402
from dfm import evaluate as dfm_evaluate, signature_from_history  # noqa: E402

# Load src/.env once at startup so every provider (OpenAI SDK included, which
# reads OPENAI_API_KEY / OPENAI_BASE_URL from the process env) sees the
# configuration. Existing environment variables always win.
try:
    from dotenv import load_dotenv as _load_dotenv
    _load_dotenv(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".env"))
except ImportError:
    pass

PORT = int(os.environ.get("CELIDUSAI_PORT", "8123"))
HOST = os.environ.get("CELIDUSAI_HOST", "127.0.0.1")
MAX_RETRIES = int(os.environ.get("CELIDUSAI_MAX_RETRIES", "3"))
POLL_INTERVAL = 0.4
MAX_LEARNED_TOOLS = int(os.environ.get("CELIDUSAI_MAX_LEARNED_TOOLS", "40"))
EXAMPLE_TOOL_CAP = int(os.environ.get("CELIDUSAI_EXAMPLE_TOOL_CAP", "12"))
EXAMPLE_WINDOW_MAX = int(os.environ.get("CELIDUSAI_EXAMPLE_WINDOW_MAX", "12"))
# FreeCAD community parts library (background learning, never blocks the
# server). The tree JSON is a one-time GitHub API snapshot of every .FCStd
# part; parts download from raw.githubusercontent.com into LIBRARY_DIR.
LIBRARY_TREE = os.environ.get(
    "CELIDUSAI_LIBRARY_TREE",
    os.path.normpath(os.path.join(_HERE, "..", "fclib_tree.json")))
LIBRARY_DIR = os.environ.get(
    "CELIDUSAI_LIBRARY_DIR",
    os.path.join(os.path.expanduser("~"), ".celidusai", "library"))
LIBRARY_BATCH = int(os.environ.get("CELIDUSAI_LIBRARY_BATCH", "20"))
LIBRARY_PARTS_MAX = int(os.environ.get("CELIDUSAI_LIBRARY_PARTS_MAX", "150"))
LIBRARY_ROUND_PAUSE = float(os.environ.get("CELIDUSAI_LIBRARY_ROUND_PAUSE", "2"))
LIBRARY_AUTOSTART = os.environ.get("CELIDUSAI_LIBRARY_AUTOSTART", "").lower() in (
    "1", "true", "yes")
MAX_REQUEST_BYTES = int(os.environ.get("CELIDUSAI_MAX_REQUEST_BYTES", "2000000"))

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


def validate_loopback_host(host):
    """Return a clear error for bind addresses that would expose the API."""
    normalized = (host or "").strip().lower()
    if normalized == "localhost":
        return None
    try:
        address = ipaddress.ip_address(normalized)
    except ValueError:
        return "CELIDUSAI_HOST must be localhost, 127.0.0.1, or ::1"
    if address.is_loopback:
        return None
    return "CELIDUSAI_HOST must be a loopback address; refusing non-local bind"


# ---------------------------------------------------------------------------
# Mock LLM - deterministic tool-call plans, no API key. Mirrors the intent
# table in preview/index.html so the launcher demos the same designs.
# ---------------------------------------------------------------------------

class MockCompleter(object):
    """Stand-in for the real provider clients. Returns canned tool-call plans
    for a fixed set of intents, uses learned composite tools when available,
    and can decompose any real-world object into primitives."""

    provider = "MockLLM"

    def __init__(self, server=None):
        self._retry_armed = False  # true while the "retry demo" is mid-fix
        self._server = server  # optional: access to learned_tools
    
    def set_server(self, server):
        """Allow injecting server reference after construction."""
        self._server = server

    def complete_with_tools(self, system, messages, tools):
        # messages[-1] is the user prompt on the first turn; afterwards it is
        # a tool result with an error/status we should respond to.
        last = messages[-1] if messages else {}
        if last.get("role") == "tool":
            return self._fix(last.get("content", ""))
        reply = self._plan(last.get("content", ""))
        self._overlay_dimensions(last.get("content", ""), reply)
        return reply

    def _overlay_dimensions(self, text, reply):
        """Apply dimensions the user gave ("120 mm long, 10 mm thick") onto
        the canned plan's params, so even parameterized mock plans honor
        explicit sizes. Generic dims map to the matching param name; the
        L-bracket's arm_length/arm_width get length/width."""
        import re
        dims = CelidusAIServer.extract_dimensions(text)
        if not dims:
            return
        params = reply.get("params")
        if not isinstance(params, dict) or not params:
            return
        alias = {}
        if "arm_length" in params and "arm_width" in params:
            alias = {"length": "arm_length", "width": "arm_width"}
        for k, v in dims.items():
            target = alias.get(k, k)
            if target in params and isinstance(params[target], (int, float)):
                params[target] = v
        # hole diameter -> hole_radius for the bracket/flange plans
        if "diameter" in dims and "hole_radius" in params:
            params["hole_radius"] = dims["diameter"] / 2.0

    def tool_result_message(self, tool_call_id, result):
        return {"role": "tool", "tool_call_id": tool_call_id, "content": result}

    def _plan(self, text):
        t = text.lower()
        
        # ── 1. Specific named engineering parts (always take priority) ──────
        if "modify the existing model" in t or "objects in document" in t:
            return self._modify_plan(text)
        if "bearing" in t and ("housing" in t or "house" in t):
            return self._bearing_housing_plan(text)
        if "stepped shaft" in t or ("shaft" in t and "stepped" in t):
            return self._stepped_shaft_plan()
        if "crank" in t or "crankshaft" in t or "crank shaft" in t:
            return self._crankshaft_plan()
        if "fan" in t or "propeller" in t or "impeller" in t or "rotor" in t:
            return self._fan_plan(t)
        if any(k in t for k in ("retry demo", "fail demo")):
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
        if "sphere" in t:
            return self._sphere_plan()
        if "table" in t:
            return self._table_plan(t)
        if "engine block" in t:
            return self._engine_block_plan()
        if "slotted" in t:
            return self._slotted_plate_plan()
        if "gearbox" in t or "housing" in t or "pump" in t:
            return self._gearbox_plan()
        if "flange" in t:
            return self._flange_plan()
        if "hole" in t or "drill" in t:
            return self._hole_plan()
        if "bracket" in t or "l-bracket" in t or "angle" in t:
            return self._lbracket_plan()
        if "pipe" in t or "tube" in t or "duct" in t:
            return self._generic_plan(text)
        if "spring" in t or "coil" in t:
            return self._generic_plan(text)
        if "bolt" in t or "screw" in t or "fastener" in t:
            return self._bolt_plan()
        if "nut" in t and ("hex" in t or "thread" in t):
            return self._generic_plan(text)
        if "gear" in t and "worm" not in t:
            return self._generic_plan(text)
        if "worm" in t and "gear" in t:
            return self._generic_plan(text)
        if "pulley" in t or "sheave" in t:
            return self._generic_plan(text)
        if "cam" in t:
            return self._generic_plan(text)
        if "bushing" in t or "sleeve" in t or "liner" in t:
            return self._generic_plan(text)
        if "plate" in t or "box" in t:
            return self._box_plan()
        
        # ── 2. Semantic search in learned composite tools ───────────────────
        if self._server and hasattr(self._server, 'learned_tools'):
            import celidusai_learn
            prompt_kw = set(celidusai_learn.keywords_from_text(t))
            scored = []
            for name, defn in self._server.learned_tools.items():
                tool_kw = set(defn.get("keywords") or [])
                desc = (defn.get("description") or "").lower()
                kw_overlap = len(prompt_kw & tool_kw)
                desc_overlap = len(prompt_kw &
                                   set(celidusai_learn.keywords_from_text(desc)))
                score = (kw_overlap * 3) + desc_overlap
                if score > 0:
                    scored.append((score, defn))
            if scored:
                scored.sort(key=lambda x: x[0], reverse=True)
                best_score, best_match = scored[0]
                if best_score >= 2:
                    params = best_match.get("params") or {}
                    return {
                        "text": "Using learned CAD pattern '%s' (score: %d): %s" % (
                            best_match["name"], best_score,
                            best_match.get("description", "")[:100]),
                        "tool_calls": [
                            {"name": best_match["name"],
                             "arguments": {k: v for k, v in params.items()}}
                        ],
                        "params": params,
                    }
        
        # ── 3. Generic natural-language fallback ────────────────────────────
        return self._generic_plan(text)

    # -- modify-the-same-design plans (follow-up builds) ------------------

    _COLORS = {
        "red": [1.0, 0.2, 0.2], "green": [0.2, 0.9, 0.3],
        "blue": [0.2, 0.4, 1.0], "yellow": [1.0, 0.85, 0.2],
        "orange": [1.0, 0.6, 0.2], "purple": [0.7, 0.3, 0.9],
        "pink": [1.0, 0.5, 0.7], "black": [0.1, 0.1, 0.1],
        "white": [0.95, 0.95, 0.95], "gray": [0.5, 0.5, 0.5],
        "grey": [0.5, 0.5, 0.5],
    }

    def _modify_plan(self, text):
        import re
        objs = self._modify_objects(text)
        solids = [o for o in objs if o["type"] != "sketch"]
        # Intent words must come from the user's own prompt, not the injected
        # document context (whose prose mentions add_hole / set_color / ...).
        t = text.lower()
        idx = t.find("modify the existing model")
        user = t[:idx] if idx != -1 else t

        if not objs:
            return {"text": "The document has no objects I can modify - "
                            "build a design first, then tell me what to change.",
                    "tool_calls": []}

        for color, rgb in self._COLORS.items():
            if color in user:
                if not solids:
                    break
                return {"text": "Recoloring the existing model %s." % color,
                        "tool_calls": [{"name": "set_color", "arguments": {
                            "target": o["name"], "color": rgb}}
                            for o in solids]}

        if "hole" in user or "drill" in user:
            m = re.search(r"(\d+(?:\.\d+)?)\s*mm", user)
            r = round(float(m.group(1)) / 2.0, 2) if m else 6
            if not solids:
                return {"text": "Nothing solid to drill into.", "tool_calls": []}
            return {"text": "Drilling a %g mm hole through the model." % (r * 2),
                    "tool_calls": [{"name": "add_hole", "arguments": {
                        "target": solids[0]["name"], "radius": r,
                        "through": True}}]}

        if "fillet" in user or "round" in user:
            if not solids:
                return {"text": "Nothing solid to fillet.", "tool_calls": []}
            return {"text": "Rounding the sharp edges of the model.",
                    "tool_calls": [{"name": "add_fillet", "arguments": {
                        "target": solids[0]["name"], "radius": 2}}]}

        if "chamfer" in user or "bevel" in user:
            if not solids:
                return {"text": "Nothing solid to chamfer.", "tool_calls": []}
            return {"text": "Beveling the edges of the model.",
                    "tool_calls": [{"name": "add_chamfer", "arguments": {
                        "target": solids[0]["name"], "size": 2}}]}

        if any(k in user for k in ("bigger", "larger", "scale up", "grow",
                                   "taller", "wider", "longer", "thicker")):
            return self._scale_modify(solids, 1.2, "bigger")
        if any(k in user for k in ("smaller", "shrink", "scale down")):
            return self._scale_modify(solids, 0.8, "smaller")

        if "move" in user or "shift" in user or "translate" in user:
            if not solids:
                return {"text": "Nothing solid to move.", "tool_calls": []}
            dirs = {"up": (0, 0, 1), "down": (0, 0, -1), "left": (-1, 0, 0),
                    "right": (1, 0, 0), "forward": (0, 1, 0),
                    "back": (0, -1, 0), "backward": (0, -1, 0)}
            d = (1, 0, 0)
            for k, v in dirs.items():
                if k in user:
                    d = v
                    break
            m = re.search(r"(\d+(?:\.\d+)?)\s*mm", user)
            mag = float(m.group(1)) if m else 20
            return {"text": "Moving the model by [%g, %g, %g] mm." % (
                        d[0] * mag, d[1] * mag, d[2] * mag),
                    "tool_calls": [{"name": "move_by", "arguments": {
                        "target": solids[0]["name"],
                        "delta": [d[0] * mag, d[1] * mag, d[2] * mag]}}]}

        # An explicit request for a brand-new part ("create/build/design a
        # ...") is not an edit of the existing model - delegate to the
        # fresh-build planner. Reset the doc first so the new part is built
        # cleanly (the modify system prompt allows recreating from scratch
        # when the user explicitly asks for a new part).
        if (re.match(r"^(create|build|design|make)\s+(a|an|the|me)?\s*", user)
                and not any(k in user for k in ("hole", "fillet", "chamfer",
                                                "bevel", "bigger", "smaller",
                                                "larger", "move", "shift",
                                                "translate", "color", "red",
                                                "blue", "green"))):
            fresh = self._plan(user.strip())
            if fresh.get("tool_calls"):
                fresh["tool_calls"] = [{"name": "reset_doc",
                                         "arguments": {}}] + fresh["tool_calls"]
                fresh["text"] = "Building a brand-new part: " + fresh["text"]
                return fresh

        return {"text": "Tell me what to change - e.g. 'make it bigger', "
                        "'change the color to red', 'drill a hole', "
                        "'round the edges', or 'move it up 20 mm'.",
                "tool_calls": []}

    def _scale_modify(self, solids, factor, label):
        calls = []
        for o in solids:
            dims = o.get("dims") or []
            if o["type"] == "box" and len(dims) >= 3:
                for prop, i in (("length", 0), ("width", 1), ("height", 2)):
                    calls.append({"name": "edit_existing", "arguments": {
                        "target": o["name"], "property": prop,
                        "value": round(dims[i] * factor, 1)}})
            elif o["type"] in ("cylinder", "cone") and len(dims) >= 2:
                calls.append({"name": "edit_existing", "arguments": {
                    "target": o["name"], "property": "radius",
                    "value": round(dims[0] * factor, 1)}})
                calls.append({"name": "edit_existing", "arguments": {
                    "target": o["name"], "property": "height",
                    "value": round(dims[1] * factor, 1)}})
            elif o["type"] == "sphere" and dims:
                calls.append({"name": "edit_existing", "arguments": {
                    "target": o["name"], "property": "radius",
                    "value": round(dims[0] * factor, 1)}})
            elif o["type"] in ("pad", "solid") and dims:
                # PartDesign pads have a Length property (their thickness);
                # scaling it is a real parametric edit on the existing body.
                calls.append({"name": "edit_existing", "arguments": {
                    "target": o["name"], "property": "length",
                    "value": round(dims[0] * factor, 1)}})
        if not calls:
            return {"text": "Nothing to resize - the model has no "
                            "dimensioned solid objects.", "tool_calls": []}
        verb = "scaling up by 20%" if factor > 1 else "scaling down to 80%"
        return {"text": "Making the existing model %s (%s)." % (label, verb),
                "tool_calls": calls}

    def _modify_objects(self, text):
        """Parse the OBJECTS IN DOCUMENT section the server embeds into a
        follow-up build prompt. Returns [{'name', 'type', 'dims'}] with the
        document's real object names."""
        import re
        objs = []
        in_section = False
        for line in (text or "").splitlines():
            s = line.strip()
            if s.startswith("OBJECTS IN DOCUMENT"):
                in_section = True
                continue
            if in_section:
                if not s:
                    break
                parts = [p.strip() for p in s.split("|")]
                if len(parts) >= 2 and re.match(r"^[A-Za-z0-9_]+$", parts[0]):
                    dims = []
                    if len(parts) > 2 and parts[2]:
                        for x in parts[2].split(","):
                            try:
                                dims.append(float(x))
                            except ValueError:
                                pass
                    objs.append({"name": parts[0], "type": parts[1],
                                 "dims": dims})
        return objs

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
                 "arguments": {"radius": 10, "height": 200,
                               "position": [-100, 0, 10],
                               "rotation_axis": [0, 1, 0],
                               "rotation_angle": 90}},
            ],
        }

    def _hole_plan(self):
        return {
            "text": "Cutting a 12 mm diameter hole through a 100 x 50 x 10 mm "
                    "plate with a boolean cut.",
            "tool_calls": [
                {"name": "create_box",
                 "arguments": {"name": "Block", "length": 100,
                               "width": 50, "height": 10,
                               "position": [-50, -25, 0]}},
                {"name": "add_hole",
                 "arguments": {"target": "Block", "radius": 5, "through": True,
                               "position": [0, 0]}},
            ],
        }

    def _table_plan(self, text=""):
        # FreeCAD anchors Part::Box at its corner and Part::Cylinder at its
        # base, so positions here are corner/base coordinates: the box top's
        # corner sits at [-600, -300, 700] (spans +-600 x +-300, z 700..740)
        # and each leg's base sits on the floor at z=0 (spans z 0..700).
        if "round" in (text or "").lower():
            return {
                "text": "Building a round table: a 1200 mm diameter, 40 mm "
                        "thick top with four 60 mm diameter, 700 mm tall "
                        "legs at the corners.",
                "tool_calls": [
                    {"name": "create_cylinder",
                     "arguments": {"radius": 600, "height": 40,
                                   "position": [0, 0, 700]}},
                    {"name": "create_cylinder",
                     "arguments": {"radius": 30, "height": 700,
                                   "position": [382, 382, 0]}},
                    {"name": "create_cylinder",
                     "arguments": {"radius": 30, "height": 700,
                                   "position": [-382, 382, 0]}},
                    {"name": "create_cylinder",
                     "arguments": {"radius": 30, "height": 700,
                                   "position": [382, -382, 0]}},
                    {"name": "create_cylinder",
                     "arguments": {"radius": 30, "height": 700,
                                   "position": [-382, -382, 0]}},
                ],
            }
        return {
            "text": "Building a table: 1200 x 600 x 40 mm top with four "
                    "60 mm diameter, 700 mm tall legs.",
            "tool_calls": [
                {"name": "create_box",
                 "arguments": {"length": 1200, "width": 600, "height": 40,
                               "position": [-600, -300, 700]}},
                {"name": "create_cylinder",
                 "arguments": {"radius": 30, "height": 700,
                               "position": [540, 240, 0]}},
                {"name": "create_cylinder",
                 "arguments": {"radius": 30, "height": 700,
                               "position": [-540, 240, 0]}},
                {"name": "create_cylinder",
                 "arguments": {"radius": 30, "height": 700,
                               "position": [540, -240, 0]}},
                {"name": "create_cylinder",
                 "arguments": {"radius": 30, "height": 700,
                               "position": [-540, -240, 0]}},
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
                               "position": [0, 0, 0]}},
                {"name": "create_box",
                 "arguments": {"length": "${arm_width}",
                               "width": "${arm_length}",
                               "height": "${thickness}",
                               "position": [0, 0, 0]}},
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

    def _bearing_housing_plan(self, text):
        """Bearing housing: outer cylinder + central bore + mounting ears + chamfers.
        Reads dimensions from the prompt; falls back to sensible defaults."""
        import re
        dims = CelidusAIServer.extract_dimensions(text)
        
        # Extract all numbers with mm
        nums = [float(m) for m in re.findall(r"(\d+(?:\.\d+)?)\s*mm", text)]
        # Also catch Ø/diameter notation: Ø50, Ø90, ⌀50
        bore_match = re.search(r"[Ø⌀\u00d8]?\s*(\d+)\s*(?:mm)?\s*(?:through.bore|bore|hole)",
                               text, re.IGNORECASE)
        outer_match = re.search(r"outer.*?(\d+)\s*mm|(\d+)\s*mm.*?outer",
                                text, re.IGNORECASE)
        len_match   = re.search(r"length\s+of\s+(\d+)\s*mm|(\d+)\s*mm.*?length",
                                text, re.IGNORECASE)
        ear_match   = re.search(r"[Ø⌀\u00d8]?\s*(\d+)\s*mm.*?(?:ear|mount)|"
                                r"(?:ear|mount).*?[Ø⌀\u00d8]?\s*(\d+)\s*mm",
                                text, re.IGNORECASE)
        cham_match  = re.search(r"(\d+)\s*mm\s*chamfer|chamfer.*?(\d+)\s*mm",
                                text, re.IGNORECASE)

        # Defaults matching the example prompt
        outer_r  = 45.0   # outer radius → 90 mm diameter
        length   = 60.0
        bore_r   = 25.0   # bore radius → 50 mm diameter
        ear_w    = 20.0   # ear width
        ear_h    = 20.0   # ear height (sticks out from cylinder)
        ear_hole = 5.0    # ear hole radius → 10 mm diameter
        chamfer  = 3.0

        # Apply extracted values
        if outer_match:
            v = float(outer_match.group(1) or outer_match.group(2))
            outer_r = v / 2.0
        elif nums and max(nums) >= 80:
            outer_r = max(nums) / 2.0

        if len_match:
            length = float(len_match.group(1) or len_match.group(2))
        elif dims.get("length"):
            length = dims["length"]

        if bore_match:
            bore_r = float(bore_match.group(1)) / 2.0
        elif len(nums) >= 2:
            sorted_nums = sorted(nums)
            bore_r = sorted_nums[len(sorted_nums)//2] / 2.0

        if ear_match:
            v = float(next(g for g in ear_match.groups() if g))
            ear_hole = v / 2.0
        else:
            # Default: 10mm diameter = 5mm radius
            ear_hole = 5.0

        if cham_match:
            chamfer = float(cham_match.group(1) or cham_match.group(2))

        ear_offset = outer_r + ear_h / 2.0
        desc = ("Building bearing housing: Ø%.0fmm outer, %.0fmm long, "
                "Ø%.0fmm bore, 2 × mounting ears (Ø%.0fmm holes), "
                "%.0fmm chamfer." % (
                    outer_r*2, length, bore_r*2, ear_hole*2, chamfer))

        return {
            "text": desc,
            "tool_calls": [
                # ── 1. Main cylindrical body ──────────────────────────────
                {"name": "new_body", "arguments": {"name": "Housing"}},
                {"name": "sketch_circle", "arguments": {
                    "body": "Housing", "radius": outer_r, "name": "OuterProfile"}},
                {"name": "add_pad", "arguments": {
                    "body": "Housing", "sketch": "OuterProfile",
                    "length": length, "name": "MainCylinder"}},

                # ── 2. Central through-bore ───────────────────────────────
                {"name": "sketch_circle", "arguments": {
                    "body": "Housing", "radius": bore_r,
                    "name": "BoreProfile"}},
                {"name": "add_pocket", "arguments": {
                    "body": "Housing", "sketch": "BoreProfile",
                    "length": length, "through": True, "name": "Bore"}},

                # ── 3. Mounting ear LEFT ──────────────────────────────────
                {"name": "new_body", "arguments": {"name": "EarL"}},
                {"name": "sketch_rectangle", "arguments": {
                    "body": "EarL",
                    "length": length, "width": ear_w,
                    "position": [0, -(outer_r + ear_h / 2.0), 0],
                    "name": "EarLProfile"}},
                {"name": "add_pad", "arguments": {
                    "body": "EarL", "sketch": "EarLProfile",
                    "length": ear_w, "name": "EarLPad"}},

                # ── 4. Ear LEFT hole ──────────────────────────────────────
                {"name": "sketch_circle", "arguments": {
                    "body": "EarL", "radius": ear_hole,
                    "name": "EarLHoleProfile"}},
                {"name": "add_pocket", "arguments": {
                    "body": "EarL", "sketch": "EarLHoleProfile",
                    "length": ear_w, "through": True, "name": "EarLHole"}},

                # ── 5. Mounting ear RIGHT (mirrored) ──────────────────────
                {"name": "new_body", "arguments": {"name": "EarR"}},
                {"name": "sketch_rectangle", "arguments": {
                    "body": "EarR",
                    "length": length, "width": ear_w,
                    "position": [0, outer_r, 0],
                    "name": "EarRProfile"}},
                {"name": "add_pad", "arguments": {
                    "body": "EarR", "sketch": "EarRProfile",
                    "length": ear_w, "name": "EarRPad"}},

                # ── 6. Ear RIGHT hole ─────────────────────────────────────
                {"name": "sketch_circle", "arguments": {
                    "body": "EarR", "radius": ear_hole,
                    "name": "EarRHoleProfile"}},
                {"name": "add_pocket", "arguments": {
                    "body": "EarR", "sketch": "EarRHoleProfile",
                    "length": ear_w, "through": True, "name": "EarRHole"}},

                # ── 7. Chamfer on outer circular edges ────────────────────
                {"name": "add_chamfer", "arguments": {
                    "target": "Housing", "size": chamfer}},
            ],
            "params": {
                "outer_radius": outer_r,
                "length": length,
                "bore_radius": bore_r,
                "ear_hole_radius": ear_hole,
                "chamfer": chamfer,
            }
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
                               "position": [0, 0, 0]}},
                {"name": "create_cylinder",
                 "arguments": {"radius": 15, "height": 50,
                               "position": [0, 0, 30]}},
                {"name": "create_cylinder",
                 "arguments": {"radius": 10, "height": 40,
                               "position": [0, 0, 80]}},
            ],
        }

    def _crankshaft_plan(self):
        # Four-throw inline crankshaft matching the FreeCAD-library
        # CrankShaft.FCStd (Mechanical Parts/Automotive) proportions: a
        # \u00d863 main journal along X with \u00d863 stub ends (542 mm
        # total), four throws at 138 mm spacing, each with two 148 x 160 x 19
        # crank webs carrying a \u00d824 crank pin offset 106.5 mm from the
        # centreline (throws 1+3 pins down, 2+4 pins up - firing order
        # 1-3-4-2); the web extends opposite each pin as the counterweight.
        # The journal runs the full length through every web and the pins
        # overlap both webs of their throw, so the single fuse_many yields
        # one continuous solid Crankshaft.
        J_R = 31.5    # \u00d863 main journal radius
        P_R = 12.0    # \u00d824 crank pin radius
        WEB_W = 148.0  # crank web width (Y)
        WEB_H = 160.0  # crank web height (Z)
        WEB_T = 19.0   # crank web thickness (X)
        CRANK = 106.5  # pin offset from the shaft centreline
        STUB = 45.0    # \u00d863 stub end length
        throw_x = [-207.0, -69.0, 69.0, 207.0]
        calls = []
        # one continuous \u00d863 journal + stub ends. The driver's placement
        # pivots at the cylinder base: a 90\u00b0 rotation about Y extends
        # the height in +X from the position.
        front = throw_x[0] - WEB_T - STUB
        rear = throw_x[-1] + WEB_T + STUB
        calls.append({"name": "create_cylinder", "arguments": {
            "radius": J_R, "height": rear - front,
            "position": [front, 0, 0],
            "rotation_axis": [0, 1, 0], "rotation_angle": 90,
            "name": "Journal"}})
        for ti, x in enumerate(throw_x, start=1):
            up = ti in (2, 4)  # throws 2+4 pins up, 1+3 pins down
            z_web = 35.0 if up else -35.0   # web centre (web spans 160 mm)
            z_pin = CRANK if up else -CRANK
            # two crank webs per throw, the web opposite the pin forming the
            # counterweight lobe
            for side, x0 in (("A", x - WEB_T), ("B", x)):
                calls.append({"name": "create_box", "arguments": {
                    "length": WEB_T, "width": WEB_W, "height": WEB_H,
                    "position": [x0, -WEB_W / 2.0, z_web - WEB_H / 2.0],
                    "name": "Web%d%s" % (ti, side)}})
            # crank pin through both webs of the throw (rotated about Y so
            # its height runs along X, overlapping each 19 mm web)
            calls.append({"name": "create_cylinder", "arguments": {
                "radius": P_R, "height": 2.0 * WEB_T + 24.0,
                "position": [x - WEB_T - 12.0, 0, z_pin],
                "rotation_axis": [0, 1, 0], "rotation_angle": 90,
                "name": "Pin%d" % ti}})
        all_names = [c["arguments"]["name"] for c in calls]
        calls.append({"name": "fuse_many",
                      "arguments": {"objects": all_names,
                                    "name": "Crankshaft"}})
        return {
            "text": "Building a four-throw inline crank shaft matching the "
                    "library CrankShaft.FCStd (Mechanical Parts/Automotive) "
                    "proportions: a \u00d863 main journal with \u00d863 stub "
                    "ends (542 mm total), four throws at 138 mm spacing, "
                    "148 x 160 x 19 mm crank webs carrying \u00d824 crank "
                    "pins offset 106.5 mm from the centreline (throws 1+3 "
                    "pins down, 2+4 pins up - firing order 1-3-4-2), with the "
                    "web extending opposite each pin as the counterweight - "
                    "fused into one solid.",
            "tool_calls": calls,
        }

    def _bolt_plan(self):
        # M10 hex-head bolt built the way the library's Fasteners/Bolts &
        # Screws parts are: a hexagonal head prism + the threaded shaft in
        # one PartDesign body (shaft starts at the same base, so it fuses
        # into a single solid), with a chamfered shaft end.
        return {
            "text": "Building an M10 hex-head bolt: a 6 mm hex head "
                    "(\u00d816 across corners) on a \u00d810 x 44 mm shaft "
                    "with a chamfered end - one solid body.",
            "params": {"head_radius": 8, "head_thickness": 6,
                       "shaft_radius": 5, "shaft_length": 44},
            "tool_calls": [
                {"name": "new_body",
                 "arguments": {"name": "BoltBody"}},
                {"name": "add_prism",
                 "arguments": {"body": "BoltBody",
                               "circumradius": "${head_radius}",
                               "height": "${head_thickness}",
                               "polygon": 6,
                               "position": [0, 0, 0], "name": "Head"}},
                {"name": "add_cylinder",
                 "arguments": {"body": "BoltBody",
                               "radius": "${shaft_radius}",
                               "height": "${shaft_length}",
                               "position": [0, 0, 0], "name": "Shaft"}},
                {"name": "add_chamfer_feature",
                 "arguments": {"body": "BoltBody", "feature": "Shaft",
                               "size": 0.8, "name": "Chamfer"}},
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

    def _generic_plan(self, text):
        """Parse ANY natural language description into a FreeCAD tool-call plan.
        Understands both casual (\"make me a round thing\") and engineering
        (\"M6x20 hex bolt, 10mm head height\") language. Also recognizes
        common real-world objects and decomposes them into primitives."""
        import re
        t = text.lower()

        # Extract all dimensions from text
        dims = CelidusAIServer.extract_dimensions(text)
        length = dims.get("length", 0)
        width = dims.get("width", 0)
        height = dims.get("height", 0)
        radius = dims.get("radius", 0)
        diameter = dims.get("diameter", 0)
        thickness = dims.get("thickness", 0)
        depth = dims.get("depth", 0)

        # Also extract bare numbers with mm
        all_nums = [float(m) for m in re.findall(r"(\d+(?:\.\d+)?)\s*mm", text)]

        # Convert diameter to radius
        if diameter > 0 and radius == 0:
            radius = diameter / 2.0

        # ---- Real-world object recognition ----
        # Map common nouns to multi-primitive plans BEFORE falling through
        # to the basic shape detection, so "create a cup" doesn't become a
        # generic box.

        # ── Complex Living/Organic Objects ──────────────────────────────────
        
        # Human body / figure / mannequin - more realistic proportions
        if any(k in t for k in ("human body", "human figure", "person",
                                 "human", "body", "mannequin", "figure",
                                 "humanoid")):
            return {
                "text": "Building human figure: head, torso, limbs with proper joints.",
                "tool_calls": [
                    # Head (sphere with slight oval)
                    {"name": "create_sphere", "arguments": {
                        "radius": 100, "position": [0, 0, 1500], "name": "Head"}},
                    
                    # Neck
                    {"name": "create_cylinder", "arguments": {
                        "radius": 40, "height": 100,
                        "position": [0, 0, 1400], "name": "Neck"}},
                    {"name": "add_fillet", "arguments": {
                        "target": "Neck", "radius": 15}},
                    
                    # Torso (tapered box for chest/waist)
                    {"name": "new_body", "arguments": {"name": "TorsoBody"}},
                    {"name": "sketch_rectangle", "arguments": {
                        "body": "TorsoBody", "length": 400, "width": 250,
                        "centered": True, "name": "ChestProfile"}},
                    {"name": "add_pad", "arguments": {
                        "body": "TorsoBody", "sketch": "ChestProfile",
                        "length": 600, "name": "Torso"}},
                    {"name": "add_fillet", "arguments": {
                        "target": "TorsoBody", "radius": 30}},
                    
                    # Arms (tapered cylinders)
                    {"name": "create_cylinder", "arguments": {
                        "radius": 40, "height": 550,
                        "position": [-280, 0, 850], "name": "ArmL"}},
                    {"name": "create_cylinder", "arguments": {
                        "radius": 40, "height": 550,
                        "position": [280, 0, 850], "name": "ArmR"}},
                    
                    # Legs (tapered cylinders)
                    {"name": "create_cylinder", "arguments": {
                        "radius": 60, "height": 800,
                        "position": [-100, 0, 0], "name": "LegL"}},
                    {"name": "create_cylinder", "arguments": {
                        "radius": 60, "height": 800,
                        "position": [100, 0, 0], "name": "LegR"}},
                    
                    # Feet (simplified)
                    {"name": "create_box", "arguments": {
                        "length": 100, "width": 250, "height": 40,
                        "position": [-150, -40, 0], "name": "FootL"}},
                    {"name": "create_box", "arguments": {
                        "length": 100, "width": 250, "height": 40,
                        "position": [50, -40, 0], "name": "FootR"}},
                    {"name": "add_fillet", "arguments": {
                        "target": "FootL", "radius": 15}},
                    {"name": "add_fillet", "arguments": {
                        "target": "FootR", "radius": 15}},
                ],
            }

        # Animals (dog/cat/quadruped) - simplified
        if any(k in t for k in ("dog", "cat", "animal", "lion", "tiger",
                                 "horse", "elephant", "bear", "wolf", "fox",
                                 "deer", "cow", "sheep")):
            name = "dog" if "dog" in t else "cat" if "cat" in t else "animal"
            return {
                "text": f"Building a {name}: body + head + legs.",
                "tool_calls": [
                    {"name": "create_box", "arguments": {"length": 300, "width": 120, "height": 150, "position": [-150, -60, 100], "name": "Body"}},
                    {"name": "create_sphere", "arguments": {"radius": 70, "position": [180, 0, 180], "name": "Head"}},
                    {"name": "create_cylinder", "arguments": {"radius": 18, "height": 100, "position": [-100, -30, 0], "name": "LegFL"}},
                    {"name": "create_cylinder", "arguments": {"radius": 18, "height": 100, "position": [100, -30, 0], "name": "LegRL"}},
                ],
            }

        # ── Vehicles ────────────────────────────────────────────────────────
        
        # Car / automobile - realistic using sketches and curves
        if any(k in t for k in ("car", "automobile", "vehicle", "sedan",
                                 "truck", "van", "suv")):
            return {
                "text": "Building a realistic car: body profile → pad, wheels with fillets.",
                "tool_calls": [
                    # Main body using a realistic profile sketch
                    {"name": "new_body", "arguments": {"name": "CarBody"}},
                    {"name": "sketch_rectangle", "arguments": {
                        "body": "CarBody", "length": 4000, "width": 1800,
                        "centered": True, "name": "BaseProfile"}},
                    {"name": "add_pad", "arguments": {
                        "body": "CarBody", "sketch": "BaseProfile",
                        "length": 1400, "name": "MainBody"}},
                    
                    # Windshield/cabin slope using a chamfer-like approach
                    {"name": "sketch_rectangle", "arguments": {
                        "body": "CarBody", "length": 1200, "width": 1600,
                        "centered": True, "position": [600, 0, 1400],
                        "name": "RoofProfile"}},
                    {"name": "add_pad", "arguments": {
                        "body": "CarBody", "sketch": "RoofProfile",
                        "length": 800, "name": "Cabin"}},
                    
                    # Round all edges for car-like appearance
                    {"name": "add_fillet", "arguments": {
                        "target": "CarBody", "radius": 150}},
                    
                    # Front wheel
                    {"name": "create_cylinder", "arguments": {
                        "radius": 350, "height": 250,
                        "position": [-1200, -1100, 200], "name": "WheelFL"}},
                    {"name": "add_fillet", "arguments": {
                        "target": "WheelFL", "radius": 40}},
                    
                    # Rear wheel
                    {"name": "create_cylinder", "arguments": {
                        "radius": 350, "height": 250,
                        "position": [1000, -1100, 200], "name": "WheelRL"}},
                    {"name": "add_fillet", "arguments": {
                        "target": "WheelRL", "radius": 40}},
                ],
            }

        # Airplane / aircraft - realistic fuselage with tapered nose
        if any(k in t for k in ("airplane", "plane", "aircraft", "jet")):
            return {
                "text": "Building an airplane: streamlined fuselage + swept wings + tail.",
                "tool_calls": [
                    # Fuselage body using revolve for smooth shape
                    {"name": "new_body", "arguments": {"name": "PlaneBody"}},
                    {"name": "sketch_circle", "arguments": {
                        "body": "PlaneBody", "radius": 100, "name": "FuselageProfile"}},
                    {"name": "add_pad", "arguments": {
                        "body": "PlaneBody", "sketch": "FuselageProfile",
                        "length": 800, "name": "MainFuselage"}},
                    
                    # Tapered nose cone
                    {"name": "create_cone", "arguments": {
                        "radius1": 100, "radius2": 15, "height": 200,
                        "position": [0, 0, 800], "name": "NoseCone"}},
                    {"name": "add_fillet", "arguments": {
                        "target": "NoseCone", "radius": 20}},
                    
                    # Wings with proper airfoil shape (thin swept box)
                    {"name": "create_box", "arguments": {
                        "length": 2000, "width": 100, "height": 30,
                        "position": [-1000, -50, 350], "name": "Wings"}},
                    {"name": "add_fillet", "arguments": {
                        "target": "Wings", "radius": 15}},
                    
                    # Tail assembly
                    {"name": "create_box", "arguments": {
                        "length": 300, "width": 50, "height": 15,
                        "position": [-150, -25, 700], "name": "HorizontalStabilizer"}},
                    {"name": "create_box", "arguments": {
                        "length": 30, "width": 150, "height": 200,
                        "position": [-15, -75, 650], "name": "VerticalStabilizer"}},
                    {"name": "add_fillet", "arguments": {
                        "target": "VerticalStabilizer", "radius": 10}},
                ],
            }

        # Rocket / missile - simplified
        if any(k in t for k in ("rocket", "missile", "spacecraft")):
            return {
                "text": "Building a rocket: body + nose + fins.",
                "tool_calls": [
                    {"name": "create_cylinder", "arguments": {"radius": 30, "height": 400, "name": "RocketBody"}},
                    {"name": "create_cone", "arguments": {"radius1": 30, "radius2": 0, "height": 100, "position": [0, 0, 400], "name": "Nose"}},
                    {"name": "create_box", "arguments": {"length": 10, "width": 60, "height": 80, "position": [30, -30, 0], "name": "Fin"}},
                ],
            }

        # Cup / mug / vase / bowl (hollow cylinder)
        if any(k in t for k in ("cup", "mug", "vase", "bowl", "pot",
                                 "bucket", "can", "jar", "container")):
            R = radius or 30
            H = height or (R * 2.5 if "vase" in t else R * 2)
            wall = thickness or max(2, R * 0.1)
            desc = "Building a cup/container: R=%.1f, H=%.1f, wall=%.1f mm" % (R, H, wall)
            return {"text": desc, "tool_calls": [
                {"name": "create_cylinder", "arguments": {
                    "radius": R, "height": H, "name": "Outer"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": R - wall, "height": H - wall,
                    "position": [0, 0, wall], "name": "Inner"}},
                {"name": "cut", "arguments": {
                    "base": "Outer", "tool": "Inner", "name": "Cup"}},
            ]}

        # Hook / coat hook / wall hook
        if "hook" in t:
            R = radius or 8
            H = height or 60
            desc = "Building a hook: shaft H=%.1f, curve R=%.1f mm" % (H, R)
            return {"text": desc, "tool_calls": [
                {"name": "create_cylinder", "arguments": {
                    "radius": R, "height": H, "name": "Shaft"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": R, "height": R * 4,
                    "position": [0, 0, H], "name": "Arm"}},
                {"name": "create_sphere", "arguments": {
                    "radius": R * 1.5, "position": [0, 0, H + R * 4],
                    "name": "Tip"}},
                {"name": "fuse", "arguments": {
                    "base": "Shaft", "tool": "Arm", "name": "HookBase"}},
                {"name": "fuse", "arguments": {
                    "base": "HookBase", "tool": "Tip", "name": "Hook"}},
            ]}

        # Shelf / bookshelf
        if "shelf" in t or "bookshelf" in t:
            L = length or 400
            W = width or 200
            T = thickness or 15
            desc = "Building a shelf: %g x %g x %g mm" % (L, W, T)
            return {"text": desc, "tool_calls": [
                {"name": "create_box", "arguments": {
                    "length": L, "width": W, "height": T, "name": "ShelfBoard"}},
                {"name": "create_box", "arguments": {
                    "length": T, "width": W, "height": L * 0.4,
                    "position": [0, 0, -(L * 0.4)], "name": "BracketL"}},
                {"name": "create_box", "arguments": {
                    "length": T, "width": W, "height": L * 0.4,
                    "position": [L - T, 0, -(L * 0.4)], "name": "BracketR"}},
                {"name": "fuse", "arguments": {
                    "base": "ShelfBoard", "tool": "BracketL",
                    "name": "ShelfPartial"}},
                {"name": "fuse", "arguments": {
                    "base": "ShelfPartial", "tool": "BracketR",
                    "name": "Shelf"}},
            ]}

        # Knob / handle / doorknob
        if any(k in t for k in ("knob", "doorknob", "handle", "door handle")):
            R = radius or 15
            desc = "Building a knob: R=%.1f mm" % R
            return {"text": desc, "tool_calls": [
                {"name": "create_sphere", "arguments": {
                    "radius": R, "position": [0, 0, R + 15], "name": "Head"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": R * 0.3, "height": 15, "name": "Stem"}},
                {"name": "fuse", "arguments": {
                    "base": "Head", "tool": "Stem", "name": "Knob"}},
            ]}

        # Funnel / cone-shaped
        if "funnel" in t:
            R = radius or 40
            H = height or 80
            desc = "Building a funnel: top R=%.1f, H=%.1f mm" % (R, H)
            return {"text": desc, "tool_calls": [
                {"name": "create_cone", "arguments": {
                    "radius1": R, "radius2": R * 0.2, "height": H * 0.6,
                    "name": "Bowl"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": R * 0.2, "height": H * 0.4,
                    "position": [0, 0, -(H * 0.4)], "name": "Spout"}},
                {"name": "fuse", "arguments": {
                    "base": "Bowl", "tool": "Spout", "name": "FunnelSolid"}},
                {"name": "create_cone", "arguments": {
                    "radius1": R * 0.85, "radius2": R * 0.12,
                    "height": H * 0.55, "position": [0, 0, H * 0.03],
                    "name": "Hollow"}},
                {"name": "cut", "arguments": {
                    "base": "FunnelSolid", "tool": "Hollow",
                    "name": "Funnel"}},
            ]}

        # Wheel / tire
        if any(k in t for k in ("wheel", "tire", "tyre")):
            R = radius or 50
            desc = "Building a wheel: R=%.1f mm" % R
            return {"text": desc, "tool_calls": [
                {"name": "create_cylinder", "arguments": {
                    "radius": R, "height": R * 0.4, "name": "Rim"}},
                {"name": "add_hole", "arguments": {
                    "target": "Rim", "radius": R * 0.2, "through": True,
                    "position": [0, 0, R * 0.4]}},
                {"name": "add_fillet", "arguments": {
                    "target": "Rim", "radius": R * 0.05}},
            ]}

        # Frame / picture frame / window frame
        if "frame" in t:
            L = length or 200
            W = width or 150
            T = thickness or 15
            desc = "Building a frame: %g x %g, border %g mm" % (L, W, T)
            return {"text": desc, "tool_calls": [
                {"name": "create_box", "arguments": {
                    "length": L, "width": W, "height": T, "name": "Outer"}},
                {"name": "create_box", "arguments": {
                    "length": L - T * 2, "width": W - T * 2,
                    "height": T * 1.1,
                    "position": [T, T, -T * 0.05], "name": "Inner"}},
                {"name": "cut", "arguments": {
                    "base": "Outer", "tool": "Inner", "name": "Frame"}},
            ]}

        # Stand / pedestal / base with column
        if any(k in t for k in ("stand", "pedestal", "pillar", "column",
                                 "monument", "tower", "post")):
            R = radius or 20
            H = height or 120
            desc = "Building a stand/column: R=%.1f, H=%.1f mm" % (R, H)
            return {"text": desc, "tool_calls": [
                {"name": "create_cylinder", "arguments": {
                    "radius": R * 1.8, "height": H * 0.08, "name": "Base"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": R, "height": H * 0.84,
                    "position": [0, 0, H * 0.08], "name": "Column"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": R * 1.4, "height": H * 0.08,
                    "position": [0, 0, H * 0.92], "name": "Capital"}},
                {"name": "fuse", "arguments": {
                    "base": "Base", "tool": "Column", "name": "StandPart"}},
                {"name": "fuse", "arguments": {
                    "base": "StandPart", "tool": "Capital", "name": "Stand"}},
            ]}

        # Spacer / washer / bushing
        if any(k in t for k in ("spacer", "washer", "bushing", "collar",
                                 "sleeve")):
            R = radius or 12
            H = height or thickness or 5
            inner = R * 0.5
            desc = "Building a spacer/washer: OD=%.1f, H=%.1f mm" % (R * 2, H)
            return {"text": desc, "tool_calls": [
                {"name": "create_cylinder", "arguments": {
                    "radius": R, "height": H, "name": "Disc"}},
                {"name": "add_hole", "arguments": {
                    "target": "Disc", "radius": inner, "through": True,
                    "position": [0, 0, H]}},
            ]}

        # Clamp / vice / clip
        if any(k in t for k in ("clamp", "vice", "clip", "gripper")):
            L = length or 80
            W = width or 30
            H = height or 40
            T = thickness or 8
            desc = "Building a C-clamp: %g x %g x %g mm" % (L, W, H)
            return {"text": desc, "tool_calls": [
                {"name": "create_box", "arguments": {
                    "length": L, "width": W, "height": T, "name": "Bottom"}},
                {"name": "create_box", "arguments": {
                    "length": T, "width": W, "height": H,
                    "position": [0, 0, 0], "name": "Back"}},
                {"name": "create_box", "arguments": {
                    "length": L * 0.6, "width": W, "height": T,
                    "position": [0, 0, H - T], "name": "Top"}},
                {"name": "fuse", "arguments": {
                    "base": "Bottom", "tool": "Back", "name": "ClampPart"}},
                {"name": "fuse", "arguments": {
                    "base": "ClampPart", "tool": "Top", "name": "Clamp"}},
            ]}

        # Bearing / ring bearing
        if "bearing" in t:
            R = radius or 25
            H = height or 10
            desc = "Building a bearing ring: OD=%.1f, H=%.1f mm" % (R * 2, H)
            return {"text": desc, "tool_calls": [
                {"name": "create_cylinder", "arguments": {
                    "radius": R, "height": H, "name": "OuterRing"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": R * 0.7, "height": H * 1.1,
                    "position": [0, 0, -H * 0.05], "name": "Cavity"}},
                {"name": "cut", "arguments": {
                    "base": "OuterRing", "tool": "Cavity",
                    "name": "BearingOuter"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": R * 0.5, "height": H, "name": "InnerRing"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": R * 0.3, "height": H * 1.1,
                    "position": [0, 0, -H * 0.05], "name": "Bore"}},
                {"name": "cut", "arguments": {
                    "base": "InnerRing", "tool": "Bore",
                    "name": "BearingInner"}},
            ]}

        # Staircase / steps
        if any(k in t for k in ("stair", "stairs", "staircase", "steps",
                                 "step")):
            W = width or 200
            D = depth or 250
            H = height or 150
            n_steps = 5
            step_h = H / n_steps
            step_d = D / n_steps
            desc = "Building stairs: %d steps, %g mm total height" % (n_steps, H)
            calls = []
            for i in range(n_steps):
                calls.append({"name": "create_box", "arguments": {
                    "length": W, "width": step_d,
                    "height": step_h * (i + 1),
                    "position": [0, step_d * i, 0],
                    "name": "Step%d" % (i + 1)}})
            # fuse them all together
            if len(calls) > 1:
                calls.append({"name": "fuse", "arguments": {
                    "base": "Step1", "tool": "Step2", "name": "Stair12"}})
                for i in range(2, n_steps):
                    calls.append({"name": "fuse", "arguments": {
                        "base": "Stair%d%d" % (i - 1, i),
                        "tool": "Step%d" % (i + 1),
                        "name": "Stair%d%d" % (i, i + 1)}})
            return {"text": desc, "tool_calls": calls}

        # Pipe elbow / pipe fitting
        if any(k in t for k in ("elbow", "pipe fitting", "pipe bend")):
            R = radius or 15
            desc = "Building a pipe elbow: R=%.1f mm" % R
            return {"text": desc, "tool_calls": [
                {"name": "create_cylinder", "arguments": {
                    "radius": R, "height": R * 3, "name": "Arm1"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": R, "height": R * 3,
                    "position": [0, 0, R * 3], "name": "Arm2"}},
                {"name": "create_sphere", "arguments": {
                    "radius": R * 1.2, "position": [0, 0, R * 3],
                    "name": "Joint"}},
                {"name": "fuse", "arguments": {
                    "base": "Arm1", "tool": "Joint", "name": "ElbowPart"}},
                {"name": "fuse", "arguments": {
                    "base": "ElbowPart", "tool": "Arm2", "name": "Elbow"}},
            ]}

        # Lid / cap / cover
        if any(k in t for k in ("lid", "cap", "cover", "plug")):
            R = radius or 25
            H = height or thickness or 5
            desc = "Building a cap/lid: R=%.1f, H=%.1f mm" % (R, H)
            return {"text": desc, "tool_calls": [
                {"name": "create_cylinder", "arguments": {
                    "radius": R, "height": H, "name": "Top"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": R * 0.9, "height": H * 1.5,
                    "position": [0, 0, -H * 1.5], "name": "Skirt"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": R * 0.8, "height": H * 1.4,
                    "position": [0, 0, -(H * 1.4 - 0.1)], "name": "SkirtHollow"}},
                {"name": "fuse", "arguments": {
                    "base": "Top", "tool": "Skirt", "name": "CapSolid"}},
                {"name": "cut", "arguments": {
                    "base": "CapSolid", "tool": "SkirtHollow",
                    "name": "Cap"}},
            ]}

        # Hinge
        if "hinge" in t:
            L = length or 60
            W = width or 30
            T = thickness or 3
            desc = "Building a hinge: %g x %g mm plates" % (L, W)
            return {"text": desc, "tool_calls": [
                {"name": "create_box", "arguments": {
                    "length": L, "width": W, "height": T, "name": "Plate1"}},
                {"name": "create_box", "arguments": {
                    "length": L, "width": W, "height": T,
                    "position": [0, W + 2, 0], "name": "Plate2"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": T, "height": L,
                    "position": [0, W, 0], "name": "Pin"}},
            ]}

        # Fin / blade / wing / airfoil
        if any(k in t for k in ("fin", "blade", "wing", "airfoil", "vane",
                                 "turbine")):
            L = length or 120
            W = width or 40
            H = height or 5
            desc = "Building a blade/fin: %g x %g x %g mm" % (L, W, H)
            return {"text": desc, "tool_calls": [
                {"name": "create_box", "arguments": {
                    "length": L, "width": W, "height": H, "name": "BladeCore"}},
                {"name": "add_fillet", "arguments": {
                    "target": "BladeCore", "radius": min(H, W) * 0.4}},
            ]}

        # Detect shape type from keywords
        is_round = any(k in t for k in ("round", "circular", "cylindrical",
                                         "ring", "disc", "disk", "wheel",
                                         "pipe", "tube", "rod", "shaft",
                                         "pin", "dowel", "axle"))
        is_hollow = any(k in t for k in ("hollow", "tube", "pipe", "shell",
                                          "ring", "washer", "bushing"))
        has_holes = any(k in t for k in ("hole", "bore", "drill", "through",
                                          "threaded"))
        is_flat = any(k in t for k in ("plate", "sheet", "panel", "base",
                                        "floor", "flat", "thin", "slab"))
        is_box = any(k in t for k in ("box", "cube", "rectangular", "block",
                                       "brick", "container", "case", "housing",
                                       "enclosure"))
        is_bracket = any(k in t for k in ("bracket", "l-shaped", "angle bracket",
                                           "support bracket", "clamp"))
        is_gear = any(k in t for k in ("gear", "cog", "sprocket", "pulley"))
        is_nut_bolt = any(k in t for k in ("bolt", "nut", "screw", "fastener",
                                            "hex", "hexagonal"))

        # Determine reasonable defaults if no dimensions given
        if not all_nums:
            if is_flat:
                length = length or 100
                width = width or 50
                height = height or thickness or 10
            elif is_round:
                radius = radius or 15
                height = height or 50
            elif is_box:
                length = length or 80
                width = width or 60
                height = height or 40
            elif is_bracket:
                length = length or 80
                width = width or 40
                height = height or 60
                thickness = thickness or 5
            elif is_nut_bolt:
                radius = radius or 5
                height = height or 20
            else:
                # Generic part - make a reasonable box
                length = length or 60
                width = width or 40
                height = height or 30
        else:
            # Assign numbers intelligently
            if len(all_nums) >= 3 and not radius:
                length = length or all_nums[0]
                width = width or all_nums[1]
                height = height or all_nums[2]
            elif len(all_nums) >= 2:
                if is_round:
                    radius = radius or all_nums[0] / 2.0
                    height = height or all_nums[1]
                else:
                    length = length or all_nums[0]
                    width = width or (all_nums[1] if len(all_nums) > 1
                                      else all_nums[0])
                    height = height or (all_nums[2] if len(all_nums) > 2
                                        else all_nums[0] * 0.3)
            elif len(all_nums) == 1:
                if is_round:
                    radius = radius or all_nums[0] / 2.0
                    height = height or all_nums[0] * 2
                else:
                    length = length or all_nums[0]
                    width = width or all_nums[0] * 0.6
                    height = height or all_nums[0] * 0.3

        # Build the plan
        calls = []
        description = ""

        if is_nut_bolt:
            # Hexagonal bolt/nut
            head_r = radius or 5
            shaft_r = head_r * 0.6
            shaft_h = height or 20
            head_h = head_r * 0.7
            description = ("Building a hex bolt: head radius %.1f mm, "
                           "shaft radius %.1f mm, length %.1f mm"
                           % (head_r, shaft_r, shaft_h))
            calls = [
                {"name": "new_body", "arguments": {"name": "BoltBody"}},
                {"name": "sketch_polygon", "arguments": {
                    "body": "BoltBody", "radius": head_r, "sides": 6,
                    "name": "HeadSketch"}},
                {"name": "add_pad", "arguments": {
                    "body": "BoltBody", "sketch": "HeadSketch",
                    "length": head_h, "name": "Head"}},
                {"name": "sketch_circle", "arguments": {
                    "body": "BoltBody", "radius": shaft_r,
                    "name": "ShaftSketch", "z_offset": head_h}},
                {"name": "add_pad", "arguments": {
                    "body": "BoltBody", "sketch": "ShaftSketch",
                    "length": shaft_h, "name": "Shaft"}},
            ]

        elif is_bracket:
            # L-bracket
            L = length or 80
            W = width or 40
            T = thickness or 5
            H = height or 60
            description = ("Building an L-bracket: %g x %g x %g mm, "
                           "wall thickness %g mm" % (L, W, H, T))
            calls = [
                {"name": "create_box", "arguments": {
                    "length": L, "width": W, "height": T,
                    "name": "Base"}},
                {"name": "create_box", "arguments": {
                    "length": T, "width": W, "height": H,
                    "position": [0, 0, 0], "name": "Upright"}},
                {"name": "fuse", "arguments": {
                    "base": "Base", "tool": "Upright", "name": "Bracket"}},
            ]

        elif is_round and is_hollow:
            # Pipe / tube / ring / washer
            outer_r = radius or 20
            # Parse inner dimension from text
            inner_m = re.search(r"inner\s*(?:diameter|dia|d|r|radius)?\s*(?:of\s*)?(\d+(?:\.\d+)?)", t)
            if not inner_m:
                # Also try "8mm inner" pattern
                inner_m = re.search(r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*inner", t)
            if inner_m:
                inner_val = float(inner_m.group(1))
                inner_r = inner_val / 2.0 if inner_val > outer_r else inner_val
            else:
                inner_r = outer_r * 0.7
            # Parse outer dimension explicitly
            outer_m = re.search(r"outer\s*(?:diameter|dia|d|r|radius)?\s*(?:of\s*)?(\d+(?:\.\d+)?)", t)
            if not outer_m:
                outer_m = re.search(r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*outer", t)
            if outer_m:
                outer_val = float(outer_m.group(1))
                outer_r = outer_val / 2.0
            h = height or thickness or outer_r * 2
            description = ("Building a tube/pipe: outer R=%.1f mm, "
                           "inner R=%.1f mm, height=%.1f mm"
                           % (outer_r, inner_r, h))
            calls = [
                {"name": "create_cylinder", "arguments": {
                    "radius": outer_r, "height": h, "name": "Outer"}},
                {"name": "create_cylinder", "arguments": {
                    "radius": inner_r, "height": h * 1.1,
                    "position": [0, 0, -h * 0.05], "name": "Inner"}},
                {"name": "cut", "arguments": {
                    "base": "Outer", "tool": "Inner", "name": "Tube"}},
            ]

        elif is_round and not is_flat:
            # Solid cylinder / rod / shaft
            R = radius or 15
            H = height or R * 3
            description = ("Building a cylinder: radius=%.1f mm, "
                           "height=%.1f mm" % (R, H))
            calls = [
                {"name": "create_cylinder", "arguments": {
                    "radius": R, "height": H, "name": "Cylinder"}},
            ]

        elif is_flat or is_box:
            # Plate or box (with optional holes)
            L = length or 100
            W = width or 50
            H = height or (thickness or 10)
            description = ("Building a plate/block: %g x %g x %g mm"
                           % (L, W, H))
            calls = [
                {"name": "create_box", "arguments": {
                    "length": L, "width": W, "height": H, "name": "Block"}},
            ]
            # Add holes if requested
            if has_holes:
                hole_r = radius or 5
                description += " with a %.1f mm hole" % (hole_r * 2)
                calls.append({"name": "add_hole", "arguments": {
                    "target": "Block", "radius": hole_r, "through": True,
                    "position": [L / 2, W / 2, H]}})

            # Count requested holes
            hole_count_m = re.search(
                r"(\d+)\s*(?:holes?|bores?)", t)
            if hole_count_m and not has_holes:
                n = int(hole_count_m.group(1))
                hole_r = radius or 4
                description += " with %d holes (R=%.1f mm)" % (n, hole_r)
                # Distribute holes evenly
                margin = max(L, W) * 0.15
                for i in range(min(n, 8)):
                    x = margin + (L - 2 * margin) * (i % 4) / max(1, min(n, 4) - 1)
                    y = margin + (W - 2 * margin) * (i // 4) / max(1, (n + 3) // 4 - 1)
                    calls.append({"name": "add_hole", "arguments": {
                        "target": "Block", "radius": hole_r, "through": True,
                        "position": [x, y, H]}})

        elif is_gear:
            # Approximate gear as a cylinder with holes
            R = radius or 30
            H = height or 10
            description = "Building a gear approximation: R=%.1f, H=%.1f" % (R, H)
            calls = [
                {"name": "create_cylinder", "arguments": {
                    "radius": R, "height": H, "name": "GearBlank"}},
                {"name": "add_hole", "arguments": {
                    "target": "GearBlank", "radius": R * 0.2,
                    "through": True, "position": [0, 0, H]}},
            ]

        else:
            # Generic: create a box with the dimensions
            L = length or 60
            W = width or 40
            H = height or 30
            description = "Building: %g x %g x %g mm" % (L, W, H)
            calls = [
                {"name": "create_box", "arguments": {
                    "length": L, "width": W, "height": H, "name": "Part"}},
            ]
            if has_holes:
                hole_r = radius or 5
                calls.append({"name": "add_hole", "arguments": {
                    "target": "Part", "radius": hole_r,
                    "through": True,
                    "position": [L / 2, W / 2, H]}})

        # Add fillet if requested
        if any(k in t for k in ("fillet", "round", "smooth", "rounded")):
            target = calls[-1]["arguments"].get("name") or "Part"
            calls.append({"name": "add_fillet", "arguments": {
                "target": target, "radius": 2}})

        # Add chamfer if requested
        if any(k in t for k in ("chamfer", "bevel", "beveled")):
            target = calls[-1]["arguments"].get("name") or "Part"
            calls.append({"name": "add_chamfer", "arguments": {
                "target": target, "size": 1.5}})

        if not description:
            description = "Building the requested part"

        return {
            "text": description,
            "tool_calls": calls,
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


class LocalCompleter(object):
    """Chat completion client for a locally-served fine-tuned model via Ollama.

    The fine-tuned model is trained to output a JSON array of tool calls
    directly (no function-calling API needed). This completer:
      1. Sends the prompt to Ollama's /api/chat endpoint
      2. Parses the JSON array response into tool_calls format
      3. Falls back to the MockCompleter if Ollama is unreachable

    Usage:
        python -m src.celidusai_server --provider local

    Prerequisites:
        - Ollama installed and running (https://ollama.ai)
        - Fine-tuned model registered:
            ollama create celidusai -f Modelfile
    """

    provider = "CelidusAI-Local"

    def __init__(self, model=None, host=None):
        self.model = (
            model
            or os.environ.get("CELIDUSAI_LOCAL_MODEL", "celidusai")
        )
        self.host = (
            host
            or os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
        )
        self._fallback = MockCompleter()

    def complete_with_tools(self, system, messages, tools):
        """Send prompt to Ollama and parse the JSON tool-call array response."""
        # Build the message list for Ollama
        ollama_messages = [{"role": "system", "content": system}]
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content") or ""
            if role in ("user", "assistant", "tool"):
                ollama_messages.append({"role": role, "content": content})

        payload = {
            "model": self.model,
            "messages": ollama_messages,
            "stream": False,
            "options": {
                "temperature": 0.1,
                "num_predict": 2048,
            },
        }

        url = self.host.rstrip("/") + "/api/chat"
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except (urllib.error.URLError, urllib.error.HTTPError, OSError) as exc:
            # Ollama not running — fall back to MockCompleter
            print("LocalCompleter: Ollama unreachable (%s), using fallback"
                  % exc)
            return self._fallback.complete_with_tools(system, messages, tools)

        # Extract the response text
        response_text = ""
        try:
            response_text = data["message"]["content"]
        except (KeyError, TypeError):
            return self._fallback.complete_with_tools(system, messages, tools)

        # Parse the response — the fine-tuned model outputs a JSON array
        # of tool calls like: [{"name": "create_box", "arguments": {...}}, ...]
        tool_calls = self._parse_tool_calls(response_text)

        if not tool_calls:
            # Model returned text but no parseable tool calls — it might be
            # a conversational response. Return it as text.
            return {"text": response_text, "tool_calls": []}

        return {"text": "", "tool_calls": tool_calls}

    def _parse_tool_calls(self, text):
        """Extract tool calls from the model's response.
        Handles multiple formats:
          - Pure JSON array: [{"name": ..., "arguments": ...}, ...]
          - JSON in markdown code block: ```json [...] ```
          - Mixed text with JSON array embedded
        """
        text = text.strip()

        # Try direct JSON parse
        if text.startswith("["):
            try:
                calls = json.loads(text)
                return self._normalize_calls(calls)
            except (json.JSONDecodeError, ValueError):
                pass

        # Try extracting from markdown code block
        import re
        code_match = re.search(r"```(?:json)?\s*\n?(.*?)\n?```",
                               text, re.DOTALL)
        if code_match:
            try:
                calls = json.loads(code_match.group(1).strip())
                return self._normalize_calls(calls)
            except (json.JSONDecodeError, ValueError):
                pass

        # Try finding a JSON array anywhere in the text
        bracket_start = text.find("[")
        if bracket_start != -1:
            # Find the matching closing bracket
            depth = 0
            for i in range(bracket_start, len(text)):
                if text[i] == "[":
                    depth += 1
                elif text[i] == "]":
                    depth -= 1
                    if depth == 0:
                        try:
                            calls = json.loads(text[bracket_start:i + 1])
                            return self._normalize_calls(calls)
                        except (json.JSONDecodeError, ValueError):
                            break

        return []

    def _normalize_calls(self, calls):
        """Normalize parsed JSON into the standard tool_calls format."""
        if not isinstance(calls, list):
            return []
        normalized = []
        for i, c in enumerate(calls):
            if not isinstance(c, dict):
                continue
            name = c.get("name") or c.get("function") or c.get("tool")
            if not name:
                continue
            args = c.get("arguments") or c.get("args") or c.get("params") or {}
            if isinstance(args, str):
                try:
                    args = json.loads(args)
                except (json.JSONDecodeError, ValueError):
                    args = {}
            normalized.append({
                "id": "call_%d" % i,
                "name": name,
                "arguments": args,
            })
        return normalized

    def tool_result_message(self, tool_call_id, result):
        return {"role": "tool", "tool_call_id": tool_call_id, "content": result}


class HuggingFaceCompleter(object):
    """Chat completion client for a fine-tuned model hosted on HuggingFace.

    After training on Kaggle, push the model to HuggingFace, then serve it
    via the free Inference API — no Ollama, no local GPU needed.

    Usage:
        Set in src/.env:
            CELIDUSAI_HF_MODEL=your-username/celidusai-cad
            HF_API_TOKEN=hf_xxxxx

        Then:
            python -m src.celidusai_server --provider huggingface

    The free HF Inference API has rate limits (~few requests/min) but works
    for individual use. For higher throughput, use a paid Inference Endpoint.
    """

    provider = "HuggingFace-Local"
    service_name = "HuggingFace"
    api_key_env_vars = ("HF_API_TOKEN", "HUGGINGFACE_TOKEN", "HF_TOKEN")
    api_key_config_key = "huggingface_token"

    def __init__(self, model=None, token=None):
        self.model = (
            model
            or os.environ.get("CELIDUSAI_HF_MODEL", "")
        )
        self._token = (
            token
            or os.environ.get("HF_API_TOKEN")
            or os.environ.get("HUGGINGFACE_TOKEN")
            or os.environ.get("HF_TOKEN", "")
        )
        self._api_url = (
            os.environ.get("CELIDUSAI_HF_ENDPOINT")
            or "https://api-inference.huggingface.co/models/" + self.model
        )
        self._fallback = MockCompleter()
        if not self.model:
            print("WARNING: CELIDUSAI_HF_MODEL not set. "
                  "Set it in src/.env after pushing your model to HuggingFace.")

    def complete_with_tools(self, system, messages, tools):
        """Send prompt to HuggingFace Inference API."""
        if not self.model or not self._token:
            print("HuggingFaceCompleter: model or token not configured, "
                  "using fallback")
            return self._fallback.complete_with_tools(system, messages, tools)

        # Build the prompt in ChatML format (what the model was trained on)
        user_msg = ""
        for m in messages:
            if m.get("role") == "user":
                user_msg = m.get("content") or ""

        prompt = (
            "<|im_start|>system\n" + system + "<|im_end|>\n"
            "<|im_start|>user\n" + user_msg + "<|im_end|>\n"
            "<|im_start|>assistant\n"
        )

        payload = {
            "inputs": prompt,
            "parameters": {
                "max_new_tokens": 2048,
                "temperature": 0.1,
                "do_sample": True,
                "return_full_text": False,
                "stop": ["<|im_end|>"],
            },
        }

        try:
            req = urllib.request.Request(
                self._api_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": "Bearer " + self._token,
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:300]
            if exc.code == 503:
                # Model is loading — HF needs a minute to warm up
                print("HuggingFaceCompleter: model is loading, "
                      "using fallback (try again in 30s)")
            else:
                print("HuggingFaceCompleter: API error %s: %s" % (exc.code, body))
            return self._fallback.complete_with_tools(system, messages, tools)
        except (urllib.error.URLError, OSError) as exc:
            print("HuggingFaceCompleter: unreachable (%s), using fallback" % exc)
            return self._fallback.complete_with_tools(system, messages, tools)

        # Extract generated text
        response_text = ""
        try:
            if isinstance(data, list) and data:
                response_text = data[0].get("generated_text", "")
            elif isinstance(data, dict):
                response_text = data.get("generated_text", "")
        except (KeyError, TypeError, IndexError):
            return self._fallback.complete_with_tools(system, messages, tools)

        # Parse tool calls (reuse LocalCompleter's parser)
        tool_calls = LocalCompleter._parse_tool_calls(None, response_text)

        if not tool_calls:
            return {"text": response_text, "tool_calls": []}

        return {"text": "", "tool_calls": tool_calls}

    def tool_result_message(self, tool_call_id, result):
        return {"role": "tool", "tool_call_id": tool_call_id, "content": result}


class BAICompleter(object):
    """Chat completion client for B.AI (OpenAI-compatible API).

    Usage:
        Set in src/.env:
            BAI_API_KEY=sk-xxxxx
            BAI_API_URL=https://api.b.ai/v1/chat/completions
            BAI_MODEL=gpt-5.2

        Then:
            python -m src.celidusai_server --provider bai
    """

    provider = "B.AI"
    service_name = "B.AI"
    api_key_env_vars = ("BAI_API_KEY",)
    api_key_config_key = "bai_api_key"

    def __init__(self, model=None, api_key=None, api_url=None):
        self.model = (
            model
            or os.environ.get("BAI_MODEL", "gpt-5.2")
        )
        self._api_key = (
            api_key
            or os.environ.get("BAI_API_KEY", "")
        )
        self._api_url = (
            api_url
            or os.environ.get("BAI_API_URL", "https://api.b.ai/v1/chat/completions")
        )

    def complete_with_tools(self, system, messages, tools):
        """Send prompt to B.AI and parse OpenAI-format response."""
        if not self._api_key:
            raise RuntimeError("B.AI API key required. Enter one in the launcher.")
        # Build messages in OpenAI format
        api_messages = [{"role": "system", "content": system}]
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content") or ""
            if role == "tool":
                api_messages.append({
                    "role": "tool",
                    "tool_call_id": m.get("tool_call_id", ""),
                    "content": content,
                })
            elif role == "assistant":
                msg = {"role": "assistant", "content": content}
                if m.get("tool_calls"):
                    msg["tool_calls"] = m["tool_calls"]
                api_messages.append(msg)
            else:
                api_messages.append({"role": role, "content": content})

        payload = {
            "model": self.model,
            "messages": api_messages,
            "temperature": 0.2,
            "max_tokens": 4096,
        }
        if tools:
            payload["tools"] = tools

        try:
            req = urllib.request.Request(
                self._api_url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Authorization": "Bearer " + self._api_key,
                    "Content-Type": "application/json",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500]
            raise RuntimeError("B.AI API error %s: %s" % (exc.code, body))
        except urllib.error.URLError as exc:
            raise RuntimeError("Could not reach B.AI: %s" % exc.reason)

        # Parse OpenAI-format response
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise RuntimeError("Unexpected B.AI response: %s" % str(data)[:500])

        calls = []
        for tc in msg.get("tool_calls") or []:
            fn = tc.get("function", {})
            try:
                args = json.loads(fn.get("arguments") or "{}")
            except (ValueError, TypeError):
                args = {}
            calls.append({
                "id": tc.get("id") or ("call_%d" % len(calls)),
                "name": fn.get("name"),
                "arguments": args,
            })
        return {"text": msg.get("content") or "", "tool_calls": calls}

    def tool_result_message(self, tool_call_id, result):
        return {"role": "tool", "tool_call_id": tool_call_id, "content": result}


class NVIDIACompleter(object):
    """Chat completion via NVIDIA NIM using the openai SDK.

    Uses streaming + reasoning (thinking) mode for best results.
    Set in src/.env:
        NVIDIA_API_KEY=nvapi-xxxxx
        NVIDIA_MODEL=nvidia/nemotron-3.5-lightning-30b-a3b
        NVIDIA_API_URL=https://integrate.api.nvidia.com/v1
        NVIDIA_DISABLE_THINKING=1   # reasoning models (e.g. z-ai/glm-5.3-flash)
    """

    provider = "NVIDIA-NIM"
    service_name = "NVIDIA NIM"
    api_key_env_vars = ("NVIDIA_API_KEY",)
    api_key_config_key = "nvidia_api_key"

    def __init__(self, model=None, api_key=None, api_url=None):
        _here = os.path.dirname(os.path.abspath(__file__))
        _env = os.path.join(_here, ".env")
        if os.path.isfile(_env):
            try:
                from dotenv import load_dotenv
                load_dotenv(_env)
            except ImportError:
                pass

        self.model = model or os.environ.get(
            "NVIDIA_MODEL", "nvidia/nemotron-3.5-lightning-30b-a3b")
        self._api_key = api_key or os.environ.get("NVIDIA_API_KEY", "")
        self._base_url = api_url or os.environ.get(
            "NVIDIA_API_URL", "https://integrate.api.nvidia.com/v1")

    def complete_with_tools(self, system, messages, tools):
        if not self._api_key:
            raise RuntimeError(
                "NVIDIA NIM API key required. Enter one in the launcher.")
        from openai import OpenAI

        client = OpenAI(
            base_url=self._base_url,
            api_key=self._api_key,
            timeout=120.0,  # match the rest of the system - SDK default is 600s
        )

        # Build messages in OpenAI format
        api_messages = [{"role": "system", "content": system}]
        for m in messages:
            role = m.get("role", "user")
            content = m.get("content") or ""
            if role == "tool":
                api_messages.append({
                    "role": "tool",
                    "tool_call_id": m.get("tool_call_id", ""),
                    "content": content,
                })
            elif role == "assistant":
                msg = {"role": "assistant", "content": content}
                if m.get("tool_calls"):
                    msg["tool_calls"] = m["tool_calls"]
                api_messages.append(msg)
            else:
                api_messages.append({"role": role, "content": content})

        # Build kwargs
        kwargs = dict(
            model=self.model,
            messages=api_messages,
            temperature=0.6,
            top_p=0.95,
            max_tokens=8192,
            stream=False,
        )
        if tools:
            kwargs["tools"] = tools
            kwargs["tool_choice"] = "auto"

        # Reasoning models (e.g. z-ai/glm-5.3-flash) can spend minutes in
        # hidden chain-of-thought and blow the 120s HTTP timeout. Disable
        # thinking unless the caller opted out of the opt-out.
        if os.environ.get("NVIDIA_DISABLE_THINKING", "") not in (
                "", "0", "false", "False"):
            kwargs["extra_body"] = {"chat_template_kwargs":
                                    {"enable_thinking": False}}

        try:
            completion = client.chat.completions.create(**kwargs)
        except Exception as exc:
            raise RuntimeError("NVIDIA NIM error: %s" % exc)

        msg = completion.choices[0].message

        # Parse tool calls
        tool_calls = []
        for tc in getattr(msg, "tool_calls", None) or []:
            fn = tc.function
            try:
                args = json.loads(fn.arguments) if fn.arguments else {}
            except (ValueError, TypeError):
                args = {}
            tool_calls.append({
                "id": tc.id or ("call_%d" % len(tool_calls)),
                "name": fn.name,
                "arguments": args,
            })

        return {
            "text": msg.content or "",
            "tool_calls": tool_calls,
        }

    def tool_result_message(self, tool_call_id, result):
        return {"role": "tool", "tool_call_id": tool_call_id, "content": result}


class GoogleCompleter(object):
    """Chat completion client for Google Gemini API."""

    provider = "Google"
    service_name = "Google Gemini"
    api_key_env_vars = ("GOOGLE_API_KEY",)
    api_key_config_key = "google_api_key"

    def __init__(self, model=None, api_key=None):
        # Load .env file relative to this source file
        _here = os.path.dirname(os.path.abspath(__file__))
        _env = os.path.join(_here, ".env")
        if os.path.isfile(_env):
            try:
                from dotenv import load_dotenv
                load_dotenv(_env)
            except ImportError:
                pass
        self.model = model or os.environ.get("GOOGLE_MODEL", "gemini-flash-latest")
        self.api_key = api_key or os.environ.get("GOOGLE_API_KEY")
        self.base_url = "https://generativelanguage.googleapis.com/v1beta/models"

    def complete_with_tools(self, system, messages, tools):
        if not self.api_key:
            raise RuntimeError(
                "Google Gemini API key required. Enter one in the launcher.")
        import requests
        
        # Convert OpenAI-style messages to Gemini format
        contents = []
        system_included = False
        for msg in messages:
            role = msg.get("role")
            content = msg.get("content", "")
            
            if role == "system":
                continue
            elif role == "user":
                # Prepend system prompt to first user message
                if not system_included:
                    content = system + "\n\n" + content
                    system_included = True
                contents.append({"role": "user", "parts": [{"text": content}]})
            elif role == "assistant":
                contents.append({"role": "model", "parts": [{"text": content}]})
            elif role == "tool":
                contents.append({"role": "function", "parts": [{"text": content}]})
        
        # Convert tools to Gemini function declarations
        function_declarations = []
        for tool in tools:
            if tool.get("type") == "function":
                func = tool["function"]
                function_declarations.append({
                    "name": func["name"],
                    "description": func.get("description", ""),
                    "parameters": func.get("parameters", {})
                })
        
        payload = {
            "contents": contents,
            "generationConfig": {
                "temperature": 0.7,
                "maxOutputTokens": 8192,
            }
        }
        
        if function_declarations:
            payload["tools"] = [{"functionDeclarations": function_declarations}]
        
        url = f"{self.base_url}/{self.model}:generateContent"
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self.api_key
        }
        
        try:
            response = requests.post(url, headers=headers, json=payload, timeout=60)
            response.raise_for_status()
            data = response.json()
            
            # Parse Gemini response
            candidates = data.get("candidates", [])
            if not candidates:
                return {"text": "No response from Gemini"}
            
            candidate = candidates[0]
            content = candidate.get("content", {})
            parts = content.get("parts", [])
            
            # Extract text and function calls
            text = ""
            tool_calls = []
            
            for part in parts:
                if "text" in part:
                    text += part["text"]
                elif "functionCall" in part:
                    fc = part["functionCall"]
                    tool_calls.append({
                        "id": f"call_{len(tool_calls)}",
                        "name": fc.get("name"),
                        "arguments": fc.get("args", {})
                    })
            
            return {"text": text, "tool_calls": tool_calls}
            
        except Exception as exc:
            return {"text": f"Gemini API error: {exc}"}

    def tool_result_message(self, tool_call_id, result):
        return {"role": "tool", "tool_call_id": tool_call_id, "content": result}


# ---------------------------------------------------------------------------
# Job / agent loop
# ---------------------------------------------------------------------------

class Job(object):
    def __init__(self, job_id, prompt, completer, reset_doc=True, base_id=None):
        self.id = job_id
        self.prompt = prompt
        self.completer = completer
        self.reset_doc = reset_doc      # False for follow-up 'modify' builds
        self.base_id = base_id          # id of the job whose model we modify
        self.status = "queued"          # queued | planning | building | done | failed
        self.steps = []                 # [ {kind, text} ]
        self.messages = [{"role": "user", "content": prompt}]
        self.pending_batch = None       # tool batch waiting for the driver
        self.pending_results = None     # results just posted by the driver
        self.params = {}                # named params from the plan (${name})
        self.history = []               # [ {name, arguments, result} ] executed steps
        self.prepopulated = False       # history filled at creation (rebuild)
        self._reset_sent = False        # reset_doc prepended to the first batch
        self._lock = threading.Lock()
        self.error = None
        self.summary = None
        self.metrics = None
        self.critique = []
        self.pattern = None
        # Live preview: SSE subscribers
        self.preview_subscribers = []
        self._sub_lock = threading.Lock()

    def add_step(self, kind, text):
        with self._lock:
            self.steps.append({"kind": kind, "text": text})
        # Broadcast to live preview subscribers
        self._broadcast_preview({"type": "step", "kind": kind, "text": text})
    
    def _broadcast_preview(self, data):
        """Send event to all SSE subscribers."""
        import queue
        with self._sub_lock:
            dead = []
            for q in self.preview_subscribers:
                try:
                    q.put_nowait(data)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                self.preview_subscribers.remove(q)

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
        "CRITICAL RULES:\n"
        "1. You MUST emit a COMPLETE tool-call plan in ONE response that "
        "produces a SOLID 3D shape with real volume and geometry.\n"
        "2. NEVER stop after just new_body() — an empty Body is NOT a "
        "finished model. You MUST always follow new_body with sketch_* "
        "commands and then add_pad or add_pocket to create solid geometry.\n"
        "3. For simple shapes use create_box/create_cylinder/create_sphere "
        "directly (no Body needed).\n"
        "4. For complex/parametric shapes use: new_body → sketch_rectangle/"
        "sketch_circle/sketch_polyline → add_pad/add_pocket.\n"
        "5. A phone case example: create_box for the shell, then cut out "
        "the interior with a slightly smaller box or use add_pocket. Add "
        "fillets for rounded edges.\n"
        "6. ALWAYS produce at least one shape with actual dimensions. "
        "If the user doesn't give sizes, use reasonable real-world defaults "
        "(e.g. phone case: 150x75x10 mm).\n"
        "7. Each tool returns the object's name — reference it in later "
        "calls. Dimensions are millimetres.\n"
        "8. If a tool result contains 'error:', fix the call and retry.\n"
        "9. When done, say so briefly."
    )
    if job.base_id:
        system += (
            "\n\nThis is a MODIFICATION of an existing model in the same "
            "document. The objects currently in the document are listed under "
            "OBJECTS IN DOCUMENT. Modify them in place with edit_existing / "
            "move_by / place / align_face / add_hole / add_fillet / "
            "add_chamfer / set_color / set_property - never call reset_doc, "
            "and do not recreate the whole model from scratch unless the user "
            "explicitly asks for a brand-new part."
        )
    try:
        primer = server.example_primer()
        if primer:
            system += "\n\n" + primer
    except Exception:  # noqa: BLE001 - primer is a bonus, never fatal
        pass
    try:
        related = server.related_designs(job.prompt)
        if related:
            system += "\n\n" + related
    except Exception:  # noqa: BLE001 - related designs are a bonus
        pass
    try:
        concepts = server.build123d_concepts(job.prompt)
        if concepts:
            system += "\n\n" + concepts
    except Exception:  # noqa: BLE001 - concepts are a bonus
        pass
    try:
        hint_text = server.self_healing.build_hint_text(job.prompt)
        if hint_text:
            system += hint_text
    except Exception:  # noqa: BLE001 - proactive hints are a bonus
        pass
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
            # Out-of-the-box prompt with no canned plan: synthesize one from
            # the learned library/design memory (dimensions in the prompt are
            # applied), so arbitrary descriptions still get designed instead
            # of hitting the canned greeting. Never for modify jobs (they
            # edit the existing model) and never when the caller already
            # provided a plan.
            synthesized = None
            try:
                if not job.base_id:
                    synthesized = server.synthesize_plan(job.prompt)
            except Exception:  # noqa: BLE001 - synthesis is a bonus
                synthesized = None
            if synthesized and synthesized.get("tool_calls"):
                text = synthesized.get("text") or ""
                if text:
                    job.add_step("assistant", text)
                calls = synthesized["tool_calls"]
                if synthesized.get("params"):
                    job.params.update(synthesized["params"])
            else:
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
            # leftovers from a previous job in the same session. Follow-up
            # 'modify' jobs skip this so they edit the model in place.
            job._reset_sent = True
            if job.reset_doc:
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
            # Rebuild/restore jobs have their history pre-populated at
            # creation - don't append the executed batch again (that would
            # double every step in the design panel).
            if not getattr(job, "prepopulated", False):
                for c, a, r in zip(calls, resolved, results):
                    if not r.startswith("error:"):
                        job.history.append({
                            "name": c["name"],
                            "arguments": c.get("arguments") or {},
                            "resolved": a,
                            "result": r,
                        })

        if not errors:
            # Check if the build actually produced solid geometry, not just
            # an empty Body container. If only new_body was called with no
            # shape-creating follow-ups, treat it as incomplete and retry.
            geometry_tools = {"create_box", "create_cylinder", "create_sphere",
                              "create_cone", "create_torus", "create_fan",
                              "add_pad", "add_pocket", "add_revolve",
                              "add_loft", "add_sweep", "extrude_sketch",
                              "add_groove", "fuse", "cut", "common"}
            has_geometry = any(c["name"] in geometry_tools for c in calls
                              if c["name"] != "reset_doc")
            if not has_geometry and attempt <= MAX_RETRIES:
                # No actual solid created — push the LLM to try again
                job.add_step("retry",
                             "No solid geometry created (only empty Body/Sketch). "
                             "Retrying with geometry...")
                job.messages.append({
                    "role": "user",
                    "content": (
                        "ERROR: You only created an empty Body with no solid "
                        "geometry. A Body alone is NOT a finished part. You "
                        "MUST create actual 3D shapes. Use create_box, "
                        "create_cylinder, or sketch_rectangle + add_pad to "
                        "build real geometry with volume. Try again with a "
                        "complete plan that produces a solid shape."
                    )
                })
                continue

            job.summary = ("Build complete and verified - model created in "
                           "FreeCAD. \u2705")
            job.status = "done"
            # Record this job as a new document state for undo/redo. Restore
            # jobs (undo/redo themselves) replay an existing state and are
            # not appended; a fresh build/modify truncates any redo tail.
            if not getattr(job, "restore", False) and job.history:
                try:
                    with server.state_lock:
                        chain = list(getattr(server, "job_chain", []))
                        pos = getattr(server, "chain_pos", len(chain))
                        server.job_chain = chain[:pos] + [job.id]
                        server.chain_pos = len(server.job_chain)
                except AttributeError:
                    pass  # stub server in tests/smoke without undo state
            try:
                server.critique_job(job.id)
            except Exception:
                pass
            job.add_step("info", "Done - model built and solid.")
            try:
                server.learn_from_job(job)
            except Exception:
                pass
            try:
                tool_seq = [h["name"] for h in job.history
                           if h.get("name") != "reset_doc"]
                server.self_healing.record_outcome(
                    instruction=job.prompt,
                    ir={"operations": [{"name": n} for n in tool_seq]},
                    result={"final_status": "PASS"},
                    tool_seq=tool_seq,
                )
                server._build_count = getattr(server, "_build_count", 0) + 1
                if server._build_count % 10 == 0:
                    server.self_healing.mine_and_update()
            except Exception:  # noqa: BLE001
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
        try:
            failure_types = []
            for r in (errors or []):
                if isinstance(r, str) and r.startswith("error:"):
                    rest = r[6:].strip()
                    words = rest.split()[:2]
                    failure_types.append("_".join(words) or "tool_error")
            tool_seq = [h["name"] for h in (job.history or [])
                       if h.get("name") != "reset_doc"]
            server.self_healing.record_outcome(
                instruction=job.prompt,
                ir={"operations": [{"name": n} for n in tool_seq]},
                result={"final_status": "VALIDATION_FAILED",
                        "failure_report": [{"error_type": ft}
                                           for ft in failure_types]},
                tool_seq=tool_seq,
            )
            server._build_count = getattr(server, "_build_count", 0) + 1
            if server._build_count % 10 == 0:
                server.self_healing.mine_and_update()
        except Exception:  # noqa: BLE001
            pass


def _resolve_args(args, params):
    """Substitute ${name} placeholders in tool arguments using named params.

    Numeric strings are coerced to numbers: some models (e.g. reasoning
    models with thinking enabled) emit dimensions as "18" instead of 18,
    which FreeCAD rejects with 'Either three floats, tuple or Vector
    expected'. Object names never look like plain numbers, so coercion is
    safe.
    """
    if isinstance(args, dict):
        return {k: _resolve_args(v, params) for k, v in args.items()}
    if isinstance(args, list):
        return [_resolve_args(v, params) for v in args]
    if isinstance(args, str):
        if args.startswith("${") and args.endswith("}") and len(args) > 3:
            name = args[2:-1]
            if name in params:
                return params[name]
        if re.fullmatch(r"-?\d+", args):
            return int(args)
        if re.fullmatch(r"-?\d+\.\d+", args):
            return float(args)
        return args
    return args


def _recipe_signature(recipe):
    """Structural signature of a composite recipe: step names plus the set of
    argument keys per step. Used to dedupe synthesized tools."""
    return tuple(
        (s.get("name"), tuple(sorted((s.get("arguments") or {}).keys())))
        for s in (recipe or []))


def _extract_created_name(result, tool_name):
    """Pull the object name a tool result string refers to (e.g. "created
    Box (100 x 50 x 15 mm)" -> "Box"), or None."""
    if not result or "error:" in result:
        return None
    # Word boundaries matter: "padded sketch ..." must not match the
    # "added sketch" pattern (that would name a Pad after its Sketch).
    m = re.search(r"\bcreated assembly container ([A-Za-z0-9_]+)", result)
    if m:
        return m.group(1)
    # new_body returns "created Body <Name>" - the object name comes second.
    m = re.search(r"\bcreated Body ([A-Za-z0-9_]+)", result)
    if m:
        return m.group(1)
    m = re.search(r"\bcreated ([A-Za-z0-9_]+)", result)
    if m:
        return m.group(1)
    m = re.search(r"\badded sketch ([A-Za-z0-9_]+)", result)
    if m:
        return m.group(1)
    m = re.search(r"\bpadded sketch [A-Za-z0-9_]+ to ([A-Za-z0-9_]+)", result)
    if m:
        return m.group(1)
    m = re.search(r"(?<![A-Za-z0-9_])-> ([A-Za-z0-9_]+)", result)
    if m:
        return m.group(1)
    m = re.search(r"\binto ([A-Za-z0-9_]+)", result)
    if m:
        return m.group(1)
    return None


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

def _server_needs_api_key(server):
    import celidusai_core
    return celidusai_core.completer_needs_api_key(server.completer)


class CelidusAIServer(object):
    def __init__(self, completer, launch_freecad=True):
        self.completer = completer
        self.launch_freecad = launch_freecad
        self._inject_completer(completer)
        
        self.jobs = {}
        self.driver_connected = False
        self.driver_info = {}
        self.driver_last_seen = 0.0
        self.freecad_proc = None
        self.state_lock = threading.Lock()
        self._counter = 0
        self.memory = Memory()
        self.memory_path = self.memory.path
        # Self-healing learning loop: records every build outcome (pass AND
        # fail), mines recurring failure patterns, and injects proactive
        # hints into the system prompt before generation so the model
        # avoids known pitfalls. Improves day by day as data accumulates.
        self.self_healing = SelfHealingLearner(self.memory)
        self._build_count = 0
        # Self-authoring tool library: composite tools mined from successful
        # builds. name -> definition {name, description, recipe, params,
        # schema, keywords, times_used}.
        self.learned_tools = {}
        for defn in self.memory.list_learned_tools():
            self.learned_tools[defn["name"]] = defn
        self._learn_lock = threading.Lock()
        # Undo/redo: job_chain lists the ids of every completed job that
        # changed the document, in order; chain_pos points at the state the
        # document is currently in (normally len(job_chain)).
        self.job_chain = []
        self.chain_pos = 0
        # Learn from FreeCAD's example library at startup (idempotent).
        self.example_files = 0
        self.example_tools = 0
        try:
            self.example_files, self.example_tools = self.learn_from_examples()
        except Exception:  # noqa: BLE001 - never block startup on learning
            pass
        # FreeCAD community parts library: background, resumable learning.
        self.library = {
            "running": False,
            "status": "idle",   # idle | learning | paused | done
            "parts_total": 0,
            "parts_learned": 0,
            "current": "",
            "errors": 0,
            "dir": LIBRARY_DIR,
        }
        self._library_stop = threading.Event()
        if LIBRARY_AUTOSTART:
            try:
                self.start_library_learning()
            except Exception:  # noqa: BLE001 - library is a bonus, never fatal
                pass
        # build123d docs: parametric CAD concept knowledge (idempotent seed).
        self.build123d_learned = 0
        try:
            self.build123d_learned = self.learn_build123d()
        except Exception:  # noqa: BLE001 - knowledge is a bonus, never fatal
            pass

    def _inject_completer(self, completer):
        # Inject server reference into MockCompleter so it can use learned tools
        if hasattr(completer, 'set_server'):
            completer.set_server(self)

    def set_completer(self, completer):
        """Swap the active provider (used by the launcher's API-key dialog)."""
        self.completer = completer
        self._inject_completer(completer)

    def new_job(self, prompt):
        self._counter += 1
        job_id = "job-%d" % self._counter
        job = Job(job_id, prompt, self.completer)
        self.jobs[job_id] = job
        if not self.driver_alive():
            job.add_step("info", "Opening FreeCAD...")
        threading.Thread(target=run_agent, args=(job, self), daemon=True).start()
        return job

    def modify_job(self, prompt, base_id):
        """Create a follow-up job that edits the model an earlier job built,
        in place. Unlike new_job it never sends reset_doc, and the model is
        told exactly which objects exist so it can target them."""
        base = self.jobs.get(base_id)
        if base is None:
            return None, "design not found"
        if base.status != "done":
            return None, "wait for the previous build to finish first"
        self._counter += 1
        job_id = "job-%d" % self._counter
        job = Job(job_id, prompt, self.completer,
                  reset_doc=False, base_id=base_id)
        job.messages[0] = {"role": "user", "content":
                           prompt + "\n\n" + self._document_context(base)}
        self.jobs[job_id] = job
        if not self.driver_alive():
            job.add_step("info", "Opening FreeCAD...")
        threading.Thread(target=run_agent, args=(job, self), daemon=True).start()
        return job, None

    # -- document state for follow-up 'modify' builds ---------------------

    _OBJECTS_HEADER = "OBJECTS IN DOCUMENT (name|type|dimensions):"

    def _chain_history(self, base):
        """History steps from base and every job it was built on, root job
        first. Follow-up modifies only record their own edit steps, so the
        object list must come from the whole chain."""
        chain, cur, seen = [], base, set()
        while cur is not None and cur.id not in seen:
            chain.append(cur)
            seen.add(cur.id)
            cur = self.jobs.get(cur.base_id) if cur.base_id else None
        steps = []
        for job in reversed(chain):
            steps.extend(job.history or [])
        return steps

    def _document_context(self, base):
        """Compact description of the model an earlier job created, so a
        follow-up modify job can edit the existing objects instead of
        recreating them. The OBJECTS section is machine-parseable (the mock
        completer reads it) and the prose guides real LLMs."""
        lines = [
            "MODIFY THE EXISTING MODEL - do NOT reset the document or "
            "recreate it.",
            "The model was built from: \"%s\"" % (base.prompt or ""),
            self._OBJECTS_HEADER,
        ]
        seen_names = set()
        for h in self._chain_history(base):
            line = self._object_line(h)
            if not line:
                continue
            name = line.split("|")[0]
            if name in seen_names:
                continue
            seen_names.add(name)
            lines.append("  " + line)
        lines += [
            "",
            "Use edit_existing / move_by / place / align_face / add_hole / "
            "add_fillet / add_chamfer / set_color / set_property on those "
            "exact object names. Only create new geometry if the user asks "
            "for a completely new part.",
        ]
        return "\n".join(lines)

    def _object_line(self, h):
        """One 'Name|type|dims' line for a history step, or None if the step
        created no object (or errored)."""
        name = h.get("name") or ""
        result = h.get("result") or ""
        if "error:" in result:
            return None
        created = _extract_created_name(result, name)
        if not created:
            return None
        # History steps keep both the raw (${param}) arguments and the
        # resolved numeric values - use the resolved ones for dimensions.
        args = h.get("resolved") or h.get("arguments") or {}
        dims = lambda *ks: ",".join(
            "%.1f" % args[k] for k in ks if isinstance(args.get(k), (int, float)))
        if name == "create_box":
            d = dims("length", "width", "height")
            return "%s|box|%s" % (created, d)
        if name == "create_cylinder":
            return "%s|cylinder|%s" % (created, dims("radius", "height"))
        if name == "create_sphere":
            return "%s|sphere|%s" % (created, dims("radius"))
        if name == "create_cone":
            return "%s|cone|%s" % (created,
                                   dims("radius1", "radius2", "height"))
        if name == "create_fan":
            return "%s|fan" % created
        if name == "add_pad":
            return "%s|pad|%s" % (created, dims("length"))
        if name in ("sketch_rectangle", "sketch_circle", "sketch_polygon"):
            return "%s|sketch" % created
        return "%s|solid" % created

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

    def _chain_steps(self, pos):
        """Resolved steps for the first ``pos`` jobs in the undo chain, root
        job first. Each job's reset_doc is KEPT: fresh builds and rebuilds
        begin with one, so replaying them mid-chain must reset again to
        reproduce exactly that state instead of layering on residue from
        earlier states (modify jobs have no reset in their history)."""
        steps = []
        for jid in self.job_chain[:pos]:
            job = self.jobs.get(jid)
            if job is None:
                continue
            for h in job.history or []:
                args = _resolve_args(h.get("arguments") or {},
                                     job.params or {})
                steps.append({"name": h["name"], "arguments": args})
        return steps

    def restore_job(self, target_pos, text):
        """Create a job that restores the document to the state after the
        first ``target_pos`` jobs in the chain: reset, then replay their
        steps. ``base_id`` points at the restored state's job so a follow-up
        modify sees the right objects."""
        steps = [{"name": "reset_doc", "arguments": {}}]
        target_id = None
        for jid in self.job_chain[:target_pos]:
            job = self.jobs.get(jid)
            if job is not None:
                target_id = jid
        steps.extend(self._chain_steps(target_pos))
        self._counter += 1
        job_id = "job-%d" % self._counter
        job = Job(job_id, text, RebuildCompleter(steps, text),
                  reset_doc=False, base_id=target_id)
        job.params = {}
        job.restore = True
        job.history = steps  # available immediately, like rebuild_job
        job.prepopulated = True
        self.jobs[job_id] = job
        if not self.driver_alive():
            job.add_step("info", "Opening FreeCAD...")
        threading.Thread(target=run_agent, args=(job, self), daemon=True).start()
        return job_id, None

    def undo(self):
        if self.chain_pos <= 0:
            return None, "nothing to undo"
        self.chain_pos -= 1
        return self.restore_job(self.chain_pos, "Undoing last change...")

    def redo(self):
        if self.chain_pos >= len(self.job_chain):
            return None, "nothing to redo"
        self.chain_pos += 1
        return self.restore_job(self.chain_pos, "Redoing change...")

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
        if getattr(job, "restore", False):
            return  # undo/redo replays old steps - no new patterns to learn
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
                if len(self.learned_tools) >= MAX_LEARNED_TOOLS:
                    break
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
                if not defn.get("params"):
                    continue  # no dimensions to parameterize - not useful
                with self._learn_lock:
                    self.learned_tools[name] = defn
                    self.memory.upsert_learned_tool(defn)
                new_tools.append(name)
            if new_tools:
                job.add_step("info", "Learned %d new composite tool(s): %s"
                             % (len(new_tools), ", ".join(new_tools)))
        except Exception as exc:  # noqa: BLE001
            job.add_step("info", "tool learning skipped: %s" % exc)

    # -- FreeCAD example learning -----------------------------------------

    def find_examples_dir(self):
        """Locate FreeCAD's data/examples directory (env var or next to the
        discovered FreeCAD executable)."""
        import example_learning
        return example_learning.find_examples_dir(FREECAD_HINTS)

    def learn_from_examples(self, examples_dir=None):
        """Mine FreeCAD's example .FCStd files: store each one's feature
        recipe + dimension stats, feed the recipes into the self-authoring
        pipeline, and synthesize any composite tools the examples share.
        Idempotent per file (content-hash tracked). Returns (files, tools)."""
        import example_learning
        if examples_dir is None:
            examples_dir = self.find_examples_dir()
        if not examples_dir:
            return 0, 0
        new_files = 0
        for path in sorted(glob.glob(os.path.join(examples_dir, "*.FCStd"))):
            try:
                with open(path, "rb") as fh:
                    h = hashlib.md5(fh.read()).hexdigest()
            except OSError:
                continue
            base = os.path.splitext(os.path.basename(path))[0]
            if self.memory.has_example(base, h):
                continue
            try:
                summary = example_learning.extract_example(path)
            except Exception:  # noqa: BLE001
                continue
            self.memory.record_example(base, h, summary["recipe"],
                                       summary["dims"])
            self.memory.record_build_seq(
                summary["recipe"],
                prompt="FreeCAD example: %s" % base,
                recipe=summary["steps"])
            self.memory.upsert_pattern(
                "|".join(summary["recipe"]), base,
                json.dumps(summary["steps"]), "")
            new_files += 1
        tools = self._mine_example_tools()
        return new_files, tools

    def _mine_example_tools(self, cap=EXAMPLE_TOOL_CAP):
        """Synthesize composite tools for feature idioms shared across the
        example library itself (example recipes only - not the whole build
        history, which would replay every past user build at startup). Only
        parameterized, reasonably-sized windows qualify - a composite with no
        dimensions to override is not a useful tool."""
        import celidusai_learn
        new = []
        try:
            with self._learn_lock:
                stored = [(r["id"], r["seq"]) for r in self.memory.all_build_seqs()
                          if (r["prompt"] or "").startswith(
                              ("FreeCAD example:", "FreeCAD library:"))]
            for window, ids in celidusai_learn.find_recurring_windows(stored):
                if len(self.learned_tools) >= cap:
                    break
                if len(window) > EXAMPLE_WINDOW_MAX:
                    continue
                steps = self._steps_for_seq(max(ids))
                if not steps:
                    continue
                name = self._tool_name_for(window, steps)
                defn = celidusai_learn.synthesize_composite(
                    name, window, steps)
                if not defn.get("params"):
                    continue  # no dimensions to parameterize - not useful
                with self._learn_lock:
                    self.learned_tools[name] = defn
                    self.memory.upsert_learned_tool(defn)
                new.append(name)
        except Exception:  # noqa: BLE001
            pass
        return new

    def example_primer(self):
        """Compact 'design primer' learned from FreeCAD's example files, for
        the model's system prompt. Empty string when nothing was learned."""
        import example_learning
        try:
            return example_learning.format_primer(
                self.memory.example_summaries())
        except Exception:  # noqa: BLE001
            return ""

    # -- build123d parametric CAD concept knowledge ----------------------

    def learn_build123d(self):
        """Seed the CAD concepts learned from the build123d docs into memory.
        Idempotent (records are upserted by key). Returns the record count."""
        import build123d_learning
        return build123d_learning.seed(self.memory)

    def build123d_concepts(self, prompt):
        """CAD concepts from the build123d docs matching this prompt's
        keywords, as text for the model's system prompt (e.g. a 'counterbore
        hole' request gets the counterbore + polar-pattern idioms)."""
        import build123d_learning
        import celidusai_learn
        kw = celidusai_learn.keywords_from_text(prompt)
        if not kw:
            return ""
        try:
            matched = self.memory.cad_knowledge_for(kw, limit=4)
        except Exception:  # noqa: BLE001
            return ""
        if not matched:
            return ""
        return build123d_learning.format_primer(matched)

    # -- FreeCAD community parts library (background learning) ------------

    def _library_learned_count(self):
        """Parts learned from the community library (their file key is the
        full repo path, always containing '/', unlike built-in examples)."""
        return sum(1 for s in self.memory.example_summaries()
                   if "/" in s["file"])

    def start_library_learning(self):
        """Kick off (or resume) background learning from the FreeCAD
        community parts library. Resumable: already-learned parts are
        skipped by content hash, and each run stops after a per-process cap
        (POST /api/library/learn continues it)."""
        import library_learning
        if self.library["running"]:
            return
        parts = library_learning.load_library_parts(LIBRARY_TREE)
        self.library["parts_total"] = len(parts)
        if not parts:
            self.library["status"] = "done"
            return
        self.library["running"] = True
        self.library["status"] = "learning"
        self._library_stop.clear()
        threading.Thread(target=self._library_worker, args=(parts,),
                         daemon=True).start()

    def _library_worker(self, parts):
        import library_learning
        idx = 0
        run_learned = 0
        try:
            while idx < len(parts) and not self._library_stop.is_set():
                def progress(part):
                    self.library["current"] = part["path"]
                res = library_learning.learn_round(
                    self.memory, parts[idx:], LIBRARY_DIR, batch=LIBRARY_BATCH,
                    progress=progress,
                    poll=lambda: not self._library_stop.is_set())
                idx += res["consumed"]
                run_learned += res["learned"]
                self.library["errors"] += res["errors"]
                self.library["parts_learned"] = self._library_learned_count()
                if res["stopped"] or idx >= len(parts):
                    break
                # The cap limits how many NEW downloads one process run
                # performs (already-learned parts cost nothing to skip), so
                # POST /api/library/learn can always resume further.
                if run_learned >= LIBRARY_PARTS_MAX:
                    break
                time.sleep(LIBRARY_ROUND_PAUSE)
        finally:
            self.library["running"] = False
            self.library["current"] = ""
            self.library["parts_learned"] = self._library_learned_count()
            self.library["status"] = ("done" if idx >= len(parts)
                                       else "paused")

    def library_status(self):
        """Snapshot of the library-learning state for the UI."""
        return {
            "status": self.library["status"],
            "running": self.library["running"],
            "parts_total": self.library["parts_total"],
            "parts_learned": self.library["parts_learned"],
            "current": self.library["current"],
            "errors": self.library["errors"],
            "dir": self.library["dir"],
        }

    def related_designs(self, prompt):
        """Surface learned library/examples matching the prompt's keywords,
        as short text for the model's system prompt - so a 'kitchen sink'
        request starts from the proportions of sink parts we have seen."""
        import celidusai_learn
        kw = celidusai_learn.keywords_from_text(prompt)
        if not kw:
            return ""
        try:
            matches = self.memory.known_examples(keywords=kw, limit=3)
        except Exception:  # noqa: BLE001
            return ""
        if not matches:
            return ""
        lines = ["RELATED DESIGNS - similar parts already learned"
                 " (borrow their proportions):"]
        for m in matches:
            rec = m["recipe"] or []
            cat = (m.get("category") or "").strip()
            label = (cat + "/" if cat else "") + m["file"]
            lines.append("  %s: %s" % (
                label, " -> ".join(rec[:5]) + ("..." if len(rec) > 5 else "")))
        return "\n".join(lines)

    # -- out-of-the-box design synthesis from learned knowledge ----------

    @staticmethod
    def extract_dimensions(prompt):
        """Pull dimensions out of a free-text prompt. Returns a dict of
        arg-name -> mm value: {length, width, height, radius, thickness}.
        Handles '100x50x15', 'Ø20', '40 mm diameter', 'radius 10',
        '80 mm long/wide/tall/thick', and bare '12 mm' numbers."""
        import re
        t = (prompt or "")
        dims = {}
        m = re.search(r"(\d+(?:\.\d+)?)\s*[xX\u00d7]\s*(\d+(?:\.\d+)?)\s*[xX\u00d7]\s*(\d+(?:\.\d+)?)", t)
        if m:
            dims["length"], dims["width"], dims["height"] = \
                float(m.group(1)), float(m.group(2)), float(m.group(3))
        for kw, arg in (("length", "length"), ("width", "width"),
                        ("height", "height"), ("depth", "height"),
                        ("thickness", "thickness"), ("thick", "thickness"),
                        ("diameter", "diameter"), ("dia", "diameter"),
                        ("radius", "radius"), ("rad", "radius"),
                        ("long", "length"), ("wide", "width"),
                        ("tall", "height"), ("high", "height")):
            # "40 mm diameter" and "diameter 40 mm" both parse
            m = re.search(r"(\d+(?:\.\d+)?)\s*(?:mm)?\s*" + kw, t, re.I)
            if not m:
                m = re.search(r"(?:\b|\u00d8|\u00f8)" + kw + r"\s*(?:of\s*)?(\d+(?:\.\d+)?)\s*(?:mm)?", t, re.I)
            if m and arg not in dims:
                dims[arg] = float(m.group(1))
        # \u00d8 40 (diameter symbol)
        m = re.search(r"[\u00d8\u00f8]\s*(\d+(?:\.\d+)?)", t)
        if m and "diameter" not in dims:
            dims["diameter"] = float(m.group(1))
        if "diameter" in dims:
            dims["radius"] = dims["diameter"] / 2.0
        # bare numbers with a unit, kept in order - only used when the user
        # gave NO named dimension (avoids clobbering e.g. '80 mm tall' with
        # a bogus length)
        if not any(k in dims for k in ("length", "width", "height",
                                       "radius", "diameter")):
            nums = [float(x) for x in
                    re.findall(r"(\d+(?:\.\d+)?)\s*mm", t)]
            if nums:
                dims["length"] = nums[0]
                if len(nums) > 1:
                    dims["width"] = nums[1]
                if len(nums) > 2:
                    dims["height"] = nums[2]
        return {k: v for k, v in dims.items() if v and v > 0}

    def _apply_dims_to_step(self, step, dims, used):
        """Overlay extracted dimensions onto a step's arguments where the
        tool actually uses that argument name. Each dimension applies at
        most once across the whole plan (tracked in ``used``) so '120 mm
        long' stretches one box, not every box in an assembly."""
        args = dict(step.get("resolved") or step.get("arguments") or {})
        for k, v in dims.items():
            if k in used:
                continue
            if k in args and isinstance(args[k], (int, float)):
                args[k] = v
                used.add(k)
        step = dict(step)
        step["arguments"] = args
        step["resolved"] = args
        return step

    def synthesize_plan(self, prompt):
        """Design an out-of-the-box prompt using learned knowledge instead
        of returning the canned greeting: match the prompt's keywords to the
        closest learned design (composite tool or stored build sequence),
        then emit its recipe with any dimensions the user gave applied.
        Returns {"text", "tool_calls", "params"} or None when nothing
        matches closely enough."""
        import celidusai_learn
        kw = celidusai_learn.keywords_from_text(prompt)
        if not kw:
            return None
        dims = self.extract_dimensions(prompt)
        # candidate designs: composite tools + full user build sequences
        candidates = []
        for name, defn in self.learned_tools.items():
            tk = celidusai_learn.keywords_from_text(
                (defn.get("keywords") and " ".join(defn["keywords"]))
                or name.replace("_", " "))
            candidates.append((name, "tool", defn, tk))
        for seq in self.memory.all_build_seqs():
            steps = seq.get("recipe") or []
            if not steps:
                continue
            # only seqs whose steps carry executable arguments (user builds;
            # library recipes store bare tool names we cannot replay)
            if not any((s.get("resolved") or s.get("arguments"))
                       for s in steps):
                continue
            tk = celidusai_learn.keywords_from_text(seq.get("prompt") or "")
            candidates.append(("seq-%d" % seq["id"], "seq", seq, tk))
        best, best_score = None, 0
        for label, kind, src, tk in candidates:
            score = len(set(kw) & set(tk))
            if score > best_score:
                best, best_score = (label, kind, src), score
        if best is None or best_score == 0:
            return None
        label, kind, src = best
        steps = []
        if kind == "tool":
            steps = [dict(s) for s in src.get("recipe") or []]
            params = dict(src.get("params") or {})
            for k, v in dims.items():
                if k in params:
                    params[k] = v
            calls = celidusai_learn.expand_composite(
                dict(src, params=params), {})
            # overlay user dimensions onto the primitive calls too, so
            # "120 mm long" reaches create_box.length even when the
            # composite names its param arm_length. Each dimension applies
            # at most once (first matching primitive) - "length" must not
            # stretch every box in an L-bracket.
            applied, used = [], set()
            for c in calls:
                for k, v in dims.items():
                    if k in used:
                        continue
                    if k in c.get("arguments", {}) and isinstance(
                            c["arguments"][k], (int, float)):
                        c["arguments"][k] = v
                        used.add(k)
                applied.append(c)
            calls = applied
            text = "Designing from learned pattern \"%s\" - %s." % (
                label, src.get("description") or "a similar part")
        else:
            # fresh builds can only replay creation steps - skip edits that
            # reference objects from the original (now-reset) document
            _EDIT_ONLY = {"edit_existing", "set_color", "set_property",
                          "move_by", "place", "align_face", "mirror_object"}
            used = set()
            steps = [self._apply_dims_to_step(s, dims, used)
                     for s in (src.get("recipe") or [])
                     if s.get("name") not in _EDIT_ONLY]
            calls = [{"name": s.get("name"),
                      "arguments": s.get("arguments") or {}}
                     for s in steps if s.get("name")]
            text = "Designing from learned pattern (\"%s\") - %s." % (
                src.get("prompt") or label, label)
            params = {}
        calls = [c for c in calls if c["name"] != "reset_doc"]
        if not calls:
            return None
        return {"text": text, "tool_calls": calls, "params": params}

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
        with self.state_lock:
            if self.driver_alive() or not self.launch_freecad:
                return False
            # Already launched but driver hasn't registered yet — don't spawn
            # a second instance.
            if self.freecad_proc is not None:
                try:
                    if self.freecad_proc.poll() is None:
                        return False  # still running, just waiting for driver
                except Exception:
                    pass
            exe = find_freecad()
            if not exe:
                return False
            macro = os.path.join(_HERE, "CelidusAI-Driver.FCMacro")
            try:
                proc = subprocess.Popen([exe, macro],
                                        cwd=_HERE,
                                        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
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
        newjob.prepopulated = True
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
            origin = self.headers.get("Origin")
            if self._origin_allowed(origin):
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
                self.send_header("Access-Control-Allow-Methods",
                                 "GET, POST, OPTIONS")
                self.send_header("Access-Control-Allow-Headers",
                                 "Content-Type")
            self.end_headers()
            self.wfile.write(body)

        def _origin_allowed(self, origin):
            if not origin:
                return True
            port = self.server.server_port
            return origin in {
                "http://localhost:%d" % port,
                "http://127.0.0.1:%d" % port,
                "http://[::1]:%d" % port,
            }

        def _reject_cross_origin(self):
            origin = self.headers.get("Origin")
            if origin and not self._origin_allowed(origin):
                self._send(403, {"error": "cross-origin requests are not allowed"})
                return True
            return False

        def do_OPTIONS(self):
            """Handle pre-flight requests only for the local launcher origin."""
            if self._reject_cross_origin():
                return
            self.send_response(204)
            origin = self.headers.get("Origin")
            if origin:
                self.send_header("Access-Control-Allow-Origin", origin)
                self.send_header("Vary", "Origin")
            self.send_header("Access-Control-Allow-Methods",
                             "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Content-Type")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _read_json(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length == 0:
                return {}
            if length > MAX_REQUEST_BYTES:
                self._send(413, {"error": "request body is too large"})
                raise ValueError("request body is too large")
            raw = self.rfile.read(length)
            try:
                return json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError) as exc:
                # Send a proper 400 so the client sees a meaningful error
                # instead of a silent {} that causes confusing downstream 400s
                self._send(400, {"error": "Invalid JSON body: %s" % exc})
                raise  # propagate so the caller's try/except can bail early

        def do_GET(self):
            if self.path == "/" or self.path == "/index.html":
                # Serve the launcher page from the in-process cache when
                # available — falls back to reading from disk on first request
                # or after a reload. The cache is intentionally skipped when
                # the server is in dev mode (CELIDUSAI_DEV=1).
                cached = getattr(server, "_launcher_html", None)
                dev_mode = os.environ.get("CELIDUSAI_DEV", "").lower() == "1"
                if cached is None or dev_mode:
                    page = os.path.join(
                        os.path.dirname(_HERE), "launcher", "index.html")
                    if os.path.isfile(page):
                        with open(page, "r", encoding="utf-8") as f:
                            cached = f.read()
                        if not dev_mode:
                            server._launcher_html = cached
                    else:
                        self._send(404, "launcher/index.html not found",
                                   "text/plain")
                        return
                self._send(200, cached, "text/html; charset=utf-8")
                return
            elif self.path == "/api/status":
                self._send(200, {
                    "driver_connected": server.driver_alive(),
                    "driver_info": server.driver_info,
                    "freecad_found": find_freecad() is not None,
                    "jobs": len(server.jobs),
                    "provider": getattr(server.completer, "provider", "Unknown"),
                    "needs_api_key": _server_needs_api_key(server),
                })
            elif self.path.startswith("/api/preview/"):
                # Live preview SSE stream: /api/preview/{job_id}
                job_id = self.path.split("/")[-1]
                job = server.jobs.get(job_id)
                if not job:
                    self._send(404, {"error": "Job not found"})
                    return
                
                # Setup SSE stream
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Cache-Control", "no-cache")
                self.send_header("Connection", "keep-alive")
                self.send_header("Access-Control-Allow-Origin", "*")
                self.end_headers()
                
                # Subscribe to job updates
                import queue
                q = queue.Queue(maxsize=100)
                with job._sub_lock:
                    job.preview_subscribers.append(q)
                
                try:
                    # Send existing steps first
                    with job._lock:
                        for step in job.steps:
                            msg = "data: %s\n\n" % json.dumps(step)
                            self.wfile.write(msg.encode())
                            self.wfile.flush()
                    
                    # Stream new events as they happen
                    while job.status not in ("done", "failed"):
                        try:
                            event = q.get(timeout=30)
                            msg = "data: %s\n\n" % json.dumps(event)
                            self.wfile.write(msg.encode())
                            self.wfile.flush()
                        except queue.Empty:
                            # Keepalive ping
                            self.wfile.write(b": keepalive\n\n")
                            self.wfile.flush()
                    
                    # Send final completion event
                    final = {"type": "complete", "status": job.status}
                    self.wfile.write(("data: %s\n\n" % json.dumps(final)).encode())
                    self.wfile.flush()
                except Exception:
                    pass
                finally:
                    with job._sub_lock:
                        if q in job.preview_subscribers:
                            job.preview_subscribers.remove(q)
            elif self.path.startswith("/api/jobs/"):
                job_id = self.path.split("/")[-1]
                job = server.jobs.get(job_id)
                if job is None:
                    self._send(404, {"error": "job not found"})
                else:
                    self._send(200, job.snapshot())
            elif self.path == "/api/driver/pending":
                self._send(200, server.driver_pending())
            elif self.path == "/api/insights":
                try:
                    b23 = len(server.memory.cad_knowledge_all(source="build123d"))
                except Exception:  # noqa: BLE001
                    b23 = 0
                self._send(200, {
                    "examples": len(server.memory.example_summaries()),
                    "tools": len(server.learned_tools),
                    "primer": server.example_primer(),
                    "library": server.library_status(),
                    "build123d": b23,
                })
            elif self.path == "/api/library/status":
                self._send(200, server.library_status())
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self):
            if self._reject_cross_origin():
                return
            # Wrap everything so a _read_json parse error (which sends a 400
            # and re-raises) doesn't crash the handler thread.
            try:
                self._do_post_inner()
            except (ValueError, UnicodeDecodeError):
                pass  # _read_json already sent the 400 response
            except Exception as exc:  # noqa: BLE001
                print("CelidusAI request failed: %s" % exc, file=sys.stderr)
                try:
                    self._send(500, {"error": "Internal server error"})
                except Exception:
                    pass

        def _do_post_inner(self):
            if self.path == "/api/undo":
                job_id, err = server.undo()
                if err:
                    self._send(400, {"error": err})
                else:
                    self._send(200, {"job_id": job_id, "kind": "undo"})
            elif self.path == "/api/redo":
                job_id, err = server.redo()
                if err:
                    self._send(400, {"error": err})
                else:
                    self._send(200, {"job_id": job_id, "kind": "redo"})
            elif self.path == "/api/config":
                data = self._read_json()
                provider = (data.get("provider") or "").strip().lower()
                if not provider:
                    self._send(400, {"error": "provider is required"})
                    return
                api_key = (data.get("api_key") or "").strip()
                try:
                    new_completer = build_completer(provider, api_key=api_key or None)
                except (ValueError, SystemExit) as exc:
                    self._send(400, {"error": str(exc)})
                    return
                server.set_completer(new_completer)
                self._send(200, {
                    "ok": True,
                    "provider": new_completer.provider,
                    "needs_api_key": _server_needs_api_key(server),
                })
            elif self.path == "/api/build":
                data = self._read_json()
                prompt = (data.get("prompt") or "").strip()
                if not prompt:
                    self._send(400, {"error": "prompt is required"})
                    return
                if _server_needs_api_key(server):
                    self._send(400, {
                        "error": "API key required for %s. Enter your API key first."
                                 % getattr(server.completer, "provider", "provider"),
                        "needs_api_key": True,
                    })
                    return
                if not server.driver_alive():
                    server.ensure_freecad()
                base_id = data.get("base_job_id") or None
                if base_id:
                    job, err = server.modify_job(prompt, base_id)
                    if err:
                        self._send(400, {"error": err})
                        return
                else:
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
                # Also attempt to launch FreeCAD if not already connected
                if not server.driver_alive():
                    server.launch_freecad = True
                    server.ensure_freecad()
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
            elif self.path == "/api/learn/examples":
                files, tools = server.learn_from_examples()
                server.example_files = len(server.memory.example_summaries())
                server.example_tools = len(server.learned_tools)
                self._send(200, {"files": files, "tools": tools,
                                 "total_files": server.example_files,
                                 "total_tools": server.example_tools})
            elif self.path == "/api/library/learn":
                server.start_library_learning()
                self._send(200, server.library_status())
            elif self.path == "/api/library/stop":
                server._library_stop.set()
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


PROVIDERS = ("openrouter", "openai", "anthropic", "mistral", "nvidia", "google",
             "bai", "huggingface", "local", "mock")


def build_completer(provider, api_key=None):
    provider = (provider or "openrouter").strip().lower()
    if provider == "mock":
        return MockCompleter()
    if provider in ("local", "ollama"):
        return LocalCompleter()
    if provider in ("nvidia", "nim"):
        return NVIDIACompleter(api_key=api_key)
    if provider in ("google", "gemini"):
        return GoogleCompleter(api_key=api_key)
    if provider in ("huggingface", "hf"):
        return HuggingFaceCompleter(token=api_key)
    if provider in ("bai", "b.ai"):
        return BAICompleter(api_key=api_key)
    if provider in ("openai", "openrouter", "anthropic", "mistral"):
        import celidusai_core
        cls = {
            "openai": celidusai_core.OpenAICompleter,
            "openrouter": celidusai_core.OpenRouterCompleter,
            "anthropic": celidusai_core.AnthropicCompleter,
            "mistral": celidusai_core.MistralCompleter,
        }[provider]
        return cls(api_key=api_key)
    raise ValueError(
        "Unknown provider: %s (%s)" % (provider, ", ".join(PROVIDERS)))


def main(argv=None):
    argv = list(argv if argv is not None else sys.argv[1:])
    provider = "openrouter"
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

    try:
        completer = build_completer(provider)
    except ValueError as exc:
        raise SystemExit(str(exc)) from None
    host_error = validate_loopback_host(HOST)
    if host_error:
        raise SystemExit(host_error)
    server = CelidusAIServer(completer, launch_freecad=not no_launch)
    httpd = ThreadingHTTPServer((HOST, port), make_handler(server))
    print("CelidusAI launcher on http://%s:%d  (provider: %s)" % (
        HOST, port, completer.provider))
    if _server_needs_api_key(server):
        print("API key: not set - enter your own key in the launcher page "
              "(kept in memory only).")
    print("FreeCAD: %s" % (find_freecad() or "NOT FOUND - set FREECAD_EXE"))
    print("Open the launcher page in your browser, then type a design.")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()
