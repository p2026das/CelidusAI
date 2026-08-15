# -*- coding: utf-8 -*-
"""Deterministic design-for-manufacturing rules for the Design Reviewer.

Pure Python: consumes the metrics dict produced by ``measure.measure_model``
plus the job's build history, and emits structured issues with severity,
a finding, a concrete fix suggestion, and an optional machine-applied fix.

The LLM may rephrase ``describe()`` output, but the findings themselves are
computed here and never guessed."""

import math

STANDARD_DRILLS = [
    1.0, 1.2, 1.4, 1.6, 1.8, 2.0, 2.2, 2.5, 3.0, 3.2, 3.5, 4.0, 4.5, 5.0,
    5.5, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0, 13.0, 14.0, 15.0, 16.0,
    18.0, 20.0, 22.0, 25.0,
]

THIN_CRITICAL = 1.5
THIN_WARNING = 3.0
MIN_RADIUS = 0.5
HOLE_TOL = 0.1


def _nearest_standard(diameter):
    return min((s for s in STANDARD_DRILLS if s >= diameter),
               default=STANDARD_DRILLS[-1])


def _all_holes(metrics):
    return metrics.get("holes") or []


def evaluate(metrics, history, ranking=None, preference_wall=None,
             pattern_known_issues=None):
    issues = []

    for pki in (pattern_known_issues or []):
        issues.append({
            "issue_type": "PATTERN_KNOWN_ISSUE",
            "severity": "warning",
            "finding": "This design resembles a past pattern that had: %s."
                       % pki,
            "suggestion": "Review the known issue from your design history "
                          "before proceeding.",
            "fix": None,
        })

    wall = metrics.get("min_wall_thickness_mm")
    if wall is not None:
        if wall < THIN_CRITICAL:
            pref = (" Your usual minimum is %.1f mm."
                    % preference_wall if preference_wall else "")
            issues.append({
                "issue_type": "THIN_WALL",
                "severity": "critical",
                "finding": "Thinnest wall is %.2f mm - below the %.1f mm "
                           "machining minimum." % (wall, THIN_CRITICAL),
                "suggestion": "Increase the thinnest wall to at least "
                              "%.1f mm%s" % (THIN_CRITICAL, pref),
                "fix": None,
            })
        elif wall < THIN_WARNING:
            issues.append({
                "issue_type": "THIN_WALL",
                "severity": "warning",
                "finding": "Thinnest wall is %.2f mm - borderline for "
                           "machining." % wall,
                "suggestion": "Consider stiffening the %.2f mm wall."
                              % wall,
                "fix": None,
            })

    for hole in _all_holes(metrics):
        d = float(hole["diameter"])
        if any(abs(d - s) <= HOLE_TOL for s in STANDARD_DRILLS):
            continue
        nearest = _nearest_standard(d)
        issues.append({
            "issue_type": "NON_STANDARD_HOLE",
            "severity": "warning",
            "finding": "Hole of %.2f mm diameter is not a standard drill "
                       "size." % d,
            "suggestion": "Use a standard %.1f mm drill hole instead."
                          % nearest,
            "fix": {"tool_call": "sketch_circle", "arguments": {"radius": nearest / 2.0}},
        })

    rmin = metrics.get("min_radius_mm")
    if rmin is not None and rmin < MIN_RADIUS:
        issues.append({
            "issue_type": "SHARP_CORNER",
            "severity": "warning",
            "finding": "Sharp internal corner (min radius %.2f mm) needs a "
                       "tool smaller than the pocket." % rmin,
            "suggestion": "Add at least a %.1f mm internal fillet."
                          % MIN_RADIUS,
            "fix": None,
        })

    if metrics.get("draft_issues"):
        issues.append({
            "issue_type": "DRAFT",
            "severity": "info",
            "finding": "Angled faces detected - check draft requirement.",
            "suggestion": "Add draft angle if this part will be cast.",
            "fix": None,
        })

    cost = metrics.get("material_cost")
    if cost is not None:
        issues.append({
            "issue_type": "COST",
            "severity": "info",
            "finding": "Estimated material cost $%.2f (%.0f cm3)."
                       % (cost, (metrics.get("volume_mm3") or 0) / 1000.0),
            "suggestion": "Material cost is an estimate from volume; add "
                          "machining steps to refine.",
            "fix": None,
        })

    if ranking:
        def key(i):
            return -float(ranking.get(i["issue_type"], 0.0))
        issues.sort(key=key)
    return issues


def describe(issue):
    return "[%s] %s -> %s" % (issue["severity"].upper(), issue["issue_type"],
                              issue["finding"])


def _dim_bin(value, width=10.0):
    if value is None:
        return "?"
    return "%d-%d" % (int(value // width) * int(width),
                      int(value // width) * int(width) + int(width))


def signature_from_history(history):
    """Normalize a build history into a pattern signature: ordered
    feature-type + dimension-bin tokens, e.g.
    '["Pad:rect:100-110","Pocket:through","PolarPattern:4"]'."""
    tokens = []
    for step in history or []:
        name = step.get("name", "")
        args = step.get("arguments") or {}
        t = name
        if name == "add_pad":
            t += ":pad"
            t += ":" + _dim_bin(args.get("length"))
        elif name == "add_pocket":
            t += ":through" if args.get("through") else ":blind"
        elif name == "sketch_rectangle":
            t += ":rect:" + _dim_bin(args.get("length"))
        elif name == "sketch_circle":
            t += ":circle"
        elif name == "add_polar_pattern":
            t += ":%d" % int(args.get("occurrences") or 0)
        elif name == "add_linear_pattern":
            t += ":linear"
        elif name == "add_mirror":
            t += ":mirror"
        else:
            t += ":" + name
        tokens.append(t)
    return "[" + ",".join(tokens) + "]"
