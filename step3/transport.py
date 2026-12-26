import http.client
import os
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from mediation import MediationError
from message import MessageBuilder, MessageFormatError, MessageFormatter
from qos import DeliveryError, SecurityError, ThrottleError

MAX_BODY_BYTES = 1_000_000

ERROR_TEXT = {
    400: "Invalid message",
    401: "Invalid API key",
    404: "Not found",
    408: "Request timeout",
    411: "Content-Length required",
    413: "Message too large",
    429: "Too many requests",
    500: "Internal error",
    502: "Service unavailable",
}


class ServiceError(Exception):
    pass


class RequestError(Exception):
    def __init__(self, status):
        self.status = status
        super().__init__(ERROR_TEXT[status])


class HttpEndpoint:
    def __init__(self, name, url, timeout=3):
        self.name = name
        self.url = url
        self.timeout = timeout
        self._opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def send(self, message):
        body = MessageFormatter().format(message, "application/json").encode("utf-8")
        request = urllib.request.Request(
            self.url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with self._opener.open(request, timeout=self.timeout) as response:
                content = response.read()
                content_type = response.headers.get("Content-Type")
        except urllib.error.HTTPError as error:
            error.close()
            raise ServiceError(f"{self.name} returned {error.code}") from error
        except (OSError, http.client.HTTPException) as error:
            raise ConnectionError(f"{self.name} is unreachable: {error}") from error
        try:
            return MessageBuilder().build(content, content_type).payload
        except MessageFormatError as error:
            raise ServiceError(f"{self.name} sent an invalid response") from error


def status_for(error):
    if isinstance(error, MediationError):
        return status_for(error.reason)
    if isinstance(error, RequestError):
        return error.status
    if isinstance(error, (SecurityError, ThrottleError)):
        return error.status_code
    if isinstance(error, (DeliveryError, ServiceError, ConnectionError)):
        return 502
    if isinstance(error, (MessageFormatError, ValueError)):
        return 400
    return 500


def response_type(accept):
    return "application/xml" if "xml" in (accept or "").lower() else "application/json"


class EsbServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"
    daemon_threads = True

    def __init__(self, address, path, gate, sequence, trace=print):
        super().__init__(address, EsbHandler)
        self.path = path
        self.gate = gate
        self.sequence = sequence
        self.trace = trace


class EsbHandler(BaseHTTPRequestHandler):
    timeout = 10

    def do_POST(self):
        trace = self.server.trace
        try:
            status, payload = 200, self._process(trace)
        except Exception as error:
            status = status_for(error)
            payload = {"error": {"status": status, "message": ERROR_TEXT[status]}}
            trace(f"[Error]     {status} {type(error).__name__}: {error}")
        self._reply(status, payload, trace)

    def _process(self, trace):
        trace(f"[Transport] POST {self.path}")
        body = self._read_body()
        if self.path != self.server.path:
            raise RequestError(404)
        content_type = self.headers.get("Content-Type")
        message = MessageBuilder().build(body, content_type, dict(self.headers))
        trace(f"[Builder]   {content_type} -> Message")
        self.server.gate.check(message)
        trace(f"[QoS]       client '{message.properties['client']}' accepted")
        self.server.sequence.run(message)
        return message.properties.get("response", {"result": "accepted"})

    def _read_body(self):
        try:
            length = int(self.headers["Content-Length"])
        except (TypeError, ValueError):
            raise RequestError(411) from None
        if length < 0:
            raise RequestError(400)
        if length > MAX_BODY_BYTES:
            raise RequestError(413)
        try:
            return self.rfile.read(length)
        except TimeoutError:
            raise RequestError(408) from None

    def _reply(self, status, payload, trace):
        content_type = response_type(self.headers.get("Accept"))
        message = MessageBuilder().build("{}", "application/json")
        message.payload = payload
        try:
            body = MessageFormatter().format(message, content_type).encode("utf-8")
        except MessageFormatError:
            content_type = "application/json"
            body = MessageFormatter().format(message, content_type).encode("utf-8")
        trace(f"[Formatter] Message -> {content_type} ({status})")
        self.send_response(status)
        self.send_header("Content-Type", f"{content_type}; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, format, *args):
        pass
