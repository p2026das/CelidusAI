"""Quick test of the NL-to-plan pipeline."""
import json
import time
import urllib.request


def test(prompt):
    data = json.dumps({"prompt": prompt}).encode()
    req = urllib.request.Request(
        "http://127.0.0.1:8123/api/build", data=data,
        headers={"Content-Type": "application/json"})
    resp = urllib.request.urlopen(req, timeout=5)
    result = json.loads(resp.read())
    job_id = result["job_id"]

    time.sleep(1.5)
    resp = urllib.request.urlopen(
        "http://127.0.0.1:8123/api/jobs/%s" % job_id, timeout=5)
    job = json.loads(resp.read())

    print("Prompt: %r" % prompt)
    print("  Status: %s" % job["status"])
    steps = job.get("steps", [])
    for s in steps[:4]:
        print("  [%s] %s" % (s["kind"], s["text"][:90]))
    print()


test("Create a 200x100x20mm aluminum plate with 4 mounting holes")
test("Make a cylindrical shaft, 50mm diameter, 300mm long")
test("Design a pipe with outer diameter 40mm, inner diameter 30mm, 150mm tall")
test("Build a hex bolt M8, 30mm shaft length")
test("Create an L-shaped bracket 120x60x80mm with 5mm wall thickness")
test("I need a round washer, 20mm outer, 8mm inner, 2mm thick")
test("Make me a simple cube 50x50x50")
