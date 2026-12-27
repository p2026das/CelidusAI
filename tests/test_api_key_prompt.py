import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import celidusai_core as core
import celidusai_server as server_module


def _post(server, path, payload):
    httpd = ThreadingHTTPServer(("127.0.0.1", 0),
                                server_module.make_handler(server))
    thread = threading.Thread(target=httpd.handle_request)
    thread.start()
    request = urllib.request.Request(
        "http://127.0.0.1:%d%s" % (httpd.server_port, path),
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(request) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))
    finally:
        thread.join(timeout=2)
        httpd.server_close()


class _FakeServer(object):
    def __init__(self, completer):
        self.completer = completer
        self.jobs = {}
        self.driver_info = {}

    def driver_alive(self):
        return False

    def set_completer(self, completer):
        self.completer = completer


def test_completer_needs_key_until_user_supplies_one(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    completer = core.OpenRouterCompleter()
    assert core.completer_needs_api_key(completer) is True
    assert core.prompt_for_api_key(completer) is None
    core.set_completer_api_key(completer, "sk-user-supplied")
    assert core.completer_needs_api_key(completer) is False


def test_mock_and_local_do_not_require_key(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    assert core.completer_needs_api_key(object()) is False
    assert core.completer_needs_api_key(server_module.MockCompleter()) is False
    assert core.completer_needs_api_key(server_module.LocalCompleter()) is False


def test_build_completer_accepts_runtime_key_without_env(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    completer = server_module.build_completer("openrouter", api_key="sk-live-test")
    assert completer.provider == "OpenRouter"
    assert completer._api_key == "sk-live-test"
    assert core.completer_needs_api_key(completer) is False


def test_config_endpoint_swaps_provider_and_key_in_memory(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    server = _FakeServer(server_module.build_completer("openrouter"))
    assert core.completer_needs_api_key(server.completer) is True

    status, data = _post(server, "/api/config", {
        "provider": "openrouter", "api_key": "sk-user-key"})
    assert status == 200 and data["ok"] is True
    assert data["provider"] == "OpenRouter"
    assert data["needs_api_key"] is False
    assert server.completer._api_key == "sk-user-key"
    assert not (tmp_path / ".celidusai.json").exists()

    status, data = _post(server, "/api/config", {"provider": "mock"})
    assert status == 200 and data["provider"] == "MockLLM"
    assert data["needs_api_key"] is False


def test_config_endpoint_rejects_unknown_provider():
    server = _FakeServer(server_module.MockCompleter())
    status, data = _post(server, "/api/config", {"provider": "nope"})
    assert status == 400
    assert "Unknown provider" in data["error"]


def test_build_without_key_returns_400_and_needs_key(monkeypatch, tmp_path):
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    server = _FakeServer(server_module.build_completer("openrouter"))
    status, data = _post(server, "/api/build", {"prompt": "a box"})
    assert status == 400
    assert data["needs_api_key"] is True
    assert "API key required" in data["error"]
