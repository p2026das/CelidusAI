# -*- coding: utf-8 -*-
"""Model backends (architecture section 8).

The pipeline is model-agnostic: a ModelBackend turns a user prompt into
structured CAD IR. No LLM ever emits FreeCAD Python.

Available backends in this phase (no training is started):

  * DeterministicGoldBackend  - returns the benchmark record's IR as-is.
    Proves the deterministic validation chain end-to-end (IR validity,
    compiler, real FreeCAD execution, geometry, engineering constraints).
  * FaultInjectionBackend     - deterministically corrupts a copy of the IR to
    simulate an imperfect model, so the repair loop is genuinely exercised
    (dimension / radius / missing-parameter / occurrence faults are
    repairable; injected unsupported operations are NOT and must end as
    VALIDATION_FAILED - never faked).
  * LLMBackend                - production hook for a real (QLoRA) model.
    Deliberately not implemented: starting expensive training is out of scope
    for this phase; wiring it up is a drop-in (implement generate_ir).

Each backend is a thin, testable object; the pipeline calls ``generate_ir``.
"""


class ModelBackend:
    def generate_ir(self, context):
        raise NotImplementedError


class DeterministicGoldBackend(ModelBackend):
    """Returns the provided (already correct) IR unchanged."""

    def __init__(self, record):
        self.record = record

    def generate_ir(self, context=None):
        return self.record


class LLMBackend(ModelBackend):
    """Production backend for a trained QLoRA model.

    Calls the fine-tuned CelidusAI model (via HuggingFace Inference API or
    Ollama) to generate CAD IR from a user instruction. The model was trained
    to output structured JSON matching the cad_schema.json format.

    Usage:
        backend = LLMBackend(endpoint="http://127.0.0.1:11434")
        ir = backend.generate_ir({"instruction": "create a phone case"})
    """

    def __init__(self, endpoint=None, model=None):
        import os
        self.endpoint = (
            endpoint
            or os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434")
        )
        self.model = (
            model
            or os.environ.get("CELIDUSAI_LOCAL_MODEL", "celidusai")
        )
        self._hf_token = os.environ.get("HF_API_TOKEN", "")
        self._hf_model = os.environ.get("CELIDUSAI_HF_MODEL", "")

    def generate_ir(self, context):
        """Generate CAD IR from a user instruction.

        context: dict with at least {"instruction": "..."}.
        Returns: dict matching cad_schema.json (part, parameters, operations).
        """
        import json
        import urllib.request
        import urllib.error

        instruction = context.get("instruction", "")
        system = (
            "You are CelidusAI, a CAD model generator. Given a plain-English "
            "description of a mechanical part, output a valid CAD IR as JSON. "
            "The IR must contain: part (name), parameters (dimensions in mm), "
            "and operations (ordered feature list). Output ONLY the JSON."
        )

        # Try Ollama first
        response_text = self._call_ollama(system, instruction)

        # Fallback to HuggingFace if Ollama not available
        if response_text is None and self._hf_model:
            response_text = self._call_huggingface(system, instruction)

        if response_text is None:
            raise RuntimeError(
                "LLMBackend: could not reach Ollama or HuggingFace. "
                "Ensure Ollama is running or set CELIDUSAI_HF_MODEL + "
                "HF_API_TOKEN in your environment.")

        # Parse the response as JSON
        return self._parse_ir(response_text)

    def _call_ollama(self, system, instruction):
        """Call Ollama's /api/chat endpoint."""
        import json
        import urllib.request
        import urllib.error

        payload = json.dumps({
            "model": self.model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": instruction},
            ],
            "stream": False,
            "options": {"temperature": 0.1, "num_predict": 4096},
        }).encode()

        url = self.endpoint.rstrip("/") + "/api/chat"
        try:
            req = urllib.request.Request(
                url, data=payload,
                headers={"Content-Type": "application/json"},
                method="POST")
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            return data.get("message", {}).get("content", "")
        except (urllib.error.URLError, urllib.error.HTTPError, OSError):
            return None

    def _call_huggingface(self, system, instruction):
        """Call HuggingFace Inference API."""
        import json
        import urllib.request
        import urllib.error

        prompt = (
            "<|im_start|>system\n" + system + "<|im_end|>\n"
            "<|im_start|>user\n" + instruction + "<|im_end|>\n"
            "<|im_start|>assistant\n"
        )
        payload = json.dumps({
            "inputs": prompt,
            "parameters": {
                "max_new_tokens": 4096,
                "temperature": 0.1,
                "do_sample": True,
                "return_full_text": False,
                "stop": ["<|im_end|>"],
            },
        }).encode()

        url = "https://api-inference.huggingface.co/models/" + self._hf_model
        try:
            req = urllib.request.Request(
                url, data=payload,
                headers={
                    "Authorization": "Bearer " + self._hf_token,
                    "Content-Type": "application/json",
                }, method="POST")
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if isinstance(data, list) and data:
                return data[0].get("generated_text", "")
            return data.get("generated_text", "")
        except (urllib.error.URLError, urllib.error.HTTPError, OSError):
            return None

    def _parse_ir(self, text):
        """Parse model output into a CAD IR dict."""
        import json
        import re

        text = text.strip()

        # Try direct JSON parse
        if text.startswith("{"):
            try:
                return json.loads(text)
            except json.JSONDecodeError:
                pass

        # Try extracting from code block
        m = re.search(r"```(?:json)?\s*\n?(.*?)\n?```", text, re.DOTALL)
        if m:
            try:
                return json.loads(m.group(1).strip())
            except json.JSONDecodeError:
                pass

        # Try finding a JSON object anywhere
        brace = text.find("{")
        if brace != -1:
            depth = 0
            for i in range(brace, len(text)):
                if text[i] == "{":
                    depth += 1
                elif text[i] == "}":
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(text[brace:i + 1])
                        except json.JSONDecodeError:
                            break

        raise ValueError("Could not parse CAD IR from model output: %s..."
                         % text[:200])


# ---------------------------------------------------------------------------
# deterministic fault injection (an honest stand-in for an imperfect model)
# ---------------------------------------------------------------------------

class FaultInjectionBackend(ModelBackend):
    """Corrupts the gold IR deterministically (seeded) to emulate an imperfect
    first attempt. `fault` selects the injected defect:

      dimension        scale one key dimension by `factor`
      swap_dims        swap two plate dimensions
      missing_param    drop a required parameter
      radius           change a hole/feature radius
      occurrences      change a pattern occurrence count
      unsupported_op   inject add_groove (NOT repairable - honest FAIL)
      none             return the IR unchanged (first-pass baseline)
    """

    def __init__(self, record, fault="none", factor=0.9, seed=0):
        import random
        self.record = record
        self.fault = fault
        self.factor = factor
        self.rng = random.Random(seed)

    def generate_ir(self, context=None):
        import copy
        rec = copy.deepcopy(self.record)
        ops = rec.setdefault("operations", [])
        if self.fault == "none":
            return rec
        if self.fault == "unsupported_op":
            ops.insert(1, {"type": "add_groove", "name": "Groove",
                           "parameters": {"angle": 360}})
            return rec

        geometry_ops = [o for o in ops
                        if o.get("type") not in ("cut", "common",
                                                 "common_many", "fuse",
                                                 "fuse_many")]
        if not geometry_ops:
            return rec

        if self.fault == "dimension":
            op = geometry_ops[0]
            p = op.setdefault("parameters", {})
            keys = [k for k in p if isinstance(p[k], (int, float))]
            if keys:
                key = keys[0]
                p[key] = p[key] * self.factor
        elif self.fault == "swap_dims":
            op = geometry_ops[0]
            p = op.setdefault("parameters", {})
            if "length" in p and "width" in p:
                p["length"], p["width"] = p["width"], p["length"]
        elif self.fault == "missing_param":
            op = geometry_ops[0]
            p = op.setdefault("parameters", {})
            keys = [k for k in ("width", "height", "radius")
                    if k in p and isinstance(p[k], (int, float))]
            if keys:
                del p[keys[0]]
        elif self.fault == "radius":
            for op in geometry_ops:
                p = op.setdefault("parameters", {})
                if isinstance(p.get("radius"), (int, float)):
                    p["radius"] = p["radius"] * self.factor
                    break
        elif self.fault == "occurrences":
            for op in geometry_ops:
                p = op.setdefault("parameters", {})
                if isinstance(p.get("occurrences"), (int, float)) \
                        and p["occurrences"] >= 3:
                    p["occurrences"] = p["occurrences"] - 1
                    break
        return rec


def backend_label(backend):
    if isinstance(backend, DeterministicGoldBackend):
        return "deterministic_gold"
    if isinstance(backend, FaultInjectionBackend):
        return "fault_injection:%s" % backend.fault
    return "llm"