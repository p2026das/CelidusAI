# -*- coding: utf-8 -*-
"""Validated CAD pipeline orchestrator (architecture 1-7, 9).

The full chain, in order, per attempt:

    USER PROMPT
      -> ModelBackend.generate_ir()          (LLM output, structured IR only)
      -> IR validator                        (schema + semantic gate)
      -> deterministic compiler              (IR -> FreeCAD Python)
      -> real FreeCAD execution              (headless)
      -> geometry validator                  (requirements vs measured)
      -> engineering constraint validator
      -> PASS / FAIL

On FAIL a structured failure report is built and the IR is repaired, then the
whole chain re-runs (compile -> execute -> validate) until PASS or
``max_repair_attempts`` is reached.

HARD RULES
  * only compiler-emitted Python is ever executed - never LLM text
  * PASS is only returned when every IR / geometry / engineering check passes
    within the configured tolerances; everything else is VALIDATION_FAILED
  * unverified requirements are reported, never silently passed
  * on PASS the final .FCStd is exported (the only code path that produces one)
"""

import os
import time

from . import tolerances as tolmod
from .tolerances import ToleranceConfig
from .requirements import extract_requirements
from .ir_validator import validate_ir
from .compiler import compile_ir
from .executor import execute_and_measure
from .geometry_validator import GeometryValidator
from .constraints import ConstraintValidator
from .repair import build_failure_report, repair_ir


class AttemptResult:
    def __init__(self, attempt):
        self.attempt = attempt
        self.ir_valid = False
        self.ir_issues = []
        self.compiled = False
        self.compile_error_type = None
        self.executed = False
        self.execution_error_type = None
        self.geometry_passed = False
        self.geometry_checks = []
        self.constraints_passed = False
        self.constraint_results = []
        self.unverified = 0
        self.passed = False

    def to_dict(self):
        return {
            "attempt": self.attempt,
            "ir_valid": self.ir_valid,
            "ir_issues": self.ir_issues,
            "compiled": self.compiled,
            "compile_error_type": self.compile_error_type,
            "executed": self.executed,
            "execution_error_type": self.execution_error_type,
            "geometry_passed": self.geometry_passed,
            "geometry_checks": self.geometry_checks,
            "constraints_passed": self.constraints_passed,
            "constraint_results": self.constraint_results,
            "unverified": self.unverified,
            "passed": self.passed,
        }


class PipelineResult:
    def __init__(self):
        self.final_status = "VALIDATION_FAILED"
        self.first_pass = False
        self.attempts = []
        self.repair_attempts = 0
        self.failure_report = None
        self.exported_path = None
        self.error_type = None
        self.elapsed_s = 0.0

    def to_dict(self):
        return {
            "final_status": self.final_status,
            "first_pass": self.first_pass,
            "repair_attempts": self.repair_attempts,
            "failure_report": self.failure_report,
            "exported_path": self.exported_path,
            "error_type": self.error_type,
            "attempts": [a.to_dict() for a in self.attempts],
            "elapsed_s": self.elapsed_s,
        }


class ValidatedCadPipeline:
    def __init__(self, tolerances=None, executor=execute_and_measure,
                 export_dir=None, max_repair_attempts=3):
        self.tol = tolerances or ToleranceConfig()
        self.executor = executor
        self.export_dir = export_dir
        self.max_repair_attempts = max_repair_attempts

    # -- main entry -----------------------------------------------------
    def run(self, instruction, record, ground_truth_parameters=None,
            ground_truth_ops=None, export=True, export_label=None):
        """Run the full chain. `record` is the model's IR output.
        Requirements are extracted from the user prompt + the ground-truth
        design parameters when provided (benchmark evaluation); the
        requirement->IR mapping uses the ground-truth operations when given
        (so a model that omitted a parameter is still repairable), otherwise
        the model's own operations. `export_label` (default: the IR's part
        name) names the exported .FCStd so concurrent configurations do not
        overwrite each other."""
        started = time.time()
        result = PipelineResult()
        self._export_label = export_label or record.get("part") or "part"

        mapping_ops = ground_truth_ops or record.get("operations") or []
        requirements, _ = extract_requirements({
            "instruction": instruction,
            "parameters": ground_truth_parameters
            if ground_truth_parameters is not None else {},
            "operations": mapping_ops,
        })

        current = record
        for attempt in range(1, self.max_repair_attempts + 1):
            att = AttemptResult(attempt)
            result.attempts.append(att)
            stage = self._run_attempt(att, current, requirements, result)
            if stage == "pass":
                result.final_status = "PASS"
                result.first_pass = attempt == 1
                if attempt == 1:
                    result.error_type = None
                break
            if stage == "export_failed":
                result.final_status = "PASS_NO_EXPORT"
                result.first_pass = attempt == 1
                break
            if stage == "unrepairable":
                result.final_status = "VALIDATION_FAILED"
                result.error_type = "unrepairable"
                break

            # repairable failure: build report, patch IR, re-run
            result.repair_attempts = attempt
            report = build_failure_report(
                _ir_result_of(att), _geom_result_of(att),
                _constraint_result_of(att), requirements)
            result.failure_report = report.to_dict()
            patched = repair_ir(current, report, requirements)
            if not patched.repaired:
                result.final_status = "VALIDATION_FAILED"
                result.error_type = "unrepairable"
                result.error_detail = patched.message
                break
            current = patched.record

        if result.final_status == "VALIDATION_FAILED" and not \
                result.attempts[-1].passed:
            result.error_type = result.error_type or \
                result.attempts[-1].execution_error_type or "geometry_failure"

        result.elapsed_s = time.time() - started
        return result

    # -- one attempt ----------------------------------------------------
    def _run_attempt(self, att, record, requirements, result):
        # 1. IR validation (never executes anything)
        ir = validate_ir(record)
        att.ir_valid = ir.valid
        att.ir_issues = ir.issues
        att._ir = ir
        if not ir.valid:
            # structural IR failure may still be repairable (a missing or
            # impossible parameter); the repair loop decides. Unsupported
            # ops produce an unrepairable failure and end as FAIL.
            return "repairable"

        # 2. deterministic compile
        comp = compile_ir(record)
        att.compiled = comp.ok
        att.compile_error_type = comp.error_type
        if not comp.ok:
            return "unrepairable"  # unsupported ops cannot be auto-repaired
        att._code = comp.code

        # 3. real FreeCAD execution
        export_path = None
        if self.export_dir and result.exported_path is None:
            os.makedirs(self.export_dir, exist_ok=True)
            export_path = os.path.join(
                self.export_dir,
                "%s.FCStd" % (getattr(self, "_export_label", None)
                              or record.get("part") or "part"))
        execr = self.executor(comp.code, export_path=export_path)
        att.executed = execr.ok
        att.execution_error_type = execr.error_type
        if not execr.ok:
            att._execution = execr
            return "unrepairable"  # deterministic: re-running fails identically
        att._execution = execr

        # 4. geometry validation vs requirements (+ recorded expected)
        geom = GeometryValidator(self.tol, record).validate(
            requirements, execr.measured,
            record.get("expected_geometry"))
        att.geometry_checks = [c.to_dict() for c in geom.checks]
        att.geometry_passed = geom.all_passed
        att.unverified = len(geom.unverified)
        att._geom = geom

        # 5. engineering constraints
        cons = ConstraintValidator(self.tol, record).validate(
            execr.measured, requirements)
        att.constraint_results = [c.to_dict() for c in cons.results]
        att.constraints_passed = cons.all_passed
        att._cons = cons

        # 6. PASS / FAIL gate
        att.passed = att.geometry_passed and att.constraints_passed
        if att.passed:
            if export_path:
                try:
                    execr.doc.saveAs(export_path)
                    execr.exported_path = export_path
                    result.exported_path = export_path
                except Exception as exc:  # noqa: BLE001
                    execr.message = "geometry OK but FCStd export failed: " \
                                    "%s" % str(exc)
                    result.exported_path = None
                    return "export_failed"
            return "pass"
        return "repairable"

    # -- error detail helpers -------------------------------------------
    def error_detail(self, result):
        return getattr(result, "error_detail", None)


def _ir_result_of(att):
    return getattr(att, "_ir", None)


def _geom_result_of(att):
    return getattr(att, "_geom", None)


def _constraint_result_of(att):
    return getattr(att, "_cons", None)