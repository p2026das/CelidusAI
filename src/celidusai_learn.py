# -*- coding: utf-8 -*-
"""Self-authoring tool library: mine repeated tool-call sequences across
successful builds and synthesize reusable composite tools.

Pure stdlib so the server can mine and expand composites without FreeCAD.

The idea: when a build succeeds with the *same* sequence of tool calls on
multiple occasions (e.g. "flanged plate with bolt holes" is built twice), the
sequence is a reusable CAD idiom. We package it as a named tool with
parameterized dimensions, register it in the tool schema, and expand it back
into its primitive recipe when the model calls it - so the agent literally
teaches itself new tools from its own successes."""

import re

MIN_SEQ_LEN = 3          # shortest window worth packaging as a tool
MIN_SUPPORT = 2          # builds that must share the window before we learn it
MAX_PARAMS = 16          # cap on exposed parameters per composite tool
_STOP = {
    "a", "an", "the", "of", "with", "and", "in", "on", "to", "for", "from",
    "mm", "x", "by", "as", "at", "is", "be", "it", "this", "that", "then",
}


def is_contiguous_subseq(small, big):
    """True if ``small`` (list/tuple) appears contiguously inside ``big``."""
    n, m = len(small), len(big)
    if n > m:
        return False
    for i in range(m - n + 1):
        if tuple(big[i:i + n]) == tuple(small):
            return True
    return False


def find_recurring_windows(sequences, min_len=MIN_SEQ_LEN, min_support=MIN_SUPPORT):
    """Given ``sequences`` = [(seq_id, [tool names]), ...], return the maximal
    contiguous windows of tool names shared by >= ``min_support`` builds.

    Returns a list of (window_tuple, set(seq_ids)). Windows contained inside a
    longer recurring window are dropped so we only learn the most useful
    (longest) idiom, not every slice of it."""
    counts = {}
    for sid, names in sequences:
        seen = set()
        n = len(names)
        for i in range(n):
            for j in range(i + min_len, n + 1):
                seen.add(tuple(names[i:j]))
        for w in seen:
            counts.setdefault(w, set()).add(sid)
    candidates = [(w, ids) for w, ids in counts.items()
                  if len(ids) >= min_support]
    candidates.sort(key=lambda c: (len(c[0]), -len(c[1])), reverse=True)
    keep = []
    for w, ids in candidates:
        if any(is_contiguous_subseq(w, k) for k, _ in keep):
            continue
        keep.append((w, ids))
    return keep


def _param_name(base, used, idx):
    if base not in used:
        used[base] = True
        return base
    cand = "%s_%d" % (base, idx)
    n = 2
    while cand in used:
        cand = "%s_%d" % (base, n)
        n += 1
    used[cand] = True
    return cand


def synthesize_composite(name, window, steps, keywords=None):
    """Build a composite-tool definition from the shared ``window`` of tool
    names and the concrete ``steps`` (from the newest build that contains it).

    ``steps`` = [{"name", "arguments", "resolved"}]. Numeric arguments become
    parameters (keeping ``${param}`` names when the plan used them); string
    arguments stay literal (object-name references are deterministic per build
    because every build starts from reset_doc).

    Returns a dict: {name, description, recipe, params, schema, keywords}."""
    param_defaults = {}
    used = {}
    recipe = []
    for idx, step in enumerate(steps):
        args = {}
        for k, v in (step.get("arguments") or {}).items():
            if k == "name":
                args[k] = v
            elif isinstance(v, bool):
                args[k] = v
            elif isinstance(v, (int, float)):
                if isinstance(v, str) and v.startswith("${") and v.endswith("}"):
                    pname = v[2:-1]
                else:
                    pname = _param_name(k, used, idx)
                args[k] = "$" + pname
                param_defaults.setdefault(
                    pname, (step.get("resolved") or {}).get(k, v))
            elif isinstance(v, str) and v.startswith("${") and v.endswith("}"):
                pname = v[2:-1]
                args[k] = "$" + pname
                param_defaults.setdefault(
                    pname, (step.get("resolved") or {}).get(k, v))
            else:
                args[k] = v
        recipe.append({"name": step["name"], "arguments": args})

    # Cap params so the generated schema stays small and usable.
    if len(param_defaults) > MAX_PARAMS:
        keep = list(param_defaults)[:MAX_PARAMS]
        param_defaults = {p: param_defaults[p] for p in keep}
        for st in recipe:
            st["arguments"] = {
                k: v for k, v in st["arguments"].items()
                if not (isinstance(v, str) and v.startswith("$")
                        and v[1:] not in param_defaults)
            }

    flow = " -> ".join(w for w in window)
    desc = ("Learned composite tool (built from a successful build): "
            "%s. Dimensions are parameters with defaults - override them "
            "to change the size.") % flow
    # Single "number" type: union types like ["number", "integer"] break
    # Gemini's proto-based function-declaration parser (HTTP 400).
    params = {p: {"type": "number", "description": str(v)}
              for p, v in param_defaults.items()}
    schema = {
        "type": "function",
        "function": {
            "name": name,
            "description": desc,
            "parameters": {
                "type": "object",
                "properties": params,
                "required": [],
            },
        },
    }
    return {
        "name": name,
        "description": desc,
        "recipe": recipe,
        "params": param_defaults,
        "schema": schema,
        "keywords": [k for k in (keywords or []) if k],
    }


def expand_composite(defn, call_args):
    """Expand a composite-tool call into its primitive recipe calls with
    parameters substituted. Returns a list of {"name", "arguments"}."""
    args = call_args or {}
    out = []
    for step in defn["recipe"]:
        sa = {}
        for k, v in step["arguments"].items():
            if isinstance(v, str) and v.startswith("$"):
                pname = v[1:]
                sa[k] = args.get(pname, defn["params"].get(pname))
            else:
                sa[k] = v
        out.append({"name": step["name"], "arguments": sa})
    return out


def slugify(window):
    """Readable, unique-ish tool name from a window of tool names."""
    keep = []
    for w in window:
        base = re.sub(r"^add_|^create_|^sketch_|^new_", "", w)
        base = re.sub(r"[^a-z0-9]+", "_", base.lower()).strip("_")
        if base and base not in keep:
            keep.append(base)
    return "build_" + "_".join(keep[:4]) if keep else "build_composite"


def keywords_from_text(text, n=5):
    """Extract a few distinctive keywords from a build prompt for matching."""
    words = [w for w in re.findall(r"[a-z]+", (text or "").lower())
             if len(w) > 3 and w not in _STOP]
    seen, out = set(), []
    for w in words:
        if w not in seen:
            seen.add(w)
            out.append(w)
        if len(out) >= n:
            break
    return out