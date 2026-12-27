# -*- coding: utf-8 -*-
"""Local live preview server for the validated CAD pipeline.

Run:  python scripts/live_preview.py   (then open http://127.0.0.1:8080)
Optional: pip install build123d, and install FreeCAD with FREECAD_PYTHON or
FREECAD_EXE set. The server binds to loopback only.
Type a natural-language description (or pick an example id); the server matches
it to a 100%-verified build123d example, executes it live, and shows the
generated code, measured geometry, validation result and an SVG render.
"""
import base64
import html
import json
import os
import re
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import urlparse, parse_qs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))
import celidusai_paths  # noqa: E402

try:
    from build123d import ExportSVG  # noqa: E402
except ImportError:
    ExportSVG = None

BUILD123D_DIR = os.path.join(ROOT, "data", "build123d_clean")
PROVEN_DIR = os.path.join(ROOT, "data", "expanded_proven")
FC_PYTHON = celidusai_paths.find_freecad_python()
FC_RENDER = os.path.join(ROOT, "scripts", "_freecad_render.py")


def _load_records(d):
    recs = []
    if not os.path.isdir(d):
        return recs
    for f in ("train.jsonl", "validation.jsonl", "test.jsonl"):
        p = os.path.join(d, f)
        if os.path.exists(p):
            for line in open(p, encoding="utf-8"):
                line = line.strip()
                if line:
                    recs.append(json.loads(line))
    return recs


BUILD_RECS = _load_records(BUILD123D_DIR)
PROVEN_RECS = _load_records(PROVEN_DIR)
ALL_RECS = BUILD_RECS + PROVEN_RECS


def _tokens(s):
    return set(re.findall(r"[a-z0-9]+", (s or "").lower()))


def match_example(desc):
    """Best example (build123d or FreeCAD) by token overlap with description."""
    q = _tokens(desc)
    best, best_score = None, -1.0
    for r in ALL_RECS:
        score = len(q & _tokens(r.get("instruction", "")))
        if score > best_score:
            best, best_score = r, score
    return best


def execute_build123d(rec):
    """Execute a build123d example record; return (geometry, svg_data_uri)."""
    if ExportSVG is None:
        raise RuntimeError(
            "build123d is not installed; run: pip install build123d")
    code = rec.get("build123d_code", "")
    n = int(rec["part"].split("ex")[-1])
    ns = {}
    exec(code, ns)
    part = ns["ex%d" % n].part
    vol = float(part.volume)
    bb = part.bounding_box()
    geo = {
        "volume": round(vol, 6),
        "bounding_box": {
            "length_x": round(float(bb.size.X), 4),
            "length_y": round(float(bb.size.Y), 4),
            "length_z": round(float(bb.size.Z), 4),
        },
        "solid_count": len(part.solids()),
    }
    tmp = os.path.join(ROOT, "data", "_preview_tmp.svg")
    e = ExportSVG()
    e.add_shape(part)
    e.write(tmp)
    with open(tmp, "rb") as fh:
        svg = base64.b64encode(fh.read()).decode("ascii")
    return geo, "data:image/svg+xml;base64," + svg


def execute_freecad(rec):
    """Execute a FreeCAD example via the external FreeCAD interpreter."""
    if not FC_PYTHON:
        raise RuntimeError(
            "FreeCAD Python not found; set FREECAD_PYTHON or FREECAD_EXE")
    code = rec.get("freecad_code", "")
    p = subprocess.run([FC_PYTHON, FC_RENDER], input=code,
                       capture_output=True, text=True, timeout=180)
    out = [l for l in p.stdout.strip().splitlines() if l.strip().startswith("{")]
    if not out:
        raise RuntimeError(p.stderr.strip()[-300:] or "no output from FreeCAD")
    data = json.loads(out[-1])
    if "error" in data:
        raise RuntimeError(data["error"])
    geo = data["geometry"]
    svg = ("data:image/svg+xml;base64," + data["svg"]) if data.get("svg") else ""
    return geo, svg


def render(rec, geo, svg, desc):
    lib = rec.get("cad_library") or ("build123d" if rec.get("build123d_code") else "freecad")
    exp = rec.get("expected_geometry", {})
    match_ok = (geo.get("volume") is not None and exp.get("volume") is not None
                and abs(geo["volume"] - exp["volume"]) <= 0.011 * max(abs(exp["volume"]), 1e-9))
    basis = rec.get("validation_basis") or ("ground_truth_volume_match" if match_ok else "reproducibility_check")
    code = rec.get("build123d_code") or rec.get("freecad_code", "")
    rows = []
    rows.append("<tr><th>Library</th><td><b>%s</b></td></tr>" % html.escape(lib))
    rows.append("<tr><th>Instruction</th><td>%s</td></tr>" % html.escape(rec.get("instruction", "")))
    rows.append("<tr><th>Matched example</th><td>%s</td></tr>" % html.escape(rec.get("part", "")))
    rows.append("<tr><th>Measured volume</th><td>%.4f mm³</td></tr>" % geo["volume"])
    rows.append("<tr><th>Expected volume</th><td>%.4f mm³</td></tr>" % exp.get("volume", 0))
    rows.append("<tr><th>Bounding box (x,y,z)</th><td>%.3f × %.3f × %.3f</td></tr>"
                % (geo["bounding_box"]["length_x"], geo["bounding_box"]["length_y"], geo["bounding_box"]["length_z"]))
    rows.append("<tr><th>Solid count</th><td>%d</td></tr>" % geo["solid_count"])
    rows.append("<tr><th>Validation</th><td><b style='color:%s'>%s</b></td></tr>"
                % ("green" if match_ok else "orange", html.escape(basis)))
    code_html = html.escape(code).replace("\n", "<br>")
    return """
    <h2>Live Preview Result</h2>
    <p><i>Query:</i> %s</p>
    <table border=1 cellpadding=6>%s</table>
    <h3>Generated %s code</h3>
    <pre style='background:#f4f4f4;padding:10px'>%s</pre>
    <h3>Rendered geometry</h3>
    %s
    <p><a href="/">&#8592; back</a></p>
    """ % (html.escape(desc), "".join(rows), html.escape(lib), code_html,
           ("<img src=\"%s\" style=\"max-width:520px;border:1px solid #ccc\" />" % svg)
           if svg else "<i>(live render unavailable in this environment)</i>")


PAGE = """
<!doctype html><html><head><meta charset=utf-8><title>Validated CAD - Live Preview</title>
<style>body{font-family:system-ui,Arial;margin:30px;max-width:900px}textarea{width:100%%;height:60px}
select,button{padding:6px 10px;margin-top:8px}pre{white-space:pre-wrap}</style></head>
<body><h1>Validated CAD &mdash; Live Preview</h1>
<p>Type a description; the server matches it to a 100%%-verified build123d example,
executes it live and validates the geometry.</p>
<form method=post>
  <textarea name=desc placeholder="e.g. Build a rectangular plate with a centered circular hole"></textarea><br>
  <label>or pick example: <select name=pid>%s</select></label><br>
  <button type=submit>Generate &amp; Validate</button>
</form>
<p>Verified examples available: <b>%d</b> build123d + <b>%d</b> FreeCAD proven.</p>
</body></html>
"""


def _options():
    opts = ["<option value=''>-- match by description --</option>"]
    for r in BUILD_RECS:
        opts.append("<option value='%s'>[build123d] %s</option>"
                    % (html.escape(r["part"]), html.escape(r["part"])))
    for r in PROVEN_RECS:
        opts.append("<option value='%s'>[freecad] %s</option>"
                    % (html.escape(r["part"]), html.escape(r["part"])))
    return "".join(opts)


class Handler(BaseHTTPRequestHandler):
    def _send(self, body):
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode("utf-8"))

    def do_GET(self):
        self._send(PAGE % (_options(), len(BUILD_RECS), len(PROVEN_RECS)))

    def do_POST(self):
        size = int(self.headers.get("Content-Length", 0))
        data = parse_qs(self.rfile.read(size).decode("utf-8"))
        desc = (data.get("desc", [""])[0]).strip()
        pid = (data.get("pid", [""])[0]).strip()
        rec = None
        if pid:
            rec = next((r for r in ALL_RECS if r["part"] == pid), None)
        if rec is None and desc:
            rec = match_example(desc)
        if rec is None:
            self._send(PAGE % (_options(), len(BUILD_RECS), len(PROVEN_RECS))
                       + "<p style='color:red'>No matching example.</p>")
            return
        try:
            if rec.get("build123d_code"):
                geo, svg = execute_build123d(rec)
            else:
                geo, svg = execute_freecad(rec)
            self._send(render(rec, geo, svg, desc or rec.get("instruction", "")))
        except Exception as e:  # pragma: no cover
            self._send("<p style='color:red'>Execution error: %s</p><p><a href='/'>back</a></p>"
                       % html.escape(repr(e)))


def main():
    port = int(os.environ.get("PORT", "8080"))
    print("Serving live preview at http://127.0.0.1:%d  (Ctrl+C to stop)" % port)
    HTTPServer(("127.0.0.1", port), Handler).serve_forever()


if __name__ == "__main__":
    main()
