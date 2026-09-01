# -*- coding: utf-8 -*-
"""
Export CAD IR training data for the Celidus pipeline architecture.

The Celidus LLM outputs structured CAD IR (not tool calls, not Python).
The IR then flows through:
    IR Validator → Deterministic Compiler → FreeCAD → Geometry Validator

This script assembles the FINAL VERIFIED dataset into a single training
JSONL where each example is:
    INPUT:  user instruction (plain English)
    OUTPUT: CAD IR JSON (part + parameters + operations)

Dropped (never trained on):
    - records whose operations the FreeCAD compiler cannot execute
    - synthetic filler instructions ("x then x then x ...")
    - examples longer than the training context (never truncated)

Source (ONLY):
    - data/final_verified/{train,validation,test}.jsonl
      Every record was re-executed fresh in headless FreeCAD 1.1.1 and
      passed ALL gates: execution, shape validity, geometry validation
      (requirements vs measured + reproducibility) and engineering
      constraints. 100% executed, 100% validated, 0 errors.
      Built by scripts/final_verify.py + scripts/final_assemble.py.

Usage:
    python scripts/export_ir_training.py
    # Output: celidusai_ir_training.jsonl (upload to Kaggle)
"""

import json
import os
import re
import sys

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

SYSTEM_PROMPT = (
    "You are CelidusAI, a CAD model generator. Given a plain-English "
    "description of a mechanical part, output a valid CAD IR (Intermediate "
    "Representation) as JSON. The IR must contain exactly: part (name), "
    "parameters (dimensions in mm), and operations (ordered feature list). "
    "Each operation has type, name, and parameters. Supported operation "
    "types: create_box, create_cylinder, create_sphere, create_cone, "
    "create_torus, sketch, sketch_rectangle, sketch_circle, sketch_line, "
    "sketch_arc, sketch_polyline, sketch_slot, new_body, create_part, link, "
    "fuse, fuse_many, cut, common, common_many, add_pad, add_pocket, "
    "add_revolve, add_loft, add_sweep, add_hole, add_fillet, add_chamfer, "
    "add_linear_pattern, add_polar_pattern, mirror_object. "
    "Output ONLY the JSON, no explanations."
)

# Operation vocabulary the deterministic FreeCAD compiler can execute.
# Records using any other op type are dropped: training the model on
# operations it cannot compile teaches outputs that fail IR validation.
SUPPORTED_OPS = {
    "create_box", "create_cylinder", "create_sphere", "create_cone",
    "create_torus", "sketch", "sketch_rectangle", "sketch_circle",
    "sketch_line", "sketch_arc", "sketch_polyline", "sketch_slot",
    "new_body", "create_part", "link", "set_color", "set_material",
    "edit_existing", "move_by", "rename_object", "reset_doc",
    "fuse", "fuse_many", "cut", "common", "common_many",
    "add_pad", "add_pocket", "add_revolve", "add_loft", "add_sweep",
    "add_hole", "add_fillet", "add_chamfer",
    "add_linear_pattern", "add_polar_pattern", "mirror_object",
}

# ~3.4 chars per token for JSON; matches the 4096-token training context
# (8192 OOMs a 16 GB T4 during backward). Keep margin for tokenizer overhead.
MAX_EXAMPLE_CHARS = 4096 * 3

# Synthetic filler like "sketch then sketch then sketch then sketch ..."
_REPEAT_RE = re.compile(r"\b(\w+(?: \w+){0,3})\b(?:\s+\1\b){3,}", re.I)


def synthesize_instruction(record):
    """Generate a plausible instruction from a record that lacks one."""
    part = record.get("part", "part")
    params = record.get("parameters", {})
    ops = record.get("operations", [])

    # Build description from dimensions
    dims = []
    for k, v in params.items():
        if isinstance(v, (int, float)) and v > 0:
            name = k.replace("_", " ")
            dims.append("%.1f mm %s" % (v, name))

    # Build from operations
    op_types = [o.get("type", "") for o in ops]
    features = []
    if "create_box" in op_types:
        features.append("box/plate")
    if "create_cylinder" in op_types:
        features.append("cylinder")
    if "create_sphere" in op_types:
        features.append("sphere")
    if "add_hole" in op_types:
        count = op_types.count("add_hole")
        features.append("%d hole%s" % (count, "s" if count > 1 else ""))
    if "add_fillet" in op_types:
        features.append("filleted edges")
    if "add_chamfer" in op_types:
        features.append("chamfered edges")
    if "add_pad" in op_types:
        features.append("extruded sketch")
    if "add_pocket" in op_types:
        features.append("pocket")
    if "add_linear_pattern" in op_types:
        features.append("linear pattern")
    if "add_polar_pattern" in op_types:
        features.append("polar pattern")

    name_clean = part.replace("_", " ").replace("-", " ").title()
    desc = "Create a %s" % name_clean

    if dims:
        desc += " (%s)" % ", ".join(dims[:4])
    if features:
        desc += " with %s" % ", ".join(features[:3])

    return desc


def record_to_ir_output(record):
    """Extract the minimal IR that the model should output.

    Only part + parameters + operations: this is exactly what the system
    prompt asks for and what the IR validator / compiler consume.
    ``expected_geometry`` (validation metadata) and ``sketches`` (raw
    FreeCAD reparse payload) are deliberately excluded - they bloated
    targets up to 100k tokens and contradicted the prompt."""
    return {
        "part": record.get("part", "part"),
        "parameters": record.get("parameters", {}),
        "operations": record.get("operations", []),
    }


def load_source(path, require_instruction=False):
    """Load records from a JSONL file. Source is the final verified dataset
    (every record executed + validated in FreeCAD), so no op-type or length
    filtering is applied here."""
    if not os.path.exists(path):
        return []
    records = []
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            if not rec.get("operations"):
                continue
            if require_instruction and not rec.get("instruction"):
                continue
            records.append(rec)
    return records


def export():
    """Main export."""
    all_records = []

    for split in ("train", "validation", "test"):
        path = "data/final_verified/%s.jsonl" % split
        recs = load_source(path)
        print("  %s: %d records" % (path, len(recs)))
        all_records.extend(recs)

    print("\nTotal raw records: %d" % len(all_records))

    # Deduplicate by (part_name, num_ops)
    seen = set()
    unique = []
    for rec in all_records:
        key = (rec.get("part", ""), len(rec.get("operations", [])),
               json.dumps(sorted((rec.get("parameters") or {}).items())))
        if key in seen:
            continue
        seen.add(key)
        unique.append(rec)

    print("After dedup: %d records" % len(unique))

    # Convert to training format
    output_path = "celidusai_ir_training.jsonl"
    exported = 0
    dropped_ops = 0
    dropped_instruction = 0
    dropped_long = 0
    with open(output_path, "w", encoding="utf-8") as f:
        for rec in unique:
            # Drop records the deterministic compiler cannot execute
            types = {op.get("type") for op in rec.get("operations", [])}
            if types - SUPPORTED_OPS:
                dropped_ops += 1
                continue

            # Get or synthesize instruction
            instruction = (rec.get("instruction") or "").strip()
            if not instruction:
                instruction = synthesize_instruction(rec)

            # Drop synthetic filler instructions ("x then x then x ...")
            if _REPEAT_RE.search(instruction):
                dropped_instruction += 1
                continue

            # Build IR output
            ir_output = record_to_ir_output(rec)
            target = json.dumps(ir_output, separators=(",", ":"))

            # Drop examples that cannot fit the training context intact
            total_chars = len(SYSTEM_PROMPT) + len(instruction) + len(target)
            if total_chars > MAX_EXAMPLE_CHARS:
                dropped_long += 1
                continue

            # Training example: system + user instruction → assistant IR JSON
            example = {
                "messages": [
                    {"role": "system", "content": SYSTEM_PROMPT},
                    {"role": "user", "content": instruction},
                    {"role": "assistant", "content": target},
                ]
            }
            f.write(json.dumps(example, ensure_ascii=False) + "\n")
            exported += 1

    print("\nExported: %d training examples" % exported)
    print("Dropped: %d unsupported-op, %d filler-instruction, %d over-length"
          % (dropped_ops, dropped_instruction, dropped_long))
    print("Output: %s" % os.path.abspath(output_path))
    print("Size: %.2f MB" % (os.path.getsize(output_path) / 1024 / 1024))
    print()
    print("This is what the Celidus LLM learns to output:")
    print("  INPUT:  'Create a 100x50x15 plate with 4 holes'")
    print("  OUTPUT: {part, parameters, operations}")
    print()
    print("The output goes through:")
    print("  IR Validator → Deterministic Compiler → FreeCAD → Geometry Validator")
    print("  (no raw Python ever touches FreeCAD)")


if __name__ == "__main__":
    export()
