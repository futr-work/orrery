import io
import json
import socket
import ssl
import unittest
import urllib.request
from unittest.mock import MagicMock, patch

import providers
from tests.test_scan_api import InProcessOrreryServer


class RobotsTransportTests(unittest.TestCase):
    url = "https://example.com/robots.txt"

    def answer(self, ips=("1.1.1.1", "8.8.8.8")):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 0)) for ip in ips]

    def test_connect_fallback_uses_only_validated_addresses_and_sends_one_request(self):
        raw, tls = MagicMock(), MagicMock()
        admitted = MagicMock(return_value=6)
        with (
            patch("socket.getaddrinfo", return_value=self.answer()) as resolve,
            patch("socket.create_connection", side_effect=[OSError("unreachable"), raw]) as connect,
            patch("ssl.create_default_context") as context,
            patch("http.client.HTTPConnection") as connection,
        ):
            context.return_value.wrap_socket.return_value = tls
            response = connection.return_value.getresponse.return_value.__enter__.return_value
            response.status = 200
            response.read.return_value = b"User-agent: *"
            response.getheaders.return_value = [("Content-Type", "text/plain")]
            doc = providers.fetch_public_document(self.url, timeout_seconds=6, on_request=admitted)
            self.assertEqual(doc["status_code"], 200)
            self.assertEqual([c.args[0] for c in connect.call_args_list], [("1.1.1.1", 443), ("8.8.8.8", 443)])
            self.assertLessEqual(connect.call_args_list[0].kwargs["timeout"], 3)
            resolve.assert_called_once()
            admitted.assert_called_once_with(self.url)
            context.return_value.wrap_socket.assert_called_once_with(raw, server_hostname="example.com")
            self.assertIs(connection.return_value.sock, tls)
            connection.return_value.request.assert_called_once()
            self.assertEqual(connection.return_value.request.call_args.kwargs["headers"]["Host"], "example.com")

    def test_expired_deadline_prevents_second_connect(self):
        with (
            patch("socket.getaddrinfo", return_value=self.answer()),
            patch("time.monotonic", side_effect=[0, 0, 7]),
            patch("socket.create_connection", side_effect=OSError("unreachable")) as connect,
        ):
            with self.assertRaises(ValueError) as caught:
                providers.fetch_public_document(self.url, timeout_seconds=6)
            self.assertEqual(providers.public_fetch_error_code(caught.exception), "timeout")
            connect.assert_called_once()

    def test_progress_cannot_extend_header_or_body_deadline(self):
        headers = b"HTTP/1.1 200 OK\r\nContent-Length: 8\r\n\r\n"
        for phase in ("headers", "body"):
            with self.subTest(phase=phase):
                now = [0.0]
                class SlowResponse(io.BytesIO):
                    def readinto(self, buf):
                        if phase == "headers" or self.tell() >= len(headers):
                            now[0] += 0.4
                            return super().readinto(memoryview(buf)[:1])
                        return super().readinto(memoryview(buf)[:len(headers)])

                sock = MagicMock()
                sock.makefile.return_value = SlowResponse(headers + b"12345678")
                with (
                    patch("socket.getaddrinfo", return_value=self.answer()),
                    patch("time.monotonic", side_effect=lambda: now[0]),
                    patch("socket.create_connection", return_value=sock) as connect,
                ):
                    with self.assertRaises(ValueError) as caught:
                        providers.fetch_public_document("http://example.com/robots.txt", timeout_seconds=1)
                self.assertEqual(providers.public_fetch_error_code(caught.exception), "timeout")
                self.assertLess(now[0], 1.5)
                connect.assert_called_once()
                self.assertTrue(sock.makefile.return_value.closed)

    def test_mixed_resolution_rejected_before_connect(self):
        with (
            patch("socket.getaddrinfo", return_value=self.answer(("1.1.1.1", "127.0.0.1"))),
            patch("socket.create_connection") as connect,
        ):
            with self.assertRaises(providers.NonPublicAddressError):
                providers.fetch_public_document(self.url)
            connect.assert_not_called()

    def test_tls_failure_stays_closed_and_direct_audit_retains_only_safe_cause(self):
        server = InProcessOrreryServer(self)
        server.start()
        try:
            req = urllib.request.Request(
                server.base_url + "/api/audit", data=json.dumps({"url": self.url}).encode(),
                headers={"Content-Type": "application/json", "X-CSRF-Token": server.csrf_token},
            )
            real_resolve, real_connect = socket.getaddrinfo, socket.create_connection
            def resolve(host, *args, **kwargs):
                return self.answer() if host == "example.com" else real_resolve(host, *args, **kwargs)
            def connect(address, *args, **kwargs):
                return real_connect(address, *args, **kwargs) if address[0] == "127.0.0.1" else MagicMock()
            with (
                patch("socket.getaddrinfo", side_effect=resolve),
                patch("socket.create_connection", side_effect=connect) as connections,
                patch("ssl.create_default_context") as context,
            ):
                context.return_value.wrap_socket.side_effect = ssl.SSLCertVerificationError("private error details")
                with urllib.request.urlopen(req, timeout=5) as response:
                    body = json.load(response)
                self.assertEqual(body["pages_crawled"], 0)
                self.assertEqual(body["status"], "partial")
                self.assertEqual(body["robots_status"], "unavailable")
                self.assertEqual(body["stopping_reason"], "robots_unavailable")
                self.assertEqual(body["robots_error_code"], "tls_certificate")
                self.assertNotIn("private error details", json.dumps(body))
                self.assertTrue(any("tls_certificate" in str(f) for f in body["findings"]))
                self.assertEqual([c.args[0] for c in connections.call_args_list if c.args[0][1] == 443],
                                 [("1.1.1.1", 443)])
        finally:
            server.stop()
            server.cleanup()
