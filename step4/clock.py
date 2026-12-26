import re


def to_minutes(text):
    match = re.fullmatch(r"([01]\d|2[0-3]):([0-5]\d)", str(text))
    if not match:
        raise ValueError(f"'{text}' is not a time like 19:30")
    return int(match[1]) * 60 + int(match[2])
