import dfm


def _metrics(**kw):
    base = {
        "volume_mm3": 1000.0,
        "surface_area_mm2": 600.0,
        "bbox": [100, 80, 40],
        "min_wall_thickness_mm": 8.0,
        "holes": [{"diameter": 10.0, "position": [0, 0, 0], "through": True}],
        "min_radius_mm": 3.0,
        "draft_issues": [],
        "material_cost": 0.81,
    }
    base.update(kw)
    return base


def test_thin_wall_severity():
    crit = dfm.evaluate(_metrics(min_wall_thickness_mm=1.0), [])
    warn = dfm.evaluate(_metrics(min_wall_thickness_mm=2.0), [])
    assert any(i["issue_type"] == "THIN_WALL" and i["severity"] == "critical"
               for i in crit)
    assert any(i["issue_type"] == "THIN_WALL" and i["severity"] == "warning"
               for i in warn)


def test_non_standard_hole():
    issues = dfm.evaluate(_metrics(holes=[{"diameter": 9.3, "position": [0, 0, 0],
                                           "through": True}]), [])
    hit = next(i for i in issues if i["issue_type"] == "NON_STANDARD_HOLE")
    assert hit["severity"] == "warning"
    assert "10" in hit["suggestion"]  # nearest standard suggested
    assert hit["fix"] is not None and hit["fix"]["tool_call"] == "sketch_circle"


def test_standard_hole_ok():
    issues = dfm.evaluate(_metrics(), [])
    assert all(i["issue_type"] != "NON_STANDARD_HOLE" for i in issues)


def test_sharp_corner():
    issues = dfm.evaluate(_metrics(min_radius_mm=0.2), [])
    assert any(i["issue_type"] == "SHARP_CORNER" for i in issues)


def test_cost_always_info():
    issues = dfm.evaluate(_metrics(), [])
    assert any(i["issue_type"] == "COST" and i["severity"] == "info" for i in issues)


def test_ranking_orders_issues():
    m = _metrics(min_wall_thickness_mm=1.0,
                 holes=[{"diameter": 9.3, "position": [0, 0, 0], "through": True}])
    ranking = {"THIN_WALL": 0.9, "NON_STANDARD_HOLE": 0.1}
    issues = dfm.evaluate(m, [], ranking=ranking)
    types = [i["issue_type"] for i in issues]
    assert types.index("THIN_WALL") < types.index("NON_STANDARD_HOLE")


def test_describe():
    issues = dfm.evaluate(_metrics(min_wall_thickness_mm=1.0), [])
    assert isinstance(dfm.describe(issues[0]), str)
    assert issues[0]["issue_type"] in dfm.describe(issues[0])
