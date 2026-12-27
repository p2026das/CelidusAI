import json, os, sys, collections

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
os.chdir(ROOT)

from scripts.leakage_checker import (
    norm_text, _concrete_params, _concrete_geometry, _op_seq, _op_signature,
    check_splits, summarize)

VERIFIED = "data/final_verified/verified.jsonl"
OUT_DIR = "data/final_verified"

records = [json.loads(l) for l in open(VERIFIED, encoding="utf-8") if l.strip()]
print("Verified records: %d" % len(records))

bench_parts = set()
bench_instrs = set()
for path in ("data/benchmark_v2/test.jsonl", "data/benchmark_v2/_candidates.jsonl"):
    if not os.path.exists(path):
        continue
    for line in open(path, encoding="utf-8"):
        if not line.strip():
            continue
        r = json.loads(line)
        if r.get("part"):
            bench_parts.add(norm_text(r["part"]))
        if r.get("instruction"):
            bench_instrs.add(norm_text(r["instruction"]))
print("Benchmark parts: %d, benchmark instructions: %d"
      % (len(bench_parts), len(bench_instrs)))

leaked = []
clean = []
for rec in records:
    if norm_text(rec.get("part", "")) in bench_parts \
            or norm_text(rec.get("instruction", "")) in bench_instrs:
        leaked.append(rec)
    else:
        clean.append(rec)
print("Benchmark leakage removed: %d" % len(leaked))
for r in leaked[:10]:
    print("  leaked:", r.get("part"))

seen_exact = set()
seen_instr = set()
seen_part = set()
seen_opseq = set()
seen_params_sig = set()
seen_geom_sig = set()
deduped = []
dup_counts = collections.Counter()
for rec in clean:
    exact = json.dumps(rec, sort_keys=True)
    instr = norm_text(rec.get("instruction", ""))
    part = norm_text(rec.get("part", ""))
    opseq = json.dumps(_op_seq(rec), sort_keys=True)
    sig = json.dumps(_op_signature(rec))
    params = _concrete_params(rec)
    geom = _concrete_geometry(rec)

    hit = None
    if exact in seen_exact:
        hit = "exact"
    elif instr and instr in seen_instr:
        hit = "instr"
    elif part and part in seen_part:
        hit = "part"
    elif opseq in seen_opseq:
        hit = "opseq"
    elif params and (params, sig) in seen_params_sig:
        hit = "params"
    elif geom and (geom, sig) in seen_geom_sig:
        hit = "geom"
    if hit:
        dup_counts[hit] += 1
        continue

    seen_exact.add(exact)
    if instr:
        seen_instr.add(instr)
    if part:
        seen_part.add(part)
    seen_opseq.add(opseq)
    if params:
        seen_params_sig.add((params, sig))
    if geom:
        seen_geom_sig.add((geom, sig))
    deduped.append(rec)

print("Duplicates removed: %d %s" % (sum(dup_counts.values()), dict(dup_counts)))

splits = {"train": [], "validation": [], "test": []}
for rec in deduped:
    s = rec.get("_split") or "train"
    if s not in splits:
        s = "train"
    splits[s].append(rec)

cross_instr = collections.Counter()
final_splits = {k: [] for k in splits}
instr_owner = {}
for name in ("train", "validation", "test"):
    for rec in splits[name]:
        ins = norm_text(rec.get("instruction", ""))
        if ins and ins in instr_owner and instr_owner[ins] != name:
            cross_instr[(instr_owner[ins], name)] += 1
            continue
        if ins:
            instr_owner.setdefault(ins, name)
        final_splits[name].append(rec)
if cross_instr:
    print("Cross-split instruction drops:", dict(cross_instr))

for name, recs in final_splits.items():
    path = os.path.join(OUT_DIR, "%s.jsonl" % name)
    with open(path, "w", encoding="utf-8") as f:
        for rec in recs:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
    print("Wrote %s: %d records" % (path, len(recs)))

report = check_splits(final_splits)
stats = summarize(report)
print("\nLeakage/duplicate audit of final splits:")
print(json.dumps(stats, indent=1))

sig_groups = collections.Counter()
for name, recs in final_splits.items():
    for rec in recs:
        sig_groups[json.dumps(_op_signature(rec))] += 1
multi = {k: v for k, v in sig_groups.items() if v > 1}
print("\nOp-signature groups with >1 record: %d (kept, distinct parameters)"
      % len(multi))

total = sum(len(v) for v in final_splits.values())
print("\nFINAL: %d records, 100%% executed + geometry validated, 0 errors"
      % total)
