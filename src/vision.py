# -*- coding: utf-8 -*-
"""Extract a CAD build plan from a photo/sketch via a vision LLM on
OpenRouter. Pure stdlib; the API key comes from OPENROUTER_API_KEY
(loaded from src/.env by the server)."""

import json
import os
import urllib.request

OPENROUTER_API_URL = os.environ.get(
    "OPENROUTER_API_URL", "https://openrouter.ai/api/v1/chat/completions")
VISION_MODEL = os.environ.get("CELIDUSAI_VISION_MODEL",
                              "qwen/qwen-2.5-vl-72b-instruct")


class VisionError(Exception):
    pass


def design_plan(image_b64, system, tools):
    key = os.environ.get("OPENROUTER_API_KEY")
    if not key:
        raise VisionError(
            "Vision mode needs an OpenRouter key (set OPENROUTER_API_KEY in "
            "src/.env). Describe the part in words instead.")
    instruction = (
        "Look at this photo or sketch of a machined part and plan how to "
        "build it with the provided FreeCAD tools. Return ONLY a JSON object "
        "with two keys: 'text' (a one-line description) and 'tool_calls' (a "
        "list of {name, arguments} using exactly these tool names and "
        "millimetre arguments):\n%s" % json.dumps(tools))
    payload = {
        "model": VISION_MODEL,
        "messages": [{
            "role": "user",
            "content": [
                {"type": "image_url",
                 "image_url": {"url": "data:image/png;base64," + image_b64}},
                {"type": "text", "text": instruction},
            ],
        }],
        "temperature": 0,
    }
    req = urllib.request.Request(
        OPENROUTER_API_URL,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + key},
        method="POST")
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise VisionError("vision call failed: %s" % exc) from None
    content = (body.get("choices") or [{}])[0].get("message", {}).get("content")
    if not content:
        raise VisionError("vision model returned no plan.")
    # Strip fences if the model wrapped the JSON.
    cleaned = content.strip()
    if cleaned.startswith("```"):
        cleaned = cleaned.split("\n", 1)[1]
        cleaned = cleaned.rsplit("```", 1)[0].strip()
    try:
        plan = json.loads(cleaned)
    except Exception as exc:  # noqa: BLE001
        raise VisionError("vision plan was not valid JSON: %s" % exc) from None
    calls = []
    for c in plan.get("tool_calls") or []:
        args = c.get("arguments") or {}
        if isinstance(args, str):
            try:
                args = json.loads(args)
            except Exception:  # noqa: BLE001
                args = {}
        calls.append({"name": c.get("name"), "arguments": args})
    return {"text": plan.get("text") or "Extracted from image.",
            "tool_calls": calls}