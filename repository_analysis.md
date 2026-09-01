# CelidusAI — Repository Analysis (Phase 1)

**Date:** 2026-08-18
**Branch:** `master` (D:\celidus)
**Purpose:** Inspection report for the QLoRA text-to-CAD fine-tuning pipeline.
Everything below was verified against the actual repository and the installed
FreeCAD 1.1.1 (Windows, OCC 7.8.1, headless import verified). Nothing is
invented; anything not extractable is explicitly marked **unknown**.

---

## 1. Repository structure

```
D:\celidus\
├── src/                         # the running CelidusAI agent (Python)
│   ├── celidusai_server.py      # HTTP server: job engine, agent loop, ~15 REST endpoints
│   ├── celidusai_core.py        # shared core: LLM clients, system message, execution
│   ├── celidusai_tools.py       # tool registry (79 schemas incl. feature tools)
│   ├── celidusai_features.py    # Sketcher + PartDesign feature implementations
│   ├── celidusai_learn.py       # self-authoring composite-tool miner
│   ├── example_learning.py      # .FCStd zip/Document.xml parser + DESIGN PRIMER
│   ├── library_learning.py      # FreeCAD-library background learner (resumable)
│   ├── build123d_learning.py    # curated build123d parametric concepts
│   ├── memory.py                # SQLite memory (7 tables)
│   ├── dfm.py                   # deterministic DFM rule engine
│   ├── measure.py               # geometry measurement (runs in FreeCAD)
│   ├── vision.py                # photo/sketch -> tool plan
│   └── *.FCMacro                # 8 FreeCAD macros (driver, providers, tests)
├── launcher/index.html          # web launcher UI (chat, review panel, photo upload)
├── tests/                       # 9 test files + smoke test
├── examples/example-prompts.md  # prompt ideas
├── docs/superpowers/            # design docs (plans + specs)
├── fclib_tree.json              # GitHub API tree of FreeCAD-library (10,381 blobs)
└── preview/                     # static preview pages
```

## 2. CAD / code file inventory

| Kind | Count | Location |
| --- | --- | --- |
| `.FCStd` in repo | **0** | (no CAD files committed) |
| `.FCStd` learned from FreeCAD-library | **3,201** | via `fclib_tree.json` + downloads; **3,120 parsed successfully** into `memory.db` |
| `.FCStd` in FreeCAD `data/examples` | **7** | `D:\FreeCAD_1.1.1-...\data\examples\*.FCStd` |
| `.step` / `.stp` in library tree | 2,812 + 82 | FreeCAD-library (not parsed today) |
| `.stl` in library tree | 2,551 | FreeCAD-library (not parsed today) |
| `.brep` in library tree | 33 | FreeCAD-library (not parsed today) |
| `.iges` / `.igs` in library tree | 2 + few | FreeCAD-library |
| `.FCStd1` / `.FCStd2` | 102 | library backups (same format as .FCStd) |
| Python files (repo) | **22** (`src/` 12 core + tests 10) | |
| `.FCMacro` | **8** | `src/` |
| CAD formats supported by parser | **1** (`.FCStd` → zip/`Document.xml`) | `example_learning.parse_fcstd` |
| Formats parseable *by FreeCAD itself* | many (step, stl, brep, iges, dxf, …) | via headless FreeCADCmd — verified importable |

### Existing machine-learned knowledge (persistent SQLite `~/.celidusai/memory.db`)

| Table | Rows | Content |
| --- | --- | --- |
| `build_seqs` | 3,209 | tool-call sequences + JSON recipes of every successful build/learned part |
| `example_learnings` | 3,120 | per-part feature recipe + dimension stats + category + keywords |
| `learned_tools` | 40 | self-authored composite tools (e.g. `build_body_circle_pad_hole_feature`) |
| `cad_knowledge` | 21 | build123d parametric concepts |
| `patterns` / `issue_stats` / `preferences` | — | design-reviewer memory |

## 3. What already exists (reusable)

The repo is a **working text-to-CAD agent**, not a blank slate:

1. **.FCStd extraction** — `src/example_learning.py`: unzips the file, parses
   `Document.xml` into ordered objects, object types, numeric properties, a
   tool-vocabulary recipe, and per-tool dimension stats. 3,120 library parts
   are already extracted and sitting in SQLite. *This is the core of the new
   FreeCAD parser — extend it, don't rewrite it.*
2. **Tool vocabulary** — `_TYPE_TOOL` maps FreeCAD object types (Box, Pad,
   Pocket, Revolve, Hole, Fillet, Chamfer, patterns, booleans…) to the agent's
   canonical tool names (`create_box`, `add_pad`, …). Exactly the kind of
   "intermediate representation vocabulary" the training pipeline needs.
3. **Dimension stats** — `format_primer` aggregates min/median/max per
   `tool.arg` across all learned parts (the DESIGN PRIMER already injected
   into the model's system prompt).
4. **Data source plumbing** — `library_learning.py` downloads parts from the
   FreeCAD-library with resumable/idempotent hashing; `build123d_learning.py`
   seeds 21 curated parametric concepts; `memory.py` is a clean SQLite layer.
5. **FreeCAD validation host** — headless FreeCAD 1.1.1 with Part/OCC 7.8.1
   imports cleanly (`FreeCAD.Version()`, `Part.OCC_VERSION` verified), so the
   geometry validator can execute generated scripts locally.
6. **Deterministic DFM + measurement** — `dfm.py` + `measure.py` already
   compute volume, wall thickness, holes, radii inside FreeCAD after builds.
7. **Test discipline** — 64 tests pass (`python -m pytest tests/ -q`).

## 4. What needs to be created

The agent pipeline ≠ the training pipeline. Missing pieces (all new):

- **`schemas/cad_schema.json`** — formal JSON schema for the intermediate
  CAD representation (Phase 3).
- **`scripts/parsers/`** — modular ingestion: `freecad_parser.py` (extends
  `example_learning` with placements, constraints, expressions, deps,
  hierarchy), `build123d_parser.py`, `python_cad_parser.py`, and a registry.
- **`data_sources/`** — `freecad/`, `build123d/`, `custom/` (modular layout).
- **`data/{raw,processed,train,validation,test}.jsonl`** — dataset pipeline.
- **`generators/freecad_generator.py`** — deterministic CAD-IR → FreeCAD
  Python code.
- **`validation/freecad_validator.py`** — execute code headlessly, compare
  expected vs generated geometry, machine-readable results.
- **`training/train_qlora.py` + `config/training.yaml`** — QLoRA on P100.
- **`kaggle/train.ipynb`** — end-to-end Kaggle notebook.
- **`evaluation/evaluate.py`** — scored evaluation on unseen prompts.
- **`inference/generate.py`** — NL → parameters/plan/IR/FreeCAD/validation.
- **Correction loop** — `data/feedback/` + FAIL collection.
- **Docs** — ARCHITECTURE.md, DATASET_GUIDE.md, TRAINING_GUIDE.md,
  KAGGLE_GUIDE.md, VALIDATION_GUIDE.md.

## 5. Files with usable CAD training information

| Source | Count | Extractable automatically | Notes |
| --- | --- | --- | --- |
| FreeCAD-library `.FCStd` (already downloaded/parsed) | 3,120 | **Yes** — recipe, dims, category, keywords | Features + params; geometry **unknown** without FreeCAD |
| FreeCAD `data/examples` `.FCStd` | 7 | **Yes** — same parser | Good hand-checkable seeds |
| `fclib_tree.json` | 3,201 paths | **Yes** — path → category/keywords | No geometry |
| FreeCAD-library `.step/.stl/.brep` | ~5,500 | Partially — mesh/BREP via FreeCAD; **no feature params** | Geometry only, no parametric intent |
| `build123d_learning.KNOWLEDGE` | 21 concepts | **Yes** — curated NL→concept→recipe | Use as few-shot seeds |
| `memory.build_seqs` recipes | 3,209 | **Yes** — full resolved step args | **Unknown** per-step placements |
| This repo's macros (`*.FCMacro`) | 8 | **Yes** — FreeCAD Python source | Real executable FreeCAD code |

## 6. What cannot be extracted automatically (marked **unknown**)

Per the "do not invent information" rule:

- **Bounding box / volume / surface area / center of mass** for library parts —
  these are *computed* by FreeCAD's kernel, not stored in `Document.xml`.
  Must be **unknown** unless FreeCAD actually opens the part (headless
  validation path). Some `.brp` shape files ship in the zip but parsing BREP
  geometry without the OCC kernel is out of scope.
- **Sketch constraint *names*** — FreeCAD stores constraint type codes
  (1=coincident, 2=horizontal, …) and numeric values; human-readable labels
  are often empty → keep type codes + values, mark names **unknown**.
- **Sketch geometry intent** — raw line/circle coordinates are extractable,
  but the *engineering meaning* (this is a bolt-hole circle) is not.
- **Materials** — only some parts carry materials; otherwise **unknown**.
- **Expressions / formulas** — `ExpressionEngine` exists in `Document.xml`;
  expressions referencing other objects can be extracted, but *resolved*
  values require FreeCAD → resolved values **unknown** without it.
- **Assembly mating / constraints between bodies** — not stored in plain
  `.FCStd` without Assembly workbench data.
- **Original author intent, tolerances, GD&T, manufacturing notes** — never
  in the file.

## 7. Recommended architecture

```
Natural Language
      ↓
[CAD Intent / Parameters]        ← prompt parser + learned-keyword matcher
      ↓
[CAD JSON — Intermediate Repr.]  ← schemas/cad_schema.json (system-independent)
      ↓
[FreeCAD Python generator]       ← generators/freecad_generator.py (deterministic)
      ↓
[FreeCAD (headless) validation]  ← validation/freecad_validator.py
      ↓
[Geometry + metrics + PASS/FAIL] → data/feedback/ (for retraining)
```

Reuse strategy:

- **Parser layer** → extend `example_learning.parse_fcstd` into
  `scripts/parsers/freecad_parser.py` (keeps the 3,120-part track record).
- **Vocabulary** → reuse `_TYPE_TOOL` + tool names as the IR operation
  vocabulary; the generator emits the same canonical names so the existing
  tool dispatcher can also *execute* the IR (agent parity for free).
- **Validation host** → headless FreeCADCmd already verified.
- **Feedback loop** → the existing Design Reviewer's Fix/Ignore/Approve
  decisions are already stored in `memory.db` — those decisions are natural
  training signals for the correction pipeline.

## 8. Recommended first 100-example dataset

Don't start from 3,120 noisy library parts. Seed a **curated 100** that spans
the tool vocabulary and is *validatable*:

- **20 mounting plates / brackets** (box + holes + fillet) — dimensions from
  the real `create_box`/`add_hole` percentile ranges.
- **15 flange / bolt-circle parts** (polar pattern idiom).
- **15 shaft/cylinder parts** (journal, bore, chamfer).
- **10 hex-head bolts / nuts** (polygon prism idiom).
- **10 hollow shells** (thickness/shell idiom).
- **10 slots + linear patterns**.
- **10 lofts/revolves** (lathe-style parts).
- **10 assemblies** (table, stand: multiple primitives fused).

Each example: `instruction` + `parameters` + `cad_plan` + `cad_ir` +
`freecad_code` + `expected_geometry` (bounding box, volume, feature count).
Synthetic parameter variation must respect geometric constraints
(`hole_diameter < width`, holes inside the plate, etc.). Deterministic seed.

## 9. Recommended base model for Kaggle P100 16 GB

P100 = Pascal, CC 6.0, 16 GB HBM2, **no bf16** (FP16 only), ~9.3 TFLOPS FP16.

- **QLoRA 4-bit is officially supported on CC 6.0+** (Hugging Face
  bitsandbytes docs confirm P100), but must use **FP16**, never bf16.
- Recommended class: **~1–4 B parameter code/instruction models** so LoRA
  adapters + activations fit comfortably with margin:
  - Primary: **`Qwen2.5-3B-Instruct`** or **`Qwen2.5-Coder-3B`**
    (Apache-2.0, strong instruction + code, ~2 GB in 4-bit).
  - Alternative: `Qwen2.5-1.5B-Instruct` (faster iteration) or
    `Llama-3.2-3B` / `StarCoder2-3B` (code-heavy) — all configurable via
    `config/training.yaml`.
- A 7B (e.g. `Qwen2.5-7B`, `CodeLlama-7B`) is *possible* in 4-bit (~4 GB
  weights) but tight for gradients/optimizer + sequences on 16 GB — mark as
  "advanced, configurable", not the default.

## 10. Estimated training requirements (P100 16 GB)

| Item | Estimate |
| --- | --- |
| Base model (3B, 4-bit) | ~2.0–2.5 GB VRAM |
| LoRA adapters + gradients (r=8–16, accum) | ~2–4 GB |
| Activations (seq 1024, bs 1–2, grad-accum 8–16) | ~4–6 GB |
| **Total** | **~10–13 GB of 16 GB** ✅ with room for CUDA context |
| Throughput | ~1–3 it/s on a 3B (P100 FP16); 100 examples × 3 epochs × grad-accum ≈ **10–20 min** |
| 4-bit quant kernels | FP16 throughout (Pascal has no bf16) |
| Checkpoints | LoRA adapter only ≈ **~50–100 MB** per checkpoint (versioned dirs) |

Recommendation: run the **first small QLoRA experiment (Phase 10)** with
`Qwen2.5-3B-Instruct`, 100 examples, seq 1024, r=8 — well under 20 minutes on
Kaggle, low risk of OOM.

## 11. Risks and limitations

1. **Geometry metadata gap** — 3,120 learned parts have features + dims but
   **no measured bounding box/volume** (kernel computes them). Training
   examples must get `expected_geometry` from the *generator* (deterministic
   math) or headless FreeCAD, not from `Document.xml`.
2. **Pascal quirks** — no bf16; bitsandbytes 4-bit works but only with
   `dtype=float16`; some very recent transformers/TRL versions drop Pascal
   support → pin versions in the Kaggle notebook.
3. **Determinism of IR→code** — the generator must be pure/deterministic;
   FreeCAD recompute order and OCC version can shift volumes by microns —
   validation must use tolerances (e.g. ±1 % volume, ±0.5 mm bbox).
4. **Instruction quality** — library parts have no natural-language
   descriptions; NL instructions must be generated (template + keywords), so
   the *curated* 100 are hand-checked before any synthetic scaling.
5. **FreeCAD Python API drift** — 0.20 vs 1.x differences (e.g. `Part.show`
   vs body features); validator runs against installed 1.1.1 only, and
   generated code must target that version.
6. **No engineering claims** — valid geometry ≠ manufacturable. The pipeline
   separates geometric / dimensional / engineering / DFM / FEA validity and
   never claims DFM/FEA results it hasn't run.
7. **Kaggle session limits** — training must be resumable from checkpoints
   (versioned dirs, save LoRA + tokenizer + config + logs every N steps).

## 12. Development order (locked)

Phase 1 (this report) → Phase 2 parsers → Phase 3 schema → Phase 4 dataset →
Phase 5 validation → Phase 6 generator → Phase 7 geometry validator →
Phase 8 curated 100 → Phase 9 Kaggle notebook → Phase 10 small QLoRA run →
Phases 11–15 evaluation, failure analysis, dataset scaling, retrain.
No GPU time until dataset + validation pass locally.
