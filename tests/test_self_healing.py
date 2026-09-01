# -*- coding: utf-8 -*-
"""Tests for the self-healing learning loop (src/self_healing.py).

Exercises the full cycle: record outcomes -> mine patterns ->
generate proactive hints -> inject hints into a description.
"""

import json
import os
import tempfile

import pytest

from memory import Memory
from self_healing import (
    SelfHealingLearner,
    extract_keywords,
    ir_signature,
)


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

@pytest.fixture
def tmp_memory():
    d = tempfile.mkdtemp()
    mem = Memory(os.path.join(d, "mem.db"))
    yield mem
    mem.close()


@pytest.fixture
def learner(tmp_memory):
    return SelfHealingLearner(tmp_memory, min_occurrences=2)


# ---------------------------------------------------------------------------
# Pure-function tests
# ---------------------------------------------------------------------------

class TestExtractKeywords:
    def test_basic_extraction(self):
        kws = extract_keywords("flanged plate with bolt holes")
        assert "flanged" in kws
        assert "plate" in kws
        assert "bolt" in kws
        assert "holes" in kws

    def test_stop_words_removed(self):
        kws = extract_keywords("make a part with the design")
        assert "make" not in kws
        assert "part" not in kws
        assert "design" not in kws

    def test_empty_input(self):
        assert extract_keywords("") == []
        assert extract_keywords(None) == []

    def test_max_n(self):
        kws = extract_keywords("alpha beta gamma delta epsilon zeta eta theta", n=3)
        assert len(kws) == 3

    def test_dedup(self):
        kws = extract_keywords("flange flange flange plate plate")
        assert kws.count("flange") == 1
        assert kws.count("plate") == 1


class TestIrSignature:
    def test_basic(self):
        ir = {"operations": [
            {"name": "create_box"},
            {"name": "add_pocket"},
            {"name": "add_polar_pattern"},
        ]}
        assert ir_signature(ir) == "create_box|add_pocket|add_polar_pattern"

    def test_empty(self):
        assert ir_signature({"operations": []}) == "empty"
        assert ir_signature({}) == "empty"

    def test_tool_calls_fallback(self):
        ir = {"tool_calls": [{"name": "create_cylinder"}]}
        assert ir_signature(ir) == "create_cylinder"

    def test_non_dict(self):
        assert ir_signature("not a dict") == "not a dict"


# ---------------------------------------------------------------------------
# Outcome recording
# ---------------------------------------------------------------------------

class TestRecordOutcome:
    def test_pass_outcome(self, learner, tmp_memory):
        learner.record_outcome(
            instruction="flanged plate with bolt holes",
            ir={"operations": [{"name": "create_box"},
                               {"name": "add_pocket"}]},
            result={"final_status": "PASS"},
            tool_seq=["create_box", "add_pocket"],
        )
        outcomes = tmp_memory.get_recent_outcomes()
        assert len(outcomes) == 1
        assert outcomes[0]["status"] == "PASS"
        assert "flanged" in outcomes[0]["keywords"]
        assert outcomes[0]["ir_signature"] == "create_box|add_pocket"

    def test_fail_outcome_with_failure_types(self, learner, tmp_memory):
        learner.record_outcome(
            instruction="stepped shaft with bearing journal",
            ir={"operations": [{"name": "create_cylinder"}]},
            result={
                "final_status": "VALIDATION_FAILED",
                "failure_report": [
                    {"error_type": "dimension_mismatch"},
                    {"error_type": "missing_parameter"},
                ],
            },
            tool_seq=["create_cylinder"],
        )
        outcomes = tmp_memory.get_recent_outcomes()
        assert len(outcomes) == 1
        assert outcomes[0]["status"] == "VALIDATION_FAILED"
        assert "dimension_mismatch" in outcomes[0]["failure_types"]
        assert "missing_parameter" in outcomes[0]["failure_types"]

    def test_pipeline_result_object(self, learner, tmp_memory):
        """record_outcome accepts objects with a to_dict() method."""

        class FakeResult:
            def to_dict(self):
                return {"final_status": "PASS"}

        learner.record_outcome(
            instruction="simple box",
            ir={"operations": [{"name": "create_box"}]},
            result=FakeResult(),
        )
        outcomes = tmp_memory.get_recent_outcomes()
        assert outcomes[0]["status"] == "PASS"

    def test_dedup_failure_types(self, learner, tmp_memory):
        learner.record_outcome(
            instruction="gearbox housing",
            ir={"operations": [{"name": "create_box"}]},
            result={
                "final_status": "VALIDATION_FAILED",
                "failure_report": [
                    {"error_type": "dimension_mismatch"},
                    {"error_type": "dimension_mismatch"},
                    {"error_type": "missing_parameter"},
                ],
            },
        )
        outcomes = tmp_memory.get_recent_outcomes()
        # Same failure type should appear only once
        assert outcomes[0]["failure_types"].count("dimension_mismatch") == 1

    def test_repair_actions_recorded(self, learner, tmp_memory):
        learner.record_outcome(
            instruction="bracket with mounting holes",
            ir={"operations": [{"name": "create_box"}]},
            result={"final_status": "VALIDATION_FAILED",
                    "failure_report": [{"error_type": "dimension_mismatch"}]},
            repair_actions=[(0, "length", 50, 100)],
        )
        outcomes = tmp_memory.get_recent_outcomes()
        assert outcomes[0]["repair_actions"] == [[0, "length", 50, 100]]


# ---------------------------------------------------------------------------
# Pattern mining
# ---------------------------------------------------------------------------

class TestMinePatterns:
    def test_mine_finds_recurring_pattern(self, learner, tmp_memory):
        """Two failures with the same keyword + failure type trigger a
        pattern."""
        for _ in range(2):
            learner.record_outcome(
                instruction="flanged plate with bolt holes",
                ir={"operations": [{"name": "create_box"}]},
                result={
                    "final_status": "VALIDATION_FAILED",
                    "failure_report": [{"error_type": "missing_parameter"}],
                },
                repair_actions=[(0, "radius", None, 10)],
            )

        summary = learner.mine_patterns()
        assert summary["outcomes_scanned"] == 2
        assert summary["patterns_found"] >= 1

        patterns = tmp_memory.get_failure_patterns()
        assert any(p["keyword"] == "flanged"
                   and p["failure_type"] == "missing_parameter"
                   for p in patterns)

    def test_mine_skips_passes(self, learner, tmp_memory):
        learner.record_outcome(
            instruction="simple box",
            ir={"operations": [{"name": "create_box"}]},
            result={"final_status": "PASS"},
        )
        summary = learner.mine_patterns()
        assert summary["patterns_found"] == 0

    def test_single_failure_no_pattern(self, learner, tmp_memory):
        """One failure is not yet a pattern (min_occurrences=2)."""
        learner.record_outcome(
            instruction="unique widget",
            ir={"operations": [{"name": "create_box"}]},
            result={
                "final_status": "VALIDATION_FAILED",
                "failure_report": [{"error_type": "dimension_mismatch"}],
            },
        )
        summary = learner.mine_patterns()
        # Patterns exist in DB but below threshold (occurrence_count=1)
        patterns = tmp_memory.get_failure_patterns()
        assert len(patterns) >= 1
        assert all(p["occurrence_count"] == 1 for p in patterns)
        assert summary["patterns_above_threshold"] == 0

    def test_mine_with_repair_fix(self, learner, tmp_memory):
        for _ in range(2):
            learner.record_outcome(
                instruction="flanged plate",
                ir={"operations": [{"name": "create_box"}]},
                result={
                    "final_status": "VALIDATION_FAILED",
                    "failure_report": [{"error_type": "missing_parameter"}],
                },
                repair_actions=[(0, "radius", None, 10)],
            )
        learner.mine_patterns()
        patterns = tmp_memory.get_failure_patterns()
        matching = [p for p in patterns
                    if p["keyword"] == "flanged"
                    and p["failure_type"] == "missing_parameter"]
        assert matching
        assert "set radius=10" in matching[0]["suggested_fix"]


# ---------------------------------------------------------------------------
# Hint generation
# ---------------------------------------------------------------------------

class TestGenerateHints:
    def test_hint_created_above_threshold(self, learner, tmp_memory):
        for _ in range(3):
            learner.record_outcome(
                instruction="flanged plate with bolt holes",
                ir={"operations": [{"name": "create_box"}]},
                result={
                    "final_status": "VALIDATION_FAILED",
                    "failure_report": [{"error_type": "missing_parameter"}],
                },
                repair_actions=[(0, "radius", None, 10)],
            )
        learner.mine_patterns()
        result = learner.generate_hints()
        assert result["hints_created"] >= 1

        hints = tmp_memory.get_all_proactive_hints()
        assert any(h["keyword"] == "flanged" for h in hints)
        flange_hint = next(h for h in hints if h["keyword"] == "flanged")
        assert "missing_parameter" in flange_hint["failure_types"]
        assert "radius" in flange_hint["suggested_params"]

    def test_no_hint_below_threshold(self, learner, tmp_memory):
        learner.record_outcome(
            instruction="rare widget",
            ir={"operations": [{"name": "create_box"}]},
            result={
                "final_status": "VALIDATION_FAILED",
                "failure_report": [{"error_type": "tool_error"}],
            },
        )
        learner.mine_patterns()
        learner.generate_hints()
        assert tmp_memory.get_all_proactive_hints() == []

    def test_clear_old_hints_on_regenerate(self, learner, tmp_memory):
        # Create a hint using a single keyword
        for _ in range(2):
            learner.record_outcome(
                instruction="widget",
                ir={"operations": [{"name": "create_box"}]},
                result={
                    "final_status": "VALIDATION_FAILED",
                    "failure_report": [{"error_type": "error_a"}],
                },
            )
        learner.mine_patterns()
        learner.generate_hints()
        assert len(tmp_memory.get_all_proactive_hints()) == 1

        # Regenerate — old hints should be cleared and re-derived
        learner.generate_hints()
        hints = tmp_memory.get_all_proactive_hints()
        assert len(hints) == 1


# ---------------------------------------------------------------------------
# Proactive hint injection
# ---------------------------------------------------------------------------

class TestProactiveHints:
    def test_get_hints_matching_keywords(self, learner, tmp_memory):
        for _ in range(2):
            learner.record_outcome(
                instruction="flanged plate",
                ir={"operations": [{"name": "create_box"}]},
                result={
                    "final_status": "VALIDATION_FAILED",
                    "failure_report": [{"error_type": "missing_parameter"}],
                },
                repair_actions=[(0, "radius", None, 10)],
            )
        learner.mine_and_update()

        hints = learner.get_hints("flanged plate with holes")
        assert len(hints) >= 1
        assert "flanged" in hints[0]["keyword"].lower()

    def test_get_hints_no_match(self, learner, tmp_memory):
        for _ in range(2):
            learner.record_outcome(
                instruction="gearbox housing",
                ir={"operations": [{"name": "create_box"}]},
                result={
                    "final_status": "VALIDATION_FAILED",
                    "failure_report": [{"error_type": "error_a"}],
                },
            )
        learner.mine_and_update()

        hints = learner.get_hints("unrelated description about cats")
        assert hints == []

    def test_build_hint_text_empty(self, learner):
        text = learner.build_hint_text("something never seen before")
        assert text == ""

    def test_build_hint_text_with_hints(self, learner, tmp_memory):
        for _ in range(3):
            learner.record_outcome(
                instruction="flanged plate with bolt holes",
                ir={"operations": [{"name": "create_box"}]},
                result={
                    "final_status": "VALIDATION_FAILED",
                    "failure_report": [{"error_type": "missing_parameter"}],
                },
                repair_actions=[(0, "radius", None, 10),
                                (1, "occurrences", None, 6)],
            )
        learner.mine_and_update()

        text = learner.build_hint_text("flanged plate")
        assert "KNOWN PITFALLS" in text
        assert "flanged" in text
        assert "missing_parameter" in text
        assert "radius=10" in text

    def test_stem_tolerant_matching(self, learner, tmp_memory):
        """'flanged' in the hint should match 'flange' in the prompt."""
        for _ in range(2):
            learner.record_outcome(
                instruction="flanged plate",
                ir={"operations": [{"name": "create_box"}]},
                result={
                    "final_status": "VALIDATION_FAILED",
                    "failure_report": [{"error_type": "error_a"}],
                },
            )
        learner.mine_and_update()

        # 'flange' should match 'flanged' hint keyword
        hints = learner.get_hints("flange bracket")
        assert len(hints) >= 1


# ---------------------------------------------------------------------------
# Full mine_and_update cycle
# ---------------------------------------------------------------------------

class TestMineAndUpdate:
    def test_full_cycle(self, learner, tmp_memory):
        """Record outcomes -> mine_and_update -> hints appear."""
        for _ in range(3):
            learner.record_outcome(
                instruction="stepped shaft with bearing journal",
                ir={"operations": [{"name": "create_cylinder"},
                                   {"name": "create_cylinder"}]},
                result={
                    "final_status": "VALIDATION_FAILED",
                    "failure_report": [{"error_type": "dimension_mismatch"}],
                },
                repair_actions=[(0, "diameter", 20, 30)],
            )
        # A pass to ensure passes don't interfere
        learner.record_outcome(
            instruction="stepped shaft",
            ir={"operations": [{"name": "create_cylinder"}]},
            result={"final_status": "PASS"},
        )

        result = learner.mine_and_update()
        assert result["outcomes_scanned"] == 4
        assert result["patterns_above_threshold"] >= 1
        assert result["hints_created"] >= 1

        # Hint should now be injectable
        text = learner.build_hint_text("stepped shaft with journal")
        assert "KNOWN PITFALLS" in text
        assert "stepped" in text or "shaft" in text

    def test_idempotent_mining(self, learner, tmp_memory):
        """Running mine_and_update twice doesn't duplicate patterns."""
        for _ in range(2):
            learner.record_outcome(
                instruction="flanged plate",
                ir={"operations": [{"name": "create_box"}]},
                result={
                    "final_status": "VALIDATION_FAILED",
                    "failure_report": [{"error_type": "error_a"}],
                },
            )

        learner.mine_and_update()
        patterns_1 = tmp_memory.get_failure_patterns()

        learner.mine_and_update()
        patterns_2 = tmp_memory.get_failure_patterns()

        # Same patterns, same counts (re-mining increments counts though,
        # but the number of unique patterns should stay the same)
        assert len(patterns_1) == len(patterns_2)


# ---------------------------------------------------------------------------
# Status inspection
# ---------------------------------------------------------------------------

class TestStatus:
    def test_status_empty(self, learner):
        s = learner.status()
        assert s["total_outcomes"] == 0
        assert s["passes"] == 0
        assert s["fails"] == 0
        assert s["proactive_hints"] == 0

    def test_status_with_data(self, learner, tmp_memory):
        learner.record_outcome(
            instruction="box",
            ir={"operations": [{"name": "create_box"}]},
            result={"final_status": "PASS"},
        )
        learner.record_outcome(
            instruction="plate",
            ir={"operations": [{"name": "create_box"}]},
            result={
                "final_status": "VALIDATION_FAILED",
                "failure_report": [{"error_type": "error_a"}],
            },
        )
        s = learner.status()
        assert s["total_outcomes"] == 2
        assert s["passes"] == 1
        assert s["fails"] == 1
        assert s["pass_rate"] == 50.0


# ---------------------------------------------------------------------------
# Memory integration
# ---------------------------------------------------------------------------

class TestMemoryIntegration:
    def test_outcome_persists_across_connections(self):
        """Outcome recorded in one Memory instance is visible in another."""
        d = tempfile.mkdtemp()
        path = os.path.join(d, "mem.db")

        mem1 = Memory(path)
        learner1 = SelfHealingLearner(mem1, min_occurrences=2)
        learner1.record_outcome(
            instruction="flanged plate",
            ir={"operations": [{"name": "create_box"}]},
            result={"final_status": "PASS"},
        )
        mem1.close()

        mem2 = Memory(path)
        learner2 = SelfHealingLearner(mem2, min_occurrences=2)
        outcomes = mem2.get_recent_outcomes()
        assert len(outcomes) == 1
        assert outcomes[0]["instruction"] == "flanged plate"
        mem2.close()

    def test_all_new_tables_exist(self, tmp_memory):
        """The three new tables should be created on a fresh database."""
        import sqlite3
        # Force schema creation by calling a memory method
        tmp_memory.get_recent_outcomes()
        conn = sqlite3.connect(tmp_memory.path)
        cur = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "ORDER BY name")
        tables = {r[0] for r in cur.fetchall()}
        conn.close()
        assert "build_outcomes" in tables
        assert "failure_patterns" in tables
        assert "proactive_hints" in tables
