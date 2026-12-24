import unittest
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

from tvtest_epg_runner.notify import AddonNotifier


class NotificationNameTests(unittest.TestCase):
    def test_japanese_name_reaches_server(self):
        received = []

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                received.append(json.loads(body)["name"])
                self.send_response(200)
                self.end_headers()

        with HTTPServer(("127.0.0.1", 0), Handler) as server:
            server.timeout = 2
            worker = threading.Thread(target=server.handle_request)
            worker.start()
            try:
                config = SimpleNamespace(url=f"http://127.0.0.1:{server.server_port}",
                                         token="", name="録画PC", timeout=2)
                self.assertTrue(AddonNotifier(config).send([]))
            finally:
                worker.join()
        self.assertEqual(received, ["録画PC"])
