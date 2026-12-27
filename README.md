# CelidusAI — Your CAD Agent

[Celidus.com](https://celidus.com) — An AI-powered **text-to-CAD** agent for
[FreeCAD](https://www.freecad.org). Describe a part in plain English and CelidusAI turns it
into a working FreeCAD Python script that builds the 3D model in your document.

```
"Create two spheres (20mm diameter) connected by a cylinder
 (20mm diameter, 200mm height)"
        │
        ▼
   [ OpenAI / Claude / Mistral / OpenRouter ]
        │  "returns a FreeCAD Python script"
        ▼
   [ CelidusAI executes it in your document ]
        │
        ▼
       🧊 3D model
```

Built as a FreeCAD macro with a single shared core and thin per-provider macros,
so the OpenAI / Claude / Mistral / OpenRouter editions share one codebase.

## ✨ Features

- 💬 **Chat dock inside FreeCAD** — a dark, modern "Ask CelidusAI" panel docked to the right.
- 🧠 **Multi-API support** — OpenAI, Anthropic (Claude), Mistral AI, and OpenRouter (one
  key for OpenAI, Claude, Gemini, Llama, … models) — pick your provider.
- 📦 **Document awareness** — the model is told what already exists in your document, so it
  edits existing objects instead of duplicating them.
- 🧊 **Real solid models in FreeCAD** — every script builds actual solid bodies in your
  FreeCAD document (Part primitives fused/cut into closed solids). After each build CelidusAI
  checks `Shape.isSolid()` on every object and warns you if anything came out as an open
  shell or a 2D shape.
- 🧪 **Offline test macro** — `CelidusAI-Test.FCMacro` builds a fused solid dumbbell with no
  API key, so you can verify the pipeline before configuring any provider.
- 🛠️ **Safe execution** — generated scripts run in a controlled namespace; errors and
  tracebacks are shown right in the chat.
- 🔑 **Bring your own key** — CelidusAI ships no API keys. The launcher and chat dock
  prompt for your provider key on first use (kept in memory only); environment variables,
  `~/.celidusai.json`, or a local `.env` file also work.
- 🎨 **Polished UI** — message bubbles, rendered code blocks, busy indicator, chat history.
- 📐 **Learning Design Reviewer** — after every build the driver measures the real geometry
  in FreeCAD and the server runs shape-grounded DFM rules (thin wall, non-standard holes,
  sharp corners, draft, material cost). Issues get severity badges with **Fix / Ignore /
  Approve** buttons; accepting a fix automatically rebuilds the model. The reviewer keeps a
  persistent SQLite memory of design patterns, acceptance stats, and learned preferences
  (`~/.celidusai/memory.db`).
- 📷 **Photo/sketch → CAD** — upload a sketch or photo in the launcher; a vision LLM
  (qwen-2.5-vl via OpenRouter) extracts the part as a tool plan and builds it end-to-end.
- 🧩 **Full Sketcher & PartDesign tool library** — ~45 tools covering sketch geometry
  (lines, arcs, ellipses, B-splines, slots, constraints), additive/subtractive primitives,
  holes, fillets/chamfers/drafts/thickness, linear/polar patterns, mirrors, booleans and
  clones — merged into the model's tool registry and system prompt.

## 💡 How CelidusAI differs

Text-to-CAD generation for FreeCAD is a growing space (FreeCAD AI, FreeCAD MCP,
local-agent copilots, and commercial cloud builders). Most tools stop at *generation*.
CelidusAI goes further — it is the only FreeCAD agent with a **measure-then-learn
design review loop**:

- **It measures what it built.** After every batch the driver reads the real geometry
  (volume, surface area, wall thickness, holes, radii, draft) and the server runs
  shape-grounded DFM rules — thin walls, non-standard holes, sharp corners, draft,
  material cost. No guessing from code; the review is based on the actual solid.
- **It learns from your decisions.** Every **Fix / Ignore / Approve** click is stored in
  a persistent SQLite memory. The reviewer ranks issues by historical fix-rate, so the
  loudest warnings are the ones people actually act on, and it applies the preferences
  you taught it (default wall thickness, hole radius, …) to future builds.
- **It remembers design patterns.** Known issue types from past builds with the same
  tool-call signature surface automatically as pattern warnings on the next build.
- **It prices the part.** Using density and price-per-kg, every build reports material
  cost next to volume.
- **One web flow, end to end.** Describe a part (or upload a sketch/photo), CelidusAI
  opens FreeCAD, plans with tool calls, builds the solid, measures it, reviews it, and
  lets you fix issues with one click — with a **40+ tool Sketcher & PartDesign library**
  (patterns, mirrors, booleans, fillets, chamfers, drafts, clones) rather than raw
  generated scripts.

Generation is the table stakes. **Measuring real geometry and learning from how you
respond to its reviews** is what makes CelidusAI an agent rather than a code generator.

## 📋 Requirements

- **FreeCAD 0.20+** (Python 3, Qt5/PySide2). FreeCAD 1.0 works too.
- The Python SDK for your chosen provider, installed into **FreeCAD's** Python:
  - OpenAI: `pip install openai`
  - Anthropic: `pip install anthropic`
  - Mistral: `pip install mistralai`
  - OpenRouter: **nothing to install** — the client uses only Python's standard library
- An API key for at least one provider.

## Fresh clone quick start (any OS)

The runtime and default configuration have no machine-specific paths, bundled
keys, or required connection to the author's computer. Clone it anywhere and run
from the repository root:

```bash
python --version   # Python 3.9+
python src/celidusai_server.py --provider mock --no-launch --port 8123
# then open http://127.0.0.1:8123
```

`mock` is a fully offline demo and needs no API keys or FreeCAD. For real builds,
install FreeCAD separately and use `--provider openrouter` (enter your own key in
the launcher, or configure `.env`), or choose another provider. The server binds to
`127.0.0.1` only and does not auto-download community-library files.

Optional local setup:

- `pip install -e ".[test]"` - run the test suite with `python -m pytest` (FreeCAD-only
  tests skip automatically when FreeCAD is not installed).
- `pip install build123d` - run `python scripts/live_preview.py` on
  `http://127.0.0.1:8080`.
- FreeCAD is auto-detected on Windows/macOS/Linux; otherwise set `FREECAD_EXE` or
  `FREECAD_PYTHON` (see `.env.example`).

## 🛠️ Installation

1. **Copy the `src/` folder** into your FreeCAD macro directory
   (`Macro → Macros… → Open macros directory`). Keep all files together —
   the `*.FCMacro` files import the shared `celidusai_core.py` next to them.

2. **Install the SDK** for your provider into FreeCAD's Python, e.g.:
   ```bash
   pip install openai
   ```
   (On Windows use the `python.exe` that ships with FreeCAD, or
   `pip install --user …` if FreeCAD picks up your user site-packages.)

3. **Use your own API key** — no keys are bundled with CelidusAI. When you first send a
   prompt, the chat dock asks for your provider's key (kept in memory for that session
   only). If you prefer not to be prompted, any one of these also works:
   - Environment variable: `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `MISTRAL_API_KEY`,
     `OPENROUTER_API_KEY`, `GOOGLE_API_KEY`, `NVIDIA_API_KEY`, `BAI_API_KEY`, or
     `HF_API_TOKEN`
   - JSON config: add the key to `~/.celidusai.json`, e.g.
     ```json
     { "openrouter_api_key": "sk-or-v1-..." }
     ```
   - Local file: copy `.env.example` to `src/.env` and fill in your key(s).

> 💡 **Tip — OpenRouter is the easiest provider**: no SDK to install, one key for every
> model family. Set `OPENROUTER_API_KEY` in `src/.env` and run
> **CelidusAI-OpenRouter.FCMacro**.

## 🧪 Quick test — no API key needed

Before setting up any provider, verify that text-to-CAD **solid** modelling works in your
FreeCAD. Step by step:

1. **Install FreeCAD** (≥ 0.20, 1.0 works) from <https://www.freecad.org>.
2. Open FreeCAD and go to `Macro → Macros…` (or `Tools → Macros…` in older versions).
3. Click the **Open macros directory** button — a file folder opens. Copy the contents of
   this project's `src/` folder into it (keep the files together).
4. Back in FreeCAD: `Macro → Macros…`, select **CelidusAI-Test.FCMacro**, click **Execute**.
5. Open a document if you like (`File → New`) — the macro creates one if none is open.

**Expected output:**

- **Tree view** — a document containing a PartDesign **Body** with **Sketch** and
  **Pad** features inside it — the exact recorded "design demo" workflow. The Body
  holds **one single closed solid**.
- **3D view** — a 100 × 50 × 15 mm rectangular block, shaded and auto-zoomed to fit.
- **Report view** (bottom console; if hidden use `View → Panels → Report view`):

  ```text
  CelidusAI solidity report:
   - Body: SOLID BODY
   - Sketch: 2D profile (sketch - expected, not a solid)
   - Pad: SOLID
   - Body volume: 75000.0 mm^3
  Done - 'Body' is ONE closed parametric solid body (Sketch + Pad).
  ```

Select `Body` in the tree and check its **Volume** in the Data tab — it should be
**75000 mm³** (100 × 50 × 15), proof that it's a single closed parametric solid body
built from a sketch and a pad.

If that works, your FreeCAD is ready — now set up a provider and use the chat.

## 🚀 Usage

1. Open FreeCAD and open (or start) a document.
2. `Macro → Macros…`, select e.g. **CelidusAI-OpenRouter.FCMacro** (or the OpenAI /
   Claude / Mistral edition), click **Execute**.
3. The **Ask CelidusAI** dock appears on the right.
4. Type your design in plain English and press **Enter**.

The model is built as real solid bodies in your FreeCAD document and appears in the 3D
view and the tree. If an object isn't a closed solid (open shell, 2D shape), CelidusAI tells
you and suggests a fix.

Example prompts:

- *"Create a 100×50×10 mm base plate at the origin."*
- *"Two spheres, 20mm diameter, connected by a 20mm diameter, 200mm long cylinder."*
- *"Drill a 12mm hole through the center of the plate."*
- *"Make the base plate red and the cylinder blue."*

The model's answer (explanation + script) is shown in the chat, and the script is
executed immediately — the model appears in your FreeCAD tree view.

### Web launcher (Design Reviewer + photo upload)

For the full experience (design review panel, Fix/Ignore/Approve, image upload), run the
launcher server instead of the in-FreeCAD dock:

1. `python src/celidusai_server.py --provider openrouter` (provider is optional;
   the launcher prompts for your provider and API key if none is configured).
2. Open `http://127.0.0.1:8123` in your browser.
   Enter your own API key in the dialog (stored in server memory only, never on disk),
   or choose **Offline demo** to try the launcher without a key.
3. Type a design or upload a sketch/photo. After a build finishes, a **Design Review**
   panel shows DFM issues with severity badges and **Fix / Ignore / Approve** buttons.
   Clicking **Fix** rebuilds the model with the corrected dimension.
4. The driver macro runs in the FreeCAD GUI and measures your geometry after every batch.

> **Security boundary:** the launcher is a local-only prototype. It rejects non-loopback
> `CELIDUSAI_HOST` values, permits browser requests only from the local launcher origin,
> and does not implement JWT or user authentication. Do not expose port 8123 to a LAN,
> proxy, tunnel, or public interface. The `mock` provider is for offline demos only;
> select a real provider and configure its API key for actual use.

**Modify the same design:** after a build completes, the launcher switches to
**Modify ▸** mode — type a follow-up like *"make it bigger"*, *"change the color to
red"*, *"drill a 12 mm hole through it"*, or *"move it up 20 mm"* and CelidusAI edits
**the existing model in place** (no document reset, no rebuild-from-scratch). The
model is told exactly which objects are in the document, so it targets them with
`edit_existing` / `move_by` / `add_hole` / `add_fillet` / `set_color` / … instead of
recreating the part. You can chain as many modifications as you like, or click
**New design** to start over.

> The server locates FreeCAD automatically on Windows, macOS, and Linux, or you can
> set `FREECAD_EXE` / `FREECAD_PYTHON`, and launches it so the driver macro can build
> models. Flags: `--provider mock|openai|openrouter|anthropic|mistral`, `--port 8123`,
> `--no-launch`.

**Learns from FreeCAD's example library.** On startup the server mines every
`.FCStd` in FreeCAD's `data/examples` folder (zip + `Document.xml`, no FreeCAD
needed) and stores each one's feature recipe, real dimensions and design
signature in `~/.celidusai/memory.db`. That knowledge is used three ways: a
**DESIGN PRIMER** (feature idioms + dimension percentiles per tool
— min/median/max with sample counts, aggregated across every learned part) is
injected into the model's system prompt so new builds start from real-world
proportions;
future builds that match an example's feature signature get a
`PATTERN_KNOWN_ISSUE` warning naming the example; and the example recipes feed
the self-authoring composite-tool miner alongside your own builds. Learning is
idempotent (per-file content hash) and bounded
(`CELIDUSAI_MAX_LEARNED_TOOLS`, `CELIDUSAI_EXAMPLE_TOOL_CAP`); point it
elsewhere with `CELIDUSAI_EXAMPLES_DIR` and inspect what it learned via
`GET /api/insights` or re-run the scan with `POST /api/learn/examples`.

**Learns from the FreeCAD community parts library (opt-in).** Beyond the
built-in examples, the server can train on the 3,200+ parts of the
[FreeCAD-library](https://github.com/FreeCAD/FreeCAD-library) repo without
cloning it. Automatic background downloading from GitHub is **off by default**;
start it explicitly with `POST /api/library/learn` or set
`CELIDUSAI_LIBRARY_AUTOSTART=1`. A one-time GitHub API snapshot of the
repo's file tree (`fclib_tree.json`) lists every part; they download one at a
time from `raw.githubusercontent.com`, are parsed with the same .FCStd
miner, and are stored with their **category + keywords** derived from the
path (e.g. `Architectural Parts/Bathroom/Cabinet_sink.FCStd` → category
*Architectural Parts*, keywords *bathroom, cabinet, sink*). That knowledge
feeds the same DESIGN PRIMER, so a request like *"kitchen sink cabinet"*
also gets a **RELATED DESIGNS** section naming the similar parts already
learned — with their proportions — and the shared idioms join the
self-authoring tool library. Learning is resumable (git blob hashes make
every part idempotent — restarts never re-download), polite (batched,
paced rounds), and capped per run (`CELIDUSAI_LIBRARY_PARTS_MAX`, default
150 new parts per server run; `POST /api/library/learn` continues).
Set `CELIDUSAI_LIBRARY_AUTOSTART=1` to auto-start downloading on server launch.
Progress shows in the launcher and via `GET /api/library/status`; tune with
`CELIDUSAI_LIBRARY_TREE`, `CELIDUSAI_LIBRARY_DIR`, `CELIDUSAI_LIBRARY_BATCH`.

## ⚙️ Configuration

| Variable | Default | Purpose |
| --- | --- | --- |
| `OPENAI_API_KEY` | — | OpenAI API key |
| `ANTHROPIC_API_KEY` / `CLAUDE_API_KEY` | — | Anthropic API key |
| `MISTRAL_API_KEY` | — | Mistral API key |
| `OPENROUTER_API_KEY` | — | OpenRouter API key (one key, many model families) |
| `GOOGLE_API_KEY` / `NVIDIA_API_KEY` / `BAI_API_KEY` / `HF_API_TOKEN` | — | Optional keys for the corresponding server providers |
| `CELIDUSAI_OPENAI_MODEL` | `gpt-4o` | OpenAI model |
| `CELIDUSAI_ANTHROPIC_MODEL` | `claude-3-5-sonnet-20241022` | Claude model |
| `CELIDUSAI_MISTRAL_MODEL` | `mistral-large-latest` | Mistral model |
| `CELIDUSAI_OPENROUTER_MODEL` | `openai/gpt-4o-mini` | OpenRouter model (e.g. `anthropic/claude-sonnet-4-20250514`, `google/gemini-2.0-flash-001`) |
| `CELIDUSAI_VISION_MODEL` | `qwen/qwen-2.5-vl-72b-instruct` | Vision model used for photo/sketch → CAD |
| `CELIDUSAI_MEMORY_PATH` | `~/.celidusai/memory.db` | Location of the Design Reviewer's SQLite memory |
| `CELIDUSAI_DENSITY_KG_M3` | `2700` | Material density for cost estimates (aluminum) |
| `CELIDUSAI_PRICE_PER_KG` | `3` | Material price per kg for cost estimates |
| `FREECAD_EXE` / `FREECAD_PYTHON` | auto-detected | FreeCAD executable / bundled Python for non-standard installs |
| `CELIDUSAI_EXAMPLES_DIR` | auto-detected | FreeCAD `data/examples` directory for example learning |

The system prompt that teaches the model how to drive FreeCAD lives in
`build_system_message()` in `src/celidusai_core.py` — feel free to tweak it.

## 📁 Project structure

```
.
├── src/
│   ├── celidusai_core.py            # shared core: UI, LLM clients, code execution, solidity check
│   ├── celidusai_tools.py           # base tool library + registry (Part primitives, booleans)
│   ├── celidusai_features.py        # Sketcher + PartDesign tool library (~45 tools)
│   ├── celidusai_server.py          # HTTP server: job engine, agent loop, review + vision endpoints
│   ├── dfm.py                       # deterministic design-for-manufacturing rule engine
│   ├── memory.py                    # SQLite memory: patterns, acceptance stats, preferences
│   ├── measure.py                   # geometry measurement (runs inside FreeCAD via the driver)
│   ├── vision.py                    # photo/sketch → tool plan via OpenRouter vision LLM
│   ├── CelidusAI-OpenAI.FCMacro     # OpenAI edition
│   ├── CelidusAI-Anthropic.FCMacro  # Claude edition
│   ├── CelidusAI-MistralAI.FCMacro  # Mistral edition
│   ├── CelidusAI-OpenRouter.FCMacro # OpenRouter edition (no SDK needed)
│   ├── CelidusAI-Driver.FCMacro     # driver macro: executes tool calls + measures geometry
│   ├── CelidusAI-Test.FCMacro       # offline solid test (no API key)
│   ├── CelidusAI-FeatureTest.FCMacro# verifies the Sketcher/PartDesign feature library
│   └── CelidusAI-MeasureProbe.FCMacro# headless check of the measurement module
├── launcher/
│   └── index.html                   # web launcher: chat, design review panel, image upload
├── docs/superpowers/
│   ├── plans/                       # implementation plans (Sketcher/PartDesign, Design Reviewer)
│   └── specs/                       # design specs
├── examples/
│   └── example-prompts.md           # prompt ideas from simple to advanced
├── tests/
│   ├── smoke_test.py                # quick sanity checks (run outside FreeCAD)
│   ├── test_dfm.py, test_memory.py, test_server.py, test_vision.py
│   └── conftest.py                  # puts src/ on the import path for the tests
├── .env.example                     # template for src/.env
├── LICENSE
└── README.md
```

## 🔧 Troubleshooting

- **"No API key found for …"** — set the key as described above (env var,
  `~/.celidusai.json`, or `src/.env`).
- **"The 'openai' package is not installed"** — install the SDK into FreeCAD's Python
  (step 2 of Installation), or use the OpenRouter edition which needs no SDK.
- **`celidusai_core` not found when running the macro** — keep the whole `src/` folder
  together in your macro directory.
- **"The generated script failed"** — the full traceback is printed in the chat. You can
  copy the code block and fix it manually in the Python console.
- **Dock doesn't appear** — make sure you're in FreeCAD's GUI (not console-only mode).

## 📄 License

MIT — see [LICENSE](LICENSE). Created by Debabrata Das, founder of CelidusAI;
powered by FreeCAD, OpenAI, Claude, Mistral and OpenRouter.
