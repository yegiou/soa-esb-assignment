import unittest

from message import Message, MessageBuilder, MessageFormatter
from mediation import (
    Endpoint,
    FilterMediator,
    LogMediator,
    MediationError,
    PayloadMediator,
    SendMediator,
    Sequence,
)


class MediationEngineTest(unittest.TestCase):
    def test_sequence_logs_then_updates_payload(self):
        lines = []
        sequence = Sequence(
            [
                LogMediator("log", sink=lines.append),
                PayloadMediator("set-city", "city", "Shiraz"),
                PayloadMediator("set-status", "status", "ready"),
            ]
        )
        message = Message(payload={"city": "Tehran"})

        sequence.run(message)

        self.assertEqual(lines, ["log: {'city': 'Tehran'}"])
        self.assertEqual(message.payload, {"city": "Shiraz", "status": "ready"})

    def test_filter_chooses_path(self):
        then_path = Sequence([PayloadMediator("then-status", "path", "then")])
        else_path = Sequence([PayloadMediator("else-status", "path", "else")])
        sequence = Sequence(
            [
                FilterMediator(
                    "by-amount",
                    lambda message: message.payload["amount"] >= 10,
                    then_path,
                    else_path,
                )
            ]
        )

        big = Message(payload={"amount": 10})
        small = Message(payload={"amount": 3})
        sequence.run(big)
        sequence.run(small)

        self.assertEqual(big.payload["path"], "then")
        self.assertEqual(small.payload["path"], "else")

    def test_failing_mediator_is_named(self):
        class Boom:
            name = "boom"

            def mediate(self, message):
                raise RuntimeError("خراب شد")

        sequence = Sequence(
            [
                PayloadMediator("set-ok", "ok", True),
                Boom(),
                PayloadMediator("set-later", "later", True),
            ]
        )
        message = Message(payload={})

        with self.assertRaises(MediationError) as caught:
            sequence.run(message)

        self.assertEqual(caught.exception.mediator_name, "boom")
        self.assertIn("boom", str(caught.exception))
        self.assertIn("خراب شد", str(caught.exception))
        self.assertEqual(message.payload, {"ok": True})

    def test_nested_failure_keeps_inner_name(self):
        inner = Sequence([PayloadMediator("set-note", "note", "x")])

        def broken(message):
            raise RuntimeError("شرط خراب است")

        # payload دیکشنری نیست؛ خطا باید مال set-note بماند، نه مال filter.
        message = Message(payload="text")
        sequence = Sequence(
            [FilterMediator("check", lambda message: True, inner)]
        )
        with self.assertRaises(MediationError) as caught:
            sequence.run(message)
        self.assertEqual(caught.exception.mediator_name, "set-note")

        sequence = Sequence(
            [FilterMediator("check", broken, Sequence([]))]
        )
        with self.assertRaises(MediationError) as caught:
            sequence.run(Message(payload={}))
        self.assertEqual(caught.exception.mediator_name, "check")

    def test_xml_order_is_routed_and_written_back(self):
        review = Endpoint("review", lambda message: "reviewed")
        register = Endpoint("register", lambda message: "registered")
        sequence = Sequence(
            [
                PayloadMediator("set-status", "order.status", "new"),
                FilterMediator(
                    "by-amount",
                    lambda message: int(message.payload["order"]["amount"]) >= 10,
                    Sequence([SendMediator("send-review", review)]),
                    Sequence([SendMediator("send-register", register)]),
                ),
            ]
        )
        formatter = MessageFormatter()
        builder = MessageBuilder()

        big = builder.build(
            "<order><amount>15</amount><item>book</item></order>",
            "application/xml",
        )
        sequence.run(big)
        big_xml = formatter.format(big, "application/xml")

        self.assertEqual(big.payload["order"]["status"], "new")
        self.assertNotIn("status", big.payload)
        self.assertEqual(big.properties["response"], "reviewed")
        self.assertIn("<status>new</status>", big_xml)
        self.assertNotIn("reviewed", big_xml)
        self.assertEqual(
            builder.build(big_xml, "application/xml").payload,
            big.payload,
        )

        small = builder.build("<order><amount>4</amount></order>", "text/xml")
        sequence.run(small)
        small_xml = formatter.format(small, "application/xml")
        self.assertEqual(small.properties["response"], "registered")
        self.assertIn("<status>new</status>", small_xml)
        self.assertEqual(
            builder.build(small_xml, "application/xml").payload["order"]["amount"],
            "4",
        )

    def test_endpoint_calls_python_function(self):
        sequence = Sequence([PayloadMediator("set-status", "status", "ready")])
        message = Message(payload={"id": 3})
        sequence.run(message)

        endpoint = Endpoint("local", lambda item: dict(item.payload))
        self.assertEqual(endpoint.send(message), {"id": 3, "status": "ready"})


if __name__ == "__main__":
    unittest.main()
