# CelidusAI — Makefile for common tasks
# Usage: `make test`, `make lint`, `make check`, `make freecad-validate`

PYTHON ?= python

.PHONY: install test lint typecheck check coverage freecad-validate smoke clean

install:
	pip install -e ".[test]"
	pip install jsonschema

test:
	pytest

lint:
	ruff check src/ generators/ scripts/ tests/

typecheck:
	mypy || true

check: lint typecheck test

coverage:
	pytest --cov-report=html

freecad-validate:
	$(FREECAD_PYTHON) scripts/freecad_validate_ops.py

clean:
	find . -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null; \
	rm -rf .pytest_cache htmlcov .coverage; \
	echo "cleaned"
