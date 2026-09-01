# -*- coding: utf-8 -*-
"""
Export CelidusAI's build sequences into fine-tuning training data.

Produces JSONL files in the OpenAI/Mistral chat-completion format with
tool calls, suitable for:
  - OpenAI fine-tuning (gpt-4o-mini)
  - Mistral fine-tune API
  - Local QLoRA training (Llama 3 / Mistral 7B via unsloth/axolotl)

Usage:
    python scripts/export_training_data.py [--output training_data.jsonl]
                                           [--format openai|chatml|alpaca]
                                           [--min-steps 2]
                                           [--max-steps 30]

The script reads from ~/.celidusai/memory.db (the live memory database).
"""

import argparse
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
from memory import Memory  # noqa: E402

# The system prompt we train the model to follow
SYSTEM_PROMPT = (
    "You are CelidusAI, a CAD copilot that converts plain-English descriptions "
    "into FreeCAD tool-call sequences. You MUST produce a complete plan that "
    "creates solid 3D geometry with real volume. Never stop at just new_body() "
    "— always follow with sketch and pad/pocket operations, or use create_box/"
    "create_cylinder/create_sphere for primitives. Respond ONLY with tool calls, "
    "no explanations needed. Dimensions in millimetres."
)

# Top tools that cover 95% of builds — we focus training on these
CORE_TOOLS = [
    "reset_doc", "new_body", "create_box", "create_cylinder", "create_sphere",
    "create_cone", "create_torus", "sketch_rectangle", "sketch_circle",
    "sketch_polygon", "sketch_polyline", "sketch_line", "sketch_arc",
    "sketch_slot", "add_pad", "add_pocket", "add_hole", "add_hole_feature",
    "add_fillet", "add_fillet_feature", "add_chamfer", "add_chamfer_feature",
    "add_revolve", "add_loft", "add_sweep", "add_linear_pattern",
    "add_polar_pattern", "fuse", "cut", "common", "move_by", "place",
    "set_color", "edit_existing", "add_pd_boolean", "extrude_sketch",
    "mirror_object",
]


def resolve_params(args_dict, params=None):
    """Replace ${param} placeholders with concrete values from params dict.
    If no params given, use reasonable defaults."""
    if not isinstance(args_dict, dict):
        return args_dict
    defaults = {
        "length": 100, "width": 50, "height": 15, "radius": 10,
        "bore_radius": 12, "shaft_radius": 8, "hole_radius": 5,
        "thickness": 5, "depth": 20, "arm_length": 80, "arm_width": 40,
    }
    if params:
        defaults.update(params)
    resolved = {}
    for k, v in args_dict.items():
        if isinstance(v, str) and v.startswith("${") and v.endswith("}"):
            param_name = v[2:-1]
            resolved[k] = defaults.get(param_name, 10)
        elif isinstance(v, str) and "${" in v:
            # partial template — try to resolve
            def _repl(m):
                return str(defaults.get(m.group(1), "10"))
            resolved[k] = re.sub(r"\$\{(\w+)\}", _repl, v)
            try:
                resolved[k] = float(resolved[k])
                if resolved[k] == int(resolved[k]):
                    resolved[k] = int(resolved[k])
            except (ValueError, TypeError):
                pass
        else:
            resolved[k] = v
    return resolved


def seq_to_openai(prompt, recipe, params=None):
    """Convert one build sequence to OpenAI fine-tuning format.
    Returns a dict with messages (system, user, assistant with tool_calls)."""
    tool_calls = []
    for i, step in enumerate(recipe):
        name = step.get("name")
        if not name or name == "reset_doc":
            continue
        # Use resolved args if available, otherwise resolve params ourselves
        args = step.get("resolved") or resolve_params(
            step.get("arguments") or {}, params)
        tool_calls.append({
            "id": "call_%d" % i,
            "type": "function",
            "function": {
                "name": name,
                "arguments": json.dumps(args),
            }
        })

    if not tool_calls:
        return None

    messages = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "user", "content": prompt},
        {"role": "assistant", "content": None, "tool_calls": tool_calls},
    ]
    return {"messages": messages}


def seq_to_chatml(prompt, recipe, params=None):
    """Convert to ChatML format (used by Mistral/Llama fine-tuning).
    The assistant response is a JSON array of tool calls."""
    tool_calls = []
    for step in recipe:
        name = step.get("name")
        if not name or name == "reset_doc":
            continue
        args = step.get("resolved") or resolve_params(
            step.get("arguments") or {}, params)
        tool_calls.append({"name": name, "arguments": args})

    if not tool_calls:
        return None

    # ChatML format: the assistant produces structured JSON
    assistant_content = json.dumps(tool_calls, separators=(",", ":"))

    return {
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": prompt},
            {"role": "assistant", "content": assistant_content},
        ]
    }


def seq_to_alpaca(prompt, recipe, params=None):
    """Convert to Alpaca/instruction format (simplest, works with any trainer).
    instruction = system + user prompt, output = tool call JSON."""
    tool_calls = []
    for step in recipe:
        name = step.get("name")
        if not name or name == "reset_doc":
            continue
        args = step.get("resolved") or resolve_params(
            step.get("arguments") or {}, params)
        tool_calls.append({"name": name, "arguments": args})

    if not tool_calls:
        return None

    return {
        "instruction": SYSTEM_PROMPT + "\n\nUser request: " + prompt,
        "input": "",
        "output": json.dumps(tool_calls, indent=2),
    }


def export(output_path, fmt="chatml", min_steps=2, max_steps=30):
    """Main export function."""
    m = Memory()
    seqs = m.all_build_seqs()
    learned = m.list_learned_tools()

    print("Memory database: %d build sequences, %d learned tools" % (
        len(seqs), len(learned)))

    converter = {
        "openai": seq_to_openai,
        "chatml": seq_to_chatml,
        "alpaca": seq_to_alpaca,
    }[fmt]

    exported = 0
    skipped = 0
    seen_prompts = set()  # deduplicate near-identical prompts

    with open(output_path, "w", encoding="utf-8") as f:
        # Export build sequences
        for seq in seqs:
            prompt = (seq.get("prompt") or "").strip()
            recipe = seq.get("recipe") or []

            # Skip empty prompts
            if not prompt:
                skipped += 1
                continue

            # Clean up internal prompts into natural language
            if prompt.startswith("FreeCAD library:"):
                # Extract object name from path
                # e.g. "FreeCAD library: Architectural Parts/Beams/Profile HEA.FCStd"
                # becomes "Create a Profile HEA beam"
                path = prompt.replace("FreeCAD library:", "").strip()
                parts = path.replace("\\", "/").split("/")
                filename = parts[-1].replace(".FCStd", "").replace("_", " ")
                category = parts[1] if len(parts) > 2 else ""
                prompt = "Create a %s" % filename
                if category and category.lower() not in filename.lower():
                    prompt += " (%s)" % category.replace("_", " ")
            elif prompt.startswith("FreeCAD example:"):
                path = prompt.replace("FreeCAD example:", "").strip()
                parts = path.replace("\\", "/").split("/")
                filename = parts[-1].replace(".FCStd", "").replace("_", " ")
                prompt = "Create a %s" % filename
            elif prompt.startswith("Rebuilding"):
                skipped += 1
                continue

            # Filter by step count
            real_steps = [s for s in recipe if s.get("name") not in
                          ("reset_doc", "sketch")]
            if len(real_steps) < min_steps or len(real_steps) > max_steps:
                skipped += 1
                continue

            # Skip if all steps are just new_body (empty geometry)
            geom_tools = {"create_box", "create_cylinder", "create_sphere",
                          "create_cone", "create_torus", "add_pad",
                          "add_pocket", "add_revolve", "add_loft",
                          "add_sweep", "extrude_sketch", "fuse", "cut"}
            if not any(s.get("name") in geom_tools for s in real_steps):
                skipped += 1
                continue

            # Deduplicate (same prompt + same step count = likely duplicate)
            key = (prompt.lower()[:60], len(real_steps))
            if key in seen_prompts:
                skipped += 1
                continue
            seen_prompts.add(key)

            # Extract params from the sequence if available
            params = None
            for step in recipe:
                args = step.get("arguments") or {}
                if any(isinstance(v, str) and "${" in v
                       for v in args.values()):
                    params = seq.get("seq", {}).get("params") if isinstance(
                        seq.get("seq"), dict) else None
                    break

            entry = converter(prompt, recipe, params)
            if entry:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                exported += 1

        # Also export learned composite tools as training examples
        for tool in learned:
            recipe = tool.get("recipe") or []
            desc = tool.get("description") or tool.get("name", "")
            keywords = tool.get("keywords") or []
            if not recipe or len(recipe) < 2:
                continue

            # Synthesize a prompt from the tool's purpose
            prompt = "Create a %s" % (
                " ".join(keywords[:3]) if keywords else
                desc.replace("Learned composite tool", "").strip()
                or tool["name"].replace("_", " "))

            entry = converter(prompt, recipe)
            if entry:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
                exported += 1

        # Generate augmented examples with prompt variations
        augmented = _augment_examples(seqs, converter, seen_prompts)
        for entry in augmented:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")
            exported += 1

    print("Exported: %d training examples" % exported)
    print("Skipped: %d (empty/duplicate/too short/too long)" % skipped)
    print("Output: %s" % os.path.abspath(output_path))
    print("Format: %s" % fmt)

    # Print stats
    if exported > 0:
        print("\nReady for fine-tuning!")
        if fmt == "openai":
            print("  openai api fine_tuning.jobs.create "
                  "-t %s -m gpt-4o-mini-2024-07-18" % output_path)
        elif fmt == "chatml":
            print("  Use with unsloth/axolotl for QLoRA training")
            print("  Or: mistral-finetune --model mistral-7b --data %s"
                  % output_path)
        elif fmt == "alpaca":
            print("  Use with any instruction-tuning framework")


def _augment_examples(seqs, converter, seen_prompts):
    """Generate prompt paraphrases for existing builds to increase data."""
    import random
    random.seed(42)

    # Paraphrase templates
    prefixes = [
        "Create a ", "Build a ", "Design a ", "Make a ", "Model a ",
        "Generate a ", "I need a ", "Can you create a ", "Please build a ",
        "Construct a ",
    ]
    suffixes = [
        "", " in FreeCAD", " as a solid", " with proper dimensions",
        " with rounded edges", " that is parametric",
    ]

    augmented = []
    valid = []
    for seq in seqs:
        prompt = (seq.get("prompt") or "").strip()
        recipe = seq.get("recipe") or []
        if not prompt or prompt.startswith("Rebuilding"):
            continue
        real_steps = [s for s in recipe if s.get("name") not in
                      ("reset_doc", "sketch")]
        geom_tools = {"create_box", "create_cylinder", "create_sphere",
                      "create_cone", "create_torus", "add_pad",
                      "add_pocket", "add_revolve", "add_loft",
                      "add_sweep", "extrude_sketch", "fuse", "cut"}
        if len(real_steps) >= 2 and any(
                s.get("name") in geom_tools for s in real_steps):
            # Extract the core noun from the prompt
            clean = prompt
            for prefix in ("FreeCAD library:", "FreeCAD example:",
                           "Create a", "Build a", "create a", "build a"):
                clean = clean.replace(prefix, "")
            clean = clean.strip().split("/")[-1].replace(".FCStd", "")
            clean = clean.replace("_", " ").strip()
            if clean and len(clean) > 3:
                valid.append((clean, recipe))

    # Generate variations
    random.shuffle(valid)
    for noun, recipe in valid[:200]:  # cap at 200 augmentations
        prefix = random.choice(prefixes)
        suffix = random.choice(suffixes)
        new_prompt = prefix + noun + suffix
        key = (new_prompt.lower()[:60], len(recipe))
        if key in seen_prompts:
            continue
        seen_prompts.add(key)
        entry = converter(new_prompt, recipe)
        if entry:
            augmented.append(entry)

    return augmented


def main():
    parser = argparse.ArgumentParser(
        description="Export CelidusAI build sequences as fine-tuning data")
    parser.add_argument("--output", "-o", default="training_data.jsonl",
                        help="Output JSONL file path")
    parser.add_argument("--format", "-f", default="chatml",
                        choices=["openai", "chatml", "alpaca"],
                        help="Output format (default: chatml)")
    parser.add_argument("--min-steps", type=int, default=2,
                        help="Minimum tool-call steps (default: 2)")
    parser.add_argument("--max-steps", type=int, default=30,
                        help="Maximum tool-call steps (default: 30)")
    args = parser.parse_args()
    export(args.output, args.format, args.min_steps, args.max_steps)


if __name__ == "__main__":
    main()
