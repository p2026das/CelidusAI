# data_sources/custom

**SOURCE D — additional CAD datasets added later.**

This folder is the extension point of the modular ingestion system. Each new
dataset gets its own subfolder plus a parser registered in
`scripts/parsers/__init__.py`:

```
data_sources/custom/
├── my_new_dataset/            # raw files of the new dataset
│   └── README.md              # provenance, license, extraction notes
└── README.md
```

To add a new source:

1. Drop the raw files under `data_sources/custom/<name>/`.
2. Write `scripts/parsers/<name>_parser.py` with a `parse(path) -> list[dict]`
   function whose dicts conform to `schemas/cad_schema.json`.
3. Register it in `scripts/parsers/__init__.py`'s `PARSERS` registry.

Constraints on every new parser:

- output must conform to `schemas/cad_schema.json`
- never invent values — use the literal string `"unknown"`
- keep provenance in `source.file` / `source.category` / `source.content_hash`
- log extraction failures, never silently drop them
