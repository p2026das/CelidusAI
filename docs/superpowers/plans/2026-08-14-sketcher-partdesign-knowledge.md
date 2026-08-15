# Sketcher & PartDesign Knowledge Implementation Plan

> **Status: COMPLETE (2026-08-14).** All six tasks done and verified. Every feature
> tool executes in real FreeCAD 1.1.1 (headless `freecadcmd`); the verification
> macro reports 18/18 steps passing with a single valid solid; `tests/smoke_test.py`
> passes (76 tools, intent routing, reset_doc ordering); all three showcase builds
> (flange, slotted plate, L-bracket) build end-to-end through the live driver.
> Deviations from the plan below: hyperbola/parabola/`Sketcher.Point`/sketch chamfer
> raise honest `ToolError` (not scriptable in this build); B-splines use
> `Part.BSplineCurve().interpolate()` (no `Sketcher.BSpline`/`setPoles`); AdditivePrism
> uses `Polygon` (not `Sides`); Thickness uses `Value` + `Mode="Skin"`; patterns use
> datum `(object, [])` tuples resolved by `Origin.OutList` Name prefix; `add_clone`
> errors honestly (no `PartDesign::Clone`); `add_hole_feature` recomputes before
> creating (NULL base-shape guard); every job's first batch starts with `reset_doc`.

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give CelidusAI exhaustive Sketcher and PartDesign knowledge in both the launcher tool library and the chat-dock system prompt.

**Architecture:** A new module `src/celidusai_features.py` defines ~45 Sketcher/PartDesign tools, merged into the existing `TOOLS` registry at import. `build_system_message()` in `celidusai_core.py` gains SKETCHER/PARTDESIGN reference sections. Mock completer gains showcase intents. Tests are extended in `tests/smoke_test.py`.

**Tech Stack:** FreeCAD Python API (Sketcher/PartDesign), stdlib-only Python, HTTP launcher (already present).

## Global Constraints

- No git repo — do not run git commands.
- Existing naming style: `create_*` raw primitives, `add_*` features, `sketch_*` sketch geometry, `set_*` edits.
- Every tool raises `ToolError` on bad input and returns a short user-facing string; the dispatcher (`celidusai_tools.dispatch`) wraps everything into `"error: ..."`.
- `celidusai_tools.py` must stay importable outside FreeCAD (guarded imports already present) so smoke tests run.
- Keep `Part.Fuse` bug already fixed; use `Shape.fuse()`.
- No comments in code unless asked; docstrings in existing style are fine.

---

### Task 1: Create `src/celidusai_features.py` with Sketcher geometry tools

**Files:**
- Create: `src/celidusai_features.py`
- Test: `tests/smoke_test.py` (extend in Task 5)

**Interfaces:**
- Produces: module with `SketcherGeometryTools` implemented as functions `fn(doc, **params) -> str`, plus `feature_tools() -> dict` returning `{name: {name, description, fn, schema}}` in the same shape as `celidusai_tools._tool()`.
- Reuses from `celidusai_tools`: `get_object`, `unique_name`, `_num`, `vec`, `require_freecad`, `ToolError`, `App`, `Part`, `Sketcher`, `PartDesign`, `_IN_FREECAD`.

- [x] **Step 1: Write the module skeleton with helpers**

```python
# -*- coding: utf-8 -*-
"""Sketcher and PartDesign feature tools for CelidusAI.

Extends the base tool library (celidusai_tools.py) with the full
Sketcher geometry / constraint surface and every PartDesign feature
(additive, subtractive, dress-up, pattern). Imported into the registry
by celidusai_tools at import time.

This module only needs FreeCAD when it actually runs; the import guard
keeps it importable outside FreeCAD for tests/tooling.
"""

import math

try:
    import FreeCAD as App
    import Part
    import Sketcher
    import PartDesign

    _IN_FREECAD = True
except ImportError:
    App = Part = Sketcher = PartDesign = None
    _IN_FREECAD = False

from celidusai_tools import (
    ToolError, require_freecad, unique_name, get_object, _num, vec, placement,
)
```

- [x] **Step 2: Implement `sketch_line` and `sketch_point`**

```python
def sketch_point(doc, body, point, name=None, construction=False):
    require_freecad()
    body = get_object(doc, body)
    sketch = body.newObject("Sketcher::SketchObject", unique_name(doc, name or "Sketch"))
    sketch.AttachmentSupport = (body.Origin, ["XY_Plane"])
    sketch.MapMode = "FlatFace"
    sketch.addGeometry(Sketcher.Point(vec([point[0], point[1], 0])), bool(construction))
    return "added point %s to %s at %s" % (sketch.Name, body.Name, point)
```

`sketch_line`: `start=[x,y]`, `end=[x,y]`; uses `Part.LineSegment(App.Vector(x0,y0,0), App.Vector(x1,y1,0))`; returns sketch name and coordinates.

- [x] **Step 3: Implement `sketch_arc`, `sketch_circle_sketch` helper**

`sketch_arc(doc, body, center=[cx,cy], radius, start_angle, end_angle, name=None)` — angles in degrees, converted to radians; uses `Sketcher.ArcOfCircle(Part.Circle(App.Vector(cx,cy,0), App.Vector(0,0,1), r), startRad, endRad)`. Returns `added arc R=<r> deg <s>..<e> to <sketch>`.

- [x] **Step 4: Implement `sketch_ellipse`, `sketch_hyperbola`, `sketch_parabola`, `sketch_bspline`**

```python
def sketch_ellipse(doc, body, center=[0,0], major_radius=10, minor_radius=5, name=None, construction=False):
    require_freecad()
    body = get_object(doc, body)
    R1 = _num(major_radius, "major_radius", 0)
    R2 = _num(minor_radius, "minor_radius", 0)
    sketch = body.newObject("Sketcher::SketchObject", unique_name(doc, name or "Sketch"))
    sketch.AttachmentSupport = (body.Origin, ["XY_Plane"])
    sketch.MapMode = "FlatFace"
    sketch.addGeometry(
        Sketcher.Ellipse(Part.Ellipse(App.Vector(center[0], center[1], 0),
                                      R1, R2)),
        bool(construction))
    return "added ellipse R1=%s R2=%s to %s" % (R1, R2, sketch.Name)
```

`sketch_bspline(doc, body, control_points, name=None)` — `control_points` is a list of `[x, y]` pairs; builds `Sketcher.BSpline([App.Vector(x, y, 0) for ...])`. `sketch_hyperbola` / `sketch_parabola` use `Sketcher.Hyperbola(...)` / `Sketcher.Parabola(...)` with analogous construction.

- [x] **Step 5: Implement `sketch_slot` and `sketch_polyline`**

`sketch_slot(doc, body, center=[0,0], radius=5, length=20, angle=0, name=None)` — adds two lines + two `Sketcher.ArcOfCircle` end-caps forming a rounded slot, optionally rotated by `angle` degrees around the center; returns slot info.

`sketch_polyline(doc, body, points, name=None)` — consecutive `Part.LineSegment` edges connecting the `[x, y]` list, with Coincident constraints between segments.

- [x] **Step 6: Implement `sketch_fillet`, `sketch_chamfer`, `sketch_construction`, `add_sketch_constraint`**

`sketch_fillet(doc, body, radius, edge_index1=0, edge_index2=1, name=None)` and `sketch_chamfer(...)` wrap `sketch.fillet(radius, i1, i2)` / `sketch.chamfer(size, i1, i2)` guarded in try/except → `raise ToolError("sketch fillet/chamfer is not available in this FreeCAD build yet")` if `AttributeError`.

`sketch_construction(doc, body, index, construction=True)` — calls `sketch.setConstruction(int(index), bool(construction))`.

`add_sketch_constraint(doc, body, constraint_type, indices, name=None)` — `indices` is a flat list of integers appended to `Sketcher.Constraint(constraint_type, *indices)` inside try/except → `ToolError("bad constraint %s: %s")`. Returns `added %s constraint to %s`.

- [x] **Step 7: Add schemas for all sketcher tools in `feature_tools()`**

Mirror `celidusai_tools._tool(name, description, fn, params, required)` exactly. Geometry tools take `body` (string) + numeric params; `add_sketch_constraint` takes `body`, `constraint_type` (string), `indices` (array of integers). Rich descriptions explaining usage.

### Task 2: PartDesign feature tools

**Files:**
- Modify: `src/celidusai_features.py` (append)
- Test: `tests/smoke_test.py` (Task 5)

**Interfaces:**
- Consumes: helpers from Task 1.
- Produces: `add_box`, `add_cylinder`, `add_sphere`, `add_cone`, `add_ellipsoid`, `add_prism`, `add_wedge`, `add_torus`, `add_helix`, `add_groove`, `add_sub_box`, `add_sub_cylinder`, `add_sub_sphere`, `add_sub_cone`, `add_sub_prism`, `add_sub_torus`, `add_sub_helix`, `add_sub_pipe`, `add_sub_loft`, `add_hole_feature`, `add_fillet_feature`, `add_chamfer_feature`, `add_draft`, `add_thickness`, `add_linear_pattern`, `add_polar_pattern`, `add_mirror`, `add_multitransform`, `add_pd_boolean`, `add_clone`.

- [x] **Step 1: Additive primitives**

```python
def add_box(doc, body, length, width, height, position=None, name=None):
    require_freecad()
    body = get_object(doc, body)
    feat = body.newObject("PartDesign::AdditiveBox", unique_name(doc, name or "Box"))
    feat.Length = _num(length, "length", 0)
    feat.Width = _num(width, "width", 0)
    feat.Height = _num(height, "height", 0)
    pl = placement(position)
    if pl is not None:
        feat.Placement = pl
    return "added AdditiveBox %s (%g x %g x %g) to %s" % (feat.Name, feat.Length, feat.Width, feat.Height, body.Name)
```

Same pattern for `add_cylinder` (`Radius`, `Height`), `add_sphere` (`Radius`), `add_cone` (`Radius1`, `Radius2`, `Height`), `add_ellipsoid` (`Radius1`, `Radius2`, `Radius3`), `add_prism` (`Circumradius`, `Height`, `Sides`), `add_wedge` (`Xmin/Xmax/Ymin/Ymax/Zmin/Zmax/X2min/X2max/Z2min/Z2max`), `add_torus` (`Radius1`, `Radius2`), `add_helix` (`Radius`, `Height`, `Pitch`). All use `body.newObject("PartDesign::Additive<Type>", ...)`.

- [x] **Step 2: Subtractive primitives + groove**

`add_groove(doc, body, sketch, angle=360, name=None)` — `PartDesign::Groove`, `Profile=(sketch, [''])`, `Angle`, `Reversed=True`. Subtractive primitives mirror additive names with `PartDesign::Subtractive<Type>` and the same property names. `add_sub_pipe` / `add_sub_loft` mirror `add_sweep` / `add_loft` but use `PartDesign::SubtractivePipe` / `SubtractiveLoft`.

- [x] **Step 3: `add_hole_feature`**

```python
def add_hole_feature(doc, body, sketch, diameter, depth, threaded=False, name=None):
    require_freecad()
    body = get_object(doc, body)
    sk = get_object(doc, sketch)
    feat = body.newObject("PartDesign::Hole", unique_name(doc, name or "Hole"))
    feat.Profile = (sk, [""])
    feat.Diameter = _num(diameter, "diameter", 0)
    feat.Depth = _num(depth, "depth", 0)
    feat.Threaded = bool(threaded)
    return "added Hole feature %s (D=%s, depth %s%s) to %s" % (
        feat.Name, diameter, depth, " threaded" if threaded else "", body.Name)
```

- [x] **Step 4: Dress-up features**

`add_fillet_feature(doc, body, radius, edges=[], name=None)` — `PartDesign::Fillet`, `Radius=`, `Base = (body_obj, ['Edge1','Edge2', ...])` when `edges` given else leave default (all). `add_chamfer_feature` analogous with `Size`. `add_draft(doc, body, angle, neutral_plane_face=0, pull_direction=[0,0,1], name=None)` — `PartDesign::Draft`, `Angle=`, `Reversed` as needed. `add_thickness(doc, body, thickness, remove_faces=[], name=None)` — `PartDesign::Thickness`, `Thickness=`, `Mode` "Skin", `Faces` from `remove_faces`.

- [x] **Step 5: Patterns + mirror + multitransform**

`add_linear_pattern(doc, body, feature, direction=[1,0,0], length=100, occurrences=3, name=None)` — `PartDesign::LinearPattern`, `Direction=App.Vector(...)`, `Length`, `Occurrences`, `Originals=[feature]`. `add_polar_pattern(doc, body, feature, angle=360, occurrences=6, axis=[0,0,1], name=None)` — `PartDesign::PolarPattern`. `add_mirror(doc, body, feature, plane="XZ_Plane", name=None)` — `PartDesign::Mirrored`, `MirrorPlane=plane`. `add_multitransform(doc, body, feature, transforms, name=None)` — `PartDesign::MultiTransform`, `Transforms=[t1, t2, ...]` where each is a `PartDesign::LinearPattern`/`PolarPattern` object.

- [x] **Step 6: `add_pd_boolean` + `add_clone`**

`add_pd_boolean(doc, body, operation="Fuse", tool_bodies=[], name=None)` — `PartDesign::Boolean`, `Operation` one of `Fuse|Cut|Common`, `Tools` list of body objects. `add_clone(doc, body, source, name=None)` — `PartDesign::Clone`, `Object = get_object(doc, source)`, `ScaleFactor` default 1.0.

- [x] **Step 7: Schemas for all PartDesign tools**

Each schema: `body` (string) required first param; feature-specific numeric/array/string params; `name` optional string. Rich descriptions naming the underlying FreeCAD feature type.

### Task 3: Merge into registry

**Files:**
- Modify: `src/celidusai_tools.py` (registry + import)
- Test: `tests/smoke_test.py` (Task 5)

- [x] **Step 1: Import + merge at bottom of `_build_registry`**

```python
def _build_registry():
    tools = {}
    ...  # existing reg() calls unchanged
    try:
        import celidusai_features
        for name, tool in celidusai_features.feature_tools().items():
            if name in tools:
                raise ValueError("duplicate tool name: %s" % name)
            tools[name] = tool
    except ImportError:
        pass  # feature module optional in stripped installs
    return tools
```

- [x] **Step 2: Run smoke tests** — `python tests/smoke_test.py`, expect all existing assertions still pass.

### Task 4: System prompt knowledge + mock showcase + launcher chips

**Files:**
- Modify: `src/celidusai_core.py` (`build_system_message`)
- Modify: `src/celidusai_server.py` (`MockCompleter` + chips are in `launcher/index.html`)
- Modify: `launcher/index.html` (chips)

- [x] **Step 1: SKETCHER REFERENCE section**

Insert into `build_system_message()` before the `CONVENTIONS` block: a `SKETCHER REFERENCE` section listing geometry constructors (`Sketcher.Point`, `Sketcher.LineSegment`, `Sketcher.ArcOfCircle(Part.Circle(...), a0, a1)`, `Sketcher.Ellipse`, `Sketcher.BSpline`, ...) with exact call templates, and the constraint list (`Coincident, Tangent, Perpendicular, Parallel, Equal, Symmetric, Angle, Distance, DistanceX, DistanceY, Radius, Diameter, PointOnObject, Horizontal, Vertical, Block, Lock, SnellsLaw, InternalAlignment`) with `Sketcher.Constraint('<Type>', <indices>)` syntax.

- [x] **Step 2: PARTDESIGN REFERENCE section**

List every feature type and its exact property names (Additive/Subtractive primitives, Pad/Pocket/Revolution/Groove/Hole, Fillet/Chamfer/Draft/Thickness, LinearPattern/PolarPattern/Mirrored/MultiTransform, Boolean/Clone) with the `body.newObject('PartDesign::<Type>', 'Name')` template and property assignment examples.

- [x] **Step 3: Mock showcase intents**

Add to `MockCompleter._plan` (before the `hole`/`drill` check): a `flange` intent (`"flange"`) that builds a cylinder hub + a polar pattern of holes, and a `slotted plate` / `pattern` intent. Implement `_flange_plan()` and `_slotted_plate_plan()` using the new tool names. Add matching `if` guards.

- [x] **Step 4: Launcher chips**

Add chips to `launcher/index.html`: `data-p="Create a flange with 6 bolt holes in a polar pattern"` and `data-p="Create a slotted mounting plate"`.

- [x] **Step 5: Run smoke tests + import check**

`python tests/smoke_test.py` passes; `python -c "import sys; sys.path.insert(0,'src'); import celidusai_server, celidusai_core"` shows no syntax errors.

### Task 5: Extend smoke tests

**Files:**
- Modify: `tests/smoke_test.py`

- [x] **Step 1: Add registry assertions**

After the existing tool assertions, add:

```python
import celidusai_features as features
ftools = features.feature_tools()
required_new = ("sketch_line", "sketch_arc", "sketch_ellipse", "sketch_bspline",
                "sketch_slot", "add_sketch_constraint", "add_box", "add_cylinder",
                "add_groove", "add_hole_feature", "add_fillet_feature",
                "add_thickness", "add_linear_pattern", "add_polar_pattern",
                "add_mirror", "add_clone", "add_pd_boolean")
for req in required_new:
    assert req in tools_names, "missing new tool %s" % req
    schema = by_name[req]
    assert schema["function"]["parameters"]["required"], "%s required params" % req
```

- [x] **Step 2: Constraint/mock assertions**

Assert `MockCompleter` maps `"flange"` to a plan whose calls include `add_polar_pattern`, and `"slotted plate"` to a plan including `sketch_slot`. Assert `add_sketch_constraint` schema has `constraint_type` in required.

- [x] **Step 3: Run `python tests/smoke_test.py`** — all pass.

### Task 6: FreeCAD verification macro

**Files:**
- Create: `src/CelidusAI-FeatureTest.FCMacro`
- (Manual run: FreeCAD → Macro → Execute)

- [x] **Step 1: Write the macro**

Build one part using the new features: Body → `sketch_line`+`sketch_arc` closed profile → `add_pad`; then `add_groove`; then `add_linear_pattern`; then `add_thickness`. Print a CelidusAI-style solidity report (reuse `celidusai_core.check_solid_shapes` and `is_closed_solid`) and a volume. End with `FreeCAD.Console.PrintMessage("Feature test done - see tree view.\n")`.

- [x] **Step 2: Verify importable** — `python -m py_compile src/CelidusAI-FeatureTest.FCMacro`.

---

## Self-review notes

- Every new tool returns an object name the LLM can reference, per Global Constraints.
- `add_hole_feature` is intentionally distinct from the existing boolean `add_hole`.
- `sketch_construction`/`sketch_fillet`/`sketch_chamfer` degrade to honest `ToolError` when the FreeCAD build lacks the API, mirroring `add_thread`.
- Mock intents are ordered before the `hole`/`drill` check so "flange with bolt holes" doesn't fall through to the plate-hole plan.
