# data_sources/build123d

**SOURCE C — build123d examples / tutorials.**

Put build123d Python scripts here (`.py`), one example per file. The parser
converts build123d operations into the shared CAD IR — it does **not** teach
the model build123d syntax.

```
data_sources/build123d/
├── example_01_box.py
├── example_02_holes.py
└── README.md
```

Ingestion:

```bash
python -m scripts.parsers.build123d_parser --dir data_sources/build123d --out data/raw/build123d.jsonl
```

The built-in `build123d_learning.KNOWLEDGE` (21 curated parametric concepts)
is also available as a seed; see `src/build123d_learning.py`.

Example mapping:

```python
Box(100, 60, 10)
```

becomes the IR operation:

```json
{ "type": "create_box", "parameters": { "length": 100, "width": 60, "height": 10 } }
```
