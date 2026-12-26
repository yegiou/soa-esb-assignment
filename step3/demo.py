import json
import math
import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mediation import FilterMediator, LogMediator, PayloadMediator, SendMediator, Sequence
from qos import ApiKeySecurity, QosGate, ReliableEndpoint, Throttler
from registry import Registry
from transport import EsbServer, HttpEndpoint

HOST = "127.0.0.1"
ESB_PORT = 8280
REVIEW_PORT = 9001
REGISTER_PORT = 9002
REVIEW_LIMIT = 500


def trace(text):
    print(text, flush=True)


def load_clients(text):
    clients = {}
    for pair in filter(None, (text or "").split(",")):
        client, separator, key = pair.partition(":")
        if not separator or not client.strip() or not key.strip():
            raise ValueError("ESB_CLIENT_KEYS must look like ali:key1,sara:key2")
        clients[key.strip()] = client.strip()
    if not clients:
        raise ValueError("ESB_CLIENT_KEYS is not set")
    return clients


def needs_review(message):
    try:
        amount = float(message.payload["order"]["amount"])
    except (KeyError, TypeError, ValueError):
        raise ValueError("order.amount is missing or not a number") from None
    if not math.isfinite(amount):
        raise ValueError("order.amount is not a finite number")
    return amount >= REVIEW_LIMIT


def build_registry(review_url, register_url, attempts=3, timeout=3):
    registry = Registry()
    for name, url in (("review", review_url), ("register", register_url)):
        registry.register(name, ReliableEndpoint(HttpEndpoint(name, url, timeout), attempts))
    return registry


def build_sequence(registry, trace=trace):
    def log(text):
        trace(f"[Mediation] {text}")

    return Sequence(
        [
            PayloadMediator("set-status", "order.status", "new"),
            LogMediator("log", sink=log),
            FilterMediator(
                "by-amount",
                needs_review,
                Sequence(
                    [
                        LogMediator("route to review", sink=log),
                        SendMediator("send-review", "review", registry=registry),
                    ]
                ),
                Sequence(
                    [
                        LogMediator("route to register", sink=log),
                        SendMediator("send-register", "register", registry=registry),
                    ]
                ),
            ),
        ]
    )


class ServiceHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        order = json.loads(self.rfile.read(length))["order"]
        self.server.trace(f"[Service]   {self.server.name} received order {order.get('id')}")
        reply = {
            "result": {
                "service": self.server.name,
                "order_id": order.get("id"),
                "decision": self.server.decision,
            }
        }
        body = json.dumps(reply).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass


class Service(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def __init__(self, name, decision, port, trace=trace):
        super().__init__((HOST, port), ServiceHandler)
        self.name = name
        self.decision = decision
        self.trace = trace


def start(server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main():
    try:
        clients = load_clients(os.environ.get("ESB_CLIENT_KEYS"))
    except ValueError as error:
        sys.exit(str(error))
    start(Service("review", "needs manual review", REVIEW_PORT))
    start(Service("register", "registered", REGISTER_PORT))
    registry = build_registry(
        f"http://{HOST}:{REVIEW_PORT}/", f"http://{HOST}:{REGISTER_PORT}/"
    )
    gate = QosGate(
        ApiKeySecurity(clients), Throttler(limit=5, window_seconds=30, clock=time.monotonic)
    )
    esb = EsbServer((HOST, ESB_PORT), "/orders", gate, build_sequence(registry), trace)
    trace(f"review service    http://{HOST}:{REVIEW_PORT}")
    trace(f"register service  http://{HOST}:{REGISTER_PORT}")
    trace(f"ESB started       http://{HOST}:{ESB_PORT}/orders")
    try:
        esb.serve_forever()
    except KeyboardInterrupt:
        trace("ESB stopped")


if __name__ == "__main__":
    main()
