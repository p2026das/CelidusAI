import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import celidusai_server as server_module


def test_validate_loopback_host_rejects_network_bind():
    assert server_module.validate_loopback_host("127.0.0.1") is None
    assert server_module.validate_loopback_host("localhost") is None
    assert server_module.validate_loopback_host("::1") is None
    assert server_module.validate_loopback_host("0.0.0.0")
    assert server_module.validate_loopback_host("192.168.1.10")


def test_handler_rejects_cross_origin_post_without_cors():
    class Server:
        def driver_alive(self):
            return False

    httpd = ThreadingHTTPServer(("127.0.0.1", 0),
                                server_module.make_handler(Server()))
    thread = threading.Thread(target=httpd.handle_request)
    thread.start()
    request = urllib.request.Request(
        f"http://127.0.0.1:{httpd.server_port}/api/undo",
        data=json.dumps({}).encode(),
        headers={"Content-Type": "application/json",
                 "Origin": "https://attacker.example"},
        method="POST",
    )
    try:
        try:
            urllib.request.urlopen(request)
        except urllib.error.HTTPError as exc:
            assert exc.code == 403
            assert b"cross-origin" in exc.read()
    finally:
        thread.join(timeout=2)
        httpd.server_close()
