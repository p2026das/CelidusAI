# -*- coding: utf-8 -*-
"""Self-healing learning loop for CelidusAI.

The system learns from **every** build outcome — successes AND failures — and
feeds the accumulated knowledge back into future generations as proactive
hints.  This creates a self-improving cycle:

    User description
        |
        v
    [proactive_hints]  <--- mined from accumulated (description -> failure) data
        |  (injects "KNOWN PITFALLS" + suggested params into the system prompt)
        v
    LLM / generator  ->  IR
        |
        v
    [validated-CAD pipeline]  ->  PASS / FAIL + failure_report
        |
        v
    [record_outcome]  ->  stores outcome in memory (both pass and fail)
        |  (periodically, or every N builds)
        v
    [mine_and_update]  ->  extracts recurring failure patterns
        |  ->  generates proactive hints for matching keywords
        v
    [proactive_hints]  <---  updated with new knowledge

Day by day the system gets better: descriptions that repeatedly cause the same
failure type accumulate enough evidence to trigger a proactive hint, so the
model avoids the mistake *before* it happens.  This is "self-healing" in the
sense that the system detects its own recurring weaknesses and proactively
patches its generation context.

Pure stdlib (relies only on memory.Memory + the validated-CAD pipeline's
structured failure reports) so it runs on system Python without FreeCAD.
"""

import json
import re
from collections import Counter, defaultdict

# Reuse the stop-word set from memory so keyword extraction is consistent.
from memory import _STOP

# Minimum occurrences before a failure pattern becomes a proactive hint.
# Below this threshold the failure might be a one-off, not a pattern.
MIN_PATTERN_OCCURRENCES = 2

# Maximum number of proactive hints to inject into a single system prompt.
MAX_HINTS_PER_PROMPT = 5


def extract_keywords(text, n=10):
    """Extract distinctive keywords from a description for pattern matching.

    Mirrors celidusai_learn.keywords_from_text but with a larger stop-word
    set (engineering terms like 'plate', 'block' are kept because they
    carry design intent) and a higher cap (10 vs 5).
    """
    words = [w for w in re.findall(r"[a-z]+", (text or "").lower())
             if len(w) > 2 and w not in _STOP]
    seen, out = set(), []
    for w in words:
        if w not in seen:
            seen.add(w)
            out.append(w)
        if len(out) >= n:
            break
    return out


def ir_signature(ir):
    """Generate a compact signature from an IR record's operations.

    e.g.  [{"name": "create_box", ...}, {"name": "add_pocket", ...}]
          ->  "create_box|add_pocket"

    This is used to detect recurring design patterns (same operation sequence
    across different descriptions) and to de-duplicate outcomes.
    """
    if not isinstance(ir, dict):
        return str(ir)
    ops = ir.get("operations") or ir.get("tool_calls") or []
    names = [op.get("name", "?") for op in ops if isinstance(op, dict)]
    return "|".join(names) if names else "empty"


class SelfHealingLearner:
    """Orchestrates the self-healing feedback loop.

    Usage from the server:

        learner = SelfHealingLearner(memory)

        # Before generation — inject proactive hints:
        hints = learner.build_hint_text(job.prompt)
        system_prompt += hints

        # After the pipeline runs — record the outcome:
        learner.record_outcome(
            instruction=job.prompt,
            ir=record,
            result=pipeline_result,
            repair_actions=repair_actions,
            tool_seq=tool_names,
            measured_summary=measured,
        )

        # Periodically (e.g. every 10 builds) — mine and update hints:
        if build_count % 10 == 0:
            learner.mine_and_update()
    """

    def __init__(self, memory, min_occurrences=MIN_PATTERN_OCCURRENCES):
        self.memory = memory
        self.min_occurrences = min_occurrences

    # ------------------------------------------------------------------
    # Recording outcomes (called after every build, pass or fail)
    # ------------------------------------------------------------------

    def record_outcome(self, instruction, ir, result,
                       repair_actions=None, tool_seq=None,
                       measured_summary=None):
        """Record one build outcome for later pattern mining.

        Parameters
        ----------
        instruction : str
            The user's natural-language description.
        ir : dict
            The IR record that was generated (operations, part, parameters).
        result : PipelineResult or dict
            The validated-CAD pipeline result (or a dict with final_status
            and failure_report).
        repair_actions : list, optional
            [(op_idx, key, old_value, new_value)] — what the repair loop
            actually changed.  Empty list if no repairs were needed.
        tool_seq : list, optional
            [tool_name, ...] — the tool call sequence (for design-pattern
            mining).
        measured_summary : dict, optional
            Key measured geometry values (bounding box, volume, etc.).
        """
        # Normalize the result into a common dict shape.
        if hasattr(result, "to_dict"):
            rdict = result.to_dict()
        elif isinstance(result, dict):
            rdict = result
        else:
            rdict = {"final_status": str(result)}

        status = rdict.get("final_status", "UNKNOWN")
        failure_report = rdict.get("failure_report") or []

        # Extract failure types from the structured failure report.
        failure_types = []
        for f in failure_report:
            etype = f.get("error_type") if isinstance(f, dict) else str(f)
            if etype:
                failure_types.append(etype)

        # De-duplicate failure types (same type may appear multiple times).
        failure_types = list(set(failure_types))

        keywords = extract_keywords(instruction)
        sig = ir_signature(ir) if isinstance(ir, dict) else str(ir)

        self.memory.record_outcome(
            instruction=instruction,
            ir_signature=sig,
            status=status,
            failure_types=failure_types,
            repair_actions=repair_actions or [],
            tool_seq=tool_seq or [],
            keywords=keywords,
            measured_summary=measured_summary or {},
        )

    # ------------------------------------------------------------------
    # Pattern mining (called periodically to extract knowledge)
    # ------------------------------------------------------------------

    def mine_patterns(self):
        """Scan accumulated build outcomes and record recurring failure
        patterns as (keyword, failure_type) pairs.

        Returns a summary dict: {"outcomes_scanned", "patterns_found",
        "patterns_above_threshold"}.
        """
        outcomes = self.memory.get_recent_outcomes(limit=1000)
        patterns_found = 0

        for outcome in outcomes:
            if outcome["status"] == "PASS":
                continue  # Only learn from failures
            keywords = outcome.get("keywords") or []
            failure_types = outcome.get("failure_types") or []
            repair_actions = outcome.get("repair_actions") or []

            # Build a suggested_fix string from the repair actions.
            fixes = []
            for ra in repair_actions:
                if isinstance(ra, (list, tuple)) and len(ra) >= 4:
                    op_idx, key, old_val, new_val = ra[0], ra[1], ra[2], ra[3]
                    fixes.append("set %s=%s" % (key, new_val))
            suggested_fix = "; ".join(fixes) if fixes else ""

            for kw in keywords:
                for ftype in failure_types:
                    self.memory.upsert_failure_pattern(
                        kw, ftype, suggested_fix)
                    patterns_found += 1

        # Count how many patterns are above the proactive-hint threshold.
        all_patterns = self.memory.get_failure_patterns()
        above = [p for p in all_patterns
                 if p["occurrence_count"] >= self.min_occurrences]

        return {
            "outcomes_scanned": len(outcomes),
            "patterns_found": patterns_found,
            "patterns_above_threshold": len(above),
        }

    def _aggregate_suggested_params(self, outcomes, keyword):
        """From all failed outcomes containing `keyword`, collect the most
        common parameter corrections across repair actions.

        Returns {param_key: {"value": most_common_value, "count": N}}.
        """
        param_values = defaultdict(Counter)  # key -> Counter(value -> count)
        for o in outcomes:
            if o["status"] == "PASS":
                continue
            if keyword not in (o.get("keywords") or []):
                continue
            for ra in o.get("repair_actions") or []:
                if isinstance(ra, (list, tuple)) and len(ra) >= 4:
                    key, new_val = ra[1], ra[3]
                    param_values[key][new_val] += 1

        result = {}
        for key, counter in param_values.items():
            if counter:
                best_val, count = counter.most_common(1)[0]
                result[key] = {"value": best_val, "count": count}
        return result

    def generate_hints(self):
        """From the mined failure patterns, generate proactive hints and
        store them (replacing any existing ones).

        A hint is created for each keyword whose most frequent failure type
        has occurrence_count >= self.min_occurrences.
        """
        self.memory.clear_proactive_hints()

        patterns = self.memory.get_failure_patterns()
        outcomes = self.memory.get_recent_outcomes(limit=1000)

        # Group patterns by keyword.
        by_keyword = defaultdict(list)
        for p in patterns:
            if p["occurrence_count"] >= self.min_occurrences:
                by_keyword[p["keyword"]].append(p)

        hints_created = 0
        for keyword, kpatterns in by_keyword.items():
            # Sort by occurrence_count descending.
            kpatterns.sort(key=lambda p: -p["occurrence_count"])
            total_occurrences = sum(p["occurrence_count"] for p in kpatterns)

            # Build the pitfall text.
            parts = []
            failure_types = []
            for p in kpatterns[:3]:  # top 3 failure types per keyword
                ftype = p["failure_type"]
                count = p["occurrence_count"]
                fix = p["suggested_fix"]
                failure_types.append(ftype)
                if fix:
                    parts.append("%s (%dx, fix: %s)" % (ftype, count, fix))
                else:
                    parts.append("%s (%dx)" % (ftype, count))

            pitfall_text = "When building '%s', watch for: %s" % (
                keyword, "; ".join(parts))

            # Aggregate suggested parameters from repair actions.
            suggested_params = self._aggregate_suggested_params(
                outcomes, keyword)

            self.memory.set_proactive_hint(
                keyword=keyword,
                pitfall_text=pitfall_text,
                suggested_params=suggested_params,
                failure_types=failure_types,
                occurrence_count=total_occurrences,
            )
            hints_created += 1

        return {"hints_created": hints_created}

    def mine_and_update(self):
        """Full mining cycle: mine patterns -> generate hints.

        Call this periodically (e.g. every N builds, or on server startup)
        to refresh the proactive hint store from accumulated outcome data.

        Returns a combined summary dict.
        """
        mining = self.mine_patterns()
        hinting = self.generate_hints()
        return {
            "outcomes_scanned": mining["outcomes_scanned"],
            "patterns_found": mining["patterns_found"],
            "patterns_above_threshold": mining["patterns_above_threshold"],
            "hints_created": hinting["hints_created"],
        }

    # ------------------------------------------------------------------
    # Proactive hint injection (called before generation)
    # ------------------------------------------------------------------

    def get_hints(self, instruction):
        """Return proactive hints matching the given instruction's keywords.

        Returns a list of hint dicts (from memory.get_proactive_hints).
        """
        keywords = extract_keywords(instruction)
        return self.memory.get_proactive_hints(keywords)

    def build_hint_text(self, instruction):
        """Format proactive hints as text for injection into the system
        prompt.

        Returns an empty string if no hints match (so it's safe to always
        append this to the system prompt).
        """
        hints = self.get_hints(instruction)
        if not hints:
            return ""

        lines = ["\n\nKNOWN PITFALLS FOR THIS DESCRIPTION:"]
        for h in hints[:MAX_HINTS_PER_PROMPT]:
            lines.append("- %s" % h["pitfall_text"])
            if h.get("suggested_params"):
                params = h["suggested_params"]
                param_strs = ["%s=%s" % (k, v["value"])
                              for k, v in params.items()]
                if param_strs:
                    lines.append("  Suggested parameters: %s"
                                 % ", ".join(param_strs))
        lines.append(
            "(These are learned from past failures. Proactively apply the "
            "suggested fixes to avoid repeating the same mistakes.)\n")
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Inspection / debugging
    # ------------------------------------------------------------------

    def status(self):
        """Return a summary of the self-healing system's current state."""
        outcomes = self.memory.get_recent_outcomes(limit=10000)
        passes = sum(1 for o in outcomes if o["status"] == "PASS")
        fails = sum(1 for o in outcomes
                    if o["status"] not in ("PASS", "PASS_NO_EXPORT"))
        patterns = self.memory.get_failure_patterns()
        hints = self.memory.get_all_proactive_hints()
        return {
            "total_outcomes": len(outcomes),
            "passes": passes,
            "fails": fails,
            "pass_rate": (passes / len(outcomes) * 100) if outcomes else 0,
            "failure_patterns": len(patterns),
            "proactive_hints": len(hints),
            "min_occurrences_threshold": self.min_occurrences,
        }
