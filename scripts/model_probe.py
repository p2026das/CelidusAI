# -*- coding: utf-8 -*-
"""Probe every configured LLM provider/model with the same CAD tool-call test.

Usage:  python scripts/model_probe.py
Reports, per model: HTTP result, latency, whether a complete tool-call plan
came back, and whether the plan includes the requested hole.

Keys are read from src/.env (loaded manually, stdlib only).
"""

import concurrent.futures
import json
import os
import re
import time
import urllib.request

_HERE = os.path.dirname(os.path.abspath(__file__))
_ENV_PATH = os.path.join(_HERE, "..", "src", ".env")


def load_env():
    env = {}
    try:
        with open(_ENV_PATH, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if line and not line.startswith("#") and "=" in line:
                    k, v = line.split("=", 1)
                    env[k.strip()] = v.strip()
    except OSError:
        pass
    return env


ENV = dict(load_env())
ENV.update({k: v for k, v in os.environ.items() if v})

TOOLS = [
    {"type": "function", "function": {
        "name": "create_box", "description": "Create a box solid",
        "parameters": {"type": "object", "properties": {
            "length": {"type": "number"}, "width": {"type": "number"},
            "height": {"type": "number"}},
            "required": ["length", "width", "height"]}}},
    {"type": "function", "function": {
        "name": "create_cylinder", "description": "Create a cylinder (also as hole cutter)",
        "parameters": {"type": "object", "properties": {
            "radius": {"type": "number"}, "height": {"type": "number"}},
            "required": ["radius", "height"]}}},
    {"type": "function", "function": {
        "name": "cut", "description": "Cut tool solid from base",
        "parameters": {"type": "object", "properties": {
            "base": {"type": "string"}, "tool": {"type": "string"}},
            "required": ["base", "tool"]}}},
    {"type": "function", "function": {
        "name": "add_hole", "description": "Drill a through hole",
        "parameters": {"type": "object", "properties": {
            "diameter": {"type": "number"}},
            "required": ["diameter"]}}},
]
SYSTEM = ("You are a CAD planning agent. Emit a COMPLETE tool-call plan "
          "producing solid geometry, including every requested feature.")
PROMPT = "A 100x50x15 mm plate with a 12 mm hole in the center."
HOLE_RE = re.compile(r"(create_cylinder|add_hole|sketch_circle|cut|pocket)", re.I)


def post(url, key, payload, extra_headers=None):
    # codecraftapi.com (and some CDNs) reset connections from the default
    # "Python-urllib" User-Agent - send a normal client UA everywhere.
    headers = {"Content-Type": "application/json",
               "Authorization": "Bearer " + key,
               "User-Agent": "celidusai-probe/1.0"}
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(
        url, data=json.dumps(payload).encode("utf-8"),
        headers=headers, method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=90) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return time.time() - t0, resp.status, body, None
    except urllib.error.HTTPError as e:
        try:
            body = json.loads(e.read().decode("utf-8"))
        except Exception:
            body = {}
        return time.time() - t0, e.code, body, str(e)[:120]
    except Exception as e:
        return time.time() - t0, None, {}, "%s: %s" % (type(e).__name__, e)


def probe_openai_compat(label, url, key, model, extra_headers=None,
                        extra_payload=None):
    payload = {
        "model": model,
        "messages": [{"role": "system", "content": SYSTEM},
                     {"role": "user", "content": PROMPT}],
        "tools": TOOLS, "tool_choice": "auto", "max_tokens": 700,
    }
    if extra_payload:
        payload.update(extra_payload)
    dt, status, body, err = post(url, key, payload, extra_headers)
    out = {"provider_model": label, "status": status, "secs": round(dt, 1),
           "plan": None, "hole": False, "note": ""}
    if err and not body:
        out["note"] = err
        return out
    if status != 200:
        out["note"] = str(body.get("error", body))[:110]
        return out
    msg = (body.get("choices") or [{}])[0].get("message", {})
    calls = msg.get("tool_calls") or []
    names = []
    for c in calls:
        fn = (c.get("function") or {}).get("name")
        if fn:
            names.append(fn)
    if calls:
        joined = " ".join(names)
        out["plan"] = " ".join(n for n in names)[:70]
        out["hole"] = bool(HOLE_RE.search(joined)) and (
            "create_cylinder" in names or "add_hole" in names
            or "sketch_circle" in names) and "cut" in names or "add_hole" in names
    else:
        content = (msg.get("content") or "").strip()
        out["note"] = ("empty response" if not content
                       else "no tool calls: " + content[:60])
    return out


def probe_gemini(label, model):
    url = ("https://generativelanguage.googleapis.com/v1beta/models/"
           + model + ":generateContent")
    decls = []
    for t in TOOLS:
        f = t["function"]
        decls.append({"name": f["name"], "description": f["description"],
                      "parameters": f["parameters"]})
    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM}]},
        "contents": [{"role": "user", "parts": [{"text": PROMPT}]}],
        "tools": [{"functionDeclarations": decls}],
        "generationConfig": {"temperature": 0.4, "maxOutputTokens": 1024},
    }
    dt, status, body, err = post(url, ENV.get("GOOGLE_API_KEY", ""), payload)
    out = {"provider_model": label, "status": status, "secs": round(dt, 1),
           "plan": None, "hole": False, "note": ""}
    if err and not body:
        out["note"] = err
        return out
    if status != 200:
        out["note"] = str(body.get("error", body))[:110]
        return out
    parts = ((body.get("candidates") or [{}])[0].get("content") or {}).get("parts", [])
    names = [p["functionCall"]["name"] for p in parts if "functionCall" in p]
    if names:
        out["plan"] = " ".join(names)[:70]
        out["hole"] = ("add_hole" in names
                       or ("create_cylinder" in names and "cut" in names))
    else:
        text = " ".join(p.get("text", "") for p in parts).strip()
        out["note"] = ("empty response" if not text
                       else "no tool calls: " + text[:60])
    return out


def main():
    cc_key = ENV.get("OPENAI_API_KEY", "")
    or_key = ENV.get("OPENROUTER_API_KEY", "")
    nv_key = ENV.get("NVIDIA_API_KEY", "")

    jobs = []
    # Codecraft proxy: full catalog (OpenAI-compatible)
    CC = ["claude-fable-5", "claude-fable-5.1", "claude-mythos-preview",
          "claude-opus-4.6", "claude-opus-4.7", "claude-opus-4.8",
          "claude-opus-5", "claude-opus-5.5", "claude-sonnet-5",
          "deepseek-v4-flash-0731", "deepseek-v4-pro-0813",
          "deepseek-v4-pro-max", "gemini-3.1-pro", "gemini-3.6-flash",
          "gemini-3.7-flash", "gemma-2-2b", "glm-5.2", "glm-5.3",
          "gpt-5.5", "gpt-5.5-pro", "gpt-5.6-luna", "gpt-5.6-sol",
          "gpt-5.6-terra", "grok-4.5", "grok-4.6", "kimi-k2.6", "kimi-k3",
          "muse-spark-1.1", "qwen3.7-max", "qwen3.8-27b", "qwen3.8-max",
          "seed-2.1-pro", "seed-2.1-turbo"]
    for m in CC:
        jobs.append(("cc", m))
    # OpenRouter free tier
    OR = ["nvidia/nemotron-3-super-120b-a12b:free",
          "nvidia/nemotron-3-ultra-550b-a55b:free",
          "nvidia/nemotron-3.5-lightning:free",
          "qwen/qwen3.8-27b:free",
          "inclusionai/ling-3.0-flash-sante:free",
          "cohere/north-mini-code:free",
          "google/gemma-4-31b-it:free",
          "thinkingmachines/inkling-small:free",
          "dots-studio/dots-3-note-preview:free",
          "poolside/laguna-s-2.1:free"]
    for m in OR:
        jobs.append(("or", m))
    # NVIDIA NIM
    NV = ["z-ai/glm-5.3-flash", "nvidia/nemotron-3.5-lightning-30b-a3b",
          "nvidia/nemotron-3-super-120b-a12b"]
    for m in NV:
        jobs.append(("nv", m))
    # Google direct
    GG = ["gemini-flash-lite-latest", "gemini-flash-latest",
          "gemini-2.5-flash", "gemini-2.5-flash-lite",
          "gemini-3.1-flash-lite"]
    for m in GG:
        jobs.append(("gg", m))

    def run(item):
        prov, model = item
        try:
            if prov == "cc":
                return probe_openai_compat(
                    "codecraft/" + model,
                    "https://codecraftapi.com/v1/chat/completions",
                    cc_key, model)
            if prov == "or":
                return probe_openai_compat(
                    "openrouter/" + model,
                    "https://openrouter.ai/api/v1/chat/completions",
                    or_key, model)
            if prov == "nv":
                payload = {"chat_template_kwargs": {"enable_thinking": False}}
                return probe_openai_compat(
                    "nvidia/" + model,
                    "https://integrate.api.nvidia.com/v1/chat/completions",
                    nv_key, model, extra_payload=payload)
            if prov == "gg":
                return probe_gemini("google/" + model, model)
        except Exception as e:  # noqa: BLE001
            return {"provider_model": prov + "/" + model, "status": None,
                    "secs": None, "plan": None, "hole": False,
                    "note": "probe bug: %s" % e}

    results = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        for res in ex.map(run, jobs):
            results.append(res)
            tag = ("OK " if res["plan"] else "ERR")
            print("[%s] %-46s %6ss  %s" % (
                tag, res["provider_model"], res["secs"], res["note"] or ""),
                flush=True)

    with open("reports/model_probe_results.json", "w", encoding="utf-8") as fh:
        json.dump({"when": time.strftime("%Y-%m-%d %H:%M:%S"),
                   "results": results}, fh, indent=2)
    ok = [r for r in results if r["plan"]]
    print("\n%d/%d models returned tool-call plans; %d include the hole."
          % (len(ok), len(results), sum(1 for r in ok if r["hole"])))
    print("saved: reports/model_probe_results.json")


if __name__ == "__main__":
    main()
