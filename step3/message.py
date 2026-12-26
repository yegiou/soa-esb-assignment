"""نسخه‌ی ساده از Message Builder و Message Formatter در Apache Synapse.

در Synapse پیام روی سیم (JSON یا XML) اول به یک پیام داخلی تبدیل می‌شود
و موقع ارسال دوباره به همان فرمت برمی‌گردد. اینجا همان کار با سه بخش است:

- headers: عنوان‌های انتقال، مثل هدر HTTP. جزو خود پیام‌اند.
- payload: بدنه‌ی پیام بعد از خواندن JSON یا XML.
- properties: یادداشت داخلی میان‌افزار. روی سیم فرستاده نمی‌شود.
"""

import json
import xml.etree.ElementTree as ET


class MessageFormatError(Exception):
    """بدنه‌ی پیام خراب است یا Content-Type پشتیبانی نمی‌شود."""


class Message:
    def __init__(self, payload=None, headers=None, properties=None):
        self.payload = payload
        self.headers = dict(headers or {})
        self.properties = dict(properties or {})

    def __repr__(self):
        return (
            f"Message(headers={self.headers!r}, "
            f"payload={self.payload!r}, properties={self.properties!r})"
        )


def _media_type(content_type):
    if content_type is None or not str(content_type).strip():
        raise MessageFormatError("Content-Type مشخص نشده است.")
    return str(content_type).split(";", 1)[0].strip().lower()


def _kind(content_type):
    media = _media_type(content_type)
    if media in ("application/json", "text/json"):
        return "json"
    if media in ("application/xml", "text/xml"):
        return "xml"
    raise MessageFormatError(
        f"فرمت «{media}» پشتیبانی نمی‌شود. فقط JSON و XML قبول است."
    )


def _as_text(body):
    if body is None:
        raise MessageFormatError("بدنه‌ی پیام خالی است.")
    if isinstance(body, bytes):
        try:
            body = body.decode("utf-8")
        except UnicodeDecodeError as error:
            raise MessageFormatError("بدنه‌ی پیام UTF-8 معتبر نیست.") from error
    if not isinstance(body, str) or not body.strip():
        raise MessageFormatError("بدنه‌ی پیام خالی است.")
    return body


def _xml_value(element):
    # ویژگی XML (attribute) در این نسخه‌ی کوتاه کنار گذاشته شده تا تبدیل دوطرفه ساده بماند.
    if element.attrib:
        raise MessageFormatError(
            f"عنصر <{element.tag}> ویژگی (attribute) دارد و این نسخه آن را نمی‌خواند."
        )
    children = list(element)
    text = (element.text or "").strip()
    if children and text:
        raise MessageFormatError(
            f"عنصر <{element.tag}> هم‌زمان متن و فرزند دارد و این نسخه آن را نمی‌خواند."
        )
    if not children:
        return text

    value = {}
    for child in children:
        child_value = _xml_value(child)
        if child.tag in value:
            current = value[child.tag]
            if not isinstance(current, list):
                current = [current]
            current.append(child_value)
            value[child.tag] = current
        else:
            value[child.tag] = child_value
    return value


def _xml_name(name):
    # ElementTree فاصله و بقیه‌ی نویسه‌های غیرمجاز را رد نمی‌کند و تگ خراب می‌سازد.
    text = str(name)
    valid = (
        bool(text)
        and (text[0].isalpha() or text[0] == "_")
        and all(char.isalnum() or char in "._-" for char in text)
    )
    if not valid:
        raise MessageFormatError(f"نام عنصر XML نامعتبر است: {name}")
    return text


def _append_xml(parent, name, value):
    if isinstance(value, list):
        for item in value:
            _append_xml(parent, name, item)
        return
    try:
        node = ET.SubElement(parent, _xml_name(name))
    except (TypeError, ValueError) as error:
        raise MessageFormatError(f"نام عنصر XML نامعتبر است: {name}") from error
    if isinstance(value, dict):
        for key, item in value.items():
            _append_xml(node, key, item)
    elif value is None:
        node.text = ""
    else:
        node.text = str(value)


class MessageBuilder:
    """بدنه‌ی خام را می‌خواند و یک Message می‌سازد."""

    def build(self, body, content_type, headers=None):
        text = _as_text(body)
        kind = _kind(content_type)
        if kind == "json":
            try:
                payload = json.loads(text)
            except json.JSONDecodeError as error:
                raise MessageFormatError(f"JSON نامعتبر است: {error.msg}") from error
        else:
            try:
                root = ET.fromstring(text)
            except ET.ParseError as error:
                raise MessageFormatError(f"XML نامعتبر است: {error}") from error
            payload = {root.tag: _xml_value(root)}
        return Message(payload=payload, headers=headers)


class MessageFormatter:
    """یک Message را دوباره به JSON یا XML تبدیل می‌کند."""

    def format(self, message, content_type):
        kind = _kind(content_type)
        payload = message.payload
        if kind == "json":
            try:
                return json.dumps(payload, ensure_ascii=False)
            except TypeError as error:
                raise MessageFormatError("payload را نمی‌توان به JSON نوشت.") from error

        if not isinstance(payload, dict) or len(payload) != 1:
            raise MessageFormatError(
                "برای ساخت XML، payload باید دیکشنری با دقیقاً یک کلید ریشه باشد."
            )
        root_name, root_value = next(iter(payload.items()))
        try:
            root = ET.Element(_xml_name(root_name))
        except (TypeError, ValueError) as error:
            raise MessageFormatError(f"نام ریشه‌ی XML نامعتبر است: {root_name}") from error
        if isinstance(root_value, dict):
            for key, value in root_value.items():
                _append_xml(root, key, value)
        elif isinstance(root_value, list):
            raise MessageFormatError("مقدار ریشه‌ی XML نمی‌تواند لیست باشد.")
        elif root_value is None:
            root.text = ""
        else:
            root.text = str(root_value)
        return ET.tostring(root, encoding="unicode")
