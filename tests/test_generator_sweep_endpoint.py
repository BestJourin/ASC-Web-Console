"""Authenticated sweep dispatch and capability checks with no instruments."""
import http.client
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import socket
import struct
import tempfile
import threading
import unittest
from unittest.mock import patch

from scope_bridge import BridgeState, ScopeBridgeHandler


class GeneratorSweepEndpointTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.bridge = BridgeState("127.0.0.1", 5025, 1000,
            ["http://localhost:8000"], "test-secret", Path(self.temporary.name) / "runs")
        handler = type("SweepEndpointHandler", (ScopeBridgeHandler,), {"bridge": self.bridge})
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server.daemon_threads = True
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(2)
        self.temporary.cleanup()

    def connect(self, key="test-secret", origin="http://localhost:8000"):
        stream = socket.create_connection(self.server.server_address, timeout=2)
        reader = stream.makefile("rb")
        stream.sendall((f"GET /generator-sweep?key={key} HTTP/1.1\r\nHost: localhost\r\nOrigin: {origin}\r\n"
            "Upgrade: websocket\r\nConnection: Upgrade\r\n"
            "Sec-WebSocket-Key: dGhlIHNhbXBsZSBub25jZQ==\r\nSec-WebSocket-Version: 13\r\n\r\n").encode("ascii"))
        status = reader.readline().decode("ascii")
        while reader.readline() not in (b"\r\n", b""):
            pass
        return stream, reader, status

    def test_wrong_key_and_origin_cannot_dispatch_sweep(self):
        with patch("scope_bridge.serve_generator_sweep") as serve:
            for key, origin, expected in (("", "http://localhost:8000", "401"),
                                          ("wrong", "http://localhost:8000", "401"),
                                          ("test-secret", "https://untrusted.example", "403")):
                stream, reader, status = self.connect(key, origin)
                try:
                    self.assertIn(expected, status)
                finally:
                    reader.close()
                    stream.close()
            serve.assert_not_called()

    def test_authorized_endpoint_dispatches_selected_backend_without_preview(self):
        def respond(client, bridge, scope_class, generator_class, build):
            self.assertIs(bridge, self.bridge)
            client.send_json({"type": "generator-sweep", "state": "test-ready", "build": build})
            client.close()
        with patch("scope_bridge.serve_generator_sweep", side_effect=respond) as serve:
            stream, reader, status = self.connect()
            try:
                self.assertIn("101", status)
                opcode, length = reader.read(2)
                if length == 126:
                    length = struct.unpack("!H", reader.read(2))[0]
                if length == 127:
                    length = struct.unpack("!Q", reader.read(8))[0]
                message = json.loads(reader.read(length))
                self.assertEqual(opcode, 0x81)
                self.assertEqual(message["type"], "generator-sweep")
                self.assertEqual(message["state"], "test-ready")
            finally:
                reader.close()
                stream.close()
            serve.assert_called_once()
            self.assertFalse(self.bridge.clients)

    def test_health_authentication_capability_and_plain_endpoint_upgrade(self):
        connection = http.client.HTTPConnection(*self.server.server_address, timeout=2)
        try:
            with patch("scope_bridge.storage_health", return_value={}):
                connection.request("GET", "/health?key=test-secret")
                response = connection.getresponse()
                payload = json.loads(response.read())
            self.assertEqual(response.status, 200)
            self.assertTrue(payload["generatorSweepSupported"])
            connection.request("GET", "/health")
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 401)
            connection.request("GET", "/generator-sweep?key=test-secret")
            response = connection.getresponse()
            response.read()
            self.assertEqual(response.status, 426)
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main()
