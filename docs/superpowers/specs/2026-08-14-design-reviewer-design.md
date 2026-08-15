# Design: Learning Design Reviewer for CelidusAI

Date: 2026-08-14
Status: Approved (design review)
Scope: One flagship feature integrating DFM critique, persistent memory, and photo/sketch-to-CAD.

## Overview

CelidusAI is an AI copilot that turns plain-English descriptions into FreeCAD models
(launcher server -> LLM plan -> FreeCAD GUI driver -> verified tool library). This spec
adds a **Learning Design Reviewer** that runs alongside every build and on demand:

1. **DFM critique** (engineering/machining focus) grounded in real geometry measurements,
   not LLM guesses.
2. **Memory** (SQLite): a design-pattern library, critique-acceptance learning, and
   user-preference learning that persist across sessions.
3. **Photo/sketch -> CAD**: image upload in the launcher, extracted to a build plan by a
   vision-capable LLM via OpenRouter.

The reviewer is a passenger on builds: it never changes the build pipeline, only consumes
its results.

## Section 1 — Architecture & data flow

Components:

- `src/measure.py` (runs inside FreeCAD via the driver): measures a document's solid.
- `src/dfm.py` (pure Python, server side): rule engine over the measurement + build history.
- `src/memory.py` (pure Python, server side): SQLite store for patterns, issue stats, preferences, models.
- Launcher UI: review panel (issues + Fix/Ignore/Approve) and image-upload control.
- New server endpoints (see Section 5).

Data flow:

```
Launcher (browser)
   │  prompt / image-upload / Fix-Ignore-Approve clicks
   ▼
celidusai_server.py  ── job → run_agent → batches ──► CelidusAI-Driver.FCMacro (FreeCAD GUI)
   │                                                      │
   │  critique, memory (SQLite)                           ▼ after each batch:
   └─────────────────────────────────── measure_model(doc) → metrics POSTed with results
```

- The driver already recomputes after every batch; it will additionally call
  `measure_model(doc)` and attach the `metrics` dict to its results POST.
- Critique runs automatically when a job completes and on demand via `/api/critique`
  (re-runs rules on the job's stored metrics).
- Memory is written by the server; no FreeCAD access needed for rule engine or memory.

## Section 2 — DFM measurement + rule engine

### measure_model(doc) — `src/measure.py`

Called by the driver on the active document after a batch. Returns a metrics dict:

- `volume_mm3`, `surface_area_mm2` (shape.Volume / shape.Area)
- `bbox` [x, y, z] (shape.BoundBox)
- `min_wall_thickness_mm`: binary search on `solid.offset3D(-t)`; the largest t before the
  offset solid becomes invalid or splits is reported as the thin wall. Returns null if the
  method is unavailable for the shape.
- `holes`: list of `{diameter, position, through}` from cylindrical faces
  (face.Surface is a Cylinder; through = two open rim faces on the cylinder).
- `min_radius_mm`: smallest edge circle radius.
- `draft_issues`: planar faces whose normal diverges >0.5° from the pull axis (the body's
  Z axis, the default pad direction).
- `material_cost`: `volume * density * price_per_kg` (aluminum default: 2700 kg/m3,
  ~$3/kg), configurable.

Measurement targets the job's primary object: the PartDesign body's tip shape for
PartDesign jobs, or the last created Part-workbench object for boolean/machining jobs.

Measurement failures are caught and nulled per-field (never crash the batch).

### Rule engine — `src/dfm.py`

Pure Python: `evaluate(metrics, history, patterns)` returns a list of issues:

```json
{"issue_type": "THIN_WALL", "severity": "critical", "finding": "...", "suggestion": "...", "fix": {"tool_call": "...", "arguments": {...}}}
```

Rules:

- `THIN_WALL`: `min_wall_thickness_mm` < 1.5 → critical; between 1.5 and 3 → warning.
- `NON_STANDARD_HOLE`: hole diameter not within ±0.1 mm of a standard metric drill size
  (1, 1.2, 1.4, 1.6, 1.8, 2, 2.2, 2.5, 3, 3.2, 3.5, 4, 4.5, 5, 5.5, 6, 7, 8, 9, 10, 11,
  12, 13, 14, 15, 16, 18, 20, 22, 25) → warning + nearest standard suggested.
- `DRAFT`: `draft_issues` non-empty → info (machining) / warning (if a material config says casting).
- `SHARP_CORNER`: `min_radius_mm` < 0.5 → warning (tool size).
- `COST`: volume → material cost + a machining surrogate (per feature count) → info.
- `PATTERN_KNOWN_ISSUE`: the matched design pattern (Section 3) has stored known issues → surfaces them.

The LLM phrases each finding and confirms/refines the fix suggestion; findings are deterministic.

## Section 3 — Memory (SQLite)

DB at `~/.celidusai/memory.db` (stdlib `sqlite3`). Tables:

```sql
patterns(id INTEGER PK, signature TEXT UNIQUE, name TEXT, recipe TEXT, known_issues TEXT, times_seen INTEGER, last_seen TEXT)
issue_stats(issue_type TEXT PK, rule TEXT, fixed INTEGER, ignored INTEGER, approved INTEGER)
preferences(key TEXT PK, value REAL, source TEXT, times INTEGER)
models(id INTEGER PK, job_id TEXT, prompt TEXT, signature TEXT, created TEXT)
```

- **Pattern library**: after each build, the feature-type sequence + dimension bins are
  normalized into a signature (e.g. `["Pad:rect:100-200", "Pocket:through", "PolarPattern:4"]`)
  and upserted into `patterns`. New builds match against existing signatures; matches pull
  the recipe + known issues into the critique.
- **Acceptance learning**: Fix/Ignore/Approve clicks increment `issue_stats.fixed/ignored/approved`
  for the issue type. The reviewer ranks issues by fix-rate `fixed/(fixed+ignored)`, surfacing
  advice the user acts on.
- **Preference learning**: when the user clicks Fix on a wall/hole/etc., the corrected
  dimension is stored in `preferences` keyed by rule type (e.g. `default_min_wall`). Future
  `suggestion`/`fix` payloads use the preferred value and mention it ("you usually set walls
  ≥ 4 mm").

## Section 4 — Critique UI + Fix / Ignore / Approve

- Launcher gains a review panel below the build log, plus a "Review this model" button
  (on-demand critique).
- Each completed job includes a `critique` list: severity badge, finding, suggestion, and
  per-issue **Fix / Ignore / Approve** buttons.
- **Fix** → `POST /api/issues/decide` with `{job_id, issue_type, action: "fix"}`. The
  issue's `fix.tool_call` + `fix.arguments` (with learned preferences as default values)
  are substituted for the matching step in the job's saved history, then a rebuild job is
  enqueued (`reset_doc` + replayed history) — reusing the existing `/api/rebuild` machinery.
- **Ignore / Approve** → record into `issue_stats` only.
- Issue order reflects learned fix-rate priority.

## Section 5 — Photo/sketch -> CAD

- Launcher: image-upload control (drag-drop or pick, ≤ 5 MB) next to the prompt box.
- `POST /api/vision/design` with base64 image. Server loads the OpenRouter key from
  `src/.env` and calls a vision-capable model (recommended: `qwen/qwen-2.5-vl-72b-instruct`)
  with instructions to extract the part as a JSON tool plan conforming to the tool schema.
- The parsed plan becomes a `VisionCompleter` job and flows through the normal
  `run_agent` -> build -> auto-review path.
- Without a key or on failure: a clear error step is added and the user may describe the
  part in words instead.

## Section 6 — Error handling, testing, scope

### Error handling
- Driver offline -> critique degrades to history-only rules; panel notes "measurement unavailable".
- Vision LLM failure or malformed plan -> error step + human fallback.
- Rules skip checks when metrics are missing rather than crashing.

### Testing
- `tests/test_dfm.py`: unit tests over synthetic metric dicts (thin wall, non-standard hole,
  sharp corner, cost).
- `tests/test_memory.py`: signature upsert/match, acceptance counts, preference learning.
- `tests/test_measure_probe.py`: headless FreeCAD probe — a known 2 mm wall must report ~2 mm;
  a known Ø10 hole must appear in `holes`.
- Vision endpoint: mocked HTTP tests; end-to-end build of an extracted plan.
- Existing `tests/smoke_test.py` stays green.

### v1 scope cuts
- Undercut detection and GD&T/tolerance reasoning are explicitly out of scope (future).
- Pattern matching is exact feature-type sequence + dimension bins (no fuzzy matching).
- Material is a single configurable default (aluminum), no material-picker UI.
