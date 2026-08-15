import json

import vision


def _fake_response(plan_json):
    payload = {"choices": [{"message": {"content": plan_json}}]}
    return json.dumps(payload).encode("utf-8")


class _FakeResp(object):
    def __init__(self, body):
        self.body = body
        self.status = 200
    def read(self):
        return self.body
    def __enter__(self):
        return self
    def __exit__(self, *a):
        return False


def test_design_plan_parses(monkeypatch):
    plan = {"text": "bolt circle flange", "tool_calls": [
        {"name": "sketch_circle", "arguments": {"radius": 30}}]}
    calls = {}

    class _FakeURL(object):
        def __init__(self, url, data=None, headers=None, method=None):
            calls["url"] = url
            calls["body"] = json.loads(data.decode()) if data else None
        def __enter__(self):
            return _FakeResp(_fake_response(json.dumps(plan)))
        def __exit__(self, *a):
            return False

    monkeypatch.setattr(vision.urllib.request, "urlopen",
                        lambda req, timeout=30: _FakeURL(
                            req.full_url, req.data, req.headers, req.method))
    monkeypatch.setattr(vision.os, "environ", {"OPENROUTER_API_KEY": "k"})
    out = vision.design_plan("aGVsbG8=", "sys", [{"name": "x"}])
    assert out["tool_calls"][0]["name"] == "sketch_circle"
    assert out["tool_calls"][0]["arguments"]["radius"] == 30
    assert "image_url" in calls["body"]["messages"][0]["content"][0]