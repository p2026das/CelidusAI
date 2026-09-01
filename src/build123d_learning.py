# -*- coding: utf-8 -*-
"""Learning from the build123d documentation (https://build123d.readthedocs.io).

build123d is a Python parametric (BREP) CAD framework. Its docs teach the
*concepts* of building 3D models from code/text: primitives, boolean cuts,
fillets/chamfers, holes (counterbore/countersink), patterns (polar/grid),
slots, revolve, loft, shell, mirror, sweep, embossed text and more.

This module curates those idioms as small knowledge records - each with the
keywords that a plain-English prompt would use, the modeling idea, the
build123d code idiom, and the equivalent CelidusAI FreeCAD tool recipe - and
seeds them into persistent memory so every future build's system prompt can
reference the concepts (like the DESIGN PRIMER from FreeCAD examples).

The records are hand-curated from the build123d "Introductory Examples"
(1-37) and the operations/key-concepts pages, distilled to what maps onto the
CelidusAI tool library.

Keywords are single lowercase words (prompt keywords are extracted the same
way by celidusai_learn.keywords_from_text); matching is stem-tolerant, so a
prompt word like "counterbored" still hits the "counterbore" record.
"""

import time

SOURCE = "build123d"

# ---------------------------------------------------------------------------
# Curated knowledge records. recipe is a list of CelidusAI FreeCAD tool names
# that achieve the same result; dims are the parameter names the model can use.
# ---------------------------------------------------------------------------

KNOWLEDGE = [
    {
        "key": "rectangular_plate",
        "keywords": ["plate", "flat", "slab", "rectangular", "block"],
        "concept": "A flat rectangular part is just a Box primitive sized "
                   "length x width x thickness, centred on the working plane.",
        "idiom": "with BuildPart(): Box(length, width, thickness)",
        "recipe": ["create_box"],
        "dims": ["length", "width", "thickness"],
    },
    {
        "key": "hole_through",
        "keywords": ["hole", "drill", "bore", "through"],
        "concept": "A hole is a cylinder cut from the part (Mode.SUBTRACT / "
                   "'-'). A Hole() cuts the full thickness automatically.",
        "idiom": "Box(...); Cylinder(radius=r, height=thickness, "
                 "mode=Mode.SUBTRACT)  # or Hole(radius=r)",
        "recipe": ["create_box", "add_hole"],
        "dims": ["hole_radius", "hole_diameter"],
    },
    {
        "key": "extruded_profile",
        "keywords": ["extrude", "prism", "profile", "cross", "section",
                     "drawn"],
        "concept": "A prismatic solid starts from a 2D sketch (closed face) "
                   "that is extruded: sketch first, then extrude the profile "
                   "by the depth.",
        "idiom": "with BuildSketch(): Circle(...)/Rectangle(...); "
                 "extrude(amount=depth)",
        "recipe": ["new_body", "sketch_rectangle", "add_pad"],
        "dims": ["length", "width", "depth"],
    },
    {
        "key": "fillet",
        "keywords": ["fillet", "round", "rounded", "smooth", "radius"],
        "concept": "Fillets round edges; pass the edges to fillet() (all edges "
                   "via .edges()). Delay fillets until the end so later "
                   "operations don't invalidate them.",
        "idiom": "fillet(part.edges(), radius=r)",
        "recipe": ["add_fillet"],
        "dims": ["fillet_radius"],
    },
    {
        "key": "chamfer",
        "keywords": ["chamfer", "bevel", "angled", "edge"],
        "concept": "A chamfer bevels an edge with a flat cut of a given "
                   "length, instead of rounding it.",
        "idiom": "chamfer(part.edges().group_by(Axis.Z)[-1], length=l)",
        "recipe": ["add_chamfer"],
        "dims": ["chamfer_size"],
    },
    {
        "key": "counterbore_hole",
        "keywords": ["counterbore", "recessed", "shoulder", "bolt"],
        "concept": "A counterbored hole has a wider cylindrical step at the "
                   "top so a bolt head or shoulder screw sits flush.",
        "idiom": "CounterBoreHole(radius=r, counter_bore_radius=2*r, "
                 "counter_bore_depth=d)",
        "recipe": ["create_box", "add_hole", "add_pocket"],
        "dims": ["hole_radius", "counter_bore_radius", "counter_bore_depth"],
    },
    {
        "key": "countersink_hole",
        "keywords": ["countersink", "countersunk", "conical", "flush",
                     "screw"],
        "concept": "A countersunk hole has a conical step at the top so a "
                   "flat-head screw sits flush with the surface.",
        "idiom": "CounterSinkHole(radius=r, counter_sink_radius=2*r)",
        "recipe": ["create_box", "add_hole", "add_chamfer"],
        "dims": ["hole_radius", "counter_sink_radius"],
    },
    {
        "key": "polar_pattern",
        "keywords": ["polar", "radial", "bolt", "circle", "ring", "flange",
                     "pattern", "evenly", "spaced"],
        "concept": "Features arranged around a circle use PolarLocations - "
                   "count items evenly spaced on a radius (with an optional "
                   "start angle and angular range).",
        "idiom": "with PolarLocations(radius=r, count=n): Hole(radius=hr)",
        "recipe": ["create_box", "add_hole", "add_hole", "add_hole"],
        "dims": ["hole_radius", "pattern_radius", "count"],
    },
    {
        "key": "grid_pattern",
        "keywords": ["grid", "array", "matrix", "lattice", "checker", "row",
                     "columns", "pattern"],
        "concept": "Features in a rectangular array use GridLocations - x/y "
                   "spacing with x/y counts.",
        "idiom": "with GridLocations(x_spacing, y_spacing, x_count, y_count): "
                 "Circle(radius=r, mode=Mode.SUBTRACT)",
        "recipe": ["create_box", "add_hole", "add_hole", "add_hole",
                   "add_hole"],
        "dims": ["hole_radius", "x_spacing", "y_spacing"],
    },
    {
        "key": "slot",
        "keywords": ["slot", "slotted", "elongated", "keyway", "oblong",
                     "runner"],
        "concept": "A slot is a rounded-end groove: SlotCenterToCenter gives a "
                   "straight slot between two centres; a SlotArc follows an "
                   "arc path.",
        "idiom": "SlotCenterToCenter(length, height)  # or SlotArc(arc, height)",
        "recipe": ["new_body", "sketch_slot", "add_pocket"],
        "dims": ["slot_length", "slot_width", "slot_radius"],
    },
    {
        "key": "revolve",
        "keywords": ["revolve", "lathe", "axisymmetric", "turned", "spun",
                     "rotational", "bowl", "vase", "shaft", "ring"],
        "concept": "Lathe-style parts are built by revolving a cross-section "
                   "(one side of the axis) around an axis - the sketch must "
                   "stay on one side of the rotation axis.",
        "idiom": "with BuildSketch(Plane.XZ): <profile>; revolve(axis=Axis.Z)",
        "recipe": ["new_body", "sketch", "add_groove"],
        "dims": ["profile", "axis", "revolution_arc"],
    },
    {
        "key": "loft",
        "keywords": ["loft", "transition", "tapered", "conical", "blend",
                     "nozzle", "duct"],
        "concept": "A loft joins dissimilar cross-sections (e.g. a circle to "
                   "a rectangle) placed on parallel planes - useful for "
                   "nozzles, ducts and tapered transitions.",
        "idiom": "faces = Sketch() + [plane1 * Circle(r), "
                 "plane2.offset(d) * Rectangle(w, h)]; part += loft(faces)",
        "recipe": ["new_body", "sketch_rectangle", "sketch_circle", "add_loft"],
        "dims": ["radius", "width", "height", "depth"],
    },
    {
        "key": "shell",
        "keywords": ["shell", "hollow", "thin", "wall", "cavity", "walls"],
        "concept": "A hollow part with thin walls is a 3D offset of the solid "
                   "(a shell): offset by the negative wall thickness, opening "
                   "the selected face(s) so the inside stays reachable.",
        "idiom": "offset(part, amount=-wall, openings=top_face)",
        "recipe": ["create_box", "add_thickness"],
        "dims": ["wall_thickness"],
    },
    {
        "key": "mirror",
        "keywords": ["mirror", "mirrored", "symmetric", "symmetry", "half",
                     "opposite", "duplicate"],
        "concept": "Symmetric geometry is drawn once and mirrored about a "
                   "plane - halving the sketch work and keeping both halves "
                   "identical.",
        "idiom": "ln += mirror(ln, about=Plane.YZ)  # 2D or 3D",
        "recipe": ["create_box", "mirror_object"],
        "dims": ["mirror_axis", "offset"],
    },
    {
        "key": "sweep",
        "keywords": ["sweep", "path", "curved", "tube", "pipe", "rail",
                     "handle", "wire", "bent"],
        "concept": "A sweep pushes a cross-section along a path (lines, arcs "
                   "or splines) - the standard way to make handles, pipes and "
                   "bent extrusions.",
        "idiom": "with BuildLine(): <path>; with BuildSketch(path.start): "
                 "Rectangle(...); sweep()",
        "recipe": ["new_body", "sketch", "add_sweep"],
        "dims": ["profile", "path", "length"],
    },
    {
        "key": "emboss_text",
        "keywords": ["emboss", "raised", "engrave", "engraved", "text",
                     "lettering", "inscription", "deboss"],
        "concept": "Text on a part: place a Text sketch on a face and extrude "
                   "it up (emboss/raised) or extrude it down with Mode.SUBTRACT "
                   "(deboss/engraved).",
        "idiom": "with BuildSketch(face): Text('Hi', font_size=s); "
                 "extrude(amount=h)  # or amount=-h, Mode.SUBTRACT",
        "recipe": ["create_box", "add_text"],
        "dims": ["font_size", "text_height"],
    },
    {
        "key": "polygon_prism",
        "keywords": ["hexagon", "hexagonal", "hex", "polygon", "nut", "bolt",
                     "pentagon", "octagon", "spacer"],
        "concept": "Regular polygons (hex bolt heads, nuts, spacers) are "
                   "RegularPolygon(radius, side_count) extruded for the "
                   "height - with an optional rotation to orient the flats.",
        "idiom": "with BuildSketch(): RegularPolygon(radius=r, side_count=6, "
                 "rotation=30); extrude(amount=h)",
        "recipe": ["new_body", "sketch_regular_polygon", "add_pad"],
        "dims": ["radius", "side_count", "height"],
    },
    {
        "key": "extrude_until",
        "keywords": ["until", "face", "blind", "meet", "surface", "grow"],
        "concept": "Instead of guessing a depth, extrude until the next "
                   "surface (Until.NEXT/LAST) so features meet an existing "
                   "face exactly.",
        "idiom": "extrude(sketch, until=Until.NEXT, target=part)",
        "recipe": ["new_body", "sketch_rectangle", "add_pad"],
        "dims": ["depth"],
    },
    {
        "key": "offset_sketch",
        "keywords": ["offset", "inset", "outset", "parallel", "border",
                     "raised", "panel"],
        "concept": "2D offset() grows or shrinks a sketch outline (inwards or "
                   "outwards) to make borders, insets and raised panels.",
        "idiom": "sk = offset(sk, amount=offs)  # Kind.INTERSECTION to keep "
                 "overlap",
        "recipe": ["new_body", "sketch_rectangle", "sketch_rectangle",
                   "add_pad", "add_pocket"],
        "dims": ["offset_amount"],
    },
    {
        "key": "spline_profile",
        "keywords": ["spline", "curve", "organic", "freeform", "flowing",
                     "bezier", "contour", "complex"],
        "concept": "Organic profiles use Spline/Bezier through a list of "
                   "points; close the loop with lines and extrude the face.",
        "idiom": "with BuildLine(): Spline(pts); Line(...); make_face(); "
                 "extrude(amount=d)",
        "recipe": ["new_body", "sketch_spline", "add_pad"],
        "dims": ["depth"],
    },
    {
        "key": "rounded_plate",
        "keywords": ["rounded", "corners", "soft", "corner"],
        "concept": "A plate with rounded corners is a Box with a fillet on "
                   "the vertical edges (or a RectangleRounded sketch profile "
                   "extruded).",
        "idiom": "Box(...); fillet(part.edges().filter_by(Axis.Z), radius=r)",
        "recipe": ["create_box", "add_fillet"],
        "dims": ["corner_radius"],
    },
]


def _overlap(a, b):
    """Number of prompt-keyword / record-keyword pairs that overlap, allowing
    stems: 'counterbored' hits 'counterbore', 'smooth' hits 'smooth'."""
    n = 0
    for wa in a:
        for wb in b:
            if wa == wb or wa.startswith(wb) or wb.startswith(wa):
                n += 1
    return n


def seed(memory):
    """Store all build123d knowledge records into memory. Idempotent - a
    record is replaced (not duplicated) on re-seed. Returns the count."""
    now = time.strftime("%Y-%m-%d %H:%M:%S")
    for k in KNOWLEDGE:
        memory.upsert_cad_knowledge(
            key=k["key"], keywords=k["keywords"], concept=k["concept"],
            idiom=k["idiom"], recipe=k["recipe"], dims=k["dims"],
            source=SOURCE, learned_at=now)
    return len(KNOWLEDGE)


def match_concepts(keywords, knowledge=None, limit=4):
    """Rank knowledge records by keyword overlap with the prompt's keywords
    (stem-tolerant). Returns the top ``limit`` records (list of dicts)."""
    kw = [k.lower() for k in (keywords or []) if k]
    if not kw:
        return []
    records = knowledge if knowledge is not None else KNOWLEDGE
    scored = []
    for k in records:
        overlap = _overlap(kw, k["keywords"])
        if overlap:
            scored.append((overlap, k))
    scored.sort(key=lambda t: -t[0])
    return [k for _, k in scored[:limit]]


def format_primer(records):
    """Compact 'CAD CONCEPTS' block for the model's system prompt."""
    if not records:
        return ""
    lines = ["CAD CONCEPTS - parametric modeling idioms learned from the "
             "build123d docs (use the matching CelidusAI tools):"]
    for k in records:
        lines.append("  %s: %s %s" % (
            k["key"], k["concept"], " -> ".join(k["recipe"])))
    return "\n".join(lines)
