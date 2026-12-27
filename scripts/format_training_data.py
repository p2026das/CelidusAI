# -*- coding: utf-8 -*-
"""Format the verified_combined dataset into SFT chat examples for fine-tuning.

Produces, under data/verified_combined/:
  sft_all.jsonl         - train+val, both libraries (chat format)
  sft_test.jsonl        - test split, both libraries (held-out eval)
  sft_build123d.jsonl   - build123d-only (train+val)
  sft_freecad.jsonl     - freecad-only (train+val)

Each line: {"messages":[{"role":"system",...},
                        {"role":"user","content": instruction},
                        {"role":"assistant","content": code}]}

The instruction already states which library to use, so a single mixed run
teaches multi-library generation while library-specific files allow focused
fine-tunes.
"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data", "verified_combined")
SPLITS = ("train", "validation", "test")

SYSTEM = ("You are CelidusAI, a CAD code generator. Given a natural-language "
          "request, emit correct, executable CAD Python. Follow the library "
          "named in the request (build123d or FreeCAD). Return only the code.")


def load(split):
    p = os.path.join(DATA, "%s.jsonl" % split)
    if not os.path.exists(p):
        return []
    return [json.loads(l) for l in open(p, encoding="utf-8") if l.strip()]


def rec_to_messages(rec):
    lib = rec.get("cad_library")
    code = (rec.get("build123d_code") if lib == "build123d"
            else rec.get("freecad_code")) or ""
    if not code.strip():
        return None
    instruction = rec.get("instruction") or rec.get("part") or ""
    return [
        {"role": "system", "content": SYSTEM},
        {"role": "user", "content": instruction.strip()},
        {"role": "assistant", "content": code.strip()},
    ]


def collect(splits, libs):
    out = []
    for s in splits:
        for r in load(s):
            if libs and r.get("cad_library") not in libs:
                continue
            m = rec_to_messages(r)
            if m:
                out.append(m)
    return out


def main():
    train_val = collect(("train", "validation"), None)
    test = collect(("test",), None)
    b123d = collect(("train", "validation"), {"build123d"})
    fc = collect(("train", "validation"), {"freecad"})

    files = {
        "sft_all.jsonl": train_val,
        "sft_test.jsonl": test,
        "sft_build123d.jsonl": b123d,
        "sft_freecad.jsonl": fc,
    }
    for name, rows in files.items():
        with open(os.path.join(DATA, name), "w", encoding="utf-8") as fh:
            for m in rows:
                fh.write(json.dumps(m, ensure_ascii=False) + "\n")
        print("  %-22s %d examples" % (name, len(rows)))
    print("\nWrote SFT files to %s" % DATA)


if __name__ == "__main__":
    main()
