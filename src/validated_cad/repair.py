# -*- coding: utf-8 -*-
"""Failure repair loop (architecture section 6).

On validation failure the pipeline NEVER returns the broken model output. It
builds a structured failure report:

    {
      "requirement": "...",
      "expected": "...",
      "actual": "...",
      "error_type": "...",
      "suggested_repair": "..."
    }

and sends it back for a corrected CAD IR. In production that "regeneration" is
performed by the model (an LLM). This phase also ships a deterministic repair
backend that applies the repair to the IR directly from the failure report +
extracted requirements - so the loop is fully exercisable with no model at
all. Repair only ever mutates the IR record, then the whole chain re-runs
(IR validator -> compiler -> FreeCAD execution -> validators). Repairs that
cannot be expressed as an IR parameter change are declared unrepairable and
the record ends as VALIDATION_FAILED - success is never faked.
"""

from .tolerances import within


class FailureReport:
    """Structured, machine-readable list of validation failures."""

    def __init__(self, failures):
        self.failures = failures

    def to_dict(self):
        return [{
            "requirement": f.get("requirement"),
            "expected": f.get("expected"),
            "actual": f.get("actual"),
            "error_type": f.get("error_type"),
            "suggested_repair": f.get("suggested_repair"),
        } for f in self.failures]

    @property
    def empty(self):
        return not self.failures


def build_failure_report(ir_result, geometry_result, constraint_result,
                         requirements):
    """Convert the three validation stages into one failure report."""
    failures = []

    for issue in getattr(ir_result, "issues", []):
        itype = issue.get("error_type")
        if itype in ("unsupported_operation", "schema_violation",
                     "malformed_operation", "missing_operations"):
            failures.append({
                "requirement": "IR structural integrity",
                "expected": "valid, compiler-supported IR",
                "actual": itype,
                "error_type": itype,
                "suggested_repair": "regenerate IR with supported operations",
            })
        elif itype in ("missing_parameter", "invalid_parameter",
                       "impossible_dimension"):
            opi = issue.get("op_index")
            pkey = issue.get("parameter")
            req = next((r for r in requirements
                        if r.op_index == opi and r.param_key == pkey), None)
            if req is not None and req.op_index is not None:
                failures.append({
                    "requirement": req.name,
                    "expected": req.expected,
                    "actual": itype,
                    "error_type": itype,
                    "op_index": opi,
                    "parameter": pkey,
                    "suggested_repair": "set %s[%d].%s to %s"
                                       % (pkey, opi, pkey, req.expected),
                })
            else:
                failures.append({
                    "requirement": "IR parameter integrity",
                    "expected": "valid parameters",
                    "actual": itype,
                    "error_type": itype,
                    "suggested_repair": "regenerate IR with valid parameters",
                })

    if geometry_result is not None:
        for check in geometry_result.failures:
            req = check.requirement
            failures.append({
                "requirement": req.name,
                "expected": req.expected,
                "actual": check.actual,
                "error_type": check.error_type or "geometry_mismatch",
                "suggested_repair": "set %s to %s (parameter %r on operation %s)"
                                    % (req.name, req.expected,
                                       req.param_key, req.op_index),
            })

    if constraint_result is not None:
        for res in constraint_result.failures:
            failures.append({
                "requirement": res.name,
                "expected": "constraint satisfied",
                "actual": res.detail,
                "error_type": res.error_type or "engineering_constraint",
                "suggested_repair": "adjust geometry to satisfy %s" % res.name,
            })

    return FailureReport(failures)


# ---------------------------------------------------------------------------
# deterministic IR repair (the production LLM-repair path is the same API)
# ---------------------------------------------------------------------------

class RepairResult:
    def __init__(self, record, repaired, repaired_params, message):
        self.record = record
        self.repaired = repaired
        self.repaired_params = repaired_params  # [(op_idx, key, old, new)]
        self.message = message

    def to_dict(self):
        return {"repaired": self.repaired,
                "repaired_params": self.repaired_params,
                "message": self.message}


def _is_repairable(error_type):
    return error_type in ("dimension_mismatch", "radius_mismatch",
                          "hole_diameter_mismatch", "count_mismatch",
                          "position_mismatch", "volume_mismatch")


def _is_ir_repairable(error_type):
    return error_type in ("missing_parameter", "invalid_parameter",
                          "impossible_dimension")


def repair_ir(record, failure_report, requirements):
    """Deterministic patch: apply each repairable failure to the IR using the
    requirement it maps to. Returns RepairResult. Unrepairable failures are
    reported; the caller decides (the pipeline ends as VALIDATION_FAILED)."""
    import copy
    rec = copy.deepcopy(record)
    req_by_name = {}
    for r in requirements:
        req_by_name.setdefault(r.name, r)

    repaired_params = []
    repairable = 0
    unrepairable = []

    for f in failure_report.failures:
        etype = f["error_type"]
        if _is_ir_repairable(etype):
            opi, pkey, exp = f.get("op_index"), f.get("parameter"), \
                f.get("expected")
            ops = rec.get("operations") or []
            if opi is None or pkey is None or exp is None \
                    or opi >= len(ops):
                unrepairable.append(f)
                continue
            op = ops[opi]
            params = op.setdefault("parameters", {})
            old = params.get(pkey)
            if old is not None and abs(float(old) - float(exp)) < 1e-12:
                continue
            params[pkey] = exp
            repaired_params.append((opi, pkey, old, exp))
            repairable += 1
            continue
        if not _is_repairable(etype):
            unrepairable.append(f)
            continue
        req = req_by_name.get(f.get("requirement"))
        if req is None or req.op_index is None or req.param_key is None:
            unrepairable.append(f)
            continue
        ops = rec.get("operations") or []
        if req.op_index >= len(ops):
            unrepairable.append(f)
            continue
        op = ops[req.op_index]
        params = op.setdefault("parameters", {})
        if etype == "hole_diameter_mismatch":
            new_val = req.expected / 2.0
        elif etype == "count_mismatch" and req.param_key == "occurrences":
            new_val = int(round(req.expected))
        else:
            new_val = req.expected
        old = params.get(req.param_key)
        if old is not None and abs(float(old) - float(new_val)) < 1e-12:
            continue
        params[req.param_key] = new_val
        repaired_params.append((req.op_index, req.param_key, old, new_val))
        repairable += 1

    if not repairable:
        msg = ("no repairable parameter failures%s"
               % ("; unrepairable: %s" % ", ".join(
                   f["error_type"] for f in unrepairable)
                  if unrepairable else ""))
        return RepairResult(record, False, [], msg)

    return RepairResult(rec, True, repaired_params,
                        "patched %d parameter(s)%s"
                        % (repairable,
                           "; unrepairable: %s" % ", ".join(
                               f["error_type"] for f in unrepairable)
                           if unrepairable else ""))