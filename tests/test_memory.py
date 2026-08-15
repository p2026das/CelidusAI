import os
import tempfile

from memory import Memory


def _mem():
    d = tempfile.mkdtemp()
    return Memory(os.path.join(d, "mem.db")), d


def test_pattern_upsert_and_match():
    m, _ = _mem()
    sig = '["Pad:rect:100-200","Pocket:through"]'
    m.upsert_pattern(sig, "flanged plate", '{"length":150}', "thin wall")
    hit = m.match_pattern(sig)
    assert hit is not None
    assert hit["name"] == "flanged plate"
    assert hit["times_seen"] == 1
    m.upsert_pattern(sig, "flanged plate", '{"length":150}', "thin wall")
    assert m.match_pattern(sig)["times_seen"] == 2
    assert m.match_pattern('["Sphere"]') is None
    m.close()


def test_acceptance_ranking():
    m, _ = _mem()
    for _ in range(3):
        m.record_decision("THIN_WALL", "thin_wall", "fixed")
    for _ in range(1):
        m.record_decision("THIN_WALL", "thin_wall", "ignored")
    m.record_decision("DRAFT", "draft", "ignored")
    m.record_decision("DRAFT", "draft", "approved")
    assert m.fix_rate("THIN_WALL") == 0.75
    assert m.fix_rate("DRAFT") == 0.0
    m.close()


def test_preferences():
    m, _ = _mem()
    assert m.get_preference("default_min_wall") is None
    m.set_preference("default_min_wall", 4.0, "fix:THIN_WALL")
    assert m.get_preference("default_min_wall") == 4.0
    m.set_preference("default_min_wall", 5.0, "fix:THIN_WALL")
    assert m.get_preference("default_min_wall") == 5.0
    m.close()