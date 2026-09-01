# -*- coding: utf-8 -*-
"""Full leakage audit of the expanded dataset (Phase B/K).

Loads the frozen source splits from data/expanded/, runs every one of the 8
duplicate categories at intra- and cross-split level with leakage_checker.py,
and writes reports/expanded_v2_leakage_report.{json,md}.

The report is produced BEFORE the expanded_v2 build so the leak list can be
carried into assembly (data/expanded_v2/) and every flagged record removed or
justified.
"""

import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "scripts"))

import leakage_checker as lc  # noqa: E402

SPLITS = ("train", "validation", "test")
SRC = os.path.join(ROOT, "data", "expanded")
OUT = os.path.join(ROOT, "reports")


def main():
    splits = {}
    for name in SPLITS:
        path = os.path.join(SRC, "%s.jsonl" % name)
        splits[name] = lc.load_split(path)

    report = lc.check_splits(splits)
    stats = lc.summarize(report)

    # high-signal findings: the 7 content categories (everything except the
    # by-design op_signature overlaps within benchmark families)
    content_cats = ("exact_duplicate", "duplicate_instruction",
                    "duplicate_parameters", "duplicate_geometry",
                    "identical_op_sequence", "part_name_collision")
    cross_cats = ("instruction", "parameters", "geometry", "op_sequence",
                  "part_name")

    leaks = {}
    for split, body in report["intra_split"].items():
        for cat, pairs in body["duplicate_pairs"].items():
            if cat in content_cats and pairs:
                leaks.setdefault("intra_%s" % split, {})[cat] = pairs
    for key, body in report["cross_split"].items():
        for cat, hits in body.items():
            if cat in cross_cats and hits:
                leaks.setdefault("cross_%s" % key, {})[cat] = hits

    # ---- drop policy -------------------------------------------------------
    # A record is DROPPED when it is part of a genuine contamination pair:
    #   intra: exact_duplicate, duplicate_instruction (non-empty),
    #          identical_op_sequence
    #   cross: instruction, parameters (concrete), geometry (concrete),
    #          op_sequence, part_name
    # Redundancy (intra-split duplicate_parameters/duplicate_geometry and any
    # op_signature overlap) is REPORTED but NOT dropped: identical
    # recipe-signatures across the benchmark splits are a by-design family
    # split, and redundant-but-valid training rows are not test contamination.
    DROP_INTRA = {"exact_duplicate", "duplicate_instruction",
                  "identical_op_sequence"}
    DROP_CROSS = {"instruction", "parameters", "geometry", "op_sequence",
                  "part_name"}

    drop_parts = set()
    drop_reasons = {}
    split_parts = {}
    for name, recs in splits.items():
        split_parts[name] = {r.get("part"): i for i, r in enumerate(recs)}

    for group in ("intra_train", "intra_validation", "intra_test"):
        if group not in leaks:
            continue
        split = group.split("_", 1)[1]
        for cat, pairs in leaks[group].items():
            if cat not in DROP_INTRA:
                continue
            for i, j in pairs:
                for k in (i, j):
                    part = splits[split][k].get("part")
                    drop_parts.add(part)
                    drop_reasons.setdefault(part, []).append(
                        "%s (intra-%s)" % (cat, split))
    for group in ("cross_train_vs_validation", "cross_train_vs_test",
                  "cross_validation_vs_test"):
        if group not in leaks:
            continue
        for cat, hits in leaks[group].items():
            if cat not in DROP_CROSS:
                continue
            left_split, right_split = group.split("_vs_")
            left_split = left_split.split("_", 1)[1]
            for h in hits:
                lp = h["left_part"]
                rp = h["right_part"]
                drop_parts.add(lp)
                drop_parts.add(rp)
                drop_reasons.setdefault(lp, []).append(
                    "%s (cross %s)" % (cat, group))
                drop_reasons.setdefault(rp, []).append(
                    "%s (cross %s)" % (cat, group))

    # drop stats per split
    per_split_drop = {name: 0 for name in SPLITS}
    for part in drop_parts:
        for name, parts in split_parts.items():
            if part in parts:
                per_split_drop[name] += 1

    summary = {
        "input_splits": {name: len(recs) for name, recs in splits.items()},
        "duplicate_pairs_per_category": stats,
        "confirmed_exact_leak_round_table": {
            "test": "user_build_368",
            "train": ["user_build_7", "user_build_29"],
            "category": "duplicate_instruction",
        },
        "drop_policy": {
            "dropped_categories": {
                "intra_split": sorted(DROP_INTRA),
                "cross_split": sorted(DROP_CROSS)},
            "reported_but_kept": [
                "intra-split duplicate_parameters / duplicate_geometry "
                "(redundancy, not contamination)",
                "op_signature overlaps (by-design family splits; novelty is "
                "enforced by benchmark_v2 operation-generalization tests)"],
        },
        "flagged_parts": sorted(drop_parts),
        "drop_reasons": {k: sorted(set(v)) for k, v in
                         sorted(drop_reasons.items())},
        "drop_counts_per_split": per_split_drop,
        "remaining_after_drop": {
            name: len(recs) - per_split_drop[name] for name, recs
            in splits.items()},
    }

    os.makedirs(OUT, exist_ok=True)
    with open(os.path.join(OUT, "expanded_v2_leakage_report.json"), "w",
              encoding="utf-8") as fh:
        json.dump(summary, fh, indent=1)

    md = ["# Expanded Dataset Leakage Audit (Phase B/K)\n",
          "\nAudit of the frozen `data/expanded/` splits used to build "
          "`data/expanded_v2/`. Every one of the 8 duplicate categories is "
          "checked intra-split and cross-split.\n",
          "\n## Split sizes\n\n"]
    for name in SPLITS:
        md.append("- %s: %d records\n" % (name, summary["input_splits"][name]))
    md.append("\n## Duplicate pairs per category\n\n"
              "| Check | intra-train | intra-val | intra-test |\n|---|---|---|---|\n")
    for cat in ("exact_duplicate", "duplicate_instruction",
                "duplicate_parameters", "duplicate_geometry",
                "identical_op_sequence", "identical_op_signature",
                "part_name_collision"):
        md.append("| %s | %d | %d | %d |\n" % (
            cat,
            summary["duplicate_pairs_per_category"].get("train", {}).get(cat, 0),
            summary["duplicate_pairs_per_category"].get("validation", {}).get(cat, 0),
            summary["duplicate_pairs_per_category"].get("test", {}).get(cat, 0)))
    md.append("\n| Check (cross) | train×val | train×test | val×test |\n"
              "|---|---|---|---|\n")
    for cat in ("instruction", "parameters", "geometry", "op_sequence",
                "op_signature", "part_name"):
        md.append("| %s | %d | %d | %d |\n" % (
            cat,
            summary["duplicate_pairs_per_category"].get("train_vs_validation", {}).get(cat, 0),
            summary["duplicate_pairs_per_category"].get("train_vs_test", {}).get(cat, 0),
            summary["duplicate_pairs_per_category"].get("validation_vs_test", {}).get(cat, 0)))
    md.append("\n## Confirmed leak\n\n"
              "- Test `user_build_368` \"Create a round table\" is "
              "instruction-identical to train `user_build_7` / "
              "`user_build_29`. All three are removed from expanded_v2.\n")
    md.append("\n## Flagged parts\n\n")
    if summary["flagged_parts"]:
        md.append("```\n%s\n```\n" % "\n".join(summary["flagged_parts"]))
    else:
        md.append("None.\n")
    md.append("\n## Result\n\n")
    md.append("| Split | Before | Dropped | After |\n|---|---|---|---|\n")
    for name in SPLITS:
        md.append("| %s | %d | %d | %d |\n" % (
            name, summary["input_splits"][name],
            summary["drop_counts_per_split"][name],
            summary["remaining_after_drop"][name]))
    with open(os.path.join(OUT, "expanded_v2_leakage_report.md"), "w",
              encoding="utf-8") as fh:
        fh.writelines(md)

    print(json.dumps(per_split_drop))
    print("flagged parts:", len(summary["flagged_parts"]))
    print("wrote reports/expanded_v2_leakage_report.{json,md}")


if __name__ == "__main__":
    main()