import unittest

from message import Message
from mediation import Endpoint, PayloadMediator, Sequence
from qos import (
    ApiKeySecurity,
    CachingEndpoint,
    DeliveryError,
    QosGate,
    ReliableEndpoint,
    SecurityError,
    ThrottleError,
    Throttler,
)
from registry import Registry


CLIENTS = {"ali-key": "ali", "sara-key": "sara"}


def request(api_key, fake_client=None):
    headers = {"X-Api-Key": api_key}
    if fake_client is not None:
        headers["X-Client-Id"] = fake_client
    return Message(payload={}, headers=headers)


class QosTest(unittest.TestCase):
    def setUp(self):
        self.clock = {"now": 0}
        self.security = ApiKeySecurity(CLIENTS)
        self.throttler = Throttler(
            limit=2, window_seconds=10, clock=lambda: self.clock["now"]
        )
        self.gate = QosGate(self.security, self.throttler)

    def identified(self, api_key, fake_client):
        message = request(api_key, fake_client)
        self.security.check(message)
        return message

    def test_security_and_throttle_stop_before_sequence(self):
        sequence = Sequence([PayloadMediator("mark", "seen", True)])

        blocked = request("wrong", fake_client="ali")
        with self.assertRaises(SecurityError) as security_error:
            self.gate.forward(blocked, sequence)
        self.assertEqual(security_error.exception.status_code, 401)
        self.assertNotIn("client", blocked.properties)
        self.assertNotIn("seen", blocked.payload)

        accepted = request("ali-key", fake_client="not-ali")
        self.gate.forward(accepted, sequence)
        self.assertEqual(accepted.properties["client"], "ali")
        self.clock["now"] = 9
        self.gate.forward(request("ali-key", fake_client="another-name"), sequence)

        limited = request("ali-key", fake_client="brand-new")
        with self.assertRaises(ThrottleError) as throttle_error:
            self.gate.forward(limited, sequence)
        self.assertEqual(throttle_error.exception.status_code, 429)
        self.assertNotIn("seen", limited.payload)
        self.assertNotIsInstance(throttle_error.exception, SecurityError)

    def test_throttle_window_moves_without_waiting(self):
        self.throttler.check(self.identified("ali-key", "client-a"))
        self.clock["now"] = 9
        self.throttler.check(self.identified("ali-key", "client-b"))
        with self.assertRaises(ThrottleError):
            self.throttler.check(self.identified("ali-key", "client-c"))

        self.throttler.check(self.identified("sara-key", "client-c"))

        self.clock["now"] = 10
        self.throttler.check(self.identified("ali-key", "client-c"))


class EndpointQosTest(unittest.TestCase):
    def test_cache_is_optional_and_skips_errors(self):
        clock = {"now": 0}
        calls = {"review": 0, "register": 0}

        def review(message):
            calls["review"] += 1
            if calls["review"] == 1:
                raise ValueError("موقت")
            return "ready"

        def register(message):
            calls["register"] += 1
            return "saved"

        registry = Registry()
        registry.register(
            "review",
            CachingEndpoint(
                Endpoint("review", review),
                ttl_seconds=5,
                clock=lambda: clock["now"],
            ),
        )
        registry.register("register", Endpoint("register", register))

        order = {"order": {"id": "7"}}
        with self.assertRaises(ValueError):
            registry.get("review").send(Message(payload=order))
        self.assertEqual(registry.get("review").send(Message(payload=order)), "ready")
        self.assertEqual(registry.get("review").send(Message(payload=order)), "ready")
        self.assertEqual(calls["review"], 2)

        registry.get("register").send(Message(payload=order))
        registry.get("register").send(Message(payload=order))
        self.assertEqual(calls["register"], 2)

        clock["now"] = 5
        self.assertEqual(registry.get("review").send(Message(payload=order)), "ready")
        self.assertEqual(calls["review"], 3)

    def test_reliable_retries_only_connection_errors(self):
        calls = {"connect": 0, "down": 0, "other": 0}

        def connect(message):
            calls["connect"] += 1
            if calls["connect"] < 3:
                raise ConnectionError("قطع")
            return "sent"

        def always_down(message):
            calls["down"] += 1
            raise ConnectionError("قطع")

        def other(message):
            calls["other"] += 1
            raise ValueError("داده غلط")

        registry = Registry()
        registry.register(
            "register", ReliableEndpoint(Endpoint("register", connect), attempts=3)
        )
        self.assertEqual(
            registry.get("register").send(Message(payload={"id": 1})),
            "sent",
        )
        self.assertEqual(calls["connect"], 3)

        broken = ReliableEndpoint(Endpoint("register", always_down), attempts=2)
        with self.assertRaises(DeliveryError) as caught:
            broken.send(Message(payload={"id": 2}))
        self.assertEqual(calls["down"], 2)
        self.assertIn("2", str(caught.exception))

        once = ReliableEndpoint(Endpoint("register", other), attempts=3)
        with self.assertRaises(ValueError):
            once.send(Message(payload={"id": 3}))
        self.assertEqual(calls["other"], 1)


if __name__ == "__main__":
    unittest.main()
