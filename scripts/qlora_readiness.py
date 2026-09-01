# -*- coding: utf-8 -*-
"""QLoRA readiness package for the expanded_v2 dataset (Phase M).

Computes the sequence-length budget, code coverage, class distribution and
resource estimates that a QLoRA run needs before training. Uses ~4 chars per
token as the empirical budget. No training, no GPU, no data modified.

Writes reports/qlora_readiness.{json,md}.
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

DATA = os.path.join(ROOT, "data", "expanded_v2")
REPORTS = os.path.join(ROOT, "reports")
SPLITS = ("train", "validation", "test")

CHARS_PER_TOKEN = 4.0


def tok(s):
    return int(len(s) / CHARS_PER_TOKEN)


def load(split):
    return [json.loads(l) for l in
            open(os.path.join(DATA, "%s.jsonl" % split), encoding="utf-8")
            if l.strip()]


def main():
    stats = {}
    total_max_combined = 0
    for split in SPLITS:
        recs = load(split)
        instr = [tok(r.get("instruction", "")) for r in recs]
        out = [tok(r.get("freecad_code", "")
                   if r.get("freecad_code") and r["freecad_code"] != "unknown"
                   else r.get("cad_plan") and json.dumps(r["cad_plan"]))
               for r in recs]
        out = [0 if o is None else o for o in out]
        combined = [i + o for i, o in zip(instr, out)]
        n_code = sum(1 for r in recs if r.get("freecad_code")
                     and r["freecad_code"] != "unknown")
        n_a = sum(1 for r in recs
                  if (r.get("meta") or {}).get("classification") == "A")
        n_b = sum(1 for r in recs
                  if (r.get("meta") or {}).get("classification") == "B")
        n_c = sum(1 for r in recs
                  if (r.get("meta") or {}).get("classification") == "C")
        from collections import Counter
        diff = Counter((r.get("meta") or {}).get("difficulty")
                       for r in recs)
        src = Counter((r.get("source") or {}).get("kind") for r in recs)
        stats[split] = {
            "count": len(recs),
            "instruction_tokens": {"mean": int(sum(instr) / len(instr)),
                                   "max": max(instr)},
            "output_tokens": {"mean": int(sum(out) / len(out)),
                              "max": max(out)},
            "combined_tokens": {"mean": int(sum(combined) / len(combined)),
                                "max": max(combined)},
            "code_coverage": {"with_code": n_code,
                              "fraction": round(n_code / len(recs), 3)},
            "class_counts": {"A": n_a, "B": n_b, "C": n_c},
            "difficulty": dict(sorted(diff.items())),
            "sources": dict(src),
        }
        total_max_combined = max(total_max_combined, max(combined))

    seq = 2048
    safe = total_max_combined < seq
    margin = seq - total_max_combined

    summary = {
        "splits": stats,
        "seq_length": seq,
        "max_combined_tokens_any_split": total_max_combined,
        "fits_in_2048": safe,
        "margin_tokens": margin,
        "notes": [
            "characters/4 used as the token budget",
            "no bf16 on the P100 - use fp16 4-bit QLoRA",
            "train-with-code A-class is the validation-positive subset; "
            "B/C remain IR-planning / knowledge until transformed",
        ],
    }
    os.makedirs(REPORTS, exist_ok=True)
    with open(os.path.join(REPORTS, "qlora_readiness.json"), "w",
              encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1)

    md = ["# QLoRA Readiness (Phase M)\n",
          "\nSequence budget, code coverage and class mix for the cleaned "
          "expanded_v2 dataset.\n",
          "\n| Split | N | instr mean/max (tok) | output mean/max (tok) | "
          "combined mean/max (tok) | code%% | A/B/C |\n|---|---|---|---|---|---|---|\n"]
    for split in SPLITS:
        s = stats[split]
        md.append("| %s | %d | %d/%d | %d/%d | %d/%d | %.1f%% | %d/%d/%d |\n" % (
            split, s["count"], s["instruction_tokens"]["mean"],
            s["instruction_tokens"]["max"], s["output_tokens"]["mean"],
            s["output_tokens"]["max"], s["combined_tokens"]["mean"],
            s["combined_tokens"]["max"],
            100 * s["code_coverage"]["fraction"], s["class_counts"]["A"],
            s["class_counts"]["B"], s["class_counts"]["C"]))
    md.append("\n## Sequence budget\n\n")
    md.append("- Max combined instruction+output across every split: **%d "
              "tokens**\n" % total_max_combined)
    md.append("- Sequence length 2048: **fits** (margin %d tokens)\n"
              % margin if safe else
              "- Sequence length 2048: **does NOT fit** - raise it\n")
    md.append("\n## Sources (train)\n\n```\n%s\n```\n"
              % json.dumps(stats["train"]["sources"], indent=1))
    md.append("\n## Difficulty (train)\n\n```\n%s\n```\n"
              % json.dumps(stats["train"]["difficulty"], indent=1))
    with open(os.path.join(REPORTS, "qlora_readiness.md"), "w",
              encoding="utf-8") as fh:
        fh.writelines(md)

    print("max combined tokens:", total_max_combined, "| fits 2048:", safe)
    print("train code coverage: %.1f%%" % (
        100 * stats["train"]["code_coverage"]["fraction"]))
    print("wrote reports/qlora_readiness.{json,md}")


if __name__ == "__main__":
    main()