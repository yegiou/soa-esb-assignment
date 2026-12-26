import unittest

from message import Message
from mediation import Endpoint, MediationError, SendMediator, Sequence
from registry import Registry, RegistryError


class RegistryTest(unittest.TestCase):
    def test_send_uses_name_and_sees_a_replaced_endpoint(self):
        registry = Registry()
        registry.register("review", Endpoint("review", lambda message: "old"))
        sequence = Sequence(
            [SendMediator("send-review", "review", registry=registry)]
        )
        first = Message(payload={"order": {}})
        sequence.run(first)
        self.assertEqual(first.properties["response"], "old")

        registry.register("review", Endpoint("review", lambda message: "new"))
        second = Message(payload={"order": {}})
        sequence.run(second)
        self.assertEqual(second.properties["response"], "new")

    def test_missing_name_is_a_clear_error(self):
        registry = Registry()
        sequence = Sequence(
            [SendMediator("send-order", "orders", registry=registry)]
        )
        with self.assertRaises(RegistryError) as direct:
            registry.get("orders")
        self.assertIn("orders", str(direct.exception))
        self.assertIn("Registry", str(direct.exception))

        with self.assertRaises(MediationError) as caught:
            sequence.run(Message(payload={}))
        self.assertEqual(caught.exception.mediator_name, "send-order")
        self.assertIn("orders", str(caught.exception))
        self.assertIsInstance(caught.exception.reason, RegistryError)


if __name__ == "__main__":
    unittest.main()
