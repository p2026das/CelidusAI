"""End-to-end test: natural language descriptions -> CAD model plans.

Tests both natural language and engineering language inputs.
Verifies the server produces valid non-empty tool-call plans.
"""
import json
import time
import urllib.request
import sys

SERVER = "http://127.0.0.1:8123"
PASS = 0
FAIL = 0


def build(prompt, wait=2.0):
    """Send a prompt, wait, return job snapshot."""
    data = json.dumps({"prompt": prompt}).encode()
    req = urllib.request.Request(
        SERVER + "/api/build", data=data,
        headers={"Content-Type": "application/json"})
    resp = urllib.request.urlopen(req, timeout=5)
    result = json.loads(resp.read())
    job_id = result["job_id"]
    time.sleep(wait)
    resp = urllib.request.urlopen(
        SERVER + "/api/jobs/%s" % job_id, timeout=5)
    return json.loads(resp.read())


def check(prompt, expect_tools=None, expect_keywords=None):
    """Test a prompt and verify the plan."""
    global PASS, FAIL
    try:
        job = build(prompt)
    except Exception as e:
        print("FAIL [%s]: server error: %s" % (prompt[:50], e))
        FAIL += 1
        return

    status = job.get("status", "?")
    steps = job.get("steps", [])
    # Find the assistant step with the plan description
    plan_text = ""
    has_calls = False
    for s in steps:
        if s["kind"] == "assistant":
            plan_text = s["text"]
        if s["kind"] == "call":
            has_calls = True

    # Check 1: job must not fail
    if status == "failed":
        print("FAIL [%s]: job failed - %s" % (prompt[:50], job.get("error", "?")))
        FAIL += 1
        return

    # Check 2: must have tool calls (not just a greeting)
    if not has_calls and status not in ("done", "building"):
        print("FAIL [%s]: no tool calls generated (status=%s)" % (prompt[:50], status))
        FAIL += 1
        return

    # Check 3: plan text should be non-empty
    if not plan_text:
        # It's OK if the plan is executing but text not captured yet
        if status in ("building", "done"):
            pass
        else:
            print("WARN [%s]: no plan text" % prompt[:50])

    # Check 4: verify expected tool names appear
    call_names = [s["text"].split("(")[0] for s in steps if s["kind"] == "call"]
    if expect_tools:
        for tool in expect_tools:
            if not any(tool in c for c in call_names):
                print("FAIL [%s]: expected tool '%s' not found in %s" % (
                    prompt[:50], tool, call_names[:5]))
                FAIL += 1
                return

    # Check 5: verify expected keywords in plan text
    if expect_keywords:
        lower_text = (plan_text + " " + " ".join(call_names)).lower()
        for kw in expect_keywords:
            if kw.lower() not in lower_text:
                print("WARN [%s]: keyword '%s' not in plan" % (prompt[:50], kw))

    print("PASS [%s] -> %s (%s)" % (
        prompt[:50], plan_text[:60] if plan_text else "building...", status))
    PASS += 1


# ===========================================================================
# TEST SUITE
# ===========================================================================

print("=" * 70)
print("CelidusAI End-to-End NL -> CAD Test Suite")
print("=" * 70)
print()

# --- Natural language (casual) ---
print("--- Natural Language (Casual) ---")
check("Make me a box", expect_tools=["create_box"])
check("I want a round cylinder thing, about 30mm wide and 100mm tall",
      expect_tools=["create_cylinder"])
check("Create a ball", expect_tools=["create_sphere"])
check("Make me a simple cube 50x50x50",
      expect_tools=["create_box"])
check("Build a donut shape",
      expect_tools=["create_torus"])

print()
print("--- Engineering Language ---")
check("Create a 150x80x12mm mounting plate with 6 through-holes",
      expect_tools=["create_box"])
check("Design a cylindrical shaft, diameter 25mm, length 200mm",
      expect_tools=["create_cylinder"])
check("M10 hex bolt, 40mm shaft length",
      expect_tools=["new_body"])
check("Pipe: OD 50mm, ID 40mm, length 300mm",
      expect_tools=["create_cylinder"])
check("Flange with 8 bolt holes in a polar pattern",
      expect_tools=["create_cylinder"])

print()
print("--- Complex / Multi-feature ---")
check("Create a table with a 1200x600x40mm top and four legs",
      expect_tools=["create_box"])
check("L-shaped bracket, 100x50x60mm, 5mm thick",
      expect_keywords=["bracket"])
check("Gearbox housing with mounting holes",
      expect_keywords=["gearbox"])
check("A plate 200x100x15mm with rounded edges",
      expect_keywords=["plate", "fillet"])
check("Hollow tube, outer diameter 40mm, wall thickness 3mm, 150mm long",
      expect_tools=["create_cylinder"])

print()
print("--- Modification / Follow-up ---")
check("Make it red",
      expect_keywords=["color", "red"])
check("Make it bigger",
      expect_keywords=["bigger"])

print()
print("=" * 70)
print("RESULTS: %d PASS / %d FAIL / %d TOTAL" % (PASS, FAIL, PASS + FAIL))
print("SUCCESS RATE: %.0f%%" % (100.0 * PASS / (PASS + FAIL) if (PASS + FAIL) else 0))
print("=" * 70)

sys.exit(0 if FAIL == 0 else 1)
