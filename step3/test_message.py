import json
import unittest

from message import MessageBuilder, MessageFormatError, MessageFormatter


class MessageBuilderFormatterTest(unittest.TestCase):
    def setUp(self):
        self.builder = MessageBuilder()
        self.formatter = MessageFormatter()

    def test_json_round_trip(self):
        raw = '{"id": 7, "name": "کتاب"}'
        message = self.builder.build(
            raw, "application/json; charset=utf-8", headers={"X-Request-Id": "abc"}
        )
        self.assertEqual(message.payload, {"id": 7, "name": "کتاب"})
        self.assertEqual(message.headers["X-Request-Id"], "abc")
        self.assertEqual(message.properties, {})

        message.properties["trace"] = "inside"
        written = self.formatter.format(message, "Application/JSON")
        self.assertEqual(json.loads(written), message.payload)
        self.assertNotIn("trace", written)

    def test_xml_round_trip(self):
        raw = "<order><id>7</id><item>book</item><item>pen</item></order>"
        message = self.builder.build(raw, "text/xml")
        self.assertEqual(
            message.payload,
            {"order": {"id": "7", "item": ["book", "pen"]}},
        )
        written = self.formatter.format(message, "application/xml")
        again = self.builder.build(written, "application/xml")
        self.assertEqual(again.payload, message.payload)

    def test_bad_json(self):
        with self.assertRaises(MessageFormatError) as caught:
            self.builder.build('{"id": ', "application/json")
        self.assertIn("JSON نامعتبر", str(caught.exception))

    def test_bad_xml(self):
        with self.assertRaises(MessageFormatError) as caught:
            self.builder.build("<order><id>7</id>", "application/xml")
        self.assertIn("XML نامعتبر", str(caught.exception))

    def test_unsupported_format(self):
        with self.assertRaises(MessageFormatError) as caught:
            self.builder.build("hello", "text/plain")
        self.assertIn("پشتیبانی نمی‌شود", str(caught.exception))

    def test_xml_tag_with_space_is_rejected(self):
        message = self.builder.build(
            '{"order": {"first name": "Ali"}}', "application/json"
        )
        with self.assertRaises(MessageFormatError) as caught:
            self.formatter.format(message, "application/xml")
        self.assertIn("نامعتبر", str(caught.exception))
        self.assertIn("first name", str(caught.exception))

    def test_json_array_cannot_become_xml(self):
        message = self.builder.build("[1, 2]", "application/json")
        with self.assertRaises(MessageFormatError) as caught:
            self.formatter.format(message, "application/xml")
        self.assertIn("یک کلید ریشه", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
