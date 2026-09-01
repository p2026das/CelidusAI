"""Shared pytest configuration for the CelidusAI test suite.

Path resolution (src/, scripts/, generators/) is handled by ``pythonpath``
in ``pyproject.toml`` — no manual ``sys.path`` manipulation needed here.

Provides:
  * ``freecad`` marker auto-skip when FreeCAD is unavailable
  * ``tmp_memory`` fixture for isolated SQLite memory stores
  * ``mock_completer`` fixture for agent-loop tests
"""
import os
import tempfile

import pytest


# --------------------------------------------------------------------------- #
# Markers
# --------------------------------------------------------------------------- #
def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "freecad: requires the FreeCAD Python interpreter (skipped on system Python)",
    )


def pytest_collection_modifyitems(items):
    """Auto-skip tests marked ``freecad`` when FreeCAD is not importable."""
    try:
        import FreeCAD  # noqa: F401
        freecad_available = True
    except ImportError:
        freecad_available = False

    skip_freecad = pytest.mark.skip(
        reason="FreeCAD not available on this interpreter"
    )
    for item in items:
        if "freecad" in item.keywords and not freecad_available:
            item.add_marker(skip_freecad)


# --------------------------------------------------------------------------- #
# Fixtures
# --------------------------------------------------------------------------- #
@pytest.fixture
def tmp_memory():
    """Yield a fresh ``Memory`` backed by a temp SQLite db, cleaned up after."""
    from memory import Memory

    d = tempfile.mkdtemp()
    mem = Memory(os.path.join(d, "mem.db"))
    yield mem
    mem.close()


@pytest.fixture
def tmp_memory_path():
    """Yield (Memory, dir) for tests that need the directory too."""
    from memory import Memory

    d = tempfile.mkdtemp()
    path = os.path.join(d, "mem.db")
    yield Memory(path), d
    # Memory is closed by the fixture user; just clean temp dir
