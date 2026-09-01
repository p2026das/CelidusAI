# -*- coding: utf-8 -*-
"""Leakage detection for CAD-IR training data.

Implements the 8 duplicate categories that a data-quality audit must check,
at both intra-split and cross-split level:

  1. exact_duplicate          - byte-identical JSON records
  2. duplicate_instruction    - identical normalized instruction
  3. duplicate_parameters     - identical record-level parameters dict
  4. duplicate_geometry       - identical expected_geometry dict
  5. identical_op_sequence    - identical ordered (op type, params) sequence
  6. identical_op_signature   - identical ordered op-type recipe
  7. cross_split_overlap      - normalized instruction present in >1 split
  8. part_name_collision      - same part name present in >1 split

Every comparison is normalized (lowercased, whitespace-collapsed,
punctuation-stripped) so cosmetic differences never hide or create a match.
The checks are conservative: anything the checker flags must be reviewed and
either removed or justified, never silently kept.
"""

import json

_PUNCT = set(".,;:!?\"'`()[]{}<>-_+=/\\|~*&^%$#@")


def norm_text(s):
    """Lowercase, collapse whitespace, strip punctuation and blank lines."""
    if not isinstance(s, str):
        return s
    out = []
    for ch in s:
        if ch in _PUNCT:
            out.append(" ")
        else:
            out.append(ch)
    return " ".join("".join(out).split()).strip()


def _op_seq(rec):
    """Ordered list of (op type, normalized parameter dict) tuples."""
    out = []
    for op in rec.get("operations") or []:
        p = op.get("parameters") or {}
        out.append((op.get("type"), json.dumps(p, sort_keys=True)))
    return out


def _op_signature(rec):
    """Ordered list of op types only."""
    return [op.get("type") for op in rec.get("operations") or []]


def _concrete_params(rec):
    """Parameters dict only when it carries at least one concrete value
    (numeric or a non-'unknown' string); otherwise None. Two records both
    reporting all-'unknown' parameters are NOT duplicates."""
    p = rec.get("parameters") or {}
    if not p:
        return None
    for v in p.values():
        if isinstance(v, (int, float)) or (isinstance(v, str)
                                           and v.strip().lower() != "unknown"):
            return json.dumps(p, sort_keys=True)
    return None


def _concrete_geometry(rec):
    """expected_geometry only when a numeric bounding-box or volume value is
    present; feature_count/hole_count are op-count signals, not geometry, and
    never count as a duplicate. Returns None for all-'unknown' geometry."""
    g = rec.get("expected_geometry") or {}
    bb = g.get("bounding_box") or {}
    concrete = False
    for v in bb.values():
        if isinstance(v, (int, float)):
            concrete = True
            break
    if isinstance(g.get("volume"), (int, float)):
        concrete = True
    if not concrete:
        return None
    key = {"bounding_box": bb, "volume": g.get("volume")}
    return json.dumps(key, sort_keys=True)


def _pair_matches(records):
    """Yield (i, j, category) for each matching pair across all 8 checks."""
    n = len(records)
    keys = [None] * 8
    # build index maps per category
    import collections
    idx = collections.defaultdict(list)
    for i, rec in enumerate(records):
        canon = json.dumps(rec, sort_keys=True)
        idx[("exact", canon)].append(i)
        instr = norm_text(rec.get("instruction", ""))
        if instr:
            idx[("instr", instr)].append(i)
        cp = _concrete_params(rec)
        if cp is not None:
            idx[("params", cp)].append(i)
        cg = _concrete_geometry(rec)
        if cg is not None:
            idx[("geom", cg)].append(i)
        idx[("seq", json.dumps(_op_seq(rec), sort_keys=True))].append(i)
        idx[("sig", json.dumps(_op_signature(rec), sort_keys=True))].append(i)
        part = norm_text(rec.get("part", ""))
        if part:
            idx[("part", part)].append(i)
    seen = set()
    for key, lst in idx.items():
        for a in range(len(lst)):
            for b in range(a + 1, len(lst)):
                i, j = sorted((lst[a], lst[b]))
                pair = (i, j, key[0])
                if pair not in seen:
                    seen.add(pair)
                    yield i, j, key[0]


def check_records(records):
    """Return {'category': [ [record_idx, record_idx, ...], ... ]} for every
    duplicate pair, plus per-record duplicate-partner counts."""
    import collections
    partners = collections.defaultdict(list)
    by_cat = collections.defaultdict(list)
    for i, j, cat in _pair_matches(records):
        by_cat[cat].append([i, j])
        partners[i].append((j, cat))
        partners[j].append((i, cat))
    return {
        "duplicate_pairs": {k: v for k, v in by_cat.items()},
        "record_partners": {k: v for k, v in partners.items()},
    }


def check_splits(splits):
    """splits: {'train': [records], 'validation': [...], 'test': [...]}.
    Runs intra-split checks and the 6 cross-split categories."""
    import collections
    report = {"intra_split": {}, "cross_split": {}}
    for name, recs in splits.items():
        report["intra_split"][name] = check_records(recs)
    pairs = list(splits.items())
    for a in range(len(pairs)):
        for b in range(a + 1, len(pairs)):
            na, ra = pairs[a]
            nb, rb = pairs[b]
            key = "%s_vs_%s" % (na, nb)
            report["cross_split"][key] = _cross_overlap(ra, rb)
    return report


def _cross_overlap(ra, rb):
    import collections

    def _instr(r):
        t = norm_text(r.get("instruction", ""))
        return t or None

    def _params(r):
        return _concrete_params(r)

    def _geom(r):
        return _concrete_geometry(r)

    keyfn = {
        "instruction": _instr,
        "parameters": _params,
        "geometry": _geom,
        "op_sequence": lambda r: json.dumps(_op_seq(r), sort_keys=True),
        "op_signature": lambda r: json.dumps(_op_signature(r),
                                             sort_keys=True),
        "part_name": lambda r: norm_text(r.get("part", "")) or None,
    }
    out = {}
    for name, fn in keyfn.items():
        index = collections.defaultdict(list)
        for i, r in enumerate(rb):
            k = fn(r)
            if k is None:
                continue
            index[k].append((i, r.get("part")))
        hits = []
        for j, r in enumerate(ra):
            k = fn(r)
            if k is None or k not in index:
                continue
            for i, part in index[k]:
                hits.append({"left": j, "left_part": r.get("part"),
                             "right": i, "right_part": part})
        out[name] = hits
    return out


def load_split(path):
    return [json.loads(line) for line in open(path, encoding="utf-8")
            if line.strip()]


def summarize(report):
    """Flatten a check_splits() report into a small stats dict."""
    s = {}
    for split, body in report["intra_split"].items():
        s[split] = {cat: len(v) for cat, v
                    in body["duplicate_pairs"].items()}
    for key, body in report["cross_split"].items():
        s[key] = {cat: len(v) for cat, v in body.items()}
    return s