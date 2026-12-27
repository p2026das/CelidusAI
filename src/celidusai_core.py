# -*- coding: utf-8 -*-
"""
CelidusAI core
============
Shared implementation behind the CelidusAI FreeCAD copilot macros.

CelidusAI is an AI-powered text-to-CAD tool: you describe a part in plain
English inside a chat dock, an LLM (OpenAI / Anthropic / Mistral) turns the
description into a FreeCAD Python script, and CelidusAI executes that script in
your document to build a precise 3D model.

This module contains everything shared by the provider macros in this folder:

  * the chat dock UI (PySide),
  * one client class per supported LLM provider,
  * code extraction + safe execution of the generated script,
  * the system prompt that teaches the model how to drive FreeCAD.

Run this module only from inside FreeCAD's Python, by loading one of the
provider macros (e.g. ``CelidusAI-OpenAI.FCMacro``). The imports below are
guarded so the module can still be imported elsewhere for tooling/tests.

Copyright (c) 2026 Debabrata Das, founder of CelidusAI.
"""

import html
import json
import os
import re
import sys
import traceback

__version__ = "1.0.0"

# ---------------------------------------------------------------------------
# FreeCAD / PySide imports (guarded so this file can be syntax-checked and
# unit-tested outside FreeCAD)
# ---------------------------------------------------------------------------

try:
    import FreeCAD as App
    import FreeCADGui as Gui
    import Part

    _IN_FREECAD = True
except ImportError:
    App = Gui = Part = None
    _IN_FREECAD = False

try:
    # FreeCAD 0.20+ ships a "PySide" shim that maps to PySide2 (Qt5).
    from PySide import QtCore, QtGui, QtWidgets
except ImportError:
    try:
        from PySide2 import QtCore, QtGui, QtWidgets
    except ImportError:
        try:
            # Qt4-era FreeCAD: widgets live in QtGui.
            from PySide import QtCore, QtGui

            QtWidgets = QtGui
        except ImportError:
            QtCore = QtGui = QtWidgets = None

# ---------------------------------------------------------------------------
# API key / configuration helpers
# ---------------------------------------------------------------------------

# Folder this module lives in (also used to find a local .env file).
_THIS_DIR = os.path.dirname(os.path.abspath(__file__))
if _THIS_DIR not in sys.path:
    sys.path.insert(0, _THIS_DIR)


def _load_env_file():
    """Load KEY=VALUE pairs from a .env file next to this module, without
    overriding variables that are already set in the environment."""
    env_path = os.path.join(_THIS_DIR, ".env")
    if not os.path.isfile(env_path):
        return
    try:
        with open(env_path, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and value and key not in os.environ:
                    os.environ[key] = value
    except OSError:
        pass


_load_env_file()


def lookup_api_key(env_vars, config_key):
    """Return a configured API key, or None if none is set."""
    for var in env_vars or ():
        value = os.environ.get(var)
        if value and value.strip():
            return value.strip()
    config_path = os.path.join(os.path.expanduser("~"), ".celidusai.json")
    try:
        with open(config_path, "r", encoding="utf-8") as fh:
            config = json.load(fh)
        value = config.get(config_key)
        if value and str(value).strip():
            return str(value).strip()
    except (OSError, ValueError):
        pass
    return None


def resolve_api_key(env_vars, config_key, service):
    """Resolve an API key from, in order: environment variables, a JSON config
    file at ``~/.celidusai.json``. Raises a helpful RuntimeError if absent."""
    value = lookup_api_key(env_vars, config_key)
    if value:
        return value
    config_path = os.path.join(os.path.expanduser("~"), ".celidusai.json")
    raise RuntimeError(
        "No API key found for %s.\n"
        "Enter your API key in the CelidusAI UI, set the environment variable %s,\n"
        "add {\"%s\": \"...\"} to %s, or copy .env.example to src/.env and fill it in."
        % (service, env_vars[0], config_key, config_path)
    )


def _completer_key_attr(completer):
    for attr in ("_api_key", "api_key", "_token", "token"):
        if hasattr(completer, attr):
            return attr
    return None


def completer_needs_api_key(completer):
    """True when the provider requires a key that is not configured yet."""
    if completer is None or not getattr(completer, "api_key_env_vars", None):
        return False
    attr = _completer_key_attr(completer)
    if attr and getattr(completer, attr):
        return False
    return lookup_api_key(
        getattr(completer, "api_key_env_vars", ()),
        getattr(completer, "api_key_config_key", ""),
    ) is None


def set_completer_api_key(completer, api_key):
    """Store a user-supplied key in memory on the completer (never on disk)."""
    attr = _completer_key_attr(completer) or "_api_key"
    setattr(completer, attr, (api_key or "").strip())


def prompt_for_api_key(completer, parent=None):
    """Ask the user for their API key with a Qt dialog (FreeCAD GUI only)."""
    if QtWidgets is None:
        return None
    service = getattr(completer, "service_name", None) or getattr(
        completer, "provider", "provider")
    text, ok = QtWidgets.QInputDialog.getText(
        parent,
        "CelidusAI - %s API key" % service,
        "Enter your %s API key.\n"
        "It is kept in memory for this session only." % service,
        QtWidgets.QLineEdit.Password,
    )
    if not ok or not (text or "").strip():
        return None
    key = text.strip()
    set_completer_api_key(completer, key)
    return key


def _require_module(name):
    """Import a third-party package, with a readable error if missing."""
    try:
        return __import__(name)
    except ImportError:
        raise RuntimeError(
            "The '%s' package is not installed in FreeCAD's Python.\n"
            "Install it with:  pip install %s" % (name, name)
        ) from None


# ---------------------------------------------------------------------------
# LLM provider clients
# ---------------------------------------------------------------------------

def _grab(obj, key):
    """Read ``obj[key]`` or ``obj.key`` - the provider SDKs return a mix of
    dicts and Pydantic-style objects."""
    try:
        return obj[key]
    except (TypeError, KeyError, IndexError):
        return getattr(obj, key, None)


def _normalize_openai_tool_calls(tool_calls):
    """Normalize OpenAI / Mistral / OpenRouter tool_calls into the common
    shape the agent loop consumes."""
    out = []
    for tc in tool_calls or []:
        fn = _grab(tc, "function")
        try:
            args = json.loads(_grab(fn, "arguments") or "{}")
        except (ValueError, TypeError):
            args = {}
        out.append({
            "id": _grab(tc, "id"),
            "name": _grab(fn, "name"),
            "arguments": args,
        })
    return out


def _normalize_anthropic_tool_calls(content):
    """Normalize Anthropic content blocks (text + tool_use) into the common
    shape the agent loop consumes. Preserves each tool_use id so results can
    be mapped back."""
    out = []
    text = ""
    for block in content or []:
        btype = _grab(block, "type")
        if btype == "text":
            text += (_grab(block, "text") or "")
        elif btype == "tool_use":
            out.append({
                "id": _grab(block, "id"),
                "name": _grab(block, "name"),
                "arguments": dict(_grab(block, "input") or {}),
            })
    return text, out


def _anthropic_tools(tools):
    """Convert the provider-agnostic schema (type:function wrapper with
    ``parameters``) into Anthropic's ``{name, description, input_schema}``."""
    result = []
    for tool in tools or []:
        fn = tool.get("function", tool)
        result.append({
            "name": fn.get("name"),
            "description": fn.get("description", ""),
            "input_schema": fn.get("parameters", {"type": "object"}),
        })
    return result


class OpenAICompleter(object):
    """Chat completion client for OpenAI."""

    provider = "OpenAI"
    service_name = "OpenAI"
    api_key_env_vars = ("OPENAI_API_KEY",)
    api_key_config_key = "openai_api_key"
    default_model = "gpt-4o"

    def __init__(self, model=None, api_key=None):
        self.model = model or os.environ.get("CELIDUSAI_OPENAI_MODEL") or self.default_model
        self._api_key = api_key

    def complete(self, system, messages):
        openai = _require_module("openai")
        client = openai.OpenAI(
            api_key=self._api_key
            or resolve_api_key(["OPENAI_API_KEY"], "openai_api_key", "OpenAI")
        )
        response = client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": system}] + messages,
            max_tokens=4096,
        )
        return response.choices[0].message.content

    def complete_with_tools(self, system, messages, tools):
        openai = _require_module("openai")
        client = openai.OpenAI(
            api_key=self._api_key
            or resolve_api_key(["OPENAI_API_KEY"], "openai_api_key", "OpenAI")
        )
        response = client.chat.completions.create(
            model=self.model,
            messages=[{"role": "system", "content": system}] + messages,
            max_tokens=4096,
            tools=tools or None,
        )
        msg = response.choices[0].message
        return {
            "text": msg.content or "",
            "tool_calls": _normalize_openai_tool_calls(msg.tool_calls),
        }

    def tool_result_message(self, tool_call_id, result):
        return {"role": "tool", "tool_call_id": tool_call_id, "content": result}


class AnthropicCompleter(object):
    """Chat completion client for Anthropic's Claude."""

    provider = "Anthropic"
    service_name = "Anthropic"
    api_key_env_vars = ("ANTHROPIC_API_KEY", "CLAUDE_API_KEY")
    api_key_config_key = "anthropic_api_key"
    default_model = "claude-3-5-sonnet-20241022"

    def __init__(self, model=None, api_key=None):
        self.model = model or os.environ.get("CELIDUSAI_ANTHROPIC_MODEL") or self.default_model
        self._api_key = api_key

    def complete(self, system, messages):
        anthropic = _require_module("anthropic")
        client = anthropic.Anthropic(
            api_key=self._api_key
            or resolve_api_key(
                ["ANTHROPIC_API_KEY", "CLAUDE_API_KEY"],
                "anthropic_api_key",
                "Anthropic",
            )
        )
        response = client.messages.create(
            model=self.model,
            max_tokens=4096,
            system=system,
            messages=messages,
        )
        return response.content[0].text

    def complete_with_tools(self, system, messages, tools):
        anthropic = _require_module("anthropic")
        client = anthropic.Anthropic(
            api_key=self._api_key
            or resolve_api_key(
                ["ANTHROPIC_API_KEY", "CLAUDE_API_KEY"],
                "anthropic_api_key",
                "Anthropic",
            )
        )
        response = client.messages.create(
            model=self.model,
            max_tokens=4096,
            system=system,
            messages=messages,
            tools=_anthropic_tools(tools) or None,
        )
        text, calls = _normalize_anthropic_tool_calls(response.content)
        return {"text": text, "tool_calls": calls}

    def tool_result_message(self, tool_call_id, result):
        return {
            "role": "user",
            "content": [
                {"type": "tool_result", "tool_use_id": tool_call_id,
                 "content": result}
            ],
        }


class MistralCompleter(object):
    """Chat completion client for Mistral AI."""

    provider = "Mistral AI"
    service_name = "Mistral AI"
    api_key_env_vars = ("MISTRAL_API_KEY",)
    api_key_config_key = "mistral_api_key"
    default_model = "mistral-large-latest"

    def __init__(self, model=None, api_key=None):
        self.model = model or os.environ.get("CELIDUSAI_MISTRAL_MODEL") or self.default_model
        self._api_key = api_key

    def complete(self, system, messages):
        mistralai = _require_module("mistralai")
        client = mistralai.Mistral(
            api_key=self._api_key
            or resolve_api_key(["MISTRAL_API_KEY"], "mistral_api_key", "Mistral AI")
        )
        response = client.chat.complete(
            model=self.model,
            messages=[{"role": "system", "content": system}] + messages,
            max_tokens=4096,
        )
        return response.choices[0].message.content

    def complete_with_tools(self, system, messages, tools):
        mistralai = _require_module("mistralai")
        client = mistralai.Mistral(
            api_key=self._api_key
            or resolve_api_key(["MISTRAL_API_KEY"], "mistral_api_key", "Mistral AI")
        )
        response = client.chat.complete(
            model=self.model,
            messages=[{"role": "system", "content": system}] + messages,
            max_tokens=4096,
            tools=tools or None,
        )
        msg = response.choices[0].message
        return {
            "text": msg.content or "",
            "tool_calls": _normalize_openai_tool_calls(msg.tool_calls),
        }

    def tool_result_message(self, tool_call_id, result):
        return {"role": "tool", "tool_call_id": tool_call_id, "content": result}


# ---------------------------------------------------------------------------
# OpenRouter (one key, many models: OpenAI, Claude, Mistral, ...)
# ---------------------------------------------------------------------------

OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"


def build_openrouter_request(model, system, messages, tools=None):
    """Build the OpenAI-compatible chat payload OpenRouter expects."""
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": system}] + messages,
        "max_tokens": 4096,
    }
    if tools:
        payload["tools"] = tools
    return payload


class OpenRouterCompleter(object):
    """Chat completion client for OpenRouter (OpenAI-compatible endpoint).

    Uses only the Python standard library (urllib), so no extra package has to
    be pip-installed into FreeCAD's Python. One API key unlocks models from
    OpenAI, Anthropic, Mistral, Google, Meta, ...
    """

    provider = "OpenRouter"
    service_name = "OpenRouter"
    api_key_env_vars = ("OPENROUTER_API_KEY",)
    api_key_config_key = "openrouter_api_key"
    default_model = "openai/gpt-4o-mini"

    def __init__(self, model=None, api_key=None):
        self.model = (
            model
            or os.environ.get("CELIDUSAI_OPENROUTER_MODEL")
            or self.default_model
        )
        self._api_key = api_key

    def complete(self, system, messages):
        import urllib.error
        import urllib.request

        api_key = self._api_key or resolve_api_key(
            ["OPENROUTER_API_KEY"], "openrouter_api_key", "OpenRouter"
        )
        payload = build_openrouter_request(self.model, system, messages)
        request = urllib.request.Request(
            OPENROUTER_API_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": "Bearer " + api_key,
                "Content-Type": "application/json",
                "X-Title": "CelidusAI (FreeCAD text-to-CAD)",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500]
            raise RuntimeError(
                "OpenRouter API error %s: %s" % (exc.code, body)
            ) from None
        except urllib.error.URLError as exc:
            raise RuntimeError(
                "Could not reach OpenRouter: %s" % exc.reason
            ) from None
        try:
            return data["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError):
            raise RuntimeError(
                "Unexpected OpenRouter response: %s" % str(data)[:500]
            ) from None

    def complete_with_tools(self, system, messages, tools):
        import urllib.error
        import urllib.request

        api_key = self._api_key or resolve_api_key(
            ["OPENROUTER_API_KEY"], "openrouter_api_key", "OpenRouter"
        )
        payload = build_openrouter_request(self.model, system, messages, tools)
        request = urllib.request.Request(
            OPENROUTER_API_URL,
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": "Bearer " + api_key,
                "Content-Type": "application/json",
                "X-Title": "CelidusAI (FreeCAD text-to-CAD)",
            },
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                data = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:500]
            raise RuntimeError(
                "OpenRouter API error %s: %s" % (exc.code, body)
            ) from None
        except urllib.error.URLError as exc:
            raise RuntimeError(
                "Could not reach OpenRouter: %s" % exc.reason
            ) from None
        try:
            msg = data["choices"][0]["message"]
        except (KeyError, IndexError, TypeError):
            raise RuntimeError(
                "Unexpected OpenRouter response: %s" % str(data)[:500]
            ) from None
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


# ---------------------------------------------------------------------------
# Local commands (handled without calling the LLM)
# ---------------------------------------------------------------------------

CLEAR_PATTERN = re.compile(
    r"^(clear|delete|remove|wipe)\s+(all|everything|the document|the model|objects)",
    re.IGNORECASE,
)


# ---------------------------------------------------------------------------
# System prompt / document state
# ---------------------------------------------------------------------------

def describe_document(doc):
    """Return a human-readable description of every object in ``doc``."""
    if doc is None:
        return (
            "No document is open. Your script may create one with "
            "App.newDocument() if needed."
        )
    lines = []
    for obj in doc.Objects:
        bits = ["%s (%s)" % (getattr(obj, "Name", "?"), getattr(obj, "TypeId", "?"))]
        try:
            pos = obj.Placement.Base
            bits.append("position=(%.3f, %.3f, %.3f)" % (pos.x, pos.y, pos.z))
        except Exception:
            pass
        for prop in ("Length", "Width", "Height", "Radius", "FilletRadius"):
            try:
                bits.append("%s=%s" % (prop, getattr(obj, prop)))
            except Exception:
                pass
        lines.append(" - " + " | ".join(bits))
    return "\n".join(lines) if lines else "No objects yet."


def build_system_message(doc):
    """Build the system prompt, including the current state of the document
    so the model can modify existing objects instead of duplicating them."""
    return (
        "You are CelidusAI, an AI copilot inside FreeCAD that turns plain-English "
        "descriptions into Python code that builds precise 3D CAD models.\n\n"
        "OUTPUT FORMAT\n"
        " - Answer with a short explanation, then the complete script inside a "
        "single ```python ... ``` fenced code block.\n"
        " - Only the fenced block will be executed, so keep all logic inside it.\n\n"
        "ENVIRONMENT\n"
        " - The script runs inside FreeCAD. 'App' (alias of FreeCAD), 'Part' and "
        "'Gui' (alias of FreeCADGui) are pre-imported. Import Draft, Sketcher, "
        "PartDesign, Mesh, Fem etc. at the top of your script when needed.\n"
        " - Dimensions are in millimetres. A '20mm diameter' cylinder means "
        "Radius = 10.\n\n"
        "OBJECT HANDLING\n"
        " - First read CURRENT DOCUMENT STATE below. NEVER recreate an object that "
        "already exists; modify it via doc.getObject('Name').\n"
        " - Create primitives either with doc.addObject('Part::Box', 'Name') then set "
        "Length/Width/Height, or with Part.makeBox(...) / Part.makeSphere(...) / "
        "Part.makeCylinder(...) followed by Part.show(...).\n"
        " - Position objects with obj.Placement = App.Placement(App.Vector(x, y, z), "
        "App.Rotation()).\n"
        " - Colour objects with float triplets: obj.ViewObject.ShapeColor = (0.8, 0.2, 0.1).\n"
        " - Boolean operations: Part.Fuse(shape1, shape2), Part.Cut(shape1, shape2), "
        "Part.Common(shape1, shape2), or the object methods obj.fuse(other), obj.cut(other).\n\n"
        "SOLID MODEL RULES\n"
        " - The result must be SOLID BODIES - FreeCAD 'PartDesign::Body' objects "
        "that hold exactly one closed solid, with a feature tree that reads like "
        "a real FreeCAD model: Body -> Sketch -> Pad (or Pocket/Revolution).\n"
        " - PREFERRED, sketch-based workflow (how FreeCAD users model):\n"
        "   import FreeCAD as App\n"
        "   import Part, PartDesign, Sketcher\n"
        "   doc = App.ActiveDocument or App.newDocument()\n"
        "   body = doc.addObject('PartDesign::Body', 'Body')\n"
        "   sketch = body.newObject('Sketcher::SketchObject', 'Sketch')\n"
        "   sketch.AttachmentSupport = (doc.getObject('Origin'), ['XY_Plane'])\n"
        "   sketch.MapMode = 'FlatFace'\n"
        "   sketch.addGeometry([\n"
        "       Part.LineSegment(App.Vector(-50, -25, 0), App.Vector(50, -25, 0)),\n"
        "       Part.LineSegment(App.Vector(50, -25, 0), App.Vector(50, 25, 0)),\n"
        "       Part.LineSegment(App.Vector(50, 25, 0), App.Vector(-50, 25, 0)),\n"
        "       Part.LineSegment(App.Vector(-50, 25, 0), App.Vector(-50, -25, 0)),\n"
        "   ], False)\n"
        "   sketch.addConstraint([\n"
        "       Sketcher.Constraint('Coincident', 0, 2, 1, 1),\n"
        "       Sketcher.Constraint('Coincident', 1, 2, 2, 1),\n"
        "       Sketcher.Constraint('Coincident', 2, 2, 3, 1),\n"
        "       Sketcher.Constraint('Coincident', 3, 2, 0, 1),\n"
        "       Sketcher.Constraint('Vertical', 0),\n"
        "       Sketcher.Constraint('Vertical', 2),\n"
        "       Sketcher.Constraint('Horizontal', 1),\n"
        "       Sketcher.Constraint('Horizontal', 3),\n"
        "   ])\n"
        "   pad = body.newObject('PartDesign::Pad', 'Pad')\n"
        "   pad.Profile = (sketch, [''])\n"
        "   pad.Length = 15\n"
        "   doc.recompute()\n"
        " - CRITICAL: copy the rectangle constraint list above VERBATIM. The "
        "geometry coordinates already set the size, so never add DistanceX/"
        "DistanceY/Symmetric constraints of your own. For a line in a sketch, "
        "valid point elements are 1 (start) and 2 (end); element 0 is INVALID "
        "and makes the whole sketch malformed, which breaks the Pad.\n"
        " - HOLES: add a circle to a SECOND sketch, then cut with "
        "PartDesign::Pocket. Working template:\n"
        "   holeSketch = body.newObject('Sketcher::SketchObject', 'HoleSketch')\n"
        "   holeSketch.AttachmentSupport = (doc.getObject('Origin'), ['XY_Plane'])\n"
        "   holeSketch.MapMode = 'FlatFace'\n"
        "   holeSketch.addGeometry(Part.Circle(App.Vector(0, 0, 0), App.Vector(0, 0, 1), 10), False)\n"
        "   holeSketch.addConstraint(Sketcher.Constraint('Radius', 0, 10))\n"
        "   pocket = body.newObject('PartDesign::Pocket', 'Pocket')\n"
        "   pocket.Profile = (holeSketch, [''])\n"
        "   pocket.Length = 15\n"
        "   pocket.Reversed = True  # cut INTO the pad when the sketch is on the XY plane\n"
        "   doc.recompute()\n"
        "   IMPORTANT: a Pocket whose sketch is attached to the XY plane must "
        "have Reversed = True or it removes nothing (verified on FreeCAD 1.1).\n"
        " - CRITICAL: Part.Circle takes EXACTLY three arguments - "
        "Part.Circle(App.Vector(cx, cy, 0), App.Vector(0, 0, 1), radius). "
        "A two-argument call (center, radius) crashes with a TypeError.\n"
        " - CRITICAL: attach EVERY sketch to (doc.getObject('Origin'), "
        "['XY_Plane']) - never to the Body object itself.\n"
        " - CRITICAL: a sketch that holds only a circle has ONE geometry "
        "(GeoId 0); its center is element 3. Never add a constraint that "
        "references a geometry that does not exist - e.g. "
        "Sketcher.Constraint('Coincident', 0, 3, 1, 1) fails because there is "
        "no geometry 1. Radius constraints need no second geometry: "
        "Sketcher.Constraint('Radius', 0, 10).\n"
        " - Lathe-style parts: body.newObject('PartDesign::Revolution', ...) with "
        "Axis set to the sketch's 'N_Axis' or a construction line.\n"
        " - Lathe-style parts: body.newObject('PartDesign::Revolution', ...) with "
        "Axis set to the sketch's 'N_Axis' or a construction line.\n"
        " - For pure primitive shapes (sphere, torus) you may instead use PartDesign "
        "additive features: body.newObject('PartDesign::AdditiveSphere', 'Name') "
        "with feat.Radius = ... and feat.Placement = App.Placement(...).\n"
        " - Never leave wires, faces or open shells as the model's output, and "
        "never leave several disjoint solids in one object.\n"
        " - If anything fails, fall back to a valid solid shape and say so.\n"
        " - If a boolean or feature fails, fall back to a valid solid shape and "
        "say so.\n\n"
        "SKETCHER REFERENCE\n"
        " - Sketch geometries are created with sketch.addGeometry(geo, False); "
        "the second argument True makes it construction geometry. One sketch can "
        "hold many geometries - build the whole profile, then Pad/Pocket/Groove it.\n"
        " - Point: not scriptable in this FreeCAD build.\n"
        " - Line: sketch.addGeometry(Part.LineSegment(App.Vector(x0, y0, 0), "
        "App.Vector(x1, y1, 0)), False)\n"
        " - Circle: sketch.addGeometry(Part.Circle(App.Vector(cx, cy, 0), "
        "App.Vector(0, 0, 1), radius), False) - EXACTLY three arguments.\n"
        " - Arc: sketch.addGeometry(Part.ArcOfCircle(Part.Circle(center, normal, "
        "radius), startRad, endRad), False) - angles in RADIANS, CCW from +X.\n"
        " - Ellipse: sketch.addGeometry(Part.Ellipse(App.Vector(cx, cy, 0), "
        "majorRadius, minorRadius), False)\n"
        " - B-spline: c = Part.BSplineCurve(); c.interpolate([App.Vector(x, y, 0), "
        "...]); sketch.addGeometry(c, False)\n"
        " - Slot / polyline / fillet: prefer the CelidusAI tools (sketch_slot, "
        "sketch_polyline) over hand-rolling; hyperbola/parabola/sketch-chamfer are "
        "NOT available in this build.\n"
        " - Constraints: sketch.addConstraint(Sketcher.Constraint('Type', "
        "*indices)). Geometry elements are indexed 0..n-1; a line's endpoints are "
        "elements 1 (start) and 2 (end); a circle/arc center is element 3; element "
        "0 is INVALID for a line. Never reference a geometry that does not exist.\n"
        " - Constraint types: Coincident, Horizontal, Vertical, HorizontalDistance, "
        "VerticalDistance, Distance, DistanceX, DistanceY, Radius, Diameter, Angle, "
        "Perpendicular, Parallel, Tangent, Equal, Symmetric, PointOnObject, Block, "
        "Lock, SnellsLaw, InternalAlignment.\n"
        "   * Radius: Sketcher.Constraint('Radius', geoId, radius)\n"
        "   * Distance: Sketcher.Constraint('Distance', g1, p1, g2, p2, value)\n"
        "   * DistanceX/Y: Sketcher.Constraint('DistanceX', g1, p1, g2, p2, value)\n"
        "   * Coincident: Sketcher.Constraint('Coincident', g1, p1, g2, p2)\n"
        "   * Symmetric: Sketcher.Constraint('Symmetric', g1, p1, g2, p2, g3, p3)\n"
        "   * Angle: Sketcher.Constraint('Angle', g1, p1, g2, p2, value)\n"
        " - CRITICAL: never add DistanceX/DistanceY/Symmetric to the rectangle "
        "template above - its coordinates already set the size.\n\n"
        "PARTDESIGN REFERENCE\n"
        " - A Body holds one fused solid; every feature is added with "
        "body.newObject('PartDesign::<Type>', 'Name') and properties are set on "
        "the returned feature object.\n"
        " - Additive primitives: AdditiveBox (Length/Width/Height), AdditiveCylinder "
        "(Radius/Height), AdditiveSphere (Radius), AdditiveCone (Radius1/Radius2/"
        "Height), AdditiveEllipsoid (Radius1/Radius2/Radius3), AdditivePrism "
        "(Polygon/Circumradius/Height), AdditiveWedge (Xmin/Xmax/Ymin/Ymax/Zmin/"
        "Zmax/X2min/X2max/Z2min/Z2max), AdditiveTorus (Radius1/Radius2).\n"
        " - AdditiveHelix sweeps a PROFILE sketch around an axis: feat.Profile = "
        "(sketch, ['']), feat.Pitch, feat.Height, feat.LeftHanded.\n"
        " - Sketch-based features: Pad and Revolution (additive), Pocket and Groove "
        "(subtractive). All set feat.Profile = (sketch, ['']); Pad.Length, "
        "Pocket.Length + Pocket.Reversed = True (XY sketch cuts INTO the pad), "
        "Revolution.Angle + Axis = sketch.getAxis('N_Axis'), Groove.Angle + Reversed.\n"
        " - Subtractive primitives: SubtractiveBox/Cylinder/Sphere/Cone/Prism/Torus/"
        "Helix, plus SubtractivePipe (Profile + Spine) and SubtractiveLoft (Profile "
        "list) - all cut material out of the solid.\n"
        " - Hole: PartDesign::Hole, feat.Profile = (circleSketch, ['']), feat."
        "Diameter, feat.Depth, feat.Threaded (clearance/threaded hole).\n"
        " - Dress-up: PartDesign::Fillet (feat.Radius, feat.Base = (feature, "
        "['Edge1', ...])), PartDesign::Chamfer (feat.Size), PartDesign::Draft "
        "(feat.Angle, feat.BaseFeature = feature), PartDesign::Thickness (feat."
        "Value = wall mm, feat.Mode = 'Skin', feat.BaseFeature = feature).\n"
        " - Patterns: PartDesign::LinearPattern (feat.Originals = [feature], feat."
        "Direction = (body.getObject('X_Axis'), ['']), feat.Length, feat.Occurrences), "
        "PartDesign::PolarPattern (feat.Axis = (body.getObject('Z_Axis'), ['']), feat."
        "Angle, feat.Occurrences), PartDesign::Mirrored (feat.MirrorPlane = "
        "(body.getObject('XZ_Plane'), [''])), PartDesign::MultiTransform (feat."
        "Transformations = [linearPat, polarPat]). The datum reference subform must "
        "be [''] (an empty-string element) - a bare [] yields a NULL pattern shape. "
        "Pattern the SUBTRACTIVE feature that just cut the material (e.g. the Pocket), "
        "not an early additive base feature.\n"
        " - Chamfer/Fillet ordering: a Chamfer created after a Fillet in this build "
        "produces a NULL shape - always chamfer first, then fillet (or use only one).\n"
        " - Face-attached sketches: sketch_rectangle / sketch_circle accept attach="
        "'Feature:faceIndex' (1-based, e.g. 'Pad:6') to map the sketch onto a face, "
        "so bosses and pockets can sit on top faces instead of only the ground plane.\n"
        " - Boolean: PartDesign::Boolean, feat.Type = 'Fuse'/'Cut'/'Common', feat."
        "Group = [otherBody]. Clone is not available in this build.\n\n"
        "BUILDING PROCESS\n"
        " - PartDesign chain (single fused body, mirror of the PartDesignExample): "
        "1) new_body, 2) sketch_rectangle -> add_pad for the base solid, 3) one "
        "sketch_circle + add_pocket per through bore, 4) sketch_rectangle with "
        "attach='Pad:N' -> add_pad for bosses on top faces, 5) sketch_circle with "
        "attach='Pad001:N' -> add_pocket for bolt holes on the boss, 6) add_polar_"
        "pattern (360 deg) of the LAST pocket, 7) add_chamfer_feature then "
        "add_fillet_feature to finish.\n"
        " - Part-workbench machining (EngineBlock-style booleans): create_box for "
        "the stock block, create_cylinder for each bore, place it, cut from the box, "
        "mirror_object symmetric features, fuse_many the halves, extrude_sketch 2D "
        "profiles to make cutters, cut them from the stock. Every boolean needs its "
        "inputs recomputed first.\n"
        " - Assembly (AssemblyExample): add parts, then App::Link them into an "
        "Assembly::AssemblyObject and add joints (Grounded / Revolute / Slider / "
        "Cylindrical).\n\n"
        "CONVENTIONS\n"
        " - Use clear, descriptive object names (e.g. 'BasePlate', 'BearingHole').\n"
        " - Wrap risky operations in try/except and report problems with "
        "FreeCAD.Console.PrintMessage(str(e)).\n"
        " - Never use input() or print(); use FreeCAD.Console.PrintMessage().\n"
        " - End every script with App.ActiveDocument.recompute().\n\n"
        "CURRENT DOCUMENT STATE\n" + describe_document(doc)
    )


# ---------------------------------------------------------------------------
# Code extraction & execution
# ---------------------------------------------------------------------------

def extract_code(response):
    """Extract the first run of fenced python code from an LLM response."""
    blocks = re.findall(r"```(?:python|py)?\s*(.*?)```", response, re.DOTALL)
    if blocks:
        return "\n\n".join(block.strip() for block in blocks)
    return None


def build_exec_env():
    """Build the global namespace the generated script runs in."""
    env = {
        "__name__": "__main__",
        "App": App,
        "FreeCAD": App,
        "Gui": Gui,
        "FreeCADGui": Gui,
        "Part": Part,
    }
    # Expose whichever optional workbenches are available.
    for mod_name in (
        "Draft",
        "Sketcher",
        "PartDesign",
        "Mesh",
        "Fem",
        "ObjectsFem",
        "FemGui",
        "TechDraw",
        "Spreadsheet",
        "BOPTools",
    ):
        try:
            env[mod_name] = __import__(mod_name)
        except Exception:
            pass
    return env


def execute_code(code):
    """Execute a generated FreeCAD script in a controlled namespace."""
    doc = App.ActiveDocument
    if doc is None:
        doc = App.newDocument("CelidusAI")
    env = build_exec_env()
    exec(compile(code, "<celidusai-generated>", "exec"), env)
    doc.recompute()
    try:
        Gui.SendMsgToActiveView("ViewFit")
    except Exception:
        pass


def is_closed_solid(shape):
    """Return True if a FreeCAD shape is one closed solid.

    Version-robust: FreeCAD 1.1 returns Part.Solid / Part.Compound wrappers
    for PartDesign feature shapes; Part.Solid does not expose .isSolid() and
    a Body with a hole comes back as a Compound holding exactly one solid.
    The reliable test is the Solids list: exactly one solid means OK.
    """
    try:
        if shape.isSolid():
            return True
    except AttributeError:
        pass
    try:
        return len(shape.Solids) == 1
    except Exception:
        return False


def check_solid_shapes(doc):
    """Return descriptions of objects that are not a single closed solid body.

    FreeCAD primitives and PartDesign bodies are solids by definition. A shape
    that exists but isn't solid (open shell / 2D shape), or that contains
    several disjoint solids, means the model is not a proper solid body.
    """
    if doc is None:
        return []
    warnings = []
    for obj in doc.Objects:
        # Skip datum / origin / coordinate-system helpers and sketches: they are
        # not meant to be solids (warnings would be pure noise after every build).
        tid = getattr(obj, "TypeId", "") or ""
        if tid.startswith("App::") or "Datum" in tid or "Sketch" in tid:
            continue
        try:
            shape = obj.Shape
        except Exception:
            continue  # no Shape property (groups, ...)
        try:
            n_solids = len(shape.Solids)
        except Exception:
            n_solids = None
        if n_solids == 1:
            continue  # one solid, possibly wrapped in a Compound - OK
        if n_solids and n_solids > 1:
            warnings.append(obj.Name + " (%d disjoint solids)" % n_solids)
            continue
        # No solids at all: open shell, 2D shape, or a broken wrapper.
        if is_closed_solid(shape):
            continue
        warnings.append(obj.Name + " (not a solid)")
    return warnings


# ---------------------------------------------------------------------------
# Chat dock UI (PySide)
# ---------------------------------------------------------------------------

if QtWidgets is None:  # imported outside FreeCAD: placeholder only

    class ChatDock(object):
        def __init__(self, *args, **kwargs):
            raise RuntimeError(
                "CelidusAI must run inside FreeCAD (PySide not available here)."
            )

else:

    class ChatDock(QtWidgets.QDockWidget):
        """The 'Ask CelidusAI' chat dock. Takes any object with a
        ``complete(system, messages)`` method (see the provider clients)."""

        HISTORY_LIMIT = 10  # how many previous messages to send as context

        def __init__(self, completer, parent=None):
            super(ChatDock, self).__init__("Ask CelidusAI", parent)
            self.setObjectName("AskCelidusAIDock")
            self.completer = completer
            self.message_history = []  # [{"role": ..., "content": ...}, ...]
            self._busy = False

            self.setAllowedAreas(
                QtCore.Qt.LeftDockWidgetArea | QtCore.Qt.RightDockWidgetArea
            )
            self.setMinimumWidth(360)
            self.setStyleSheet(
                """
                QDockWidget {
                    border: none;
                    background-color: #1e1e1e;
                    color: #e0e0e0;
                }
                QDockWidget::title {
                    background-color: #2d2d2d;
                    color: #ffffff;
                    padding: 8px;
                    font-weight: bold;
                    font-size: 14px;
                    border-bottom: 1px solid #3d3d3d;
                }
                """
            )

            central = QtWidgets.QWidget(self)
            layout = QtWidgets.QVBoxLayout(central)
            layout.setContentsMargins(12, 12, 12, 12)
            layout.setSpacing(10)

            self.provider_label = QtWidgets.QLabel(
                "Powered by " + completer.provider, central
            )
            self.provider_label.setStyleSheet(
                "color: #8a8a8a; font-size: 11px; padding: 0 2px;"
            )
            layout.addWidget(self.provider_label)

            # Chat display ---------------------------------------------------
            self.chat_display = QtWidgets.QTextEdit(central)
            self.chat_display.setReadOnly(True)
            self.chat_display.setFrameStyle(QtWidgets.QFrame.NoFrame)
            self.chat_display.setStyleSheet(
                """
                QTextEdit {
                    background-color: #1e1e1e;
                    border: none;
                    padding: 8px;
                    font-family: 'Segoe UI', Arial, sans-serif;
                    font-size: 13px;
                    color: #e8e8e8;
                }
                QScrollBar:vertical { background: transparent; width: 8px; }
                QScrollBar::handle:vertical {
                    background: #3d3d3d; border-radius: 4px; min-height: 24px;
                }
                QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
                    height: 0;
                }
                """
            )
            layout.addWidget(self.chat_display, 1)

            # Input row -------------------------------------------------------
            input_row = QtWidgets.QWidget(central)
            input_row.setObjectName("CelidusAIInputRow")
            input_row.setStyleSheet(
                """
                QWidget#CelidusAIInputRow {
                    background-color: #2d2d2d;
                    border: 1px solid #3d3d3d;
                    border-radius: 10px;
                }
                """
            )
            input_layout = QtWidgets.QHBoxLayout(input_row)
            input_layout.setContentsMargins(10, 6, 10, 6)
            input_layout.setSpacing(8)

            self.chat_input = QtWidgets.QLineEdit(input_row)
            self.chat_input.setPlaceholderText("What can I build for you?  💬")
            self.chat_input.returnPressed.connect(self.send_message)
            self.chat_input.setStyleSheet(
                """
                QLineEdit {
                    border: none;
                    background: transparent;
                    color: #ffffff;
                    font-size: 14px;
                    padding: 4px;
                }
                QLineEdit::placeholder { color: #8a8a8a; }
                """
            )
            input_layout.addWidget(self.chat_input, 1)

            self.send_button = QtWidgets.QPushButton("\U0001F6E0\uFE0F", input_row)
            self.send_button.setToolTip("Send message (Enter)")
            self.send_button.setFixedSize(34, 34)
            self.send_button.setCursor(QtCore.Qt.PointingHandCursor)
            self.send_button.setStyleSheet(
                """
                QPushButton {
                    background-color: #0066cc;
                    border: none;
                    border-radius: 17px;
                    color: #ffffff;
                    font-size: 16px;
                }
                QPushButton:hover { background-color: #0077ee; }
                QPushButton:disabled { background-color: #335577; }
                """
            )
            self.send_button.clicked.connect(self.send_message)
            input_layout.addWidget(self.send_button)

            layout.addWidget(input_row)
            self.setWidget(central)

        # -- public API ------------------------------------------------------

        def set_completer(self, completer):
            """Swap the LLM provider (used when another provider macro runs)."""
            self.completer = completer
            self.provider_label.setText("Powered by " + completer.provider)

        def send_message(self):
            if self._busy:
                return
            text = self.chat_input.text().strip()
            if not text:
                return

            if CLEAR_PATTERN.match(text):
                self.append_user(text)
                self.chat_input.clear()
                self.clear_document()
                return
            if completer_needs_api_key(self.completer):
                if not prompt_for_api_key(self.completer, self):
                    self.append_error(
                        "%s API key is required. Enter a key to use this provider."
                        % (getattr(self.completer, "service_name", None)
                           or self.completer.provider)
                    )
                    return
            self.append_user(text)
            self.chat_input.clear()
            self.set_busy(True)
            try:
                system = build_system_message(App.ActiveDocument)
                history = self.message_history[-self.HISTORY_LIMIT:]
                messages = history + [{"role": "user", "content": text}]
                response = self.completer.complete(system, messages)
                self.message_history.append({"role": "user", "content": text})
                self.message_history.append({"role": "assistant", "content": response})
                self.append_assistant(response)
                self.execute_code(response)
            except Exception:
                self.append_error(
                    "Something went wrong:\n" + traceback.format_exc()
                )
            finally:
                self.set_busy(False)

        def clear_document(self):
            """Delete every object in the active document (local command)."""
            doc = App.ActiveDocument
            if doc is None:
                self.append_info("No open document to clear.")
                return
            names = [o.Name for o in doc.Objects]
            removed = []
            for name in names:
                try:
                    doc.removeObject(name)
                    removed.append(name)
                except Exception:
                    pass
            try:
                doc.recompute()
            except Exception:
                pass
            if removed:
                self.append_info(
                    "Cleared %d object(s): %s." % (len(removed), ", ".join(removed))
                )
            else:
                self.append_info("The document was already empty.")

        def execute_code(self, response):
            """Extract and run the python block from the model's reply."""
            code = extract_code(response)
            if not code:
                self.append_info(
                    "No python code block found in the response - nothing to execute."
                )
                return
            self.append_info("Executing generated script...")
            try:
                execute_code(code)
                warnings = check_solid_shapes(App.ActiveDocument)
                if warnings:
                    self.append_error(
                        "Solidity check: %s. Ask CelidusAI to fix them, e.g. 'make %s "
                        "a single closed solid body'."
                        % (", ".join(warnings), warnings[0].split(" (")[0])
                    )
                else:
                    self.append_info("Done - solid model updated. \u2705")
            except Exception:
                self.append_error("The generated script failed:\n" + traceback.format_exc())

        # -- rendering helpers ----------------------------------------------

        def append_user(self, text):
            safe = html.escape(text).replace("\n", "<br>")
            self._append_html(
                '<div style="text-align:right; margin:6px 0;">'
                '<div style="display:inline-block; max-width:85%%; '
                'background:#2b4a75; color:#ffffff; border-radius:10px; '
                'padding:8px 12px; font-size:13px; word-wrap:break-word;">%s</div>'
                '<div style="color:#808080; font-size:11px; margin-top:2px;">You</div>'
                "</div>" % safe
            )

        def append_assistant(self, text):
            parts = re.split(r"(```.*?```)", text, flags=re.DOTALL)
            body = []
            for part in parts:
                if part.startswith("```"):
                    code = re.sub(r"^```[a-zA-Z0-9_-]*\s*", "", part)
                    code = code.rstrip("`").strip("\n")
                    body.append(
                        '<pre style="background:#111111; color:#d4d4d4; border:1px solid '
                        '#3d3d3d; border-radius:8px; padding:10px; font-family:Consolas,'
                        'Monaco,monospace; font-size:12px; white-space:pre-wrap; '
                        'margin:8px 0;">%s</pre>' % html.escape(code)
                    )
                else:
                    body.append(
                        html.escape(part).replace("\n", "<br>")
                    )
            inner = "".join(body)
            self._append_html(
                '<div style="text-align:left; margin:6px 0;">'
                '<div style="display:inline-block; max-width:90%%; background:#2b2b2b; '
                'color:#e8e8e8; border:1px solid #3d3d3d; border-radius:10px; '
                'padding:8px 12px; font-size:13px; word-wrap:break-word;">%s</div>'
                '<div style="color:#808080; font-size:11px; margin-top:2px;">'
                "CelidusAI Copilot \u00b7 %s</div></div>" % (inner, self.completer.provider)
            )

        def append_info(self, message):
            self._append_html(
                '<div style="color:#7ab97a; font-size:12px; margin:4px 0;">%s</div>'
                % html.escape(message)
            )

        def append_error(self, message):
            self._append_html(
                '<pre style="background:#3a1f1f; color:#ff8f8f; border:1px solid '
                '#7a3030; border-radius:8px; padding:8px 12px; margin:6px 0; '
                "font-family:Consolas,Monaco,monospace; font-size:12px; "
                'white-space:pre-wrap;">%s</pre>' % html.escape(message)
            )

        def _append_html(self, fragment):
            self.chat_display.insertHtml(fragment)
            scrollbar = self.chat_display.verticalScrollBar()
            scrollbar.setValue(scrollbar.maximum())

        def set_busy(self, busy):
            self._busy = busy
            self.send_button.setEnabled(not busy)
            self.send_button.setText("\u2026" if busy else "\U0001F6E0\uFE0F")


def show_chat_dock(completer):
    """Create (or focus) the CelidusAI dock in FreeCAD's main window."""
    if QtWidgets is None or Gui is None:
        raise RuntimeError("CelidusAI must run inside FreeCAD's Python.")
    main_window = Gui.getMainWindow()
    dock = main_window.findChild(QtWidgets.QDockWidget, "AskCelidusAIDock")
    if dock is None:
        dock = ChatDock(completer, main_window)
        main_window.addDockWidget(QtCore.Qt.RightDockWidgetArea, dock)
    else:
        dock.set_completer(completer)
    dock.show()
    dock.raise_()
    return dock
