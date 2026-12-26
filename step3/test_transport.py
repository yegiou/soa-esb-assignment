import http.client
import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import demo
from mediation import Sequence
from message import MessageBuilder
from qos import ApiKeySecurity, QosGate, Throttler
from transport import EsbServer, HttpEndpoint, ServiceError

KEY = "test-key-from-outside"
XML_ORDER = "<order><id>7</id><amount>900</amount></order>"


class BrokenHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        self.rfile.read(int(self.headers["Content-Length"]))
        self.server.calls += 1
        self.send_response(self.server.status)
        self.send_header("Content-Type", "text/html")
        self.end_headers()
        self.wfile.write(b"<p>secret detail")

    def log_message(self, format, *args):
        pass


def unused_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class TransportTest(unittest.TestCase):
    def setUp(self):
        self.lines = []
        self.review = self.run_server(demo.Service("review", "check", 0, self.lines.append))
        self.register = self.run_server(demo.Service("register", "saved", 0, self.lines.append))
        self.esb = self.start_esb(self.url(self.review), self.url(self.register))

    def run_server(self, server):
        thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.01})
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def url(self, server):
        return f"http://127.0.0.1:{server.server_address[1]}/"

    def start_esb(self, review_url, register_url, limit=50, sequence=None):
        registry = demo.build_registry(review_url, register_url, attempts=2, timeout=1)
        gate = QosGate(ApiKeySecurity({KEY: "ali"}), Throttler(limit, 60, lambda: 0))
        sequence = sequence or demo.build_sequence(registry, self.lines.append)
        return self.run_server(
            EsbServer(("127.0.0.1", 0), "/orders", gate, sequence, self.lines.append)
        )

    def post(self, body, content_type="application/xml", key=KEY, accept=None, esb=None, path="/orders"):
        headers = {"Content-Type": content_type}
        if key:
            headers["X-Api-Key"] = key
        if accept:
            headers["Accept"] = accept
        connection = http.client.HTTPConnection(*(esb or self.esb).server_address, timeout=5)
        self.addCleanup(connection.close)
        connection.request("POST", path, body.encode("utf-8"), headers)
        response = connection.getresponse()
        return response.status, response.headers.get_content_type(), response.read().decode("utf-8")

    def test_large_xml_order_goes_to_review(self):
        status, content_type, body = self.post(XML_ORDER, accept="application/xml")
        self.assertEqual((status, content_type), (200, "application/xml"))
        result = MessageBuilder().build(body, content_type).payload["result"]
        self.assertEqual(result, {"service": "review", "order_id": "7", "decision": "check"})

    def test_small_json_order_goes_to_register(self):
        body = json.dumps({"order": {"id": 8, "amount": 499.9}})
        status, content_type, reply = self.post(body, "application/json")
        self.assertEqual((status, content_type), (200, "application/json"))
        self.assertEqual(json.loads(reply)["result"]["service"], "register")

    def test_limit_amount_goes_to_review(self):
        _, _, reply = self.post('{"order": {"id": 1, "amount": 500}}', "application/json")
        self.assertEqual(json.loads(reply)["result"]["service"], "review")

    def test_wrong_or_missing_key_is_401(self):
        for key in ("wrong", None):
            self.assertEqual(self.post(XML_ORDER, key=key)[0], 401)
        self.assertFalse([line for line in self.lines if "[Service]" in line])

    def test_too_many_requests_is_429(self):
        esb = self.start_esb(self.url(self.review), self.url(self.register), limit=2)
        self.assertEqual([self.post(XML_ORDER, esb=esb)[0] for _ in range(3)], [200, 200, 429])

    def test_invalid_messages_are_400(self):
        cases = [
            ("<order>", "application/xml"),
            ("hello", "text/plain"),
            ("[1]", "application/json"),
            ('{"order": {"id": 1}}', "application/json"),
            ('{"order": {"amount": "abc"}}', "application/json"),
            ('{"order": {"amount": "nan"}}', "application/json"),
            ("", "application/json"),
        ]
        for body, content_type in cases:
            with self.subTest(body=body):
                self.assertEqual(self.post(body, content_type)[0], 400)

    def test_unknown_path_is_404(self):
        self.assertEqual(self.post(XML_ORDER, path="/other")[0], 404)

    def test_stopped_service_is_502(self):
        dead = f"http://127.0.0.1:{unused_port()}/"
        esb = self.start_esb(dead, dead)
        self.assertEqual(self.post(XML_ORDER, esb=esb)[0], 502)

    def test_service_errors_are_502_without_retry_or_details(self):
        for service_status in (500, 200):
            with self.subTest(service_status=service_status):
                broken = ThreadingHTTPServer(("127.0.0.1", 0), BrokenHandler)
                broken.calls, broken.status = 0, service_status
                self.run_server(broken)
                esb = self.start_esb(self.url(broken), self.url(broken))
                status, _, body = self.post(XML_ORDER, esb=esb)
                self.assertEqual((status, broken.calls), (502, 1))
                self.assertNotIn("secret", body)

    def test_slow_service_is_a_connection_error(self):
        with socket.create_server(("127.0.0.1", 0)) as silent:
            url = f"http://127.0.0.1:{silent.getsockname()[1]}/"
            message = MessageBuilder().build("{}", "application/json")
            with self.assertRaises(ConnectionError):
                HttpEndpoint("slow", url, timeout=0.1).send(message)

    def test_internal_error_hides_details(self):
        class Bug:
            name = "bug"

            def mediate(self, message):
                raise RuntimeError("secret detail")

        esb = self.start_esb("http://x/", "http://x/", sequence=Sequence([Bug()]))
        status, _, body = self.post(XML_ORDER, esb=esb)
        self.assertEqual(status, 500)
        self.assertNotIn("secret", body)

    def test_large_body_is_413(self):
        connection = http.client.HTTPConnection(*self.esb.server_address, timeout=5)
        self.addCleanup(connection.close)
        connection.putrequest("POST", "/orders")
        connection.putheader("Content-Length", "2000000")
        connection.endheaders()
        self.assertEqual(connection.getresponse().status, 413)

    def test_client_keys_come_from_text(self):
        self.assertEqual(demo.load_clients("ali:k1, sara:k2"), {"k1": "ali", "k2": "sara"})
        for text in (None, "", "ali", "ali:"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                demo.load_clients(text)


if __name__ == "__main__":
    unittest.main()
